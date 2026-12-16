"""Studio's scene effects in Blender: one compositor node group (Blender 5's scene.compositing_node_group)
for fog, bloom, sun shafts, vignette and colour grading, plus the camera's depth of field and EEVEE
settings. The Unity effects and Blender's don't share units, so most values are mapped to look alike
rather than converted exactly; the colour grading is the exception: it samples the game's own LUTs the
way Amplify Color does (look.lut_lookup is the reference it is tested against).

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


def _lut_sampler(b: _Builder, r, g, bl, image, size: int, y: int):
    """The colour of (r, g, b) (sRGB, 0..1) in a strip LUT: Amplify's Standard sampling."""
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


def add_grading(b: _Builder, current, images: list, weights: np.ndarray, identity: np.ndarray):
    """Weighted mix of the picture graded by each LUT and of the picture as it is (weights per frame,
    summing to 1), done on sRGB values as Amplify does in KK's gamma space."""
    if not images or not np.any(weights > 1e-6):
        return current
    to_srgb = b.nodes.new("CompositorNodeConvertColorSpace")
    to_srgb.location = (b.x, 0)
    to_srgb.from_color_space, to_srgb.to_color_space = "scene_linear", "sRGB"
    b.links.new(current, to_srgb.inputs["Image"])
    b.x += 200
    sep = b.nodes.new("CompositorNodeSeparateColor")
    sep.location = (b.x, 0)
    b.links.new(to_srgb.outputs["Image"], sep.inputs["Image"])
    b.x += 200
    r, g, bl = (b.math("MULTIPLY", sep.outputs[c], 1.0, clamp=True) for c in ("Red", "Green", "Blue"))
    acc = to_srgb.outputs["Image"]
    running = np.asarray(identity, dtype=np.float64).copy()
    for i, image in enumerate(images):
        w = weights[:, i]
        if image is None or not np.any(w > 1e-6):
            continue
        running = running + w
        factor = np.where(running > 1e-9, w / np.maximum(running, 1e-9), 0.0)
        size = int(image.size[1]) if image.size[1] else 32
        graded = _lut_sampler(b, r, g, bl, image, size, y=-400 * (i + 1))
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
    back = b.nodes.new("CompositorNodeConvertColorSpace")
    back.location = (b.x, 0)
    back.from_color_space, back.to_color_space = "sRGB", "scene_linear"
    b.links.new(acc, back.inputs["Image"])
    b.x += 250
    return back.outputs["Image"]


def lut_images(folder_path, look_info: dict | None) -> list:
    out = []
    for entry in (look_info or {}).get("luts") or []:
        f = entry.get("file") if isinstance(entry, dict) else None
        p = folder_path / f if (folder_path is not None and f) else None
        out.append(_load_lut(p) if p is not None and p.exists() else None)
    return out


# --- the whole tree -------------------------------------------------------------------------------

def apply(effects: dict | None, extra_bloom: float = 0.0, folder=None, frame_start: int = 1, log=print, mist: bool = True):
    """Builds the compositor group for the scene. `extra_bloom` is the lighting preset's own bloom,
    used when Studio's bloom is off. `folder` (an ExportFolder) brings the 0.1.8 per-frame look.
    `mist` False leaves Studio's fog out (a volumetric fog takes its place)."""
    scene = bpy.context.scene
    effects = effects or {}
    ch = look.channels(folder.scene_tracks) if folder is not None else None
    look_info = folder.scene.get("look") if folder is not None else None
    pp, pp_notes = look.post_processing(look_info)
    for n in pp_notes:
        log(n)
    bloom = _enabled(effects, "bloom")
    fog = _enabled(effects, "fog") if mist else None
    vignette = _enabled(effects, "vignette")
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
    wanted = (bloom or fog or vignette or extra_bloom > 0 or beams is not None or pp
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

    strength = 0.0
    threshold = 1.0
    tint = None
    if bloom:
        strength = max(float(bloom.get("intensity", 0.5)), 0.0) * 0.6
        threshold = float(bloom.get("threshold", 0.9))
    pb = pp.get("Bloom")
    if pb:
        s = min(max(float(pb.get("intensity") or 0.0), 0.0) * 0.1, 1.0)
        if s > strength:
            strength, threshold = s, float(pb.get("threshold") or 1.0)
            c = pb.get("color")
            tint = list(c)[:3] if isinstance(c, list) else None
    if strength <= 0 and extra_bloom > 0:
        strength, threshold = extra_bloom, 0.95
    if strength > 0:
        glare = b.node("CompositorNodeGlare")
        _set_enum(glare.inputs["Type"], "Bloom", "BLOOM")
        glare.inputs["Threshold"].default_value = threshold
        glare.inputs["Strength"].default_value = min(strength, 1.0)
        if tint is not None:
            glare.inputs["Tint"].default_value = (*look.srgb_to_linear(tint), 1.0)
        if bloom and "Size" in glare.inputs:
            glare.inputs["Size"].default_value = min(max(float(bloom.get("blur", 0.5)), 0.1), 1.0)
        links.new(current, glare.inputs["Image"])
        current = glare.outputs["Image"]
        b.x += 250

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

    pv = pp.get("Vignette")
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

    pc = pp.get("ChromaticAberration")
    if pc:
        lens = b.node("CompositorNodeLensdist")
        lens.inputs["Dispersion"].default_value = min(max(float(pc.get("intensity") or 0.0), 0.0) * 0.05, 1.0)
        links.new(current, lens.inputs["Image"])
        current = lens.outputs["Image"]
        b.x += 250

    if weights is not None:
        current = add_grading(b, current, images, weights, identity)
    if cg:
        # PostProcessingEffect's colour grading: filter, saturation and contrast (their -100..100 sliders).
        sat = float(cg.get("saturation") or 0.0)
        con = float(cg.get("contrast") or 0.0)
        filt = cg.get("colorFilter")
        if isinstance(filt, list) and any(abs(float(v) - 1.0) > 1e-3 for v in filt[:3]):
            mix = b.node("ShaderNodeMix")
            mix.data_type, mix.blend_type = "RGBA", "MULTIPLY"
            mix.inputs[0].default_value = 1.0
            links.new(current, mix.inputs[6])
            mix.inputs[7].default_value = (*look.srgb_to_linear(filt[:3]), 1.0)
            current = mix.outputs[2]
            b.x += 200
        if abs(sat) > 1e-3:
            hs = b.node("CompositorNodeHueSat")
            hs.inputs["Saturation"].default_value = max(1.0 + sat / 100.0, 0.0)
            links.new(current, hs.inputs["Image"])
            current = hs.outputs["Image"]
            b.x += 200
        if abs(con) > 1e-3:
            bc = b.node("CompositorNodeBrightContrast")
            bc.inputs["Contrast"].default_value = con
            links.new(current, bc.inputs["Image"])
            current = bc.outputs["Image"]
            b.x += 200
        if pp_lut is not None:
            n = len(look.get(ch, "ace_lut")) if ch is not None else scene.frame_end - scene.frame_start + 1
            w = np.zeros((n, len(images)))
            w[:, pp_lut[0]] = pp_lut[1]
            current = add_grading(b, current, images, w, np.full(n, 1.0 - pp_lut[1]))
        exp = float(cg.get("postExposure") or 0.0)
        if abs(exp) > 1e-4:
            scene.view_settings.exposure += exp

    out.location = (b.x + 200, 0)
    links.new(current, out.inputs[0])
    scene.compositing_node_group = tree
    return tree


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
