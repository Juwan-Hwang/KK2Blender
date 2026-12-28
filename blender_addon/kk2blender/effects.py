"""Studio's scene effects in Blender: one compositor node group (Blender 5's scene.compositing_node_group)
for fog, bloom, sun shafts, vignette and colour grading, plus the camera's depth of field and EEVEE
settings. The Unity effects and Blender's don't share units, so most values are mapped to look alike
rather than converted exactly; the colour grading is the exception: Amplify Color's pass is rebuilt
from the game's compiled shader (its encode, the LUT sampling, its decode; look.amplify_grade is the
reference) and PostProcessingEffect's grading is baked into a LUT as the post processing stack bakes
it (look.pp_apply is the reference), in the game's order: the stack first, then Amplify.

With an 0.1.8 export the values come from the camera's components per frame (look.py): the LUTs and
their blend, the sun shafts' position and strength, keyed where they change. Older exports give
Studio's settings at export (scene.json effects).
"""

from __future__ import annotations

import bpy
import numpy as np

from . import look

GROUP_NAME = "KK2Blender Effects"


def _enabled(effects: dict, key: str) -> dict | None:
    e = (effects or {}).get(key)
    return e if isinstance(e, dict) and e.get("enable") else None


def _set_enum(socket, *choices):
    for c in choices:
        try:
            socket.default_value = c
            return True
        except (TypeError, ValueError):
            continue
    return False


class _Builder:
    """Nodes in the effects tree, laid out left to right, with keyed inputs."""

    def __init__(self, tree, frame_start: int):
        self.tree, self.nodes, self.links = tree, tree.nodes, tree.links
        self.frame_start = frame_start
        self.x = -350
        self._curves = None

    def node(self, idname, y=0, **inputs):
        n = self.nodes.new(idname)
        n.location = (self.x, y)
        for k, v in inputs.items():
            n.inputs[k].default_value = v
        return n

    def math(self, op, a, b=None, clamp=False, y=0):
        n = self.nodes.new("ShaderNodeMath")
        n.operation = op
        n.use_clamp = clamp
        n.location = (self.x, y)
        for i, v in enumerate((a, b)):
            if v is None:
                continue
            if isinstance(v, (int, float)):
                n.inputs[i].default_value = float(v)
            else:
                self.links.new(v, n.inputs[i])
        return n.outputs[0]

    def key(self, socket, values, index=-1, interpolation="LINEAR"):
        """Sets a node input to the first value and keys it when it changes."""
        values = np.asarray(values, dtype=np.float64)
        if index < 0:
            socket.default_value = float(values[0])
        else:
            socket.default_value[index] = float(values[0])
        if look.changes(values):
            from . import anim
            if self._curves is None:
                self._curves = anim.Curves(self.tree, f"{self.tree.name} (KK2Blender)")
            frames = np.arange(len(values), dtype=np.float64) + self.frame_start
            path = socket.path_from_id() + ".default_value"
            self._curves.curve(path, max(index, 0), frames, values, group="Effects", interpolation=interpolation)

    def value(self, values, y=0):
        n = self.nodes.new("ShaderNodeValue")
        n.location = (self.x, y)
        self.key(n.outputs[0], values)
        return n.outputs[0]


# --- colour grading -------------------------------------------------------------------------------

def _load_lut(path):
    img = bpy.data.images.load(str(path), check_existing=True)
    img.colorspace_settings.name = "Non-Color"  # a LUT holds data
    return img


def _lut_image(name: str, lut: np.ndarray):
    """A float strip LUT (rows from the bottom: row = green) as a packed Non-Color image."""
    size = lut.shape[0]
    old = bpy.data.images.get(name)
    if old is not None:
        bpy.data.images.remove(old)
    img = bpy.data.images.new(name, lut.shape[1], size, alpha=True, float_buffer=True)
    img.colorspace_settings.name = "Non-Color"
    px = np.ones((size, lut.shape[1], 4), dtype=np.float32)
    px[..., :3] = lut[..., :3]
    img.pixels.foreach_set(px.ravel())
    img.pack()
    return img


