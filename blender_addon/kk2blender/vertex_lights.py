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

The split is on (0.1.18). The characters' main light is the brightest directional light that lights
their layer, per frame (Unity's forward base pass draws that one only): Studio's character light or a
Studio directional light item. The split also needs that light's shadow map, which puts the
undersides of hair and folds in shadow where the vertex lights would otherwise lift them (the game's
pink, shaded undersides on the PA-15 scene's white hair): a sun aimed down the main light, at
SUN_STRENGTH and linked to the wired meshes alone as receivers and shadow casters, is read back on a
white diffuse through Shader to RGB, so EEVEE's shadow map stands in for Unity's. The 0.1.15 audit saw
the dark bake on the lit side because the split then had no shadow and ramped the wrong light.

KK's own lit shaders (Shader Forge main_skin, main_opaque and the rest; the PA-15 scene's skin and face)
have no `_CustomAmbient`: xukmi added that property to replace the ambient term of the same formula,
light colour x 0.6 + ambient, which in KK's shaders is the scene's (Unity's ambient light, the map's
time of day; inferred: xukmi documents the property as setting "the overall darkness", and the
screenshot below fits it). The bake was drawn at KK's default 0.666 grey (its lit skin equals the
skin texture: light 0.6 + linear ambient 0.4 = 1), so on those materials the game's colour is the
bake times

    stock factor = (0.6 x main light + scene ambient) / (0.6 + 0.4)

(linear). On the PA-15 night forest (ambient 0.318 0.341 0.389) that is about 0.68: 0.1.18's first
stills drew the skin at the bake's level and the steep grading took it to flat white, where the
in-game screenshot of the same shot shows peach skin with its shading; at x 0.72 the skin and face
match it. The ambient reaches the materials as `kk2b_stock_delta`, (scene ambient - 0.4) / 1.0, keyed
per frame from the export's effects channel; a scene without it reads 0, which leaves the bake's
level. xukmi materials keep their `_CustomAmbient` (the white hair, xukmi, matches the game as it is).

