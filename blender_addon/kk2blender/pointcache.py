"""Point caches written from a baked channel without holding the channel in memory. Pure numpy.

A long clip's prop or cloth channel can be tens of gigabytes once decoded (every vertex, every
frame), and as many again as a .pc2. So a channel is read a block of frames at a time
(k2t iter_bits), each frame's positions are worked out as before, and only positions not already
in the cache are written: an animated prop that loops, holds still or sits hidden repeats the same
few poses for thousands of frames. Each frame then plays its sample (Mesh Cache "eval_frame",
keyed per frame), so every frame shows exactly the positions it always did.

Between frames (motion blur's sub-frames) the Mesh Cache blends a sample with the next one in the
file. Where two frames' samples sit next to each other in the file that is the blend it always
was; `exact_subframes` lays the cache out so that holds for every pair of frames (at the cost of
storing a pose once per place it is reached from), else a frame reached by a jump (a loop starting
over) shows its pose without the blend from the frame before.
"""

from __future__ import annotations

import hashlib
import os
import struct
from dataclasses import dataclass
from pathlib import Path

import numpy as np

HEADER = struct.Struct("<12siiffi")


def pc2_header(points: int, samples: int, start: float = 1.0, rate: float = 1.0) -> bytes:
    return HEADER.pack(b"POINTCACHE2\0", 1, points, start, rate, samples)


@dataclass
class Samples:
    """A channel reduced to its distinct samples: `ids[f]` is the sample frame f shows; sample i is
    stored at row i of the store file (a .pc2 whose header is not final yet)."""

    ids: np.ndarray  # (frames,) int32
    count: int
    points: int
    store: Path


def _fill_rows(blocks):
    """pose.fill_gaps, streamed: yields (first_frame, float32 rows) with every row holding a NaN
    replaced by the last row without one, and rows before the first such row by that row. A
    channel with no row free of NaN is passed through unchanged (as fill_gaps leaves it).
    `blocks` makes a fresh iterator of (first_frame, uint32 bits) blocks; it is read a second
    time only in that last case."""
    pending = []      # (first_frame, rows) before the first complete row: only their shapes
    carry = None      # the last complete row
    for first, bits in blocks():
        rows = np.asarray(bits).view(np.float32)
        valid = ~np.isnan(rows).any(axis=1)
        if carry is None and not valid.any():
            pending.append((first, rows.shape))
            continue
        if carry is None:
            carry = rows[np.argmax(valid)].copy()
            for f0, shape in pending:
                yield f0, np.broadcast_to(carry, shape)
            pending = []
        if not valid.all():
            idx = np.where(valid, np.arange(len(rows)), -1)
            np.maximum.accumulate(idx, out=idx)
            filled = np.empty_like(rows)
            has = idx >= 0
            filled[has] = rows[idx[has]]
            filled[~has] = carry
            rows = filled
        carry = rows[-1].copy()
        yield first, rows
    if carry is None:  # no complete row anywhere: the rows as they are
        for first, bits in blocks():
            yield first, np.asarray(bits).view(np.float32)


def dedupe(blocks, transform, store: Path, frame_count: int) -> Samples:
    """Reads (first_frame, uint32 bits) blocks in frame order (`blocks()` makes the iterator, as
    from k2t iter_bits), fills gaps the way
    pose.fill_gaps does, turns each block into positions with transform(rows float32, frames int64)
    -> (n, points, 3) float32, and writes each distinct sample once to `store` (bit for bit
    compared, so -0.0 and NaN payloads are kept apart)."""
    ids = np.full(frame_count, -1, dtype=np.int32)
    seen: dict[bytes, list[int]] = {}
    count = 0
    points = None
    prev = None
    row_bytes = 0
    store.parent.mkdir(parents=True, exist_ok=True)
    with open(store, "w+b") as f:
        fd = f.fileno()
        for first, rows in _fill_rows(blocks):
            frames = np.arange(first, first + len(rows), dtype=np.int64)
            pos = np.ascontiguousarray(transform(rows, frames), dtype="<f4")
            if points is None:
                points = pos.shape[1]
                row_bytes = points * 12
                f.write(pc2_header(points, 0))
            bits = pos.reshape(len(pos), -1).view(np.uint32)
            same = np.zeros(len(bits), dtype=bool)
            if len(bits) > 1:
                same[1:] = (bits[1:] == bits[:-1]).all(axis=1)
            if prev is not None:
                same[0] = np.array_equal(bits[0], prev)
            for i in range(len(bits)):
                if same[i]:
                    ids[first + i] = ids[first + i - 1]
                    continue
                row = bits[i].tobytes()
                key = hashlib.blake2b(row, digest_size=16).digest()
                found = -1
                for cand in seen.get(key, ()):
                    f.flush()
                    if os.pread(fd, row_bytes, HEADER.size + cand * row_bytes) == row:
                        found = cand
                        break
                if found < 0:
                    found = count
                    seen.setdefault(key, []).append(count)
                    f.write(row)
                    count += 1
                ids[first + i] = found
            prev = bits[-1].copy()
    if points is None:
        raise ValueError("the channel has no frames")
    return Samples(ids, count, points, store)


