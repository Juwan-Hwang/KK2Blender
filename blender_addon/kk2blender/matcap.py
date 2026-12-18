"""Material Editor's matcap shaders ("BetterMatcap" and its kin) drawn as the game draws them.

A matcap shader has no diffuse colour of its own: the game draws the `_Matcap` texture (a picture of a
lit sphere) looked up by the surface's view-space reflection, as an unlit emission, so a metal part
shows bright highlights and dark reflections that move with the camera. KKBP's bake can't hold that:
its light and dark textures are one flat colour, the matcap's average, which on a chrome matcap is a
dark grey that the game's colour grading takes to black (the PA-15 headphone frame, drawn light grey
in the game, came out black).

BetterMatcap (MaterialEditor's shader, an Amplify graph) computes, in Unity's view space (camera
looking down -Z; Blender's camera space looks down +Z, so the nodes flip Z):

    r  = reflect(position, normal)          # the position is not normalised
    uv = saturate(r.xy / (2 sqrt(r.x^2 + r.y^2 + (r.z + 1)^2)) + 0.5)

and emits matcap(uv) over a black Standard surface (Albedo 0; its small dielectric specular is left
out here). This module re-implements that lookup in Blender nodes (no shader code is copied) and puts
it in front of the KKBP material's Light and Dark inputs: both become the bake's light colour times
matcap(uv) / the bake's average, which is matcap(uv) where the bake is the flat average, and keeps the
part unlit like the game (no dark side).
"""

from __future__ import annotations

import os

import numpy as np

NODE = "kk2b matcap"
KEYS = ("matcap",)            # a game shader whose name holds one of these draws `_Matcap`
RAW = "_Matcap"


def srgb_to_linear(c):
    c = np.clip(np.asarray(c, dtype=np.float64), 0.0, None)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def is_matcap_shader(shader: str | None) -> bool:
    low = (shader or "").lower()
    return any(k in low for k in KEYS) and not low.startswith("xukmi/")


def matcap_texture(material):
    """The `_Matcap` texture of a bundle material whose game shader is a matcap shader, or None."""
    if not is_matcap_shader(getattr(material, "shader", None)):
        return None
    for t in getattr(material, "textures", ()):
        if t.raw == RAW and t.file is not None:
            return t
    return None


def matcap_uv(position, normal) -> np.ndarray:
    """Reference for the node graph: BetterMatcap's texture coordinate from a view-space position and
    unit normal (Unity's view space, the camera looking down -Z)."""
    p = np.asarray(position, dtype=np.float64)
    n = np.asarray(normal, dtype=np.float64)
    n = n / max(float(np.linalg.norm(n)), 1e-12)
    r = p - 2.0 * float(p @ n) * n
    m = 2.0 * np.sqrt(r[0] ** 2 + r[1] ** 2 + (r[2] + 1.0) ** 2)
    m = max(float(m), 1e-12)
    return np.clip(r[:2] / m + 0.5, 0.0, 1.0)


def mean_linear(pixels, channels: int = 4) -> np.ndarray:
    """The linear colour of an image's sRGB average (the bake's flat colour), from Blender's flat
    pixel buffer of an 8-bit sRGB image (values are the stored sRGB codes / 255)."""
    px = np.asarray(pixels, dtype=np.float64).reshape(-1, channels)
    return srgb_to_linear(px[:, :3].mean(axis=0))


# --- Blender side ---------------------------------------------------------------------------------

def _uv_nodes(tree, x, y):
    """Nodes computing BetterMatcap's lookup; returns the output socket carrying (u, v, 0)."""
    nodes, links = tree.nodes, tree.links
    made = []

    def node(kind, label, dx, dy):
        n = nodes.new(kind)
        n.name = n.label = f"{NODE} {label}"
        n.location = (x + dx, y + dy)
        made.append(n)
        return n

    geo = node("ShaderNodeNewGeometry", "geometry", 0, 0)
    pos = node("ShaderNodeVectorTransform", "position", 200, 60)
    pos.vector_type, pos.convert_from, pos.convert_to = "POINT", "WORLD", "CAMERA"
    links.new(geo.outputs["Position"], pos.inputs[0])
    nrm = node("ShaderNodeVectorTransform", "normal", 200, -120)
    nrm.vector_type, nrm.convert_from, nrm.convert_to = "NORMAL", "WORLD", "CAMERA"
    links.new(geo.outputs["Normal"], nrm.inputs[0])
    # Blender's camera space looks down +Z (in EEVEE too); Unity's view space down -Z: flip Z.
    pos_u = node("ShaderNodeVectorMath", "position unity", 300, 60)
    pos_u.operation = "MULTIPLY"
    pos_u.inputs[1].default_value = (1.0, 1.0, -1.0)
    links.new(pos.outputs[0], pos_u.inputs[0])
    nrm_u = node("ShaderNodeVectorMath", "normal unity", 300, -120)
    nrm_u.operation = "MULTIPLY"
    nrm_u.inputs[1].default_value = (1.0, 1.0, -1.0)
    links.new(nrm.outputs[0], nrm_u.inputs[0])
    refl = node("ShaderNodeVectorMath", "reflect", 400, 0)
    refl.operation = "REFLECT"           # a - 2 dot(a, n) n with n normalised
    links.new(pos_u.outputs["Vector"], refl.inputs[0])
    links.new(nrm_u.outputs["Vector"], refl.inputs[1])
    shift = node("ShaderNodeVectorMath", "shift", 580, -80)
    shift.operation = "ADD"
    shift.inputs[1].default_value = (0.0, 0.0, 1.0)
    links.new(refl.outputs["Vector"], shift.inputs[0])
    length = node("ShaderNodeVectorMath", "length", 760, -80)
    length.operation = "LENGTH"
    links.new(shift.outputs["Vector"], length.inputs[0])
    m = node("ShaderNodeMath", "m", 940, -80)
    m.operation = "MULTIPLY"
    m.inputs[1].default_value = 2.0
    links.new(length.outputs["Value"], m.inputs[0])
    safe = node("ShaderNodeMath", "safe", 1100, -80)
    safe.operation = "MAXIMUM"
    safe.inputs[1].default_value = 1e-6
    links.new(m.outputs[0], safe.inputs[0])
    inv = node("ShaderNodeMath", "inverse", 1260, -80)
    inv.operation = "DIVIDE"
    inv.inputs[0].default_value = 1.0
    links.new(safe.outputs[0], inv.inputs[1])
    flat = node("ShaderNodeVectorMath", "xy", 940, 60)
    flat.operation = "MULTIPLY"
    flat.inputs[1].default_value = (1.0, 1.0, 0.0)
    links.new(refl.outputs["Vector"], flat.inputs[0])
    scale = node("ShaderNodeVectorMath", "scale", 1420, 40)
    scale.operation = "SCALE"
    links.new(flat.outputs["Vector"], scale.inputs[0])
    links.new(inv.outputs[0], scale.inputs["Scale"])
    centre = node("ShaderNodeVectorMath", "centre", 1580, 40)
    centre.operation = "ADD"
    centre.inputs[1].default_value = (0.5, 0.5, 0.0)
    links.new(scale.outputs["Vector"], centre.inputs[0])
    clamp = node("ShaderNodeMapRange", "saturate", 1740, 40)
    clamp.data_type = "FLOAT_VECTOR"
    clamp.clamp = True
    links.new(centre.outputs["Vector"], clamp.inputs["Vector"])
    return clamp.outputs["Vector"]


