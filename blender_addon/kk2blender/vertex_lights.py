"""Studio's lights on the characters as the game draws them: the character light's toon split, and
the point and spot lights on xukmi's shaders ("KKShadersPlus").

KKBP's Light Dark materials show the game's own bake: the material rendered in the game lit by a lone
white directional light (the exporter's `LightBaker`), and in shadow. Blender's lights only decide which
of the two shows, so a coloured Studio light, which tints the characters in the game, is lost.

xukmi's shaders, which most modded cards use (`_DisablePointLights` off), take up to four of the scene's
point lights through Unity's per-object vertex light slots: each light's colour, ramped by the light's
N.L, is added to the main light colour before the shading term, i.e. the drawn colour is the shaded
diffuse times

    (main light + sum(light colour * ramp(N.L) * in range) * ramp(lights' strength)) * 0.6 + custom ambient

(KKPVertexLights.cginc and the *VertFrag.cginc files of xukmi/KKShadersPlus, MIT; this is a
re-implementation of the behaviour in Blender nodes, no code is copied). Unity's attenuation
1 / (1 + 25 d^2 / range^2) only gates the light (`smoothstep(0.04, 0.041, atten)`), so a light reaches
everything within its range at full strength. Unity fills the vertex slots with point lights only (a
spot light that isn't drawn per pixel goes to the spherical harmonics, which xukmi's shaders don't read,
and they have no per-pixel pass for extra lights), so Studio's spot lights don't light these materials.
Before 0.1.17 the add-on put spot lights in the slots too: the PA-15 scene's white spot light nearly
doubled every lit xukmi surface, and white hair and pale skin clipped to white after the grading.

The bake had a white main light of intensity 1 and no other light, so the game's colour on a frame is
the bake times

    shading / bake shading = 1 + 0.6 (main light - 1 + vertex lights) / (0.6 + custom ambient)

which this module draws with a node group in front of the Light and Dark textures of every xukmi
material. The lights reach the materials through the scene's custom properties (`kk2b_vl<i>_*`, keyed
per frame from the bake), read with View Layer Attribute nodes, so moving or animated lights cost no
shader recompile. A scene without the properties reads zeros, which leaves the materials as they were.

The toon split. KKBP picks the light or the dark bake where Blender's lights, the world included, light
a grey diffuse past a threshold. The lighting presets' world alone passes it everywhere, so nothing ever
showed the dark bake (flat, shadowless characters). The game splits on its character light only:
ramp(saturate(N.L) + the vertex lights' strength). The add-on draws that split from Studio's
character light (`kk2b_main_dir`, the direction to it, keyed from the bake) and feeds the result to
both of KKBP's inputs, so its own threshold no longer matters; with `kk2b_main_on` 0 (no character
light in the export) KKBP's split stays. Eyes, eyebrows, eyelines, tears, teeth and the nose line
keep KKBP's (the game draws them unshaded or with their own rules).

The split is off (`TOON_SPLIT`): Studio's character light as the bake records it shines from behind
what the camera sees in the PA-15 audit scene, while the game shows those surfaces lit, so the game
evidently aims the character light some other way (relative to the camera); drawn from the recorded
direction the split put the dark bake on the lit side. It stays here, tested, until that is known.
"""

from __future__ import annotations

import numpy as np

GROUP = "KK2Blender Studio lights (xukmi)"
NODE = "kk2b vertex lights"
SLOTS = 4                     # Unity's vertex light slots (unity_4LightPos*)
MAIN = "kk2b_vl_main"         # main (character) light colour minus the bake's white, linear
MAIN_DIR = "kk2b_main_dir"    # direction to the character light, Blender world space
MAIN_ON = "kk2b_main_on"      # 1 where the export has the character light
PROPS = ("pos", "col", "atten")
# KK's character ramp (_RampG) as the add-on approximates it (the game's texture isn't exported): a soft
# step around N.L 0.3.
RAMP_FROM, RAMP_TO = 0.25, 0.35
TOON_SPLIT = False            # see the module notes
GATE = 0.04                   # xukmi lights a pixel while Unity's attenuation is above this


def prop(slot: int, what: str) -> str:
    return f"kk2b_vl{slot}_{what}"


