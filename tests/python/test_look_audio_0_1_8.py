"""Studio coverage 0.1.8: the camera's look per frame (LUT grading weights and sampling, sun shafts,
background, toon globals, shadow tint, shadow modes, Post Processing v2), item material values per frame
and the scene's sound."""

import numpy as np

from conftest import write_k2t
from kk2blender import audio, item_state, k2t, look


def _ch(n, **cols):
    return {k: np.full(n, v, dtype=float) if np.isscalar(v) else np.asarray(v, dtype=float) for k, v in cols.items()}


def identity_lut(size=32):
    lut = np.zeros((size, size * size, 3))
    for b in range(size):
        for g in range(size):
            for r in range(size):
                lut[g, b * size + r] = (r / (size - 1), g / (size - 1), b / (size - 1))
    return lut


def test_lut_weights_follow_amplify_lerp():
    # LUT 0 blended 35% towards the TwoLut blend LUT 1 on frame 0; no blend LUT (identity) on frame 1;
    # Amplify off (no LUT) on frame 2; a LUT whose file is missing (index past the list) counts as identity.
    ch = _ch(4, ace_lut=[0, 0, -1, 5], ace_lut_blend=[1, -1, -1, -1], ace_blend=[0.35, 0.35, 0.0, 0.0])
    w, ident = look.lut_weights(ch, 2)
    assert np.allclose(w[0], [0.65, 0.35]) and np.isclose(ident[0], 0)
    assert np.allclose(w[1], [0.65, 0]) and np.isclose(ident[1], 0.35)
    assert np.allclose(w[2], 0) and np.isclose(ident[2], 1)
    assert np.allclose(w[3], 0) and np.isclose(ident[3], 1)
    assert np.allclose(w.sum(axis=1) + ident, 1)


def test_lut_lookup_identity_and_inverse():
    lut = identity_lut()
    rgb = np.array([[0.0, 0.0, 0.0], [1.0, 1.0, 1.0], [0.2, 0.55, 0.81], [0.123, 0.987, 0.5]])
    assert np.allclose(look.lut_lookup(rgb, lut), rgb, atol=1e-6)
    inv = 1.0 - lut
    assert np.allclose(look.lut_lookup(rgb, inv), 1.0 - rgb, atol=1e-6)


def test_channels_reads_the_layout_and_fills_gaps(tmp_path):
    layout = ["ace_lut", "ace_blend", "line_width"]
    rec = np.array([[2, 0.5, 0.3], [2, 0.6, 0.31]])
    write_k2t(tmp_path / "s.k2t", 3, [("effects", "effects", 1, rec, False)], {"effects_layout": layout})
    ch = look.channels(k2t.read(tmp_path / "s.k2t"))
    assert ch["ace_lut"].tolist() == [2, 2, 2]
    assert np.allclose(ch["ace_blend"], [0.5, 0.5, 0.6])
    assert look.channels(None) is None


def test_sun_beams_off_behind_the_camera():
    ch = _ch(3, sun_shafts_on=[1, 1, 0], sun_z=[2.0, -1.0, 2.0], sun_x=0.3, sun_y=0.7, sun_intensity=1.15,
             sun_max_radius=0.75, sun_threshold_r=0.5, sun_threshold_g=0.5, sun_threshold_b=0.5, sun_r=1, sun_g=0.9, sun_b=0.8)
    b = look.sun_beams(ch)
    assert b["strength"][0] > 0 and b["strength"][1] == 0 and b["strength"][2] == 0
    assert np.isclose(b["x"][0], 0.3) and np.isclose(b["threshold"][0], 0.5)
    assert look.sun_beams(_ch(2, sun_shafts_on=0)) is None


def test_background_layers():
    ch = _ch(3, clear_flags=[2, 1, 1], skybox=[0, 0, -1], bg_image=[-1, -1, 0], bg_r=0.5, bg_g=0.5, bg_b=0.5)
    p = look.background(ch, 1, 1)
    assert p["sky"][:, 0].tolist() == [0, 1, 0]  # only while the camera clears to the skybox
    assert p["image"][:, 0].tolist() == [0, 0, 1]
    assert p["color"].shape == (3, 3)


