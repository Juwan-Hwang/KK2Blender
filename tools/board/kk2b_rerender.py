#!/usr/bin/env python3
"""kk2b-rerender (WSL): re-render chosen frames of a chunked board render and patch them in, or render
from a frame/time to the end, keeping the chunks already done.

    kk2b-rerender <export_name | newest | export folder> --frames LIST [options]
    kk2b-rerender <export ...> --time LIST [options]
    kk2b-rerender <export ...> --from X [--to Y] [options]
    kk2b-rerender <export ...> --join            (only join the chunks into the full video)

  LIST        frames "2400-2520,3000" or times "80s-84s,1:20-1:25"; --time reads plain numbers as seconds
              ("80-84" = 80 s up to 84 s). A time means the frame shown then (80s = frame 2401 at 30 fps); a
              range ending at a time stops before it (80s-84s = frames 2401-2520, exactly 4 s).
  --from X    from frame/time X to the end of the clip (or to --to Y): resume a render.

The chunk queue (/root/kk2b_unity_queue_gradingoff.sh) renders an export in chunks of one export segment
(900 frames = 30 s): E:\\KK2Blender\\renders\\unity_chunks_gradingoff\\<export>\\s000.mp4, s001.mp4, ...
For every chunk the frames touch:
  - all of its frames (or every chunk after --from's first one): it is rendered whole, exactly as the
    queue does it (staged segment, import, Blender's H.264 encode with that chunk's slice of the sound);
  - only some frames: just those are rendered and passed through the same Blender encode as the chunk
    (losslessly, so their colours match the frames around them), then spliced into the existing chunk: the
    chunk is decoded, the new frames replace the old ones at the same positions, the video is encoded again
    with the chunk's own x264 settings (read from the file) and its audio stream is copied unchanged.
Chunks encoded before 2026-12-29 went through a second (AgX) view transform and are greyer than chunks
made now (the encode is a colour pass-through since then): re-render such chunks whole, don't patch frames in.
Chunks the frames don't touch are not touched (byte-identical). The old chunk is kept in
<chunks>/backup/sNNN.<date>.mp4. When every chunk of the clip exists, they are joined into
<chunks>/<export>_full.mp4 (video copied, no re-encode; the whole timeline's sound mixed again by
tools/audio_mix.py and encoded AAC 192k), frame count checked.

Options (defaults = what the chunk queue uses):
  --chunks DIR        chunk folder (default E:\\KK2Blender\\renders\\unity_chunks_gradingoff\\<export>)
  --chunk-frames N    frames per chunk (default: the export's segment length, 900)
  --length N          treat the clip as N frames long (default: the export's frame count)
  --reimport          import the segment again even when the board's blend for it is up to date
  --res N             output height (default 1080)
  --lighting P        lighting preset (default studio)
  --grading on|off    colour grading / bloom (default off)
  --samples N         render samples (default: the import's)
  --engine eevee|cycles
  --export-text       subtitles from the export's own pictures (default: a Blender font, as the queue)
  --no-concat         don't join the chunks into <export>_full.mp4
  --final PATH        where the joined video goes
  --dry-run           print the plan only
It refuses to run while the chunk queue or another render runs on the board. The board's LLM service
(seppia-serve) is stopped while it renders and always started again afterwards.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shlex
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parents[1] / "blender_addon" / "kk2blender"
if "kk2blender" not in sys.modules:  # the add-on's pure modules, without its Blender parts
    pkg = types.ModuleType("kk2blender")
    pkg.__path__ = [str(PKG)]
    sys.modules["kk2blender"] = pkg
from kk2blender import framespec  # noqa: E402

EXPORTS = Path("/mnt/e/Koikatu/UserData/kk2blender")
CHUNKS_ROOT = Path("/mnt/e/KK2Blender/renders/unity_chunks_gradingoff")
QUEUE_LOCK = "/tmp/kk2b_unity_queue_gradingoff.lock"
LOCK = "/tmp/kk2b_rerender.lock"
SSH_KEY = "/root/.ssh/id_ed25519_iecu"
BOARD_HOST = "root@192.168.5.200"
SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=30", "-o", "ServerAliveInterval=15",
            "-o", "ServerAliveCountMax=20", "-i", SSH_KEY]
BROOT = "/var/lib/kk2b-render"
BOARD_TOOL = f"{BROOT}/bin/kk2b-rerender"
FFMPEG_CANDIDATES = [os.environ.get("KK2B_FFMPEG", ""), "/root/kk2b_tools/ffmpeg", shutil.which("ffmpeg") or ""]
AUDIO_MIX = HERE.parent / "audio_mix.py"


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


class Fail(Exception):
    pass


# ---------- board ----------

def ssh(cmd: str, check=True, capture=False, stdin=None, stdout=None):
    p = subprocess.run(["ssh", *SSH_OPTS, BOARD_HOST, cmd], check=False, text=stdout is None and stdin is None,
                       stdin=stdin, stdout=stdout if stdout is not None else (subprocess.PIPE if capture else None))
    if check and p.returncode != 0:
        raise Fail(f"board command failed ({p.returncode}): {cmd[:200]}")
    return p.stdout.strip() if capture and stdout is None else p.returncode


def scp_to(local, remote):
    subprocess.run(["scp", *SSH_OPTS, str(local), f"{BOARD_HOST}:{remote}"], check=True)


def scp_from(remote, local):
    subprocess.run(["scp", *SSH_OPTS, f"{BOARD_HOST}:{remote}", str(local)], check=True)


def board_busy() -> str:
    out = ssh("pgrep -af 'kk2b_render_chunk|kk2b-try30|blender' | grep -v pgrep || true", capture=True)
    return out


# ---------- video (ffmpeg on WSL) ----------

def ffmpeg_bin() -> str:
    for c in FFMPEG_CANDIDATES:
        if c and os.access(c, os.X_OK):
            return c
    raise Fail("no ffmpeg: put one at /root/kk2b_tools/ffmpeg (see docs/rendering-guide.zh-CN.md) or set KK2B_FFMPEG")


def probe(ff: str, path: Path) -> dict:
    """Size, fps, timescale, colour tags and x264 options of a chunk mp4 (ffmpeg -i text + the x264 SEI)."""
    p = subprocess.run([ff, "-hide_banner", "-i", str(path)], capture_output=True, text=True)
    t = p.stderr
    v = re.search(r"Stream #\d+:\d+(?:\[(0x[0-9a-f]+)\])?.*Video: h264.*?, (yuv\w+)(?:\(([^)]*)\))?, (\d+)x(\d+).*?, ([\d.]+) fps.*?, (\d+) tbn", t)
    if not v:
        raise Fail(f"{path}: not an H.264 video ({t[-300:]})")
    tags = [x.strip() for x in (v.group(3) or "").split(",")]
    rng = next((x for x in tags if x in ("tv", "pc")), "tv")
    space = next((x for x in tags if x not in ("tv", "pc", "progressive", "top first", "bottom first")), "")
    prim = trc = mat = space
    if "/" in space:
        mat, prim, trc = (space.split("/") + ["", ""])[:3]
    sar = re.search(r"\[SAR (\d+):(\d+) DAR", v.group(0))
    head = path.read_bytes()[:4 << 20]
    m = re.search(rb"x264 - core \d+.*?options: ([^\x00]*)", head)
    x264 = {}
    if m:
        for kv in m.group(1).decode(errors="replace").split():
            k, _, val = kv.partition("=")
            x264[k] = val
    return {"id": v.group(1), "pix": v.group(2), "w": int(v.group(4)), "h": int(v.group(5)), "fps": v.group(6),
            "tbn": int(v.group(7)), "range": rng, "matrix": mat, "primaries": prim, "trc": trc,
            "audio": "Audio:" in t, "x264": x264, "sar": f"{sar.group(1)}:{sar.group(2)}" if sar else None}


def x264_args(info: dict) -> list:
    """libx264 settings that reproduce the chunk's own encode (Blender: crf 20, keyint 18, no B-frames)."""
    x = info["x264"]
    crf = x.get("crf", "20.0")
    params = {"keyint": x.get("keyint", "18"), "min-keyint": x.get("keyint_min", "1"), "bframes": x.get("bframes", "0"),
              "ref": x.get("ref", "3"), "rc-lookahead": x.get("rc_lookahead", "18"), "scenecut": x.get("scenecut", "40"),
              "weightp": x.get("weightp", "2"), "subme": x.get("subme", "7"), "me": x.get("me", "hex"),
              "trellis": x.get("trellis", "1"), "aq-mode": x.get("aq", "1:1.00").split(":")[0]}
    if x.get("mbtree") == "0":
        params["mbtree"] = "0"
    args = ["-c:v", "libx264", "-preset", "medium", "-crf", crf,
            "-x264-params", ":".join(f"{k}={v}" for k, v in params.items()), "-pix_fmt", info["pix"]]
    for opt, key in (("-colorspace", "matrix"), ("-color_primaries", "primaries"), ("-color_trc", "trc")):
        if info[key] and info[key] != "unknown":
            args += [opt, info[key]]
    args += ["-color_range", info["range"]]
    if info.get("sar"):  # Blender writes the pixel aspect into the header; the joined video needs equal headers
        args += ["-vf", "setsar=" + info["sar"].replace(":", "/")]
    return args