def _bake_mean(socket, fallback_path: str | None) -> np.ndarray | None:
    """The linear average of the image feeding a KKBP input, else of the matcap file."""
    import bpy
    n = socket.node
    img = getattr(n, "image", None) if n.type == "TEX_IMAGE" else None
    try:
        if img is not None and img.size[0] > 0:
            return mean_linear(np.array(img.pixels[:], dtype=np.float32), img.channels)
    except Exception:
        pass
    if fallback_path and os.path.isfile(fallback_path):
        im = bpy.data.images.load(fallback_path, check_existing=True)
        return mean_linear(np.array(im.pixels[:], dtype=np.float32), im.channels)
    return None


def apply_to_material(mat, matcap_path: str) -> bool:
    """Draws the matcap in front of the Light and Dark inputs of a KKBP Light Dark material."""
    import bpy
    tree = mat.node_tree
    if tree is None or tree.nodes.get(f"{NODE} image") is not None:
        return False
    shader = tree.nodes.get("shader")
    if shader is None or shader.type != "GROUP" or "Light" not in shader.inputs or "Dark" not in shader.inputs:
        return False
    light_in, dark_in = shader.inputs["Light"], shader.inputs["Dark"]
    if not light_in.is_linked:
        return False
    if not os.path.isfile(matcap_path):
        return False
    light = light_in.links[0].from_socket
    mean = _bake_mean(light, matcap_path)
    if mean is None or float(np.max(mean)) <= 1e-6:
        return False
    x, y = shader.location.x - 2600, shader.location.y + 700
    uv = _uv_nodes(tree, x, y)
    tex = tree.nodes.new("ShaderNodeTexImage")
    tex.name = tex.label = f"{NODE} image"
    tex.image = bpy.data.images.load(matcap_path, check_existing=True)
    tex.extension = "EXTEND"
    tex.interpolation = "Linear"
    tex.location = (x + 1950, y)
    tree.links.new(uv, tex.inputs["Vector"])
    # matcap / bake average, per channel (a channel the bake has at 0 stays as the bake has it)
    inv = [1.0 / float(c) if c > 1e-6 else 0.0 for c in mean]
    norm = tree.nodes.new("ShaderNodeMix")
    norm.data_type = "RGBA"
    norm.blend_type = "MULTIPLY"
    norm.name = norm.label = f"{NODE} ratio"
    norm.inputs["Factor"].default_value = 1.0
    norm.inputs["B"].default_value = (*inv, 1.0)
    norm.location = (x + 2250, y)
    tree.links.new(tex.outputs["Color"], norm.inputs["A"])
    out = tree.nodes.new("ShaderNodeMix")
    out.data_type = "RGBA"
    out.blend_type = "MULTIPLY"
    out.name = out.label = f"{NODE} light"
    out.inputs["Factor"].default_value = 1.0
    out.location = (x + 2450, y)
    tree.links.new(light, out.inputs["A"])
    tree.links.new(norm.outputs["Result"], out.inputs["B"])
    # unlit in the game: the dark side draws the same colour
    tree.links.new(out.outputs["Result"], light_in)
    tree.links.new(out.outputs["Result"], dark_in)
    return True


def apply_character(parts, bundle, log=print) -> int:
    """The matcap look on every KKBP material of a character whose game shader is a matcap shader."""
    from . import outlines
    info = {m.id: m for m in getattr(bundle, "materials", ())}
    done = 0
    seen = set()
    for obj in parts:
        if obj.type != "MESH":
            continue
        for mat in obj.data.materials:
            if mat is None or id(mat) in seen or outlines.is_outline(mat):
                continue
            seen.add(id(mat))
            m = info.get(mat.get("kkbp_id"))
            tex = matcap_texture(m) if m is not None else None
            if tex is None:
                continue
            try:
                done += apply_to_material(mat, str(tex.file))
            except Exception as e:  # a look match; never lose the character over it
                log(f"matcap not drawn on {mat.name}: {e}")
    if done:
        log(f"matcap shaders drawn as the game draws them on {done} material(s)")
    return done
