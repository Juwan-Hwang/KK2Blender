"""Add-on 0.1.17: the scene's sound rendered without Blender (audio.mix), so a chunk of a long clip
rendered on its own carries the sound the whole timeline has there."""
import numpy as np

from kk2blender import audio


class _Tracks:
    def __init__(self, rows, frame_count):
        self.rows, self.frame_count = rows, frame_count

    def names(self, prefix=""):
        return [n for n in self.rows if n.startswith(prefix)]

    def full(self, name):
        return self.rows[name]


def _rows(n, start, stop, clip=0, loop=0, gain=1.0):
    d = np.zeros((n, 9), dtype=np.float32)
    d[:, 1] = -1
    d[start:stop, 0] = 1
    d[start:stop, 1] = clip
    d[start:stop, 2] = np.arange(stop - start) / 30.0
    d[:, 5] = loop
    d[:, 8] = gain
    return d


def _scene(tmp_path, seconds=2.0, rate=1000, channels=1):
    t = np.arange(int(seconds * rate)) / rate
    data = np.stack([(t * 0.4) % 1.0 - 0.5] * channels, axis=1)  # a ramp: every sample is distinct
    audio.write_wav(tmp_path / "clip_000.wav", rate, data)
    return {"audio": {"layout": "playing,clip,time,volume,pitch,loop,mute,spatial_blend,gain",
                      "clips": [{"name": "c", "length": seconds, "file": "clip_000.wav"}]}}


def test_wav_round_trip(tmp_path):
    x = np.linspace(-0.9, 0.9, 101, dtype=np.float32)[:, None].repeat(2, axis=1)
    audio.write_wav(tmp_path / "a.wav", 22050, x)
    rate, y = audio.read_wav(tmp_path / "a.wav")
    assert rate == 22050 and y.shape == (101, 2)
    assert np.abs(y - x).max() < 1e-4


def test_mix_places_the_clip_where_its_strip_plays(tmp_path):
    scene = _scene(tmp_path)
    tracks = _Tracks({"audio:0": _rows(90, 15, 45)}, 90)
    rate, out, _ = audio.mix(tmp_path, scene, tracks, 30)
    assert rate == 1000 and out.shape == (3000, 2)
    _, clip = audio.read_wav(tmp_path / "clip_000.wav")
    # Starts at frame 15 (0.5 s) from the clip's beginning (a start after frame 0 reads the clip time,
    # 0 here), for 30 frames (1 s), silent elsewhere.
    assert np.abs(out[:500]).max() == 0 and np.abs(out[1500:]).max() == 0
    assert np.allclose(out[500:1500, 0], clip[:1000, 0], atol=1e-6)
    assert np.allclose(out[:, 0], out[:, 1])  # mono to both channels


def test_a_chunk_has_the_sound_the_whole_timeline_has_there(tmp_path):
    scene = _scene(tmp_path, seconds=4.0)
    # A sound playing from frame 0 (starts at the clip's beginning) and one starting at frame 50.
    tracks = _Tracks({"audio:0": _rows(120, 0, 120), "audio:1": _rows(120, 50, 100, gain=0.5)}, 120)
    rate, whole, _ = audio.mix(tmp_path, scene, tracks, 30)
    for first, frames in ((0, 40), (40, 40), (80, 40), (33, 7)):
        _, part, _ = audio.mix(tmp_path, scene, tracks, 30, first, frames)
        a = int(round(first * rate / 30))
        assert part.shape[0] == int(round(frames * rate / 30))
        assert np.allclose(part, whole[a:a + len(part)], atol=1e-6), (first, frames)
    # The second sound plays mid-chunk at half volume on top of the first.
    _, clip = audio.read_wav(tmp_path / "clip_000.wav")
    s = int(round(60 * rate / 30))
    assert np.allclose(whole[s, 0], clip[s, 0] + 0.5 * clip[s - int(round(50 * rate / 30)), 0], atol=1e-4)


def test_mix_keeps_the_per_frame_volume(tmp_path):
    scene = _scene(tmp_path)
    rows = _rows(30, 0, 30)
    rows[:, 8] = np.linspace(1.0, 0.0, 30)
    rate, out, _ = audio.mix(tmp_path, scene, _Tracks({"audio:0": rows}, 30), 30)
    _, clip = audio.read_wav(tmp_path / "clip_000.wav")
    spf = rate / 30
    for f in (0, 10, 29):
        i = int(round(f * spf))
        assert abs(out[i, 0] - clip[i, 0] * (1.0 - (i / spf) / 29)) < 1e-4
