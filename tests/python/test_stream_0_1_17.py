"""0.1.17: long clips import without decoding whole channels.

Prop skin and cloth channels are streamed a block of frames at a time (k2t iter_bits) into point
caches that store each distinct pose once (pointcache.py). Everything here checks the result is
bit for bit what the whole-array code wrote before.
"""

import struct

import numpy as np
import pytest

from conftest import write_k2t_v2
from test_k2t_v2_0_1_12 import tricky_bits
from kk2blender import k2t, pointcache, pose


def _cat(blocks, width):
    out, at = [], 0
    for first, b in blocks:
        assert first == at
        assert b.dtype == np.uint32 and b.shape[1] == width
        out.append(np.array(b))
        at += len(b)
    return np.vstack(out) if out else np.zeros((0, width), np.uint32), at


@pytest.mark.parametrize("rows", [1, 3, 7, 64, None])
def test_iter_bits_matches_full_single_file(tmp_path, rows):
    bits = tricky_bits(50, 9, seed=4)
    p = tmp_path / "t.k2t"
    write_k2t_v2(p, 60, [("x", "x", 0, bits, "xor4"), ("r", "x", 5, bits[:40], "raw"),
                         ("c", "x", 12, bits[:30], "constant"), ("late", "x", 58, bits[:9], "xor4")])
    t = k2t.read(p)
    for name in ("x", "r", "c", "late"):
        got, n = _cat(t.iter_bits(name, rows), 9)
        assert n == 60
        np.testing.assert_array_equal(got, t.full(name).view(np.uint32))


@pytest.mark.parametrize("rows", [1, 4, 1000])
def test_iter_bits_matches_full_bits_segments(tmp_path, rows):
    bits = tricky_bits(90, 6, seed=9)
    seg = []
    # A channel that starts late in segment 1, is missing from segment 2, short in segment 3.
    specs = [(0, 30, [("a", "x", 0, bits[:30], "xor4")]),
             (30, 30, [("a", "x", 0, bits[30:60], "raw"), ("b", "x", 10, bits[:20], "xor4")]),
             (60, 20, [("a", "x", 0, bits[60:80], "constant")]),
             (80, 25, [("a", "x", 3, bits[:10], "xor4"), ("b", "x", 0, bits[40:65], "raw")])]
    for i, (first, n, chans) in enumerate(specs):
        p = tmp_path / f"s{i}.k2t"
        write_k2t_v2(p, n, chans, header={"segment": {"index": i, "first_frame": first}})
        seg.append(f"s{i}.k2t")
    t = k2t.read_any(tmp_path, seg)
    assert t.frame_count == 105
    for name in ("a", "b"):
        got, n = _cat(t.iter_bits(name, rows), 6)
        assert n == 105
        np.testing.assert_array_equal(got, t.full_bits(name))


def _old_skin(rows_full, index):
    """0.1.16's whole-array prop skin cache."""
    data = pose.fill_gaps(rows_full)
    pts = data.reshape(len(data), -1, 3)
    g = pts[:, index, :]
    return np.stack([g[..., 0], -g[..., 2], g[..., 1]], axis=-1).astype(np.float32)


def _skin(rows, index):
    """staging.skin_positions (staging.py needs bpy)."""
    g = np.asarray(rows).reshape(len(rows), -1, 3)[:, index, :]
    return np.stack([g[..., 0], -g[..., 2], g[..., 1]], axis=-1).astype(np.float32)


def _read_pc2(path):
    raw = path.read_bytes()
    magic, ver, points, start, rate, samples = struct.unpack_from("<12siiffi", raw)
    assert magic == b"POINTCACHE2\0" and ver == 1
    return np.frombuffer(raw, dtype="<f4", offset=32).reshape(samples, points, 3), start


def _played(cache, slot):
    return cache[slot]


def _looping_bits(frames, verts, seed=0, nan_rows=(), lead_nan=0):
    """A prop that holds, loops a short cycle and jumps: few distinct poses, some missing records."""
    rng = np.random.default_rng(seed)
    poses = rng.normal(size=(7, verts * 3)).astype(np.float32)
    poses[2, 4] = -0.0
    seq = []
    f = 0
    while len(seq) < frames:
        seq += [0] * 5 + [1, 2, 3, 4] * 3 + [5, 6, 5] + [3]
        f += 1
    seq = np.array(seq[:frames])
    rows = poses[seq].copy()
    for r in nan_rows:
        rows[r, 1] = np.nan
    rows[:lead_nan] = np.nan
    return rows.view(np.uint32)