def _lut_sampler(b: _Builder, r, g, bl, image, size: int, y: int):
    """The colour of (r, g, b) (0..1) in a strip LUT, sampled the way Amplify Color and the post
    processing stack do: bilinear at texel centres within the two blue slices, mixed by blue."""
    n = float(size)
    z = b.math("MULTIPLY", bl, n - 1, y=y)
    low = b.math("FLOOR", z, y=y)
    frac = b.math("SUBTRACT", z, low, y=y)
    high = b.math("MINIMUM", b.math("ADD", low, 1.0, y=y), n - 1, y=y)
    ux = b.math("DIVIDE", b.math("ADD", b.math("MULTIPLY", r, n - 1, y=y), 0.5, y=y), n * n, y=y)
    v = b.math("DIVIDE", b.math("ADD", b.math("MULTIPLY", g, n - 1, y=y), 0.5, y=y), n, y=y)
    img = b.nodes.new("CompositorNodeImage")
    img.image = image
    img.location = (b.x, y - 200)
    colours = []
    for slice_index in (low, high):
        u = b.math("ADD", ux, b.math("DIVIDE", slice_index, n, y=y), y=y)
        vec = b.nodes.new("ShaderNodeCombineXYZ")
        vec.location = (b.x, y)
        b.links.new(u, vec.inputs[0])
        b.links.new(v, vec.inputs[1])
        # Map UV multiplies its result by the UV's third component (a render's UV pass keeps its
        # coverage there): 1, or every sample comes out transparent black.
        vec.inputs[2].default_value = 1.0
        uv = b.nodes.new("CompositorNodeMapUV")
        uv.location = (b.x + 150, y)
        _set_enum(uv.inputs["Interpolation"], "Bilinear")
        b.links.new(img.outputs["Image"], uv.inputs["Image"])
        b.links.new(vec.outputs[0], uv.inputs["UV"])
        colours.append(uv.outputs["Image"])
    mix = b.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.location = (b.x + 300, y)
    b.links.new(frac, mix.inputs[0])
    b.links.new(colours[0], mix.inputs[6])
    b.links.new(colours[1], mix.inputs[7])
    return mix.outputs[2]


def _separate(b: _Builder, colour):
    sep = b.nodes.new("CompositorNodeSeparateColor")
    sep.location = (b.x, 0)
    b.links.new(colour, sep.inputs["Image"])
    b.x += 200
    return [sep.outputs[c] for c in ("Red", "Green", "Blue")], sep.outputs["Alpha"]


def _combine(b: _Builder, rgb, alpha=None):
    comb = b.nodes.new("CompositorNodeCombineColor")
    comb.location = (b.x, 0)
    for socket, name in zip(rgb, ("Red", "Green", "Blue")):
        b.links.new(socket, comb.inputs[name])
    if alpha is not None:
        b.links.new(alpha, comb.inputs["Alpha"])
    b.x += 200
    return comb.outputs["Image"]


def _madd(b: _Builder, x, m, a, clamp=False, y=0):
    n = b.nodes.new("ShaderNodeMath")
    n.operation = "MULTIPLY_ADD"
    n.use_clamp = clamp
    n.location = (b.x, y)
    for i, v in enumerate((x, m, a)):
        if isinstance(v, (int, float)):
            n.inputs[i].default_value = float(v)
        else:
            b.links.new(v, n.inputs[i])
    return n.outputs[0]


def add_grading(b: _Builder, current, images: list, weights: np.ndarray, identity: np.ndarray, exposure=None):
    """Amplify Color's linear-space HDR pass: the colour (times the exposure) encoded with
    1.055 x^(1/2.4) - 0.055, a weighted mix of its look-ups in each LUT and of itself (weights per
    frame, summing to 1), decoded with Amplify's cubic (look.amplify_grade is the reference)."""
    if not images or not np.any(weights > 1e-6):
        return current
    rgb, alpha = _separate(b, current)
    exp_socket = None
    if exposure is not None and np.any(np.abs(np.asarray(exposure) - 1.0) > 1e-6):
        exp_socket = b.value(np.asarray(exposure, dtype=np.float64), y=-150)
    enc = []
    for i, c in enumerate(rgb):
        x = b.math("MULTIPLY", c, exp_socket, y=-150 * i) if exp_socket is not None else c
        x = b.math("MAXIMUM", x, 0.0, y=-150 * i)
        enc.append(_madd(b, b.math("POWER", x, 1.0 / 2.4, y=-150 * i), 1.055, -0.055, clamp=True, y=-150 * i))
    b.x += 400
    acc = _combine(b, enc)
    running = np.asarray(identity, dtype=np.float64).copy()
    for i, image in enumerate(images):
        w = weights[:, i]
        if image is None or not np.any(w > 1e-6):
            continue
        running = running + w
        factor = np.where(running > 1e-9, w / np.maximum(running, 1e-9), 0.0)
        size = int(image.size[1]) if image.size[1] else 32
        graded = _lut_sampler(b, enc[0], enc[1], enc[2], image, size, y=-400 * (i + 1))
        b.x += 500
        mix = b.nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        mix.name = mix.label = f"KK2Blender LUT {i}"
        mix.location = (b.x, 0)
        b.links.new(acc, mix.inputs[6])
        b.links.new(graded, mix.inputs[7])
        b.key(mix.inputs[0], factor)
        acc = mix.outputs[2]
        b.x += 200
    graded, _ = _separate(b, acc)
    dec = []
    for i, c in enumerate(graded):
        t = _madd(b, c, 0.305306011, 0.682171111, y=-150 * i)
        dec.append(b.math("MULTIPLY", c, _madd(b, c, t, 0.012522878, y=-150 * i), y=-150 * i))
    b.x += 400
    return _combine(b, dec, alpha)



