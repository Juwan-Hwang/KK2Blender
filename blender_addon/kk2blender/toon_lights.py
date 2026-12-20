"""The characters lit by real Blender lights (0.1.19).

Every light comes from a real Blender light: Studio's lights and the map's (staging.build_lights, with
their colour, intensity, range, spot angle and animation), the characters' main light (a sun keyed per
frame, below) and the world, whose colour is Unity's ambient light (lighting.py). Nothing multiplies a
material's colour by a value read from the scene: 0.1.15-0.1.18 drew Studio's point lights, the scene's
ambient level and the props' light level into the materials ("vertex light slots", the "stock factor",
the props' "scene light"); all of that is gone.

How a toon material takes the real light. KKBP's Light Dark materials hold the game's own bake: the
material drawn in the game by a lone white directional light of intensity 1 over KK's default ambient
(0.666 grey, 0.4 linear), lit and in shadow. KK's and xukmi's character shaders draw

    colour = shaded diffuse x (light colour x 0.6 + ambient)

with the shading (which of the two bakes shows) a toon ramp of N.L, and the light term itself flat: it
doesn't fall off with N.L. So the bakes hold the shaded diffuse times 0.6 + 0.4 (xukmi: 0.6 + its
`_CustomAmbient`), the "bake level". This module puts a node group in front of KKBP's Light and Dark
inputs that, with EEVEE's Shader to RGB on a white Diffuse BSDF, measures the real light at the
surface twice:

- E(N): with the surface's own normal: every light with its N.L and shadow, and the world;
- E(L): with the normal turned to the characters' main light (`kk2b_main_dir`, the direction the main
  sun shines from): that light's full, flat amount, the world, and whatever the other lights add.

xukmi's shaders replace Unity's ambient light with the material's own `_CustomAmbient` (that is
what the property is for), so on a xukmi material the world's share of E is swapped for that
constant: the world's colour reaches the group as `kk2b_world_ambient` (the value keyed into the
world, lighting.py), and the group adds `_CustomAmbient` - world. KK's own shaders take the world as it
is.

The drawn colour is the bake chosen by the toon split, times max(E(N), E(L)) / bake level: on the lit
side and the shaded side alike the main light counts in full (the game's flat light term), and a
point light adds its colour where it faces the surface. The split is the ratio E(N) / E(L), a ramp
of N.L against the main light shifted by the world and lifted where another light reaches the surface
(the game's vertex lights lift its ramp too), between RATIO_FROM and RATIO_TO. Where the export has no
main light (`kk2b_main_on` 0) the light bake shows, at E(N).

The units. Shader to RGB of a white diffuse gives irradiance over pi: a sun of strength S facing the
surface gives S / pi, a point light of P watts at distance d gives P / (4 pi^2 d^2), a world colour W
gives W. KK's shaders weight a light by 0.6 against the ambient, so a Unity light of intensity I is
drawn at 0.6 I: a sun of strength 0.6 pi I (light_power), the world at Unity's ambient colour
(linear). With KK's default white light and 0.666 ambient that gives the bake level, so a material
lit as the bake was drawn shows the bake.

The main light. xukmi's and KK's character shaders have a forward base pass only, which draws Unity's
brightest directional light and no other, so the characters get one sun (`SUN_NAME`), keyed per frame
with that light's colour, intensity and direction and linked to the character meshes alone; Studio's
directional lights leave the characters out (staging.link_lights). Unity puts Studio's point lights in
the vertex light slots that xukmi's shaders read, so point lights light the characters; spot lights
reach no character shader (no per-pixel pass for extra lights), so they leave the characters out.

xukmi's KKP rim (`_UseKKPRim`) is part of the material, not of the light: toward the edges of every
strand and fold the colour goes to rim colour x f by f, f = saturate((1 - max(0.1, N.V))^soft x
intensity) (re-implemented from xukmi/KKShadersPlus, MIT; no code copied). It depends on the view, so
KKBP's bake has none of it; the group draws it on both bakes.
"""

from __future__ import annotations

import numpy as np

GROUP = "KK2Blender toon lights"
NODE = "kk2b toon lights"
OLD_NODE = "kk2b vertex lights"          # 0.1.15-0.1.18's node names, taken out on refresh
OLD_GROUP = "KK2Blender Studio lights (xukmi)"
OLD_SUN = "KK2Blender character light"
MAIN_DIR = "kk2b_main_dir"    # direction the main sun shines from, Blender world space
MAIN_ON = "kk2b_main_on"      # 1 where the export has a main light
WORLD_AMBIENT = "kk2b_world_ambient"  # the world's colour (Unity's ambient light, linear), per frame
SUN_NAME = "KK2Blender main light"
RECEIVERS = "KK2Blender characters"
KK_LIGHT = 0.6                # KK's shaders: light colour x 0.6 + ambient
BAKE_AMBIENT = 0.4            # KK's default ambient (0.666 grey) as linear: the level the bake was drawn at
RATIO_FROM, RATIO_TO = 0.42, 0.52
OLD_PROPS = ("kk2b_vl", "kk2b_stock", "kk2b_main_shadow")


