"""Blender tests for add-on 0.1.12's optional features: the Blender enhancements (subdivision, motion
blur, volumetric fog) and the experimental physics alternatives (cloth, bone physics, particles).
Each checks that the default import is unchanged and that the option or switch does what it says.

    blender -b --factory-startup --python-exit-code 1 --python tests/blender/run_extras_0_1_12.py
"""

import json
import os
import sys
import tempfile
import traceback
from pathlib import Path
from types import SimpleNamespace

import bpy
import numpy as np
from mathutils import Matrix

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "blender_addon"))
sys.path.insert(0, str(ROOT / "tests" / "python"))

import kk2blender  # noqa: E402
from kk2blender import build, character, cloth, enhance, particles, physics, pose, space  # noqa: E402
from conftest import write_glb_triangle, write_k2t  # noqa: E402

kk2blender.register()


def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def translate(x, y, z):
    m = np.eye(4)
    m[:3, 3] = (x, y, z)
    return m


def rot_z(deg):
    a = np.radians(deg)
    m = np.eye(4)
    m[:2, :2] = [[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]]
    return m


def rows(m):
    return m[:3, :].reshape(12)


FRAMES = 6


def scene_folder(tmp: Path, fog=True, particle_system=True, undrawn=False):
    """An export without characters: camera, an item, Studio fog (per-frame), one particle system."""
    tr = tmp / "tracks"
    tr.mkdir(parents=True)
    cam = [list(rows(translate(0, 1.2, -3))) + [30.0, 0.1, 100.0, 0.0, 5.0] for _ in range(FRAMES)]
    layout = ["fog_on", "fog_r", "fog_g", "fog_b", "fog_start", "fog_height"]
    eff = [[1.0 if (fog and f >= 2) else 0.0, 0.6, 0.7, 0.8, 5.0, 3.0] for f in range(FRAMES)]
    chans = [("camera", "camera", 0, np.array(cam), False), ("effects", "effects", 0, np.array(eff), False),
             ("item:5", "matrix_vis", 0, np.array([list(rows(translate(1, 0, 0))) + [1.0]] * FRAMES), True)]
    header = {"lights": {}, "effects_layout": layout}
    if particle_system:
        em = [list(rows(translate(0, 1, 0) @ rot_z(5 * f))) + [1.0 if 1 <= f <= 4 else 0.0, 3.0, 1.0] for f in range(FRAMES)]
        chans.append(("particles:item:5:fx", "emitter", 0, np.array(em), False))
        header["particles"] = {"particles:item:5:fx": {
            "name": "fx", "owner": "item:5", "loop": True, "max_particles": 100,
            "start_lifetime": {"mode": "constant", "value": 1.0}, "start_speed": {"mode": "constant", "value": 2.0},
            "start_size": {"mode": "constant", "value": 0.1}, "gravity_modifier": {"mode": "constant", "value": 0.0},
            "start_color": {"mode": "color", "color": [1, 0.5, 0, 1]},
            "emission": {"enabled": True, "rate_over_time": {"mode": "constant", "value": 30.0}, "bursts": []},
            "shape": {"enabled": True, "type": "sphere", "radius": 0.2},
            "color_over_lifetime": {"mode": "gradient", "gradient": {"colors": [[0, 1, 1, 1], [1, 1, 0, 0]], "alphas": [[0, 1], [1, 0]]}},
            "renderer": {"blend": "add"}, "texture_file": None}}
        if undrawn:  # 0.1.29: one system the game doesn't draw (renderer off), one that never emits
            base = header["particles"]["particles:item:5:fx"]
            idle = [list(rows(translate(0, 1, 0))) + [0.0, 0.0, 1.0] for f in range(FRAMES)]
            chans.append(("particles:item:5:off", "emitter", 0, np.array(em), False))
            chans.append(("particles:item:5:idle", "emitter", 0, np.array(idle), False))
            header["particles"]["particles:item:5:off"] = dict(base, name="off", renderer={"enabled": False, "blend": "add"})
            header["particles"]["particles:item:5:idle"] = dict(base, name="idle")
    write_k2t(tr / "scene.k2t", FRAMES, chans, header)
    write_k2t(tr / "time.k2t", FRAMES, [("time", "seconds", 0, np.arange(FRAMES)[:, None] / 30.0, False)])
    (tmp / "props").mkdir()
    write_glb_triangle(tmp / "props" / "item_5.glb")
    scene = {"format": "kk2blender-scene", "version": 2, "complete": True, "screen": [1920, 1080], "characters": [],
             "items": [{"key": 5, "name": "Chair", "track": "item:5", "model": "props/item_5.glb"}], "map": None,
             "effects": {"fog": {"enable": fog, "color": [0.6, 0.7, 0.8, 1], "height": 3.0, "start": 5.0}},
             "bake": {"fps": 30, "frame_count": FRAMES, "tracks": {"scene": ["tracks/scene.k2t"], "time": ["tracks/time.k2t"]}}}
    (tmp / "scene.json").write_text(json.dumps(scene))


