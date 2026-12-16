"""Experimental: simulate the game's cloth and dynamic bones in Blender instead of playing the recording.

The bake always records what the game simulated (Unity Cloth vertices when the exporter's "Record Unity
cloth vertices" is on, every bone's pose), and that stays the default. Studio 0.1.10 also exports the
settings of each Unity Cloth and dynamic bone chain; with them, each garment or chain can be switched,
at any time after import and back, between:

- "unity" / "recorded": the game's result (the point cache, the recorded bone keys);
- "blender": a Blender Cloth modifier (pinned by Unity's max distance, colliding with the body and the
  cloth's colliders), or a spring-bone simulation of the chain baked onto a hidden proxy armature that
  the chain's bones copy (Copy Transforms in local space, muted in "recorded" mode).

Nothing here runs on a default import; switching only turns modifiers and constraints on and off, so
no re-import is needed. The export folder (scene["kk2b_folder"]) must still be there for the first
switch of a garment or chain, since its settings and the recorded root motion are read from it.
"""

from __future__ import annotations

import json

import bpy
import numpy as np

from . import anim, cloth, physics_math, pose, space

BONE_MAP = "kk2b_bone_map"            # armature: {game transform path: Blender bone name}
PHYSICS_REST = "kk2b_physics_rest"    # armature: {path: {"rest": 16 floats, "scale": 3}} for physics bones
CHARACTER = "kk2b_character"          # armature: the character's id in scene.json
CLOTH_INFO = "kk2b_cloth"             # armature: {mesh id: {"path", "ordinal", "cache"}}
CLOTH_MODE = "kk2b_cloth_mode"        # cloth object: "unity" or "blender"
BONE_PHYSICS = "kk2b_bone_physics"    # armature: {component: {"bones": [...], "mode": ...}}

SIM_MODIFIER = "KK2Blender cloth sim"
CACHE_MODIFIER = "KK2Blender cloth"   # cloth.py's Unity point cache
PIN_GROUP = "KK2B cloth pin"
COLLISION_MODIFIER = "KK2Blender collision"
CONSTRAINT = "KK2B physics"


def _json(obj, key, default):
    try:
        return json.loads(obj.get(key)) if obj.get(key) else default
    except (TypeError, ValueError):
        return default


# ---- import-time records (no visible change) ----------------------------------------------------

def physics_paths(header: dict) -> set:
    """Game transform paths the physics settings refer to: chain particles and colliders."""
    paths = set()
    for info in (header.get("dynamic_bones") or {}).values():
        if not info:
            continue
        for p in info.get("particles") or []:
            if p.get("transform"):
                paths.add(p["transform"])
                if int(p.get("parent", -1)) < 0 and "/" in p["transform"]:
                    paths.add(parent_path(p["transform"]))
    return paths


def parent_path(path: str) -> str:
    """The game path of a transform's parent ("" for a child of the character root)."""
    return path.rsplit("/", 1)[0] if "/" in path else ""


def store_bone_map(arm, matches: dict, rest: dict, scales: dict, header: dict):
    """Called by character.apply_bones: remembers which Blender bone each game path became, and the
    rest data the bone physics needs to turn game matrices into pose keys."""
    bone_map = {m.path: bid for bid, m in matches.items()}
    arm[BONE_MAP] = json.dumps(bone_map)
    wanted = physics_paths(header)
    rests = {}
    for path in wanted:
        bid = bone_map.get(path)
        if bid is None or bid not in rest:
            continue
        rests[path] = {"rest": [float(v) for v in np.asarray(rest[bid]).reshape(16)],
                       "scale": [float(v) for v in scales.get(bid, (1.0, 1.0, 1.0))]}
    arm[PHYSICS_REST] = json.dumps(rests)


# ---- the export folder ----------------------------------------------------------------------------

def character_tracks(arm):
    """(ExportFolder, character tracks) for an imported character, from the folder it came from."""
    from . import scenefile
    path = bpy.context.scene.get("kk2b_folder")
    if not path:
        raise RuntimeError("this scene doesn't remember its export folder; import it again")
    folder = scenefile.open_folder(path)
    cid = arm.get(CHARACTER)
    info = next((c for c in folder.scene.get("characters", []) if c.get("id") == cid), None)
    if info is None:
        raise RuntimeError(f"character {cid} isn't in {path}")
    return folder, folder.character_tracks(info)


KKBP_KEY = "kkbp_key"
KKBP_ROLE = "kkbp_role"