def srgb_to_linear(c):
    c = np.clip(np.asarray(c, dtype=np.float64), 0.0, None)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


TOON_SKIP_ROLES = {"eye_l", "eye_r", "eye_white", "eyebrow", "eyeline_upper", "eyeline_lower", "eyeline_shadow",
                   "tears", "teeth", "tongue", "nose_line"}


def takes_toon(shader: str | None, role: str | None) -> bool:
    """Whether the real light reaches a material through the group: eyes, eyebrows, eyelines, tears,
    teeth and the nose line keep KKBP's light bake (the game draws them unshaded or by their own rules)."""
    if role in TOON_SKIP_ROLES:
        return False
    low = (shader or "").lower()
    return not any(k in low for k in ("eye", "nose", "glasses", "tear", "mayuge"))


def own_ambient(shader: str | None, colors: dict | None) -> float:
    """xukmi's `_CustomAmbient` as linear grey (its brightest channel; KK's default 0.666 when unset),
    or -1 for a shader that takes the scene's ambient (KK's own)."""
    if not (shader or "").startswith("xukmi/"):
        return -1.0
    c = (colors or {}).get("_CustomAmbient")
    if c is None:
        return BAKE_AMBIENT
    return float(np.max(srgb_to_linear(np.asarray(c, dtype=np.float64)[:3])))


def bake_level(shader: str | None, colors: dict | None) -> float:
    """The light the bake was drawn at: 0.6 + the ambient (xukmi's `_CustomAmbient`, a [Gamma] colour,
    its brightest channel; KK's own shaders the default 0.666 grey)."""
    c = (colors or {}).get("_CustomAmbient") if (shader or "").startswith("xukmi/") else None
    amb = BAKE_AMBIENT if c is None else float(np.max(srgb_to_linear(np.asarray(c, dtype=np.float64)[:3])))
    return KK_LIGHT + amb


def main_dir(data: np.ndarray) -> np.ndarray:
    """(frames, 3) direction to a baked Unity directional light, in Blender's world: Unity lights shine
    down their +Z."""
    from . import space
    m = space.rows_to_matrices(np.asarray(data, dtype=np.float64)[:, :12])
    fwd = (space.UNITY_TO_BLENDER @ m[:, :3, 2].T).T
    n = np.linalg.norm(fwd, axis=1, keepdims=True)
    return -fwd / np.where(n > 0, n, 1.0)


def light_rows(data: np.ndarray) -> dict:
    """Per-frame colour of one baked Unity light (staging.build_lights' rows: 12 matrix values, colour,
    intensity, range, spot angle, enabled): `col` the linear colour times intensity, 0 while off."""
    data = np.asarray(data, dtype=np.float64)
    on = np.nan_to_num(data[:, 18]) > 0.5 if data.shape[1] > 18 else np.ones(len(data), dtype=bool)
    col = srgb_to_linear(data[:, 12:15]) * np.nan_to_num(data[:, 15])[:, None] * on[:, None]
    return {"col": col}


