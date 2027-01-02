"""Experimental: Studio's particle effects as approximate Blender particle systems.

Studio 0.1.10 exports each ParticleSystem on an item or the map (scene header "particles": main module,
emission, shape, colours, size, texture) and its emitter per frame ("particles:..." channels: world
matrix, emitting, live count, shown). This builds, per system, an emitter object that follows the
recorded emitter, with a particle system (count from the rate over the emitting frames, lifetime,
speed, size, gravity) instancing a small textured sprite. Unity's modules beyond these (curves over
lifetime other than colour, noise, sub-emitters, trails, billboarding) aren't reproduced.

Off by default: nothing is built on a default import. Emitters can be built later from the panel, and
shown or hidden at any time.
"""

from __future__ import annotations

from pathlib import Path

import bpy
import numpy as np

from . import anim, physics_math, pose, space

COLLECTION = "KK2Blender particles"
MODIFIER = "KK2B particles"
SOURCE = "kk2b_particles"  # emitter object: its channel name


def _sprite(name: str, s: dict, texture: Path | None):
    """A unit quad facing +Z with an emissive material: the particle each system instances."""
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(-0.5, -0.5, 0), (0.5, -0.5, 0), (0.5, 0.5, 0), (-0.5, 0.5, 0)], [], [(0, 1, 2, 3)])
    mesh.uv_layers.new(name="UVMap")
    obj = bpy.data.objects.new(name, mesh)
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "BLENDED"
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    nodes.clear()
    out = nodes.new("ShaderNodeOutputMaterial")
    emit = nodes.new("ShaderNodeEmission")
    transp = nodes.new("ShaderNodeBsdfTransparent")
    mix = nodes.new("ShaderNodeMixShader") if not s["additive"] else nodes.new("ShaderNodeAddShader")
    color = s["color"]
    emit.inputs["Color"].default_value = (*color[:3], 1.0)
    emit.inputs["Strength"].default_value = 1.0
    alpha_socket = None
    col_socket = None
    if texture is not None and texture.exists():
        tex = nodes.new("ShaderNodeTexImage")
        tex.image = bpy.data.images.load(str(texture), check_existing=True)
        col_socket, alpha_socket = tex.outputs["Color"], tex.outputs["Alpha"]
    stops = s["color_over_life"]
    if stops:
        info = nodes.new("ShaderNodeParticleInfo")
        div = nodes.new("ShaderNodeMath")
        div.operation = "DIVIDE"
        links.new(info.outputs["Age"], div.inputs[0])
        links.new(info.outputs["Lifetime"], div.inputs[1])
        ramp = nodes.new("ShaderNodeValToRGB")
        els = ramp.color_ramp.elements
        while len(els) > 1:
            els.remove(els[-1])
        els[0].position, els[0].color = stops[0][0], stops[0][1:]
        for st in stops[1:]:
            e = els.new(st[0])
            e.color = st[1:]
        links.new(div.outputs[0], ramp.inputs[0])
        tint = nodes.new("ShaderNodeMix")
        tint.data_type = "RGBA"
        tint.blend_type = "MULTIPLY"
        tint.inputs[0].default_value = 1.0
        links.new(ramp.outputs["Color"], tint.inputs[6])
        if col_socket is not None:
            links.new(col_socket, tint.inputs[7])
        else:
            tint.inputs[7].default_value = (*color[:3], 1.0)
        col_socket = tint.outputs[2]
        a_mul = nodes.new("ShaderNodeMath")
        a_mul.operation = "MULTIPLY"
        links.new(ramp.outputs["Alpha"], a_mul.inputs[0])
        if alpha_socket is not None:
            links.new(alpha_socket, a_mul.inputs[1])
        else:
            a_mul.inputs[1].default_value = color[3]
        alpha_socket = a_mul.outputs[0]
    if col_socket is not None:
        links.new(col_socket, emit.inputs["Color"])
    if s["additive"]:
        strength = nodes.new("ShaderNodeMath")
        strength.operation = "MULTIPLY"
        strength.inputs[1].default_value = 1.0
        if alpha_socket is not None:
            links.new(alpha_socket, strength.inputs[0])
        else:
            strength.inputs[0].default_value = color[3]
        links.new(strength.outputs[0], emit.inputs["Strength"])
        links.new(transp.outputs[0], mix.inputs[0])
        links.new(emit.outputs[0], mix.inputs[1])
    else:
        if alpha_socket is not None:
            links.new(alpha_socket, mix.inputs[0])
        else:
            mix.inputs[0].default_value = color[3]
        links.new(transp.outputs[0], mix.inputs[1])
        links.new(emit.outputs[0], mix.inputs[2])
    links.new(mix.outputs[0], out.inputs["Surface"])
    mesh.materials.append(mat)
    # Unity's particle renderers draw no shadow (KK's effect materials are unlit); in EEVEE every
    # transparent sprite casting one also made the shadow maps, redrawn each sample, far busier.
    if hasattr(obj, "visible_shadow"):
        obj.visible_shadow = False
    if hasattr(mat, "use_transparent_shadow"):
        mat.use_transparent_shadow = False
    return obj


