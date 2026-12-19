"""A KK-like toon look for props: the base colour lit in two tones with a soft edge, as KK's item
shaders draw them, instead of a glossy PBR surface. EEVEE only (Shader to RGB); in Cycles the
material falls back to its diffuse colour."""

from __future__ import annotations

try:
    import bpy
except ImportError:  # the pure helpers (scene_light_level) run without Blender in the tests
    bpy = None

GROUP = "KK2Blender Toon"
SHADOW_FLOOR = 0.72  # the Shadow input's default (staging.TOON_SHADOW)


def _group():
    g = bpy.data.node_groups.get(GROUP)
    if g is not None and "Shadow Tint" in g.interface.items_tree:
        return g
    if g is not None:
        g.name = GROUP + " (0.1.7)"  # an older file's group, without the shadow tint
    g = bpy.data.node_groups.new(GROUP, "ShaderNodeTree")
    g.interface.new_socket("Color", in_out="INPUT", socket_type="NodeSocketColor").default_value = (0.8, 0.8, 0.8, 1)
    shade = g.interface.new_socket("Shadow", in_out="INPUT", socket_type="NodeSocketFloat")
    shade.default_value, shade.min_value, shade.max_value = SHADOW_FLOOR, 0.0, 1.0
    g.interface.new_socket("Emission", in_out="INPUT", socket_type="NodeSocketColor").default_value = (0, 0, 0, 1)
    g.interface.new_socket("Shadow Tint", in_out="INPUT", socket_type="NodeSocketColor").default_value = (1, 1, 1, 1)
    g.interface.new_socket("Shader", in_out="OUTPUT", socket_type="NodeSocketShader")
    n, l = g.nodes, g.links
    gin, gout = n.new("NodeGroupInput"), n.new("NodeGroupOutput")
    diffuse = n.new("ShaderNodeBsdfDiffuse")
    to_rgb = n.new("ShaderNodeShaderToRGB")
    ramp = n.new("ShaderNodeValToRGB")
    ramp.color_ramp.interpolation = "EASE"
    ramp.color_ramp.elements[0].position = 0.18
    ramp.color_ramp.elements[1].position = 0.26
    bw = n.new("ShaderNodeRGBToBW")
    lit_bw = n.new("ShaderNodeRGBToBW")
    # The shaded side: the shadow floor times the shadow tint (KK's shadow colour with the scene's
    # ambient shadow, look.shadow_tint); the lit side: the colour as it is.
    dark = n.new("ShaderNodeMix")
    dark.data_type, dark.blend_type = "RGBA", "MULTIPLY"
    dark.inputs[0].default_value = 1.0
    shade_rgb = n.new("ShaderNodeCombineColor")
    side = n.new("ShaderNodeMix")
    side.data_type = "RGBA"
    side.inputs[7].default_value = (1, 1, 1, 1)
    mix = n.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.blend_type = "MULTIPLY"
    mix.inputs[0].default_value = 1.0
    emit = n.new("ShaderNodeEmission")
    add = n.new("ShaderNodeAddShader")
    emit2 = n.new("ShaderNodeEmission")
    l.new(diffuse.outputs[0], to_rgb.inputs[0])
    l.new(to_rgb.outputs["Color"], bw.inputs[0])
    l.new(bw.outputs[0], ramp.inputs[0])
    for c in ("Red", "Green", "Blue"):
        l.new(gin.outputs["Shadow"], shade_rgb.inputs[c])
    l.new(shade_rgb.outputs[0], dark.inputs[6])
    l.new(gin.outputs["Shadow Tint"], dark.inputs[7])
    l.new(ramp.outputs["Color"], lit_bw.inputs[0])
    l.new(lit_bw.outputs[0], side.inputs[0])
    l.new(dark.outputs[2], side.inputs[6])
    l.new(gin.outputs["Color"], mix.inputs[6])
    l.new(side.outputs[2], mix.inputs[7])
    _add_scene_light(g, mix.outputs[2], emit.inputs["Color"])
    l.new(gin.outputs["Emission"], emit2.inputs["Color"])
    l.new(emit.outputs[0], add.inputs[0])
    l.new(emit2.outputs[0], add.inputs[1])
    l.new(add.outputs[0], gout.inputs["Shader"])
    return g


SCENE_LIGHT = "KK2B scene light"


def _add_scene_light(g, colour_out, emit_in):
    """The scene's light level on the toon colour: the lit and shaded sides both times Unity's ambient
    light (colour x intensity, set by set_scene_light), so a night map is as dark as it is in the game.
    Light Cancel (Shadow input lifted from TOON_SHADOW to 1) draws the item unlit, without it."""
    n, l = g.nodes, g.links
    gin = next(x for x in n if x.type == "GROUP_INPUT")
    light = n.new("ShaderNodeRGB")
    light.name = light.label = SCENE_LIGHT
    light.outputs[0].default_value = (1, 1, 1, 1)
    cancel = n.new("ShaderNodeMapRange")
    cancel.name = SCENE_LIGHT + " cancel"
    cancel.inputs["From Min"].default_value = SHADOW_FLOOR
    cancel.inputs["From Max"].default_value = 1.0
    cancel.clamp = True
    l.new(gin.outputs["Shadow"], cancel.inputs["Value"])
    level = n.new("ShaderNodeMix")
    level.name = SCENE_LIGHT + " mix"
    level.data_type = "RGBA"
    l.new(cancel.outputs["Result"], level.inputs[0])
    l.new(light.outputs[0], level.inputs[6])
    level.inputs[7].default_value = (1, 1, 1, 1)
    times = n.new("ShaderNodeMix")
    times.name = SCENE_LIGHT + " multiply"
    times.data_type, times.blend_type = "RGBA", "MULTIPLY"
    times.inputs[0].default_value = 1.0
    l.new(colour_out, times.inputs[6])
    l.new(level.outputs[2], times.inputs[7])
    l.new(times.outputs[2], emit_in)


def scene_light_level(ambient) -> tuple:
    """Unity's ambient light as the props' light level: colour x intensity (scene.json effects.ambient,
    [r, g, b, intensity]), each channel at most 1. None when the export has no ambient."""
    if not ambient or len(ambient) < 3:
        return None
    k = float(ambient[3]) if len(ambient) > 3 else 1.0
    return tuple(min(max(float(c) * k, 0.0), 1.0) for c in ambient[:3])


def set_scene_light(ambient, log=print):
    """Sets the toon group's scene light from effects.ambient; a group from an older add-on gets the
    node first (props imported before 0.1.17 follow it too). Returns the level or None."""
    level = scene_light_level(ambient)
    g = bpy.data.node_groups.get(GROUP)
    if level is None or g is None:
        return None
    node = g.nodes.get(SCENE_LIGHT)
    if node is None:
        emit = next((x for x in g.nodes if x.type == "EMISSION" and x.inputs["Color"].is_linked
                     and x.inputs["Color"].links[0].from_node.type == "MIX"), None)
        if emit is None:
            log("props' scene light not set: toon group not recognised")
            return None
        src = emit.inputs["Color"].links[0].from_socket
        g.links.remove(emit.inputs["Color"].links[0])
        _add_scene_light(g, src, emit.inputs["Color"])
        node = g.nodes[SCENE_LIGHT]
    node.outputs[0].default_value = (*level, 1.0)
    log("props lit at the scene's ambient light level %.2f %.2f %.2f" % level)
    return level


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
