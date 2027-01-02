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
NO_CHAIN_SETTINGS = ("the export has no dynamic bone settings (Studio 0.1.10-0.1.13 couldn't read them in the game: "
                     "export again with Studio 0.1.14 or newer); the recorded bones stay")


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
    """Bakes the Blender cloth of these objects over the scene range, all in one pass over the frames
    (a bake steps the whole scene once per frame; one bake per garment stepped every character's
    rig, shape keys and modifiers again for each garment)."""
    mods = [(o, o.modifiers.get(SIM_MODIFIER)) for o in objects]
    mods = [(o, m) for o, m in mods if m is not None]
    if not mods:
        return 0
    if len(mods) == 1:
        obj, mod = mods[0]
        with bpy.context.temp_override(object=obj, active_object=obj, point_cache=mod.point_cache):
            bpy.ops.ptcache.free_bake()
            bpy.ops.ptcache.bake(bake=True)
        return 1
    bake_caches([m.point_cache for _, m in mods])
    return len(mods)


def bake_caches(caches=None) -> float:
    """Bakes the scene's point caches (cloth, particles) in one pass over the frames (ptcache.bake_all):
    the given caches are freed first so they are baked again; every other cache not baked yet is baked
    too, baked ones are kept. Returns the seconds it took.

    A bake steps the whole view layer every frame. Particles only need their emitters (keyed from the
    recording, they depend on nothing else), cloth needs its character and colliders; so while baking,
    the view layer's collections that hold no cloth, no emitter and no collider are excluded (and
    restored after), which skips evaluating every other character's rig, shape keys and modifiers."""
    import time
    scene = bpy.context.scene
    all_caches = []
    for o in scene.objects:
        for m in o.modifiers:
            pc = getattr(m, "point_cache", None)
            if pc is None and m.type == "PARTICLE_SYSTEM":
                pc = m.particle_system.point_cache
            if pc is not None:
                all_caches.append((o, m, pc))
    want = None if caches is None else {c.as_pointer() for c in caches}
    t = time.time()
    if want is not None:
        for o, m, pc in all_caches:
            if pc.as_pointer() in want:
                with bpy.context.temp_override(object=o, active_object=o, point_cache=pc):
                    bpy.ops.ptcache.free_bake()
    needed = set()
    for o, m, pc in all_caches:
        needed.add(o)
        if m.type == "CLOTH":
            arm = next((x.object for x in o.modifiers if x.type == "ARMATURE" and x.object), None)
            needed.update(x for x in scene.objects if x.parent is not None and x.parent in (arm, o.parent))
            needed.update(x for x in scene.objects if any(mm.type == "COLLISION" for mm in x.modifiers))
            if arm is not None:
                needed.add(arm)
        if m.type == "PARTICLE_SYSTEM":
            inst = m.particle_system.settings.instance_object
            if inst is not None:
                needed.add(inst)
    excluded = _exclude_collections_without(needed)
    try:
        bpy.ops.ptcache.bake_all(bake=True)
    finally:
        for lc in excluded:
            lc.exclude = False
    return time.time() - t


def _exclude_collections_without(objs) -> list:
    """Excludes the view layer's collections (top down) that hold none of `objs`, nor any parent of
    them. Returns the layer collections it excluded."""
    keep = set()
    for o in objs:
        p = o
        while p is not None:
            keep.add(p)
            p = p.parent
    done = []

    def holds(coll):
        return any(o in keep for o in coll.all_objects)

    def walk(lc):
        for child in lc.children:
            if child.exclude:
                continue
            if not holds(child.collection):
                child.exclude = True
                done.append(child)
            else:
                walk(child)
    walk(bpy.context.view_layer.layer_collection)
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


class _Memo:
    """A track file whose filled bone channels are decoded once (chains of one character share their
    anchors' and colliders' bones), optionally seen through a prefix: a prop's channels are
    "item:<key>:bone:<path>", which the chain code asks for as "bone:<path>"."""

    def __init__(self, tracks, prefix: str = ""):
        self.tracks = tracks
        self.prefix = prefix
        self.header = tracks.header
        self.frame_count = tracks.frame_count
        self._full = {}

    def __contains__(self, name):
        return (self.prefix + name) in self.tracks

    def full(self, name):
        got = self._full.get(name)
        if got is None:
            got = self._full[name] = self.tracks.full(self.prefix + name)
        return got


