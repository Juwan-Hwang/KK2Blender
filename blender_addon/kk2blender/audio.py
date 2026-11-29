"""The scene's sound (exporter 0.1.8) as sound strips in Blender's sequencer.

The bake records every AudioSource per frame (scene tracks "audio:<n>", layout in scene.json
audio.layout): playing, clip, clip time, volume, pitch, loop, mute, spatial blend, gain at the listener.
Game audio plays in real time while the bake runs slower, so only the moments a clip starts, stops,
restarts or changes are used; from each start the clip plays at real speed, repeated while it loops,
as it sounds when the scene plays in Studio. A sound already playing on the first frame (Studio's BGM,
started when the scene loaded) starts from its beginning there.
"""

from __future__ import annotations

from dataclasses import dataclass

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