xukmi's KKP rim (`_UseKKPRim`): toward the edges of every strand and fold, the drawn colour goes to
rim colour x f by f, f = saturate((1 - max(0.1, N.V))^soft x intensity). It depends on the view, so
KKBP's bake (a flat quad facing its camera) has none of it, and white hair drew as one flat white once
the scene's steep grading clipped it; the group draws it after the tint (before it, `_KKPRimAsDiffuse`).
"""

from __future__ import annotations

import numpy as np

GROUP = "KK2Blender Studio lights (xukmi)"
NODE = "kk2b vertex lights"
SLOTS = 4                     # Unity's vertex light slots (unity_4LightPos*)
MAIN = "kk2b_vl_main"         # main (character) light colour minus the bake's white, linear
MAIN_DIR = "kk2b_main_dir"    # direction to the character light, Blender world space
MAIN_ON = "kk2b_main_on"      # 1 where the export has the character light
MAIN_SHADOW = "kk2b_main_shadow"  # 1 where the main-light sun draws the character light's shadows
STOCK = "kk2b_stock_delta"   # (scene ambient - BAKE_AMBIENT) / (0.6 + BAKE_AMBIENT), linear, for KK's own shaders
SUN_NAME = "KK2Blender character light"
RECEIVERS = "KK2Blender character light receivers"
SUN_STRENGTH = 1000.0         # the sun only measures shadow (see _group); it lights nothing else
SHADOW_FROM, SHADOW_TO = 0.3, 0.6
PROPS = ("pos", "col", "atten")
# KK's character ramp (_RampG) as the add-on approximates it (the game's texture isn't exported): a soft
# step around N.L 0.3.
RAMP_FROM, RAMP_TO = 0.25, 0.35
TOON_SPLIT = True             # see the module notes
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


BAKE_AMBIENT = 0.4           # KK's default ambient (0.666 grey) as linear: the level the bake was drawn at


def takes_stock(shader: str | None, role: str | None) -> bool:
    """Whether a material is drawn by one of KK's own lit shaders, whose ambient term is the scene's
    (see the module notes): a toon-shaded material whose shader isn't xukmi's."""
    return bool(shader) and not shader.startswith("xukmi/") and takes_toon(shader, role)


def stock_factor(main_delta, scene_ambient) -> np.ndarray:
    """Reference for the nodes: the colour factor on the bake of a KK lit-shader material, from the main
    light colour minus white and the scene's ambient light (both linear)."""
    k = 0.6 / (0.6 + BAKE_AMBIENT)
    return (1.0 + k * np.asarray(main_delta, dtype=np.float64)
            + (np.asarray(scene_ambient, dtype=np.float64) - BAKE_AMBIENT) / (0.6 + BAKE_AMBIENT))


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
    tree.interface.new_socket("Rim color", in_out="INPUT", socket_type="NodeSocketColor")
    tree.interface.new_socket("Rim intensity", in_out="INPUT", socket_type="NodeSocketFloat")
    tree.interface.new_socket("Rim soft", in_out="INPUT", socket_type="NodeSocketFloat")
    tree.interface.new_socket("Rim on", in_out="INPUT", socket_type="NodeSocketFloat")
    tree.interface.new_socket("Rim", in_out="OUTPUT", socket_type="NodeSocketFloat")
    tree.interface.new_socket("Rim target", in_out="OUTPUT", socket_type="NodeSocketColor")
    tree.interface.new_socket("Factor", in_out="OUTPUT", socket_type="NodeSocketColor")
    tree.interface.new_socket("Toon", in_out="OUTPUT", socket_type="NodeSocketFloat")
    tree.interface.new_socket("On", in_out="OUTPUT", socket_type="NodeSocketFloat")
    tree.interface.new_socket("Stock", in_out="OUTPUT", socket_type="NodeSocketColor")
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
    stock = vmath("ADD", vmath("ADD", (1.0, 1.0, 1.0), vmath("SCALE", attr(MAIN, "Vector"), scale=0.6 / (0.6 + BAKE_AMBIENT))),
                  attr(STOCK, "Vector"))
    links.new(stock, gout.inputs["Stock"])
    ndl_main = math("MAXIMUM", vmath("DOT_PRODUCT", normal, attr(MAIN_DIR, "Vector")), 0.0, clamp=True)
    lambert = math("ADD", ndl_main, strength)
    # The character light's shadow map: what EEVEE's main-light sun (build_main_light), linked to the
    # characters alone at SUN_STRENGTH, puts on a white diffuse is N.L times its shadow over pi; that
    # over N.L is the light's visibility (0 where the surface faces away: Unity's shadow map shades
    # those too, the surface in front of them occludes them).
    diffuse = nodes.new("ShaderNodeBsdfDiffuse")
    diffuse.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    links.new(normal, diffuse.inputs["Normal"])
    to_rgb = nodes.new("ShaderNodeShaderToRGB")
    links.new(diffuse.outputs[0], to_rgb.inputs[0])
    grey = nodes.new("ShaderNodeRGBToBW")
    links.new(to_rgb.outputs["Color"], grey.inputs[0])
    seen = math("DIVIDE", math("MULTIPLY", grey.outputs[0], np.pi / SUN_STRENGTH), math("MAXIMUM", ndl_main, 0.02))
    visible = nodes.new("ShaderNodeMapRange")
    visible.interpolation_type = "SMOOTHSTEP"
    visible.inputs["From Min"].default_value = SHADOW_FROM
    visible.inputs["From Max"].default_value = SHADOW_TO
    links.new(seen, visible.inputs["Value"])
    shadow_on = math("GREATER_THAN", attr(MAIN_SHADOW, "Fac"), 0.5)
    # Without the sun (shadows off in Studio, or a scene from an older add-on) only N.L > 0 counts.
    lit = math("ADD", math("MULTIPLY", shadow_on, visible.outputs["Result"]),
               math("MULTIPLY", math("SUBTRACT", 1.0, shadow_on), math("GREATER_THAN", ndl_main, 0.0)))
    links.new(math("MULTIPLY", toon(lambert), lit), gout.inputs["Toon"])
    links.new(math("GREATER_THAN", attr(MAIN_ON, "Fac"), 0.5), gout.inputs["On"])
    # xukmi's KKP rim: f = saturate((1 - max(0.1, N.V))^soft * intensity); the colour goes toward
    # f * rim colour by rim alpha * f. View dependent, so the bake (a flat quad facing its camera, N.V 1)
    # has none of it: the edges of every strand and fold the game darkens toward the rim colour.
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