def _prepare_component(info: dict, tracks, root_world: np.ndarray):
    """(chain, anchors, object position, colliders) for one chain. A chain root is anchored where the
    animation puts it: its parent's recorded matrix times its rest transform (its own recorded matrix
    already holds the game's physics, which turns a root with one child)."""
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
    if not anchors:
        raise RuntimeError("the chain has no particles")
    comp = info.get("component")
    if comp and ("bone:" + comp) in tracks:
        obj_pos = (root_world @ _recorded(tracks, comp, frames))[:, :3, 3]
    else:
        obj_pos = root_world[:, :3, 3]
    return chain, anchors, obj_pos, _collider_list(info, tracks, root_world, frames)


def _finish_component(info: dict, chain, positions, A, tracks, root_world) -> dict:
    """{particle transform path: ((F, 12) Unity rows relative to the character root, moved)}."""
    ps = info.get("particles") or []
    frames = root_world.shape[0]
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


def simulate_components(infos: dict, tracks, root_world: np.ndarray, log=print) -> dict:
    """{component: solved (as simulate_component)} for many chains of one character or prop, stepped
    together (physics_math.simulate_batch). A chain that can't be set up is logged and left out."""
    if not isinstance(tracks, _Memo):
        tracks = _Memo(tracks)
    ready = []
    for key, info in infos.items():
        try:
            ready.append((key, info, _prepare_component(info, tracks, root_world)))
        except Exception as e:
            log(f"{key}: not simulated: {e}")
    results = physics_math.simulate_batch([r[2] for r in ready])
    out = {}
    for (key, info, prep), (positions, A) in zip(ready, results):
        try:
            out[key] = _finish_component(info, prep[0], positions, A, tracks, root_world)
        except Exception as e:
            log(f"{key}: not simulated: {e}")
    return out


def simulate_component(info: dict, tracks, root_world: np.ndarray) -> dict:
    """{particle transform path: ((F, 12) Unity rows relative to the character root, moved)} for one
    chain, simulated."""
    chain, anchors, obj_pos, cols = _prepare_component(info, tracks, root_world)
    positions, A = physics_math.simulate(chain, anchors, obj_pos, cols)
    return _finish_component(info, chain, positions, A, tracks, root_world)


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
    if not any(header.values()):
        log(NO_CHAIN_SETTINGS)
        return 0
    proxy = proxy_for(arm)
    curves = anim.Curves(proxy, f"{arm.name} bone physics (KK2Blender)")
    baked = 0
    wanted = {k: v for k, v in header.items() if v and (components is None or k in components)}
    solved_all = simulate_components(wanted, _Memo(tracks), root_world, log)
    for key, info in wanted.items():
        solved = solved_all.get(key)
        if solved is None:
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


# ---- props' dynamic bones ---------------------------------------------------------------------------
#
# A prop's dynamic bones (scene header "item:<key>:dynbone:<path>") move its skinned meshes, which the
# export carries as baked vertices per frame ("item:<key>:skin:<n>", played as a point cache by
# staging._apply_item_skins) and bones per frame ("item:<key>:bone:<path>"), without skin weights. The
# Blender simulation runs the same spring-bone solver on the prop's chains (anchored on its recorded
# bones and the item's recorded world matrix), learns from the recording which one or two bones carry
# each vertex (physics_math.fit_two_bone), and writes a second point cache with the vertices moved by
# how the simulated bones differ from the recorded ones (physics_math.follow_bones). Switching a chain
# back to "recorded" rewrites that cache without it; all chains recorded plays the game's cache again.

ITEM_KEY = "kk2b_key"
ITEM_SIM_MODIFIER = "KK2Blender motion (sim)"
ITEM_MOTION_MODIFIER = "KK2Blender motion"      # staging._apply_item_skins' recorded cache
FIT_SAMPLES = 48


def _scene_folder():
    from . import scenefile
    path = bpy.context.scene.get("kk2b_folder")
    if not path:
        raise RuntimeError("this scene doesn't remember its export folder; import it again")
    return scenefile.open_folder(path)


def item_chains(header: dict, key) -> dict:
    """{component key: settings} of one prop's dynamic bones in the scene header."""
    prefix = f"item:{key}:dynbone:"
    return {k: v for k, v in (header.get("dynamic_bones") or {}).items() if k.startswith(prefix) and v}


def items_with_chains(folder=None) -> list:
    """The imported prop empties whose item has dynamic bone settings in the export."""
    folder = folder or _scene_folder()
    st = folder.scene_tracks
    if st is None:
        return []
    keys = {k.split(":")[1] for k in (st.header.get("dynamic_bones") or {}) if k.startswith("item:")}
    return [o for o in bpy.data.objects if o.type == "EMPTY" and o.get(ITEM_KEY) is not None
            and str(o.get(ITEM_KEY)) in keys]


