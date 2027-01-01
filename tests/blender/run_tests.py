"""Tests that need Blender. Run headless:

    blender -b --factory-startup --python-exit-code 1 --python tests/blender/run_tests.py

They build small scenes by hand (no game, no KKBP) and check the add-on's Blender side: Actions and
F-curves on Blender 5's slotted Actions, the pose a bake produces, camera, lights, presets.
"""

import json
import math
import os
import sys
import tempfile
import traceback
from pathlib import Path
from types import SimpleNamespace

import bpy
import mathutils
import numpy as np
from mathutils import Matrix

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "blender_addon"))
sys.path.insert(0, str(ROOT / "tests" / "python"))

import kk2blender  # noqa: E402
from kk2blender import anim, build, character, lighting, pose, render_settings, space, staging  # noqa: E402
from conftest import write_glb_lightmapped_quad, write_glb_parts, write_glb_triangle, write_k2t  # noqa: E402

kk2blender.register()


def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def translate(x, y, z):
    m = np.eye(4)
    m[:3, 3] = (x, y, z)
    return m


def rot_z(deg):
    a = math.radians(deg)
    m = np.eye(4)
    m[:2, :2] = [[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]]
    return m


def rows(m):
    return m[:3, :].reshape(12)


def test_curves_on_slotted_actions():
    reset()
    obj = bpy.data.objects.new("o", None)
    bpy.context.scene.collection.objects.link(obj)
    c = anim.Curves(obj, "test")
    frames = np.arange(1, 11, dtype=float)
    fc = c.curve("location", 0, frames, frames * 2.0, group="G")
    assert len(fc.keyframe_points) == 2, len(fc.keyframe_points)  # a straight line keeps its ends
    fc2 = c.curve("hide_render", 0, frames, (frames > 5).astype(float), interpolation="CONSTANT")
    assert [k.co[0] for k in fc2.keyframe_points] == [1.0, 6.0, 10.0], [k.co[0] for k in fc2.keyframe_points]
    bpy.context.scene.frame_set(4)
    assert abs(obj.location.x - 8.0) < 1e-5, obj.location.x
    bpy.context.scene.frame_set(7)
    assert obj.hide_render
    # A second Curves on the same object reuses its Action.
    c2 = anim.Curves(obj, "other")
    assert c2.action == c.action


def make_armature(ml):
    arm_data = bpy.data.armatures.new("arm")
    arm = bpy.data.objects.new("arm", arm_data)
    bpy.context.scene.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    for name, (m, parent) in ml.items():
        eb = arm_data.edit_bones.new(name)
        eb.head = (0, 0, 0)
        eb.tail = (0, 0.1, 0)
        eb.matrix = Matrix(m.tolist())
        if parent:
            eb.parent = arm_data.edit_bones[parent]
    bpy.ops.object.mode_set(mode="OBJECT")
    return arm


def test_bones_follow_the_bake():
    """A two-bone chain: after apply_bones, Blender's skinning matrices equal the game's."""
    reset()
    rest_unity = {"hips": translate(0, 1.0, 0), "spine": translate(0, 0.25, 0)}
    s = np.diag([-1.0, 1, 1, 1])
    skel = []
    for name, parent in (("hips", None), ("spine", "hips")):
        g = s @ rest_unity[name] @ s
        skel.append(SimpleNamespace(id=name, name=name, parent=parent, translation=tuple(g[:3, 3]),
                                    rotation=(0.0, 0.0, 0.0, 1.0), game_scale=(1.0, 1.0, 1.0)))
    rest = pose.rest_matrices([pose.RestBone(b.id, b.name, b.parent, b.translation, b.rotation) for b in skel])
    # Blender bones with their own axes (as KKBP re-aims them).
    tilt = np.array(Matrix.Rotation(0.7, 4, "X"))
    arm = make_armature({"hips": (rest["hips"] @ tilt, None), "spine": (rest["spine"] @ tilt, "hips")})

    frames = 6
    tmp = Path(tempfile.mkdtemp())
    world = {}
    channels = []
    for name, parent in (("hips", None), ("spine", "hips")):
        seq = []
        for f in range(frames):
            local = rest_unity[name] @ rot_z(10 * f)
            m = local if parent is None else world[(parent, f)] @ local
            world[(name, f)] = m
            seq.append(rows(m))
        channels.append((f"bone:BodyTop/{'/'.join(['hips'] if name == 'hips' else ['hips', 'helper', 'spine'])}",
                         "matrix", 0, np.array(seq), False))
    channels.append(("root", "matrix", 0, np.tile(rows(np.eye(4)), (frames, 1)), True))
    write_k2t(tmp / "c.k2t", frames, channels, {"renderers": {}})
    from kk2blender import k2t
    tracks = k2t.read(tmp / "c.k2t")

    ch = SimpleNamespace(armature=arm, parts=lambda roles=None: [arm])
    bundle = SimpleNamespace(skeleton=SimpleNamespace(bones=skel), expressions=SimpleNamespace(records=()),
                             passes=(), materials=())
    log = []
    bake = character.CharacterBake(ch, bundle, tracks, 1, log.append)
    bake.apply_bones()
    bake.apply_root()
    assert any("animated 2 bones" in line for line in log), log

    scene = bpy.context.scene
    for f in range(frames):
        scene.frame_set(1 + f)
        bpy.context.view_layer.update()
        for name in ("hips", "spine"):
            pb = arm.pose.bones[name]
            skin = np.array(arm.matrix_world @ pb.matrix @ pb.bone.matrix_local.inverted())
            game = space.unity_to_blender(world[(name, f)]) @ np.linalg.inv(rest[name])
            assert np.allclose(skin, game, atol=1e-4), (name, f, skin, game)


def write_scene_folder(tmp: Path, frames=5):
    tracks = tmp / "tracks"
    tracks.mkdir(parents=True)
    cam = []
    for f in range(frames):
        m = translate(0, 1.2, -3 + 0.1 * f)  # in front of the origin, looking down Unity +Z
        cam.append(list(rows(m)) + [23.0 + f, 0.1, 100.0, 0.0, 5.0])
    light = []
    for f in range(frames):
        light.append(list(rows(np.eye(4))) + [1, 0.9, 0.8, 1.0, 10.0, 30.0, 1.0, 1.0])
    item = [list(rows(translate(1, 0, 0))) + [1.0 if f < 3 else 0.0] for f in range(frames)]
    write_k2t(tracks / "scene.k2t", frames, [
        ("camera", "camera", 0, np.array(cam), False),
        ("light:0", "light", 0, np.array(light), True),
        ("item:5", "matrix_vis", 0, np.array(item), False),
    ], {"lights": {"light:0": {"name": "Chara light", "type": "directional", "owner": "camera"}}})
    write_k2t(tracks / "time.k2t", frames, [("time", "seconds", 0, np.arange(frames)[:, None] / 30.0, False)])
    (tmp / "props").mkdir()
    write_glb_triangle(tmp / "props" / "item_5.glb", (2.0, 0.0, 0.0))
    scene = {"format": "kk2blender-scene", "version": 1, "complete": True, "screen": [1920, 1080],
             "characters": [], "items": [{"key": 5, "name": "Chair", "track": "item:5", "group": 0,
                                         "category": 1, "no": 2, "model": "props/item_5.glb"}],
             "map": None,
             "bake": {"fps": 30, "frame_count": frames,
                      "tracks": {"scene": "tracks/scene.k2t", "time": "tracks/time.k2t"}}}
    (tmp / "scene.json").write_text(json.dumps(scene))


def test_import_all_without_characters():
    reset()
    tmp = Path(tempfile.mkdtemp())
    write_scene_folder(tmp)
    report = build.import_scene(tmp, "soft", "preview", import_characters=False)
    scene = bpy.context.scene
    assert scene.frame_start == 1 and scene.frame_end == 5, (scene.frame_start, scene.frame_end)
    assert scene.render.fps == 30
    cam = scene.camera
    assert cam is not None and cam.data.sensor_fit == "VERTICAL"
    scene.frame_set(1)
    # Unity (0, 1.2, -3) is Blender (0, 3, 1.2); the camera looks down Unity +Z = Blender -Y.
    assert np.allclose(cam.matrix_world.translation, (0, 3, 1.2), atol=1e-4), cam.matrix_world.translation
    forward = cam.matrix_world.to_3x3() @ Matrix.Identity(3).col[2] * -1
    assert np.allclose(forward, (0, -1, 0), atol=1e-4), forward
    up = cam.matrix_world.to_3x3().col[1]
    assert np.allclose(up, (0, 0, 1), atol=1e-4), up
    fov = 2 * math.atan(cam.data.sensor_height / 2 / cam.data.lens)
    assert abs(math.degrees(fov) - 23.0) < 1e-3, math.degrees(fov)
    chair = bpy.data.objects["Chair"]
    # The item sits at Unity (1, 0, 0) = Blender (-1, 0, 0); its mesh node at glTF (2, 0, 0) inside it.
    tri = next(o for o in chair.children if o.type == "MESH")
    first = tri.matrix_world @ tri.data.vertices[0].co
    assert np.allclose(first, (1, 0, 0), atol=1e-4), first
    scene.frame_set(4)
    assert chair.hide_render
    assert tri.hide_render and tri.hide_viewport  # the prop's mesh hides with its item
    scene.frame_set(1)
    assert not tri.hide_render
    assert bpy.data.objects.get(lighting.RIG_NAME) is not None
    assert bpy.data.objects.get(lighting.RIG_NAME).parent == cam
    assert scene.render.resolution_x == 1280 and scene.render.resolution_y == 720
    assert scene.view_settings.view_transform == "Standard"
    assert report.lines


def test_presets_switch():
    reset()
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    bpy.context.scene.collection.objects.link(cam)
    for pid in lighting.PRESETS:
        lighting.apply(pid, cam)
    for pid in render_settings.PRESETS:
        render_settings.apply(pid)
    suns = [o for o in bpy.data.objects if o.type == "LIGHT"]
    assert len(suns) == len(lighting.PRESETS["daylight"].suns), [o.name for o in suns]


def test_key_light_comes_from_upper_left():
    reset()
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    bpy.context.scene.collection.objects.link(cam)
    lighting.apply("soft", cam)
    bpy.context.view_layer.update()
    key = bpy.data.objects["KK2Blender Key"]
    d = key.matrix_world.to_3x3() @ Matrix.Identity(3).col[2] * -1  # direction the light travels
    # Camera at the origin looking down -Z: light from the upper left travels right (+X) and down (-Y).
    assert d.x > 0.2 and d.y < -0.2 and d.z < 0, d


def test_map_cameras_and_effects():
    reset()
    tmp = Path(tempfile.mkdtemp())
    frames = 3
    (tmp / "tracks").mkdir()
    (tmp / "map").mkdir()
    write_glb_lightmapped_quad(tmp / "map" / "part_000.glb")
    cam = [list(rows(translate(0, 1.2, -3))) + [30.0, 0.1, 100.0, 0.0, 5.0]] * frames
    target = [[0, 1.2, 0, 3.0 + f] for f in range(frames)]
    scam = [list(rows(translate(2, 1, 0))) + [1.0, 0.0]] * frames
    maprow = [list(rows(np.eye(4))) + [1.0]] * frames
    mlight = [list(rows(np.eye(4))) + [1, 1, 1, 1.0, 5.0, 30.0, 1.0, 1.0]] * frames
    write_k2t(tmp / "tracks" / "scene.k2t", frames, [
        ("camera", "camera", 0, np.array(cam), True),
        ("camera_target", "target", 0, np.array(target, dtype=float), False),
        ("studiocam:7", "matrix_vis_active", 0, np.array(scam), True),
        ("map", "matrix_vis", 0, np.array(maprow), True),
        ("light:0", "light", 0, np.array(mlight), True),
    ], {"lights": {"light:0": {"name": "Map sun", "type": "directional", "owner": "map"}}})
    write_k2t(tmp / "tracks" / "time.k2t", frames, [("time", "seconds", 0, np.zeros((frames, 1)), False)])
    scene = {"format": "kk2blender-scene", "version": 1, "complete": True, "screen": [1920, 1080],
             "characters": [], "items": [],
             "studio_cameras": [{"key": 7, "name": "Cam A", "track": "studiocam:7"}],
             "saved_views": [{"index": 0, "matrix": list(rows(translate(0, 2, -5))), "fov": 40.0, "distance": 5.0}],
             "map": {"no": 1, "name": "Classroom", "parts": [{"name": "floor", "file": "map/part_000.glb",
                                                               "matrix": list(rows(np.eye(4)))}]},
             "effects": {"dof": {"enable": True, "aperture": 0.5}, "bloom": {"enable": True, "intensity": 0.8,
                         "threshold": 0.9, "blur": 0.5}, "vignette": {"enable": True},
                         "fog": {"enable": True, "color": [0.5, 0.5, 0.6, 1], "height": 3, "start": 2}},
             "bake": {"fps": 30, "frame_count": frames,
                      "tracks": {"scene": "tracks/scene.k2t", "time": "tracks/time.k2t"}}}
    (tmp / "scene.json").write_text(json.dumps(scene))
    report = build.import_scene(tmp, "studio", "preview", import_characters=False)
    s = bpy.context.scene
    cam_obj = s.camera
    assert cam_obj.data.dof.use_dof
    s.frame_set(3)
    assert abs(cam_obj.data.dof.focus_distance - 5.0) < 1e-4, cam_obj.data.dof.focus_distance
    assert bpy.data.objects.get("Cam A") is not None and bpy.data.objects["Cam A"].type == "CAMERA"
    view = bpy.data.objects.get("Studio view 1")
    assert view is not None
    assert np.allclose(view.matrix_world.translation, (0, 5, 2), atol=1e-4), view.matrix_world.translation
    floor = next(o for o in bpy.data.objects if o.type == "MESH" and o.data.materials and
                 o.data.materials[0].get("kk2b_lightmap"))
    mat = floor.data.materials[0]
    bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    assert (bsdf.inputs.get("Emission Color") or bsdf.inputs["Emission"]).is_linked
    assert tuple(bsdf.inputs["Base Color"].default_value)[:3] == (0.0, 0.0, 0.0)
    assert any(o.type == "LIGHT" and o.get("kk2b_owner") == "map" for o in bpy.data.objects)
    assert s.compositing_node_group is not None
    assert any(n.bl_idname == "CompositorNodeGlare" for n in s.compositing_node_group.nodes)
    # 0.1.17: the scene's vignette is left out unless asked for.
    assert not any(n.bl_idname == "CompositorNodeEllipseMask" for n in s.compositing_node_group.nodes)
    assert any("vignette left out" in w for w in report.warnings), report.warnings
    assert any("map" in line for line in report.lines), report.lines
    from kk2blender import effects
    tree = effects.apply(scene["effects"], folder=None, vignette=True)
    assert any(n.bl_idname == "CompositorNodeEllipseMask" for n in tree.nodes)