def count_frames(ff: str, path: Path) -> int:
    """Video frames (packets) in the file, without decoding."""
    p = subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-i", str(path), "-map", "0:v:0", "-c", "copy",
                        "-f", "framecrc", "-"], capture_output=True, text=True)
    if p.returncode != 0:
        raise Fail(f"can't read {path}: {p.stderr.strip()[-200:]}")
    return sum(1 for line in p.stdout.splitlines() if line and not line.startswith("#"))


def stream_md5(ff: str, path: Path, sel: str) -> str:
    p = subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-i", str(path), "-map", sel, "-c", "copy",
                        "-f", "md5", "-"], capture_output=True, text=True)
    return p.stdout.strip()


def avcc(path: Path) -> bytes:
    """The H.264 decoder config (SPS/PPS) stored in an mp4: chunks joined without re-encoding need equal ones."""
    data = path.read_bytes()
    i = data.find(b"avcC")
    if i < 4:
        return b""
    size = struct.unpack(">I", data[i - 4:i])[0]
    return data[i + 4:i - 4 + size]


def decode_raw(ff: str, video: Path, dest: Path, w: int, h: int) -> int:
    """Decode video to raw yuv420p frames in dest; returns the frame count."""
    subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-y", "-i", str(video), "-map", "0:v:0",
                    "-vf", f"scale={w}:{h},format=yuv420p", "-f", "rawvideo", str(dest)], check=True)
    return dest.stat().st_size // (w * h * 3 // 2)