def _emitter_mesh(name: str, s: dict):
    import bmesh
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    kind = s["shape"]
    r = max(s["shape_radius"], 1e-3)
    if kind in ("sphere", "hemisphere"):
        bmesh.ops.create_icosphere(bm, subdivisions=2, radius=r)
    elif kind in ("box", "boxshell"):
        bmesh.ops.create_cube(bm, size=1.0)
        bmesh.ops.scale(bm, vec=[max(v, 1e-3) for v in s["shape_box"]], verts=bm.verts)
    elif kind in ("cone", "conevolume", "circle"):
        bmesh.ops.create_circle(bm, cap_ends=True, segments=16, radius=r)
    else:
        bm.verts.new((0, 0, 0))
    bm.to_mesh(mesh)
    bm.free()
    return mesh


def build(folder, frame_start: int, log=print) -> list:
    """Builds every exported particle system as a Blender emitter. Returns the emitter objects."""
    from . import staging
    tracks = folder.scene_tracks
    info = (tracks.header.get("particles") or {}) if tracks is not None else {}
    if not info:
        log("particles: the export has no particle systems (Studio 0.1.10 exports them)")
        return []
    scene = bpy.context.scene
    coll = bpy.data.collections.get(COLLECTION)
    if coll is None:
        coll = bpy.data.collections.new(COLLECTION)
        scene.collection.children.link(coll)
    made = []
    fps = float(folder.fps)
    hidden = idle = 0
    for channel, meta in info.items():
        if not meta or channel not in tracks:
            continue
        data = tracks.full(channel)
        rows = pose.fill_gaps(data)
        emitting = np.nan_to_num(data[:, 12]) > 0.5
        shown = np.nan_to_num(data[:, 14]) > 0.5
        s = physics_math.particle_settings(meta, fps, emitting & shown, frame_start)
        # Nothing to draw: the game's renderer is off, or the system never emits in the recording
        # (an emitter of those would only add a burst at the first frame the game never showed).
        if not s["drawn"]:
            hidden += 1
            continue
        if s["count"] <= 0:
            idle += 1
            continue
        name = f"KK2B particles {meta.get('name', channel)}"
        obj = bpy.data.objects.new(name, _emitter_mesh(name, s))
        obj[SOURCE] = channel
        coll.objects.link(obj)
        frames = np.arange(len(rows), dtype=np.float64) + frame_start
        m = space.unity_to_blender(space.rows_to_matrices(rows[:, :12]))
        staging._key_transform(anim.Curves(obj, f"{name} (KK2Blender)"), frames, m)
        obj.display_type = "WIRE"
        mod = obj.modifiers.new(MODIFIER, "PARTICLE_SYSTEM")
        ps = mod.particle_system.settings
        ps.name = name
        ps.count = max(int(s["count"]), 1 if s["count"] > 0 else 0)
        ps.frame_start = float(s["frame_start"])
        ps.frame_end = float(max(s["frame_end"], s["frame_start"]))
        ps.lifetime = float(s["lifetime"])
        ps.emit_from = s["emit_from"] if s["emit_from"] != "VERT" or len(obj.data.vertices) else "VERT"
        ps.normal_factor = float(s["normal_factor"])
        ps.factor_random = float(s["factor_random"])
        ps.particle_size = max(float(s["particle_size"]), 1e-4)
        ps.size_random = float(s["size_random"])
        ps.effector_weights.gravity = float(s["gravity"])
        # The cache must cover the whole clip: Blender's default (frames 1-250) stops the particles
        # after 250 frames, and a bake (physics.bake_caches) only covers the cache's range.
        pc = mod.particle_system.point_cache
        pc.frame_start = int(frame_start)
        pc.frame_end = int(frame_start + len(rows) - 1)
        ps.render_type = "OBJECT"
        texfile = meta.get("texture_file")
        sprite = _sprite(f"{name} sprite", s, (folder.path / texfile) if texfile else None)
        coll.objects.link(sprite)
        sprite.hide_render = True
        try:
            sprite.hide_set(True)
        except RuntimeError:
            pass
        ps.instance_object = sprite
        ps.use_rotation_instance = True
        _face_camera(sprite, scene.camera, s["render_mode"])
        obj.show_instancer_for_render = False
        made.append(obj)
    if hidden or idle:
        log(f"particles: skipped {hidden} system(s) the game doesn't draw (renderer off) and {idle} that "
            "never emit in the recording")
    if made:
        log(f"particles: {len(made)} emitter(s) built (experimental approximation)")
    return made


def _face_camera(sprite, camera, render_mode: str) -> None:
    """Unity's particles are billboards facing the camera (render mode billboard, and near enough for
    stretch / vertical); the instanced quad faces +Z, so without this they lay flat and showed as thin
    streaks from a low camera. Each instance takes the sprite's rotation (use_rotation_instance), so the
    sprite copies the scene camera's rotation (the camera looks down its -Z, the quad faces its +Z).
    Horizontal billboards stay flat, facing up."""
    if camera is None or render_mode == "horizontalbillboard":
        return
    con = sprite.constraints.new("COPY_ROTATION")
    con.name = "KK2B face camera"
    con.target = camera


def emitters() -> list:
    return [o for o in bpy.data.objects if o.get(SOURCE)]


def set_visible(objs, on: bool) -> int:
    n = 0
    for o in objs:
        mod = o.modifiers.get(MODIFIER)
        if mod is None:
            continue
        mod.show_viewport = on
        mod.show_render = on
        n += 1
    return n