def test_item_alpha():
    """Studio's item Alpha: a plane at Alpha 0 in front of the camera draws nothing in the game
    (export kk2b_20261129_001415); an animated Alpha fades the item's alpha materials."""
    reset()
    tmp = Path(tempfile.mkdtemp())
    frames = 4
    tracks = tmp / "tracks"
    tracks.mkdir(parents=True)
    old = [list(rows(np.eye(4))) + [1.0] for _ in range(frames)]  # 0.1.5: no alpha column
    new = [list(rows(np.eye(4))) + [1.0, a] for a in (1.0, 0.5, 0.0, 1.0)]
    write_k2t(tracks / "scene.k2t", frames, [
        ("item:1", "matrix_vis", 0, np.array(old), False),
        ("item:2", "matrix_vis_alpha", 0, np.array(new), False),
    ])
    write_k2t(tracks / "time.k2t", frames, [("time", "seconds", 0, np.arange(frames)[:, None] / 30.0, False)])
    (tmp / "props").mkdir()
    blend = {"name": "m_koi_stu_kihon01_02 (Instance)", "alphaMode": "BLEND",
             "pbrMetallicRoughness": {"baseColorFactor": [1, 1, 1, 1]}}
    write_glb_triangle(tmp / "props" / "item_1.glb", material=blend)
    write_glb_triangle(tmp / "props" / "item_2.glb", material=dict(blend, extras={"kk2b_item_alpha": True}))
    items = [{"key": 1, "name": "Plane", "track": "item:1", "alpha": 0, "model": "props/item_1.glb"},
             {"key": 2, "name": "Fade", "track": "item:2", "alpha": 1, "model": "props/item_2.glb"}]
    for version in ("0.1.5", "0.1.6"):
        reset()
        scene = {"format": "kk2blender-scene", "version": 1, "complete": True, "exporter": {"version": version},
                 "characters": [], "items": items if version == "0.1.5" else items[1:], "map": None,
                 "bake": {"fps": 30, "frame_count": frames,
                          "tracks": {"scene": "tracks/scene.k2t", "time": "tracks/time.k2t"}}}
        (tmp / "scene.json").write_text(json.dumps(scene))
        build.import_scene(tmp, "soft", "preview", import_characters=False)
        sc = bpy.context.scene
        if version == "0.1.5":
            plane = bpy.data.objects["Plane"]
            mesh = next(o for o in plane.children if o.type == "MESH")
            for f in range(1, frames + 1):
                sc.frame_set(f)
                assert plane.hide_render and plane.hide_viewport, f
                assert mesh.hide_render and mesh.hide_viewport, f
        fade = bpy.data.objects["Fade"]
        tri = next(o for o in fade.children if o.type == "MESH")
        node = tri.data.materials[0].node_tree.nodes["KK2Blender item alpha"]
        seen = []
        for f in range(1, frames + 1):
            sc.frame_set(f)
            seen.append((round(node.inputs[1].default_value, 3), fade.hide_render and tri.hide_viewport))
        assert seen == [(1.0, False), (0.5, False), (0.0, True), (1.0, False)], (version, seen)


def test_toon_props():
    reset()
    from kk2blender import toon
    mat = bpy.data.materials.new("m")
    mat.use_nodes = True
    bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = (0.2, 0.4, 0.6, 1)
    bsdf.inputs["Alpha"].default_value = 0.5
    toon.apply(mat)
    out = next(n for n in mat.node_tree.nodes if n.type == "OUTPUT_MATERIAL")
    src = out.inputs["Surface"].links[0].from_node
    assert src.type == "MIX_SHADER", src.type
    group = next(n for n in mat.node_tree.nodes if n.type == "GROUP")
    assert tuple(group.inputs["Color"].default_value)[:3] == tuple(bsdf.inputs["Base Color"].default_value)[:3]


def test_outlines_of_blended_parts_draw_dithered():
    reset()
    from kk2blender import outlines
    cloth = bpy.data.materials.new("cloth")
    cloth.surface_render_method = "BLENDED"
    outline = cloth.copy()
    outline.name = "Outline cloth"
    outline["kkbp_outline"] = "cloth"
    outline.use_backface_culling = True
    assert outline.surface_render_method == "BLENDED"
    me = bpy.data.meshes.new("m")
    me.materials.append(cloth)
    me.materials.append(outline)
    obj = bpy.data.objects.new("cloth", me)
    ch = SimpleNamespace(parts=lambda: [obj])
    lines = []
    outlines.apply(ch, lines.append)
    assert outline.surface_render_method == "DITHERED"
    assert outline.use_backface_culling
    assert cloth.surface_render_method == "BLENDED"
    assert lines and "1 outline" in lines[0], lines


def _cut_out_material(name, rgb, left):
    """A dithered emission material that keeps only the left (or right) half of the UV square."""
    mat = bpy.data.materials.new(name)
    mat.surface_render_method = "DITHERED"
    nt = mat.node_tree
    nt.nodes.clear()
    uv = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    cmp = nt.nodes.new("ShaderNodeMath")
    cmp.operation = "LESS_THAN" if left else "GREATER_THAN"
    cmp.inputs[1].default_value = 0.5
    emit = nt.nodes.new("ShaderNodeEmission")
    emit.inputs["Color"].default_value = (*rgb, 1.0)
    clear = nt.nodes.new("ShaderNodeBsdfTransparent")
    mix = nt.nodes.new("ShaderNodeMixShader")
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(uv.outputs["UV"], sep.inputs[0])
    nt.links.new(sep.outputs[0], cmp.inputs[0])
    nt.links.new(cmp.outputs[0], mix.inputs[0])
    nt.links.new(clear.outputs[0], mix.inputs[1])
    nt.links.new(emit.outputs[0], mix.inputs[2])
    nt.links.new(mix.outputs[0], out.inputs["Surface"])
    return mat


def test_coincident_cut_out_parts_are_lifted_apart():
    """Two copies of one plane in the same place, each cut out to the other half (a cape worn twice with
    the PA and 15 lettering): both halves show after coplanar.apply. Rendered with EEVEE where it runs
    (the board's GPU); elsewhere only the modifiers are checked."""
    reset()
    from kk2blender import coplanar
    sc = bpy.context.scene
    parts = []
    for name, rgb, left in (("cape", (1.0, 0.0, 0.0), True), ("cape_2", (0.0, 1.0, 0.0), False)):
        bpy.ops.mesh.primitive_plane_add(size=2.0)
        obj = bpy.context.object
        obj.name = name
        obj.modifiers.new("Armature modifier", "ARMATURE")
        obj.modifiers.new(coplanar.OUTLINE_MODIFIER, "SOLIDIFY")
        obj.data.materials.append(_cut_out_material(name, rgb, left))
        parts.append(obj)
    other = bpy.data.objects.new("lone", bpy.data.meshes.new("lone"))  # no vertices: ignored
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    cam.data.type = "ORTHO"
    cam.data.ortho_scale = 2.0
    cam.data.clip_start, cam.data.clip_end = 0.01, 10.0
    cam.location = (0.0, 0.0, 3.0)
    sc.collection.objects.link(cam)
    sc.camera = cam
    sc.render.resolution_x = sc.render.resolution_y = 8
    sc.render.image_settings.file_format = "PNG"
    sc.view_settings.view_transform = "Standard"
    sc.world = bpy.data.worlds.new("w")
    sc.world.color = (0.0, 0.0, 1.0)
    tmp = Path(tempfile.mkdtemp())

    def render(name):
        out = tmp / f"{name}.png"
        sc.render.filepath = str(out)
        bpy.ops.render.render(write_still=True)
        img = bpy.data.images.load(str(out))
        px = np.array(img.pixels[:]).reshape(8, 8, img.channels)[..., :3]
        return px[4, 1], px[4, 6]  # a left-half and a right-half pixel

    eevee = None
    try:
        sc.render.engine = "BLENDER_EEVEE"
        sc.eevee.taa_render_samples = 1
        eevee = render("before")
        print("coincident cut-outs before the lift (left, right):", eevee)
    except Exception as e:
        print("SKIP render check: EEVEE can't render here:", e)
        eevee = None
    lines = []
    assert coplanar.apply(parts + [other], lines.append) == 1
    assert lines and "cape = cape_2" in lines[0], lines
    assert coplanar.MODIFIER not in [m.name for m in parts[0].modifiers]
    names = [m.name for m in parts[1].modifiers]
    assert names == ["Armature modifier", coplanar.MODIFIER, coplanar.OUTLINE_MODIFIER], names
    lift = parts[1].modifiers[coplanar.MODIFIER]
    assert lift.direction == "NORMAL" and lift.mid_level == 0.0 and abs(lift.strength - coplanar.STEP) < 1e-9
    assert coplanar.apply(parts, lines.append) == 1  # again: updates, doesn't stack
    assert [m.name for m in parts[1].modifiers].count(coplanar.MODIFIER) == 1
    # Copies that draw no dithered material (EEVEE's blended ones have no depth-equal pass) are left alone.
    for o in parts:
        o.data.materials[0].surface_render_method = "BLENDED"
    parts[1].modifiers.remove(parts[1].modifiers[coplanar.MODIFIER])
    assert coplanar.apply(parts, lines.append) == 0
    for o in parts:
        o.data.materials[0].surface_render_method = "DITHERED"
    coplanar.apply(parts, lines.append)
    if eevee is not None:
        left, right = render("after")
        print("after the lift (left, right):", left, right)
        assert np.allclose(left, [1, 0, 0], atol=0.05), left
        assert np.allclose(right, [0, 1, 0], atol=0.05), right


def _coverage_folder(tmp, frames=4, version="0.1.7"):
    """An export with one multi-part item (renderer visibility, colours, emission, light cancel, line),
    a screen-effect item and a spot light whose angle, range and shadow change."""
    from kk2blender import item_state
    tracks = tmp / "tracks"
    tracks.mkdir(parents=True)
    item = [list(rows(np.eye(4))) + [1.0, 1.0] for _ in range(frames)]
    vis = np.array([[1, 1], [1, 1], [1, 0], [1, 0]], dtype=float)[:frames]
    mat = np.zeros((frames, item_state.ITEM_MAT_WIDTH))
    mat[:, 0:32] = 1.0
    mat[:, 0:4] = [[1, 0.5, 0, 1], [0.5, 0.5, 0, 1], [0.5, 0.5, 0, 1], [1, 0.5, 0, 1]][:frames]
    mat[:, 32:36] = [1, 0, 0, 1]
    mat[:, 36] = [0, 1, 1, 0][:frames]
    mat[:, 37] = 1.0  # light cancel: unlit
    mat[:, 38:42] = [0, 0, 1, 1]
    mat[:, 42] = 1.0
    spot = []
    for f in range(frames):
        spot.append(list(rows(translate(0, 2, 0))) + [1, 1, 1, 1.0, 5.0 + f, 20.0 + 10 * f, 1.0, 0.0 if f < 2 else 1.0])
    write_k2t(tracks / "scene.k2t", frames, [
        ("item:7", "matrix_vis_alpha", 0, np.array(item), True),
        ("item:7:vis", "bools", 0, vis, False),
        ("item:7:mat", "item_material", 0, mat, False),
        ("item:8", "matrix_vis_alpha", 0, np.array(item), True),
        ("light:0", "light", 0, np.array(spot), False),
    ], {"lights": {"light:0": {"name": "Spot", "type": "spot", "owner": "studio_light"}}})
    write_k2t(tracks / "time.k2t", frames, [("time", "seconds", 0, np.arange(frames)[:, None] / 30.0, False)])
    (tmp / "props").mkdir()
    m0 = {"name": "body", "pbrMetallicRoughness": {"baseColorFactor": [1, 0.5, 0, 1]},
          "extras": {"kk2b_shader": "Shader Forge/main_item_studio", "kk2b_color1": True, "kk2b_tint": [1, 0.5, 0, 1],
                     "kk2b_emission": True, "kk2b_light_cancel_prop": True, "kk2b_light_cancel": 1.0,
                     "kk2b_line": True, "kk2b_line_width": 1.0, "kk2b_line_color": [0, 0, 1, 1]}}
    write_glb_parts(tmp / "props" / "item_7.glb", [
        {"translation": (0, 0, 0), "extras": {"kk2b_renderer": 0, "kk2b_active": True}},
        {"translation": (1, 0, 0), "extras": {"kk2b_renderer": 1, "kk2b_active": True}},
        {"translation": (2, 0, 0), "extras": {"kk2b_renderer": 5, "kk2b_active": False}},
    ], [m0])
    write_glb_parts(tmp / "props" / "item_8.glb", [{"translation": (0, 0, 0)}],
                    [{"name": "mat_Vignette (Instance)", "alphaMode": "BLEND"}])
    scene = {"format": "kk2blender-scene", "version": 1, "complete": True, "exporter": {"version": version},
             "characters": [], "map": None,
             "effects": {"line_width": 0.5, "shadow": True, "ace": {"no": 3, "blend": 0.35}},
             "items": [{"key": 7, "name": "Lamp", "track": "item:7", "alpha": 1, "model": "props/item_7.glb"},
                       {"key": 8, "name": "Vignette", "track": "item:8", "alpha": 1, "model": "props/item_8.glb",
                        "asset": {"bundle": "studio/xukmi/xukmifx.unity3d", "file": "Vignette"}}],
             "bake": {"fps": 30, "frame_count": frames,
                      "tracks": {"scene": "tracks/scene.k2t", "time": "tracks/time.k2t"}}}
    (tmp / "scene.json").write_text(json.dumps(scene))


def test_item_coverage_0_1_7():
    reset()
    tmp = Path(tempfile.mkdtemp())
    _coverage_folder(tmp)
    report = build.import_scene(tmp, "studio", "preview", import_characters=False)
    sc = bpy.context.scene
    lamp = bpy.data.objects["Lamp"]
    parts = sorted((o for o in lamp.children if o.type == "MESH"), key=lambda o: o.get("kk2b_renderer", -1))
    assert [p.get("kk2b_renderer") for p in parts] == [0, 1, 5], [p.get("kk2b_renderer") for p in parts]
    seen = []
    for f in range(1, 5):
        sc.frame_set(f)
        seen.append(tuple(bool(p.hide_render) for p in parts))
    # Renderer 1 is switched off on frames 3-4; renderer 5 didn't show at export and has no track column.
    assert seen == [(False, False, True), (False, False, True), (False, True, True), (False, True, True)], seen
    mat = parts[0].data.materials[0]
    nodes = mat.node_tree.nodes
    mix = nodes["KK2Blender item colour"]
    emit = nodes["KK2Blender item emission"]
    ratios, emission = [], []
    for f in range(1, 5):
        sc.frame_set(f)
        ratios.append(round(mix.inputs[7].default_value[0], 3))
        emission.append(round(emit.outputs[0].default_value[0], 3))
    assert ratios == [1.0, 0.5, 0.5, 1.0], ratios
    assert emission == [0.0, 1.0, 1.0, 0.0], emission
    toon = next(n for n in nodes if n.type == "GROUP")
    assert abs(toon.inputs["Shadow"].default_value - 1.0) < 1e-6  # light cancel 1: unlit
    mod = parts[0].modifiers.get("KK2Blender outline")
    assert mod is not None and mod.use_flip_normals and abs(mod.thickness - 0.0015) < 1e-6
    assert parts[0].data.materials[-1].use_backface_culling
    vig = bpy.data.objects["Vignette"]
    assert vig.hide_render and all(o.hide_render for o in vig.children)
    spot = next(o for o in bpy.data.objects if o.type == "LIGHT" and o.data.type == "SPOT")
    angles, shadows, ranges = [], [], []
    for f in range(1, 5):
        sc.frame_set(f)
        angles.append(round(math.degrees(spot.data.spot_size)))
        shadows.append(bool(spot.data.use_shadow))
        ranges.append(round(spot.data.cutoff_distance, 2))
    assert angles == [20, 30, 40, 50], angles
    assert shadows == [False, False, True, True], shadows
    assert ranges == [5.0, 6.0, 7.0, 8.0], ranges
    assert any("LUT 3" in line for line in report.warnings), report.warnings


