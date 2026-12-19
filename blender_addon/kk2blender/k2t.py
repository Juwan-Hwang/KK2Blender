"""Reads KK2Blender track files (.k2t), written by the Studio plugin. See docs/bake-format.md.

Format 1 ("K2T1", exporter 0.1.9 and older): header first, then raw float32 channels.
Format 2 ("K2T2", exporter 0.1.10): data first, header at the end; a channel is constant (one record),
raw float32, or "xor4" (lossless: each record XORed with the one before, zero bytes left out).
A long bake comes as segment files, joined here into one view with the same interface.

Pure Python and numpy, so it runs (and is tested) outside Blender.
"""

from __future__ import annotations

import json
import mmap
import struct
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

MAGIC_V1 = b"K2T1"
MAGIC_V2 = b"K2T2"
MAGIC = MAGIC_V1  # kept for older callers

# The bits of the NaN the plugin pads missing records with (.NET float.NaN).
PAD_BITS = np.uint32(0xFFC00000)


class TrackFileError(Exception):
    pass


@dataclass
class ChannelInfo:
    name: str
    kind: str
    width: int
    start: int
    count: int
    constant: bool
    offset: int
    encoding: str = "raw"
    size: int = 0


def _xor4_chunks(buf, at: int, count: int, width: int):
    """Yields the (n, width) uint32 bits of each xor4 chunk starting at byte `at` of buf, in order."""
    prev = np.zeros(width, dtype=np.uint32)
    done = 0
    while done < count:
        n, mode = struct.unpack_from("<II", buf, at)
        at += 8
        if n <= 0 or done + n > count:
            raise TrackFileError("xor4 chunk doesn't fit its channel")
        values = n * width
        if mode == 0:
            bits = np.frombuffer(buf, dtype="<u4", count=values, offset=at).reshape(n, width)
            at += values * 4
        elif mode == 1:
            lengths = struct.unpack_from("<IIII", buf, at)
            at += 16
            bitmap_len = (values + 7) // 8
            x = np.zeros(values, dtype=np.uint32)
            for p in range(4):
                bm = np.frombuffer(buf, dtype=np.uint8, count=bitmap_len, offset=at)
                mask = np.unpackbits(bm, bitorder="little")[:values].astype(bool)
                at += bitmap_len
                nz = np.frombuffer(buf, dtype=np.uint8, count=lengths[p], offset=at)
                at += lengths[p]
                if int(mask.sum()) != lengths[p]:
                    raise TrackFileError("xor4 plane doesn't match its bitmap")
                x[mask] |= nz.astype(np.uint32) << np.uint32(8 * p)
                del mask
            bits = np.bitwise_xor.accumulate(x.reshape(n, width), axis=0)
            del x
            bits ^= prev
        else:
            raise TrackFileError(f"unknown xor4 chunk mode {mode}")
        prev = bits[-1].copy()
        done += n
        yield bits


def _xor4_decode(buf, at: int, count: int, width: int) -> np.ndarray:
    """(count, width) uint32 bits from xor4 chunks starting at byte `at` of buf."""
    out = np.empty((count, width), dtype=np.uint32)
    done = 0
    for bits in _xor4_chunks(buf, at, count, width):
        out[done:done + len(bits)] = bits
        done += len(bits)
    return out


# The bits np.float32(np.nan) has: what full() puts where a channel has no record.
NAN_BITS = np.uint32(0x7FC00000)

# Rows per block when a channel is streamed: about 64 MB of records, at least one row.
BLOCK_BYTES = 64 << 20