def signature():
    """What an import made: objects with their modifiers and constraints, and the render switches."""
    objs = []
    for o in sorted(bpy.data.objects, key=lambda o: o.name):
        mods = [(m.name, m.type) for m in getattr(o, "modifiers", [])]
        cons = []
        if o.pose:
            cons = sorted((pb.name, c.type) for pb in o.pose.bones for c in pb.constraints)
        objs.append((o.name, o.type, tuple(mods), tuple(cons)))
    r = bpy.context.scene.render
    cg = bpy.context.scene.compositing_node_group
    return {"objects": objs, "collections": sorted(c.name for c in bpy.data.collections),
            "motion_blur": r.use_motion_blur, "mist": bpy.context.view_layer.use_pass_mist,
            "compositor_nodes": sorted(n.bl_idname for n in cg.nodes) if cg else None}


def test_default_import_is_unchanged():
    tmp = Path(tempfile.mkdtemp())
    scene_folder(tmp)
    reset()
    build.import_scene(tmp, "soft", "preview", import_characters=False)
    default = signature()
    reset()
    build.import_scene(tmp, "soft", "preview", import_characters=False, extras=build.Extras())
    explicit = signature()
    assert default == explicit, (default, explicit)
    names = [o[0] for o in default["objects"]]
    assert enhance.FOG_OBJECT not in names
    assert not any(n.startswith("KK2B particles") for n in names)
    assert particles.COLLECTION not in default["collections"]
    assert default["motion_blur"] is False
    assert default["mist"] is True  # Studio's fog still comes in as the compositor's mist
    assert not any(t == "SUBSURF" for o in default["objects"] for _, t in o[2])


def test_volumetric_fog_option():
    tmp = Path(tempfile.mkdtemp())
    scene_folder(tmp)
    reset()
    build.import_scene(tmp, "soft", "preview", import_characters=False, extras=build.Extras(volumetric_fog=True))
    fog = bpy.data.objects.get(enhance.FOG_OBJECT)
    assert fog is not None
    vol = next(n for n in fog.data.materials[0].node_tree.nodes if n.bl_idname == "ShaderNodeVolumePrincipled")
    scene = bpy.context.scene
    scene.frame_set(1)
    assert vol.inputs["Density"].default_value == 0.0  # Studio's fog is off for the first two frames
    scene.frame_set(4)
    assert abs(vol.inputs["Density"].default_value - 1 / 30) < 1e-6, vol.inputs["Density"].default_value
    assert bpy.context.view_layer.use_pass_mist is False  # the volume replaces the compositor's mist
    # A scene whose fog is never on: the option adds nothing.
    tmp2 = Path(tempfile.mkdtemp())
    scene_folder(tmp2, fog=False)
    reset()
    report = build.import_scene(tmp2, "soft", "preview", import_characters=False, extras=build.Extras(volumetric_fog=True))
    assert bpy.data.objects.get(enhance.FOG_OBJECT) is None
    assert any("fog is off" in line for line in report.lines), report.lines


def test_motion_blur_option():
    tmp = Path(tempfile.mkdtemp())
    scene_folder(tmp)
    reset()
    build.import_scene(tmp, "soft", "preview", import_characters=False, extras=build.Extras(motion_blur=True, shutter=0.35))
    r = bpy.context.scene.render
    assert r.use_motion_blur and abs(r.motion_blur_shutter - 0.35) < 1e-6
    enhance.set_motion_blur(False)
    assert not r.use_motion_blur


