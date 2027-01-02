"""Blender tests for add-on 0.1.29: props' dynamic bones simulated in Blender (a second point cache on
the prop's baked skin, switchable per chain), the stacked character solver through bake_bone_physics,
and the message when an export has no chain settings.

    blender -b --factory-startup --python-exit-code 1 --python tests/blender/run_item_bones_0_1_29.py
    (or the render board's bpy venv: python tests/blender/run_item_bones_0_1_29.py)
"""

import json
import sys
import tempfile
import traceback
from pathlib import Path
from types import SimpleNamespace

import bpy
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "blender_addon"))
sys.path.insert(0, str(ROOT / "tests" / "python"))

import kk2blender  # noqa: E402
from kk2blender import k2t, physics, staging  # noqa: E402
from conftest import write_k2t  # noqa: E402

try:
    kk2blender.register()
except Exception:
    pass

FRAMES = 40
LINK = 0.1
CHAIN = ["b", "b/c1", "b/c1/c2", "b/c1/c2/c3"]


def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def _rows(m):
    return m[:3, :].reshape(12)


def _translate(x, y, z):
    m = np.eye(4)
    m[:3, 3] = (x, y, z)
    return m


def _chain_header(force=(0, -0.003, 0)):
    """DynamicBone's gravity only acts as the root turns from its rest; a constant force always does."""
    ps = []
    for i, path in enumerate(CHAIN):
        ps.append({"transform": path, "parent": i - 1, "init_local_position": [LINK if i else 0.0, 0, 0],
                   "init_local_rotation": [0, 0, 0, 1], "init_local_scale": [1, 1, 1],
                   "child_count": 1 if i < len(CHAIN) - 1 else 0, "damping": 0.2, "elasticity": 0.02,
                   "stiffness": 0.0, "inert": 0.0, "radius": 0.0})
    return {"item:7:dynbone:b": {"type": "DynamicBone", "component": "b", "root": "b", "enabled": True,
                                 "weight": 1.0, "gravity": [0, 0, 0], "force": list(force), "colliders": [],
                                 "particles": ps}}


def _unity_points():
    """Skin vertices along the chain (Unity item space), two per link, slightly off its axis."""
    xs = np.linspace(0.0, 0.3, 7)
    return np.stack([xs, np.zeros_like(xs), np.full_like(xs, 0.01)], axis=1)


def _scene(tmp: Path, header_bones=True):
    """A prop whose chain lies along Unity +X and never moves in the recording (its skin neither):
    only a simulation with a downward force can droop it."""
    pts = _unity_points()
    gl = np.stack([-pts[:, 0], pts[:, 1], pts[:, 2]], axis=1)  # the skin channel's glTF-like space
    chans = [("item:7", "matrix_vis", 0, np.array([list(_rows(np.eye(4))) + [1.0, 1.0]] * FRAMES), False)]
    for i, path in enumerate(CHAIN):
        chans.append((f"item:7:bone:{path}", "matrix", 0,
                      np.array([_rows(_translate(LINK * i, 0, 0))] * FRAMES), False))
    chans.append(("item:7:skin:0", "points", 0, np.repeat(gl.reshape(1, -1), FRAMES, axis=0), False))
    header = {"dynamic_bones": _chain_header() if header_bones else {}}
    (tmp / "tracks").mkdir(parents=True, exist_ok=True)
    write_k2t(tmp / "tracks" / "scene.k2t", FRAMES, chans, header)
    folder = SimpleNamespace(scene_tracks=k2t.read(tmp / "tracks" / "scene.k2t"), path=tmp)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, FRAMES
    item = bpy.data.objects.new("prop", None)
    item["kk2b_key"] = 7
    scene.collection.objects.link(item)
    me = bpy.data.meshes.new("prop_mesh")
    blender = staging.skin_positions(gl.reshape(1, -1).astype(np.float32), np.arange(len(pts)))[0]
    me.from_pydata([tuple(map(float, v)) for v in blender], [], [])
    a = me.attributes.new("_KK_MESH", "INT", "POINT")
    a.data.foreach_set("value", [0] * len(pts))
    b = me.attributes.new("_KK_VERTEX", "INT", "POINT")
    b.data.foreach_set("value", list(range(len(pts))))
    part = bpy.data.objects.new("prop_part", me)
    part.parent = item
    scene.collection.objects.link(part)
    staging._apply_item_skins(folder, {"key": 7}, "item:7", [part], 1)
    physics._scene_folder = lambda: folder
    return folder, item, part, blender