def apply_to_material(mat, ambient: float, tint: bool = True, toon: bool = True, rim: dict | None = None,
                      stock: bool = False) -> bool:
    """Puts the group in front of the Light and Dark inputs of a KKBP Light Dark material: `tint` the
    lights' colour factor on both bakes (xukmi), `toon` the game's light/dark split fed to both inputs,
    `stock` the scene's light level on both bakes (KK's own lit shaders, stock_factor)."""
    tree = mat.node_tree
    if tree is None or tree.nodes.get(NODE) is not None or not (tint or toon or rim or stock):
        return False
    shader = tree.nodes.get("shader")
    if shader is None or shader.type != "GROUP" or "Light" not in shader.inputs or "Dark" not in shader.inputs:
        return False
    light_in, dark_in = shader.inputs["Light"], shader.inputs["Dark"]
    if not (light_in.is_linked and dark_in.is_linked):
        return False
    if not (tint or toon or rim or stock):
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
    if rim:
        group.inputs["Rim color"].default_value = (*rim["color"], 1.0)
        group.inputs["Rim intensity"].default_value = rim["intensity"]
        group.inputs["Rim soft"].default_value = rim["soft"]
        group.inputs["Rim on"].default_value = rim["alpha"]

    def add_rim(light, dark, at):
        light = mix("Rim light", light, group.outputs["Rim target"], group.outputs["Rim"], at=(at, 150))
        dark = mix("Rim dark", dark, group.outputs["Rim target"], group.outputs["Rim"], at=(at, -150))
        return light, dark
    if rim and rim["as_diffuse"]:
        light, dark = add_rim(light, dark, -180)
    if tint:
        light = mix("Light", light, group.outputs["Factor"], 1.0, "MULTIPLY", (0, 150))
        dark = mix("Dark", dark, group.outputs["Factor"], 1.0, "MULTIPLY", (0, -150))
    elif stock:
        light = mix("Stock light", light, group.outputs["Stock"], 1.0, "MULTIPLY", (0, 150))
        dark = mix("Stock dark", dark, group.outputs["Stock"], 1.0, "MULTIPLY", (0, -150))
    if rim and not rim["as_diffuse"]:
        light, dark = add_rim(light, dark, 90)
    if toon:
        split = mix("Toon", dark, light, group.outputs["Toon"], at=(180, 0))
        light = mix("Toon light", light, split, group.outputs["On"], at=(360, 150))
        dark = mix("Toon dark", dark, split, group.outputs["On"], at=(360, -150))
    tree.links.new(light, light_in)
    tree.links.new(dark, dark_in)
    return True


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


def build_main_light(scene, to: np.ndarray, frames: np.ndarray, cast: bool):
    """The sun that measures the character light's shadows for the toon split (see _group): aimed down
    the main light per frame, linked to the characters alone (link_main_light) as receivers and as
    shadow casters (the game's character light lights and shadows only the characters' layer)."""
    import bpy
    from . import anim
    obj = bpy.data.objects.get(SUN_NAME)
    if obj is None or obj.type != "LIGHT":
        data = bpy.data.lights.new(SUN_NAME, "SUN")
        obj = bpy.data.objects.new(SUN_NAME, data)
        scene.collection.objects.link(obj)
    ld = obj.data
    ld.energy = SUN_STRENGTH
    ld.color = (1.0, 1.0, 1.0)
    ld.angle = np.radians(0.5)
    ld.use_shadow = bool(cast)
    for attr_name, value in (("specular_factor", 0.0), ("volume_factor", 0.0)):
        if hasattr(ld, attr_name):
            setattr(ld, attr_name, value)
    obj.rotation_mode = "XYZ"
    rot = sun_rotations(to)
    obj.rotation_euler = tuple(rot[0])
    curves = anim.Curves(obj, f"{SUN_NAME} (KK2Blender)")
    for fc in [fc for fc in curves.fcurves if fc.data_path == "rotation_euler"]:
        curves.fcurves.remove(fc)
    for c in range(3):
        curves.curve("rotation_euler", c, frames, rot[:, c], group="Character light")
    link_main_light(scene)
    return obj


def link_main_light(scene=None) -> int:
    """Links the main-light sun to the meshes that wear a material this module wired, and nothing
    else (left unlinked it would light every prop and the map at SUN_STRENGTH). Returns their count."""
    import bpy
    obj = bpy.data.objects.get(SUN_NAME)
    if obj is None:
        return 0
    coll = bpy.data.collections.get(RECEIVERS)
    if coll is None:
        coll = bpy.data.collections.new(RECEIVERS)
    for o in list(coll.objects):
        coll.objects.unlink(o)
    count = 0
    for o in bpy.data.objects:
        if o.type != "MESH":
            continue
        if any(m is not None and m.node_tree is not None and m.node_tree.nodes.get(NODE) is not None
               for m in o.data.materials):
            coll.objects.link(o)
            count += 1
    obj.light_linking.receiver_collection = coll
    obj.light_linking.blocker_collection = coll
    return count


