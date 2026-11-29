"""Studio coverage (add-on 0.1.7): per-renderer item visibility, item material settings per frame, the
body alpha mask with the clothes off, lights per frame, rig handles under a character's bones, screen
effect items, scene warnings. Cases are taken from the real export kk2b_20261129_001415."""

import json

import numpy as np

from kk2blender import item_state, rigs


def test_part_hidden_follows_its_renderer_track():
    item_hidden = np.array([False, False, False, True])
    vis = np.array([[1, 1], [1, 0], [1, 0], [1, 1]], dtype=float)
    assert item_state.part_hidden(item_hidden, vis, 0, True).tolist() == [False, False, False, True]
    assert item_state.part_hidden(item_hidden, vis, 1, True).tolist() == [False, True, True, True]
    # NaN (no sample yet) counts as shown.
    vis[0, 1] = np.nan
    assert not item_state.part_hidden(item_hidden, vis, 1, True)[0]


def test_part_hidden_old_and_static_exports():
    item_hidden = np.zeros(3, dtype=bool)
    # Before 0.1.7: no marks, no track: the part shows with its item.
    assert not item_state.part_hidden(item_hidden, None, None, None).any()
    # A glb mark without a track (track missing): a part hidden at export stays hidden.
    assert item_state.part_hidden(item_hidden, None, 2, False).all()
    # An index beyond the track's width falls back to the mark.
    assert not item_state.part_hidden(item_hidden, np.ones((3, 1)), 5, True).any()
    assert item_state.renderer_index({"kk2b_renderer": 3.0}) == 3
    assert item_state.renderer_index({}) is None


def _mat_rows(n, **cols):
    t = np.zeros((n, item_state.ITEM_MAT_WIDTH))
    t[:, 0:32] = 1.0
    for k, v in cols.items():
        sl = item_state.ITEM_MAT[k]
        t[:, sl] = v
    return t


def test_mat_track_layout_and_gaps():
    t = _mat_rows(4, emission_power=np.array([0, 0.5, 1, 1]), light_cancel=0.25, line_width=2.0)
    t[0, :] = np.nan  # the item didn't exist on frame 0
    m = item_state.mat_track(t)
    assert m["colors"].shape == (4, 8, 4)
    assert m["emission_power"].tolist() == [0.5, 0.5, 1, 1]
    assert m["light_cancel"].tolist() == [0.25] * 4
    assert item_state.mat_track(np.zeros((3, 14))) is None
    assert item_state.mat_track(None) is None


def test_colour_ratio_and_emission():
    colors = np.array([[1, 0.5, 0, 1], [0.5, 0.5, 0, 1], [1, 0.25, 0, 1]], dtype=float)
    r = item_state.tint_ratio(colors, [1, 0.5, 0, 1])
    assert np.allclose(r[0], [1, 1, 1]) and np.allclose(r[1], [0.5, 1, 1]) and np.allclose(r[2], [1, 0.5, 1])
    assert item_state.tint_ratio(np.tile([1, 0.5, 0, 1], (3, 1)), [1, 0.5, 0, 1]) is None
    assert item_state.tint_ratio(colors, None) is None
    m = item_state.mat_track(_mat_rows(2, emission=np.array([[1, 0.5, 0, 1], [1, 0.5, 0, 1]]),
                                       emission_power=np.array([0.0, 2.0])))
    e = item_state.emission_rgb(m)
    assert e[0].tolist() == [0, 0, 0] and e[1].tolist() == [2, 1, 0]
    assert item_state.changes(e)


def test_outline_thickness_scales_with_item_and_global_width():
    assert np.isclose(item_state.outline_thickness(1.0, 0.5), 0.0015)
    assert np.isclose(item_state.outline_thickness(2.0, 0.25), 0.0015)
    assert item_state.outline_thickness(0.0, 0.5) == 0
    assert np.isclose(item_state.outline_thickness(1.0, None), 0.0015)


def test_body_alpha_mask_off_with_the_clothes_off():
    # Kondo Takuma in kk2b_20261129_001415: every clothes state is 3 (off) on every frame, so the game
    # draws his whole body (_alpha_a = _alpha_b = 0); KKBP's outfit mask made him see-through.
    clothes = np.full((5, 9), 3.0)
    assert item_state.mask_off_frames(clothes).all()
    dressed = np.zeros((3, 9))
    assert not item_state.mask_off_frames(dressed).any()
    half = np.array([[1.0], [2.0], [3.0], [0.0]])
    assert item_state.body_mask_flags(half).tolist() == [[0, 1], [0, 1], [0, 0], [1, 1]]
    assert item_state.mask_off_frames(half).tolist() == [False, False, True, False]


def test_lights_shadow_and_chara_light():
    t = np.zeros((3, 20))
    t[:, 19] = [0.0, 0.8, 0.8]
    assert item_state.light_shadow(t).tolist() == [False, True, True]
    assert item_state.is_chara_light({"owner": "other", "path": "StudioScene/Light Chara/Directional Chara"})
    assert not item_state.is_chara_light({"owner": "map", "path": "Map/Directional Light", "name": "Sun"})


def test_screen_effect_items():
    vignette = {"name": "Vignette", "asset": {"bundle": "studio/xukmi/xukmifx.unity3d", "file": "Vignette"}}
    assert item_state.is_screen_effect(vignette)
    sphere = {"name": "sphere", "asset": {"bundle": "studio/item_shape.unity3d"}}
    assert not item_state.is_screen_effect(sphere, [{"extras": {"kk2b_shader": "Shader Forge/main_item_studio"}}])
    assert item_state.is_screen_effect({"name": "x"}, [{"extras": {"kk2b_shader": "xukmi/FX/Vignette"}}])
    assert not item_state.is_screen_effect({"name": "x"}, [])


def test_rig_handle_under_a_character_bone_keeps_its_scale_noise():
    # Spheres 207 and 288 of kk2b_20261129_001415 hang below 祀's hand bones and inherit a 1.003 scale.
    rows = np.zeros((1, 12))
    rows[0, [0, 5, 10]] = [1.0031, 1.0025, 1.0005]
    assert rigs.handle_sized(rows)
    rows[0, [0, 5, 10]] = [1.5, 1.5, 1.5]
    assert not rigs.handle_sized(rows)


def test_scene_warnings():
    effects = {"ace": {"no": 3, "blend": 0.35}, "sun_shafts": {"enable": False}, "shadow": True,
               "ambient_shadow": [0.5019608, 0.5019608, 0.5019608, 1]}
    w = item_state.scene_warnings(effects)
    assert len(w) == 1 and "LUT 3" in w[0]
    w = item_state.scene_warnings({"sun_shafts": {"enable": True}, "shadow": False, "ambient_shadow": [0.2, 0.2, 0.2, 1]},
                                  {"sun": 2})
    assert len(w) == 4 and any("night" in x for x in w)
    assert item_state.scene_warnings(None) == []