def add_pp_bloom(b: _Builder, current, plan: dict):
    """PostProcessingEffect's bloom (look.pp_bloom is the reference): the soft-knee threshold, a sum of
    Gaussians standing in for the stack's pyramid, times its gain and colour, added to the picture."""
    rgb, alpha = _separate(b, current)
    thr, knee = plan["threshold"], plan["knee"]
    c = [b.math("MINIMUM", x, plan["clamp"], y=-150 * i) for i, x in enumerate(rgb)]
    br = b.math("MAXIMUM", b.math("MAXIMUM", c[0], c[1], y=-450), c[2], y=-450)
    b.x += 200
    rq = b.math("MINIMUM", b.math("MAXIMUM", b.math("SUBTRACT", br, thr - knee, y=-450), 0.0, y=-450), 2.0 * knee, y=-450)
    rq = b.math("MULTIPLY", b.math("MULTIPLY", rq, rq, y=-450), 0.25 / knee, y=-450)
    b.x += 200
    f = b.math("DIVIDE", b.math("MAXIMUM", rq, b.math("SUBTRACT", br, thr, y=-450), y=-450),
               b.math("MAXIMUM", br, 1e-4, y=-450), y=-450)
    b.x += 200
    pre = _combine(b, [b.math("MULTIPLY", x, f, y=-150 * i) for i, x in enumerate(c)])
    total = None
    for i, sigma in enumerate(plan["sigmas"]):
        blur = b.nodes.new("CompositorNodeBlur")
        blur.name = blur.label = f"KK2Blender bloom level {i + 1}"
        blur.location = (b.x, -250 * i)
        _set_enum(blur.inputs["Type"], "Fast Gaussian", "FAST_GAUSS")
        size = 3.0 * float(sigma)  # Blender's Gaussian blur: sigma = size / 3
        try:
            blur.inputs["Size"].default_value = (size, size)
        except (TypeError, ValueError):
            blur.inputs["Size"].default_value = size
        b.links.new(pre, blur.inputs["Image"])
        if total is None:
            total = blur.outputs["Image"]
        else:
            add = b.nodes.new("ShaderNodeVectorMath")
            add.operation = "ADD"
            add.location = (b.x + 200, -250 * i)
            b.links.new(total, add.inputs[0])
            b.links.new(blur.outputs["Image"], add.inputs[1])
            total = add.outputs[0]
    b.x += 400
    scale = b.nodes.new("ShaderNodeVectorMath")
    scale.operation = "MULTIPLY"
    scale.name = scale.label = "KK2Blender bloom gain"
    scale.location = (b.x, -250)
    b.links.new(total, scale.inputs[0])
    scale.inputs[1].default_value = tuple(float(plan["gain"]) * plan["tint"])
    b.x += 200
    bl, _ = _separate(b, scale.outputs[0])
    out = _combine(b, [b.math("ADD", x, y, y=-150 * i) for i, (x, y) in enumerate(zip(rgb, bl))], alpha)
    b.x += 250
    return out