def test_toon_globals_new_and_old_exports():
    ch = _ch(2, ambient_shadow_r=0.5, ambient_shadow_g=0.5, ambient_shadow_b=0.6, ambient_shadow_a=[0.15, 0.3],
             line_width=0.307, line_color_a=0.0)
    g = look.toon_globals(ch, None)
    assert g["ambient"].shape == (2, 3) and np.allclose(g["ambient_strength"], [0.15, 0.3])
    assert np.allclose(g["line_width"], 0.307) and np.allclose(g["line_color_alpha"], 0)
    # 0.1.5-0.1.7: scene.json effects; the ambient shadow needs its strength (0.1.8 only).
    old = look.toon_globals(None, {"line_width": 0.307, "line_color": 1, "ambient_shadow": [0.5, 0.5, 0.5, 1]})
    assert set(old) == {"line_width", "line_color_alpha"} and np.allclose(old["line_color_alpha"], 0)
    new = look.toon_globals(None, {"ambient_shadow": [0.5, 0.5, 0.5, 1], "ambient_shadow_strength": 0.85})
    assert np.allclose(new["ambient_strength"], 0.15)
    assert np.isclose(look.outline_thickness([0.32])[0], look.KKBP_OUTLINE)
    assert np.isclose(look.outline_thickness([0.16])[0], look.KKBP_OUTLINE / 2)


def test_shadow_tint_matches_kkbp_model():
    # White shadow colour: no tint whatever the ambient; KKBP's default shadow colour under the maker light.
    assert np.allclose(look.shadow_tint([1, 1, 1], [0.15] * 3, 0.15), 1)
    t = look.shadow_tint([0.764, 0.88, 1.0], [0.15] * 3, 0.15)
    s = 1 - 0.85 * 0.85
    assert np.isclose(t[0], 1 - (2 - 2 * 0.764) * (1 - s))
    dark = look.shadow_tint([0.3, 0.3, 0.3], [0.15] * 3, 0.15)
    assert np.allclose(dark, 2 * s * 0.3)


def test_shadow_modes():
    casts, only = look.shadow_modes([0, 1, 5, 3, 7, np.nan])
    assert casts.tolist() == [False, True, True, True, True, True]
    assert only.tolist() == [False, False, False, True, True, False]


def test_post_processing_merge_and_notes():
    lookinfo = {"post_processing": {"layer": True, "volumes": [
        {"priority": 0, "weight": 1, "effects": [
            {"type": "Bloom", "params": {"enabled": {"value": True, "override": True},
                                         "intensity": {"value": 5.0, "override": True},
                                         "threshold": {"value": 2.0, "override": False}}},
            {"type": "Grain", "params": {"enabled": {"value": True, "override": True}}},
            {"type": "Vignette", "params": {"enabled": {"value": False, "override": True}}}]},
        {"priority": 1, "weight": 1, "effects": [
            {"type": "Bloom", "params": {"intensity": {"value": 3.0, "override": True}}},
            {"type": "ColorGrading", "params": {"enabled": {"value": True, "override": True},
                                                "temperature": {"value": 20.0, "override": True},
                                                "tonemapper": {"value": "ACES", "override": True}}}]}]}}
    on, notes = look.post_processing(lookinfo)
    assert on["Bloom"]["intensity"] == 3.0 and "threshold" not in on["Bloom"]
    assert "Vignette" not in on and "Grain" in on
    assert any("Grain" in n for n in notes) and any("temperature" in n for n in notes) and any("ACES" in n for n in notes)
    assert look.post_processing({"post_processing": {"layer": False}}) == ({}, [])