def test_particles_option_and_switch():
    tmp = Path(tempfile.mkdtemp())
    scene_folder(tmp)
    reset()
    build.import_scene(tmp, "soft", "preview", import_characters=False, extras=build.Extras(particles=True))
    em = particles.emitters()
    assert len(em) == 1, em
    obj = em[0]
    mod = obj.modifiers[particles.MODIFIER]
    ps = mod.particle_system.settings
    assert ps.count == 4 and (ps.frame_start, ps.frame_end) == (2.0, 5.0), (ps.count, ps.frame_start, ps.frame_end)
    assert abs(ps.lifetime - 30.0) < 1e-6 and abs(ps.normal_factor - 2.0) < 1e-6
    assert ps.render_type == "OBJECT" and ps.instance_object is not None
    assert ps.emit_from == "VOLUME"
    mat = ps.instance_object.data.materials[0]
    assert any(n.bl_idname == "ShaderNodeParticleInfo" for n in mat.node_tree.nodes)
    bpy.context.scene.frame_set(1)
    # The emitter follows its recorded transform: Unity (0, 1, 0) is Blender (0, 0, 1).
    assert np.allclose(obj.matrix_world.translation, (0, 0, 1), atol=1e-5), obj.matrix_world.translation
    particles.set_visible([obj], False)
    assert not mod.show_render and not mod.show_viewport
    particles.set_visible([obj], True)
    assert mod.show_render
    # Built later from the folder (no re-import), the same way.
    reset()
    build.import_scene(tmp, "soft", "preview", import_characters=False)
    assert not particles.emitters()
    from kk2blender import scenefile
    particles.build(scenefile.open_folder(tmp), 1)
    assert len(particles.emitters()) == 1


def test_particles_skip_undrawn_and_face_camera():
    """0.1.29: systems the game doesn't draw (renderer off) or that never emit make no emitter, and the
    instanced sprites face the scene camera (Unity billboards) instead of lying flat."""
    tmp = Path(tempfile.mkdtemp())
    scene_folder(tmp, undrawn=True)
    reset()
    log = []
    build.import_scene(tmp, "soft", "preview", import_characters=False)
    from kk2blender import scenefile
    made = particles.build(scenefile.open_folder(tmp), 1, log.append)
    assert [o[particles.SOURCE] for o in made] == ["particles:item:5:fx"], [o[particles.SOURCE] for o in made]
    assert any("skipped 1 system(s) the game doesn't draw" in m and "1 that never emit" in m for m in log), log
    sc = bpy.context.scene
    assert sc.camera is not None
    sprite = made[0].modifiers[particles.MODIFIER].particle_system.settings.instance_object
    con = sprite.constraints.get("KK2B face camera")
    assert con is not None and con.type == "COPY_ROTATION" and con.target == sc.camera
    sc.frame_set(1)
    sc.frame_set(4)
    dg = bpy.context.evaluated_depsgraph_get()
    cam_r = sc.camera.evaluated_get(dg).matrix_world.to_3x3().normalized()
    # (copy while iterating: the instances are gone once the iterator moves on)
    mats = [i.matrix_world.copy() for i in dg.object_instances
            if i.is_instance and i.instance_object.original == sprite]
    assert mats, "no particle instances at frame 4"
    for m in mats[:5]:
        r = m.to_3x3().normalized()
        # the quad's normal (+Z) points back along the camera's view axis (the camera's +Z)
        assert (r.col[2] - cam_r.col[2]).length < 1e-3, (tuple(r.col[2]), tuple(cam_r.col[2]))


def test_subdivision_goes_after_deformers_and_before_outlines():
    reset()
    arm = bpy.data.objects.new("arm", bpy.data.armatures.new("arm"))
    bpy.context.scene.collection.objects.link(arm)
    mesh = bpy.data.meshes.new("body")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
    body = bpy.data.objects.new("body", mesh)
    bpy.context.scene.collection.objects.link(body)
    body["kkbp_role"] = "body"
    other = bpy.data.objects.new("prop", mesh.copy())
    bpy.context.scene.collection.objects.link(other)
    body.modifiers.new("Armature", "ARMATURE").object = arm
    body.modifiers.new("KK2Blender cloth", "MESH_CACHE")
    body.modifiers.new("Outline", "SOLIDIFY")
    targets = enhance.character_meshes()
    assert targets == [body], targets
    enhance.add_subdivision(targets, 2)
    assert [m.type for m in body.modifiers] == ["ARMATURE", "MESH_CACHE", "SUBSURF", "SOLIDIFY"], [m.type for m in body.modifiers]
    sub = body.modifiers[enhance.SUBSURF]
    assert sub.levels == 0 and sub.render_levels == 2
    enhance.add_subdivision(targets, 1)  # again: updates, doesn't stack
    assert sum(m.type == "SUBSURF" for m in body.modifiers) == 1 and sub.render_levels == 1
    assert not other.modifiers
    enhance.remove_subdivision()
    assert [m.type for m in body.modifiers] == ["ARMATURE", "MESH_CACHE", "SOLIDIFY"]