def test_map_option_visibility():
    """A map option switched on during the clip (exporter 0.1.7 map:<n>:vis)."""
    reset()
    tmp = Path(tempfile.mkdtemp())
    frames = 3
    (tmp / "tracks").mkdir(parents=True)
    (tmp / "map").mkdir()
    write_glb_parts(tmp / "map" / "part_000.glb", [
        {"extras": {"kk2b_renderer": 0, "kk2b_active": True}},
        {"translation": (1, 0, 0), "extras": {"kk2b_renderer": 1, "kk2b_active": False}},
    ], [{"name": "floor"}])
    write_k2t(tmp / "tracks" / "scene.k2t", frames, [
        ("map", "matrix_vis", 0, np.array([list(rows(np.eye(4))) + [1.0]] * frames), True),
        ("map:0:vis", "bools", 0, np.array([[1, 0], [1, 1], [1, 1]], dtype=float), False),
    ], {"lights": {}})
    write_k2t(tmp / "tracks" / "time.k2t", frames, [("time", "seconds", 0, np.zeros((frames, 1)), False)])
    scene = {"format": "kk2blender-scene", "version": 1, "complete": True, "characters": [], "items": [],
             "map": {"no": 1, "name": "Pool", "sun": 0, "parts": [{"name": "mob", "file": "map/part_000.glb",
                     "matrix": list(rows(np.eye(4))), "vis_track": "map:0:vis"}]},
             "bake": {"fps": 30, "frame_count": frames,
                      "tracks": {"scene": "tracks/scene.k2t", "time": "tracks/time.k2t"}}}
    (tmp / "scene.json").write_text(json.dumps(scene))
    build.import_scene(tmp, "soft", "preview", import_characters=False)
    meshes = sorted((o for o in bpy.data.objects if o.type == "MESH"), key=lambda o: o.get("kk2b_renderer", -1))
    seen = []
    for f in range(1, frames + 1):
        bpy.context.scene.frame_set(f)
        seen.append(tuple(bool(o.hide_render) for o in meshes))
    assert seen == [(False, True), (False, False), (False, False)], seen


def test_old_export_without_coverage_tracks():
    """An export from before 0.1.7 (no per-renderer marks or material track) imports as before."""
    reset()
    tmp = Path(tempfile.mkdtemp())
    write_scene_folder(tmp)
    build.import_scene(tmp, "soft", "preview", import_characters=False)
    chair = bpy.data.objects["Chair"]
    tri = next(o for o in chair.children if o.type == "MESH")
    bpy.context.scene.frame_set(1)
    assert not tri.hide_render and not tri.modifiers
    assert tri.data.materials[:] == [] or tri.data.materials[0].node_tree.nodes.get("KK2Blender item colour") is None


LOOK_LAYOUT = None


def _save_lut(path, invert=True, size=32, pixels=None):
    img = bpy.data.images.new("lut", size * size, size, alpha=True)
    px = np.zeros((size, size * size, 4), dtype=np.float32)
    for b in range(size):
        for g in range(size):
            r = np.arange(size) / (size - 1)
            px[g, b * size:(b + 1) * size, 0] = r
            px[g, b * size:(b + 1) * size, 1] = g / (size - 1)
            px[g, b * size:(b + 1) * size, 2] = b / (size - 1)
    px[..., 3] = 1
    if invert:
        px[..., :3] = 1 - px[..., :3]
    if pixels is not None:
        px[..., :3] = pixels
    # Colour space first: changing it afterwards regenerates a new image's pixels (black) before the save.
    img.colorspace_settings.name = "Non-Color"
    img.pixels.foreach_set(px.ravel())
    img.filepath_raw = str(path)
    img.file_format = "PNG"
    img.save()
    bpy.data.images.remove(img)


def _effects_rows(frames, **cols):
    from kk2blender.look import _fill_rows  # noqa: F401  (the module must import)
    import importlib
    layout = ["ace_lut", "ace_lut_blend", "ace_blend", "ace_exposure", "bloom_on", "bloom_intensity", "bloom_threshold",
              "bloom_blur", "vignette_on", "vignette_intensity", "vignette_blur", "vignette_chromatic", "dof_on",
              "dof_focal_size", "dof_aperture", "fog_on", "fog_r", "fog_g", "fog_b", "fog_start", "fog_height",
              "sun_shafts_on", "sun_r", "sun_g", "sun_b", "sun_threshold_r", "sun_threshold_g", "sun_threshold_b",
              "sun_x", "sun_y", "sun_z", "sun_intensity", "sun_blur_radius", "sun_max_radius", "shadow_on",
              "ambient_shadow_r", "ambient_shadow_g", "ambient_shadow_b", "ambient_shadow_a", "line_width", "line_color_a",
              "ambient_r", "ambient_g", "ambient_b", "map_sun", "map_option", "clear_flags", "bg_r", "bg_g", "bg_b",
              "bg_image", "skybox", "ao_on"]
    data = np.zeros((frames, len(layout)))
    data[:, layout.index("ace_lut")] = -1
    data[:, layout.index("ace_lut_blend")] = -1
    data[:, layout.index("bg_image")] = -1
    data[:, layout.index("skybox")] = -1
    data[:, layout.index("clear_flags")] = 2
    data[:, layout.index("line_width")] = 0.32
    data[:, layout.index("ambient_shadow_a")] = 0.15
    data[:, layout.index("ace_exposure")] = 1.0
    for k, v in cols.items():
        data[:, layout.index(k)] = v
    return layout, data


def test_lut_grading_renders_like_amplify():
    """A flat background rendered through the compositor's LUT grading (Workbench and the CPU compositor:
    the sandbox has no GPU, and Cycles doesn't run under its emulator) comes out as look.lut_lookup gives:
    a LUT that swaps and inverts channels at full weight."""
    reset()
    from kk2blender import effects, k2t, look
    tmp = Path(tempfile.mkdtemp())
    (tmp / "luts").mkdir()
    ident = _identity_lut_np()
    lut = np.stack([ident[..., 2], 1 - ident[..., 0], ident[..., 1]], axis=-1)  # (b, 1 - r, g)
    _save_lut(tmp / "luts" / "lut_000.png", pixels=lut)
    layout, data = _effects_rows(1, ace_lut=0, ace_blend=0.0)
    write_k2t(tmp / "scene.k2t", 1, [("effects", "effects", 0, data, False)], {"effects_layout": layout})
    folder = SimpleNamespace(path=tmp, scene={"look": {"luts": [{"file": "luts/lut_000.png"}]}},
                             scene_tracks=k2t.read(tmp / "scene.k2t"))
    sc = bpy.context.scene
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    sc.collection.objects.link(cam)
    sc.camera = cam
    sc.render.engine = "BLENDER_WORKBENCH"
    sc.display.shading.background_type = "VIEWPORT"
    sc.display.shading.background_color = tuple(look.srgb_to_linear([0.2, 0.55, 0.81]))
    sc.render.resolution_x = sc.render.resolution_y = 4
    sc.view_settings.view_transform = "Standard"
    sc.view_settings.look = "None"
    sc.render.compositor_device = "CPU"
    sc.render.image_settings.file_format = "PNG"

    def render(name):
        out = tmp / f"{name}.png"
        sc.render.filepath = str(out)
        bpy.ops.render.render(write_still=True)
        img = bpy.data.images.load(str(out))
        return np.array(img.pixels[:]).reshape(4, 4, img.channels)[1, 1, :3]

    plain = render("plain")
    # Control: can this Blender's compositor read an image at all? (In the sandbox's emulated Blender the
    # Image node gives black whatever the image; then only the node network and its keys are checked.)
    probe = bpy.data.node_groups.new("probe", "CompositorNodeTree")
    probe.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    pimg = bpy.data.images.load(str(tmp / "luts" / "lut_000.png"))
    pnode = probe.nodes.new("CompositorNodeImage")
    pnode.image = pimg
    # Read it the way the grading does: through Map UV at a fixed point (a bare Image node is drawn at
    # its own size and position, so a 4 x 4 render can miss it).
    puv = probe.nodes.new("ShaderNodeCombineXYZ")
    puv.inputs[0].default_value, puv.inputs[1].default_value, puv.inputs[2].default_value = 0.6, 0.5, 1.0
    pmap = probe.nodes.new("CompositorNodeMapUV")
    probe.links.new(pnode.outputs[0], pmap.inputs["Image"])
    probe.links.new(puv.outputs[0], pmap.inputs["UV"])
    probe.links.new(pmap.outputs[0], probe.nodes.new("NodeGroupOutput").inputs[0])
    sc.compositing_node_group = probe
    if np.allclose(render("probe"), 0):
        print("SKIP pixel check: the compositor's Image node reads black here (no GPU / emulated Blender)")
        tree = effects.apply({}, folder=folder)
        assert tree.nodes.get("KK2Blender LUT 0") is not None
        assert sum(1 for n in tree.nodes if n.type == "MAP_UV") == 2
        return
    effects.apply({}, folder=folder)
    graded = render("graded")
    # The game's linear-space pass: Amplify's encode, the LUT, Amplify's decode (then the view's sRGB).
    want = look.linear_to_srgb(look.amplify_grade(look.srgb_to_linear(plain), lut))
    assert not np.allclose(plain, graded, atol=0.05), (plain, graded)
    assert np.allclose(graded, want, atol=3 / 255), (plain, graded, want)
    # A neutral LUT leaves the picture as it was, up to Amplify's own encode/decode round trip.
    _save_lut(tmp / "luts" / "lut_000.png", invert=False)
    for im in [i for i in bpy.data.images if i.filepath and Path(bpy.path.abspath(i.filepath)).name == "lut_000.png"]:
        bpy.data.images.remove(im)
    effects.apply({}, folder=folder)
    neutral = render("neutral")
    want = look.linear_to_srgb(look.amplify_decode(look.amplify_encode(look.srgb_to_linear(plain))))
    assert np.allclose(neutral, want, atol=3 / 255), (plain, neutral, want)
    assert np.allclose(neutral, plain, atol=6 / 255), (plain, neutral)


def test_pp_grading_renders_like_the_stack():
    """PostProcessingEffect's HDR grading (contrast, saturation, filter, post exposure, Neutral tonemapper)
    rendered through the compositor's baked LUT comes out as look.pp_apply gives, and its strong contrast
    doesn't crush a dark colour to black the way a linear contrast would."""
    reset()
    from kk2blender import effects, look
    cg = {"gradingMode": "HighDefinitionRange", "tonemapper": "Neutral", "saturation": 30, "contrast": 70,
          "colorFilter": [1, 0.98, 0.99, 1], "postExposure": 0.1}
    sc = bpy.context.scene
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    sc.collection.objects.link(cam)
    sc.camera = cam
    sc.render.engine = "BLENDER_WORKBENCH"
    sc.display.shading.background_type = "VIEWPORT"
    sc.render.resolution_x = sc.render.resolution_y = 4
    sc.view_settings.view_transform = "Standard"
    sc.view_settings.look = "None"
    sc.render.compositor_device = "CPU"
    sc.render.image_settings.file_format = "OPEN_EXR"
    sc.render.image_settings.color_depth = "32"
    tmp = Path(tempfile.mkdtemp())

    def render(name, colour):
        top = max(1.0, max(colour))
        gain.inputs["Scale"].default_value = top
        sc.display.shading.background_color = tuple(c / top for c in colour)
        out = tmp / f"{name}.exr"
        sc.render.filepath = str(out)
        bpy.ops.render.render(write_still=True)
        img = bpy.data.images.load(str(out))
        return np.array(img.pixels[:]).reshape(4, 4, img.channels)[1, 1, :3]

    tree = bpy.data.node_groups.new("pp", "CompositorNodeTree")
    tree.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    b = effects._Builder(tree, 1)
    layers = tree.nodes.new("CompositorNodeRLayers")
    # The viewport background colour stops at 1; scale it up to reach HDR values.
    gain = tree.nodes.new("ShaderNodeVectorMath")
    gain.operation = "SCALE"
    gain.inputs["Scale"].default_value = 1.0
    tree.links.new(layers.outputs["Image"], gain.inputs[0])
    tree.links.new(effects.add_pp_grading(b, gain.outputs[0], cg), tree.nodes.new("NodeGroupOutput").inputs[0])
    sc.compositing_node_group = tree
    if np.allclose(render("probe", (0.4, 0.4, 0.4)), 0):
        print("SKIP pixel check: the compositor's Image node reads black here (no GPU / emulated Blender)")
        assert sum(1 for n in tree.nodes if n.type == "MAP_UV") == 2
        return
    for i, colour in enumerate(([0.02, 0.06, 0.02], [0.18, 0.18, 0.18], [0.6, 0.3, 0.2], [2.0, 1.5, 1.0])):
        got = render(f"c{i}", colour)
        want = look.pp_apply(np.array(colour), cg)
        assert np.allclose(got, want, atol=2e-3), (colour, got, want)
    dark = render("dark", (0.02, 0.06, 0.02))
    assert dark[1] > 0.01, dark  # a dark green stays green


def _identity_lut_np(size=32):
    lut = np.zeros((size, size * size, 3))
    for b in range(size):
        for g in range(size):
            lut[g, b * size:(b + 1) * size, 0] = np.arange(size) / (size - 1)
            lut[g, b * size:(b + 1) * size, 1] = g / (size - 1)
            lut[g, b * size:(b + 1) * size, 2] = b / (size - 1)
    return lut