@pytest.mark.parametrize("exact", [False, True])
@pytest.mark.parametrize("lead_nan,nan_rows", [(0, ()), (4, (17, 18, 40)), (0, (0, 1, 59))])
def test_skin_cache_plays_every_frame_bit_identical(tmp_path, exact, lead_nan, nan_rows):
    frames, verts = 60, 5
    bits = _looping_bits(frames, verts, nan_rows=nan_rows, lead_nan=lead_nan)
    index = np.array([4, 0, 2, 2, 1])
    want = _old_skin(bits.view(np.float32), index)

    def blocks():
        for at in range(0, frames, 7):
            yield at, bits[at:at + 7]

    path, slot, linear = pointcache.write_cache(
        blocks, lambda rows, f: _skin(rows, index),
        tmp_path / "cache", "prop.pc2", frames, 1.0, exact)
    cache, start = _read_pc2(path)
    assert start == 1.0
    np.testing.assert_array_equal(_played(cache, slot).view(np.uint32), want.view(np.uint32))
    assert len(cache) < frames  # deduplicated
    assert not list((tmp_path / "cache").glob("*.store")) and not list((tmp_path / "cache").glob("*.part"))
    # A blend between two frames reads two neighbouring rows holding those frames' poses.
    for f in np.nonzero(linear)[0]:
        assert slot[f + 1] == slot[f] + 1
        np.testing.assert_array_equal(cache[slot[f + 1]].view(np.uint32), want[f + 1].view(np.uint32))
    moving = np.nonzero((want[1:] != want[:-1]).any(axis=(1, 2)))[0]
    if exact:
        assert linear[moving].all()  # every change of pose blends, as the per-frame cache did
    else:
        assert len(cache) == len(np.unique(want.reshape(frames, -1).view(np.uint32), axis=0))


def test_all_nan_channel_passes_through(tmp_path):
    bits = np.full((6, 6), 0x7FC00000, dtype=np.uint32)
    bits[3] = 0xFFC00000
    idx = np.array([0, 1])
    path, slot, linear = pointcache.write_cache(lambda: iter([(0, bits[:4]), (4, bits[4:])]),
                                                lambda r, f: np.asarray(r).reshape(len(r), -1, 3)[:, idx, :].copy(),
                                                tmp_path, "n.pc2", 6)
    cache, _ = _read_pc2(path)
    want = pose.fill_gaps(bits.view(np.float32)).reshape(6, -1, 3)[:, idx, :]
    np.testing.assert_array_equal(cache[slot].view(np.uint32), want.view(np.uint32))


def test_identity_layout_keeps_plain_cache(tmp_path):
    rng = np.random.default_rng(1)
    rows = rng.normal(size=(30, 9)).astype(np.float32)
    path, slot, linear = pointcache.write_cache(lambda: iter([(0, rows.view(np.uint32))]),
                                                lambda r, f: np.asarray(r).reshape(len(r), -1, 3).copy(),
                                                tmp_path, "p.pc2", 30)
    assert pointcache.identity(slot) and linear[:-1].all()
    cache, _ = _read_pc2(path)
    np.testing.assert_array_equal(cache, rows.reshape(30, 3, 3))


def test_eval_keys_hit_every_frame():
    ids = np.array([0, 0, 0, 1, 2, 3, 1, 2, 3, 3, 3, 4, 0, 0])
    for exact in (False, True):
        order, slot, linear = pointcache.layout(ids, exact)
        np.testing.assert_array_equal(order[slot], ids)
        k, v, lin = pointcache.eval_keys(slot, linear)
        # Evaluate the keyed curve the way Blender does at whole frames: a key's own value, else the
        # held value of the key before (CONSTANT), else a blend (only between keyed frames here).
        for f in range(len(ids)):
            if f in k:
                assert v[list(k).index(f)] == slot[f]
            else:
                before = max(i for i in range(len(k)) if k[i] < f)
                assert not lin[before] and v[before] == slot[f]


def test_layout_exact_vs_compact_sizes():
    cycle = [1, 2, 3, 4, 5]
    ids = np.array([0] * 4 + cycle * 6 + [0] * 3 + cycle * 2)
    o1, s1, l1 = pointcache.layout(ids, False)
    o2, s2, l2 = pointcache.layout(ids, True)
    assert len(o1) == 6
    np.testing.assert_array_equal(o1[s1], ids)
    np.testing.assert_array_equal(o2[s2], ids)
    moving = np.nonzero(ids[1:] != ids[:-1])[0]
    assert l2[moving].all()
    assert len(o2) <= len(ids)


