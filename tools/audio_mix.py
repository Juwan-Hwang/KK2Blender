#!/usr/bin/env python3
"""Renders an export's sound to a WAV without Blender, as the add-on's sequencer strips play it.

    audio_mix.py <export folder> <out.wav> [first_frame frames]

first_frame is 0-based on the export's timeline. Rendering a part of a long clip on its own (a chunk
of frames) this way gives that part the sound the whole timeline has there, including sounds that
began before it. Needs numpy only.
"""
import sys
import types
from pathlib import Path

PKG = Path(__file__).resolve().parents[1] / "blender_addon" / "kk2blender"
if "kk2blender" not in sys.modules:  # the add-on's pure modules, without its Blender parts
    pkg = types.ModuleType("kk2blender")
    pkg.__path__ = [str(PKG)]
    sys.modules["kk2blender"] = pkg
from kk2blender import audio, scenefile  # noqa: E402


def main(argv):
    if len(argv) not in (2, 4):
        print(__doc__)
        return 2
    folder = scenefile.open_folder(argv[0])
    first = int(argv[2]) if len(argv) == 4 else 0
    frames = int(argv[3]) if len(argv) == 4 else None
    rate, samples, notes = audio.mix(folder.path, folder.scene, folder.scene_tracks, folder.fps, first, frames)
    for n in notes:
        print("note:", n)
    audio.write_wav(argv[1], rate, samples)
    peak = float(abs(samples).max()) if len(samples) else 0.0
    print(f"wrote {argv[1]}: {len(samples) / rate:.2f} s at {rate} Hz, peak {peak:.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