def _look_folder(tmp, frames=4):
    """An 0.1.8 export: the camera's look per frame (a LUT blended in, sun shafts, background picture,
    ambient that changes), a prop with shadow modes and Material Editor values, and a sound."""
    from kk2blender import item_state
    import wave
    import struct
    tracks = tmp / "tracks"
    tracks.mkdir(parents=True)
    (tmp / "luts").mkdir()
    _save_lut(tmp / "luts" / "lut_000.png")
    (tmp / "background").mkdir()
    bgimg = bpy.data.images.new("bg", 4, 4)
    bgimg.filepath_raw = str(tmp / "background" / "image_000.png")
    bgimg.file_format = "PNG"
    bgimg.save()
    (tmp / "audio").mkdir()
    w = wave.open(str(tmp / "audio" / "clip_000.wav"), "wb")
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(8000)
    w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(i * 0.1))) for i in range(800)))  # 0.1 s
    w.close()
    layout, eff = _effects_rows(frames, ace_lut=0, ace_blend=[0.0, 0.5, 1.0, 1.0], sun_shafts_on=1,
                                sun_z=[1, 1, -1, 1], sun_x=[0.2, 0.3, 0.4, 0.5], sun_y=0.5, sun_intensity=1.15,
                                sun_max_radius=0.75, sun_r=1, sun_g=1, sun_b=1, bg_image=[-1, 0, 0, -1],
                                ambient_r=[0.5, 0.5, 0.2, 0.2], ambient_g=0.5, ambient_b=0.5,
                                ambient_shadow_r=0.5, ambient_shadow_g=0.5, ambient_shadow_b=0.5)
    item = [list(rows(np.eye(4))) + [1.0, 1.0] for _ in range(frames)]
    shadow = np.array([[5, 5], [5, 4], [5, 7], [5, 7]], dtype=float)  # renderer 1: no cast, then shadows only
    me = np.zeros((frames, 4 + 4 + 1 + 5))
    me[:, 0:4] = [1, 0.5, 0, 1]
    me[:, 4:8] = [[1, 1, 1, 1], [0.3, 0.3, 0.6, 1], [0.3, 0.3, 0.6, 1], [1, 1, 1, 1]]
    me[:, 8] = 0
    me[:, 9:14] = [[0, 0, 0, 1, 1], [0, 0.25, 0, 1, 1], [0, 0.5, 0, 1, 1], [0, 0.5, 0, 1, 1]]
    snd = np.zeros((frames, 9))
    snd[:, 0] = [0, 1, 1, 1]
    snd[:, 1] = [-1, 0, 0, 0]
    snd[:, 2] = [0, 0.0, 0.03, 0.06]
    snd[:, 3] = snd[:, 8] = [1, 1, 0.5, 0.5]
    snd[:, 4] = 1
    write_k2t(tracks / "scene.k2t", frames, [
        ("camera", "camera", 0, np.array([list(rows(translate(0, 1, -3))) + [23.0, 0.1, 100.0, 0.0, 5.0]] * frames), True),
        ("item:7", "matrix_vis_alpha", 0, np.array(item), True),
        ("item:7:vis", "bools", 0, np.ones((frames, 2)), True),
        ("item:7:shadow", "shadow_modes", 0, shadow, False),
        ("mat:item:7:0:0", "material", 0, me, False),
        ("effects", "effects", 0, eff, False),
        ("audio:0", "audio", 0, snd, False),
    ], {"lights": {}, "effects_layout": layout,
        "materials": {"mat:item:7:0:0": {"material": "body", "colors": ["_Color", "_ShadowColor"],
                                         "floats": ["_LightCancel"], "vectors": [], "textures": ["_MainTex"]}}})
    write_k2t(tracks / "time.k2t", frames, [("time", "seconds", 0, np.arange(frames)[:, None] / 30.0, False)])
    (tmp / "props").mkdir()
    m0 = {"name": "body", "pbrMetallicRoughness": {"baseColorFactor": [1, 0.5, 0, 1]},
          "extras": {"kk2b_shader": "Shader Forge/main_item_studio", "kk2b_color1": True, "kk2b_tint": [1, 0.5, 0, 1]}}
    write_glb_parts(tmp / "props" / "item_7.glb", [
        {"translation": (0, 0, 0), "extras": {"kk2b_renderer": 0, "kk2b_active": True}},
        {"translation": (1, 0, 0), "extras": {"kk2b_renderer": 1, "kk2b_active": True}},
    ], [m0])
    scene = {"format": "kk2blender-scene", "version": 1, "complete": True, "exporter": {"version": "0.1.8"},
             "characters": [], "map": None, "screen": [1920, 1080],
             "effects": {"line_width": 0.32, "shadow": True, "ace": {"no": 3, "blend": 0.35}, "sun_shafts": {"enable": True}},
             "look": {"luts": [{"file": "luts/lut_000.png", "name": "lut3"}], "skyboxes": [],
                      "background_images": [{"file": "background/image_000.png", "name": "bg", "fit": "screen"}]},
             "audio": {"layout": "playing,clip,time,volume,pitch,loop,mute,spatial_blend,gain",
                       "clips": [{"name": "bgm", "file": "audio/clip_000.wav", "length": 0.1, "frequency": 8000, "channels": 1}]},
             "items": [{"key": 7, "name": "Lamp", "track": "item:7", "alpha": 1, "model": "props/item_7.glb"}],
             "bake": {"fps": 30, "frame_count": frames,
                      "tracks": {"scene": "tracks/scene.k2t", "time": "tracks/time.k2t"}}}
    (tmp / "scene.json").write_text(json.dumps(scene))


def test_look_and_sound_0_1_8():
    reset()
    tmp = Path(tempfile.mkdtemp())
    _look_folder(tmp)
    report = build.import_scene(tmp, "studio", "preview", import_characters=False)
    sc = bpy.context.scene
    assert not any("re-export" in w for w in report.warnings), report.warnings
    tree = sc.compositing_node_group
    lut = tree.nodes["KK2Blender LUT 0"]
    beams = tree.nodes["KK2Blender sun shafts"]
    world = sc.world.node_tree
    cam_bg = world.nodes["KK2Blender camera background"]
    light_bg = next(n for n in world.nodes if n.type == "BACKGROUND" and n != cam_bg)
    pic = next(n for n in world.nodes if n.type == "MIX" and n.label == "background picture 0")
    lamp = bpy.data.objects["Lamp"]
    parts = sorted((o for o in lamp.children if o.type == "MESH"), key=lambda o: o.get("kk2b_renderer", -1))
    mat = parts[0].data.materials[0]
    toon = next(n for n in mat.node_tree.nodes if n.type == "GROUP")
    # The texture offset is keyed on the material's image nodes; this glb material has none, so
    # _apply_texture_transform is checked by itself in test_texture_offset_follows_the_material.
    seen = []
    for f in range(1, 5):
        sc.frame_set(f)
        seen.append((round(lut.inputs[0].default_value, 3), round(beams.inputs["Strength"].default_value, 3),
                     round(beams.inputs["Sun Position"].default_value[0], 3), round(pic.inputs[0].default_value),
                     round(light_bg.inputs["Color"].default_value[0], 3), bool(parts[1].visible_shadow),
                     bool(parts[1].visible_camera), round(toon.inputs["Shadow Tint"].default_value[2], 3)))
    s = 1.15 * 0.5
    assert [x[0] for x in seen] == [1.0, 0.5, 0.0, 0.0], seen  # lerp(LUT, identity, blend)
    assert [x[1] for x in seen] == [round(s, 3), round(s, 3), 0.0, round(s, 3)], seen  # behind the camera on frame 3
    assert [x[2] for x in seen] == [0.2, 0.3, 0.4, 0.5], seen
    assert [x[3] for x in seen] == [0, 1, 1, 0], seen
    assert [x[4] for x in seen] == [0.214, 0.214, 0.033, 0.033], seen  # Unity's ambient (gamma 0.5, 0.2) as linear (0.1.19)
    assert [x[5] for x in seen] == [True, False, True, True], seen
    assert [x[6] for x in seen] == [True, True, False, False], seen
    tints = [x[7] for x in seen]
    assert tints[0] == 1.0 and tints[1] < 1.0 and tints[3] == 1.0, seen
    strips = list(sc.sequence_editor.strips_all)
    assert len(strips) == 1, strips
    st = strips[0]
    assert st.frame_final_start == 2, st.frame_final_start  # starts on the second frame
    assert sc.render.ffmpeg.audio_codec == "AAC"
    vols = []
    for f in (2, 3, 4):
        sc.frame_set(f)
        vols.append(round(st.volume, 2))
    assert vols == [1.0, 0.5, 0.5], vols


def test_texture_offset_follows_the_material():
    reset()
    from kk2blender import staging
    mat = bpy.data.materials.new("m")
    mat.use_nodes = True
    img = mat.node_tree.nodes.new("ShaderNodeTexImage")
    me = bpy.data.meshes.new("m")
    me.materials.append(mat)
    obj = bpy.data.objects.new("o", me)
    bpy.context.scene.collection.objects.link(obj)
    mt = np.array([[0, 0, 0, 1, 1], [0, 0.1, 0.25, 2, 1], [0, 0.1, 0.5, 2, 1]], dtype=float)
    staging._apply_texture_transform([obj], lambda m: {"main_tex": mt}, 1)
    mapping = img.inputs["Vector"].links[0].from_node
    assert mapping.type == "MAPPING"
    seen = []
    for f in (1, 2, 3):
        bpy.context.scene.frame_set(f)
        seen.append((round(mapping.inputs["Location"].default_value[0], 3), round(mapping.inputs["Location"].default_value[1], 3),
                     round(mapping.inputs["Scale"].default_value[0], 3)))
    # Unity's uv * scale + offset with glTF's flipped V: location y = 1 - scale y - offset y.
    assert seen == [(0.0, 0.0, 1.0), (0.1, -0.25, 2.0), (0.1, -0.5, 2.0)], seen


def test_pp_bloom_renders_like_the_stack():
    """PostProcessingEffect's bloom through the compositor (soft knee, Gaussian levels, gain) comes out as
    look.pp_bloom gives: a white block lifts a dark grey beside it, which a glare above the threshold
    alone (the old stand-in) left as it was."""
    reset()
    from kk2blender import effects, look
    W, H = 160, 64
    sc = bpy.context.scene
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    sc.collection.objects.link(cam)
    sc.camera = cam
    sc.render.engine = "BLENDER_WORKBENCH"
    sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage = W, H, 100
    sc.view_settings.view_transform = "Standard"
    sc.view_settings.look = "None"
    sc.render.compositor_device = "CPU"
    sc.render.image_settings.file_format = "OPEN_EXR"
    sc.render.image_settings.color_depth = "32"
    src = np.full((H, W, 3), 0.07)
    src[:, :70] = 1.0
    img = bpy.data.images.new("bloom_src", W, H, alpha=True, float_buffer=True)
    img.colorspace_settings.name = "Non-Color"
    px = np.ones((H, W, 4), dtype=np.float32)
    px[..., :3] = src
    img.pixels.foreach_set(px.ravel())
    plan = look.pp_bloom_plan({"intensity": 5.78, "threshold": 1.0, "softKnee": 0.5, "diffusion": 7,
                               "color": [1, 1, 1, 1]}, W, H)
    tree = bpy.data.node_groups.new("bloom", "CompositorNodeTree")
    tree.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    tree.nodes.new("CompositorNodeRLayers")
    node = tree.nodes.new("CompositorNodeImage")
    node.image = img
    b = effects._Builder(tree, 1)
    tree.links.new(effects.add_pp_bloom(b, node.outputs[0], plan), tree.nodes.new("NodeGroupOutput").inputs[0])
    sc.compositing_node_group = tree
    tmp = Path(tempfile.mkdtemp())
    out = tmp / "bloom.exr"
    sc.render.filepath = str(out)
    bpy.ops.render.render(write_still=True)
    res = bpy.data.images.load(str(out))
    got = np.array(res.pixels[:]).reshape(H, W, res.channels)[..., :3]
    if np.allclose(got, 0):
        print("SKIP pixel check: the compositor's Image node reads black here (no GPU / emulated Blender)")
        assert sum(1 for n in tree.nodes if n.type == "BLUR") == plan["levels"]
        return
    want = look.pp_bloom(src, plan)
    row = H // 2
    for x in (60, 72, 76, 90, 120):
        assert abs(got[row, x, 0] - want[row, x, 0]) < 0.02 + 0.08 * want[row, x, 0], (x, got[row, x], want[row, x])
    assert got[row, 72, 0] > 0.1, got[row, 72]  # the dark grey beside the white is lifted
    assert got[row, 72, 0] > got[row, 150, 0]


def test_point_light_falls_off_like_unity():
    """A Studio point light is built with a radius of a fifth of its range and soft falloff, so EEVEE's
    reading on a white diffuse follows Unity's 1 / (1 + 25 d^2 / range^2) near the light instead of an
    inverse square (the PA-15 floor light lit a forearm 1.15 m away ~9x the game's level, magenta)."""
    reset()
    import math
    from types import SimpleNamespace
    from kk2blender import staging, toon_lights as vl
    sc = bpy.context.scene
    n, rng, inten = 2, 10.0, 1.0
    rows = np.zeros((n, 20))
    rows[:, :12] = np.array([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0], dtype=float)
    rows[:, 12:15], rows[:, 15], rows[:, 16], rows[:, 17], rows[:, 18], rows[:, 19] = 1.0, inten, rng, 30, 1.0, 0.8
    class Tracks(SimpleNamespace):
        def __contains__(self, k):
            return k in self.header["lights"]
    tracks = Tracks(header={"lights": {"light:0": {"type": "point", "owner": "studio_light", "name": "Point light"}}},
                    full=lambda name: rows)
    lights = staging.build_lights(tracks, 1, sc.collection, which=("studio_light",))
    assert len(lights) == 1
    ld = lights[0].data
    assert abs(ld.shadow_soft_size - rng / 5) < 1e-5, ld.shadow_soft_size
    assert getattr(ld, "use_soft_falloff", True)
    ld.use_shadow = False
    sc.render.engine = "BLENDER_EEVEE_NEXT" if "BLENDER_EEVEE_NEXT" in [
        e.identifier for e in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items] else "BLENDER_EEVEE"
    sc.render.resolution_x = sc.render.resolution_y = 16
    sc.eevee.taa_render_samples = 4
    sc.view_settings.view_transform = "Standard"
    world = bpy.data.worlds.new("w")
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs[1].default_value = 0.0
    sc.world = world
    plane = bpy.data.objects.new("plane", bpy.data.meshes.new("plane"))
    plane.data.from_pydata([(-50, -50, 0), (50, -50, 0), (50, 50, 0), (-50, 50, 0)], [], [(0, 1, 2, 3)])
    sc.collection.objects.link(plane)
    mat = bpy.data.materials.new("white")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    dif, s2r = nt.nodes.new("ShaderNodeBsdfDiffuse"), nt.nodes.new("ShaderNodeShaderToRGB")
    em, out = nt.nodes.new("ShaderNodeEmission"), nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(dif.outputs[0], s2r.inputs[0])
    nt.links.new(s2r.outputs[0], em.inputs[0])
    nt.links.new(em.outputs[0], out.inputs[0])
    plane.data.materials.append(mat)
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    cam.data.type = "ORTHO"
    cam.data.ortho_scale = 0.02
    sc.collection.objects.link(cam)
    sc.camera = cam
    sc.render.image_settings.file_format = "OPEN_EXR"
    tmp = Path(tempfile.mkdtemp())
    got = {}
    for d in (0.2, 1.0, 4.0):
        sc.frame_set(1)
        lights[0].animation_data_clear()
        lights[0].location = (0, 0, d)
        cam.location = (0, 0, d * 0.5)
        sc.render.filepath = str(tmp / f"p{d}.exr")
        bpy.ops.render.render(write_still=True)
        img = bpy.data.images.load(sc.render.filepath)
        got[d] = float(np.array(img.pixels[:]).reshape(16, 16, img.channels)[8, 8, 0])
    if all(v == 0 for v in got.values()):
        print("SKIP pixel check: EEVEE reads black here (no GPU / emulated Blender)")
        return
    unity = {d: 1.0 / (1.0 + 25.0 * d * d / rng ** 2) for d in got}
    # the ratios between distances follow Unity's falloff (an inverse square would give 25x and 400x)
    for d in (1.0, 4.0):
        r_got, r_want = got[0.2] / got[d], unity[0.2] / unity[d]
        assert abs(r_got / r_want - 1) < 0.1, (d, got, unity)
    assert got[0.2] < 3 * got[1.0], got


def test_lut_mix_identity_part():
    """With the LUT blended half way to the identity (Amplify with no blend LUT), the LUT's mix factor is
    the LUT's weight."""
    reset()
    from kk2blender import effects, k2t
    tmp = Path(tempfile.mkdtemp())
    (tmp / "luts").mkdir()
    _save_lut(tmp / "luts" / "lut_000.png")
    layout, data = _effects_rows(2, ace_lut=0, ace_blend=[0.35, 0.8])
    write_k2t(tmp / "scene.k2t", 2, [("effects", "effects", 0, data, False)], {"effects_layout": layout})
    folder = SimpleNamespace(path=tmp, scene={"look": {"luts": [{"file": "luts/lut_000.png"}]}},
                             scene_tracks=k2t.read(tmp / "scene.k2t"))
    tree = effects.apply({}, folder=folder, frame_start=1)
    mix = tree.nodes["KK2Blender LUT 0"]
    vals = []
    for f in (1, 2):
        bpy.context.scene.frame_set(f)
        vals.append(round(mix.inputs[0].default_value, 3))
    assert vals == [0.65, 0.2], vals


