"""Clothes emblems that the game doesn't draw.

A KK top with an emblem slot carries a small emblem mesh (`o_emblem_*`, shader `main_emblem`) whose
main texture is the emblem the card chose. With no emblem chosen the game leaves that texture unset,
the shader reads Unity's default (transparent black) and its cutout drops every pixel: nothing shows.
KKBP's bake of such a material has no texture to bake from and comes out solid white, so in Blender
the emblem mesh draws a white rectangle on the chest (PA-15 audit scene, frame 1). A game material
record of a `main_emblem` with no main texture of its own (only KKBP's light and dark bakes) is such
an emblem; the add-on draws it, and its outline copy, fully transparent.
"""

from __future__ import annotations

TAG = "kk2b_empty_emblem"


def is_empty_emblem(record: dict | None) -> bool:
    """Whether a game material record (a bundle's materials.json entry) is an emblem with no emblem
    texture: the game draws nothing for it."""
    if not record or not str(record.get("shader") or "").endswith("main_emblem"):
        return False
    for tex in record.get("textures") or []:
        if tex.get("raw") == "_MainTex" and not tex.get("variant") and tex.get("file"):
            return False
    return True


def _make_transparent(mat):
    tree = mat.node_tree
    out = next((n for n in tree.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None)
    if out is None:
        out = next((n for n in tree.nodes if n.type == "OUTPUT_MATERIAL"), None)
    if out is None:
        return False
    clear = tree.nodes.new("ShaderNodeBsdfTransparent")
    clear.name = clear.label = TAG
    clear.location = (out.location.x - 200, out.location.y - 200)
    tree.links.new(clear.outputs[0], out.inputs["Surface"])
    for attr, value in (("surface_render_method", "DITHERED"), ("use_transparent_shadow", True)):
        if hasattr(mat, attr):
            try:
                setattr(mat, attr, value)
            except (TypeError, ValueError):
                pass
    mat[TAG] = True
    return True


def hide_empty(records: dict, log=print) -> int:
    """Draws every empty emblem material of the .blend (records: {material name: game record}, as
    vertex_lights.bundle_material_info gives them) and the outline copies on the same meshes fully
    transparent. Returns the materials changed."""
    import bpy
    from . import outlines
    done = 0
    for obj in bpy.data.objects:
        if obj.type != "MESH":
            continue
        mats = [m for m in obj.data.materials if m is not None]
        empty = {str(m.get("kkbp_id")) for m in mats
                 if not outlines.is_outline(m) and is_empty_emblem(records.get(m.name))}
        if not empty:
            continue
        for m in mats:
            hit = (not outlines.is_outline(m) and str(m.get("kkbp_id")) in empty) or \
                  (outlines.is_outline(m) and str(m.get(outlines.OUTLINE)) in empty)
            if hit and m.node_tree is not None and not m.get(TAG) and _make_transparent(m):
                done += 1
    if done:
        log(f"{done} emblem material(s) without an emblem left undrawn, as the game draws them")
    return done
