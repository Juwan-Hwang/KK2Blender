"""The scene's sound (exporter 0.1.8) as sound strips in Blender's sequencer.

The bake records every AudioSource per frame (scene tracks "audio:<n>", layout in scene.json
audio.layout): playing, clip, clip time, volume, pitch, loop, mute, spatial blend, gain at the listener.
Game audio plays in real time while the bake runs slower, so only the moments a clip starts, stops,
restarts or changes are used; from each start the clip plays at real speed, repeated while it loops,
as it sounds when the scene plays in Studio. A sound already playing on the first frame (Studio's BGM,
started when the scene loaded) starts from its beginning there.

`mix` renders the same strips to samples without Blender (pure numpy): a part of a long clip rendered
on its own (frames A to B of the timeline) then carries exactly the sound the whole timeline has
there, sounds that started before A included, which a scene cut to those frames can't know.
"""

from __future__ import annotations

import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

COLS = {n: i for i, n in enumerate("playing,clip,time,volume,pitch,loop,mute,spatial_blend,gain".split(","))}


@dataclass
class Segment:
    source: str
    clip: int
    start: int  # first frame (0-based) it plays
    end: int  # frame after the last
    offset: float  # seconds into the clip at `start`
    loop: bool
    gain: np.ndarray  # (end - start,) volume per frame
    pitch: float


def segments(name: str, data: np.ndarray, layout: list[str] | None = None) -> list[Segment]:
    """The stretches of one source's track during which one clip plays without restarting."""
    cols = {n: i for i, n in enumerate(layout)} if layout else COLS
    d = np.asarray(data, dtype=np.float64)
    if d.ndim != 2 or d.shape[0] == 0:
        return []
    n = len(d)
    playing = np.nan_to_num(d[:, cols["playing"]]) > 0.5
    clip = np.rint(np.nan_to_num(d[:, cols["clip"]], nan=-1)).astype(int)
    time = np.nan_to_num(d[:, cols["time"]])
    loop = np.nan_to_num(d[:, cols["loop"]]) > 0.5
    gain = np.nan_to_num(d[:, cols["gain"]], nan=1.0) if "gain" in cols else np.nan_to_num(d[:, cols["volume"]], nan=1.0)
    pitch = np.nan_to_num(d[:, cols["pitch"]], nan=1.0)
    out = []
    f = 0
    while f < n:
        if not playing[f] or clip[f] < 0:
            f += 1
            continue
        start = f
        f += 1
        while f < n and playing[f] and clip[f] == clip[start]:
            if not loop[f] and time[f] + 1e-3 < time[f - 1]:
                break  # played again from the start
            f += 1
        offset = 0.0 if start == 0 else max(float(time[start]), 0.0)
        out.append(Segment(name, int(clip[start]), start, f, offset, bool(loop[start]),
                           gain[start:f].copy(), float(np.median(pitch[start:f]))))
    return out


def strip_plan(seg: Segment, clip_seconds: float, fps: float) -> list[tuple[int, float, int]]:
    """[(first frame, seconds into the clip, frames shown)] for the strips that play `seg`: one strip, or
    back to back copies while the clip loops, each cut where the segment ends or the clip runs out."""
    clip_frames = clip_seconds * fps
    if clip_frames <= 0:
        return []
    out = []
    frame = seg.start
    offset = min(seg.offset, clip_seconds)
    while frame < seg.end:
        left = (clip_seconds - offset) * fps
        shown = int(min(seg.end - frame, max(round(left), 1)))
        out.append((frame, offset, shown))
        frame += shown
        if not seg.loop:
            break
        offset = 0.0
    return out