def _source(socket):
    """The original source of a Light or Dark input, behind the nodes this module put in front of it."""
    link = socket.links[0] if socket.is_linked else None
    while link is not None and link.from_node.name.startswith(NODE + " "):
        a = link.from_node.inputs["A"]
        link = a.links[0] if a.is_linked else None
    return link.from_socket if link is not None else None


def remove_from_material(mat) -> tuple:
    """Takes this module's nodes out of a material, relinking KKBP's Light and Dark bakes as they were.
    Returns (was wired, had the tint)."""
    tree = mat.node_tree
    if tree is None or tree.nodes.get(NODE) is None:
        return False, False
    shader = tree.nodes.get("shader")
    had_tint = tree.nodes.get(f"{NODE} Light") is not None
    if shader is not None and "Light" in shader.inputs and "Dark" in shader.inputs:
        light, dark = _source(shader.inputs["Light"]), _source(shader.inputs["Dark"])
        if light is not None:
            tree.links.new(light, shader.inputs["Light"])
        if dark is not None:
            tree.links.new(dark, shader.inputs["Dark"])
    for n in [n for n in tree.nodes if n.name == NODE or n.name.startswith(NODE + " ")]:
        tree.nodes.remove(n)
    return True, had_tint


def material_takes_toon(mat) -> bool:
    """takes_toon for a material already in a .blend: its KKBP role, and its name standing in for the
    game shader's."""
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
    """Rewires every KKBP Light Dark material of a scene imported by an older add-on to this one's
    lights: the tint on xukmi materials, the KKP rim where the game material has it, the toon split
    where TOON_SPLIT and the material take it. Returns the materials wired."""
    import bpy
    from . import outlines
    info = bundle_material_info(log)
    old = bpy.data.node_groups.get(GROUP)
    if old is not None:
        old.name = GROUP + " (old)"
    wired = shaded = rims = 0
    for mat in bpy.data.materials:
        tree = mat.node_tree
        if tree is None or mat.get("kkbp_id") is None or outlines.is_outline(mat):
            continue
        group = tree.nodes.get(NODE)
        ambient = float(group.inputs["Custom ambient"].default_value) if group is not None else custom_ambient(None)
        _, had_tint = remove_from_material(mat)
        rec = info.get(mat.name)
        if rec is not None:
            shader = rec.get("shader")
            tint = takes_point_lights(shader, rec.get("floats"))
            ambient = custom_ambient(rec.get("colors"))
            toon = TOON_SPLIT and takes_toon(shader, rec.get("role"))
            rim = kkp_rim(rec.get("colors"), rec.get("floats")) if (shader or "").startswith("xukmi/") else None
            stock = takes_stock(shader, rec.get("role"))
        else:
            tint, toon, rim, stock = had_tint, TOON_SPLIT and material_takes_toon(mat), None, False
        try:
            if apply_to_material(mat, ambient, tint, toon, rim, stock):
                wired += 1
                shaded += toon
                rims += rim is not None
        except Exception as e:
            log(f"Studio lights not wired on {mat.name}: {e}")
    if old is not None and old.users == 0:
        bpy.data.node_groups.remove(old)
    link_main_light()
    from . import emblems
    emblems.hide_empty(info, log)
    log(f"Studio lights rewired on {wired} material(s): the character light's toon split on {shaded}, "
        f"the KKP rim on {rims}")
    return wired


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
            rim = kkp_rim(m.colors, m.floats) if (m.shader or "").startswith("xukmi/") else None
            stock = takes_stock(m.shader, getattr(m, "role", None))
            try:
                if apply_to_material(mat, custom_ambient(m.colors), tint, toon, rim, stock):
                    tinted += tint
                    shaded += toon
            except Exception as e:  # a look match; never lose the character over it
                log(f"Studio lights not wired on {mat.name}: {e}")
    if shaded:
        log(f"the game's character light shades {shaded} material(s)")
    if tinted:
        log(f"Studio's point lights reach {tinted} xukmi material(s)")
    return tinted + shaded


CHARA_LAYER = 10              # KK draws the characters on Unity layer 10 ("Chara")


def lights_characters(meta: dict) -> bool:
    """Whether a baked directional light can be the characters' main light: Studio's character light,
    and any other directional light whose culling mask takes the characters' layer (a Studio
    directional light item, culling mask -1, does)."""
    if meta.get("type") != "directional":
        return False
    if item_state_is_chara_light(meta):
        return True
    mask = meta.get("culling_mask")
    return mask is not None and (int(mask) >> CHARA_LAYER) & 1 == 1


