"""End-to-end Import All with the real KKBP importer, no game needed.

KKBP's own test bundle builder (importer/tests/bundle_builder.py in its source) writes a small but
valid Export Bundle. This script writes a KK2Blender export folder around it, as the Studio plugin
would, with bones that move, an expression, an outfit piece that comes off, and runs Import All.

    KKBP_SRC=/path/to/kkbp-source blender -b --factory-startup --python-exit-code 1 \
        --python tests/blender/run_kkbp_integration.py

KKBP must be installed as an extension (bl_ext.<repo>.kkbp); the script enables it.
"""

import json
import os
import sys
import tempfile
import traceback
from pathlib import Path

import bpy  # first: as a Python module (pip bpy), addon_utils exists only once bpy is imported
import addon_utils
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "blender_addon"))
sys.path.insert(0, str(ROOT / "tests" / "python"))
sys.path.insert(0, str(Path(os.environ["KKBP_SRC"]) / "importer" / "tests"))

from bundle_builder import BundleBuilder  # noqa: E402  (KKBP's test tool)
from conftest import write_k2t  # noqa: E402
from kk2blender import build, kkbp_link, pose, space  # noqa: E402

for mod in addon_utils.modules():
    if mod.__name__.rpartition(".")[2] == "kkbp":
        addon_utils.enable(mod.__name__, default_set=True)
assert kkbp_link.available(), "KKBP isn't installed"

FRAMES = 6
S = np.diag([-1.0, 1, 1, 1])


def gltf_world(bones):
    by = {b["id"]: b for b in bones}
    out = {}

    def w(bid):
        if bid in out:
            return out[bid]
        b = by[bid]
        local = space.trs(b["translation"], b["rotation"])
        out[bid] = local if b["parent"] is None else w(b["parent"]) @ local
        return out[bid]

    for b in bones:
        w(b["id"])
    return out


def rot(axis, deg):
    a = np.radians(deg)
    c, s = np.cos(a), np.sin(a)
    m = np.eye(4)
    i, j = {"x": (1, 2), "y": (2, 0), "z": (0, 1)}[axis]
    m[i, i], m[i, j], m[j, i], m[j, j] = c, -s, s, c
    return m