def _evaluated(obj, frame):
    bpy.context.scene.frame_set(frame)
    ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    me = ev.to_mesh()
    co = np.empty(len(me.vertices) * 3, dtype=np.float32)
    me.vertices.foreach_get("co", co)
    ev.to_mesh_clear()
    return co.reshape(-1, 3)


def test_prop_chain_droops_and_switches_back():
    reset()
    with tempfile.TemporaryDirectory() as d:
        folder, item, part, rest = _scene(Path(d))
        assert [o.name for o in physics.items_with_chains(folder)] == ["prop"]
        rec0 = _evaluated(part, FRAMES)
        assert np.allclose(rec0, rest, atol=1e-6)
        n = physics.bake_item_bone_physics(item, log=print)
        assert n == 1, n
        assert part.modifiers[physics.ITEM_SIM_MODIFIER].show_render
        assert not part.modifiers[physics.ITEM_MOTION_MODIFIER].show_render
        sim = _evaluated(part, FRAMES)
        drop = rest[:, 2] - sim[:, 2]  # Unity -Y is Blender -Z
        assert abs(drop[0]) < 1e-5, drop      # at the chain root: unmoved
        assert drop[-1] > 0.02, drop          # the far end droops
        assert (np.diff(drop) >= -1e-6).all(), drop  # more the further along
        # Lengths along the strip stay about the links' (the skin follows rigid bones).
        seg = np.linalg.norm(np.diff(sim, axis=0), axis=1)
        assert np.allclose(seg, 0.05, atol=0.01), seg
        # The first frame is the recording (the simulation starts at rest).
        assert np.allclose(_evaluated(part, 1), rest, atol=1e-5)
        # Back to the recording: the game's cache plays, bit for bit.
        assert physics.set_item_bone_physics_mode(item, "recorded") == 1
        assert part.modifiers[physics.ITEM_MOTION_MODIFIER].show_render
        assert not part.modifiers[physics.ITEM_SIM_MODIFIER].show_render
        assert np.array_equal(_evaluated(part, FRAMES), rec0)
        # And to the simulation again (from the kept result, no new simulation).
        physics.set_item_bone_physics_mode(item, "blender", ["item:7:dynbone:b"])
        assert np.allclose(_evaluated(part, FRAMES), sim, atol=1e-6)
        state = physics.item_chain_state(item)
        assert state["item:7:dynbone:b"]["mode"] == "blender"
        assert set(state["item:7:dynbone:b"]["bones"]) >= {"b/c1", "b/c1/c2", "b/c1/c2/c3"}


def test_prop_without_settings_is_left_alone():
    reset()
    with tempfile.TemporaryDirectory() as d:
        folder, item, part, rest = _scene(Path(d), header_bones=False)
        assert physics.items_with_chains(folder) == []
        lines = []
        assert physics.bake_item_bone_physics(item, log=lines.append) == 0
        assert part.modifiers.get(physics.ITEM_SIM_MODIFIER) is None
        assert "no dynamic bone settings" in lines[-1]


def test_character_without_chain_settings_says_why():
    """Studio 0.1.10-0.1.13 exported empty dynamic bone settings (a private field the game's Mono
    wouldn't let the plugin read): the character keeps its recorded bones and the log says so."""
    reset()
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        (tmp / "tracks").mkdir()
        write_k2t(tmp / "tracks" / "c.k2t", 3, [("root", "matrix", 0, np.array([_rows(np.eye(4))] * 3), False)],
                  {"dynamic_bones": {}})
        tr = k2t.read(tmp / "tracks" / "c.k2t")
        arm = bpy.data.objects.new("arm", bpy.data.armatures.new("arm"))
        bpy.context.scene.collection.objects.link(arm)
        physics.character_tracks = lambda a: (None, tr)
        lines = []
        assert physics.bake_bone_physics(arm, log=lines.append) == 0
        assert lines and "Studio 0.1.14" in lines[-1], lines


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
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
