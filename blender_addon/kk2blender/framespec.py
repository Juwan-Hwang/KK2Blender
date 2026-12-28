"""Frame lists typed by the user, in frames or seconds: "40-50, 80s-84s, 1:20-1:25, 2400-".

Pure Python (no bpy): the add-on's "render only these frames" field and the render board's
kk2b-rerender tools (tools/board, which install a copy of this file as kk2b_frames.py) share it.

Frames are 1-based, like Blender's timeline starting at frame 1. A time t (seconds) means the frame
shown at t: frame floor(t * fps) + 1, so at 30 fps 0s is frame 1 and 80s is frame 2401. A range that
ends at a time stops before it: 80s-84s is frames 2401-2520 (exactly 4 s, 120 frames). A token is a
time when it ends in "s" or holds ":" (m:ss or h:mm:ss), or when the whole list is in seconds
(kk2b-rerender --time). "A-" runs to the last frame.
"""

from __future__ import annotations

import math
import re

_EPS = 1e-6


class FrameSpecError(ValueError):
    pass


def _is_time(tok: str, seconds: bool) -> bool:
    return seconds or tok.endswith("s") or ":" in tok


def _seconds(tok: str) -> float:
    t = tok[:-1] if tok.endswith("s") else tok
    parts = t.split(":")
    if not 1 <= len(parts) <= 3 or any(p.strip() == "" for p in parts):
        raise FrameSpecError(f"bad time {tok!r}")
    try:
        nums = [float(p) for p in parts]
    except ValueError:
        raise FrameSpecError(f"bad time {tok!r}") from None
    value = 0.0
    for n in nums:
        value = value * 60 + n
    if value < 0:
        raise FrameSpecError(f"negative time {tok!r}")
    return value


def _frame(tok: str) -> int:
    if not re.fullmatch(r"\d+", tok):
        raise FrameSpecError(f"bad frame {tok!r} (frames are whole numbers; add 's' for seconds)")
    return int(tok)


def first_frame(tok: str, fps: float, seconds: bool = False) -> int:
    """The frame a range starting at tok starts with."""
    tok = tok.strip().lower()
    if _is_time(tok, seconds):
        return int(math.floor(_seconds(tok) * fps + _EPS)) + 1
    return _frame(tok)


def last_frame(tok: str, fps: float, seconds: bool = False) -> int:
    """The last frame of a range ending at tok (a time end is exclusive: the frame before it)."""
    tok = tok.strip().lower()
    if _is_time(tok, seconds):
        return int(math.ceil(_seconds(tok) * fps - _EPS))
    return _frame(tok)


def merge(ranges):
    """Sorted, overlapping or touching ranges joined."""
    out = []
    for a, b in sorted(ranges):
        if out and a <= out[-1][1] + 1:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def parse(spec: str, fps: float, total: int | None = None, seconds: bool = False):
    """[(first, last), ...] 1-based inclusive, merged and sorted, clipped to total when given."""
    if fps <= 0:
        raise FrameSpecError("fps must be positive")
    toks = [t for t in re.split(r"[,\s;]+", spec.strip()) if t]
    if not toks:
        raise FrameSpecError("no frames given")
    ranges = []
    for tok in toks:
        # a dash splits a range; "1:20-1:25" and "80s-84s" both split on the one dash
        if tok.count("-") > 1:
            raise FrameSpecError(f"bad range {tok!r}")
        if "-" in tok:
            a_tok, b_tok = tok.split("-")
            if a_tok == "":
                raise FrameSpecError(f"range {tok!r} has no start")
            a = first_frame(a_tok, fps, seconds)
            if b_tok == "":
                if total is None:
                    raise FrameSpecError(f"open range {tok!r} needs the clip length")
                b = total
            else:
                b = last_frame(b_tok, fps, seconds)
        else:
            a = b = first_frame(tok, fps, seconds)
        if a < 1:
            raise FrameSpecError(f"{tok!r}: frames start at 1")
        if b < a:
            raise FrameSpecError(f"{tok!r} is empty (frames {a}-{b})")
        if total is not None:
            if a > total:
                raise FrameSpecError(f"{tok!r} starts at frame {a}, past the last frame {total}")
            b = min(b, total)
        ranges.append((a, b))
    return merge(ranges)


def count(ranges) -> int:
    return sum(b - a + 1 for a, b in ranges)


def text(ranges) -> str:
    """'40-50,60' (the form kk2b_render_chunk.py's frames option takes)."""
    return ",".join(f"{a}-{b}" if a != b else f"{a}" for a, b in ranges)


def by_chunk(ranges, chunk_frames: int, total: int):
    """Split global ranges over fixed-size chunks (chunk 0 = frames 1..chunk_frames).

    Returns [(chunk_index, first_global, last_global, [(local_a, local_b), ...], whole)], local frames
    1-based inside the chunk; whole is True when the ranges cover every frame of that chunk."""
    if chunk_frames <= 0:
        raise FrameSpecError("chunk size must be positive")
    out = {}
    for a, b in ranges:
        f = a
        while f <= b:
            c = (f - 1) // chunk_frames
            c_first = c * chunk_frames + 1
            c_last = min(c_first + chunk_frames - 1, total)
            e = min(b, c_last)
            out.setdefault(c, (c_first, c_last, []))[2].append((f - c_first + 1, e - c_first + 1))
            f = e + 1
    res = []
    for c in sorted(out):
        c_first, c_last, loc = out[c]
        loc = merge(loc)
        whole = loc == [(1, c_last - c_first + 1)]
        res.append((c, c_first, c_last, loc, whole))
    return res


if __name__ == "__main__":  # kk2b_frames.py "<spec>" <fps> [total] [seconds 0|1]  ->  "40-50,60"
    import sys

    try:
        a = sys.argv[1:]
        print(text(parse(a[0], float(a[1]), int(a[2]) if len(a) > 2 and a[2] else None,
                         len(a) > 3 and a[3] == "1")))
    except (FrameSpecError, IndexError, ValueError) as e:
        print(f"kk2b_frames: {e}", file=sys.stderr)
        sys.exit(2)