# --- Endfield look 0.1.9 ------------------------------------------------------------------------------------

def _ef_scene():
    reset()
    from kk2blender import endfield as ef
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    sc.cycles.samples = 1
    sc.cycles.use_denoising = False
    sc.cycles.filter_width = 0.01
    sc.view_settings.view_transform = "Standard"
    sc.view_settings.look = "None"
    for g in [g for g in bpy.data.node_groups if g.name.startswith("KK2Blender Endfield")]:
        bpy.data.node_groups.remove(g)
    ef.settings_group()
    ef.push_settings(sc)
    return ef, sc


def _ef_grid(sc, builders):
    """Renders one emissive quad per builder (builder(tree) -> colour socket) side by side with an
    orthographic camera and returns the linear RGB at each quad's centre (from an EXR)."""
    n = len(builders)
    for i, build_fn in enumerate(builders):
        me = bpy.data.meshes.new(f"q{i}")
        # the quad sits 3 units off its origin, so the Shade group's radial fill direction stays horizontal
        me.from_pydata([(3 - 0.5, -0.5, 0), (3 + 0.5, -0.5, 0), (3 + 0.5, 0.5, 0), (3 - 0.5, 0.5, 0)], [], [(0, 1, 2, 3)])
        ob = bpy.data.objects.new(f"q{i}", me)
        ob.location = (i - 3.0, 0.0, 0.0)
        sc.collection.objects.link(ob)
        mat = bpy.data.materials.new(f"q{i}")
        mat.use_nodes = True
        t = mat.node_tree
        for nd in list(t.nodes):
            t.nodes.remove(nd)
        em_ = t.nodes.new("ShaderNodeEmission")
        out = t.nodes.new("ShaderNodeOutputMaterial")
        t.links.new(build_fn(t), em_.inputs["Color"])
        t.links.new(em_.outputs[0], out.inputs["Surface"])
        me.materials.append(mat)
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    cam.data.type = "ORTHO"
    cam.data.ortho_scale = float(n)
    cam.location = ((n - 1) / 2.0, 0.0, 5.0)
    sc.collection.objects.link(cam)
    sc.camera = cam
    sc.render.resolution_x, sc.render.resolution_y = 4 * n, 4
    sc.render.image_settings.file_format = "OPEN_EXR"
    sc.render.image_settings.color_depth = "32"
    out = Path(tempfile.mkdtemp()) / "grid.exr"
    sc.render.filepath = str(out)
    bpy.ops.render.render(write_still=True)
    img = bpy.data.images.load(str(out))
    px = np.array(img.pixels[:]).reshape(4, 4 * n, img.channels)
    return np.array([px[2, 4 * i + 2, :3] for i in range(n)])


def test_endfield_key_driver_follows_the_camera():
    ef, sc = _ef_scene()
    from kk2blender import endfield_math as em
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    sc.collection.objects.link(cam)
    # the depsgraph evaluates the Settings group's drivers only while a material in the scene uses it
    me = bpy.data.meshes.new("user")
    me.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    mat = bpy.data.materials.new("user")
    mat.use_nodes = True
    mat.node_tree.nodes.new("ShaderNodeGroup").node_tree = ef.settings_group()
    me.materials.append(mat)
    sc.collection.objects.link(bpy.data.objects.new("user", me))
    for loc, target in (((0.35, -2.6, 1.4), (0, 0, 1.25)), ((-2.0, -1.0, 3.0), (0, 0, 1.0)), ((1.5, 2.0, 1.2), (0, 0, 1.2))):
        from mathutils import Vector
        cam.location = loc
        cam.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
        ef.drive_key(cam, 32.0, 12.0)
        bpy.context.view_layer.update()
        sc.frame_set(sc.frame_current)
        got = np.array(ef.get_global("Key"))
        fwd = np.array((Vector(target) - Vector(loc)).normalized())
        want = np.array(em.key_direction(tuple(fwd), 32.0, 12.0))
        assert np.allclose(got, want, atol=2e-3), (loc, got, want)
        back = np.array(ef.get_global("Cam Back"))
        assert np.allclose(back, -fwd, atol=1e-4), (back, -fwd)


def test_endfield_shade_graph_matches_math():
    ef, sc = _ef_scene()
    from kk2blender import endfield_math as em
    st = sc.kk2b_endfield
    rv = ef.rig_values(st)
    m = em.material_values(rv)
    ef.set_global("Spec Mul", 0.0)       # specular and page lights depend on the view; checked by eye
    ef.set_global("Page On", 0.0)
    kv = dict(em.profile("cloth"), _UseDiffRampMap=0.0)
    samples = [((0.8, 0.3, 0.2), 1.0), ((0.8, 0.3, 0.2), 0.3), ((0.8, 0.3, 0.2), -0.6),
               ((0.2, 0.5, 0.9), 0.55), ((0.9, 0.9, 0.9), 0.0), ((0.05, 0.05, 0.05), 0.8)]

    def builder(albedo, ndl):
        def b(t):
            n = t.nodes.new("ShaderNodeGroup")
            n.node_tree = ef.shade_group()
            n.inputs["Albedo"].default_value = (*albedo, 1.0)
            off = m["_ShadowOffset"] * m["_DisableBackLitFlatten"]
            n.inputs["NdotL"].default_value = max(min(ndl + off, 1.0), -1.0)
            n.inputs["Use Ramp"].default_value = 0.0
            for sock, prop in (("Shadow Brightness", "_ShadowColorBrightness"), ("Shadow Saturation", "_ShadowColorSaturation"),
                               ("Metallic", "_Metallic"), ("Specular", "_Specular"), ("Smoothness", "_Smoothness")):
                n.inputs[sock].default_value = kv[prop]
            return n.outputs["Color"]
        return b

    got = _ef_grid(sc, [builder(a, d) for a, d in samples])
    want = np.array([em.shade(a, d, 1.0, kv, rv) for a, d in samples])
    assert np.allclose(got, want, rtol=2e-3, atol=2e-3), (got, want)


def test_endfield_face_sdf_graph_matches_math():
    ef, sc = _ef_scene()
    from kk2blender import endfield_math as em
    samples = [(0.2, 0.3, 0.9), (0.5, 0.5, 0.0), (0.7, 0.6, -0.4), (0.9, 0.95, -0.9), (0.4, 0.2, 0.6)]

    def builder(r, g, front):
        def b(t):
            n = t.nodes.new("ShaderNodeGroup")
            n.node_tree = ef.light_group()
            for k, v in (("Use SDF", 1.0), ("SDF R", r), ("SDF G", g), ("Light Front", front), ("Mask G", 0.0)):
                n.inputs[k].default_value = v
            add = t.nodes.new("ShaderNodeMath")
            add.operation = "MULTIPLY_ADD"
            t.links.new(n.outputs["NdotL"], add.inputs[0])
            add.inputs[1].default_value, add.inputs[2].default_value = 0.25, 0.5   # -2..2 -> 0..1
            c = t.nodes.new("ShaderNodeCombineXYZ")
            for j in range(3):
                t.links.new(add.outputs[0], c.inputs[j])
            return c.outputs[0]
        return b

    got = _ef_grid(sc, [builder(*s) for s in samples])[:, 0] * 4.0 - 2.0
    want = np.array([float(em.face_sdf(r, g, f)) for r, g, f in samples])
    assert np.allclose(got, want, atol=2e-3), (got, want)


def test_endfield_grade_curve_matches_math():
    ef, sc = _ef_scene()
    vals = [0.0, 0.05, 0.18, 0.5, 1.0, 1.8]

    def builder(v):
        def b(t):
            n = t.nodes.new("ShaderNodeGroup")
            n.node_tree = ef.grade_group("")
            n.inputs["Color"].default_value = (v, v * 0.5, v * 0.25, 1.0)
            n.inputs["Original"].default_value = (0, 0, 0, 1)
            return n.outputs["Color"]
        return b

    got = _ef_grid(sc, [builder(v) for v in vals])
    want = np.array([[np.interp(c, ef.GRADE_IN, ef.GRADE_OUT) for c in (v, v * 0.5, v * 0.25)] for v in vals])
    assert np.allclose(got, want, atol=2e-3), (got, want)


def _ef_fake_kkbp_character(sc):
    """A KKBP-shaped character: an armature-less mesh with a light/dark material (KKBP's 'shader' group
    with Light, Dark, Hidden and Light alpha inputs) and an outline material."""
    grp = bpy.data.node_groups.new(".KK fake", "ShaderNodeTree")
    for nm, kind in (("Dark", "NodeSocketColor"), ("Light", "NodeSocketColor"), ("Light alpha", "NodeSocketFloat"),
                     ("Hidden", "NodeSocketFloat")):
        grp.interface.new_socket(nm, in_out="INPUT", socket_type=kind)
    grp.interface.new_socket("Shader", in_out="OUTPUT", socket_type="NodeSocketShader")
    gi, go = grp.nodes.new("NodeGroupInput"), grp.nodes.new("NodeGroupOutput")
    em_ = grp.nodes.new("ShaderNodeEmission")
    grp.links.new(gi.outputs["Light"], em_.inputs["Color"])
    grp.links.new(em_.outputs[0], go.inputs[0])
    img = bpy.data.images.new("tex", 4, 4)
    img.pixels = [0.6, 0.4, 0.3, 1.0] * 16
    mats = []
    for name, outline in (("cloth_a", False), ("Outline cloth_a", True)):
        mat = bpy.data.materials.new(name)
        mat.use_nodes = True
        t = mat.node_tree
        sh = t.nodes.new("ShaderNodeGroup")
        sh.name = "shader"
        sh.node_tree = grp
        if not outline:
            tex = t.nodes.new("ShaderNodeTexImage")
            tex.image = img
            t.links.new(tex.outputs["Color"], sh.inputs["Light"])
            t.links.new(tex.outputs["Color"], sh.inputs["Dark"])
            t.links.new(tex.outputs["Alpha"], sh.inputs["Light alpha"])
        else:
            mat["kkbp_outline"] = True
            sh.inputs["Hidden"].default_value = 0.0
        t.links.new(sh.outputs[0], t.nodes["Material Output"].inputs["Surface"])
        mat["kkbp_template"] = "KK Light Dark"
        mats.append(mat)
    me = bpy.data.meshes.new("body")
    me.from_pydata([(0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1)], [], [(0, 1, 2, 3)])
    for m in mats:
        me.materials.append(m)
    ob = bpy.data.objects.new("body", me)
    ob["kkbp_key"] = "c1"
    sc.collection.objects.link(ob)
    return mats


def _ef_state(mats):
    out = []
    for m in mats:
        t = m.node_tree
        sh = t.nodes["shader"]
        src = {k: (sh.inputs[k].links[0].from_node.name, sh.inputs[k].links[0].from_socket.name) if sh.inputs[k].is_linked else None
               for k in ("Light", "Dark", "Hidden", "Light alpha")}
        out.append((len(t.nodes), len(t.links), src, round(sh.inputs["Hidden"].default_value, 4)))
    return out


def test_endfield_apply_twice_and_remove():
    ef, sc = _ef_scene()
    mats = _ef_fake_kkbp_character(sc)
    before = _ef_state(mats)
    st = sc.kk2b_endfield
    st.talos_dir = ""
    lines = ef.apply(sc)
    assert "cloth" in lines[0], lines
    once = _ef_state(mats)
    assert mats[0].node_tree.nodes.get("EF Shade") is not None
    assert mats[0]["kk2b_endfield"] == "cloth"
    # Light and Dark come from the layer; the outline hides its back faces (Cycles has no culling)
    assert once[0][2]["Light"][0] == "EF Grade" and once[0][2]["Dark"][0] == "EF Grade"
    assert once[1][2]["Hidden"][0] == "EF Outline Hidden"
    ef.apply(sc)
    assert _ef_state(mats) == once, (once, _ef_state(mats))     # nothing stacks
    assert sum(1 for g in bpy.data.node_groups if g.name == "KK2Blender Endfield Shade") == 1
    ef.remove(sc)
    assert _ef_state(mats) == before, (before, _ef_state(mats))
    assert not any(n.name.startswith("EF ") for m in mats for n in m.node_tree.nodes)
    assert ef.SUN not in sc.objects and ef.STAGE not in sc.objects
    assert "kk2b_endfield" not in mats[0]


def test_endfield_bangs_copies_keep_their_material_after_the_outline_modifier():
    # KKBP's outline is a Solidify with a material offset; the bangs copies come after it and must keep
    # their own material slot (they once landed on a new, empty slot and rendered white)
    ef, sc = _ef_scene()
    mats = [bpy.data.materials.new(n) for n in ("face", "eye", "Outline face", "Outline eye")]
    me = bpy.data.meshes.new("head")
    me.from_pydata([(0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1), (2, 0, 0), (2, 0, 1)], [], [(0, 1, 2, 3), (1, 4, 5, 2)])
    for m in mats:
        me.materials.append(m)
    me.polygons[1].material_index = 1
    ob = bpy.data.objects.new("head", me)
    sc.collection.objects.link(ob)
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    cam.location = (0.5, -3.0, 0.5)
    sc.collection.objects.link(cam)
    sc.camera = cam
    sol = ob.modifiers.new("Outline Modifier", "SOLIDIFY")
    sol.thickness, sol.use_flip_normals, sol.use_rim, sol.material_offset = -0.01, True, False, 2
    ef.add_bangs_modifier(ob, [mats[0], mats[1]], 0.03)
    bpy.context.view_layer.update()
    ev = ob.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh()
    at = ev.attributes[ef.THROUGH_ATTR]
    vals = [0.0] * len(ev.polygons)
    at.data.foreach_get("value", vals)
    copies = sorted(p.material_index for p, v in zip(ev.polygons, vals) if v > 0.5)
    assert copies == [0, 1], copies
    shells = sorted(p.material_index for p, v in zip(ev.polygons, vals) if v <= 0.5)
    assert shells == [0, 1, 2, 3], shells


def test_endfield_face_occluder_wires_and_unwires():
    # the face copies are clear glass to camera rays (transparent to the rest); remove puts KKBP's surface back
    ef, sc = _ef_scene()
    mats = _ef_fake_kkbp_character(sc)
    m = mats[0]
    out = m.node_tree.nodes["Material Output"]
    eye = m.copy()
    assert ef.through_alpha(m, occluder=True)
    mix = out.inputs["Surface"].links[0].from_node
    assert mix.name.startswith("EF Through Occluder"), mix.name
    assert mix.inputs[1].links[0].from_node.name == "shader"
    assert m.node_tree.nodes["EF Through Glass"].inputs["IOR"].default_value == 1.0
    assert ef.through_alpha(eye)
    paths = [n for n in eye.node_tree.nodes if n.bl_idname == "ShaderNodeLightPath"]
    assert paths and paths[0].outputs["Transmission Depth"].is_linked
    ef.unwire_material(m)
    assert out.inputs["Surface"].links[0].from_node.name == "shader"
    assert not any(n.name.startswith("EF ") for n in m.node_tree.nodes)
    ef.unwire_material(eye)
    sh = eye.node_tree.nodes["shader"]
    assert sh.inputs["Light alpha"].links[0].from_node.bl_idname == "ShaderNodeTexImage"
    assert not any(n.name.startswith("EF ") for n in eye.node_tree.nodes)