def srgb_to_linear(c):
    c = np.clip(np.asarray(c, dtype=np.float64), 0.0, None)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def unity_atten0(range_) -> np.ndarray:
    """Unity's unity_4LightAtten0 for a light's range (the legacy quadratic falloff)."""
    r = np.clip(np.asarray(range_, dtype=np.float64), 1e-3, None)
    return 25.0 / (r * r)


def takes_point_lights(shader: str | None, floats: dict | None) -> bool:
    """Whether a game material draws Unity's vertex lights: xukmi's shaders unless
    `_DisablePointLights` is on. KK's own shaders draw only the main light."""
    if not shader or not shader.startswith("xukmi/"):
        return False
    return float((floats or {}).get("_DisablePointLights", 0.0)) < 0.5


TOON_SKIP_ROLES = {"eye_l", "eye_r", "eye_white", "eyebrow", "eyeline_upper", "eyeline_lower", "eyeline_shadow",
                   "tears", "teeth", "tongue", "nose_line"}


def takes_toon(shader: str | None, role: str | None) -> bool:
    """Whether the add-on draws the game's toon split on a material (see the module notes)."""
    if role in TOON_SKIP_ROLES:
        return False
    low = (shader or "").lower()
    return not any(k in low for k in ("eye", "nose", "glasses", "tear", "mayuge"))


def main_dir(data: np.ndarray) -> np.ndarray:
    """(frames, 3) direction to a baked Unity directional light, in Blender's world: Unity lights shine
    down their +Z."""
    from . import space
    m = space.rows_to_matrices(np.asarray(data, dtype=np.float64)[:, :12])
    # Unity's local +Z in Unity's world, then into Blender's (a column of C M C^T would be the light's
    # Unity +Y after the axis swap, not its forward).
    fwd = (space.UNITY_TO_BLENDER @ m[:, :3, 2].T).T
    n = np.linalg.norm(fwd, axis=1, keepdims=True)
    return -fwd / np.where(n > 0, n, 1.0)


def custom_ambient(colors: dict | None) -> float:
    """xukmi's `_CustomAmbient` (a [Gamma] colour, KK's default 0.666) as the linear grey the shading
    adds; the brightest channel stands for a tinted one."""
    c = (colors or {}).get("_CustomAmbient")
    if c is None:
        c = (0.666666, 0.666666, 0.666666)
    return float(np.max(srgb_to_linear(np.asarray(c, dtype=np.float64)[:3])))


def light_rows(data: np.ndarray) -> dict:
    """Per-frame values of one baked Unity light (staging.build_lights' rows: 12 matrix values, colour,
    intensity, range, spot angle, enabled) as the vertex light slot shows them: `col` the linear
    colour times intensity (0 while off), `atten` Unity's attenuation constant."""
    data = np.asarray(data, dtype=np.float64)
    on = np.nan_to_num(data[:, 18]) > 0.5 if data.shape[1] > 18 else np.ones(len(data), dtype=bool)
    col = srgb_to_linear(data[:, 12:15]) * np.nan_to_num(data[:, 15])[:, None] * on[:, None]
    return {"col": col, "atten": unity_atten0(np.nan_to_num(data[:, 16], nan=10.0))}


def takes_slot(meta: dict) -> bool:
    """Whether a baked light can sit in Unity's vertex light slots: Studio's and the map's point lights
    (Unity puts no spot or directional light there)."""
    return meta.get("type", "point") == "point" and meta.get("owner") in ("studio_light", "map")


def pick_slots(lights: list[dict], slots: int = SLOTS) -> list[dict]:
    """The lights Unity puts in the vertex slots: the brightest (by colour times intensity over the
    clip) first, at most four."""
    def strength(light):
        return float(np.max(np.nan_to_num(light["col"]).sum(axis=1))) if len(light["col"]) else 0.0
    return sorted([l for l in lights if strength(l) > 0.0], key=strength, reverse=True)[:slots]