def item_chain_state(item) -> dict:
    return _json(item, BONE_PHYSICS, {})


def _skinned_parts(item, track, st):
    """(part, skin channel, Unity vertex index) for each of the prop's meshes played from a skin channel."""
    from . import staging
    out = []
    for part in item.children_recursive:
        if part.type != "MESH" or part.modifiers.get(ITEM_MOTION_MODIFIER) is None:
            continue
        ordinal = staging._point_attr(part.data, "_KK_MESH", "KK_MESH")
        index = staging._point_attr(part.data, "_KK_VERTEX", "KK_VERTEX")
        if ordinal is None or index is None or not len(ordinal):
            continue
        name = f"{track}:skin:{int(ordinal[0])}"
        if name in st:
            out.append((part, name, index))
    return out


def _cache_dir(folder):
    d = folder.path / "blender_cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _bone_blender(rows: np.ndarray) -> np.ndarray:
    """(F, 12) item-relative Unity rows -> (F, 4, 4) in the item empty's Blender space."""
    return space.unity_to_blender(space.rows_to_matrices(rows))


def _sample_positions(st, name, index, samples, part_matrix):
    """(S, N, 3) the part's recorded vertices at the sample frames, in the item empty's space."""
    from . import pointcache, staging
    want = set(int(s) for s in samples)
    got = {}
    for first, rows in pointcache._fill_rows(lambda: st.iter_bits(name)):
        for i in range(len(rows)):
            f = first + i
            if f in want:
                got[f] = staging.skin_positions(np.asarray(rows[i:i + 1], dtype=np.float32), index)[0]
        if len(got) == len(want):
            break
    X = np.stack([got[int(s)] for s in samples]).astype(np.float64)
    return X @ part_matrix[:3, :3].T + part_matrix[:3, 3]


def _fit_part(st, track, part, name, index, folder, log):
    """Bones and weights of one skinned part, fitted from the recording (cached beside the export)."""
    import hashlib
    bones = sorted(c[len(track) + 6:] for c in st.channels if c.startswith(track + ":bone:"))
    F = st.frame_count
    samples = np.unique(np.linspace(0, F - 1, min(FIT_SAMPLES, F)).astype(np.int64))
    mb = np.array(part.matrix_basis)
    tag = hashlib.blake2b(f"{name}|{len(index)}|{F}|{len(bones)}|{mb.round(6).tobytes().hex()}".encode(),
                          digest_size=8).hexdigest()
    cache = _cache_dir(folder) / f"skinfit_{bpy.path.clean_name(name)}_{tag}.npz"
    if cache.exists():
        z = np.load(cache, allow_pickle=False)
        return list(z["names"]), z["bones"], z["weight"], z["x0"], int(z["ref"])
    X = _sample_positions(st, name, index, samples, mb)
    G = [np.broadcast_to(np.eye(4), (len(samples), 4, 4))]
    dist = [np.full(X.shape[1], 1e3)]
    for b in bones:
        rel = _bone_blender(pose.fill_gaps(st.full(f"{track}:bone:{b}")))
        G.append(physics_math.bone_motion(rel, samples))
        dist.append(np.linalg.norm(X[0] - rel[samples[0], :3, 3], axis=1))
    bi, w = physics_math.fit_two_bone(X, np.stack(G), np.stack(dist))
    names = [""] + bones
    np.savez(cache, names=np.array(names), bones=bi, weight=w, x0=X[0], ref=int(samples[0]))
    log(f"{part.name}: skin learnt from {len(samples)} recorded frames ({len(bones)} bones)")
    return names, bi, w, X[0], int(samples[0])


def bake_item_bone_physics(item, components=None, log=print) -> int:
    """Simulates a prop's dynamic bone chains (all, or the named components), keeps the result beside
    the export and switches those chains to it. Returns chains simulated."""
    folder = _scene_folder()
    st = folder.scene_tracks
    key = item.get(ITEM_KEY)
    track = f"item:{key}"
    chains = item_chains(st.header if st is not None else {}, key)
    if not chains:
        log(f"{item.name}: the export has no dynamic bone settings for this prop")
        return 0
    wanted = {k: v for k, v in chains.items() if components is None or k in components}
    data = pose.fill_gaps(st.full(track))
    root_world = space.rows_to_matrices(data[:, :12])
    solved = simulate_components(wanted, _Memo(st, track + ":"), root_world, log)
    store = _cache_dir(folder) / f"itembones_{key}.npz"
    old = dict(np.load(store, allow_pickle=False)) if store.exists() else {}
    state = item_chain_state(item)
    for comp, res in solved.items():
        moving = []
        for path, (rows, moved) in res.items():
            if moved:
                old[f"{comp}|{path}"] = np.asarray(rows, dtype=np.float64)
                moving.append(path)
        state[comp] = {"bones": moving, "mode": "blender"}
    np.savez(store, **old)
    item[BONE_PHYSICS] = json.dumps(state)
    _write_item_cache(item, folder, log)
    log(f"{item.name}: {len(solved)} prop chain(s) simulated in Blender")
    return len(solved)