def _logc_encode(b: _Builder, x, y=0):
    cut, la, lb, lc, ld, le, lf = look._LOGC
    lin = _madd(b, x, le, lf, y=y)
    log = _madd(b, b.math("LOGARITHM", _madd(b, b.math("MAXIMUM", x, cut, y=y), la, lb, y=y), 10.0, y=y), lc, ld, y=y)
    above = b.math("GREATER_THAN", x, cut, y=y)
    return _madd(b, above, b.math("SUBTRACT", log, lin, y=y), lin, clamp=True, y=y)


def _srgb_encode(b: _Builder, x, y=0):
    x = b.math("MAXIMUM", x, 0.0, y=y)
    lin = b.math("MULTIPLY", x, 12.92, y=y)
    curve = _madd(b, b.math("POWER", x, 1.0 / 2.4, y=y), 1.055, -0.055, y=y)
    above = b.math("GREATER_THAN", x, 0.0031308, y=y)
    return _madd(b, above, b.math("SUBTRACT", curve, lin, y=y), lin, clamp=True, y=y)


def add_pp_grading(b: _Builder, current, cg: dict):
    """PostProcessingEffect's colour grading (the post processing stack's): post exposure, then the
    grading baked into a LUT the way the stack bakes it (look.pp_lut; look.pp_apply is the reference)."""
    lut, domain = look.pp_lut(cg)
    image = _lut_image("KK2Blender PP grading", lut)
    rgb, alpha = _separate(b, current)
    scale = 2.0 ** float(cg.get("postExposure") or 0.0)
    enc = []
    for i, c in enumerate(rgb):
        x = b.math("MULTIPLY", c, scale, y=-150 * i) if abs(scale - 1.0) > 1e-9 else c
        enc.append(_logc_encode(b, x, y=-150 * i) if domain == "logc" else _srgb_encode(b, x, y=-150 * i))
    b.x += 600
    graded = _lut_sampler(b, enc[0], enc[1], enc[2], image, lut.shape[0], y=-600)
    b.x += 500
    out, _ = _separate(b, graded)
    return _combine(b, out, alpha)


def lut_images(folder_path, look_info: dict | None) -> list:
    out = []
    for entry in (look_info or {}).get("luts") or []:
        f = entry.get("file") if isinstance(entry, dict) else None
        p = folder_path / f if (folder_path is not None and f) else None
        out.append(_load_lut(p) if p is not None and p.exists() else None)
    return out


# --- the whole tree -------------------------------------------------------------------------------

# Scene exposure before the grading, in stops; 0 leaves the render as it is. The game's grading can be
# steep (the PA-15 scene's stack and Amplify LUTs take linear 0.1 to black and 0.7 to near white), so a
# small brightness error before it shows as clipped white or crushed black after it. The PA-15 scene's
# white hair and skin came out clipped in 0.1.16 because Studio's spot light lit xukmi's shaders, which
# the game's don't (0.1.19 leaves spot lights off the characters, toon_lights.link_characters): with that
# fixed, frame 1 at 0 matches an in-game screenshot of the same shot on skin, hair and clothes within a
# few levels, and -1 (the default for a while in 0.1.17's work) made them grey and pink. The import
# option stays for scenes that need it.
DEFAULT_EXPOSURE = 0.0