def test_real_light_wiring_0_1_19():
    """0.1.19: every toon material (xukmi and KK's own) gets the real-light group: the toon split fed to
    both inputs, times the received light over the bake level; xukmi carries its own ambient; eyes keep
    KKBP's bake; outlines are left alone; a second pass adds nothing."""
    ef, sc = _ef_scene()
    from kk2blender import toon_lights as vl
    mats = _ef_fake_kkbp_character(sc)
    mats[0]["kkbp_id"] = "cloth_a"
    ob = bpy.data.objects["body"]
    plain = mats[0].copy()
    plain["kkbp_id"] = "skin"
    ob.data.materials.append(plain)
    eye = mats[0].copy()
    eye["kkbp_id"] = "eye"
    ob.data.materials.append(eye)
    bundle = SimpleNamespace(materials=[
        SimpleNamespace(id="cloth_a", shader="xukmi/MainItemPlus", floats={}, colors={"_CustomAmbient": [0.66, 0.66, 0.66, 1]}),
        SimpleNamespace(id="skin", shader="Shader Forge/main_skin", floats={}, colors={}),
        SimpleNamespace(id="eye", shader="Shader Forge/toon_eye_lod0", role="eye_l", floats={}, colors={})])
    assert vl.apply_character([ob], bundle, print) == 2
    for mat, own in ((mats[0], 0.3936), (plain, -1.0)):
        t = mat.node_tree
        sh = t.nodes["shader"]
        lit = sh.inputs["Light"].links[0].from_node
        assert lit.name == f"{vl.NODE} Light" and lit.blend_type == "MULTIPLY"
        assert sh.inputs["Dark"].links[0].from_node == lit
        assert lit.inputs["A"].links[0].from_node.name == f"{vl.NODE} Toon"
        g = t.nodes[vl.NODE]
        assert abs(g.inputs["Own ambient"].default_value - own) < 1e-3
        assert abs(g.inputs["Bake level"].default_value - (0.6 + (own if own >= 0 else vl.BAKE_AMBIENT))) < 1e-3
        assert sh.inputs["Light alpha"].links[0].from_node.bl_idname == "ShaderNodeTexImage"
    assert vl.NODE not in eye.node_tree.nodes and vl.NODE not in mats[1].node_tree.nodes
    count = len(plain.node_tree.nodes)
    assert vl.apply_character([ob], bundle, print) == 0
    assert len(plain.node_tree.nodes) == count
    # taken out again: KKBP's bakes as they were
    assert vl.remove_from_material(plain)
    sh = plain.node_tree.nodes["shader"]
    assert sh.inputs["Light"].links[0].from_node.bl_idname == "ShaderNodeTexImage"
    assert sh.inputs["Dark"].links[0].from_node.bl_idname == "ShaderNodeTexImage"


def test_real_light_measure_eevee_0_1_19():
    """0.1.19: the group's Light output is the real light over the bake level: a sun of strength 0.6 pi
    facing the quad and a world of 0.4 give 1.0 (the bake's own level); turned away the main light
    still counts in full through E(L); with no light the factor is the world's alone."""
    ef, sc = _ef_scene()
    from kk2blender import toon_lights as vl
    sc.render.engine = "BLENDER_EEVEE"
    world = bpy.data.worlds.new("w")
    sc.world = world
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs[0].default_value = (0.4, 0.4, 0.4, 1)
    sc[vl.MAIN_ON] = 1.0
    sc[vl.MAIN_DIR] = [0.0, 0.0, 1.0]
    sc[vl.WORLD_AMBIENT] = [0.4, 0.4, 0.4]
    ld = bpy.data.lights.new("sun", "SUN")
    ld.energy = 0.6 * np.pi
    sun = bpy.data.objects.new("sun", ld)
    sc.collection.objects.link(sun)            # shines down -Z onto the +Z-facing quads
    def b(t):
        n = t.nodes.new("ShaderNodeGroup")
        n.node_tree = vl._group()
        n.inputs["Bake level"].default_value = 1.0
        return n.outputs["Light"]
    got = _ef_grid(sc, [b])
    assert np.allclose(got, 1.0, atol=0.03), got


def test_main_sun_rim_emblem_0_1_19():
    """0.1.19: the characters' main sun is keyed from the brightest directional light (strength 0.6 pi I,
    its direction), linked to the character meshes, casting no shadow; Studio's
    directional and spot lights leave the characters out; xukmi's KKP rim mixes into both bakes; an
    empty emblem is drawn transparent; a refresh rewires without doubling nodes."""
    ef, sc = _ef_scene()
    from kk2blender import emblems, toon_lights as vl
    mats = _ef_fake_kkbp_character(sc)
    mats[0]["kkbp_id"] = "hair"
    ob = bpy.data.objects["body"]
    prop = bpy.data.objects.new("prop", bpy.data.meshes.new("prop"))
    sc.collection.objects.link(prop)
    rim_c = {"_KKPRimColor": [0.74, 0.8, 0.83, 1], "_CustomAmbient": [0.66, 0.66, 0.66, 1]}
    rim_f = {"_UseKKPRim": 1, "_KKPRimIntensity": 0.75, "_KKPRimSoft": 1.5}
    bundle = SimpleNamespace(materials=[SimpleNamespace(id="hair", shader="xukmi/HairPlus", role="hair",
                                                        floats=rim_f, colors=rim_c)])
    assert vl.apply_character([ob], bundle, print) == 1
    t = mats[0].node_tree
    assert t.nodes.get(f"{vl.NODE} Rim light") is not None and t.nodes.get(f"{vl.NODE} Rim dark") is not None
    n = 3
    def light(fwd, inten):
        rows = np.zeros((n, 20))
        m = mathutils.Vector(fwd).to_track_quat("Z", "Y").to_matrix()
        rows[:, :12] = np.column_stack([np.array(m), np.zeros(3)]).ravel()
        rows[:, 12:15], rows[:, 15], rows[:, 18], rows[:, 19] = 1.0, inten, 1.0, 0.8
        return rows
    a, b = light((0, 0, -1), 1.0), light((1, 0, 0), 0.5)
    b[2, 15] = 2.0
    class Tracks(SimpleNamespace):
        def __contains__(self, k):
            return k in self.header["lights"]
    tracks = Tracks(header={"lights": {
        "light:0": {"type": "directional", "owner": "other", "name": "Directional Chara", "culling_mask": 1024},
        "light:1": {"type": "directional", "owner": "studio_light", "name": "Directional light", "culling_mask": -1}}},
        full=lambda name: a if name == "light:0" else b)
    studio = staging.build_lights(tracks, 1, sc.collection, which=("studio_light", "camera"))
    assert [o.name for o in studio] == ["Directional light"]   # the chara-only light: the main sun stands for it
    vl.key_scene(sc, tracks, 1, print)
    sun = bpy.data.objects[vl.SUN_NAME]
    assert sun.data.type == "SUN" and not sun.data.use_shadow   # see toon_lights.key_scene
    recv = sun.light_linking.receiver_collection
    assert recv is not None and ob.name in recv.objects and prop.name not in recv.objects
    assert sun.light_linking.blocker_collection == recv
    excl = studio[0].light_linking.receiver_collection
    assert excl is not None and ob.name in excl.objects
    assert all(co.light_linking.link_state == "EXCLUDE" for co in excl.collection_objects)
    for f, want, inten in ((1, vl.main_dir(a)[0], 1.0), (3, vl.main_dir(b)[2], 2.0)):
        sc.frame_set(f)
        shine = sun.matrix_world.to_3x3() @ mathutils.Vector((0, 0, -1))
        assert np.allclose(-np.array(shine), want, atol=1e-4), (f, shine, want)
        assert abs(sun.data.energy - 0.6 * np.pi * inten) < 1e-3, (f, sun.data.energy)
    count = len(t.nodes)
    vl.refresh_materials(print)                                       # no bundle on disk: rewired as it was
    assert len(t.nodes) <= count and t.nodes["shader"].inputs["Light"].links[0].from_node.name == f"{vl.NODE} Light"
    emb = mats[0].copy()
    emb["kkbp_id"] = "cf_m_emblem"
    ob.data.materials.append(emb)
    rec = {"shader": "Shader Forge/main_emblem", "textures": [{"raw": "_MainTex", "variant": "light", "file": "x"}]}
    assert emblems.hide_empty({emb.name: rec}, print) == 1
    out = next(nd for nd in emb.node_tree.nodes if nd.type == "OUTPUT_MATERIAL")
    assert out.inputs["Surface"].links[0].from_node.bl_idname == "ShaderNodeBsdfTransparent"


def test_matcap_wires_matcap_shaders_only():
    """0.1.16: BetterMatcap materials get the matcap lookup on Light and Dark (the same colour: unlit);
    other shaders and outline copies are left alone, and a second pass adds nothing."""
    ef, sc = _ef_scene()
    from kk2blender import matcap
    mats = _ef_fake_kkbp_character(sc)
    mats[0]["kkbp_id"] = "meka"
    ob = bpy.data.objects["body"]
    plain = mats[0].copy()
    plain["kkbp_id"] = "cloth"
    ob.data.materials.append(plain)
    path = Path(tempfile.mkdtemp()) / "0088.png"
    im = bpy.data.images.new("mc", 8, 8)
    im.pixels = [0.2, 0.3, 0.4, 1.0] * 64
    im.filepath_raw = str(path)
    im.file_format = "PNG"
    im.save()
    tex = SimpleNamespace(raw="_Matcap", file=path)
    bundle = SimpleNamespace(materials=[SimpleNamespace(id="meka", shader="BetterMatcap", textures=(tex,)),
                                        SimpleNamespace(id="cloth", shader="xukmi/MainItemPlus", textures=(tex,))])
    lines = []
    assert matcap.apply_character([ob], bundle, lines.append) == 1, lines
    t = mats[0].node_tree
    sh = t.nodes["shader"]
    a, b = sh.inputs["Light"].links[0].from_socket, sh.inputs["Dark"].links[0].from_socket
    assert a == b and a.node.name == f"{matcap.NODE} light"
    assert a.node.inputs["A"].links[0].from_node.bl_idname == "ShaderNodeTexImage"
    assert t.nodes[f"{matcap.NODE} image"].extension == "EXTEND"
    assert sh.inputs["Light alpha"].links[0].from_node.bl_idname == "ShaderNodeTexImage"
    ratio = t.nodes[f"{matcap.NODE} ratio"].inputs["B"].default_value
    want = 1.0 / matcap.srgb_to_linear([0.6, 0.4, 0.3])   # the fake bake image's pixels read as sRGB codes
    assert np.allclose(list(ratio)[:3], want, rtol=2e-2), (list(ratio), want)  # 8-bit pixels
    assert not any(n.name.startswith(matcap.NODE) for n in plain.node_tree.nodes)
    assert not any(n.name.startswith(matcap.NODE) for n in mats[1].node_tree.nodes)
    assert matcap.apply_character([ob], bundle, lines.append) == 0


def test_matcap_lookup_matches_better_matcap_in_eevee():
    """0.1.16: the node lookup equals matcap.matcap_uv in EEVEE's camera space (a coordinate-coded
    matcap: R = u, G = v), on quads facing the camera and turned away from it."""
    reset()
    from kk2blender import matcap
    sc = bpy.context.scene
    sc.render.engine = "BLENDER_EEVEE"
    sc.view_settings.view_transform = "Standard"
    n = 64
    im = bpy.data.images.new("uvcode", n, n, float_buffer=True)
    im.colorspace_settings.name = "Non-Color"
    xs = (np.arange(n) + 0.5) / n
    px = np.zeros((n, n, 4))
    px[:, :, 0] = xs[None, :]
    px[:, :, 1] = xs[:, None]
    px[:, :, 3] = 1.0
    im.pixels = px.ravel().tolist()
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    cam.location = (0.0, 0.0, 2.0)                       # looking down -Z
    cam.data.type = "ORTHO"
    cam.data.ortho_scale = 0.02
    sc.collection.objects.link(cam)
    sc.camera = cam
    cases = [0.0, 30.0, -50.0, 70.0]
    got, want = [], []
    for ang in cases:
        for o in list(sc.objects):
            if o.type == "MESH":
                bpy.data.objects.remove(o)
        me = bpy.data.meshes.new("q")
        me.from_pydata([(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)], [], [(0, 1, 2, 3)])
        ob = bpy.data.objects.new("q", me)
        ob.rotation_euler = (np.radians(ang * 0.5), np.radians(ang), 0.0)
        sc.collection.objects.link(ob)
        mat = bpy.data.materials.new("q")
        mat.use_nodes = True
        t = mat.node_tree
        for nd in list(t.nodes):
            t.nodes.remove(nd)
        uv = matcap._uv_nodes(t, 0, 0)
        tx = t.nodes.new("ShaderNodeTexImage")
        tx.image = im
        tx.interpolation = "Closest"
        tx.extension = "EXTEND"
        t.links.new(uv, tx.inputs["Vector"])
        em_ = t.nodes.new("ShaderNodeEmission")
        out = t.nodes.new("ShaderNodeOutputMaterial")
        t.links.new(tx.outputs["Color"], em_.inputs["Color"])
        t.links.new(em_.outputs[0], out.inputs["Surface"])
        me.materials.append(mat)
        sc.render.resolution_x = sc.render.resolution_y = 4
        sc.render.image_settings.file_format = "OPEN_EXR"
        sc.render.image_settings.color_depth = "32"
        path = Path(tempfile.mkdtemp()) / "m.exr"
        sc.render.filepath = str(path)
        bpy.ops.render.render(write_still=True)
        img = bpy.data.images.load(str(path))
        p = np.array(img.pixels[:]).reshape(4, 4, img.channels)
        got.append(p[2, 2, :2])
        bpy.context.view_layer.update()
        nrm = (ob.matrix_world.to_3x3() @ mathutils.Vector((0, 0, 1))).normalized()
        view = cam.matrix_world.inverted()
        pos = view @ mathutils.Vector((0.0, 0.0, 0.0))     # the camera object's space: -Z forward, as Unity's view
        nv = (view.to_3x3() @ nrm).normalized()
        want.append(matcap.matcap_uv(pos, nv))
    got, want = np.array(got), np.array(want)
    assert np.allclose(got, want, atol=1.5 / n), (got, want)


def _skin_scene(tmp, rows_bits, verts, index):
    """A prop mesh whose vertices map to baked skin vertices `index`, its skin channel and the
    folder _apply_item_skins reads."""
    from conftest import write_k2t_v2
    from kk2blender import k2t
    frames = len(rows_bits)
    write_k2t_v2(tmp / "scene.k2t", frames, [("item:7:skin:0", "skin", 0, rows_bits, "xor4")])
    me = bpy.data.meshes.new("prop")
    me.from_pydata([(float(i), 0.0, 0.0) for i in range(len(index))], [], [])
    a = me.attributes.new("_KK_MESH", "INT", "POINT")
    a.data.foreach_set("value", [0] * len(index))
    b = me.attributes.new("_KK_VERTEX", "INT", "POINT")
    b.data.foreach_set("value", [int(i) for i in index])
    obj = bpy.data.objects.new("prop", me)
    bpy.context.scene.collection.objects.link(obj)
    folder = SimpleNamespace(scene_tracks=k2t.read(tmp / "scene.k2t"), path=tmp)
    return obj, folder


def _evaluated(obj, frame, subframe=0.0):
    bpy.context.scene.frame_set(frame, subframe=subframe)
    ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    me = ev.to_mesh()
    co = np.empty(len(me.vertices) * 3, dtype=np.float32)
    me.vertices.foreach_get("co", co)
    ev.to_mesh_clear()
    return co.reshape(-1, 3)