def _parts(arm, roles=None):
    """The character's mesh Parts (KKBP tags each with the character's key and its role)."""
    key = arm.get(KKBP_KEY)
    out = []
    for o in bpy.data.objects:
        if o.type != "MESH" or not o.users_collection:
            continue
        mine = o.get(KKBP_KEY) == key if key is not None else _under(o, arm)
        if mine and (roles is None or o.get(KKBP_ROLE) in roles):
            out.append(o)
    return out


def _under(obj, arm):
    p = obj.parent
    while p is not None:
        if p == arm:
            return True
        p = p.parent
    return any(m.type == "ARMATURE" and m.object == arm for m in obj.modifiers)


# ---- cloth ------------------------------------------------------------------------------------------

def cloth_objects(arm) -> list:
    """Objects holding one Unity cloth mesh of this character (split by cloth.py), with their record."""
    found = []
    records = _json(arm, CLOTH_INFO, {})
    for mesh_id, rec in records.items():
        for obj in _parts(arm):
            meshes = cloth._attr(obj.data, cloth.MESH_ATTR)
            if meshes is not None and len(meshes) and (meshes == int(rec.get("ordinal", -1))).all():
                found.append((obj, mesh_id, rec))
                break
    return found


def _place_after(obj, mod, types):
    idx = [i for i, m in enumerate(obj.modifiers) if m.type in types and m != mod]
    target = idx[-1] + 1 if idx else 0
    with bpy.context.temp_override(object=obj):
        bpy.ops.object.modifier_move_to_index(modifier=mod.name, index=min(target, len(obj.modifiers) - 1))


def setup_cloth(obj, params: dict, frame_start: int, frame_end: int, log=print):
    """Adds the Blender Cloth modifier to a cloth object: pin group from Unity's max distance (by each
    vertex's Unity index), settings mapped from Unity's, cache over the scene's range. Not baked."""
    index = cloth._attr(obj.data, cloth.VERTEX_ATTR)
    if index is None:
        raise RuntimeError(f"{obj.name} has no Unity vertex indices")
    weights = physics_math.pin_weights(params.get("max_distance") or [], index)
    group = obj.vertex_groups.get(PIN_GROUP) or obj.vertex_groups.new(name=PIN_GROUP)
    group.remove(list(range(len(obj.data.vertices))))
    for w in np.unique(np.round(weights, 4)):
        verts = np.where(np.round(weights, 4) == w)[0].tolist()
        if verts and w > 0:
            group.add(verts, float(w), "REPLACE")
    mod = obj.modifiers.get(SIM_MODIFIER) or obj.modifiers.new(SIM_MODIFIER, "CLOTH")
    _place_after(obj, mod, ("ARMATURE", "MESH_CACHE"))
    s = physics_math.cloth_settings(params)
    cs = mod.settings
    for name in ("quality", "mass", "tension_stiffness", "compression_stiffness", "shear_stiffness", "bending_stiffness",
                 "tension_damping", "compression_damping", "shear_damping", "air_damping", "pin_stiffness"):
        if hasattr(cs, name):
            setattr(cs, name, s[name])
    cs.vertex_group_mass = PIN_GROUP
    cs.effector_weights.gravity = s["gravity"]
    col = mod.collision_settings
    col.use_collision = True
    col.collision_quality = s["collision_quality"]
    col.distance_min = s["distance_min"]
    col.use_self_collision = False
    mod.point_cache.frame_start = frame_start
    mod.point_cache.frame_end = frame_end
    obj[CLOTH_MODE] = obj.get(CLOTH_MODE, "unity")
    log(f"{obj.name}: Blender cloth set up ({int((weights > 0.999).sum())} pinned vertices); press Bake cloth to simulate")
    return mod


def add_body_collision(arm, header: dict, log=print):
    """Collision on the character's body Part (KKBP role "body": the body and the face)."""
    added = 0
    bodies = _parts(arm, ("body",)) or [o for o in _parts(arm) if "body" in o.name.lower()]
    for obj in bodies:
        if obj.modifiers.get(COLLISION_MODIFIER) is None:
            obj.modifiers.new(COLLISION_MODIFIER, "COLLISION")
            added += 1
    if added:
        log(f"collision added to {added} body object(s)")
    return added


