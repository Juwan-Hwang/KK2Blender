"""Blender enhancements beyond what Studio draws, each off by default (a default import is unchanged):

- Subdivision smoothing: a Subdivision Surface modifier on the characters' body, hair and clothes
  (viewport level 0, render level 1 or 2), placed after the armature, the Unity cloth cache and any
  cloth simulation, and before KKBP's outline Solidify, so outlines follow the smooth surface. Shape
  keys come before all modifiers, so they are unaffected.
- Motion blur: Blender's render motion blur with a shutter, for EEVEE and Cycles (Cycles' deformation
  blur on the characters, so the armature and the cloth cache blur too).
- Volumetric fog: when Studio's fog is on at some point of the clip, a volume box with a Principled
  Volume in the fog's colour, its density following the fog's per-frame on/off and colour. It takes the
  place of the compositor mist the import adds for fog.
"""

from __future__ import annotations

import bpy
import numpy as np

from . import anim, look, physics_math

SUBSURF = "KK2Blender subdivision"
FOG_OBJECT = "KK2Blender fog volume"
SMOOTH_ROLES = ("body", "hair", "outfit", "alt_outfit")


def character_meshes() -> list:
    """Meshes of imported characters to smooth: KKBP Parts with a body, hair or outfit role, without
    KKBP outline-only objects."""
    from . import outlines
    out = []
    for o in bpy.data.objects:
        if o.type != "MESH" or o.get("kkbp_role") not in SMOOTH_ROLES:
            continue
        mats = [m for m in o.data.materials if m is not None]
        if mats and all(outlines.is_outline(m) for m in mats):
            continue
        out.append(o)
    return out


def add_subdivision(objects, render_levels: int = 1) -> int:
    done = 0
    for obj in objects:
        mod = obj.modifiers.get(SUBSURF)
        if mod is None:
            mod = obj.modifiers.new(SUBSURF, "SUBSURF")
            index = physics_math.subdivision_index([m.type for m in obj.modifiers if m != mod])
            with bpy.context.temp_override(object=obj):
                bpy.ops.object.modifier_move_to_index(modifier=mod.name, index=index)
        mod.levels = 0
        mod.render_levels = int(max(1, min(render_levels, 2)))
        mod.show_viewport = True
        mod.show_render = True
        done += 1
    return done


def remove_subdivision(objects=None) -> int:
    n = 0
    for obj in objects if objects is not None else bpy.data.objects:
        mod = obj.modifiers.get(SUBSURF) if obj.type == "MESH" else None
        if mod is not None:
            obj.modifiers.remove(mod)
            n += 1
    return n


def set_motion_blur(on: bool, shutter: float = 0.5, objects=None):
    scene = bpy.context.scene
    r = scene.render
    r.use_motion_blur = bool(on)
    r.motion_blur_shutter = float(shutter)
    if on:
        cycles = getattr(scene, "cycles", None)
        for obj in objects if objects is not None else character_meshes():
            c = getattr(obj, "cycles", None)
            if c is not None:
                c.use_motion_blur = True
                c.use_deform_motion = True
                c.motion_steps = max(int(getattr(c, "motion_steps", 1)), 1)
        eevee = getattr(scene, "eevee", None)
        if eevee is not None and hasattr(eevee, "motion_blur_steps"):
            eevee.motion_blur_steps = max(int(eevee.motion_blur_steps), 1)
        return cycles is not None
    return False


def fog_info(folder):
    """(per-frame fog on, colour (F, 3) sRGB, start, height) from the export, or None when Studio's
    fog is never on."""
    ch = look.channels(folder.scene_tracks) if folder is not None else None
    effects = (folder.scene.get("effects") or {}).get("fog") or {} if folder is not None else {}
    if ch is not None and "fog_on" in ch:
        on = np.nan_to_num(ch["fog_on"]) > 0.5
        if not on.any():
            return None
        color = np.stack([look.get(ch, k, 0.5) for k in ("fog_r", "fog_g", "fog_b")], axis=1)
        start = float(np.nanmedian(look.get(ch, "fog_start", effects.get("start", 0.0) or 0.0)[on]))
        height = float(np.nanmedian(look.get(ch, "fog_height", effects.get("height", 10.0) or 10.0)[on]))
        return on, color, start, height
    if effects.get("enable"):
        n = folder.frame_count
        c = (effects.get("color") or [0.5, 0.5, 0.5])[:3]
        return np.ones(n, bool), np.tile(c, (n, 1)), float(effects.get("start", 0.0) or 0.0), \
            float(effects.get("height", 10.0) or 10.0)
    return None


def _scene_bounds():
    pts = []
    for o in bpy.data.objects:
        if o.type == "MESH" and o.name != FOG_OBJECT:
            for c in o.bound_box:
                pts.append(o.matrix_world @ __import__("mathutils").Vector(c))
    if not pts:
        return np.array([-50.0, -50.0, -1.0]), np.array([50.0, 50.0, 10.0])
    a = np.array([[p.x, p.y, p.z] for p in pts])
    return a.min(axis=0), a.max(axis=0)


def add_volumetric_fog(folder, frame_start: int, log=print):
    """The fog volume, or None when the export has no fog (the option then does nothing)."""
    info = fog_info(folder)
    if info is None:
        log("volumetric fog: Studio's fog is off in this scene, so no fog volume was added")
        return None
    on, color, start, height = info
    f = physics_math.fog_volume(color[0], start, height)
    lo, hi = _scene_bounds()
    pad = np.maximum((hi - lo) * 0.25, 5.0)
    lo, hi = lo - pad, hi + pad
    hi[2] = lo[2] + pad[2] + f["height"]
    old = bpy.data.objects.get(FOG_OBJECT)
    if old is not None:
        bpy.data.objects.remove(old)
    mesh = bpy.data.meshes.new(FOG_OBJECT)
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    verts = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    faces = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    mesh.from_pydata(verts, [], faces)
    obj = bpy.data.objects.new(FOG_OBJECT, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.display_type = "BOUNDS"
    mat = bpy.data.materials.new(FOG_OBJECT)
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    nodes.clear()
    out = nodes.new("ShaderNodeOutputMaterial")
    vol = nodes.new("ShaderNodeVolumePrincipled")
    mat.node_tree.links.new(vol.outputs[0], out.inputs["Volume"])
    mesh.materials.append(mat)
    lin = np.array([look.srgb_to_linear(c) for c in color])
    vol.inputs["Color"].default_value = (*lin[0], 1.0)
    vol.inputs["Density"].default_value = f["density"] * float(on[0])
    frames = np.arange(len(on), dtype=np.float64) + frame_start
    curves = anim.Curves(mat.node_tree, f"{FOG_OBJECT} (KK2Blender)")
    dens = f["density"] * on.astype(np.float64)
    curves.curve(f'nodes["{vol.name}"].inputs["Density"].default_value', 0, frames, dens, interpolation="CONSTANT")
    for i in range(3):
        curves.curve(f'nodes["{vol.name}"].inputs["Color"].default_value', i, frames, lin[:, i])
    log(f"volumetric fog: a fog volume up to {f['height']:.1f} m, density {f['density']:.3f} (approximate)")
    return obj


def remove_volumetric_fog() -> bool:
    old = bpy.data.objects.get(FOG_OBJECT)
    if old is None:
        return False
    bpy.data.objects.remove(old)
    return True