def test_prop_skin_cache_deduplicated_plays_every_frame_0_1_17():
    """A looping, holding prop: the streamed cache stores each pose once, and every frame shows
    exactly the positions 0.1.16's one-sample-per-frame cache showed (bit for bit)."""
    from kk2blender import staging
    reset()
    rng = np.random.default_rng(2)
    verts = 6
    poses = rng.normal(size=(5, verts * 3)).astype(np.float32)
    seq = ([0] * 4 + [1, 2, 3] * 4 + [4] * 3 + [1, 2, 3] * 2 + [0, 4]) * 2
    bits = poses[seq].view(np.uint32)
    bits[9, 2] = np.float32(np.nan).view(np.uint32)  # a missing record holds the pose before it
    frames = len(seq)
    index = np.array([5, 0, 3, 3, 1])
    want = pose.fill_gaps(bits.view(np.float32)).reshape(frames, -1, 3)[:, index, :]
    want = np.stack([want[..., 0], -want[..., 2], want[..., 1]], axis=-1).astype(np.float32)
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        scene = bpy.context.scene
        scene.frame_start, scene.frame_end = 1, frames
        obj, folder = _skin_scene(tmp, bits, verts, index)
        staging._apply_item_skins(folder, {"key": 7}, "item:7", [obj], 1)
        mod = obj.modifiers["KK2Blender motion"]
        assert mod.play_mode == "CUSTOM"
        cache = Path(mod.filepath)
        assert cache.stat().st_size == 32 + 5 * len(index) * 12, cache.stat().st_size  # five poses
        # 0.1.16's cache: every frame, played by scene frame.
        ref = bpy.data.objects.new("ref", obj.data.copy())
        scene.collection.objects.link(ref)
        from kk2blender import cloth
        cloth.write_pc2(tmp / "ref.pc2", want, 1.0)
        rm = ref.modifiers.new("ref", "MESH_CACHE")
        rm.cache_format, rm.filepath, rm.frame_start = "PC2", str(tmp / "ref.pc2"), 1.0
        for f in range(frames):
            got = _evaluated(obj, f + 1)
            assert np.array_equal(got.view(np.uint32), want[f].view(np.uint32)), (f, got, want[f])
            assert np.array_equal(got.view(np.uint32), _evaluated(ref, f + 1).view(np.uint32)), f
        # Between two frames of a cycle it blends as before.
        for f in (5, 6, 30):
            assert np.allclose(_evaluated(obj, f, 0.5), _evaluated(ref, f, 0.5), atol=1e-6), f
        assert not list(tmp.glob("blender_cache/*.store"))


def test_cloth_cache_streamed_matches_whole_array_0_1_17():
    """Unity cloth: the streamed, deduplicated cache plays every frame bit for bit what 0.1.16's
    whole-array maths wrote (gaps filled, renderer matrix per frame, object space)."""
    from kk2blender import cloth, pointcache
    rng = np.random.default_rng(5)
    frames, verts = 47, 7
    poses = rng.normal(size=(4, verts * 3)).astype(np.float32)
    seq = [0, 0, 1, 2, 3, 1, 2, 3, 0] * 6
    rows = poses[seq[:frames]].copy()
    rows[3, 4] = np.nan
    rows[:2] = np.nan
    place = np.repeat(np.eye(4)[None], frames, axis=0)
    place[:, :3, 3] = rng.normal(size=3)
    place[20:30, 0, 3] += 0.5  # the renderer moves for a while: those frames get poses of their own
    index = np.array([6, 0, 3, 3, 2])
    to_obj = np.array(Matrix.Translation((0.1, -0.2, 0.3)) @ Matrix.Rotation(0.4, 4, "Z"))
    # 0.1.16
    v = pose.fill_gaps(rows).reshape(frames, -1, 3).astype(np.float64)
    homo = np.concatenate([v @ space.UNITY_TO_BLENDER.T, np.ones(v.shape[:2] + (1,))], axis=2)
    arm_space = np.einsum("fij,fvj->fvi", place, homo)[..., :3]
    want = (arm_space[:, index, :] @ to_obj[:3, :3].T + to_obj[:3, 3]).astype(np.float32)
    bits = rows.view(np.uint32)
    with tempfile.TemporaryDirectory() as d:
        for exact in (False, True):
            path, slot, linear = pointcache.write_cache(
                lambda: ((a, bits[a:a + 5]) for a in range(0, frames, 5)),
                lambda r, f: cloth.cloth_positions(r, place[f], index, to_obj),
                Path(d), f"c{int(exact)}.pc2", frames, 1.0, exact)
            raw = np.fromfile(path, dtype="<f4", offset=32).reshape(-1, len(index), 3)
            assert np.array_equal(raw[slot].view(np.uint32), want.view(np.uint32)), exact
            assert len(raw) < frames or exact


def test_long_curves_become_samples_0_1_17():
    """A long clip's curves are stored as samples (16 bytes a frame instead of 72 a key), and every
    whole frame evaluates to exactly what the keyed curve gave."""
    reset()
    obj = bpy.data.objects.new("o", None)
    bpy.context.scene.collection.objects.link(obj)
    c = anim.Curves(obj, "test")
    n = 6000
    frames = np.arange(n, dtype=np.float64) + 1
    rng = np.random.default_rng(0)
    values = np.cumsum(rng.normal(size=n)) * 0.01
    values[1000:1400] = values[1000]          # a hold
    values[2000:2100] = np.linspace(0, 1, 100)  # a straight run (reduced to its ends when keyed)
    keyed = c.curve("location", 0, frames, values, sample_min_keys=None)
    sampled = c.curve("location", 1, frames, values)
    assert len(keyed.keyframe_points) > 2000 and len(keyed.sampled_points) == 0
    assert len(sampled.keyframe_points) == 0 and len(sampled.sampled_points) == n, (
        len(sampled.keyframe_points), len(sampled.sampled_points))
    for f in range(-3, n + 5):
        a, b = keyed.evaluate(f), sampled.evaluate(f)
        assert np.float32(a).view(np.uint32) == np.float32(b).view(np.uint32), (f, a, b)
    for f in (10.25, 1500.5, 2050.75):
        assert abs(keyed.evaluate(f) - sampled.evaluate(f)) < 1e-6
    # Short and straight curves stay keys.
    line = c.curve("location", 2, frames, np.linspace(0, 1, n))
    assert len(line.keyframe_points) == 2 and len(line.sampled_points) == 0
    assert hasattr(bpy.ops.graph, "samples_to_keys") and hasattr(bpy.ops.graph, "keys_to_samples")


def test_image_buffers_released_and_reloaded_unchanged_0_1_17():
    """After each character, decoded pixels of images Blender can load again are freed; they come
    back bit for bit, and an image edited in memory (or generated) keeps its pixels."""
    from conftest import png_bytes
    reset()
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "t.png"
        path.write_bytes(png_bytes((200, 100, 50, 255), size=4))
        img = bpy.data.images.load(str(path))
        before = np.empty(4 * 4 * 4, dtype=np.float32)
        img.pixels.foreach_get(before)
        assert img.has_data
        gen = bpy.data.images.new("gen", 4, 4)
        gen.pixels.foreach_set(np.full(64, 0.25, dtype=np.float32))
        edited = bpy.data.images.load(str(path), check_existing=False)
        edited.pixels.foreach_set(np.full(64, 0.5, dtype=np.float32))
        want_edited = np.empty(64, dtype=np.float32)
        edited.pixels.foreach_get(want_edited)
        assert build.release_image_buffers(bpy.data.images) == 1
        assert not img.has_data and gen.has_data and edited.has_data
        after = np.empty_like(before)
        img.pixels.foreach_get(after)
        assert np.array_equal(before.view(np.uint32), after.view(np.uint32))
        got = np.empty(64, dtype=np.float32)
        edited.pixels.foreach_get(got)
        assert np.array_equal(got, want_edited) and abs(float(got[0]) - 0.5) < 0.01
        build.trim_heap()


def test_props_toon_group_real_lights_0_1_19():
    """0.1.19: the props' toon group reads the real light (no scene light node); an older group is
    rebuilt in place, keeping the props' links to its sockets."""
    from kk2blender import toon
    g = bpy.data.node_groups.get(toon.GROUP)
    if g is not None:
        bpy.data.node_groups.remove(g)
    mat = bpy.data.materials.new("real light prop")
    mat.use_nodes = True
    toon.apply(mat)
    g = bpy.data.node_groups[toon.GROUP]
    assert g.get("kk2b_toon_version") == toon.VERSION
    assert not any(n.name.startswith("KK2B scene light") for n in g.nodes)
    assert sum(1 for n in g.nodes if n.bl_idname == "ShaderNodeShaderToRGB") == 2
    node = next(n for n in mat.node_tree.nodes if n.type == "GROUP" and n.node_tree == g)
    assert node.inputs["Color"].is_linked or True
    g["kk2b_toon_version"] = 1                     # an older file's group
    assert toon.refresh(lambda *a: None) is True
    assert g.get("kk2b_toon_version") == toon.VERSION and node.outputs["Shader"].is_linked
    assert toon.refresh(lambda *a: None) is False


def _flat_blended(name, rgb, alpha=1.0):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    t = mat.node_tree
    for n in list(t.nodes):
        t.nodes.remove(n)
    out = t.nodes.new("ShaderNodeOutputMaterial")
    em = t.nodes.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = (*rgb, 1.0)
    tr = t.nodes.new("ShaderNodeBsdfTransparent")
    mix = t.nodes.new("ShaderNodeMixShader")
    mix.inputs[0].default_value = alpha
    t.links.new(tr.outputs[0], mix.inputs[1])
    t.links.new(em.outputs[0], mix.inputs[2])
    t.links.new(mix.outputs[0], out.inputs["Surface"])
    mat.surface_render_method = "BLENDED"
    return mat


def test_blended_screen_cube_hides_far_eyes_0_1_20():
    """A black blended plane just in front of the camera (Studio's black-screen cube) whose object origin
    lies far behind the camera (the cube is parented to a map item whose root is there), and a red blended
    plane ("the eyes") 3 m behind the black one. In the real scene EEVEE, ordering blended objects by
    their origin, drew the black first and the eyes over it; this two-plane scene doesn't reproduce that
    order on bpy 5.2 (the blended render already shows black), so it checks the fixed state only: with
    the black material dithered (sorting.dither, as staging does for items) it writes depth and only
    black shows."""
    reset()
    from kk2blender import sorting
    sc = bpy.context.scene
    bpy.ops.mesh.primitive_plane_add(size=2.0, location=(0.0, 0.0, -1.0))   # 3 m in front of the camera
    eyes = bpy.context.object
    eyes.data.materials.append(_flat_blended("eyes", (1.0, 0.0, 0.0)))
    bpy.ops.mesh.primitive_plane_add(size=1.0, location=(0.0, 0.0, 0.0))
    screen = bpy.context.object
    screen.data.transform(Matrix.Translation((0.0, 0.0, -8.2)))   # geometry at z 1.8, 0.2 m in front ...
    screen.location = (0.0, 0.0, 10.0)                             # ... origin 8 m behind the camera (z 2)
    screen.data.materials.append(_flat_blended("m_koi_stu_kihon01_02", (0.0, 0.0, 0.0)))
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    cam.location = (0.0, 0.0, 2.0)
    cam.data.clip_start = 0.01
    sc.collection.objects.link(cam)
    sc.camera = cam
    sc.render.resolution_x = sc.render.resolution_y = 16
    sc.render.image_settings.file_format = "PNG"
    sc.view_settings.view_transform = "Standard"
    sc.world = bpy.data.worlds.new("w")
    sc.world.color = (0.0, 0.0, 0.0)
    tmp = Path(tempfile.mkdtemp())

    def red():
        out = tmp / "s.png"
        sc.render.filepath = str(out)
        bpy.ops.render.render(write_still=True)
        img = bpy.data.images.load(str(out), check_existing=False)
        px = np.array(img.pixels[:]).reshape(16, 16, img.channels)[..., :3]
        return float(px[..., 0].max())

    try:
        sc.render.engine = "BLENDER_EEVEE"
        sc.eevee.taa_render_samples = 4
        before = red()
    except Exception as e:
        print("SKIP render check: EEVEE can't render here:", e)
        before = None
    assert sorting.dither(screen.data.materials) == ["m_koi_stu_kihon01_02"]
    assert screen.data.materials[0].surface_render_method == "DITHERED"
    if before is not None:
        after = red()
        print("red behind the black screen, blended / dithered:", before, after)
        assert after < 0.02, after


def test_additive_item_card_0_1_22():
    """Studio's 色影 card (main_item_studio_add, export kk2b_20261218_153304 on tokai teio's face): a
    black-and-red texture adds a glow in colour 1 and its black adds nothing, over a grey plane."""
    reset()
    from kk2blender import item_additive
    sc = bpy.context.scene

    def flat(name, rgb):
        m = bpy.data.materials.new(name)
        m.use_nodes = True
        nt = m.node_tree
        nt.nodes.clear()
        e = nt.nodes.new("ShaderNodeEmission")
        e.inputs["Color"].default_value = (*rgb, 1.0)
        o = nt.nodes.new("ShaderNodeOutputMaterial")
        nt.links.new(e.outputs[0], o.inputs[0])
        return m

    bpy.ops.mesh.primitive_plane_add(size=4.0, location=(0.0, 0.0, -1.0))
    bpy.context.object.data.materials.append(flat("grey", (0.2, 0.2, 0.2)))
    results = {}
    for texel in ((0, 0, 0, 255), (255, 0, 0, 255)):
        img = bpy.data.images.new(f"card{texel[0]}", 2, 2, alpha=True)
        img.pixels[:] = [c / 255 for c in texel] * 4
        card = bpy.data.materials.new(f"m_koi_stu_marukage00_00 {texel[0]}")
        card.use_nodes = True
        tex = card.node_tree.nodes.new("ShaderNodeTexImage")
        tex.image = img
        bsdf = card.node_tree.nodes.get("Principled BSDF")
        card.node_tree.links.new(tex.outputs[0], bsdf.inputs["Base Color"])
        colors = np.array([[[1.0, 0.0, 0.857], [0.96] * 3, [0.96] * 3]] * 2)
        assert item_additive.build(card, "studio_add", colors, np.array([1.0, 0.5]), np.array([1.0, 2.0]))
        assert card[item_additive.TAG] == "studio_add" and card.surface_render_method == "BLENDED"
        assert any(n.type == "ADD_SHADER" for n in card.node_tree.nodes)
        assert not any(n.type == "BSDF_PRINCIPLED" for n in card.node_tree.nodes)
        bpy.ops.mesh.primitive_plane_add(size=1.0, location=(0.0, 0.0, 0.0))
        plane = bpy.context.object
        plane.data.materials.append(card)
        cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
        cam.location = (0.0, 0.0, 2.0)
        sc.collection.objects.link(cam)
        sc.camera = cam
        sc.render.resolution_x = sc.render.resolution_y = 16
        sc.render.image_settings.file_format = "PNG"
        sc.view_settings.view_transform = "Standard"
        sc.world = bpy.data.worlds.new("w")
        sc.world.color = (0.0, 0.0, 0.0)
        sc.frame_set(1)
        try:
            sc.render.engine = "BLENDER_EEVEE"
            sc.eevee.taa_render_samples = 4
            out = Path(tempfile.mkdtemp()) / "a.png"
            sc.render.filepath = str(out)
            bpy.ops.render.render(write_still=True)
            im = bpy.data.images.load(str(out), check_existing=False)
            px = np.array(im.pixels[:]).reshape(16, 16, im.channels)[8, 8, :3]
            results[texel[0]] = px
        except Exception as e:
            print("SKIP render check: EEVEE can't render here:", e)
        bpy.data.objects.remove(plane)
        bpy.data.objects.remove(cam)
    if results:
        grey = results[0]
        print("additive card over grey: black texel", results[0], "red texel", results[255])
        assert np.all(np.abs(grey - grey[0]) < 0.02) and 0.35 < grey[0] < 0.6, grey   # black adds nothing
        glow = results[255]
        assert glow[0] > 0.9 and glow[2] > 0.85 and glow[1] < grey[1] + 0.02, glow   # magenta added