def add_colliders(arm, params: dict, tracks, frame_start: int, log=print) -> list:
    """Unity's capsule and sphere colliders of a cloth, as ellipsoid collision meshes on their bones
    (a capsule becomes an ellipsoid of the same length; a sphere pair two spheres)."""
    import bmesh
    bone_map = _json(arm, BONE_MAP, {})
    made = []
    shapes = []
    for c in params.get("capsule_colliders") or []:
        shapes.append((c.get("transform"), c.get("center") or (0, 0, 0), float(c.get("radius", 0.05)),
                       float(c.get("height", 0.0)), int(c.get("direction", 1))))
    for pair in params.get("sphere_colliders") or []:
        for s in (pair.get("first"), pair.get("second")):
            if s:
                shapes.append((s.get("transform"), s.get("center") or (0, 0, 0), float(s.get("radius", 0.05)), 0.0, 1))
    scene = bpy.context.scene
    scene.frame_set(frame_start)
    for path, center, radius, height, direction in shapes:
        bone = bone_map.get(path)
        if not path or bone is None or bone not in arm.data.bones or ("bone:" + path) not in tracks:
            continue
        name = f"KK2B collider {path.split('/')[-1]}"
        mesh = bpy.data.meshes.new(name)
        bm = bmesh.new()
        bmesh.ops.create_uvsphere(bm, u_segments=12, v_segments=8, radius=1.0)
        bm.to_mesh(mesh)
        bm.free()
        obj = bpy.data.objects.new(name, mesh)
        for coll in arm.users_collection:
            coll.objects.link(obj)
        obj.display_type = "WIRE"
        obj.hide_render = True
        obj.modifiers.new(COLLISION_MODIFIER, "COLLISION")
        # Its place at the first frame: the recorded matrix of its transform, then the collider's centre.
        rows = pose.fill_gaps(tracks.full("bone:" + path))[:1]
        m_unity = space.rows_to_matrices(rows)[0]
        local = np.eye(4)
        local[:3, 3] = center
        half = max(height * 0.5, radius)
        sc = [radius, radius, radius]
        sc[direction] = half
        local[:3, :3] = np.diag(sc)
        world = np.array(arm.matrix_world) @ space.unity_to_blender((m_unity @ local)[None])[0]
        obj.parent = arm
        obj.parent_type = "BONE"
        obj.parent_bone = bone
        bpy.context.view_layer.update()
        from mathutils import Matrix
        obj.matrix_world = Matrix(world.tolist())
        made.append(obj)
    if made:
        log(f"{len(made)} cloth collider(s) added")
    return made


def set_cloth_mode(obj, mode: str):
    """'unity': the game's point cache plays; 'blender': the Cloth modifier simulates."""
    cache = obj.modifiers.get(CACHE_MODIFIER)
    sim = obj.modifiers.get(SIM_MODIFIER)
    if mode == "blender" and sim is None:
        raise RuntimeError(f"{obj.name} has no Blender cloth yet")
    if mode == "unity" and cache is None:
        raise RuntimeError(f"{obj.name} has no Unity cloth cache (the export didn't record cloth vertices)")
    for m, on in ((cache, mode == "unity"), (sim, mode == "blender")):
        if m is not None:
            m.show_viewport = on
            m.show_render = on
    obj[CLOTH_MODE] = mode


def use_blender_cloth(arm, objects=None, log=print) -> int:
    """Switches a character's cloth (or the given cloth objects) to Blender simulation, setting it up
    the first time from the export's cloth settings. Returns how many switched."""
    folder, tracks = None, None
    done = 0
    targets = cloth_objects(arm)
    records = _json(arm, CLOTH_INFO, {})
    # Garments not split out yet (the export didn't record their vertices): split them now.
    if objects is None:
        have = {mid for _, mid, _ in targets}
        for mesh_id, rec in records.items():
            if mesh_id in have:
                continue
            for part in _parts(arm):
                t = cloth._split(part, int(rec.get("ordinal", -1)))
                if t is not None:
                    targets.append((t, mesh_id, rec))
                    break
    for obj, mesh_id, rec in targets:
        if objects is not None and obj not in objects:
            continue
        if obj.modifiers.get(SIM_MODIFIER) is None:
            if tracks is None:
                folder, tracks = character_tracks(arm)
            params = (tracks.header.get("cloth") or {}).get("cloth:" + rec["path"])
            if not params:
                log(f"{obj.name}: the export has no cloth settings for it")
                continue
            scene = bpy.context.scene
            setup_cloth(obj, params, scene.frame_start, scene.frame_end, log)
            add_body_collision(arm, tracks.header, log)
            add_colliders(arm, params, tracks, scene.frame_start, log)
        set_cloth_mode(obj, "blender")
        done += 1
    return done


def use_unity_cloth(arm, objects=None) -> int:
    done = 0
    for obj, _, _ in cloth_objects(arm):
        if objects is not None and obj not in objects:
            continue
        if obj.modifiers.get(CACHE_MODIFIER) is not None:
            set_cloth_mode(obj, "unity")
            done += 1
    return done