def layout(ids: np.ndarray, exact_subframes: bool = False):
    """Where each frame reads its sample from in the cache file.

    Returns (order, slot, linear): order[i] is the sample stored at row i, slot[f] the row frame f
    plays, and linear[f] whether frame f blends into frame f + 1 (their rows are next to each
    other); otherwise frame f holds until f + 1 (same sample, or a jump)."""
    ids = np.asarray(ids, dtype=np.int64)
    n = len(ids)
    slot = np.zeros(n, dtype=np.int64)
    linear = np.zeros(n, dtype=bool)
    if n == 0:
        return np.zeros(0, dtype=np.int64), slot, linear
    if not exact_subframes:
        # Samples in the order frames first reach them: a loop's second pass reads the rows its
        # first pass wrote, so only the frame where it starts over jumps.
        first_row: dict[int, int] = {}
        order: list[int] = []
        for f in range(n):
            s = int(ids[f])
            if f > 0 and s == ids[f - 1]:
                slot[f] = slot[f - 1]
                continue
            nxt = slot[f - 1] + 1 if f > 0 else 0
            if nxt < len(order) and order[nxt] == s:
                slot[f] = nxt
            elif s not in first_row:
                first_row[s] = len(order)
                order.append(s)
                slot[f] = first_row[s]
            else:
                slot[f] = first_row[s]
            if f > 0 and slot[f] == slot[f - 1] + 1:
                linear[f - 1] = True
        return np.asarray(order, dtype=np.int64), slot, linear
    # Exact: every run of frames that change each frame ("stretch") reads consecutive rows, reusing
    # rows that already hold the same run.
    moves = np.zeros(n, dtype=bool)
    moves[:-1] = ids[1:] != ids[:-1]
    order: list[int] = []
    first_row = {}
    f = 0
    while f < n:
        if moves[f]:
            g = f
            while g < n - 1 and moves[g]:
                g += 1
            run = ids[f:g + 1]
            at = _find(np.asarray(order, dtype=np.int64), run)
            if at < 0:
                at = len(order)
                for s in run:
                    first_row.setdefault(int(s), len(order))
                    order.append(int(s))
            slot[f:g + 1] = np.arange(at, at + len(run))
            linear[f:g] = True
            f = g + 1
            continue
        s = int(ids[f])
        if f > 0 and s == ids[f - 1]:
            slot[f] = slot[f - 1]
        else:
            if s not in first_row:
                first_row[s] = len(order)
                order.append(s)
            slot[f] = first_row[s]
        f += 1
    return np.asarray(order, dtype=np.int64), slot, linear


def _find(hay: np.ndarray, needle: np.ndarray) -> int:
    """First index where `needle` sits in `hay` as a contiguous run, else -1."""
    if len(needle) > len(hay):
        return -1
    h = hay.astype("<i8").tobytes()
    nd = needle.astype("<i8").tobytes()
    at = h.find(nd)
    while at >= 0 and at % 8:
        at = h.find(nd, at + 1)
    return at // 8 if at >= 0 else -1


def finish(samples: Samples, order: np.ndarray, path: Path, start: float = 1.0) -> Path:
    """Makes `path` the cache file: the store itself when it already holds the rows in `order`,
    else a new file with the store's rows in that order (the store is removed)."""
    path = Path(path)
    if len(order) == samples.count and np.array_equal(order, np.arange(samples.count)):
        with open(samples.store, "r+b") as f:
            f.write(pc2_header(samples.points, samples.count, start))
        if samples.store != path:
            os.replace(samples.store, path)
        return path
    tmp = path.with_name(path.name + ".part")
    row_bytes = samples.points * 12
    src = np.memmap(samples.store, dtype=np.uint8, mode="r", offset=HEADER.size,
                    shape=(samples.count, row_bytes))
    with open(tmp, "wb") as f:
        f.write(pc2_header(samples.points, len(order), start))
        step = max(1, (64 << 20) // max(1, row_bytes))
        for at in range(0, len(order), step):
            f.write(src[order[at:at + step]].tobytes())
    del src
    os.replace(tmp, path)
    if samples.store != path and samples.store.exists():
        samples.store.unlink()
    return path


def identity(slot: np.ndarray) -> bool:
    """True when frame f plays row f throughout: a plain cache, played by scene frame."""
    return bool(np.array_equal(slot, np.arange(len(slot))))


def eval_keys(slot: np.ndarray, linear: np.ndarray):
    """The eval_frame keys that play `slot`: (frame indices, values, linear) with a key on every frame
    of a blend (so whole frames hit a key exactly) and one key per hold."""
    n = len(slot)
    keep = np.ones(n, dtype=bool)
    if n > 1:
        keep[1:] = ~((~linear[:-1]) & (~linear[1:]) & (slot[1:] == slot[:-1]))
    idx = np.nonzero(keep)[0]
    return idx, slot[idx].astype(np.float64), linear[idx]


def write_cache(blocks, transform, folder: Path, name: str, frame_count: int, start: float = 1.0,
                exact_subframes: bool = False):
    """Streams a channel into a deduplicated .pc2 named `name` in `folder` (or the fallbacks
    cloth.write_cache uses). Returns (path, slot, linear); the path is absolute, so the Mesh Cache
    modifier still finds it after the .blend is saved somewhere else (Blender makes a relative path
    relative to the .blend on save, and a folder given relative to the working directory would then
    point nowhere)."""
    import tempfile
    folder = Path(os.path.abspath(folder))
    tries = [folder / name]
    stem, suffix = Path(name).stem, Path(name).suffix
    tries += [folder / f"{stem}.{i}{suffix}" for i in range(1, 4)]
    tries.append(Path(tempfile.gettempdir()) / "kk2blender_cache" / name)
    error = None
    for path in tries:
        store = path.with_name(path.name + ".store")
        try:
            samples = dedupe(blocks, transform, store, frame_count)
            order, slot, linear = layout(samples.ids, exact_subframes)
            return finish(samples, order, path, start), slot, linear
        except OSError as e:
            error = e
            _remove(store, path.with_name(path.name + ".part"))
        except Exception:
            _remove(store, path.with_name(path.name + ".part"))
            raise
    raise error


def _remove(*paths):
    for p in paths:
        try:
            p.unlink()
        except OSError:
            pass