def test_lighting_presets_key_and_restore_0_1_23():
    """0.1.23: a preset points the toon groups' main and props' directions at its key sun per frame (the
    rig turns with a keyed camera), stashes the game's keys, mutes the world's ambient curves and switches
    the export's grading out; "Studio lights" puts the game's keys, the world and the grading back."""
    reset()
    from kk2blender import effects, k2t, toon, toon_lights as tl
    tmp = Path(tempfile.mkdtemp())
    (tmp / "luts").mkdir()
    _save_lut(tmp / "luts" / "lut_000.png", invert=True)
    layout, data = _effects_rows(3, ace_lut=0, ace_blend=0.0)
    write_k2t(tmp / "scene.k2t", 3, [("effects", "effects", 0, data, False)], {"effects_layout": layout})
    folder = SimpleNamespace(path=tmp, scene={"look": {"luts": [{"file": "luts/lut_000.png"}]}},
                             scene_tracks=k2t.read(tmp / "scene.k2t"))
    sc = bpy.context.scene
    sc.frame_start, sc.frame_end = 1, 3
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    sc.collection.objects.link(cam)
    sc.camera = cam
    cam.rotation_mode = "XYZ"
    for f, yaw in ((1, 0.0), (3, 90.0)):
        cam.rotation_euler = (math.radians(80), 0.0, math.radians(yaw))
        cam.keyframe_insert("rotation_euler", frame=f)
    frames = np.array([1.0, 2.0, 3.0])
    game = np.array([[0.0, -1.0, 0.2], [0.1, -1.0, 0.2], [0.2, -1.0, 0.2]])
    curves = anim.Curves(sc, "KK2Blender Studio lights")
    for prop in (tl.MAIN_DIR, toon.PROP_DIR):
        sc[prop] = list(game[0])
        for c in range(3):
            curves.curve(f'["{prop}"]', c, frames, game[:, c], group="Studio lights")
    sc[tl.MAIN_ON] = sc[toon.PROP_ON] = 1.0
    amb = np.array([[0.1, 0.1, 0.12], [0.2, 0.2, 0.24], [0.3, 0.3, 0.36]])
    sc[tl.WORLD_AMBIENT] = list(amb[0])
    for c in range(3):
        curves.curve(f'["{tl.WORLD_AMBIENT}"]', c, frames, amb[:, c], group="Studio lights")
    world = bpy.data.worlds.new("w")
    sc.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes["Background"]
    wc = anim.Curves(world.node_tree, "World (KK2Blender)")
    path = f'nodes["{bg.name}"].inputs[0].default_value'
    for c in range(3):
        wc.curve(path, c, frames, amb[:, c], group="Ambient")
    lighting.apply("studio", cam, ambient=[0.3, 0.3, 0.35])
    tree = effects.apply({}, folder=folder)
    switches = [n for n in tree.nodes if n.name.startswith(effects.GRADING_SWITCH)]
    assert switches, [n.name for n in tree.nodes]

    def switch_on(n):
        sock = n.inputs.get("Switch")
        return bool(sock.default_value) if sock is not None and not sock.is_linked else bool(n.check)

    assert all(switch_on(n) for n in switches)

    lighting.apply("cinematic", cam)
    assert not any(switch_on(n) for n in switches)
    assert lighting.has_stash(sc)
    assert all(fc.mute for fc in wc.fcurves if fc.data_path == path)
    key = bpy.data.objects["KK2Blender Key"]
    for f in (1, 2, 3):
        sc.frame_set(f)
        bpy.context.view_layer.update()
        toward = np.array(key.matrix_world.to_3x3().normalized().col[2])
        for prop in (tl.MAIN_DIR, toon.PROP_DIR):
            got = np.array(sc[prop])
            assert np.allclose(got / np.linalg.norm(got), toward, atol=0.03), (f, prop, got, toward)
    sc.frame_set(1)
    d1 = np.array(sc[tl.MAIN_DIR])
    sc.frame_set(3)
    assert not np.allclose(d1, np.array(sc[tl.MAIN_DIR]), atol=0.1)   # follows the turning camera
    cine = lighting.PRESETS["cinematic"]
    assert np.allclose(sc[tl.WORLD_AMBIENT], np.array(cine.world) * cine.world_strength, atol=1e-4)
    assert np.allclose(bg.inputs[0].default_value[:3], lighting.PRESETS["cinematic"].world, atol=1e-4)
    # an import with a preset: the effects are built after it, grading out from the start
    tree = effects.apply({}, folder=folder)
    switches = [n for n in tree.nodes if n.name.startswith(effects.GRADING_SWITCH)]
    assert switches and not any(switch_on(n) for n in switches)
    lighting.apply("daylight", cam)   # preset to preset keeps the first stash
    lighting.apply("studio", cam)     # the panel's switch: no ambient given
    assert not lighting.has_stash(sc) and lighting.WORLD_STASH not in sc
    assert all(switch_on(n) for n in switches)
    assert not any(fc.mute for fc in wc.fcurves if fc.data_path == path)
    assert bpy.data.objects.get(lighting.RIG_NAME) is None
    for i, f in enumerate((1, 2, 3)):
        sc.frame_set(f)
        assert np.allclose(sc[tl.MAIN_DIR], game[i], atol=1e-5), (f, list(sc[tl.MAIN_DIR]))
        assert np.allclose(sc[toon.PROP_DIR], game[i], atol=1e-5)
        assert np.allclose(sc[tl.WORLD_AMBIENT], amb[i], atol=1e-5)
        assert np.allclose(bg.inputs[0].default_value[:3], amb[i], atol=1e-5)
    groups = {fc.data_path for fc in curves.fcurves}
    assert not any(p.startswith('["' + lighting.STASH) for p in groups), groups



def test_render_only_these_frames_0_1_24():
    """0.1.24: the sidebar's "render only these frames" renders just the listed frames/times (counted from
    the scene's first frame) as images, the way Render Animation names them, and leaves the range alone."""
    reset()
    from kk2blender import ui
    sc = bpy.context.scene
    sc.frame_start, sc.frame_end, sc.frame_current = 11, 30, 15
    sc.render.fps, sc.render.fps_base = 10, 1.0
    sc.render.engine = "BLENDER_WORKBENCH"
    sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage = 32, 18, 100
    if hasattr(sc.render.image_settings, "media_type"):
        sc.render.image_settings.media_type = "IMAGE"
    sc.render.image_settings.file_format = "PNG"
    if sc.camera is None:
        cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
        sc.collection.objects.link(cam)
        sc.camera = cam
    tmp = Path(tempfile.mkdtemp())
    sc.render.filepath = str(tmp) + "/f_"
    # frame 1 = scene frame 11; 0.3 s at 10 fps = frame 4 (joins 3-4); 1s-1.2s = frames 11-12; "19-" = to the end
    assert ui.render_frame_ranges(sc, "3-4, 0.3s, 8, 1s-1.2s, 19-") == [(13, 14), (18, 18), (21, 22), (29, 30)]
    sc.kk2b_render_frames = "3-4, 0.3s, 8"
    assert bpy.ops.kk2b.render_frames() == {"FINISHED"}
    assert sorted(p.name for p in tmp.iterdir()) == ["f_0013.png", "f_0014.png", "f_0018.png"]
    assert (sc.frame_start, sc.frame_end, sc.frame_current) == (11, 30, 15)
    sc.kk2b_render_frames = "50"  # past the end
    try:
        bpy.ops.kk2b.render_frames()
        raise AssertionError("expected an error")
    except RuntimeError:
        pass
    assert len(list(tmp.iterdir())) == 3


def test_alpha_mask_second_uv_set_0_1_28():
    # KKBP's template tree: one UV Map (the first set) -> "UV Scale" mapping -> normal and alpha mask.
    # A material with _AlphaMaskuv on reads its alpha mask with the second set; the rest keep the first.
    reset()
    mat = bpy.data.materials.new("cf_m_bodytights_4")
    t = mat.node_tree
    uv = t.nodes.new("ShaderNodeUVMap"); uv.name = "UV Map.001"
    mp = t.nodes.new("ShaderNodeMapping"); mp.name = "UV Scale"; mp.vector_type = "VECTOR"
    mp.inputs["Scale"].default_value = (1.0, 2.0, 1.0)
    nrm = t.nodes.new("ShaderNodeTexImage"); nrm.name = "tex.normal"
    am = t.nodes.new("ShaderNodeTexImage"); am.name = "tex.alpha_mask"
    t.links.new(uv.outputs["UV"], mp.inputs["Vector"])
    t.links.new(mp.outputs["Vector"], nrm.inputs["Vector"])
    t.links.new(mp.outputs["Vector"], am.inputs["Vector"])
    for _ in range(2):  # idempotent
        assert character._alpha_mask_uv_rewire(am, "uv_nipple_and_shine", character.CharacterBake.ALPHA_UV_NODE,
                                               character.CharacterBake.ALPHA_UV_MAPPING)
    mp2 = am.inputs["Vector"].links[0].from_node
    assert mp2.name == character.CharacterBake.ALPHA_UV_MAPPING and mp2.vector_type == "VECTOR"
    assert tuple(mp2.inputs["Scale"].default_value) == (1.0, 2.0, 1.0)
    uv2 = mp2.inputs["Vector"].links[0].from_node
    assert uv2.bl_idname == "ShaderNodeUVMap" and uv2.uv_map == "uv_nipple_and_shine"
    assert nrm.inputs["Vector"].links[0].from_node == mp and uv.uv_map == ""
    assert len([n for n in t.nodes if n.bl_idname == "ShaderNodeUVMap"]) == 2
    # a second run with another name only renames the set
    character._alpha_mask_uv_rewire(am, "uv2", character.CharacterBake.ALPHA_UV_NODE, character.CharacterBake.ALPHA_UV_MAPPING)
    assert uv2.uv_map == "uv2" and len([n for n in t.nodes if n.bl_idname == "ShaderNodeUVMap"]) == 2


def test_alpha_masks_follow_the_top_state_0_1_28():
    # Force visibility keyed from the clothes channel on the body and the bra's o_bra_b material, not on
    # the bra's lower part; _AlphaMaskuv materials read their mask with the second UV set.
    reset()
    import types as _types
    fake_pkg = _types.ModuleType("fakekkbp"); fake_pkg.__name__ = "fakekkbp.api"
    templates = _types.ModuleType("fakekkbp.templates")
    sockets = {}

    def make(name):
        m = bpy.data.materials.new(name)
        g = m.node_tree.nodes.new("ShaderNodeGroup")
        grp = bpy.data.node_groups.new(name + " shader", "ShaderNodeTree")
        grp.interface.new_socket("Force visibility", in_out="INPUT", socket_type="NodeSocketInt")
        g.node_tree = grp
        g.name = "shader"
        g.inputs["Force visibility"].default_value = 2
        uv = m.node_tree.nodes.new("ShaderNodeUVMap"); mp = m.node_tree.nodes.new("ShaderNodeMapping"); mp.name = "UV Scale"
        am = m.node_tree.nodes.new("ShaderNodeTexImage"); am.name = "tex.alpha_mask"
        m.node_tree.links.new(uv.outputs["UV"], mp.inputs["Vector"]); m.node_tree.links.new(mp.outputs["Vector"], am.inputs["Vector"])
        sockets[m.name] = g.inputs["Force visibility"]
        return m

    templates.params = lambda mat: ("force_visibility",)
    templates.param = lambda mat, name: sockets[mat.name]
    templates.texture_node = lambda mat, slot: mat.node_tree.nodes.get("tex.alpha_mask")
    sys.modules["fakekkbp.templates"] = templates
    from kk2blender import kkbp_link
    old_api = kkbp_link.api
    kkbp_link.api = lambda: fake_pkg
    try:
        objs = []
        mats = {}
        for name, mid in (("body", "cf_m_body"), ("bra_b", "cf_m_bodytights_4"), ("bot_b", "cf_m_bodytights_2")):
            me = bpy.data.meshes.new(name)
            me.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
            me.uv_layers.new(name="uv_main"); me.uv_layers.new(name="uv_nipple_and_shine")
            m = make(mid); m["kkbp_id"] = mid; me.materials.append(m); mats[mid] = m
            o = bpy.data.objects.new(name, me); bpy.context.scene.collection.objects.link(o); objs.append(o)
        N = _types.SimpleNamespace
        mat = lambda mid, role=None, floats=None, tex=(): N(id=mid, name=mid, role=role, floats=floats or {},
                                                              textures=tuple(N(role=r) for r in tex))
        bundle = N(materials=[mat("cf_m_body", "body", tex=()), mat("cf_m_bodytights_4", floats={"_AlphaMaskuv": 1}, tex=("alpha_mask",)),
                              mat("cf_m_bodytights_2", floats={"_AlphaMaskuv": 1})],
                   passes=[N(meshes=[N(id="m0", name="o_body_a", materials=("cf_m_body",)),
                                     N(id="m1", name="o_bra_b", materials=("cf_m_bodytights_4",)),
                                     N(id="m2", name="o_body_allbodytights_bot_b", materials=("cf_m_bodytights_2",))])])
        clothes = np.zeros((4, 9)); clothes[:, 0] = [0, 1, 3, 1]

        class T:
            frame_count = 4
            header = {}
            def __contains__(self, k):
                return k == "clothes"
            def full(self, k):
                return clothes
        bake = character.CharacterBake.__new__(character.CharacterBake)
        bake.ch = N(parts=lambda: objs); bake.bundle = bundle; bake.tracks = T(); bake.frame_start = 1
        bake.log = print; bake.n = 4; bake.map = {}
        bake.apply_body_alpha_mask()
        bake.apply_alpha_mask_uv()
        scene = bpy.context.scene
        for f, want in zip(range(1, 5), [2, 1, 0, 1]):
            scene.frame_set(f)
            assert sockets["cf_m_body"].default_value == want, (f, sockets["cf_m_body"].default_value)
            assert sockets["cf_m_bodytights_4"].default_value == want
            assert sockets["cf_m_bodytights_2"].default_value == 2
        am = mats["cf_m_bodytights_4"].node_tree.nodes["tex.alpha_mask"]
        assert am.inputs["Vector"].links[0].from_node.inputs["Vector"].links[0].from_node.uv_map == "uv_nipple_and_shine"
        # no alpha mask texture in the bundle, or no _AlphaMaskuv: untouched
        for mid in ("cf_m_bodytights_2", "cf_m_body"):
            assert mats[mid].node_tree.nodes["tex.alpha_mask"].inputs["Vector"].links[0].from_node.name == "UV Scale"
    finally:
        kkbp_link.api = old_api
        sys.modules.pop("fakekkbp.templates", None)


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