def _old_cloth(rows_full, place, index, to_obj):
    """0.1.16's whole-array cloth cache."""
    from kk2blender import space
    n = len(rows_full)
    verts = pose.fill_gaps(rows_full).reshape(n, -1, 3).astype(np.float64)
    homo = np.concatenate([verts @ space.UNITY_TO_BLENDER.T, np.ones(verts.shape[:2] + (1,))], axis=2)
    arm_space = np.einsum("fij,fvj->fvi", place, homo)[..., :3]
    pts = arm_space[:, index, :] @ to_obj[:3, :3].T + to_obj[:3, 3]
    return pts.astype(np.float32)


def test_cloth_positions_streamed_bit_identical(tmp_path):
    import importlib
    import sys
    import types
    # cloth.py imports bpy; the pure function under test doesn't use it.
    sys.modules.setdefault("bpy", types.ModuleType("bpy"))
    cloth = importlib.import_module("kk2blender.cloth")
    rng = np.random.default_rng(5)
    frames, verts = 41, 37
    rows = rng.normal(size=(frames, verts * 3)).astype(np.float32)
    rows[10:13] = rows[9]
    rows[20, 3] = np.nan
    place = rng.normal(size=(frames, 4, 4))
    place[:, 3] = [0, 0, 0, 1]
    index = rng.integers(0, verts, size=25)
    to_obj = rng.normal(size=(4, 4))
    want = _old_cloth(rows, place, index, to_obj)
    bits = rows.view(np.uint32)

    def blocks():
        for at in range(0, frames, 6):
            yield at, bits[at:at + 6]

    path, slot, linear = pointcache.write_cache(
        blocks, lambda r, f: cloth.cloth_positions(r, place[f], index, to_obj), tmp_path, "c.pc2", frames)
    cache, _ = _read_pc2(path)
    np.testing.assert_array_equal(cache[slot].view(np.uint32), want.view(np.uint32))


def test_finish_reorders_store(tmp_path):
    store = tmp_path / "s.store"
    rows = np.arange(4 * 2 * 3, dtype=np.float32).reshape(4, 2, 3)
    store.write_bytes(pointcache.pc2_header(2, 0) + rows.tobytes())
    samples = pointcache.Samples(np.array([0, 1, 2, 3]), 4, 2, store)
    out = pointcache.finish(samples, np.array([2, 0, 0, 3]), tmp_path / "o.pc2", 1.0)
    cache, _ = _read_pc2(out)
    np.testing.assert_array_equal(cache, rows[[2, 0, 0, 3]])
    assert not store.exists()


def test_iter_basis_matrices_one_bone_at_a_time_same_as_all_at_once():
    rng = np.random.default_rng(8)
    frames = 30
    names = ["root", "a", "b", "c", "d"]
    parents = {"root": None, "a": "root", "b": "a", "c": "b", "d": "root"}
    ml = {}
    for n in names:
        m = np.eye(4)
        m[:3, :3] = np.linalg.qr(rng.normal(size=(3, 3)))[0]
        m[:3, 3] = rng.normal(size=3)
        ml[n] = m
    posed = {}
    for n in ("a", "c", "d"):  # "root" and "b" unbaked
        p = np.tile(np.eye(4), (frames, 1, 1))
        p[:, :3, :3] = np.linalg.qr(rng.normal(size=(3, 3)))[0]
        p[:, :3, 3] = rng.normal(size=(frames, 3))
        posed[n] = p
    whole = pose.basis_matrices(posed, parents, ml, frames)
    streamed = list(pose.iter_basis_matrices(posed, parents, ml, frames))
    assert [n for n, _ in streamed] == list(whole)
    for n, m in streamed:
        np.testing.assert_array_equal(m, whole[n])


def test_cache_path_is_absolute(tmp_path, monkeypatch):
    """A folder given relative to the working directory still yields an absolute cache path."""
    monkeypatch.chdir(tmp_path)
    bits = np.arange(12, dtype=np.float32).reshape(4, 3).view(np.uint32)
    path, slot, linear = pointcache.write_cache(lambda: iter([(0, bits)]),
                                                lambda r, f: np.asarray(r).reshape(len(r), -1, 3).copy(),
                                                "rel/cache", "a.pc2", 4)
    assert path.is_absolute() and path == tmp_path / "rel" / "cache" / "a.pc2" and path.is_file()


def test_open_folder_path_is_absolute(tmp_path, monkeypatch):
    """An export folder given relative to the working directory is opened by its absolute path."""
    from kk2blender import scenefile
    with pytest.raises(scenefile.ExportFolderError) as e:
        monkeypatch.chdir(tmp_path)
        (tmp_path / "exp").mkdir()
        scenefile.open_folder("exp")
    assert str(tmp_path / "exp") in str(e.value)