def apply(effects: dict | None, extra_bloom: float = 0.0, folder=None, frame_start: int = 1, log=print, mist: bool = True,
          vignette: bool = False, exposure: float = DEFAULT_EXPOSURE):
    """Builds the compositor group for the scene. `extra_bloom` is the lighting preset's own bloom,
    used when Studio's bloom is off. `folder` (an ExportFolder) brings the 0.1.8 per-frame look.
    `mist` False leaves Studio's fog out (a volumetric fog takes its place). `vignette` keeps the
    scene's vignettes (Studio's and the post processing stack's); off by default: the ellipse the
    compositor draws for them darkens the frame's edges much more than the game's, a hard dark oval
    where the game shows a barely visible falloff (user, 2026-12-19: drop it). `exposure` (stops)
    scales the render before everything else (DEFAULT_EXPOSURE)."""
    scene = bpy.context.scene
    effects = effects or {}
    ch = look.channels(folder.scene_tracks) if folder is not None else None
    look_info = folder.scene.get("look") if folder is not None else None
    pp, pp_notes = look.post_processing(look_info)
    for n in pp_notes:
        log(n)
    bloom = _enabled(effects, "bloom")
    fog = _enabled(effects, "fog") if mist else None
    keep_vignette = vignette
    vignette = _enabled(effects, "vignette") if keep_vignette else None
    if not keep_vignette and (_enabled(effects, "vignette") or pp.get("Vignette")):
        log("vignette left out (the import option Scene vignette keeps it)")
    images = lut_images(folder.path, look_info) if folder is not None else []
    weights = identity = None
    if ch is not None and images:
        weights, identity = look.lut_weights(ch, len(images))
    beams = look.sun_beams(ch) if ch is not None else None
    pp_lut = None
    cg = pp.get("ColorGrading") or {}
    lut_ref = cg.get("ldrLut") if isinstance(cg.get("ldrLut"), dict) else None
    if lut_ref is not None and folder is not None and float(cg.get("ldrLutContribution") or 0) > 0:
        idx = int(lut_ref.get("lut", -1))
        if 0 <= idx < len(images) and images[idx] is not None:
            pp_lut = (idx, float(cg.get("ldrLutContribution") or 0))
    wanted = (bloom or fog or vignette or extra_bloom > 0 or beams is not None
              or any(k != "Vignette" or keep_vignette for k in pp)
              or (weights is not None and np.any(weights > 1e-6)))
    if not wanted:
        if getattr(scene, "compositing_node_group", None) is not None and scene.compositing_node_group.name == GROUP_NAME:
            scene.compositing_node_group = None
        return None

    old = bpy.data.node_groups.get(GROUP_NAME)
    if old is not None:
        bpy.data.node_groups.remove(old)
    tree = bpy.data.node_groups.new(GROUP_NAME, "CompositorNodeTree")
    tree.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    b = _Builder(tree, frame_start)
    nodes, links = tree.nodes, tree.links
    if fog:
        bpy.context.view_layer.use_pass_mist = True
    layers = nodes.new("CompositorNodeRLayers")
    layers.location = (-600, 0)
    out = nodes.new("NodeGroupOutput")
    current = layers.outputs["Image"]
    if abs(float(exposure)) > 1e-6:
        current = _exposure(b, current, float(exposure))

    if fog:
        world = scene.world or bpy.data.worlds.new("KK2Blender World")
        scene.world = world
        ms = world.mist_settings
        ms.start = float(fog.get("start", 0.0))
        ms.depth = max(float(fog.get("height", 10.0)) * 4.0, 5.0)
        ms.falloff = "QUADRATIC"
        mist = layers.outputs.get("Mist")
        if mist is not None:
            mix = b.node("ShaderNodeMix")
            mix.data_type = "RGBA"
            color = fog.get("color", [0.5, 0.5, 0.5, 1.0])
            links.new(mist, mix.inputs[0])
            links.new(current, mix.inputs[6])
            mix.inputs[7].default_value = (*look.srgb_to_linear(color[:3]), 1.0)
            current = mix.outputs[2]
            b.x += 250

    # The order is the game's: the post processing stack draws first (its command buffer runs before
    # the camera's image effects): chromatic aberration, bloom, vignette, then its colour grading;
    # then the image effects in component order (Studio's bloom, Amplify Color, sun shafts, vignette).
    pc = pp.get("ChromaticAberration")
    if pc:
        lens = b.node("CompositorNodeLensdist")
        lens.inputs["Dispersion"].default_value = min(max(float(pc.get("intensity") or 0.0), 0.0) * 0.05, 1.0)
        links.new(current, lens.inputs["Image"])
        current = lens.outputs["Image"]
        b.x += 250

    strength = 0.0
    threshold = 1.0
    tint = None
    pp_bloom = False
    if bloom:
        strength = max(float(bloom.get("intensity", 0.5)), 0.0) * 0.6
        threshold = float(bloom.get("threshold", 0.9))
    # PostProcessingEffect's bloom is drawn as the stack draws it (add_pp_bloom), before its grading;
    # Studio's bloom keeps its glare stand-in after the grading only when the stack's isn't on (one
    # glare used to stand in for the stronger of the two).
    pb = pp.get("Bloom")
    w = int(scene.render.resolution_x * scene.render.resolution_percentage / 100)
    h = int(scene.render.resolution_y * scene.render.resolution_percentage / 100)
    bloom_plan = look.pp_bloom_plan(pb, w, h) if pb else None
    if bloom_plan is not None:
        pp_bloom = True
        strength = 0.0
    if strength <= 0 and extra_bloom > 0 and not pp_bloom:
        strength, threshold = extra_bloom, 0.95

    def add_bloom(current):
        glare = b.node("CompositorNodeGlare")
        _set_enum(glare.inputs["Type"], "Bloom", "BLOOM")
        glare.inputs["Threshold"].default_value = threshold
        glare.inputs["Strength"].default_value = min(strength, 1.0)
        if tint is not None:
            glare.inputs["Tint"].default_value = (*look.srgb_to_linear(tint), 1.0)
        if bloom and "Size" in glare.inputs:
            glare.inputs["Size"].default_value = min(max(float(bloom.get("blur", 0.5)), 0.1), 1.0)
        links.new(current, glare.inputs["Image"])
        b.x += 250
        return glare.outputs["Image"]

    if bloom_plan is not None:
        current = add_pp_bloom(b, current, bloom_plan)

    pv = pp.get("Vignette") if keep_vignette else None
    if pv:
        mask = b.node("CompositorNodeEllipseMask", y=-250)
        smooth = float(pv.get("smoothness") or 0.2)
        mask.inputs["Size"].default_value = (max(1.4 - float(pv.get("intensity") or 0.45), 0.2),) * 2
        blur = nodes.new("CompositorNodeBlur")
        blur.location = (b.x + 150, -250)
        blur.inputs["Size"].default_value = (300 * smooth, 300 * smooth)
        links.new(mask.outputs["Mask"], blur.inputs["Image"])
        inv = b.math("SUBTRACT", 1.0, blur.outputs["Image"], clamp=True, y=-250)
        mix = nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        mix.location = (b.x + 300, 0)
        links.new(inv, mix.inputs[0])
        links.new(current, mix.inputs[6])
        c = pv.get("color") if isinstance(pv.get("color"), list) else [0, 0, 0, 1]
        mix.inputs[7].default_value = (*look.srgb_to_linear(c[:3]), 1.0)
        current = mix.outputs[2]
        b.x += 450

    grade_on = grading_wanted(scene)
    if cg and look.pp_grading_mode(cg) != "EXTERNAL":
        before = current
        current = add_pp_grading(b, current, cg)
        if pp_lut is not None and look.pp_grading_mode(cg) == "LDR":
            n = len(look.get(ch, "ace_lut")) if ch is not None else scene.frame_end - scene.frame_start + 1
            w = np.zeros((n, len(images)))
            w[:, pp_lut[0]] = pp_lut[1]
            current = add_grading(b, current, images, w, np.full(n, 1.0 - pp_lut[1]))
        current = _grading_switch(b, before, current, grade_on)

    if strength > 0 and not pp_bloom:
        current = add_bloom(current)

    if weights is not None:
        # Amplify multiplies by its exposure only in its HDR passes (an HDR camera).
        ace = (look_info or {}).get("ace_component") or {}
        exposure = look.get(ch, "ace_exposure", 1.0) if ch is not None and ace.get("hdr", True) else None
        before = current
        current = add_grading(b, current, images, weights, identity, exposure=exposure)
        current = _grading_switch(b, before, current, grade_on)

    if beams is not None:
        # SunShafts: radial blur of the bright parts from the sun's screen point (look.sun_beams).
        glare = b.node("CompositorNodeGlare")
        glare.name = glare.label = "KK2Blender sun shafts"
        _set_enum(glare.inputs["Type"], "Sun Beams")
        b.key(glare.inputs["Threshold"], beams["threshold"])
        b.key(glare.inputs["Strength"], beams["strength"])
        b.key(glare.inputs["Size"], beams["size"])
        b.key(glare.inputs["Sun Position"], beams["x"], index=0)
        b.key(glare.inputs["Sun Position"], beams["y"], index=1)
        col = look.srgb_to_linear(beams["color"])
        for i in range(3):
            b.key(glare.inputs["Tint"], col[:, i], index=i)
        links.new(current, glare.inputs["Image"])
        current = glare.outputs["Image"]
        b.x += 250

    if vignette:
        mask = b.node("CompositorNodeEllipseMask", y=-250)
        mask.inputs["Size"].default_value = (1.25, 1.25)
        blur = nodes.new("CompositorNodeBlur")
        blur.location = (b.x + 150, -250)
        try:
            blur.inputs["Size"].default_value = (200, 200)
        except (TypeError, ValueError):
            blur.inputs["Size"].default_value = 200
        links.new(mask.outputs["Mask"], blur.inputs["Image"])
        mix = nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        mix.blend_type = "MULTIPLY"
        mix.location = (b.x + 300, 0)
        mix.inputs[0].default_value = 0.6
        links.new(current, mix.inputs[6])
        links.new(blur.outputs["Image"], mix.inputs[7])
        current = mix.outputs[2]
        b.x += 450

    out.location = (b.x + 200, 0)
    links.new(current, out.inputs[0])
    scene.compositing_node_group = tree
    return tree