def splice(ff: str, old: Path, new_raw: Path, slots: dict, frames: int, dest: Path):
    """Write dest = old with frames replaced (slots: chunk frame index0 -> frame number in new_raw, raw yuv420p
    at old's size), encoded again like old, old's audio stream copied."""
    info = probe(ff, old)
    w, h = info["w"], info["h"]
    if info["pix"] != "yuv420p":
        raise Fail(f"{old}: {info['pix']} (expected yuv420p)")
    fsize = w * h * 3 // 2
    dec = subprocess.Popen([ff, "-hide_banner", "-loglevel", "error", "-i", str(old), "-map", "0:v:0",
                            "-f", "rawvideo", "-pix_fmt", "yuv420p", "-"], stdout=subprocess.PIPE)
    enc_cmd = [ff, "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "yuv420p",
               "-s", f"{w}x{h}", "-framerate", info["fps"], "-i", "-", "-i", str(old), "-map", "0:v:0"]
    if info["audio"]:
        enc_cmd += ["-map", "1:a:0", "-c:a", "copy"]
    enc_cmd += x264_args(info) + ["-video_track_timescale", str(info["tbn"]), "-map_metadata", "-1", "-f", "mp4", str(dest)]
    enc = subprocess.Popen(enc_cmd, stdin=subprocess.PIPE)
    n_in = 0
    try:
        with open(new_raw, "rb") as fn:
            while True:
                buf = dec.stdout.read(fsize)
                if not buf:
                    break
                if len(buf) != fsize:
                    raise Fail(f"{old}: short frame {n_in}")
                if n_in in slots:
                    fn.seek(slots[n_in] * fsize)
                    buf = fn.read(fsize)
                    if len(buf) != fsize:
                        raise Fail("the new frames ran out")
                enc.stdin.write(buf)
                n_in += 1
        enc.stdin.close()
    except BrokenPipeError:
        dec.kill()  # the encoder stopped: its error is printed above
    if dec.wait() != 0 or enc.wait() != 0:
        raise Fail(f"ffmpeg failed patching {old}")
    if n_in != frames:
        raise Fail(f"{old} has {n_in} frames, expected {frames}: not patched")
    if max(slots) >= n_in:
        raise Fail(f"frame {max(slots)} is past the end of {old}")