def item_state_is_chara_light(meta: dict) -> bool:
    from . import item_state
    return item_state.is_chara_light(meta)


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
    them: xukmi's and KK's character shaders have only a forward base pass, which draws Unity's
    brightest directional light and no other. Returns (colour (n, 3) linear, direction to it (n, 3)),
    or (None, None) without candidates."""
    if not candidates:
        return None, None
    rank = np.stack([light_importance(d) for d, _ in candidates], axis=1)
    best = np.argmax(rank, axis=1)
    cols = np.stack([r["col"] for _, r in candidates], axis=1)
    dirs = np.stack([main_dir(d) for d, _ in candidates], axis=1)
    idx = np.arange(len(best))
    if with_index:
        return cols[idx, best], dirs[idx, best], best
    return cols[idx, best], dirs[idx, best]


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


def key_scene(scene, tracks, frame_start: int, log=print, shadows: bool = True, ambient=None) -> int:
    """Keys the vertex light slots and the main light on the scene from the bake's lights: Studio's and
    the map's point lights, and the characters' main light (the brightest directional light that
    lights them, per frame: Studio's character light or a Studio directional light). Returns the
    slots used."""
    from . import anim, pose, space
    if tracks is None:
        return 0
    info = tracks.header.get("lights", {})
    n = None
    lights, mains = [], []
    for name, meta in info.items():
        if name not in tracks:
            continue
        data = pose.fill_gaps(tracks.full(name))
        n = len(data)
        rows = light_rows(data)
        if lights_characters(meta):
            mains.append((data, rows))
            continue
        if not takes_slot(meta):
            continue
        m = space.unity_to_blender(space.rows_to_matrices(data[:, :12]))
        rows["pos"] = np.asarray(m)[:, :3, 3]
        lights.append(rows)
    if n is None:
        return 0
    main, main_to, best = pick_main(mains, with_index=True) if mains else (None, None, None)
    frames = np.arange(n, dtype=np.float64) + frame_start
    curves = anim.Curves(scene, "KK2Blender Studio lights")
    for fc in [fc for fc in curves.fcurves if fc.data_path.startswith(('["kk2b_vl', '["kk2b_main', '["kk2b_stock'))]:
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
    to = np.nan_to_num(main_to) if main_to is not None else np.zeros((n, 3))
    scene[MAIN_DIR] = [float(x) for x in to[0]]
    scene[MAIN_ON] = 1.0 if main_to is not None else 0.0
    for c in range(3):
        curves.curve(f'["{MAIN_DIR}"]', c, frames, to[:, c], group="Studio lights")
    from . import item_state
    if main_to is not None and shadows:
        cast = np.stack([item_state.light_shadow(d) for d, _ in mains], axis=1)[np.arange(n), best].astype(np.float64)
    else:
        cast = np.zeros(n)
    scene[MAIN_SHADOW] = float(cast[0])
    curves.curve(f'["{MAIN_SHADOW}"]', 0, frames, cast, group="Studio lights", interpolation="CONSTANT")
    try:
        build_main_light(scene, to, frames, np.any(cast > 0.5))
    except Exception as e:  # a look match; never lose the scene over it
        log(f"the character light's shadows not drawn: {e}")
    delta = (np.nan_to_num(main) if main is not None else np.ones((n, 3))) - 1.0
    scene[MAIN] = [float(x) for x in delta[0]]
    for c in range(3):
        curves.curve(f'["{MAIN}"]', c, frames, delta[:, c], group="Studio lights")
    amb = scene_ambient(tracks, n, ambient)
    stock = (amb - BAKE_AMBIENT) / (0.6 + BAKE_AMBIENT) if amb is not None else np.zeros((n, 3))
    scene[STOCK] = [float(x) for x in stock[0]]
    for c in range(3):
        curves.curve(f'["{STOCK}"]', c, frames, stock[:, c], group="Studio lights")
    if amb is not None:
        f0 = stock_factor(delta[0], amb[0])
        log("KK's own character shaders at the scene's light level %.2f %.2f %.2f" % tuple(f0))
    if used:
        log(f"Studio lights: {len(used)} point/spot light(s) in the xukmi shaders' vertex light slots")
    if len(mains) > 1:
        log(f"the characters' main light: the brightest of {len(mains)} directional lights, per frame")
    return len(used)