def block_rows(width: int) -> int:
    return max(1, BLOCK_BYTES // max(1, width * 4))


def _filled(first: int, n: int, width: int, value, rows: int):
    """(first_frame, block) blocks of `n` rows that all hold `value`'s bits."""
    at = 0
    while at < n:
        k = min(rows, n - at)
        yield first + at, np.full((k, width), value, dtype=np.uint32)
        at += k


@dataclass
class TrackFile:
    """One track file: its header and channels. Channel data is read on demand."""

    path: Path
    header: dict
    frame_count: int
    channels: dict[str, ChannelInfo]
    _data: memoryview = field(repr=False, default=None)
    version: int = 1

    def __contains__(self, name: str) -> bool:
        return name in self.channels

    def names(self, prefix: str = "") -> list[str]:
        return [n for n in self.channels if n.startswith(prefix)]

    def bits(self, name: str) -> np.ndarray:
        """The stored records' exact bits: (count, width) uint32, a constant channel's record repeated."""
        ch = self.channels[name]
        if ch.constant:
            one = np.frombuffer(self._data, dtype="<u4", count=ch.width, offset=ch.offset)
            return np.broadcast_to(one, (ch.count, ch.width)).copy()
        if ch.encoding == "raw":
            return np.frombuffer(self._data, dtype="<u4", count=ch.count * ch.width,
                                 offset=ch.offset).reshape(ch.count, ch.width).copy()
        if ch.encoding == "xor4":
            return _xor4_decode(self._data, ch.offset, ch.count, ch.width)
        raise TrackFileError(f"{self.path}: channel {name} has unknown encoding {ch.encoding}")

    def raw(self, name: str) -> np.ndarray:
        """The stored records: (count, width), or (1, width) for a constant channel."""
        ch = self.channels[name]
        if ch.constant:
            return np.frombuffer(self._data, dtype="<f4", count=ch.width, offset=ch.offset).reshape(1, ch.width)
        if ch.encoding == "raw":
            return np.frombuffer(self._data, dtype="<f4", count=ch.count * ch.width,
                                 offset=ch.offset).reshape(ch.count, ch.width)
        return self.bits(name).view(np.float32)

    def full(self, name: str) -> np.ndarray:
        """(frame_count, width) float32: every frame, NaN where the channel had no record."""
        ch = self.channels[name]
        out = np.full((self.frame_count, ch.width), np.nan, dtype=np.float32)
        raw = self.raw(name)
        end = min(self.frame_count, ch.start + ch.count)
        if end > ch.start:
            out[ch.start:end] = raw if ch.constant else raw[: end - ch.start]
        return out

    def present(self, name: str) -> np.ndarray:
        """(frame_count,) bool: frames where the channel has a real record."""
        return ~np.isnan(self.full(name)).all(axis=1)

    def record_blocks(self, name: str, limit: int, rows: int):
        """The channel's first `limit` stored records as (n, width) uint32 blocks of at most `rows`
        rows, in order (a constant channel's record repeated). Blocks may be read-only views."""
        ch = self.channels[name]
        limit = min(limit, ch.count)
        if limit <= 0:
            return
        if ch.constant:
            one = np.frombuffer(self._data, dtype="<u4", count=ch.width, offset=ch.offset)
            for at in range(0, limit, rows):
                yield np.broadcast_to(one, (min(rows, limit - at), ch.width))
        elif ch.encoding == "raw":
            whole = np.frombuffer(self._data, dtype="<u4", count=ch.count * ch.width,
                                  offset=ch.offset).reshape(ch.count, ch.width)
            for at in range(0, limit, rows):
                yield whole[at:min(limit, at + rows)]
        elif ch.encoding == "xor4":
            done = 0
            for bits in _xor4_chunks(self._data, ch.offset, ch.count, ch.width):
                for at in range(0, len(bits), rows):
                    take = min(rows, len(bits) - at, limit - done)
                    if take <= 0:
                        return
                    yield bits[at:at + take]
                    done += take
                if done >= limit:
                    return
        else:
            raise TrackFileError(f"{self.path}: channel {name} has unknown encoding {ch.encoding}")

    def iter_bits(self, name: str, rows: int | None = None):
        """(first_frame, (n, width) uint32) blocks covering every frame in order: exactly the bits
        full() holds, without holding the whole channel at once (a long clip's prop or cloth
        channel can be tens of gigabytes decoded)."""
        ch = self.channels[name]
        rows = rows or block_rows(ch.width)
        n = self.frame_count
        a = min(ch.start, n)
        e = max(a, min(n, ch.start + ch.count))
        yield from _filled(0, a, ch.width, NAN_BITS, rows)
        at = a
        for block in self.record_blocks(name, e - a, rows):
            yield at, block
            at += len(block)
        yield from _filled(e, n - e, ch.width, NAN_BITS, rows)


def _parse_header(path, text: bytes) -> dict:
    try:
        return json.loads(text.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise TrackFileError(f"{path}: unreadable header ({e})") from e


def read(path) -> TrackFile:
    path = Path(path)
    # Mapped, not read: a long clip's track file can be several gigabytes.
    with open(path, "rb") as f:
        try:
            data = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        except ValueError:  # empty file
            data = b""
    magic = bytes(data[:4]) if len(data) >= 4 else b""
    if magic == MAGIC_V1 and len(data) >= 8:
        (length,) = struct.unpack_from("<I", data, 4)
        if 8 + length > len(data):
            raise TrackFileError(f"{path}: the header runs past the end of the file")
        header = _parse_header(path, data[8:8 + length])
        payload = memoryview(data)[8 + length:]
        version = 1
    elif magic == MAGIC_V2 and len(data) >= 16:
        version, at = struct.unpack_from("<IQ", data, 4)
        if at < 16 or at > len(data):
            raise TrackFileError(f"{path}: the track file wasn't finished (export stopped while writing it)")
        header = _parse_header(path, data[at:])
        payload = memoryview(data)[16:at]
    else:
        raise TrackFileError(f"{path} is not a KK2Blender track file")
    channels = {}
    for c in header.get("channels", []):
        info = ChannelInfo(c["name"], c["kind"], int(c["width"]), int(c["start"]), int(c["count"]),
                           bool(c["constant"]), int(c["offset"]), c.get("encoding", "raw"), 0)
        rows = 1 if info.constant else info.count
        raw_size = rows * info.width * 4
        info.size = int(c.get("size", raw_size))
        if info.encoding == "raw" and info.size != raw_size:
            raise TrackFileError(f"{path}: channel {info.name} has the wrong size")
        if info.offset + info.size > len(payload):
            raise TrackFileError(f"{path}: channel {info.name} runs past the end of the file")
        channels[info.name] = info
    return TrackFile(path, header, int(header.get("frame_count", 0)), channels, payload, version)


def merge_headers(headers: list[dict]) -> dict:
    """One header for a segmented track: later segments win, and dictionaries (renderers, materials,
    sources, …, which grow as the bake sees new things) are merged key by key."""
    out: dict = {}
    for h in headers:
        for k, v in h.items():
            if k in ("channels", "segment", "frame_count"):
                continue
            if isinstance(v, dict) and isinstance(out.get(k), dict):
                merged = dict(out[k])
                merged.update(v)
                out[k] = merged
            else:
                out[k] = v
    return out


class SegmentedTrack:
    """Segment files of one subject, joined: the same interface as TrackFile.

    A channel exists from the first segment that has it. A later segment without it had nothing
    written for it, which the plugin's writer would have padded: those frames read as padding NaN, so
    the result is bit for bit what one whole file of the same recording reads as."""

    def __init__(self, parts: list[TrackFile]):
        if not parts:
            raise TrackFileError("no segment files")
        self.parts = parts
        self.path = parts[0].path
        self.version = max(p.version for p in parts)
        self.offsets = []
        at = 0
        for p in parts:
            seg = p.header.get("segment")
            if seg is not None and int(seg.get("first_frame", at)) != at:
                raise TrackFileError(f"{p.path}: segment starts at frame {seg.get('first_frame')}, expected {at}")
            self.offsets.append(at)
            at += p.frame_count
        self.frame_count = at
        self.header = merge_headers([p.header for p in parts])
        self.header["frame_count"] = at
        self.channels: dict[str, ChannelInfo] = {}
        for p, off in zip(parts, self.offsets):
            for name, c in p.channels.items():
                if name in self.channels:
                    if self.channels[name].width != c.width:
                        raise TrackFileError(f"{p.path}: channel {name} changes width between segments")
                    continue
                start = off + c.start
                self.channels[name] = ChannelInfo(name, c.kind, c.width, start, at - start, False, -1, "segments", 0)

    def __contains__(self, name: str) -> bool:
        return name in self.channels

    def names(self, prefix: str = "") -> list[str]:
        return [n for n in self.channels if n.startswith(prefix)]

    def full_bits(self, name: str) -> np.ndarray:
        ch = self.channels[name]
        out = np.full((self.frame_count, ch.width), np.float32(np.nan).view(np.uint32), dtype=np.uint32)
        started = False
        for p, off in zip(self.parts, self.offsets):
            c = p.channels.get(name)
            if c is None:
                if started:
                    out[off:off + p.frame_count] = PAD_BITS
                continue
            started = True
            bits = p.bits(name)
            out[off + c.start:off + c.start + c.count] = bits
            # Frames of this segment before the channel's records there (only in its first segment).
            if c.start > 0 and off + c.start > ch.start:
                out[off:off + c.start] = PAD_BITS
            end = off + c.start + c.count
            if end < off + p.frame_count:
                out[end:off + p.frame_count] = PAD_BITS
        return out

    def full(self, name: str) -> np.ndarray:
        return self.full_bits(name).view(np.float32)

    def iter_bits(self, name: str, rows: int | None = None):
        """(first_frame, (n, width) uint32) blocks covering every frame in order: the bits
        full_bits() holds, one segment's records at a time."""
        ch = self.channels[name]
        rows = rows or block_rows(ch.width)
        started = False
        for p, off in zip(self.parts, self.offsets):
            c = p.channels.get(name)
            if c is None:
                yield from _filled(off, p.frame_count, ch.width, PAD_BITS if started else NAN_BITS, rows)
                continue
            # Frames of the segment before its records: padding, except in the channel's first segment.
            pre = min(c.start, p.frame_count)
            yield from _filled(off, pre, ch.width, PAD_BITS if started else NAN_BITS, rows)
            started = True
            at = pre
            for block in p.record_blocks(name, p.frame_count - pre, rows):
                yield off + at, block
                at += len(block)
            yield from _filled(off + at, p.frame_count - at, ch.width, PAD_BITS, rows)

    def raw(self, name: str) -> np.ndarray:
        ch = self.channels[name]
        return self.full(name)[ch.start:]

    def present(self, name: str) -> np.ndarray:
        return ~np.isnan(self.full(name)).all(axis=1)


def read_any(base, value):
    """A subject's tracks as scene.json names them: one file ("tracks/c00.k2t") or a list of segment
    files in order."""
    base = Path(base)
    if isinstance(value, (list, tuple)):
        parts = [read(base / v) for v in value]
        return parts[0] if len(parts) == 1 and "segment" not in parts[0].header else SegmentedTrack(parts)
    return read(base / value)