GRADING_SWITCH = "KK2Blender grading"   # name prefix of the switches that take the grading in or out


def grading_wanted(scene) -> bool:
    """Whether the lighting preset in use keeps the export's colour grading (lighting.Preset.grading)."""
    from . import lighting
    preset = lighting.PRESETS.get(scene.get("kk2b_lighting", "studio"))
    return True if preset is None else bool(preset.grading)


def _grading_switch(b: _Builder, ungraded, graded, on: bool):
    """A Switch between the image before and after a grading step: exact, so with the grading on the
    image is what it was without the switch. set_grading flips it with the lighting preset."""
    try:
        sw = b.node("CompositorNodeSwitch")
    except RuntimeError:
        return graded
    sw.name = sw.label = f"{GRADING_SWITCH} {len([n for n in b.nodes if n.name.startswith(GRADING_SWITCH)])}"
    links = b.links
    off_in = sw.inputs.get("Off") or sw.inputs[1]
    on_in = sw.inputs.get("On") or sw.inputs[2]
    links.new(ungraded, off_in)
    links.new(graded, on_in)
    _set_switch(sw, on)
    b.x += 250
    return sw.outputs[0]


def _set_switch(sw, on: bool):
    sock = sw.inputs.get("Switch")
    if sock is not None and not sock.is_linked:
        sock.default_value = bool(on)
    elif hasattr(sw, "check"):
        sw.check = bool(on)