def plan(scene: dict, tracks) -> tuple[list[Segment], list[dict], list[str]]:
    """Segments of every source, the clip table and notes (clips not written, pitch changes)."""
    info = (scene or {}).get("audio") or {}
    clips = info.get("clips") or []
    layout = str(info.get("layout") or "").split(",") or None
    notes = []
    segs = []
    if tracks is None:
        return segs, clips, notes
    for name in tracks.names("audio:"):
        segs.extend(segments(name, tracks.full(name), layout if layout and layout[0] else None))
    missing = sorted({clips[s.clip].get("name", str(s.clip)) for s in segs
                      if s.clip < len(clips) and not clips[s.clip].get("file")})
    if missing:
        notes.append(f"sounds that played but weren't exported: {', '.join(missing[:6])}")
    if any(abs(s.pitch - 1.0) > 1e-3 for s in segs):
        notes.append("some sounds play at another pitch in the game; Blender's sound strips can't change pitch")
    return segs, clips, notes


def apply(folder, frame_start: int, log) -> int:
    """Adds the scene's sounds to the sequencer; returns how many strips were made."""
    import bpy
    from . import anim
    segs, clips, notes = plan(folder.scene, folder.scene_tracks)
    for n in notes:
        log(n)
    if not segs:
        return 0
    scene = bpy.context.scene
    se = scene.sequence_editor or scene.sequence_editor_create()
    fps = scene.render.fps / scene.render.fps_base
    made = 0
    channel_of: dict[str, int] = {}
    for seg in segs:
        if seg.clip >= len(clips) or not clips[seg.clip].get("file"):
            continue
        path = folder.path / clips[seg.clip]["file"]
        if not path.exists():
            continue
        channel = channel_of.setdefault(seg.source, len(channel_of) + 1)
        for first, offset, shown in strip_plan(seg, float(clips[seg.clip].get("length") or 0), fps):
            off_frames = int(round(offset * fps))
            strip = se.strips.new_sound(f"{clips[seg.clip].get('name', 'sound')}", str(path), channel,
                                        frame_start + first - off_frames)
            strip.frame_offset_start = off_frames
            strip.frame_offset_end = max(strip.frame_duration - off_frames - shown, 0)
            g = seg.gain[first - seg.start:first - seg.start + shown]
            strip.volume = float(g[0]) if len(g) else 1.0
            if len(g) > 1 and np.ptp(g) > 1e-4:
                frames = np.arange(len(g), dtype=np.float64) + frame_start + first
                anim.Curves(scene, "Sound (KK2Blender)").curve(
                    f'sequence_editor.strips_all["{strip.name}"].volume', 0, frames, g, group="Sound")
            made += 1
    if made:
        log(f"{made} sound strips in the sequencer")
    return made


# --- mixdown without Blender ------------------------------------------------------------------------

def read_wav(path) -> tuple[int, np.ndarray]:
    """(sample rate, (samples, channels) float32 in -1..1) of a PCM (8/16/24/32-bit) or float WAV."""
    data = Path(path).read_bytes()
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError(f"{path}: not a WAV file")
    at, fmt, payload = 12, None, None
    while at + 8 <= len(data):
        cid, size = data[at:at + 4], int.from_bytes(data[at + 4:at + 8], "little")
        body = data[at + 8:at + 8 + size]
        if cid == b"fmt ":
            fmt = body
        elif cid == b"data":
            payload = body
        at += 8 + size + (size & 1)
    if fmt is None or payload is None:
        raise ValueError(f"{path}: no fmt or data chunk")
    tag, channels, rate = int.from_bytes(fmt[0:2], "little"), int.from_bytes(fmt[2:4], "little"), \
        int.from_bytes(fmt[4:8], "little")
    bits = int.from_bytes(fmt[14:16], "little")
    if tag == 0xFFFE and len(fmt) >= 26:  # WAVE_FORMAT_EXTENSIBLE: the sub format's tag
        tag = int.from_bytes(fmt[24:26], "little")
    width = bits // 8
    n = len(payload) // (width * channels)
    raw = payload[:n * width * channels]
    if tag == 3 and bits == 32:
        x = np.frombuffer(raw, dtype="<f4").astype(np.float32)
    elif tag == 3 and bits == 64:
        x = np.frombuffer(raw, dtype="<f8").astype(np.float32)
    elif tag == 1 and bits == 8:
        x = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif tag == 1 and bits == 16:
        x = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif tag == 1 and bits == 24:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        x = (np.where(v >= 1 << 23, v - (1 << 24), v) / float(1 << 23)).astype(np.float32)
    elif tag == 1 and bits == 32:
        x = (np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0).astype(np.float32)
    else:
        raise ValueError(f"{path}: WAV format {tag} at {bits} bits isn't supported")
    return rate, x.reshape(n, channels)