def make_export(tmp: Path):
    builder = BundleBuilder("KK", "Test Chara")
    # The game's own blend shapes, as our Studio exporter writes them (raw: targets, category other).
    builder.add_expression("cf_O_face", "raw:eye_face.f00_def_cl", "other", name=None, game_name="eye_face.f00_def_cl")
    builder.add_expression("cf_O_face", "raw:kuti_face.f00_a", "other", name=None, game_name="kuti_face.f00_a")
    # The game's open eyes (our KkExpressionTable's "eye|0|Eye Default"): KKBP 2026.12.11+ rests the face on it.
    builder.add_expression("cf_O_face", "Eye Default", "eye", game_name="デフォルト")
    bundle = builder.build(tmp / "meshes")
    bones = builder.bones
    by = {b["id"]: b for b in bones}

    # The game's rest in Unity space, root-relative, and each bone's local rest.
    world_unity = {k: S @ v @ S for k, v in gltf_world(bones).items()}
    local_unity = {b["id"]: (world_unity[b["id"]] if b["parent"] is None
                             else np.linalg.inv(world_unity[b["parent"]]) @ world_unity[b["id"]]) for b in bones}

    def path(bid):
        names = []
        b = by[bid]
        while b is not None:
            names.append(b["name"])
            if b["name"] == "cf_j_hips":
                names.append("helper_between")  # a transform KKBP leaves out
            b = by.get(b["parent"]) if b["parent"] else None
        return "BodyTop/" + "/".join(reversed(names))

    anim = {"cf_j_hips": ("y", 8.0), "cf_j_neck": ("x", -5.0), "cf_J_hairB_00": ("x", 12.0)}
    worlds = {}
    channels = []
    for f in range(FRAMES):
        for b in bones:
            local = local_unity[b["id"]]
            if b["id"] in anim:
                axis, deg = anim[b["id"]]
                local = local @ rot(axis, deg * f)
            worlds[(b["id"], f)] = local if b["parent"] is None else worlds[(b["parent"], f)] @ local
    for b in bones:
        seq = np.array([worlds[(b["id"], f)][:3, :].reshape(12) for f in range(FRAMES)])
        channels.append(("bone:" + path(b["id"]), "matrix", 0, seq, False))
    channels.append(("root", "matrix", 0, np.tile(np.eye(4)[:3, :].reshape(12), (FRAMES, 1)), True))

    # The eye set "笑い" (KKBP's "Eye Happy") opens over the clip; the shirt comes off at frame 3.
    eyes = np.array([[f / (FRAMES - 1), 1 - f / (FRAMES - 1)] for f in range(FRAMES)])
    channels.append(("face:eyes", "patterns", 0, eyes, False))
    channels.append(("face:mouth", "patterns", 0, np.tile([1.0, 0.0], (FRAMES, 1)), True))
    status = np.zeros((FRAMES, 12))
    status[4:, 7] = 40  # heart gag eyes from frame 4
    channels.append(("status", "status", 0, status, False))
    shirt = np.array([[1.0 if f < 3 else 0.0] for f in range(FRAMES)])
    channels.append(("vis:BodyTop/ct_clothesTop/o_top_shirt", "bool", 0, shirt, False))
    channels.append(("vis:BodyTop/ct_clothesTop/o_top_shirt_alt", "bool", 0, np.zeros((FRAMES, 1)), True))
    channels.append(("vis:BodyTop/p_cf_body_00/o_body_a", "bool", 0, np.ones((FRAMES, 1)), True))
    blink = np.array([[100.0 * f / (FRAMES - 1), 50.0] for f in range(FRAMES)])
    channels.append(("shape:BodyTop/p_cf_head/cf_O_face", "weights", 0, blink, False))
    # A blush coming up: the face material's _overcolor2 alpha, as the plugin bakes it.
    blush = np.array([[1.0, 0.5, 0.5, 0.04 * f, 0.2] for f in range(FRAMES)])
    channels.append(("mat:BodyTop/p_cf_head/cf_O_face:0", "material", 0, blush, False))

    (tmp / "tracks").mkdir()
    header = {
        "subject": "character",
        "renderers": {
            "BodyTop/ct_clothesTop/o_top_shirt": {"name": "o_top_shirt", "owner": "clothes:0"},
            "BodyTop/ct_clothesTop/o_top_shirt_alt": {"name": "o_top_shirt_alt", "owner": "clothes:0"},
            "BodyTop/p_cf_body_00/o_body_a": {"name": "o_body_a", "owner": "body"},
            "BodyTop/p_cf_head/cf_O_face": {"name": "cf_O_face", "owner": "head",
                                            "blend_shapes": ["eye_face.f00_def_cl", "kuti_face.f00_a"]},
        },
        "materials": {"mat:BodyTop/p_cf_head/cf_O_face:0": {
            "material": "cf_m_face_00", "shader": "Shader Forge/main_skin", "colors": ["_overcolor2"],
            "floats": ["_SpecularPower"], "vectors": [], "textures": [], "texture_names": []}},
        "eyesets": [{"id": 0, "name": "笑い", "pattern": 0, "gag": 0},
                    {"id": 40, "name": "ハート目", "pattern": 0, "gag": 3}],
    }
    write_k2t(tmp / "tracks" / "c00.k2t", FRAMES, channels, header)
    cam = [list(np.eye(4)[:3, :].reshape(12) + np.array([0, 0, 0, 0, 0, 0, 0, 1.0, 0, 0, 0, -3])) +
           [30.0, 0.1, 100, 0, 5] for _ in range(FRAMES)]
    write_k2t(tmp / "tracks" / "scene.k2t", FRAMES, [("camera", "camera", 0, np.array(cam), True)], {"lights": {}})
    write_k2t(tmp / "tracks" / "time.k2t", FRAMES, [("time", "seconds", 0, np.arange(FRAMES)[:, None] / 30.0, False)])
    scene = {
        "format": "kk2blender-scene", "version": 1, "complete": True, "screen": [1920, 1080],
        "characters": [{"id": "c00", "key": 1, "name": "Test Chara", "card": "cards/c00.png",
                        "tracks": "tracks/c00.k2t", "coordinate": 0}],
        "items": [], "map": None,
        # Studio's globals (0.1.8 scene.json): half KKBP's line width, the line colour slider at 0.5 and
        # an ambient shadow with its strength: they reach the KKBP materials that model them.
        "effects": {"line_width": 0.16, "line_color": 0.5, "ambient_shadow": [0.4, 0.5, 0.6, 1],
                    "ambient_shadow_strength": 0.7, "shadow": True},
        "kkbp": {"cards": "cards", "output": "meshes"},
        "bake": {"fps": 30, "frame_count": FRAMES, "tracks": {"scene": "tracks/scene.k2t", "time": "tracks/time.k2t"}},
    }
    (tmp / "scene.json").write_text(json.dumps(scene, ensure_ascii=False), encoding="utf-8")
    return bundle, worlds, world_unity, builder