# ---------- the plan ----------

def find_export(target: str) -> Path:
    if target == "newest":
        cands = sorted((p for p in EXPORTS.glob("kk2b_*") if (p / "scene.json").is_file()), key=lambda p: p.stat().st_mtime)
        if not cands:
            raise Fail(f"no export in {EXPORTS}")
        return cands[-1]
    p = Path(target)
    if not (p / "scene.json").is_file():
        p = EXPORTS / target
    if not (p / "scene.json").is_file():
        raise Fail(f"no export {target} (looked in {EXPORTS})")
    return p


def main(argv=None):
    ap = argparse.ArgumentParser(prog="kk2b-rerender", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("export")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--join", action="store_true")
    g.add_argument("--frames")
    g.add_argument("--time")
    g.add_argument("--from", dest="start")
    ap.add_argument("--to")
    ap.add_argument("--chunks")
    ap.add_argument("--chunk-frames", type=int)
    ap.add_argument("--length", type=int)
    ap.add_argument("--reimport", action="store_true")
    ap.add_argument("--res", type=int, default=1080)
    ap.add_argument("--lighting", default="studio")
    ap.add_argument("--grading", choices=("on", "off"), default="off")
    ap.add_argument("--samples", type=int)
    ap.add_argument("--engine", choices=("eevee", "cycles"))
    ap.add_argument("--export-text", action="store_true")
    ap.add_argument("--no-concat", action="store_true")
    ap.add_argument("--final")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    if a.to and not a.start:
        ap.error("--to goes with --from")

    src = find_export(a.export)
    job = src.name
    scene = json.load(open(src / "scene.json"))
    bake = scene["bake"]
    fps = float(bake["fps"])
    total = int(bake["frame_count"])
    seg_frames = int((bake.get("segments") or {}).get("frames") or total)
    if a.length:
        if not 1 <= a.length <= total:
            raise Fail(f"--length must be 1-{total}")
        total = a.length
    chunk_frames = a.chunk_frames or seg_frames
    if seg_frames % chunk_frames:
        raise Fail(f"chunks of {chunk_frames} frames don't fit the export's {seg_frames}-frame segments")
    chunks_dir = Path(a.chunks) if a.chunks else CHUNKS_ROOT / job
    nchunks = (total + chunk_frames - 1) // chunk_frames
    final = Path(a.final) if a.final else chunks_dir / f"{job}_full.mp4"
    if a.join:
        print(f"export      {src} ({total} frames at {fps:g} fps, chunks of {chunk_frames})")
        print(f"join        {nchunks} chunks in {chunks_dir} -> {final}")
        if a.dry_run:
            return 0
        tmp = Path(tempfile.mkdtemp(prefix=f"kk2b_rr_{job}_", dir=os.environ.get("TMPDIR", "/tmp")))
        ok = concat(ffmpeg_bin(), src, chunks_dir, nchunks, chunk_frames, total, fps, final, tmp)
        shutil.rmtree(tmp, ignore_errors=True)
        return 0 if ok else 1
    if a.start:
        spec, seconds = f"{a.start}-{a.to or ''}", False
    else:
        spec, seconds = (a.frames, False) if a.frames else (a.time, True)
    ranges = framespec.parse(spec, fps, total, seconds)
    plan = framespec.by_chunk(ranges, chunk_frames, total)
    work = []
    for c, c_first, c_last, loc, whole in plan:
        path = chunks_dir / f"s{c:03d}.mp4"
        exists = path.is_file() and path.stat().st_size > 0
        if not exists and not whole:
            raise Fail(f"{path.name} doesn't exist yet, so frames can't be patched into it; "
                       f"render it whole (--from {c_first}) or wait for the queue")
        seg = (c_first - 1) // seg_frames
        seg_first = seg * seg_frames + 1
        seg_len = min(seg_frames, int(bake["frame_count"]) - seg * seg_frames)
        work.append(dict(c=c, first=c_first, last=c_last, loc=loc, whole=whole, path=path, exists=exists,
                         seg=seg, seg_first=seg_first, seg_len=seg_len))

    print(f"export      {src} ({total} frames at {fps:g} fps, segments of {seg_frames}, chunks of {chunk_frames})")
    print(f"frames      {framespec.text(ranges)} ({framespec.count(ranges)} frames"
          f" = {(ranges[0][0] - 1) / fps:.2f}s-{ranges[-1][1] / fps:.2f}s)")
    print(f"chunks      {chunks_dir}")
    for w in work:
        what = "render whole" + (" (replaces the old one)" if w["exists"] else " (new)") if w["whole"] else \
            "patch frames " + framespec.text([(a_ + w["first"] - 1, b_ + w["first"] - 1) for a_, b_ in w["loc"]])
        print(f"  s{w['c']:03d}.mp4  frames {w['first']}-{w['last']}: {what}")
    print(f"settings    {a.res}p, lighting {a.lighting}, grading {a.grading}"
          f"{', samples %d' % a.samples if a.samples else ''}{', engine ' + a.engine if a.engine else ''}"
          f"{', reimport' if a.reimport else ''}")
    print(f"final       {'(not joined)' if a.no_concat else final} once all {nchunks} chunks exist")
    if a.dry_run:
        return 0

    ff = ffmpeg_bin()
    import fcntl
    lock = open(LOCK, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise Fail("another kk2b-rerender is running")
    try:
        q = open(QUEUE_LOCK, "a")
        fcntl.flock(q, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(q, fcntl.LOCK_UN)
        q.close()
    except OSError:
        raise Fail("the chunk queue is running (it holds /tmp/kk2b_unity_queue_gradingoff.lock): wait or stop it first")
    busy = board_busy()
    if busy:
        raise Fail("the board is busy rendering:\n" + busy)

    bexp = f"{BROOT}/work_rerender/{job}"
    bout = f"{BROOT}/out_rerender_{job}"
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    tmp = Path(tempfile.mkdtemp(prefix=f"kk2b_rr_{job}_", dir=os.environ.get("TMPDIR", "/tmp")))
    chunks_dir.mkdir(parents=True, exist_ok=True)

    def restore(*_):
        ssh("systemctl reset-failed seppia-serve; systemctl start seppia-serve; systemctl is-active seppia-serve", check=False)

    def on_signal(signum, _frame):
        raise KeyboardInterrupt(f"signal {signum}")

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGHUP, on_signal)
    log("stopping the board's LLM service while rendering")
    ssh("systemctl stop seppia-serve; sleep 3; mountpoint -q /var/lib/kk2b-render || "
        "{ mount --bind /opt/update/kk2b-render /var/lib/kk2b-render && mount -o remount,exec /opt/update && "
        "mount -o remount,exec,bind /var/lib/kk2b-render; }; mkdir -p /opt/m/kk2b/tmp " + bexp + " " + bout)
    try:
        # the export's files without its tracks, once (hard links to the chunk queue's copy when there is one)
        if ssh(f"test -f {bexp}/.skeleton_done", check=False) != 0:
            qcopy = f"{BROOT}/work_gradingoff/{job}"
            if ssh(f"test -f {qcopy}/.skeleton_done", check=False) == 0:
                log(f"linking the export's files from the queue's copy {qcopy}")
                ssh(f"cd {qcopy} && for f in *; do case $f in tracks|blender_cache|scene.json|audio_seg.wav) ;; "
                    f"*) cp -al \"$f\" {bexp}/ ;; esac; done && touch {bexp}/.skeleton_done")
            else:
                log(f"copying the export's files (no tracks) to the board: {bexp}")
                tar = subprocess.Popen(["tar", "cf", "-", "-C", str(src), "--exclude=./tracks", "--exclude=./blender_cache",
                                        "--exclude=./scene.json", "."], stdout=subprocess.PIPE)
                ssh(f"tar xf - -C {bexp}", stdin=tar.stdout)
                tar.stdout.close()
                if tar.wait() != 0:
                    raise Fail("copying the export failed")
                ssh(f"touch {bexp}/.skeleton_done; du -sh {bexp}")
        staged = None
        for seg in sorted({w["seg"] for w in work}):
            items = [w for w in work if w["seg"] == seg]
            key = f"{seg} {os.stat(src / 'scene.json').st_mtime_ns}"
            if staged != seg and ssh(f"test \"$(cat {bexp}/.staged 2>/dev/null)\" = {shlex.quote(key)}", check=False) != 0:
                log(f"staging segment s{seg:03d} ({items[0]['seg_len']} frames)")
                st = tmp / f"stage_s{seg:03d}"
                (st / "tracks").mkdir(parents=True)
                subprocess.run([sys.executable, str(HERE / "make_chunk_scene.py"), str(src / "scene.json"), str(seg),
                                str(items[0]["seg_len"]), str(st / "scene.json")], check=True, stdout=subprocess.DEVNULL)
                for t in (src / "tracks").glob(f"*.s{seg:03d}.k2t"):
                    shutil.copy2(t, st / "tracks" / t.name)
                subprocess.run([sys.executable, str(HERE / "rebase_chunk_tracks.py"), str(src / "tracks"), str(st / "tracks")],
                               check=True, stdout=subprocess.DEVNULL)
                ssh(f"rm -f {bexp}/.staged; rm -rf {bexp}/tracks {bexp}/blender_cache; mkdir -p {bexp}/tracks")
                tar = subprocess.Popen(["tar", "cf", "-", "-C", str(st / "tracks"), "."], stdout=subprocess.PIPE)
                ssh(f"tar xf - -C {bexp}/tracks", stdin=tar.stdout)
                tar.stdout.close()
                if tar.wait() != 0:
                    raise Fail("copying the tracks failed")
                scp_to(st / "scene.json", f"{bexp}/scene.json")
                ssh(f"echo {shlex.quote(key)} > {bexp}/.staged")
                shutil.rmtree(st)
            staged = seg
            common = ["--out", bout, "--res", str(a.res), "--lighting", a.lighting, "--grading", a.grading, "--keep-llm"]
            if a.samples:
                common += ["--samples", str(a.samples)]
            if a.engine:
                common += ["--engine", a.engine]
            if a.export_text:
                common += ["--export-text"]
            reimport = ["--reimport"] if a.reimport else []

            def board(args):
                nonlocal reimport
                cmd = " ".join(shlex.quote(x) for x in [BOARD_TOOL, bexp, *args, *common, *reimport])
                run_board(cmd, bout)
                reimport = []  # once per segment

            # partly covered chunks of this segment: their frames in one render, then spliced in
            parts = [w for w in items if not w["whole"]]
            if parts:
                local = framespec.merge([(a_ + w["first"] - w["seg_first"], b_ + w["first"] - w["seg_first"])
                                         for w in parts for a_, b_ in w["loc"]])
                fdir = f"{bout}/rr_frames"
                pvid = f"{bout}/rr_patch.mp4"
                board(["--frames", framespec.text(local), "--frames-dir", fdir, "--patch-video", pvid])
                pdir = tmp / f"patch_s{seg:03d}"
                pdir.mkdir()
                scp_from(pvid, pdir / "patch.mp4")
                # the patch video holds the rendered frames one after another, in segment frame order
                order = [f for a_, b_ in local for f in range(a_, b_ + 1)]
                at = {f: k for k, f in enumerate(order)}
                info = probe(ff, parts[0]["path"])
                raw = pdir / "patch.yuv"
                got = decode_raw(ff, pdir / "patch.mp4", raw, info["w"], info["h"])
                if got != len(order):
                    raise Fail(f"patch video has {got} frames, expected {len(order)}")
                for w in parts:
                    slots = {}
                    for a_, b_ in w["loc"]:
                        for lf in range(a_, b_ + 1):  # chunk-local 1-based -> segment frame
                            slots[lf - 1] = at[lf + w["first"] - w["seg_first"]]
                    n = w["last"] - w["first"] + 1
                    new = tmp / f"s{w['c']:03d}.patched.mp4"
                    log(f"patching {len(slots)} frames into {w['path'].name}")
                    splice(ff, w["path"], raw, slots, n, new)
                    check_chunk(ff, w["path"], new, n)
                    replace_chunk(w["path"], new, chunks_dir, stamp)
                shutil.rmtree(pdir)
            for w in items:
                if not w["whole"]:
                    continue
                n = w["last"] - w["first"] + 1
                la = w["first"] - w["seg_first"] + 1
                wav = tmp / f"audio_s{w['c']:03d}.wav"
                args = ["--frames", f"{la}-{la + n - 1}", "--frames-dir", f"{bout}/rr_chunk_frames", "--video", f"{bout}/rr_chunk.mp4"]
                r = subprocess.run([sys.executable, str(AUDIO_MIX), str(src), str(wav), str(w["first"] - 1), str(n)])
                if r.returncode == 0 and wav.is_file():
                    scp_to(wav, f"{bout}/rr_chunk_audio.wav")
                    args += ["--audio-wav", f"{bout}/rr_chunk_audio.wav"]
                else:
                    log(f"no sound for s{w['c']:03d} (audio_mix failed)")
                log(f"rendering {w['path'].name} whole (frames {w['first']}-{w['last']})")
                board(args)
                new = tmp / f"s{w['c']:03d}.new.mp4"
                scp_from(f"{bout}/rr_chunk.mp4", new)
                got = count_frames(ff, new)
                if got != n:
                    raise Fail(f"rendered chunk has {got} frames, expected {n}")
                replace_chunk(w["path"], new, chunks_dir, stamp)
                ssh(f"rm -rf {bout}/rr_chunk_frames {bout}/rr_chunk.mp4 {bout}/rr_chunk_audio.wav", check=False)
        ssh(f"rm -rf {bout}/rr_frames {bout}/rr_patch.mp4", check=False)
    finally:
        log("starting the board's LLM service again")
        restore()

    if not a.no_concat:
        concat(ff, src, chunks_dir, nchunks, chunk_frames, total, fps, final, tmp)
    shutil.rmtree(tmp, ignore_errors=True)
    log("done")
    return 0


def run_board(cmd: str, bout: str):
    """Run cmd on the board detached (a dropped ssh connection doesn't stop it), follow its output and wait.
    If this script is stopped, the board job is killed (so the LLM service isn't started under a render)."""
    job = f"{bout}/rr_job"
    log("board:", cmd)
    ssh(f"rm -f {job}.rc {job}.log; setsid nohup bash -c {shlex.quote(cmd + '; echo $? > ' + job + '.rc')} "
        f"> {job}.log 2>&1 < /dev/null & echo $! > {job}.pid")
    pos, fails = 0, 0
    try:
        while True:
            time.sleep(15)
            p = subprocess.run(["ssh", *SSH_OPTS, BOARD_HOST,
                                f"tail -c +{pos + 1} {job}.log 2>/dev/null; echo; echo @@RC=$(cat {job}.rc 2>/dev/null)"],
                               capture_output=True, text=True, errors="replace")
            if p.returncode != 0:
                fails += 1
                if fails > 40:  # ~10 minutes without the board
                    raise Fail("lost the board (ssh failing for 10 minutes); its job may still be running")
                continue
            fails = 0
            body, _, rc = p.stdout.rpartition("@@RC=")
            body = body[:-1] if body.endswith("\n") else body
            if body:
                pos += len(body.encode())
                for line in body.splitlines():
                    if line.strip():
                        print("   board |", line, flush=True)
            rc = rc.strip()
            if rc:
                if rc != "0":
                    raise Fail(f"board job failed (exit {rc}); see {job}.log and {bout}/rerender.log on the board")
                return
    except BaseException:
        ssh(f"test -f {job}.rc || {{ kill -TERM -- -$(cat {job}.pid) 2>/dev/null; sleep 5; "
            f"pkill -f kk2b_render_chunk.py.*{bout} ; true; }}", check=False)
        raise


def check_chunk(ff, old: Path, new: Path, n: int):
    got = count_frames(ff, new)
    if got != n:
        raise Fail(f"patched chunk has {got} frames, expected {n}")
    if probe(ff, old)["audio"]:
        if stream_md5(ff, old, "0:a:0") != stream_md5(ff, new, "0:a:0"):
            raise Fail("patched chunk's audio differs from the old chunk's")
    if avcc(old) != avcc(new):
        log(f"note: {new.name}'s H.264 header differs from the other chunks' (the full video will be re-encoded)")


def replace_chunk(path: Path, new: Path, chunks_dir: Path, stamp: str):
    if path.exists():
        bdir = chunks_dir / "backup"
        bdir.mkdir(exist_ok=True)
        bak = bdir / f"{path.stem}.{stamp}.mp4"
        shutil.copy2(path, bak)
        log(f"old {path.name} kept as {bak}")
    part = path.with_suffix(".mp4.part")
    shutil.copyfile(new, part)
    os.replace(part, path)
    log(f"wrote {path} ({path.stat().st_size} bytes)")


def concat(ff, src, chunks_dir, nchunks, chunk_frames, total, fps, final: Path, tmp: Path):
    paths = [(chunks_dir / f"s{c:03d}.mp4").resolve() for c in range(nchunks)]
    missing = [p.name for p in paths if not p.is_file()]
    if missing:
        log(f"not joining: {len(missing)} of {nchunks} chunks missing ({', '.join(missing[:5])}{' ...' if len(missing) > 5 else ''})")
        return False
    for c, p in enumerate(paths):
        want = min(chunk_frames, total - c * chunk_frames)
        got = count_frames(ff, p)
        if got != want:
            raise Fail(f"{p.name} has {got} frames, expected {want}: not joining")
    same = len({avcc(p) for p in paths}) == 1
    lst = tmp / "concat.txt"
    # only the video streams (a chunk's AAC priming would shift the video), each chunk lasting exactly its
    # frames (its audio track runs a little longer and would leave gaps)
    vid = probe(ff, paths[0])["id"]
    head = "ffconcat version 1.0\n" + (f"stream\nexact_stream_id {vid}\n" if vid else "")
    lst.write_text(head + "".join(f"file '{p}'\nduration {min(chunk_frames, total - c * chunk_frames) / fps:.6f}\n"
                                  for c, p in enumerate(paths)))
    wav = tmp / "full.wav"
    has_audio = subprocess.run([sys.executable, str(AUDIO_MIX), str(src), str(wav), "0", str(total)]).returncode == 0
    cmd = [ff, "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lst)]
    if has_audio:
        cmd += ["-i", str(wav), "-map", "0:v:0", "-map", "1:a:0", "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
    else:
        cmd += ["-map", "0:v:0", "-map", "0:a:0?", "-c:a", "copy"]
    if same:
        cmd += ["-c:v", "copy"]
    else:
        cmd += x264_args(probe(ff, paths[0]))
    cmd += ["-t", f"{total / fps:.6f}", "-f", "mp4", str(final) + ".part"]
    log(f"joining {nchunks} chunks -> {final}" + ("" if same else " (re-encoding: chunk headers differ)"))
    subprocess.run(cmd, check=True)
    got = count_frames(ff, Path(str(final) + ".part"))
    if got != total:
        raise Fail(f"joined video has {got} frames, expected {total} (left as {final}.part)")
    os.replace(str(final) + ".part", final)
    log(f"wrote {final} ({got} frames, {total / fps:.2f} s)")
    return True


if __name__ == "__main__":
    try:
        sys.exit(main())
    except framespec.FrameSpecError as e:
        print(f"kk2b-rerender: {e}", file=sys.stderr)
        sys.exit(2)
    except Fail as e:
        print(f"kk2b-rerender: {e}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt as e:
        print(f"kk2b-rerender: stopped ({e})", file=sys.stderr)
        sys.exit(130)