def ratio_split(e_n, e_l) -> np.ndarray:
    """Reference for the nodes: the toon split from the light at the surface E(N) and toward the main
    light E(L) (luminances)."""
    r = np.asarray(e_n, dtype=np.float64) / np.maximum(np.asarray(e_l, dtype=np.float64), 1e-4)
    t = np.clip((r - RATIO_FROM) / (RATIO_TO - RATIO_FROM), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def colour_factor(e_n, e_l, level: float, own: float = -1.0, world=0.0) -> np.ndarray:
    """Reference for the nodes: the factor on the bake, (max(E(N), E(L)) [+ own ambient - world]) /
    bake level, per channel."""
    e = np.maximum(np.asarray(e_n, dtype=np.float64), np.asarray(e_l, dtype=np.float64))
    if own >= 0.0:
        e = e + own - np.asarray(world, dtype=np.float64)
    return e / float(level)


def light_power(kind: str, intensity: float, range_: float, factor: float = 1.0) -> float:
    """Unity intensity -> Blender: a sun's strength (W/m²) or a point/spot's watts, as the real light
    the toon materials measure (toon_lights.py). KK's shaders weight a light by 0.6 against the
    ambient, and Shader to RGB of a white diffuse reads a sun of strength S as S / pi, a light of P
    watts at distance d as P / (4 pi^2 d^2): a sun gets 0.6 pi I; a point or spot light gets the watts
    that draw 0.6 I at a fifth of its range, so Blender's inverse square equals Unity's point light
    falloff 1 / (1 + 25 d^2 / range^2) away from the light. Close to the characters Unity's falloff is
    flat (xukmi's vertex lights don't fall off at all inside the range), so fit_point_lights moves the
    0.6 I to the characters' distance once they are in."""
    import math
    k = KK_LIGHT * intensity * factor
    if kind == "directional":
        return k * math.pi
    d = max(range_, 0.1) / 5.0
    return k * 4.0 * math.pi ** 2 * d * d


def lights_only_characters(meta: dict) -> bool:
    """A light whose culling mask takes nothing but the characters' layer (Studio's character light):
    the characters' main sun stands for it (toon_lights.build_main_light), so it isn't built."""
    mask = meta.get("culling_mask")
    return mask is not None and int(mask) != -1 and (int(mask) & ~(1 << 10)) == 0


# --- Blender side ---------------------------------------------------------------------------------

def _group():
    import bpy
    tree = bpy.data.node_groups.get(GROUP)
    if tree is not None:
        return tree
    tree = bpy.data.node_groups.new(GROUP, "ShaderNodeTree")
    tree.interface.new_socket("Bake level", in_out="INPUT", socket_type="NodeSocketFloat").default_value = 1.0
    tree.interface.new_socket("Own ambient", in_out="INPUT", socket_type="NodeSocketFloat").default_value = -1.0
    tree.interface.new_socket("Rim color", in_out="INPUT", socket_type="NodeSocketColor")
    tree.interface.new_socket("Rim intensity", in_out="INPUT", socket_type="NodeSocketFloat")
    tree.interface.new_socket("Rim soft", in_out="INPUT", socket_type="NodeSocketFloat")
    tree.interface.new_socket("Rim on", in_out="INPUT", socket_type="NodeSocketFloat")
    tree.interface.new_socket("Rim", in_out="OUTPUT", socket_type="NodeSocketFloat")
    tree.interface.new_socket("Rim target", in_out="OUTPUT", socket_type="NodeSocketColor")
    tree.interface.new_socket("Light", in_out="OUTPUT", socket_type="NodeSocketColor")
    tree.interface.new_socket("Toon", in_out="OUTPUT", socket_type="NodeSocketFloat")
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

    def received(normal):
        """Shader to RGB of a white diffuse with this normal: the real light, irradiance over pi."""
        d = nodes.new("ShaderNodeBsdfDiffuse")
        d.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
        links.new(normal, d.inputs["Normal"])
        rgb = nodes.new("ShaderNodeShaderToRGB")
        links.new(d.outputs[0], rgb.inputs[0])
        return rgb.outputs["Color"]

    def lum(c):
        n = nodes.new("ShaderNodeRGBToBW")
        links.new(c, n.inputs[0])
        return n.outputs[0]

    # Unity lights the mesh's own normal; Blender's faces the viewer on a back face, so undo that.
    flip = math("SUBTRACT", 1.0, math("MULTIPLY", geo.outputs["Backfacing"], 2.0))
    normal = vmath("SCALE", geo.outputs["Normal"], scale=flip)
    on = math("GREATER_THAN", attr(MAIN_ON, "Fac"), 0.5)
    e_n = received(normal)
    e_l = received(vmath("NORMALIZE", attr(MAIN_DIR, "Vector")))
    brightest = vmath("MAXIMUM", e_n, e_l)
    best = nodes.new("ShaderNodeMix")
    best.data_type = "RGBA"
    links.new(on, best.inputs["Factor"])
    links.new(e_n, best.inputs["A"])
    links.new(brightest, best.inputs["B"])
    # xukmi: the material's own ambient in place of the world's
    own = gin.outputs["Own ambient"]
    has_own = math("GREATER_THAN", own, -0.5)
    swap = vmath("SUBTRACT", vmath("SCALE", (1.0, 1.0, 1.0), scale=own), attr(WORLD_AMBIENT, "Vector"))
    lit_e = vmath("ADD", best.outputs["Result"], vmath("SCALE", swap, scale=has_own))
    level = vmath("SCALE", lit_e, scale=math("DIVIDE", 1.0, math("MAXIMUM", gin.outputs["Bake level"], 1e-3)))
    links.new(level, gout.inputs["Light"])
    ratio = math("DIVIDE", lum(e_n), math("MAXIMUM", lum(e_l), 1e-4))
    split = nodes.new("ShaderNodeMapRange")
    split.interpolation_type = "SMOOTHSTEP"
    split.inputs["From Min"].default_value = RATIO_FROM
    split.inputs["From Max"].default_value = RATIO_TO
    links.new(ratio, split.inputs["Value"])
    # without a main light: the light bake
    links.new(math("ADD", math("MULTIPLY", on, split.outputs["Result"]), math("SUBTRACT", 1.0, on)), gout.inputs["Toon"])
    # xukmi's KKP rim (see the module notes)
    ndv = math("MAXIMUM", vmath("DOT_PRODUCT", geo.outputs["Normal"], geo.outputs["Incoming"]), 0.1)
    fres = math("MULTIPLY", math("POWER", math("SUBTRACT", 1.0, ndv), gin.outputs["Rim soft"]),
                gin.outputs["Rim intensity"], clamp=True)
    links.new(math("MULTIPLY", fres, gin.outputs["Rim on"]), gout.inputs["Rim"])
    target = nodes.new("ShaderNodeMix")
    target.data_type, target.blend_type = "RGBA", "MULTIPLY"
    target.inputs["Factor"].default_value = 1.0
    links.new(gin.outputs["Rim color"], target.inputs["A"])
    fres_rgb = nodes.new("ShaderNodeCombineColor")
    for c in ("Red", "Green", "Blue"):
        links.new(fres, fres_rgb.inputs[c])
    links.new(fres_rgb.outputs[0], target.inputs["B"])
    links.new(target.outputs["Result"], gout.inputs["Rim target"])
    return tree


def kkp_rim(colors: dict | None, floats: dict | None) -> dict | None:
    """xukmi's KKP rim settings of a material (linear rim colour, intensity, softness, as diffuse), or
    None when its rim is off (`_UseKKPRim` 0 or a transparent rim colour)."""
    colors, floats = colors or {}, floats or {}
    c = colors.get("_KKPRimColor")
    if c is None or float(floats.get("_UseKKPRim", 0.0)) < 0.5:
        return None
    alpha = float(c[3]) if len(c) > 3 else 1.0
    if alpha <= 0.0:
        return None
    return {"color": [float(x) for x in srgb_to_linear(np.asarray(c[:3], dtype=np.float64))],
            "alpha": alpha,
            "intensity": float(floats.get("_KKPRimIntensity", 0.5)),
            "soft": float(floats.get("_KKPRimSoft", 1.5)),
            "as_diffuse": float(floats.get("_KKPRimAsDiffuse", 0.0)) > 0.5}


def rim_reference(colour, ndv, rim: dict):
    """Reference for the nodes: a colour after xukmi's KKP rim at N.V `ndv`."""
    f = float(np.clip((1.0 - max(0.1, float(ndv))) ** rim["soft"] * rim["intensity"], 0.0, 1.0))
    a = f * rim["alpha"]
    return (1.0 - a) * np.asarray(colour, dtype=np.float64) + a * f * np.asarray(rim["color"], dtype=np.float64)


def apply_to_material(mat, level: float, rim: dict | None = None, own: float = -1.0) -> bool:
    """Puts the group in front of the Light and Dark inputs of a KKBP Light Dark material: the rim on
    both bakes, the toon split fed to both inputs, times the real light over the bake level."""
    tree = mat.node_tree
    if tree is None or tree.nodes.get(NODE) is not None:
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
    group.inputs["Bake level"].default_value = float(level)
    group.inputs["Own ambient"].default_value = float(own)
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
    if rim:
        group.inputs["Rim color"].default_value = (*rim["color"], 1.0)
        group.inputs["Rim intensity"].default_value = rim["intensity"]
        group.inputs["Rim soft"].default_value = rim["soft"]
        group.inputs["Rim on"].default_value = rim["alpha"]
        light = mix("Rim light", light, group.outputs["Rim target"], group.outputs["Rim"], at=(-180, 150))
        dark = mix("Rim dark", dark, group.outputs["Rim target"], group.outputs["Rim"], at=(-180, -150))
    split = mix("Toon", dark, light, group.outputs["Toon"], at=(0, 0))
    lit = mix("Light", split, group.outputs["Light"], 1.0, "MULTIPLY", at=(180, 0))
    tree.links.new(lit, light_in)
    tree.links.new(lit, dark_in)
    return True


def _source(socket, names):
    """The original source of a Light or Dark input, behind the nodes this module (or 0.1.15-0.1.18)
    put in front of it: the A input of a mix (a toon mix's A is the dark bake, so Light follows B)."""
    link = socket.links[0] if socket.is_linked else None
    while link is not None and any(link.from_node.name.startswith(n + " ") for n in names):
        node = link.from_node
        pick = "B" if (node.name.endswith(" Toon") and socket.name == "Light") else "A"
        if node.name.endswith(" Toon light") or node.name.endswith(" Toon dark"):
            pick = "A"
        s = node.inputs[pick]
        link = s.links[0] if s.is_linked else None
    return link.from_socket if link is not None else None


def remove_from_material(mat) -> bool:
    """Takes this module's nodes (and 0.1.15-0.1.18's) out of a material, relinking KKBP's Light and
    Dark bakes as they were. Returns whether it was wired."""
    tree = mat.node_tree
    names = (NODE, OLD_NODE)
    if tree is None or not any(tree.nodes.get(n) is not None for n in names):
        return False
    shader = tree.nodes.get("shader")
    if shader is not None and "Light" in shader.inputs and "Dark" in shader.inputs:
        light, dark = _source(shader.inputs["Light"], names), _source(shader.inputs["Dark"], names)
        if light is not None:
            tree.links.new(light, shader.inputs["Light"])
        if dark is not None:
            tree.links.new(dark, shader.inputs["Dark"])
    for n in [n for n in tree.nodes if any(n.name == k or n.name.startswith(k + " ") for k in names)]:
        tree.nodes.remove(n)
    return True


def material_takes_toon(mat) -> bool:
    return takes_toon(mat.name, mat.get("kkbp_role"))


def bundle_material_info(log=print) -> dict:
    """{material name: game material record (shader, colors, floats)} for the KKBP materials of a
    .blend, read from the materials.json of the bundle each mesh came from (`kkbp_bundle`)."""
    import bpy
    import json
    from pathlib import Path
    cache, out = {}, {}
    for obj in bpy.data.objects:
        path = obj.get("kkbp_bundle") if obj.type == "MESH" else None
        if not path:
            continue
        if path not in cache:
            try:
                records = json.loads((Path(path) / "materials.json").read_text(encoding="utf-8"))
                records = records if isinstance(records, list) else records.get("materials", [])
                cache[path] = {r.get("id"): r for r in records if isinstance(r, dict)}
            except (OSError, ValueError) as e:
                log(f"materials of {path} not read: {e}")
                cache[path] = {}
        for mat in obj.data.materials:
            if mat is not None and mat.get("kkbp_id") in cache[path]:
                out.setdefault(mat.name, cache[path][mat.get("kkbp_id")])
    return out


def refresh_materials(log=print) -> int:
    """Rewires every KKBP Light Dark material of a scene imported by an older add-on to the real
    lights (0.1.15-0.1.18's light fakes come out). Returns the materials wired."""
    import bpy
    from . import outlines
    info = bundle_material_info(log)
    for name in (GROUP, OLD_GROUP):
        old = bpy.data.node_groups.get(name)
        if old is not None:
            old.name = name + " (old)"
    wired = rims = 0
    for mat in bpy.data.materials:
        tree = mat.node_tree
        if tree is None or mat.get("kkbp_id") is None or outlines.is_outline(mat):
            continue
        group = tree.nodes.get(NODE)
        level = float(group.inputs["Bake level"].default_value) if group is not None else KK_LIGHT + BAKE_AMBIENT
        own = float(group.inputs["Own ambient"].default_value) if group is not None and "Own ambient" in group.inputs else -1.0
        remove_from_material(mat)
        rec = info.get(mat.name)
        if rec is not None:
            shader = rec.get("shader")
            if not takes_toon(shader, rec.get("role")):
                continue
            level = bake_level(shader, rec.get("colors"))
            own = own_ambient(shader, rec.get("colors"))
            rim = kkp_rim(rec.get("colors"), rec.get("floats")) if (shader or "").startswith("xukmi/") else None
        else:
            if not material_takes_toon(mat):
                continue
            rim = None
        try:
            if apply_to_material(mat, level, rim, own):
                wired += 1
                rims += rim is not None
        except Exception as e:
            log(f"real lights not wired on {mat.name}: {e}")
    for name in (GROUP + " (old)", OLD_GROUP + " (old)"):
        old = bpy.data.node_groups.get(name)
        if old is not None and old.users == 0:
            bpy.data.node_groups.remove(old)
    link_characters()
    from . import emblems
    emblems.hide_empty(info, log)
    log(f"real lights on {wired} toon material(s), the KKP rim on {rims}")
    return wired


def apply_character(parts, bundle, log=print) -> int:
    """The real light on every toon KKBP material of a character (see the module notes)."""
    from . import outlines
    info = {m.id: m for m in getattr(bundle, "materials", ())}
    wired = 0
    seen = set()
    for obj in parts:
        if obj.type != "MESH":
            continue
        for mat in obj.data.materials:
            if mat is None or id(mat) in seen or outlines.is_outline(mat):
                continue
            seen.add(id(mat))
            m = info.get(mat.get("kkbp_id"))
            if m is None or not takes_toon(m.shader, getattr(m, "role", None)):
                continue
            rim = kkp_rim(m.colors, m.floats) if (m.shader or "").startswith("xukmi/") else None
            try:
                if apply_to_material(mat, bake_level(m.shader, m.colors), rim, own_ambient(m.shader, m.colors)):
                    wired += 1
            except Exception as e:  # a look match; never lose the character over it
                log(f"real lights not wired on {mat.name}: {e}")
    if wired:
        log(f"the scene's real lights shade {wired} material(s)")
    return wired


# --- the characters' main light -------------------------------------------------------------------

CHARA_LAYER = 10              # KK draws the characters on Unity layer 10 ("Chara")


def lights_characters(meta: dict) -> bool:
    """Whether a baked directional light can be the characters' main light: Studio's character light,
    and any other directional light whose culling mask takes the characters' layer."""
    if meta.get("type") != "directional":
        return False
    from . import item_state
    if item_state.is_chara_light(meta):
        return True
    mask = meta.get("culling_mask")
    return mask is not None and (int(mask) >> CHARA_LAYER) & 1 == 1


def light_importance(data: np.ndarray) -> np.ndarray:
    """Per frame, how Unity ranks a directional light for the forward base pass: intensity times the
    colour's grey level (0 while the light is off)."""
    data = np.asarray(data, dtype=np.float64)
    on = np.nan_to_num(data[:, 18]) > 0.5 if data.shape[1] > 18 else np.ones(len(data), dtype=bool)
    c = np.nan_to_num(data[:, 12:15])
    grey = 0.299 * c[:, 0] + 0.587 * c[:, 1] + 0.114 * c[:, 2]
    return grey * np.nan_to_num(data[:, 15]) * on


def pick_main(candidates: list, with_index: bool = False) -> tuple:
    """The characters' main light per frame from [(data, rows)] of the directional lights that light
    them (Unity's brightest). Returns (colour (n, 3) linear x intensity, direction to it (n, 3)[, index])."""
    if not candidates:
        return (None, None, None) if with_index else (None, None)
    rank = np.stack([light_importance(d) for d, _ in candidates], axis=1)
    best = np.argmax(rank, axis=1)
    cols = np.stack([r["col"] for _, r in candidates], axis=1)
    dirs = np.stack([main_dir(d) for d, _ in candidates], axis=1)
    idx = np.arange(len(best))
    if with_index:
        return cols[idx, best], dirs[idx, best], best
    return cols[idx, best], dirs[idx, best]


def sun_rotations(to: np.ndarray) -> np.ndarray:
    """(n, 3) Euler XYZ angles that point a Blender sun (which shines down its local -Z) away from
    `to`, the per-frame direction to the light, kept continuous from frame to frame."""
    from mathutils import Vector
    out, prev = [], None
    for v in np.asarray(to, dtype=np.float64):
        vec = Vector(v) if np.linalg.norm(v) > 1e-9 else Vector((0.0, 0.0, 1.0))
        e = vec.to_track_quat("Z", "Y").to_euler("XYZ")
        if prev is not None:
            e.make_compatible(prev)
        prev = e
        out.append(tuple(e))
    return np.asarray(out, dtype=np.float64)


def main_strength(col: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(strength (n,), colour (n, 3)) of the main sun from the light's linear colour x intensity:
    strength 0.6 pi x the brightest channel, colour normalised to it."""
    col = np.nan_to_num(np.asarray(col, dtype=np.float64))
    peak = col.max(axis=1)
    rgb = col / np.where(peak > 0, peak, 1.0)[:, None]
    rgb[peak <= 0] = 1.0
    return KK_LIGHT * np.pi * peak, rgb


def build_main_light(scene, col: np.ndarray, to: np.ndarray, frames: np.ndarray, cast: bool = False):
    """The characters' main light, a real sun keyed per frame with the colour, intensity and direction
    of the brightest directional light that lights them, linked to the character meshes alone."""
    import bpy
    from . import anim
    for name in (OLD_SUN,):
        old = bpy.data.objects.get(name)
        if old is not None:
            data = old.data
            bpy.data.objects.remove(old)
            if data is not None and data.users == 0:
                bpy.data.lights.remove(data)
    obj = bpy.data.objects.get(SUN_NAME)
    if obj is None or obj.type != "LIGHT":
        data = bpy.data.lights.new(SUN_NAME, "SUN")
        obj = bpy.data.objects.new(SUN_NAME, data)
        scene.collection.objects.link(obj)
    ld = obj.data
    strength, rgb = main_strength(col)
    ld.energy = float(strength[0])
    ld.color = tuple(float(c) for c in rgb[0])
    ld.angle = np.radians(2.0)
    ld.use_shadow = bool(cast)
    obj.rotation_mode = "XYZ"
    rot = sun_rotations(to)
    obj.rotation_euler = tuple(rot[0])
    curves = anim.Curves(obj, f"{SUN_NAME} (KK2Blender)")
    for fc in [fc for fc in curves.fcurves if fc.data_path == "rotation_euler"]:
        curves.fcurves.remove(fc)
    for c in range(3):
        curves.curve("rotation_euler", c, frames, rot[:, c], group="Main light")
    lc = anim.Curves(ld, f"{SUN_NAME} light (KK2Blender)")
    for fc in list(lc.fcurves):
        lc.fcurves.remove(fc)
    lc.curve("energy", 0, frames, strength, group="Light")
    for c in range(3):
        lc.curve("color", c, frames, rgb[:, c], group="Light")
    link_characters(scene)
    return obj


def character_meshes():
    """The meshes that wear a material this module wired."""
    import bpy
    return [o for o in bpy.data.objects if o.type == "MESH" and any(
        m is not None and m.node_tree is not None and m.node_tree.nodes.get(NODE) is not None
        for m in o.data.materials)]


def link_characters(scene=None) -> int:
    """Light linking: the main sun lights the character meshes alone; Studio's and the map's
    directional and spot lights leave them out (see the module notes). Returns the character meshes."""
    import bpy
    coll = bpy.data.collections.get(RECEIVERS)
    if coll is None:
        coll = bpy.data.collections.new(RECEIVERS)
    for o in list(coll.objects):
        coll.objects.unlink(o)
    meshes = character_meshes()
    for o in meshes:
        coll.objects.link(o)
    sun = bpy.data.objects.get(SUN_NAME)
    if sun is not None:
        sun.light_linking.receiver_collection = coll
        sun.light_linking.blocker_collection = coll     # the characters shadow each other, the map doesn't
    excl = bpy.data.collections.get(RECEIVERS + " (left out)")
    if excl is None:
        excl = bpy.data.collections.new(RECEIVERS + " (left out)")
    for o in list(excl.objects):
        excl.objects.unlink(o)
    for o in meshes:
        excl.objects.link(o)
    for co in excl.collection_objects:
        co.light_linking.link_state = "EXCLUDE"
    for obj in bpy.data.objects:
        if obj.type != "LIGHT" or obj.name == SUN_NAME or not obj.get("kk2b_owner"):
            continue
        if obj.data.type in ("SUN", "SPOT"):
            obj.light_linking.receiver_collection = excl
    return len(meshes)


def fit_point_lights(scene, log=print) -> int:
    """Scales each point light's watts (its keyed energy too) so it draws 0.6 I at the characters'
    centre on the first frame, as xukmi's vertex lights do anywhere inside the light's range, instead
    of at a fifth of the range (light_power): Blender's inverse square would make a light standing
    next to the characters many times brighter than the game draws it. Returns the lights fitted."""
    import bpy
    from mathutils import Vector
    meshes = character_meshes()
    if not meshes:
        return 0
    scene.frame_set(scene.frame_start)
    pts = [o.matrix_world @ Vector(c) for o in meshes for c in o.bound_box]
    centre = sum(pts, Vector()) / len(pts)
    done = 0
    for obj in bpy.data.objects:
        if obj.type != "LIGHT" or obj.data.type != "POINT" or not obj.get("kk2b_owner") or obj.get("kk2b_fitted"):
            continue
        ld = obj.data
        rng = float(getattr(ld, "cutoff_distance", 10.0) or 10.0)
        d = (obj.matrix_world.translation - centre).length
        if d > rng:
            continue                      # out of range: the game's vertex light doesn't reach them
        k = (max(d, 0.1) / (max(rng, 0.1) / 5.0)) ** 2
        ld.energy *= k
        ad = ld.animation_data
        if ad is not None and ad.action is not None:
            from bpy_extras import anim_utils
            bag = anim_utils.action_get_channelbag_for_slot(ad.action, ad.action_slot)
            for fc in (bag.fcurves if bag is not None else ()):
                if fc.data_path == "energy":
                    for kp in fc.keyframe_points:
                        kp.co[1] *= k
                        kp.handle_left[1] *= k
                        kp.handle_right[1] *= k
        obj["kk2b_fitted"] = k
        done += 1
        log(f"{obj.name}: {ld.energy:.1f} W, 0.6 x its intensity at the characters ({d:.2f} m)")
    return done


def scene_ambient(tracks, n: int, fallback=None) -> np.ndarray | None:
    """(n, 3) Unity's ambient light per frame, linear, from the export's effects channel (0.1.8), else
    the constant `fallback` (scene.json effects.ambient, gamma); None when neither has it."""
    from . import look
    try:
        ch = look.channels(tracks)
    except Exception:
        ch = None
    if ch:
        rgb = np.stack([look.get(ch, f"ambient_{c}") for c in "rgb"], axis=1)
        if len(rgb) and not np.isnan(rgb).any():
            if len(rgb) != n:
                rgb = rgb[:n] if len(rgb) > n else np.vstack([rgb, np.repeat(rgb[-1:], n - len(rgb), 0)])
            return srgb_to_linear(rgb)
    if fallback is not None and len(fallback) >= 3:
        return np.repeat(srgb_to_linear(np.asarray(fallback, dtype=np.float64)[:3])[None], n, axis=0)
    return None


def key_props(scene, tracks, frame_start: int, info: dict) -> bool:
    """Keys `kk2b_prop_dir`, the direction to the props' and map's main light: Unity's brightest
    directional light that lights the default layer (KK's item shaders also draw one directional
    light), for toon.py's flat light term. Returns whether there is one."""
    from . import anim, pose, toon
    cands = []
    for name, meta in info.items():
        mask = meta.get("culling_mask")
        if name not in tracks or meta.get("type") != "directional" or (mask is not None and not int(mask) & 1):
            continue
        data = pose.fill_gaps(tracks.full(name))
        cands.append((data, light_rows(data)))
    curves = anim.Curves(scene, "KK2Blender Studio lights")
    for fc in [fc for fc in curves.fcurves if fc.data_path.startswith('["kk2b_prop')]:
        curves.fcurves.remove(fc)
    if not cands:
        scene[toon.PROP_ON] = 0.0
        scene[toon.PROP_DIR] = [0.0, 0.0, 1.0]
        return False
    _, to = pick_main(cands)
    to = np.nan_to_num(to)
    frames = np.arange(len(to), dtype=np.float64) + frame_start
    scene[toon.PROP_ON] = 1.0
    scene[toon.PROP_DIR] = [float(x) for x in to[0]]
    for c in range(3):
        curves.curve(f'["{toon.PROP_DIR}"]', c, frames, to[:, c], group="Studio lights")
    return True


def key_world_ambient(scene, tracks, frame_start: int, n: int, fallback=None):
    """Keys `kk2b_world_ambient` with Unity's ambient light (linear), the colour lighting.py gives the
    world with the Studio lights preset."""
    from . import anim
    curves = anim.Curves(scene, "KK2Blender Studio lights")
    for fc in [fc for fc in curves.fcurves if fc.data_path == f'["{WORLD_AMBIENT}"]']:
        curves.fcurves.remove(fc)
    amb = scene_ambient(tracks, n, fallback)
    if amb is None:
        scene[WORLD_AMBIENT] = [0.4, 0.4, 0.4]
        return None
    scene[WORLD_AMBIENT] = [float(x) for x in amb[0]]
    frames = np.arange(n, dtype=np.float64) + frame_start
    for c in range(3):
        curves.curve(f'["{WORLD_AMBIENT}"]', c, frames, amb[:, c], group="Studio lights")
    return amb


def key_scene(scene, tracks, frame_start: int, log=print, shadows: bool = True, ambient=None) -> int:
    """Keys the characters' main light (the brightest directional light that lights them, per frame)
    as a real sun and its direction (`kk2b_main_dir`) for the toon group. Returns the directional
    lights it chose from."""
    from . import anim, pose
    if tracks is None:
        return 0
    for key in [k for k in scene.keys() if k.startswith(OLD_PROPS)]:
        del scene[key]
    info = tracks.header.get("lights", {})
    n = None
    mains = []
    for name, meta in info.items():
        if name not in tracks:
            continue
        data = pose.fill_gaps(tracks.full(name))
        n = len(data)
        if lights_characters(meta):
            mains.append((data, light_rows(data)))
    curves = anim.Curves(scene, "KK2Blender Studio lights")
    for fc in [fc for fc in curves.fcurves if fc.data_path.startswith(('["kk2b_vl', '["kk2b_main', '["kk2b_stock'))]:
        curves.fcurves.remove(fc)
    key_props(scene, tracks, frame_start, info)
    if n is not None:
        key_world_ambient(scene, tracks, frame_start, n, ambient)
    if n is None or not mains:
        scene[MAIN_ON] = 0.0
        scene[MAIN_DIR] = [0.0, 0.0, 1.0]
        return 0
    col, to, best = pick_main(mains, with_index=True)
    to = np.nan_to_num(to)
    from . import item_state
    cast = (np.stack([item_state.light_shadow(d) for d, _ in mains], axis=1)[np.arange(n), best]
            if shadows else np.zeros(n, dtype=bool))
    frames = np.arange(n, dtype=np.float64) + frame_start
    scene[MAIN_DIR] = [float(x) for x in to[0]]
    scene[MAIN_ON] = 1.0
    for c in range(3):
        curves.curve(f'["{MAIN_DIR}"]', c, frames, to[:, c], group="Studio lights")
    try:
        # No shadow: the game's character shaders take the light's shadow into the toon ramp only, with
        # the light term flat; in Blender a shadow takes the whole light away, which drew a hard dark
        # band over the face under the fringe on the PA-15 still (0.1.19's audit). `cast` is kept for
        # the log.
        build_main_light(scene, col, to, frames, False)
        if np.any(cast):
            log("the characters' main light casts no shadow in Blender (the game's shadow only picks the toon shade)")
    except Exception as e:  # a look match; never lose the scene over it
        log(f"the characters' main light not built: {e}")
    if len(mains) > 1:
        log(f"the characters' main light: the brightest of {len(mains)} directional lights, per frame")
    return len(mains)
