#!/usr/bin/env python3
"""Stage one lone segment (s>0) of a KK2Blender export for chunk import.

Verified 2026-12-17 against both exports (378 + 154 track files):
- Channel `start` values are segment-relative, header dictionaries are
  cumulative across segments, EXCEPT scene `particles`, which is only
  written in s000 (298 / 103 emitters) while its channels persist.
- Plugin SegmentedTrack rejects a lone later segment because
  segment.first_frame != 0.

So staging a chunk = copy that segment's .k2t files, rewrite each
header's segment to {index:0, first_frame:0, frames:frame_count}
(K2T2 header sits after the payload, offsets unaffected), and inject
the s000 `particles` dict into the staged scene header.
Originals are never modified; run this on copies only.

Usage: rebase_chunk_tracks.py <export_tracks_dir> <staged_tracks_dir>
"""
import json
import struct
import sys
from pathlib import Path


def read_header(path: Path) -> tuple[int, dict]:
    with open(path, "rb") as f:
        head = f.read(16)
        if head[:4] != b"K2T2":
            raise SystemExit(f"{path}: not K2T2")
        _ver, at = struct.unpack("<IQ", head[4:16])
        f.seek(at)
        return at, json.loads(f.read())


def write_header(path: Path, at: int, header: dict) -> None:
    with open(path, "r+b") as f:
        f.seek(at)
        f.write(json.dumps(header).encode())
        f.truncate()


def main() -> None:
    src_dir, staged_dir = Path(sys.argv[1]), Path(sys.argv[2])
    _at, scene0 = read_header(src_dir / "scene.s000.k2t")
    particles = scene0.get("particles", {})
    for path in sorted(staged_dir.glob("*.k2t")):
        at, header = read_header(path)
        header["segment"] = {
            "index": 0,
            "first_frame": 0,
            "frames": header["frame_count"],
        }
        if path.name.startswith("scene.") and not header.get("particles"):
            header["particles"] = particles
        write_header(path, at, header)
        print(path.name, "rebased", header["frame_count"],
              "particles", len(header.get("particles", {})))


if __name__ == "__main__":
    main()