def bake_cloth(objects) -> int:
    """Bakes the Blender cloth of these objects over the scene range."""
    done = 0
    for obj in objects:
        mod = obj.modifiers.get(SIM_MODIFIER)
        if mod is None:
            continue
        with bpy.context.temp_override(object=obj, active_object=obj, point_cache=mod.point_cache):
            bpy.ops.ptcache.free_bake()
            bpy.ops.ptcache.bake(bake=True)
        done += 1
    return done


# ---- dynamic bones -----------------------------------------------------------------------------------

def proxy_for(arm):
    """The hidden armature that holds the simulated chains (it shares the character's bones)."""
    name = f"{arm.name} physics"
    proxy = bpy.data.objects.get(name)
    if proxy is None:
        proxy = bpy.data.objects.new(name, arm.data)
        for coll in arm.users_collection:
            coll.objects.link(proxy)
        proxy.hide_render = True
        proxy["kk2b_physics_proxy"] = arm.name
    if proxy.pose is None:
        bpy.context.view_layer.update()  # an object's pose is made on its first evaluation
    try:
        proxy.hide_set(True)
    except RuntimeError:
        pass
    return proxy


def _collider_list(info: dict, tracks, root_world: np.ndarray, frames: int) -> list:
    cols = []
    for c in info.get("colliders") or []:
        path = c.get("transform")
        if not path or not c.get("enabled", True) or ("bone:" + path) not in tracks:
            continue
        w = root_world @ space.rows_to_matrices(pose.fill_gaps(tracks.full("bone:" + path)))
        center = np.asarray(c.get("center") or (0, 0, 0), dtype=np.float64)
        r = float(c.get("radius", 0.0))
        h = float(c.get("height", 0.0)) * 0.5 - r
        axis = {"x": 0, "y": 1, "z": 2}.get(str(c.get("direction", "y")), 1)
        scale = np.linalg.norm(w[:, :3, 0], axis=1)
        e = np.zeros(3)
        e[axis] = max(h, 0.0)
        a = np.einsum("fij,j->fi", w[:, :3, :3], center - e) + w[:, :3, 3]
        b = np.einsum("fij,j->fi", w[:, :3, :3], center + e) + w[:, :3, 3]
        cols.append(physics_math.Collider(a, b, r * scale, inside=str(c.get("bound", "outside")) == "inside"))
    return cols


def _recorded(tracks, path: str, frames: int) -> np.ndarray:
    """(F, 4, 4) recorded root-relative matrices of a game transform ("" is the character root)."""
    if path == "":
        return np.broadcast_to(np.eye(4), (frames, 4, 4)).copy()
    return space.rows_to_matrices(pose.fill_gaps(tracks.full("bone:" + path)))


def simulate_component(info: dict, tracks, root_world: np.ndarray) -> dict:
    """{particle transform path: ((F, 12) Unity rows relative to the character root, moved)} for one
    chain, simulated. A chain root is anchored where the animation puts it: its parent's recorded
    matrix times its rest transform (its own recorded matrix already holds the game's physics, which
    turns a root with one child)."""
    chain = physics_math.chain_from_header(info)
    ps = info.get("particles") or []
    frames = root_world.shape[0]
    anchors = {}
    for i, p in enumerate(ps):
        if chain.parent[i] >= 0:
            continue
        path = p.get("transform")
        if not path:
            raise RuntimeError("a chain root without a transform")
        parent = parent_path(path)
        if parent == "" or ("bone:" + parent) in tracks:
            local = physics_math.local_matrix(p.get("init_local_position") or (0, 0, 0),
                                              p.get("init_local_rotation") or (0, 0, 0, 1),
                                              p.get("init_local_scale") or (1, 1, 1))
            anchors[i] = root_world @ _recorded(tracks, parent, frames) @ local
        elif ("bone:" + path) in tracks:
            anchors[i] = root_world @ _recorded(tracks, path, frames)
        else:
            raise RuntimeError(f"no recorded motion for the chain root {path}")
    comp = info.get("component")
    if comp and ("bone:" + comp) in tracks:
        obj_pos = (root_world @ _recorded(tracks, comp, frames))[:, :3, 3]
    else:
        obj_pos = root_world[:, :3, 3]
    positions, A = physics_math.simulate(chain, anchors, obj_pos, _collider_list(info, tracks, root_world, frames))
    W = physics_math.solved_matrices(chain, positions, A)
    inv_root = pose.safe_inv(root_world)
    out = {}
    for i, p in enumerate(ps):
        path = p.get("transform")
        if not path:
            continue
        moved = chain.parent[i] >= 0 or chain.child_count[i] <= 1
        if moved:
            rel = inv_root @ W[i]
            out[path] = (rel[:, :3, :].reshape(frames, 12), True)
        elif ("bone:" + path) in tracks:
            out[path] = (pose.fill_gaps(tracks.full("bone:" + path)), False)
        if chain.parent[i] < 0:
            parent = parent_path(path)
            if parent and ("bone:" + parent) in tracks:
                # The root's parent as recorded: its pose is what the root's keys are relative to.
                out.setdefault(parent, (pose.fill_gaps(tracks.full("bone:" + parent)), False))
    return out


