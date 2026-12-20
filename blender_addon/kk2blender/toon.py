"""Props and maps lit by the scene's real lights (0.1.19), as KK's item shaders draw them: colour x
toon shading x (light x 0.6 + ambient), the light term flat (it doesn't fall off with N.L), the
shading a two-tone ramp. Like the characters (toon_lights.py), Shader to RGB on a white diffuse
measures the real light twice, with the surface's normal, E(N), and turned to the props' main light
(`kk2b_prop_dir`: Unity's brightest directional light that lights the default layer), E(L): the
colour is the base colour x max(E(N), E(L)), on the shaded side (E(N) / E(L) under the ramp) also x
the shadow floor and KK's shadow tint. The lights' strengths carry the 0.6 (staging.light_power).
Light Cancel (the Shadow input lifted from SHADOW_FLOOR to 1) draws the item unlit. Before 0.1.19 a two-tone ramp picked a
shadow floor and the colour was multiplied by Unity's ambient level, a value read from the scene; that
is gone. EEVEE only (Shader to RGB); in Cycles the material falls back to its diffuse colour."""

from __future__ import annotations

try:
    import bpy
except ImportError:
    bpy = None

GROUP = "KK2Blender Toon"
SHADOW_FLOOR = 0.72  # the Shadow input's default (staging.TOON_SHADOW)
VERSION = 3          # 0.1.19: real lights
PROP_DIR = "kk2b_prop_dir"
PROP_ON = "kk2b_prop_on"


def _build(g):
    """(Re)builds the group's nodes: Color x received light (or x 1 under Light Cancel) + Emission."""
    # the sockets stay as they are (the props' links to them), only the nodes inside are rebuilt
    have = {i.name for i in g.interface.items_tree}
    g.nodes.clear()
    if "Color" not in have:
        g.interface.new_socket("Color", in_out="INPUT", socket_type="NodeSocketColor").default_value = (0.8, 0.8, 0.8, 1)
    if "Shadow" not in have:
        shade = g.interface.new_socket("Shadow", in_out="INPUT", socket_type="NodeSocketFloat")
        shade.default_value, shade.min_value, shade.max_value = SHADOW_FLOOR, 0.0, 1.0
    if "Emission" not in have:
        g.interface.new_socket("Emission", in_out="INPUT", socket_type="NodeSocketColor").default_value = (0, 0, 0, 1)
    if "Shadow Tint" not in have:
        g.interface.new_socket("Shadow Tint", in_out="INPUT", socket_type="NodeSocketColor").default_value = (1, 1, 1, 1)
    if "Shader" not in have:
        g.interface.new_socket("Shader", in_out="OUTPUT", socket_type="NodeSocketShader")
    n, l = g.nodes, g.links
    gin, gout = n.new("NodeGroupInput"), n.new("NodeGroupOutput")

    def received(normal=None):
        d = n.new("ShaderNodeBsdfDiffuse")
        d.inputs["Color"].default_value = (1, 1, 1, 1)
        if normal is not None:
            l.new(normal, d.inputs["Normal"])
        rgb = n.new("ShaderNodeShaderToRGB")
        l.new(d.outputs[0], rgb.inputs[0])
        return rgb.outputs["Color"]

    def attr(name, socket):
        a = n.new("ShaderNodeAttribute")
        a.attribute_type = "VIEW_LAYER"
        a.attribute_name = name
        return a.outputs[socket]

    def bw(c):
        x = n.new("ShaderNodeRGBToBW")
        l.new(c, x.inputs[0])
        return x.outputs[0]

    def math(op, a, b):
        m = n.new("ShaderNodeMath")
        m.operation = op
        for i, v in enumerate((a, b)):
            if isinstance(v, (int, float)):
                m.inputs[i].default_value = float(v)
            else:
                l.new(v, m.inputs[i])
        return m.outputs[0]

    on = math("GREATER_THAN", attr(PROP_ON, "Fac"), 0.5)
    norm = n.new("ShaderNodeVectorMath")
    norm.operation = "NORMALIZE"
    l.new(attr(PROP_DIR, "Vector"), norm.inputs[0])
    e_n, e_l = received(), received(norm.outputs["Vector"])
    mx = n.new("ShaderNodeVectorMath")
    mx.operation = "MAXIMUM"
    l.new(e_n, mx.inputs[0])
    l.new(e_l, mx.inputs[1])
    level = n.new("ShaderNodeMix")
    level.data_type = "RGBA"
    l.new(on, level.inputs[0])
    l.new(e_n, level.inputs[6])
    l.new(mx.outputs["Vector"], level.inputs[7])
    # the two tones: E(N) / E(L) under KK's ramp (lit where it passes), else the shadow floor x tint
    ratio = math("DIVIDE", bw(e_n), math("MAXIMUM", bw(e_l), 1e-4))
    ramp = n.new("ShaderNodeMapRange")
    ramp.interpolation_type = "SMOOTHSTEP"
    ramp.inputs["From Min"].default_value = 0.42
    ramp.inputs["From Max"].default_value = 0.52
    l.new(ratio, ramp.inputs["Value"])
    lit = math("ADD", math("MULTIPLY", on, ramp.outputs["Result"]), math("SUBTRACT", 1.0, on))
    shade_rgb = n.new("ShaderNodeCombineColor")
    for c in ("Red", "Green", "Blue"):
        l.new(gin.outputs["Shadow"], shade_rgb.inputs[c])
    dark = n.new("ShaderNodeMix")
    dark.data_type, dark.blend_type = "RGBA", "MULTIPLY"
    dark.inputs[0].default_value = 1.0
    l.new(shade_rgb.outputs[0], dark.inputs[6])
    l.new(gin.outputs["Shadow Tint"], dark.inputs[7])
    side = n.new("ShaderNodeMix")
    side.data_type = "RGBA"
    l.new(lit, side.inputs[0])
    l.new(dark.outputs[2], side.inputs[6])
    side.inputs[7].default_value = (1, 1, 1, 1)
    shaded = n.new("ShaderNodeMix")
    shaded.data_type, shaded.blend_type = "RGBA", "MULTIPLY"
    shaded.inputs[0].default_value = 1.0
    l.new(side.outputs[2], shaded.inputs[6])
    l.new(level.outputs[2], shaded.inputs[7])
    # Light Cancel: unlit
    cancel = n.new("ShaderNodeMapRange")
    cancel.inputs["From Min"].default_value = SHADOW_FLOOR
    cancel.inputs["From Max"].default_value = 1.0
    cancel.clamp = True
    l.new(gin.outputs["Shadow"], cancel.inputs["Value"])
    light = n.new("ShaderNodeMix")
    light.data_type = "RGBA"
    l.new(cancel.outputs["Result"], light.inputs[0])
    l.new(shaded.outputs[2], light.inputs[6])
    light.inputs[7].default_value = (1, 1, 1, 1)
    times = n.new("ShaderNodeMix")
    times.data_type, times.blend_type = "RGBA", "MULTIPLY"
    times.inputs[0].default_value = 1.0
    l.new(gin.outputs["Color"], times.inputs[6])
    l.new(light.outputs[2], times.inputs[7])
    emit, emit2, add = n.new("ShaderNodeEmission"), n.new("ShaderNodeEmission"), n.new("ShaderNodeAddShader")
    l.new(times.outputs[2], emit.inputs["Color"])
    l.new(gin.outputs["Emission"], emit2.inputs["Color"])
    l.new(emit.outputs[0], add.inputs[0])
    l.new(emit2.outputs[0], add.inputs[1])
    l.new(add.outputs[0], gout.inputs["Shader"])
    g["kk2b_toon_version"] = VERSION
    return g


