#!/usr/bin/env python3
"""Trim an export's scene.json to one segment (chunk) of a segmented export.

    make_chunk_scene.py <export>/scene.json <segment index> <frames in it> <out scene.json>

Keeps only that segment's .sNNN.k2t tracks and sets the clip length to the segment's, so the add-on
imports the segment alone (frames 1..N). Used by the chunk render queue and kk2b-rerender, together
with rebase_chunk_tracks.py on copies of that segment's track files.
"""
import json
import sys


def trim_scene(d: dict, seg: int, frames: int) -> dict:
    sfx = f".s{seg:03d}.k2t"

    def trim(v):
        if isinstance(v, list):
            hit = [x for x in v if isinstance(x, str) and x.endswith(sfx)]
            return hit if hit else v
        return v

    for c in d.get("characters", []):
        c["tracks"] = trim(c["tracks"])
    for k in list(d["bake"]["tracks"]):
        d["bake"]["tracks"][k] = trim(d["bake"]["tracks"][k])
    d["bake"]["frame_count"] = frames
    d["bake"]["duration"] = frames / d["bake"]["fps"]
    if isinstance(d["bake"].get("segments"), dict):
        d["bake"]["segments"] = {"frames": frames, "count": 1, "resumed_at_frame": None, "pre_roll_frames": None}
    return d


def main(argv):
    src, seg, frames, dst = argv[0], int(argv[1]), int(argv[2]), argv[3]
    d = trim_scene(json.load(open(src)), seg, frames)
    json.dump(d, open(dst, "w"))
    print("chars", [c["tracks"] for c in d["characters"][:2]], "bake", d["bake"]["tracks"], d["bake"]["frame_count"])


if __name__ == "__main__":
    main(sys.argv[1:])