def bake_bone_physics(arm, components=None, frame_start=None, log=print) -> int:
    """Simulates the character's dynamic bone chains (all, or the named components) and bakes them onto
    the proxy armature; the chains' bones copy it when their mode is "blender". Returns chains baked."""
    folder, tracks = character_tracks(arm)
    header = tracks.header.get("dynamic_bones") or {}
    bone_map = _json(arm, BONE_MAP, {})
    rests = _json(arm, PHYSICS_REST, {})
    state = _json(arm, BONE_PHYSICS, {})
    frame_start = bpy.context.scene.frame_start if frame_start is None else frame_start
    root_world = space.rows_to_matrices(pose.fill_gaps(tracks.full("root"))) if "root" in tracks else \
        np.broadcast_to(np.eye(4), (tracks.frame_count, 4, 4)).copy()
    n = root_world.shape[0]
    ml = {b.name: np.array(b.matrix_local) for b in arm.data.bones}
    parents = {b.name: (b.parent.name if b.parent else None) for b in arm.data.bones}
    proxy = proxy_for(arm)
    curves = anim.Curves(proxy, f"{arm.name} bone physics (KK2Blender)")
    baked = 0
    for key, info in header.items():
        if not info or (components is not None and key not in components):
            continue
        try:
            solved = simulate_component(info, tracks, root_world)
        except Exception as e:
            log(f"{key}: not simulated: {e}")
            continue
        posed = {}
        moving = []
        for path, (rows, moved) in solved.items():
            bone, rest = bone_map.get(path), rests.get(path)
            if bone is None or rest is None or bone not in ml:
                continue
            posed[bone] = pose.posed_matrices(rows, np.array(rest["rest"]).reshape(4, 4), ml[bone], rest["scale"])
            if moved:
                moving.append(bone)
        if not moving:
            log(f"{key}: none of its bones are in the armature")
            continue
        basis = pose.basis_matrices(posed, parents, ml, n)
        frames = np.arange(n, dtype=np.float64) + frame_start
        for bone in moving:
            path = f'pose.bones["{bone}"]'
            for fc in [f for f in curves.fcurves if f.data_path.startswith(path)]:
                curves.fcurves.remove(fc)
            loc, quat, scale = space.decompose(basis[bone])
            for i in range(3):
                curves.curve(path + ".location", i, frames, loc[:, i], group=bone)
            for i in range(4):
                curves.curve(path + ".rotation_quaternion", i, frames, quat[:, i], group=bone)
            for i in range(3):
                curves.curve(path + ".scale", i, frames, scale[:, i], group=bone, eps=1e-5)
            proxy.pose.bones[bone].rotation_mode = "QUATERNION"
            pb = arm.pose.bones[bone]
            con = pb.constraints.get(CONSTRAINT) or pb.constraints.new("COPY_TRANSFORMS")
            con.name = CONSTRAINT
            con.target = proxy
            con.subtarget = bone
            con.target_space = "LOCAL"
            con.owner_space = "LOCAL"
            con.mix_mode = "REPLACE"
        state[key] = {"bones": moving, "mode": state.get(key, {}).get("mode", "blender")}
        baked += 1
    arm[BONE_PHYSICS] = json.dumps(state)
    for key in state:
        set_bone_physics_mode(arm, state[key]["mode"], [key])
    log(f"bone physics: {baked} chain(s) simulated in Blender")
    return baked


def set_bone_physics_mode(arm, mode: str, components=None) -> int:
    """'recorded': the bake's keys play (the copies are muted); 'blender': the simulated chains play."""
    state = _json(arm, BONE_PHYSICS, {})
    done = 0
    for key, rec in state.items():
        if components is not None and key not in components:
            continue
        for bone in rec.get("bones", []):
            pb = arm.pose.bones.get(bone)
            con = pb.constraints.get(CONSTRAINT) if pb else None
            if con is not None:
                con.mute = mode != "blender"
        rec["mode"] = mode
        done += 1
    arm[BONE_PHYSICS] = json.dumps(state)
    return done


def chains(arm) -> dict:
    return _json(arm, BONE_PHYSICS, {})