# ---- a hand-made character for the physics switches ---------------------------------------------

def make_armature(bones):
    """bones: {name: (4x4 Blender matrix_local, parent)} in order."""
    data = bpy.data.armatures.new("arm")
    arm = bpy.data.objects.new("arm", data)
    bpy.context.scene.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    for name, (m, parent) in bones.items():
        eb = data.edit_bones.new(name)
        eb.head = (0, 0, 0)
        eb.tail = (0, 0.05, 0)
        eb.matrix = Matrix(m.tolist())
        if parent:
            eb.parent = data.edit_bones[parent]
    bpy.ops.object.mode_set(mode="OBJECT")
    return arm


def export_folder(tmp, channels, header):
    (tmp / "tracks").mkdir(parents=True, exist_ok=True)
    write_k2t(tmp / "tracks" / "c00.k2t", FRAMES, channels, header)
    scene = {"format": "kk2blender-scene", "version": 2, "complete": True, "characters": [{"id": "c00", "name": "A", "tracks": "tracks/c00.k2t"}],
             "bake": {"fps": 30, "frame_count": FRAMES, "tracks": {}}}
    (tmp / "scene.json").write_text(json.dumps(scene))
    bpy.context.scene["kk2b_folder"] = str(tmp)


def test_cloth_switches_between_unity_cache_and_blender():
    reset()
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, FRAMES
    arm = make_armature({"head": (np.eye(4), None)})
    arm["kkbp_key"] = "k"
    arm["kk2b_character"] = "c00"
    arm[physics.BONE_MAP] = json.dumps({"head": "head"})
    # A 3x3 cloth grid: Unity vertex i is Blender vertex i; the top row is pinned in Unity.
    mesh = bpy.data.meshes.new("skirt")
    mesh.from_pydata([(x * 0.1, 0, -y * 0.1) for y in range(3) for x in range(3)], [],
                     [(0, 1, 4, 3), (1, 2, 5, 4), (3, 4, 7, 6), (4, 5, 8, 7)])
    for name, values in ((cloth.MESH_ATTR, [0.0] * 9), (cloth.VERTEX_ATTR, [float(i) for i in range(9)])):
        a = mesh.attributes.new(name, "FLOAT", "POINT")
        a.data.foreach_set("value", values)
    skirt = bpy.data.objects.new("skirt", mesh)
    scene.collection.objects.link(skirt)
    skirt["kkbp_key"], skirt["kkbp_role"] = "k", "outfit"
    skirt.parent = arm
    skirt.modifiers.new("Armature", "ARMATURE").object = arm
    cache = skirt.modifiers.new(physics.CACHE_MODIFIER, "MESH_CACHE")  # what cloth.apply adds for a recorded cloth
    skirt["kk2b_cloth_mode"] = "unity"
    body = bpy.data.objects.new("Body", bpy.data.meshes.new("Body"))
    scene.collection.objects.link(body)
    body["kkbp_key"], body["kkbp_role"] = "k", "body"
    arm["kk2b_cloth"] = json.dumps({"m0": {"path": "o_skirt", "ordinal": 0, "cache": True, "settings": True}})
    params = {"max_distance": [0, 0, 0, 0.1, 0.1, 0.1, 0.2, 0.2, 3.4e38], "stretching_stiffness": 1.0, "bending_stiffness": 0.5,
              "damping": 0.2, "friction": 0.5, "use_gravity": True,
              "capsule_colliders": [{"transform": "head", "center": [0, 0, 0], "radius": 0.05, "height": 0.3, "direction": 1}],
              "sphere_colliders": []}
    export_folder(Path(tempfile.mkdtemp()), [
        ("root", "matrix", 0, np.tile(rows(np.eye(4)), (FRAMES, 1)), True),
        ("bone:head", "matrix", 0, np.tile(rows(translate(0, 1.5, 0)), (FRAMES, 1)), True),
    ], {"cloth": {"cloth:o_skirt": params}, "renderers": {}})

    n = physics.use_blender_cloth(arm)
    assert n == 1
    sim = skirt.modifiers[physics.SIM_MODIFIER]
    assert [m.type for m in skirt.modifiers] == ["ARMATURE", "MESH_CACHE", "CLOTH"], [m.type for m in skirt.modifiers]
    assert sim.show_render and not cache.show_render and skirt["kk2b_cloth_mode"] == "blender"
    assert sim.settings.vertex_group_mass == physics.PIN_GROUP
    assert abs(sim.settings.tension_stiffness - 50.0) < 1e-5
    assert (sim.point_cache.frame_start, sim.point_cache.frame_end) == (1, FRAMES)
    group = skirt.vertex_groups[physics.PIN_GROUP]
    weights = []
    for v in mesh.vertices:
        w = [g.weight for g in v.groups if g.group == group.index]
        weights.append(w[0] if w else 0.0)
    assert np.allclose(weights, [1, 1, 1, 0.5, 0.5, 0.5, 0, 0, 0], atol=1e-4), weights
    assert body.modifiers.get(physics.COLLISION_MODIFIER) is not None
    col = [o for o in bpy.data.objects if o.name.startswith("KK2B collider")]
    assert len(col) == 1 and col[0].parent_bone == "head" and col[0].modifiers[0].type == "COLLISION"
    # Unity (0, 1.5, 0) is Blender (0, 0, 1.5); the capsule is 0.15 long along Unity Y (Blender Z).
    assert np.allclose(col[0].matrix_world.translation, (0, 0, 1.5), atol=1e-4), col[0].matrix_world.translation
    assert np.allclose(col[0].matrix_world.to_scale(), (0.05, 0.05, 0.15), atol=1e-4), col[0].matrix_world.to_scale()
    assert physics.bake_cloth([skirt]) == 1
    assert sim.point_cache.is_baked
    # Back to the game's cache, and again to Blender, without setting anything up twice.
    assert physics.use_unity_cloth(arm) == 1
    assert cache.show_render and not sim.show_render and skirt["kk2b_cloth_mode"] == "unity"
    physics.use_blender_cloth(arm)
    assert sum(m.type == "CLOTH" for m in skirt.modifiers) == 1 and sim.show_render
    assert len([o for o in bpy.data.objects if o.name.startswith("KK2B collider")]) == 1