def ramp(x) -> np.ndarray:
    """The add-on's stand-in for KK's toon ramp (smoothstep from RAMP_FROM to RAMP_TO)."""
    t = np.clip((np.asarray(x, dtype=np.float64) - RAMP_FROM) / (RAMP_TO - RAMP_FROM), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def factor(normal, position, lights, main_delta, ambient, to_main=None):
    """Reference for the node group: the colour factor on the bake at one surface point, and with
    `to_main` (direction to the character light) also the toon split (factor, toon).
    lights: [(pos (3,), col (3,), atten0)], main_delta: main light colour minus white (3,)."""
    n = np.asarray(normal, dtype=np.float64)
    p = np.asarray(position, dtype=np.float64)
    total = np.zeros(3)
    strength = 0.0
    for pos, col, k in lights:
        d = np.asarray(pos, dtype=np.float64) - p
        dist2 = max(float(d @ d), 1e-4)
        ndl = float(n @ (d / np.sqrt(dist2)))
        atten = 1.0 / (1.0 + k * dist2)
        gate = 1.0 if atten > GATE else 0.0
        col = np.asarray(col, dtype=np.float64)
        total += col * float(ramp(max(ndl, 0.0))) * gate
        strength += float(np.clip(np.max(col * ndl * atten), 0.0, 1.0))
    vertex = total * float(ramp(strength))
    f = 1.0 + 0.6 * (np.asarray(main_delta, dtype=np.float64) + vertex) / (0.6 + ambient)
    if to_main is None:
        return f
    lambert = float(np.clip(n @ np.asarray(to_main, dtype=np.float64), 0.0, 1.0)) + strength
    return f, float(ramp(lambert))


# --- Blender side ---------------------------------------------------------------------------------

def _group():
    import bpy
    tree = bpy.data.node_groups.get(GROUP)
    if tree is not None:
        return tree
    tree = bpy.data.node_groups.new(GROUP, "ShaderNodeTree")
    tree.interface.new_socket("Custom ambient", in_out="INPUT", socket_type="NodeSocketFloat")
    tree.interface.new_socket("Factor", in_out="OUTPUT", socket_type="NodeSocketColor")
    tree.interface.new_socket("Toon", in_out="OUTPUT", socket_type="NodeSocketFloat")
    tree.interface.new_socket("On", in_out="OUTPUT", socket_type="NodeSocketFloat")
    nodes, links = tree.nodes, tree.links
    gin = nodes.new("NodeGroupInput")
    gout = nodes.new("NodeGroupOutput")
    geo = nodes.new("ShaderNodeNewGeometry")

    def math(op, a, b=None, clamp=False):
        n = nodes.new("ShaderNodeMath")
        n.operation = op
        n.use_clamp = clamp
        for i, v in enumerate((a, b)):
            if v is None:
                continue
            if isinstance(v, (int, float)):
                n.inputs[i].default_value = float(v)
            else:
                links.new(v, n.inputs[i])
        return n.outputs[0]

    def vmath(op, a, b=None, scale=None):
        n = nodes.new("ShaderNodeVectorMath")
        n.operation = op
        for i, v in enumerate((a, b)):
            if v is None:
                continue
            if isinstance(v, (tuple, list)):
                n.inputs[i].default_value = v
            else:
                links.new(v, n.inputs[i])
        if scale is not None:
            if isinstance(scale, (int, float)):
                n.inputs["Scale"].default_value = float(scale)
            else:
                links.new(scale, n.inputs["Scale"])
        return n.outputs["Value"] if op in ("DOT_PRODUCT", "LENGTH", "DISTANCE") else n.outputs["Vector"]

    def attr(name, socket):
        n = nodes.new("ShaderNodeAttribute")
        n.attribute_type = "VIEW_LAYER"
        n.attribute_name = name
        return n.outputs[socket]

    def toon(x):
        n = nodes.new("ShaderNodeMapRange")
        n.interpolation_type = "SMOOTHSTEP"
        n.inputs["From Min"].default_value = RAMP_FROM
        n.inputs["From Max"].default_value = RAMP_TO
        links.new(x, n.inputs["Value"])
        return n.outputs["Result"]

    # Unity lights the mesh's own normal; Blender's faces the viewer on a back face, so undo that.
    flip = math("SUBTRACT", 1.0, math("MULTIPLY", geo.outputs["Backfacing"], 2.0))
    normal = vmath("SCALE", geo.outputs["Normal"], scale=flip)
    total = None
    strength = None
    for i in range(SLOTS):
        d = vmath("SUBTRACT", attr(prop(i, "pos"), "Vector"), geo.outputs["Position"])
        dist2 = math("MAXIMUM", vmath("DOT_PRODUCT", d, d), 1e-4)
        ndl = vmath("DOT_PRODUCT", normal, vmath("NORMALIZE", d))
        atten = math("DIVIDE", 1.0, math("ADD", 1.0, math("MULTIPLY", attr(prop(i, "atten"), "Fac"), dist2)))
        gate = math("GREATER_THAN", atten, GATE)
        col = attr(prop(i, "col"), "Vector")
        lit = math("MULTIPLY", toon(math("MAXIMUM", ndl, 0.0)), gate)
        term = vmath("SCALE", col, scale=lit)
        total = term if total is None else vmath("ADD", total, term)
        # saturate(max channel of colour * N.L * attenuation)
        sc = vmath("SCALE", col, scale=math("MULTIPLY", ndl, atten))
        sep = nodes.new("ShaderNodeSeparateXYZ")
        links.new(sc, sep.inputs[0])
        peak = math("MAXIMUM", math("MAXIMUM", sep.outputs[0], sep.outputs[1]), sep.outputs[2], clamp=True)
        strength = peak if strength is None else math("ADD", strength, peak)
    vertex = vmath("SCALE", total, scale=toon(strength))
    light = vmath("ADD", attr(MAIN, "Vector"), vertex)
    k = math("DIVIDE", 0.6, math("ADD", 0.6, gin.outputs["Custom ambient"]))
    out = vmath("ADD", (1.0, 1.0, 1.0), vmath("SCALE", light, scale=k))
    links.new(out, gout.inputs["Factor"])
    lambert = math("ADD", math("MAXIMUM", vmath("DOT_PRODUCT", normal, attr(MAIN_DIR, "Vector")), 0.0, clamp=True), strength)
    links.new(toon(lambert), gout.inputs["Toon"])
    links.new(math("GREATER_THAN", attr(MAIN_ON, "Fac"), 0.5), gout.inputs["On"])
    return tree


def apply_to_material(mat, ambient: float, tint: bool = True, toon: bool = True) -> bool:
    """Puts the group in front of the Light and Dark inputs of a KKBP Light Dark material: `tint` the
    lights' colour factor on both bakes (xukmi), `toon` the game's light/dark split fed to both inputs."""
    tree = mat.node_tree
    if tree is None or tree.nodes.get(NODE) is not None or not (tint or toon):
        return False
    shader = tree.nodes.get("shader")
    if shader is None or shader.type != "GROUP" or "Light" not in shader.inputs or "Dark" not in shader.inputs:
        return False
    light_in, dark_in = shader.inputs["Light"], shader.inputs["Dark"]
    if not (light_in.is_linked and dark_in.is_linked):
        return False
    x, y = shader.location.x, shader.location.y
    group = tree.nodes.new("ShaderNodeGroup")
    group.node_tree = _group()
    group.name = group.label = NODE
    group.inputs["Custom ambient"].default_value = float(ambient)
    group.location = (x - 700, y + 300)

    def mix(name, a, b, fac, blend="MIX", at=(0, 0)):
        n = tree.nodes.new("ShaderNodeMix")
        n.data_type = "RGBA"
        n.blend_type = blend
        n.name = n.label = f"{NODE} {name}"
        n.location = (x - 500 + at[0], y + at[1])
        if isinstance(fac, (int, float)):
            n.inputs["Factor"].default_value = float(fac)
        else:
            tree.links.new(fac, n.inputs["Factor"])
        tree.links.new(a, n.inputs["A"])
        tree.links.new(b, n.inputs["B"])
        return n.outputs["Result"]

    light, dark = light_in.links[0].from_socket, dark_in.links[0].from_socket
    if tint:
        light = mix("Light", light, group.outputs["Factor"], 1.0, "MULTIPLY", (0, 150))
        dark = mix("Dark", dark, group.outputs["Factor"], 1.0, "MULTIPLY", (0, -150))
    if toon:
        split = mix("Toon", dark, light, group.outputs["Toon"], at=(180, 0))
        light = mix("Toon light", light, split, group.outputs["On"], at=(360, 150))
        dark = mix("Toon dark", dark, split, group.outputs["On"], at=(360, -150))
    tree.links.new(light, light_in)
    tree.links.new(dark, dark_in)
    return True


def apply_character(parts, bundle, log=print) -> int:
    """The game's light on every KKBP material of a character (see the module notes)."""
    from . import outlines
    info = {m.id: m for m in getattr(bundle, "materials", ())}
    tinted = shaded = 0
    seen = set()
    for obj in parts:
        if obj.type != "MESH":
            continue
        for mat in obj.data.materials:
            if mat is None or id(mat) in seen or outlines.is_outline(mat):
                continue
            seen.add(id(mat))
            m = info.get(mat.get("kkbp_id"))
            if m is None:
                continue
            tint = takes_point_lights(m.shader, m.floats)
            toon = TOON_SPLIT and takes_toon(m.shader, getattr(m, "role", None))
            try:
                if apply_to_material(mat, custom_ambient(m.colors), tint, toon):
                    tinted += tint
                    shaded += toon
            except Exception as e:  # a look match; never lose the character over it
                log(f"Studio lights not wired on {mat.name}: {e}")
    if shaded:
        log(f"the game's character light shades {shaded} material(s)")
    if tinted:
        log(f"Studio's point lights reach {tinted} xukmi material(s)")
    return tinted + shaded


def key_scene(scene, tracks, frame_start: int, log=print) -> int:
    """Keys the vertex light slots and the main light on the scene from the bake's lights: Studio's and
    the map's point and spot lights, and Studio's character light. Returns the slots used."""
    from . import anim, item_state, pose, space
    if tracks is None:
        return 0
    info = tracks.header.get("lights", {})
    n = None
    lights, main, main_to = [], None, None
    for name, meta in info.items():
        if name not in tracks:
            continue
        data = pose.fill_gaps(tracks.full(name))
        n = len(data)
        rows = light_rows(data)
        if item_state.is_chara_light(meta):
            if main is None:
                main = rows["col"]
                main_to = main_dir(data)
            continue
        if not takes_slot(meta):
            continue
        m = space.unity_to_blender(space.rows_to_matrices(data[:, :12]))
        rows["pos"] = np.asarray(m)[:, :3, 3]
        lights.append(rows)
    if n is None:
        return 0
    frames = np.arange(n, dtype=np.float64) + frame_start
    curves = anim.Curves(scene, "KK2Blender Studio lights")
    for fc in [fc for fc in curves.fcurves if fc.data_path.startswith(('["kk2b_vl', '["kk2b_main'))]:
        curves.fcurves.remove(fc)  # a second import into this scene keys them afresh
    used = pick_slots(lights)
    for i in range(SLOTS):
        light = used[i] if i < len(used) else None
        values = {"pos": light["pos"] if light else np.zeros((n, 3)),
                  "col": light["col"] if light else np.zeros((n, 3)),
                  "atten": light["atten"][:, None] if light else np.ones((n, 1))}
        for what, v in values.items():
            key = prop(i, what)
            v = np.nan_to_num(np.asarray(v, dtype=np.float64))
            scene[key] = [float(x) for x in v[0]] if v.shape[1] == 3 else float(v[0, 0])
            for c in range(v.shape[1]):
                curves.curve(f'["{key}"]', c if v.shape[1] == 3 else 0, frames, v[:, c], group="Studio lights")
    to = main_to if main_to is not None else np.zeros((n, 3))
    scene[MAIN_DIR] = [float(x) for x in to[0]]
    scene[MAIN_ON] = 1.0 if main_to is not None else 0.0
    for c in range(3):
        curves.curve(f'["{MAIN_DIR}"]', c, frames, to[:, c], group="Studio lights")
    delta = (main if main is not None else np.ones((n, 3))) - 1.0
    scene[MAIN] = [float(x) for x in delta[0]]
    for c in range(3):
        curves.curve(f'["{MAIN}"]', c, frames, delta[:, c], group="Studio lights")
    if used:
        log(f"Studio lights: {len(used)} point/spot light(s) in the xukmi shaders' vertex light slots")
    return len(used)