def test_item_material_values_override_studio_settings():
    meta = {"material": "m (Instance)", "colors": ["_Color", "_ShadowColor"], "floats": ["_LightCancel", "_LineWidthS"],
            "vectors": [], "textures": ["_MainTex"]}
    n = 3
    data = np.zeros((n, 4 + 4 + 1 + 1 + 5))
    data[:, 0:4] = [[1, 0, 0, 1], [0.5, 0, 0, 1], [0, 0, 0, 1]]
    data[:, 4:8] = [0.3, 0.3, 0.3, 1]
    data[:, 8] = [0, 0.5, 1]
    data[:, 9] = 2
    data[:, 10:15] = [[0, 0, 0, 1, 1], [0, 0.1, 0, 1, 1], [1, 0.2, 0, 1, 1]]
    data[0] = np.nan  # not sampled yet: takes the next row
    vals = item_state.material_values(meta, data)
    st = item_state.override_state(None, vals, n)
    assert np.allclose(st["colors"][:, 0, 0], [0.5, 0.5, 0])
    assert np.allclose(st["colors"][:, 6, :3], 0.3)
    assert np.allclose(st["light_cancel"], [0.5, 0.5, 1]) and np.allclose(st["line_width"], 2)
    assert item_state.texture_swapped({"_MainTex": vals["_MainTex"]}) == ["_MainTex"]
    header = {"mat:item:7:0:0": meta, "mat:item:7:1:0": {"material": "other"}}
    assert item_state.item_material_channel(header, 7, 0, "m (Instance)") == "mat:item:7:0:0"
    assert item_state.item_material_channel(header, 7, 1, "m (Instance)") is None
    assert item_state.item_material_channel(header, 7, None, "m (Instance)") is None


def test_scene_warnings_with_the_look():
    effects = {"ace": {"no": 3, "blend": 0.35}, "sun_shafts": {"enable": True}, "shadow": True,
               "ambient_shadow": [0.2, 0.2, 0.2, 1]}
    old = item_state.scene_warnings(effects, {"sun": 1})
    assert len(old) == 4 and all("re-export" in w for w in old)
    assert item_state.scene_warnings(effects, {"sun": 1}, has_look=True) == []


def _audio_rows(playing, clip, time, loop=0, gain=1.0, pitch=1.0):
    n = len(playing)
    d = np.zeros((n, 9))
    d[:, 0], d[:, 1], d[:, 2] = playing, clip, time
    d[:, 3] = gain
    d[:, 4] = pitch
    d[:, 5] = loop
    d[:, 8] = gain
    return d


def test_audio_segments_starts_stops_restarts():
    # Plays from frame 0 (BGM already playing: starts at 0 s), stops, starts again mid-clip, then restarts.
    d = _audio_rows([1, 1, 0, 1, 1, 1], [0, 0, -1, 0, 0, 0], [5.0, 5.1, 0, 0.5, 0.6, 0.0])
    segs = audio.segments("audio:0", d)
    assert [(s.start, s.end) for s in segs] == [(0, 2), (3, 5), (5, 6)]
    assert segs[0].offset == 0.0 and np.isclose(segs[1].offset, 0.5)
    # A looping clip wrapping around is one segment; a clip change starts another.
    d = _audio_rows([1, 1, 1, 1], [0, 0, 0, 1], [9.0, 0.1, 0.2, 0.0], loop=1)
    assert [(s.start, s.end, s.clip) for s in audio.segments("a", d)] == [(0, 3, 0), (3, 4, 1)]


def test_audio_strip_plan_loops_and_cuts():
    seg = audio.Segment("a", 0, 10, 100, 0.0, True, np.ones(90), 1.0)
    plan = audio.strip_plan(seg, 1.0, 30)  # a 1 s loop over 90 frames: three strips
    assert plan == [(10, 0.0, 30), (40, 0.0, 30), (70, 0.0, 30)]
    seg = audio.Segment("a", 0, 0, 100, 0.5, False, np.ones(100), 1.0)
    assert audio.strip_plan(seg, 2.0, 30) == [(0, 0.5, 45)]  # ends with the clip


def test_audio_plan_notes(tmp_path):
    rows = _audio_rows([1, 1], [0, 0], [0, 0.1], pitch=1.5)
    write_k2t(tmp_path / "s.k2t", 2, [("audio:0", "audio", 0, rows, False)])
    scene = {"audio": {"layout": "playing,clip,time,volume,pitch,loop,mute,spatial_blend,gain",
                       "clips": [{"name": "bgm01", "file": None, "length": 3.0}]}}
    segs, clips, notes = audio.plan(scene, k2t.read(tmp_path / "s.k2t"))
    assert len(segs) == 1 and any("bgm01" in n for n in notes) and any("pitch" in n for n in notes)
    assert audio.plan({}, None)[0] == []