def write_wav(path, rate: int, samples: np.ndarray):
    """(samples, channels) float to a 16-bit PCM WAV, clipped to -1..1 (as a mixdown clips)."""
    x = np.asarray(samples, dtype=np.float64)
    if x.ndim == 1:
        x = x[:, None]
    pcm = np.clip(np.round(x * 32767.0), -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(x.shape[1])
        w.setsampwidth(2)
        w.setframerate(int(rate))
        w.writeframes(pcm.tobytes())


def _resampled(x: np.ndarray, src: int, dst: int) -> np.ndarray:
    if src == dst or len(x) == 0:
        return x
    n = int(round(len(x) * dst / src))
    t = np.arange(n, dtype=np.float64) * (src / dst)
    return np.stack([np.interp(t, np.arange(len(x)), x[:, c]) for c in range(x.shape[1])], axis=1).astype(np.float32)


def mix(folder_path, scene: dict, tracks, fps: float, first_frame: int = 0, frames: int | None = None,
        rate: int | None = None) -> tuple[int, np.ndarray, list[str]]:
    """The scene's sound as the sequencer strips `apply` makes play it, rendered to stereo samples for
    timeline frames first_frame .. first_frame + frames (0-based; all frames when None): each strip's
    clip from the same point, for the same frames, at its keyed per-frame volume (linear between
    frames, as the keys play). Returns (rate, (samples, 2) float32, notes)."""
    segs, clips, notes = plan(scene, tracks)
    total = int(tracks.frame_count) if tracks is not None and hasattr(tracks, "frame_count") else \
        max([s.end for s in segs], default=0)
    if frames is None:
        frames = max(total - first_frame, 0)
    cache: dict[int, tuple[int, np.ndarray]] = {}
    base = Path(folder_path)

    def clip_audio(i):
        if i not in cache:
            entry = clips[i] if i < len(clips) else {}
            path = base / entry["file"] if entry.get("file") else None
            cache[i] = read_wav(path) if path is not None and path.exists() else (0, np.zeros((0, 2), np.float32))
        return cache[i]

    if rate is None:
        rates = [clip_audio(s.clip)[0] for s in segs if clip_audio(s.clip)[0] > 0]
        rate = max(set(rates), key=rates.count) if rates else 48000
    spf = rate / float(fps)
    # Sample positions are worked out on the whole timeline, so a part is exactly that stretch of the
    # whole mix whichever frame it starts on.
    w0 = int(round(first_frame * spf))
    out = np.zeros((int(round(frames * spf)), 2), dtype=np.float32)
    w1 = w0 + len(out)
    for seg in segs:
        src_rate, data = clip_audio(seg.clip)
        if src_rate <= 0 or len(data) == 0:
            continue
        data = _resampled(data, src_rate, rate)
        if data.shape[1] == 1:
            data = np.repeat(data, 2, axis=1)
        data = data[:, :2]
        length = float(clips[seg.clip].get("length") or len(data) / rate)
        for first, offset, shown in strip_plan(seg, length, fps):
            s0, s1 = int(round(first * spf)), int(round((first + shown) * spf))
            a, b = max(s0, w0), min(s1, w1)
            if a >= b:
                continue
            # The strip starts round(offset * fps) frames into the clip (the strip's frame offset).
            clip_at = a - s0 + int(round(round(offset * fps) * spf))
            n = min(b - a, max(len(data) - clip_at, 0))
            if n <= 0:
                continue
            g = seg.gain[first - seg.start:first - seg.start + shown]
            t = (np.arange(n, dtype=np.float64) + (a - s0)) / spf  # frames into the strip
            gain = np.interp(t, np.arange(len(g), dtype=np.float64), g) if len(g) else np.ones(n)
            out[a - w0:a - w0 + n] += data[clip_at:clip_at + n] * gain[:, None].astype(np.float32)
    return rate, out, notes