def main():
    bpy.ops.wm.read_homefile(use_empty=True)
    tmp = Path(tempfile.mkdtemp())
    bundle, worlds, rest_unity, builder = make_export(tmp)
    report = build.import_scene(tmp, "soft", "preview", import_characters=True)
    print("\n".join(report.lines))
    for w in report.warnings:
        print("warning:", w)
    assert any("animated" in line and "bones" in line for line in report.lines), report.lines

    arm = next(o for o in bpy.data.objects if o.type == "ARMATURE")
    scene = bpy.context.scene
    worst = 0.0
    checked = 0
    for f in range(FRAMES):
        scene.frame_set(1 + f)
        bpy.context.view_layer.update()
        for b in builder.bones:
            pb = arm.pose.bones.get(b["id"])
            if pb is None:
                continue
            skin = np.array(arm.matrix_world @ pb.matrix @ pb.bone.matrix_local.inverted())
            game = space.unity_to_blender(worlds[(b["id"], f)]) @ np.linalg.inv(space.unity_to_blender(rest_unity[b["id"]]))
            worst = max(worst, float(np.abs(skin - game).max()))
            checked += 1
    print(f"checked {checked} bone-frames, worst skinning error {worst:.2e}")
    assert checked > 0 and worst < 1e-4, worst

    # The game's own shapes drive the face; the finished pattern keys stay at 0.
    face = next(o for o in bpy.data.objects if o.type == "MESH" and o.data.shape_keys
                and "raw:eye_face.f00_def_cl" in o.data.shape_keys.key_blocks)
    kb = face.data.shape_keys.key_blocks
    scene.frame_set(1)
    v0 = kb["raw:eye_face.f00_def_cl"].value
    scene.frame_set(FRAMES)
    v1 = kb["raw:eye_face.f00_def_cl"].value
    print("raw blink", v0, v1, "raw mouth", kb["raw:kuti_face.f00_a"].value, "Eye Happy", kb["Eye Happy"].value)
    assert v0 < 0.01 and v1 > 0.99, (v0, v1)
    assert abs(kb["raw:kuti_face.f00_a"].value - 0.5) < 1e-4
    assert kb["Eye Happy"].value == 0.0 and kb["Mouth Default"].value == 0.0
    assert any("game blend shapes" in line for line in report.lines), report.lines

    # KKBP 2026.12.11+ rests the face on "Eye Default" and adds its offset to the raw keys too; with
    # "Eye Wide Open" (the old Basis) held at 1 the offset cancels and the face is the game's.
    ewo = kb.get("Eye Wide Open")
    assert ewo is not None, "KKBP 2026.12.21 should rest the face on Eye Default"
    assert ewo.value == 1.0 and not ewo.mute, (ewo.value, ewo.mute)
    assert any("Eye Wide Open" in line for line in report.lines), report.lines
    n = len(kb[0].data) * 3

    def key_co(k):
        a = np.empty(n)
        k.data.foreach_get("co", a)
        return a

    for frame in (1, FRAMES):
        scene.frame_set(frame)
        mix = key_co(kb[0]).copy()
        for k in list(kb)[1:]:
            if k.value and not k.mute:
                mix += k.value * (key_co(k) - key_co(k.relative_key))
        want = key_co(ewo) + sum(k.value * (key_co(k) - key_co(kb[0])) for k in kb if k.name.startswith("raw:"))
        print("frame", frame, "face vs old rest + raw shapes:", float(np.abs(mix - want).max()))
        assert np.abs(mix - want).max() < 1e-5

    # Gag eyes: on from frame 4 (Blender 5), flat (the game's shapes already move the face).
    gk = kb.get("Gag eyes")
    assert gk is not None
    scene.frame_set(2)
    assert gk.value == 0.0, gk.value
    scene.frame_set(6)
    assert gk.value == 1.0, gk.value
    co = np.empty(len(gk.data) * 3)
    gk.data.foreach_get("co", co)
    base = np.empty(len(gk.data) * 3)
    gk.relative_key.data.foreach_get("co", base)
    assert np.allclose(co, base), "Gag eyes should be flat"

    # The shirt comes off at frame 3 (Blender frame 4).
    shirt = [o for o in bpy.data.objects if o.type == "MESH"
             and any(m and m.get("kkbp_id") == "ct_top_shirt" for m in o.data.materials)]
    assert shirt, [o.name for o in bpy.data.objects]
    scene.frame_set(2)
    assert not shirt[0].hide_render
    scene.frame_set(5)
    assert shirt[0].hide_render
    # Studio's toon globals on the KKBP materials whose templates model them, and the outline width.
    import sys as _sys
    templates = _sys.modules[kkbp_link.api().__name__.rpartition(".")[0] + ".templates"]
    seen = {}
    for mat in {m for o in bpy.data.objects if o.type == "MESH" for m in o.data.materials if m}:
        try:
            params = templates.params(mat)
        except Exception:
            continue
        for name in ("line_width", "line_color_alpha", "ambient", "ambient_strength"):
            if name in params:
                seen.setdefault(name, []).append(templates.param(mat, name).default_value)
    print("toon globals on", {k: len(v) for k, v in seen.items()})
    assert any("toon globals" in line for line in report.lines), report.lines
    for v in seen.get("line_width", []):
        assert abs(v - 0.16) < 1e-6, v
    for v in seen.get("line_color_alpha", []):
        assert abs(v - 0.5) < 1e-6, v
    for v in seen.get("ambient_strength", []):
        assert abs(v - 0.3) < 1e-6, v
    for v in seen.get("ambient", []):
        assert np.allclose(tuple(v)[:3], (0.4, 0.5, 0.6)), tuple(v)
    for o in bpy.data.objects:
        mod = o.modifiers.get("Outline Modifier") if o.type == "MESH" else None
        if mod is not None:
            assert abs(mod.thickness - 0.00025) < 1e-9, mod.thickness
    print("PASS kkbp integration")


try:
    main()
except Exception:
    traceback.print_exc()
    sys.exit(1)