def _group():
    g = bpy.data.node_groups.get(GROUP)
    if g is not None and g.get("kk2b_toon_version") == VERSION:
        return g
    if g is None:
        g = bpy.data.node_groups.new(GROUP, "ShaderNodeTree")
    return _build(g)


def refresh(log=print) -> bool:
    """Rebuilds an older file's toon group in place (its props then take the real lights)."""
    g = bpy.data.node_groups.get(GROUP)
    if g is None or g.get("kk2b_toon_version") == VERSION:
        return False
    _build(g)
    log("props and maps now lit by the scene's real lights")
    return True


def apply(mat):
    """Replaces a glTF material's Principled surface with the toon group, keeping its base colour
    (texture or value), alpha and emission."""
    if mat is None or not mat.use_nodes or mat.get("kk2b_toon"):
        return
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = next((x for x in nodes if x.type == "BSDF_PRINCIPLED"), None)
    out = next((x for x in nodes if x.type == "OUTPUT_MATERIAL"), None)
    if bsdf is None or out is None:
        return
    toon = nodes.new("ShaderNodeGroup")
    toon.node_tree = _group()
    toon.location = (bsdf.location.x, bsdf.location.y - 400)
    for name, target in (("Base Color", "Color"), ("Emission Color", "Emission")):
        src = bsdf.inputs.get(name)
        if src is None:
            continue
        link = next((x for x in links if x.to_socket == src), None)
        if link is not None:
            links.new(link.from_socket, toon.inputs[target])
        elif name == "Base Color":
            toon.inputs[target].default_value = src.default_value
    surface = toon.outputs["Shader"]
    alpha = bsdf.inputs.get("Alpha")
    alpha_link = next((x for x in links if alpha is not None and x.to_socket == alpha), None)
    if alpha_link is not None or (alpha is not None and alpha.default_value < 1.0):
        transparent = nodes.new("ShaderNodeBsdfTransparent")
        mix = nodes.new("ShaderNodeMixShader")
        if alpha_link is not None:
            links.new(alpha_link.from_socket, mix.inputs[0])
        else:
            mix.inputs[0].default_value = alpha.default_value
        links.new(transparent.outputs[0], mix.inputs[1])
        links.new(surface, mix.inputs[2])
        surface = mix.outputs[0]
    links.new(surface, out.inputs["Surface"])
    mat["kk2b_toon"] = True