def set_item_bone_physics_mode(item, mode: str, components=None, log=print) -> int:
    """'recorded' / 'blender' for a prop's simulated chains (all, or the named ones)."""
    state = item_chain_state(item)
    done = 0
    for comp, rec in state.items():
        if components is None or comp in components:
            rec["mode"] = mode
            done += 1
    item[BONE_PHYSICS] = json.dumps(state)
    if done:
        _write_item_cache(item, _scene_folder(), log)
    return done


def _write_item_cache(item, folder, log=print):
    """The sim point cache of each skinned part: the recording moved by the chains in "blender" mode.
    With none in that mode the recorded cache plays again."""
    from . import pointcache, staging
    st = folder.scene_tracks
    key = item.get(ITEM_KEY)
    track = f"item:{key}"
    state = item_chain_state(item)
    active = {c for c, r in state.items() if r.get("mode") == "blender"}
    store = _cache_dir(folder) / f"itembones_{key}.npz"
    sim = dict(np.load(store, allow_pickle=False)) if store.exists() and active else {}
    # Bone path -> simulated rows, from the active chains (a later chain wins where two share a bone).
    bone_sim = {}
    for k, rows in sim.items():
        comp, _, path = k.partition("|")
        if comp in active:
            bone_sim[path] = rows
    frame_start = bpy.context.scene.frame_start
    for part, name, index in _skinned_parts(item, track, st):
        rec = part.modifiers.get(ITEM_MOTION_MODIFIER)
        mod = part.modifiers.get(ITEM_SIM_MODIFIER)
        if not bone_sim:
            if mod is not None:
                mod.show_viewport = mod.show_render = False
            rec.show_viewport = rec.show_render = True
            continue
        names, bones, weight, x0, ref = _fit_part(st, track, part, name, index, folder, log)
        deltas = {}
        for j, b in enumerate(names):
            if b in bone_sim:
                R = _bone_blender(pose.fill_gaps(st.full(f"{track}:bone:{b}")))
                S = _bone_blender(bone_sim[b])
                deltas[j] = (S - R) @ np.linalg.inv(R[ref])
        if not deltas:
            continue
        mb = np.array(part.matrix_basis)
        inv = np.linalg.inv(mb)

        def move(rows, frames, index=index, deltas=deltas, mb=mb, inv=inv):
            P = staging.skin_positions(rows, index).astype(np.float64)
            X = P @ mb[:3, :3].T + mb[:3, 3]
            d = {j: D[frames] for j, D in deltas.items()}
            Y = physics_math.follow_bones(X, x0, d, bones, weight)
            return (Y @ inv[:3, :3].T + inv[:3, 3]).astype(np.float32)

        path, slot, linear = pointcache.write_cache(
            lambda name=name: st.iter_bits(name), move, _cache_dir(folder),
            f"{bpy.path.clean_name(part.name)}_{key}_sim.pc2", st.frame_count, float(frame_start))
        if mod is None:
            mod = part.modifiers.new(ITEM_SIM_MODIFIER, "MESH_CACHE")
            mod.cache_format = "PC2"
            idx = list(part.modifiers).index(rec)
            if hasattr(part.modifiers, "move"):
                part.modifiers.move(len(part.modifiers) - 1, idx + 1)
        mod.filepath = str(path)
        mod.frame_start = float(frame_start)
        if part.animation_data and part.animation_data.action:
            fcs = anim.Curves(part, f"{part.name} (KK2Blender)").fcurves
            for fc in [f for f in fcs if f.data_path == f'modifiers["{ITEM_SIM_MODIFIER}"].eval_frame']:
                fcs.remove(fc)
        staging.play_cache(part, mod, slot, linear, frame_start)
        rec.show_viewport = rec.show_render = False
        mod.show_viewport = mod.show_render = True