def test_bone_physics_bakes_and_switches():
    reset()
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, FRAMES
    # head -> hair (chain root) -> h1 -> h2, hanging along -Y in Unity.
    rest_unity = {"head": translate(0, 1.5, 0), "hair": translate(0, 0.1, 0), "h1": translate(0, -0.1, 0), "h2": translate(0, -0.1, 0)}
    parents = {"head": None, "hair": "head", "h1": "hair", "h2": "h1"}
    paths = {"head": "head", "hair": "head/hair", "h1": "head/hair/h1", "h2": "head/hair/h1/h2"}
    s = np.diag([-1.0, 1, 1, 1])
    skel = [SimpleNamespace(id=n, name=n, parent=parents[n], translation=tuple((s @ rest_unity[n] @ s)[:3, 3]),
                            rotation=(0.0, 0.0, 0.0, 1.0), game_scale=(1.0, 1.0, 1.0)) for n in rest_unity]
    rest = pose.rest_matrices([pose.RestBone(b.id, b.name, b.parent, b.translation, b.rotation) for b in skel])
    arm = make_armature({n: (rest[n], parents[n]) for n in rest_unity})
    # The game's result: h1 swings 10 degrees more each frame (what the game's dynamic bone did).
    world = {}
    chans = [("root", "matrix", 0, np.tile(rows(np.eye(4)), (FRAMES, 1)), True)]
    for n in rest_unity:
        seq = []
        for f in range(FRAMES):
            local = rest_unity[n] @ (rot_z(10 * f) if n == "h1" else np.eye(4))
            m = local if parents[n] is None else world[(parents[n], f)] @ local
            world[(n, f)] = m
            seq.append(rows(m))
        chans.append(("bone:" + paths[n], "matrix", 0, np.array(seq), False))
    particles_info = [
        {"transform": paths["hair"], "parent": -1, "init_local_position": [0, 0.1, 0], "init_local_rotation": [0, 0, 0, 1], "child_count": 1},
        {"transform": paths["h1"], "parent": 0, "init_local_position": [0, -0.1, 0], "init_local_rotation": [0, 0, 0, 1],
         "child_count": 1, "damping": 0.1, "elasticity": 0.1, "stiffness": 0.0, "inert": 0.0, "radius": 0.0},
        {"transform": paths["h2"], "parent": 1, "init_local_position": [0, -0.1, 0], "init_local_rotation": [0, 0, 0, 1],
         "child_count": 0, "damping": 0.1, "elasticity": 0.1, "stiffness": 0.0, "inert": 0.0, "radius": 0.0},
    ]
    header = {"renderers": {}, "dynamic_bones": {"dynbone:head/hair": {
        "type": "DynamicBone", "component": paths["hair"], "root": paths["hair"], "gravity": [0, 0, 0], "force": [0, 0, 0],
        "weight": 1.0, "colliders": [], "particles": particles_info}}}
    tmp = Path(tempfile.mkdtemp())
    export_folder(tmp, chans, header)
    from kk2blender import k2t
    tracks = k2t.read(tmp / "tracks" / "c00.k2t")
    ch = SimpleNamespace(armature=arm, parts=lambda roles=None: [arm])
    bundle = SimpleNamespace(skeleton=SimpleNamespace(bones=skel), expressions=SimpleNamespace(records=()), passes=(), materials=())
    bake = character.CharacterBake(ch, bundle, tracks, 1, print)
    bake.apply_bones()
    arm["kk2b_character"] = "c00"
    assert json.loads(arm[physics.BONE_MAP])["head/hair/h1/h2"] == "h2"
    assert set(json.loads(arm[physics.PHYSICS_REST])) == {"head", "head/hair", "head/hair/h1", "head/hair/h1/h2"}
    before = signature()
    assert not any(c for o in before["objects"] for c in o[3])  # the default import adds no constraints

    def skin(name, f):
        scene.frame_set(1 + f)
        bpy.context.view_layer.update()
        pb = arm.pose.bones[name]
        return np.array(arm.matrix_world @ pb.matrix @ pb.bone.matrix_local.inverted())

    def game(name, m_unity):
        return space.unity_to_blender(m_unity) @ np.linalg.inv(rest[name])

    assert physics.bake_bone_physics(arm) == 1
    state = physics.chains(arm)["dynbone:head/hair"]
    assert state["mode"] == "blender" and set(state["bones"]) == {"hair", "h1", "h2"}, state
    proxy = bpy.data.objects[f"{arm.name} physics"]
    assert proxy.data == arm.data and proxy.hide_render
    for name in ("hair", "h1", "h2"):
        con = arm.pose.bones[name].constraints[physics.CONSTRAINT]
        assert con.type == "COPY_TRANSFORMS" and con.target == proxy and not con.mute
    assert not arm.pose.bones["head"].constraints
    # Blender mode: no gravity, a still root: the simulated chain hangs at rest, whatever the game did.
    still = {"head": rest_unity["head"]}
    still["hair"] = still["head"] @ rest_unity["hair"]
    still["h1"] = still["hair"] @ rest_unity["h1"]
    still["h2"] = still["h1"] @ rest_unity["h2"]
    for f in (0, FRAMES - 1):
        for name in ("h1", "h2"):
            assert np.allclose(skin(name, f), game(name, still[name]), atol=1e-4), (name, f)
    # Recorded mode: the game's swing plays again.
    physics.set_bone_physics_mode(arm, "recorded")
    assert all(arm.pose.bones[n].constraints[physics.CONSTRAINT].mute for n in ("hair", "h1", "h2"))
    for f in (0, FRAMES - 1):
        for name in ("h1", "h2"):
            assert np.allclose(skin(name, f), game(name, world[(name, f)]), atol=1e-4), (name, f)
    # Per chain: switch only this chain back.
    physics.set_bone_physics_mode(arm, "blender", ["dynbone:head/hair"])
    assert not arm.pose.bones["h2"].constraints[physics.CONSTRAINT].mute
    # Baking again replaces the keys rather than adding to them.
    assert physics.bake_bone_physics(arm) == 1
    action = proxy.animation_data.action
    from bpy_extras import anim_utils
    bag = anim_utils.action_get_channelbag_for_slot(action, proxy.animation_data.action_slot)
    paths_ = [(fc.data_path, fc.array_index) for fc in bag.fcurves]
    assert len(paths_) == len(set(paths_)) == 3 * 10, len(paths_)


_WANT = [w for w in os.environ.get("KK2B_TESTS", "").split(",")] or [""]
TESTS = [v for k, v in sorted(globals().items())
         if k.startswith("test_") and any(w in k for w in _WANT)]  # KK2B_TESTS: run a subset (comma-separated)

failed = 0
for t in TESTS:
    try:
        t()
        print("PASS", t.__name__)
    except Exception:
        failed += 1
        print("FAIL", t.__name__)
        traceback.print_exc()
print(f"{len(TESTS) - failed} passed, {failed} failed")
sys.exit(1 if failed else 0)
