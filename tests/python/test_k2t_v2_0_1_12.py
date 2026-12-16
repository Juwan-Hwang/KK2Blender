"""Track format 2 (exporter 0.1.10): lossless constant/xor4 channels and segmented tracks."""

import json
import os
from pathlib import Path

import numpy as np
import pytest

from conftest import write_k2t, write_k2t_v2, xor4_encode
from kk2blender import k2t, scenefile

SAMPLES = Path(os.environ.get("K2T_SAMPLE_DIR", "/tmp/k2t")) / "segments"


def tricky_bits(count, width, seed=0):
    """Signed zeros, NaN payloads, infinities, subnormals, smooth motion, random bit patterns."""
    rng = np.random.default_rng(seed)
    f = np.arange(count)[:, None]
    c = np.arange(width)[None, :]
    smooth = np.sin(f * 0.01 + c).astype(np.float32).view(np.uint32)
    choices = [
        smooth,
        np.where(f % 5 == 0, 0x80000000, 0).astype(np.uint32) + 0 * c,
        (0x7FC00000 | (f % 3)).astype(np.uint32) + 0 * c,
        np.where(f % 2 == 0, 0x7F800000, 0xFF800000).astype(np.uint32) + 0 * c,
        (1 + f % 4).astype(np.uint32) + 0 * c,
        rng.integers(0, 2**32, size=(count, width), dtype=np.uint64).astype(np.uint32),
        (np.float32(1.0) + f.astype(np.float32) * np.float32(1e-7)).view(np.uint32) + 0 * c,
    ]
    kind = (c + f // 7) % len(choices)
    out = np.zeros((count, width), dtype=np.uint32)
    for i, ch in enumerate(choices):
        out = np.where(kind == i, ch, out)
    return out


@pytest.mark.parametrize("width", [1, 3, 12, 37, 5000])
@pytest.mark.parametrize("encoding", ["raw", "xor4"])
def test_channels_read_back_bit_identical(tmp_path, width, encoding):
    count = 9 if width > 1000 else 400
    bits = tricky_bits(count, width, seed=width)
    p = tmp_path / "t.k2t"
    write_k2t_v2(p, count, [("c", "x", 0, bits, encoding)])
    t = k2t.read(p)
    np.testing.assert_array_equal(t.bits("c"), bits)
    np.testing.assert_array_equal(t.full("c").view(np.uint32), bits)


def test_xor4_chunks_and_raw_fallback(tmp_path):
    bits = tricky_bits(100, 12, seed=1)
    # Several small chunks, so the reference record carries over between chunks.
    blob = xor4_encode(bits, chunk_records=7)
    from kk2blender.k2t import _xor4_decode
    np.testing.assert_array_equal(_xor4_decode(blob, 0, 100, 12), bits)
    noise = (np.random.default_rng(3).integers(0, 2**32, size=(50, 16), dtype=np.uint64) | 0x01010101).astype(np.uint32)
    blob = xor4_encode(noise)
    assert len(blob) == 8 + 50 * 16 * 4  # stored raw: smaller than its planes
    np.testing.assert_array_equal(_xor4_decode(blob, 0, 50, 16), noise)


def test_constant_late_and_padding(tmp_path):
    p = tmp_path / "a.k2t"
    still = np.tile(np.array([[1.0, -0.0]], dtype=np.float32).view(np.uint32), (6, 1))
    write_k2t_v2(p, 10, [("still", "x", 0, np.vstack([still, still[:4]]), "constant"),
                         ("late", "x", 4, tricky_bits(6, 2), "xor4")], header={"subject": "test"})
    t = k2t.read(p)
    assert t.version == 2 and t.header["subject"] == "test"
    np.testing.assert_array_equal(t.full("still").view(np.uint32), np.vstack([still, still[:4]]))
    late = t.full("late")
    assert np.isnan(late[:4]).all()
    np.testing.assert_array_equal(late[4:].view(np.uint32), tricky_bits(6, 2))


def test_unfinished_v2_file_is_rejected(tmp_path):
    p = tmp_path / "u.k2t"
    write_k2t_v2(p, 3, [("a", "x", 0, tricky_bits(3, 2), "raw")])
    data = bytearray(p.read_bytes())
    data[8:16] = b"\0" * 8
    p.write_bytes(bytes(data))
    with pytest.raises(k2t.TrackFileError, match="wasn't finished"):
        k2t.read(p)


def test_format_one_still_reads(tmp_path):
    p = tmp_path / "old.k2t"
    write_k2t(p, 3, [("a", "x", 0, np.array([[1.0], [2.0], [3.0]]), False)])
    t = k2t.read(p)
    assert t.version == 1
    np.testing.assert_array_equal(t.full("a")[:, 0], [1, 2, 3])


def _segments(tmp_path, sizes, recorder):
    """Writes segment files as the plugin does: channel absent from a segment it had no records in."""
    paths, at = [], 0
    for i, n in enumerate(sizes):
        chans = recorder(at, n)
        p = tmp_path / f"c00.s{i:03d}.k2t"
        write_k2t_v2(p, n, chans, header={"subject": "character", "segment": {"index": i, "first_frame": at, "frames": n},
                                          "renderers": {f"r{i}": {"name": f"r{i}"}}, "layout": i})
        paths.append(p.name)
        at += n
    return paths


def test_segments_join(tmp_path):
    whole_a = tricky_bits(30, 12, seed=5)
    late = tricky_bits(30, 2, seed=6)

    def rec(at, n):
        chans = [("bone:a", "matrix", 0, whole_a[at:at + n], "xor4")]
        if at + n > 12:  # "late" starts at frame 12, in the second segment (10..19)
            s = max(0, 12 - at)
            chans.append(("late", "x", s, late[at + s:at + n], "raw"))
        if at == 0:  # "early" exists only in the first segment
            chans.append(("early", "x", 0, np.full((n, 1), 0x3F800000, dtype=np.uint32), "constant"))
        return chans

    names = _segments(tmp_path, [10, 10, 10], rec)
    t = k2t.read_any(tmp_path, names)
    assert isinstance(t, k2t.SegmentedTrack)
    assert t.frame_count == 30
    np.testing.assert_array_equal(t.full("bone:a").view(np.uint32), whole_a)
    full_late = t.full("late")
    assert np.isnan(full_late[:12]).all()
    np.testing.assert_array_equal(full_late[12:].view(np.uint32), late[12:])
    early = t.full_bits("early")
    np.testing.assert_array_equal(early[:10, 0], 0x3F800000)
    assert (early[10:, 0] == k2t.PAD_BITS).all()  # padding, as one whole file would hold
    np.testing.assert_array_equal(t.present("early"), [True] * 10 + [False] * 20)
    # Headers: dictionaries merged, later values win.
    assert set(t.header["renderers"]) == {"r0", "r1", "r2"}
    assert t.header["layout"] == 2
    assert t.channels["late"].start == 12


def test_segments_out_of_order_are_rejected(tmp_path):
    names = _segments(tmp_path, [5, 5], lambda at, n: [("a", "x", 0, tricky_bits(n, 1), "raw")])
    with pytest.raises(k2t.TrackFileError):
        k2t.read_any(tmp_path, list(reversed(names)))


def test_scenefile_reads_segmented_tracks(tmp_path):
    names = _segments(tmp_path / "tracks" if (tmp_path / "tracks").mkdir() is None else None, [4, 3],
                      lambda at, n: [("time", "seconds", 0, (np.arange(at, at + n, dtype=np.float32)[:, None] / 30).view(np.uint32), "raw")])
    names = ["tracks/" + n for n in names]
    scene = {"format": "kk2blender-scene", "version": 2, "complete": True, "characters": [],
             "bake": {"fps": 30, "frame_count": 7, "tracks": {"time": names}}}
    (tmp_path / "scene.json").write_text(json.dumps(scene))
    folder = scenefile.open_folder(tmp_path)
    assert folder.time.frame_count == 7
    np.testing.assert_allclose(folder.time.full("time")[:, 0], np.arange(7) / 30, rtol=1e-6)


def _need_samples():
    if not (SAMPLES / "xor4.whole.k2t").exists():
        pytest.skip("no segment samples from the C# tests (run them with K2T_SAMPLE_DIR)")


@pytest.mark.parametrize("tag", ["raw", "xor4"])
def test_plugin_segments_equal_plugin_whole_file(tag):
    """The C# writer's segments, joined here, read bit for bit like its one-file recording."""
    _need_samples()
    whole = k2t.read(SAMPLES / f"{tag}.whole.k2t")
    parts = sorted(p.name for p in SAMPLES.glob(f"{tag}.s*.k2t"))
    assert len(parts) == 6
    joined = k2t.read_any(SAMPLES, parts)
    assert joined.frame_count == whole.frame_count == 41
    assert set(joined.names()) == set(whole.names())
    for name in whole.names():
        a = whole.full(name).view(np.uint32)
        b = joined.full(name).view(np.uint32)
        np.testing.assert_array_equal(a, b, err_msg=name)
    assert set(joined.header["renderers"]) == {f"r{i}" for i in range(6)}


def test_plugin_raw_and_xor4_are_the_same_bits():
    _need_samples()
    a = k2t.read(SAMPLES / "raw.whole.k2t")
    b = k2t.read(SAMPLES / "xor4.whole.k2t")
    assert any(c.encoding == "xor4" for c in b.channels.values())
    for name in a.names():
        np.testing.assert_array_equal(a.full(name).view(np.uint32), b.full(name).view(np.uint32), err_msg=name)


def test_plugin_tricky_channel_matches_its_source_bytes():
    _need_samples()
    t = k2t.read(SAMPLES / "tricky.k2t")
    expected = np.frombuffer((SAMPLES / "tricky.bin").read_bytes(), dtype="<u4").reshape(50, 37)
    np.testing.assert_array_equal(t.bits("tricky"), expected)
    assert t.full("tricky").tobytes() == expected.tobytes()
