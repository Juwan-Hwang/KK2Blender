"""kk2b-rerender: frame lists in frames/seconds, chunk planning, the chunk scene trim, mp4 header read."""
import importlib.util
import json
import struct
import sys
from pathlib import Path

import pytest

from kk2blender import framespec
from kk2blender.framespec import FrameSpecError

ROOT = Path(__file__).resolve().parents[2]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_frames_and_seconds():
    assert framespec.parse("40-50", 30) == [(40, 50)]
    # 80 s up to 84 s = the 120 frames shown in that time
    assert framespec.parse("80s-84s", 30) == [(2401, 2520)]
    assert framespec.parse("80-84", 30, seconds=True) == [(2401, 2520)]
    assert framespec.parse("1:20-1:24", 30) == [(2401, 2520)]
    assert framespec.parse("0s-1s", 30) == [(1, 30)]
    assert framespec.parse("80s", 30) == [(2401, 2401)]
    assert framespec.parse("80.5s-81s", 30) == [(2416, 2430)]
    assert framespec.parse("0:01:00", 24) == [(1441, 1441)]


def test_lists_merge_and_clip():
    assert framespec.parse("60-70, 40-50 45-55;100", 30) == [(40, 55), (60, 70), (100, 100)]
    assert framespec.parse("51-60,40-50", 30) == [(40, 60)]  # touching ranges join
    assert framespec.parse("2400-", 30, total=18750) == [(2400, 18750)]
    assert framespec.parse("80s-", 30, total=18750) == [(2401, 18750)]
    assert framespec.parse("100-999", 30, total=120) == [(100, 120)]
    assert framespec.text([(40, 50), (60, 60)]) == "40-50,60"
    assert framespec.count([(40, 50), (60, 60)]) == 12


@pytest.mark.parametrize("bad", ["", "x", "50-40", "0-10", "1-2-3", "-5", "10.5", "1:x", "5-"])
def test_bad_lists(bad):
    with pytest.raises(FrameSpecError):
        framespec.parse(bad, 30)


def test_past_the_end():
    with pytest.raises(FrameSpecError):
        framespec.parse("200-300", 30, total=120)


def test_by_chunk():
    # chunks of 40 over a 120-frame clip; frames 40-50 touch chunk 0 (its last frame) and chunk 1
    plan = framespec.by_chunk([(40, 50)], 40, 120)
    assert plan == [(0, 1, 40, [(40, 40)], False), (1, 41, 80, [(1, 10)], False)]
    # --from 70: chunk 1 partly, chunk 2 whole
    plan = framespec.by_chunk(framespec.parse("70-", 30, total=120), 40, 120)
    assert plan == [(1, 41, 80, [(30, 40)], False), (2, 81, 120, [(1, 40)], True)]
    # a short last chunk is whole when covered to the clip's end
    plan = framespec.by_chunk([(1801, 1850)], 900, 1850)
    assert plan == [(2, 1801, 1850, [(1, 50)], True)]
    # the queue's 900-frame chunks: 80 s-84 s is inside s002
    plan = framespec.by_chunk(framespec.parse("80-84", 30, 18750, seconds=True), 900, 18750)
    assert plan == [(2, 1801, 2700, [(601, 720)], False)]


def test_cli_prints_board_form():
    import subprocess
    cli = str(ROOT / "blender_addon" / "kk2blender" / "framespec.py")
    out = subprocess.run([sys.executable, cli, "80s-84s,10", "30", "18750"], capture_output=True, text=True)
    assert out.stdout.strip() == "10,2401-2520"
    out = subprocess.run([sys.executable, cli, "80-84", "30", "18750", "1"], capture_output=True, text=True)
    assert out.stdout.strip() == "2401-2520"
    assert subprocess.run([sys.executable, cli, "nope", "30"], capture_output=True).returncode == 2


def test_make_chunk_scene():
    mcs = _load("make_chunk_scene", ROOT / "tools" / "board" / "make_chunk_scene.py")
    d = {"characters": [{"tracks": ["tracks/c00.s000.k2t", "tracks/c00.s001.k2t"]}],
         "bake": {"fps": 30, "frame_count": 1000, "duration": 33.3,
                  "segments": {"frames": 900, "count": 2, "resumed_at_frame": None, "pre_roll_frames": None},
                  "tracks": {"scene": ["tracks/scene.s000.k2t", "tracks/scene.s001.k2t"], "x": "tracks/x.k2t"}}}
    out = mcs.trim_scene(json.loads(json.dumps(d)), 1, 100)
    assert out["characters"][0]["tracks"] == ["tracks/c00.s001.k2t"]
    assert out["bake"]["tracks"]["scene"] == ["tracks/scene.s001.k2t"]
    assert out["bake"]["tracks"]["x"] == "tracks/x.k2t"
    assert out["bake"]["frame_count"] == 100 and out["bake"]["segments"]["count"] == 1


def test_rerender_plan_dry_run(tmp_path, monkeypatch, capsys):
    rr = _load("kk2b_rerender", ROOT / "tools" / "board" / "kk2b_rerender.py")
    exp = tmp_path / "kk2b_test"
    exp.mkdir()
    (exp / "scene.json").write_text(json.dumps({"bake": {"fps": 30, "frame_count": 3000,
                                                         "segments": {"frames": 900, "count": 3}, "tracks": {}}}))
    chunks = tmp_path / "chunks"
    chunks.mkdir()
    for c in range(4):
        (chunks / f"s{c:03d}.mp4").write_bytes(b"x")
    assert rr.main([str(exp), "--time", "80-84", "--chunks", str(chunks), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "s002.mp4  frames 1801-2700: patch frames 2401-2520" in out
    assert rr.main([str(exp), "--from", "2400", "--chunks", str(chunks), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "s002.mp4  frames 1801-2700: patch frames 2400-2700" in out
    assert "s003.mp4  frames 2701-3000: render whole (replaces the old one)" in out
    (chunks / "s003.mp4").unlink()
    assert rr.main([str(exp), "--from", "2400", "--chunks", str(chunks), "--dry-run"]) == 0
    assert "s003.mp4  frames 2701-3000: render whole (new)" in capsys.readouterr().out
    with pytest.raises(rr.Fail):  # nothing to patch into
        rr.main([str(exp), "--frames", "2800", "--chunks", str(chunks), "--dry-run"])


def test_x264_args_follow_the_chunk():
    rr = _load("kk2b_rerender2", ROOT / "tools" / "board" / "kk2b_rerender.py")
    info = {"pix": "yuv420p", "range": "tv", "matrix": "bt709", "primaries": "bt709", "trc": "bt709",
            "x264": {"crf": "20.0", "keyint": "18", "keyint_min": "1", "bframes": "0", "ref": "3", "rc_lookahead": "18"}}
    args = rr.x264_args(info)
    assert args[args.index("-crf") + 1] == "20.0"
    params = args[args.index("-x264-params") + 1]
    assert "keyint=18" in params and "bframes=0" in params and "min-keyint=1" in params
    assert args[args.index("-colorspace") + 1] == "bt709" and args[args.index("-color_range") + 1] == "tv"


def test_avcc_read(tmp_path):
    rr = _load("kk2b_rerender3", ROOT / "tools" / "board" / "kk2b_rerender.py")
    payload = b"\x01\x64\x00\x28\xff"
    box = struct.pack(">I", 8 + len(payload)) + b"avcC" + payload
    p = tmp_path / "a.mp4"
    p.write_bytes(b"\0" * 10 + box + b"\0" * 4)
    assert rr.avcc(p) == payload