def set_grading(scene, on: bool) -> int:
    """Takes the export's colour grading in or out of the scene's effects (the lighting presets that
    aren't the game's leave it out). Returns the switches set."""
    tree = getattr(scene, "compositing_node_group", None)
    if tree is None or tree.name != GROUP_NAME:
        return 0
    n = 0
    for node in tree.nodes:
        if node.name.startswith(GRADING_SWITCH):
            _set_switch(node, on)
            n += 1
    return n


def _exposure(b: _Builder, current, stops: float):
    """The colour times 2^stops, alpha kept."""
    rgb, alpha = _separate(b, current)
    scale = 2.0 ** stops
    out = _combine(b, [b.math("MULTIPLY", c, scale, y=-150 * i) for i, c in enumerate(rgb)], alpha)
    b.x += 250
    return out


def apply_ambient_occlusion(effects: dict | None, folder=None):
    """Studio's SSAO (or PostProcessingEffect's): EEVEE's raytraced fast GI gives the contact shadows."""
    ao = _enabled(effects or {}, "ao")
    pp, _ = look.post_processing(folder.scene.get("look") if folder is not None else None)
    pao = pp.get("AmbientOcclusion")
    e = bpy.context.scene.eevee
    if (ao or pao) and hasattr(e, "use_fast_gi"):
        e.use_fast_gi = True
        radius = float(ao.get("radius", 0.5)) if ao else float(pao.get("radius") or 0.5)
        e.fast_gi_distance = max(radius, 0.1)


def apply_camera_post(camera, folder):
    """PostProcessingEffect's depth of field (f-stop and focus distance as Unity's physical camera has
    them) and motion blur (shutter angle)."""
    pp, _ = look.post_processing(folder.scene.get("look") if folder is not None else None)
    scene = bpy.context.scene
    dof = pp.get("DepthOfField")
    if dof and camera is not None:
        camera.data.dof.use_dof = True
        camera.data.dof.aperture_fstop = float(np.clip(float(dof.get("aperture") or 5.6), 0.1, 64))
        camera.data.dof.focus_distance = max(float(dof.get("focusDistance") or 10.0), 0.01)
    mb = pp.get("MotionBlur")
    if mb:
        scene.render.use_motion_blur = True
        scene.render.motion_blur_shutter = float(np.clip(float(mb.get("shutterAngle") or 270) / 360.0, 0.01, 2.0))
