"""0.1.15: what the frame-61 audit of the PA-15 character found.

- A hidden hair part's outline copy kept drawing: its black shell covered the side of the face and the
  eye (outlines.copies_of; character.apply_hidden_materials hides both).
- A renderer's hidden frames (NaN in the bake) were taken for a material value change.
- Studio's point lights tint xukmi's shaders in the game; KKBP's light/dark bake can't (vertex_lights).
- The character light's direction is the light's Unity +Z (not its +Y after the axis swap); the toon
  split built on it is off until the game's aim of that light is known (vertex_lights.TOON_SPLIT).
"""

import numpy as np

from kk2blender import look, outlines, vertex_lights as vl


class Mat(dict):
    def __init__(self, name, **keys):
        super().__init__(keys)
        self.name = name


def test_outline_copies_are_found_by_the_material_they_outline():
    hair, hair2 = Mat("cf_m_hair_f_113_00", kkbp_id="cf_m_hair_f_113_00"), Mat("x", kkbp_id="x")
    o1 = Mat("Outline cf_m_hair_f_113_00", kkbp_outline="cf_m_hair_f_113_00")
    o1b = Mat("Outline cf_m_hair_f_113_00.001", kkbp_outline="cf_m_hair_f_113_00")
    got = outlines.copies_of([hair, o1, None, o1, hair2, o1b])
    assert list(got) == ["cf_m_hair_f_113_00"]
    assert got["cf_m_hair_f_113_00"] == [o1, o1b]  # each copy once, the hair itself never


def test_hidden_frames_hold_the_value_and_are_no_change():
    v = np.array([[0.9, 0.96, 0.95, 1.0]] * 5)
    v[2:4] = np.nan
    held = look.held_rows(v)
    assert not np.isnan(held).any()
    assert np.all(np.isclose(held, held[:1]))           # a gap isn't a change
    w = v.copy()
    w[0] = np.nan
    w[4] = [0.5, 0.5, 0.5, 1.0]
    held = look.held_rows(w)
    assert np.allclose(held[0], held[1]) and np.allclose(held[4], [0.5, 0.5, 0.5, 1.0])
    assert look.held_rows(np.ones((3, 2))).shape == (3, 2)


def test_which_shaders_take_point_lights():
    assert vl.takes_point_lights("xukmi/HairPlus", {"_DisablePointLights": 0})
    assert vl.takes_point_lights("xukmi/MainItemPlus", {})
    assert not vl.takes_point_lights("xukmi/MainItemPlus", {"_DisablePointLights": 1})
    assert not vl.takes_point_lights("Shader Forge/main_skin", {})
    assert not vl.takes_point_lights(None, None)


def test_custom_ambient_is_linear():
    assert abs(vl.custom_ambient({"_CustomAmbient": [0.66, 0.66, 0.66, 1]}) - 0.3936) < 1e-3
    assert abs(vl.custom_ambient({}) - vl.custom_ambient({"_CustomAmbient": [0.666666, 0.666666, 0.666666]})) < 1e-9


def test_light_rows_and_slots():
    rows = np.zeros((3, 20))
    rows[:, 12:15] = [0.936, 0.482, 0.952]
    rows[:, 15] = 1.106
    rows[:, 16] = 34.379
    rows[:, 18] = [1, 1, 0]                              # switched off on the last frame
    got = vl.light_rows(rows)
    assert np.allclose(got["col"][0], vl.srgb_to_linear([0.936, 0.482, 0.952]) * 1.106)
    assert np.allclose(got["col"][2], 0.0)
    assert np.allclose(got["atten"], 25.0 / 34.379 ** 2)
    weak = {"col": np.full((3, 3), 0.1)}
    strong = {"col": np.full((3, 3), 0.9)}
    off = {"col": np.zeros((3, 3))}
    assert vl.pick_slots([weak, off, strong]) == [strong, weak]
    assert len(vl.pick_slots([dict(strong) for _ in range(6)])) == 4


def test_factor_matches_the_game_terms():
    n, p = (0.0, 0.0, 1.0), (0.0, 0.0, 0.0)
    ca = 0.3936
    # nothing but the bake's own white main light: the bake as it is
    assert np.allclose(vl.factor(n, p, [], (0, 0, 0), ca), 1.0)
    # a dimmer main light darkens by its share of the shading
    assert np.allclose(vl.factor(n, p, [], (-0.5, -0.5, -0.5), ca), 1 - 0.3 / (0.6 + ca))
    purple = (np.array([0.95, 0.22, 0.99]), 25.0 / 34.379 ** 2)
    front = vl.factor(n, p, [((0, 0, 1.0), *purple)], (0, 0, 0), ca)
    back = vl.factor(n, p, [((0, 0, -1.0), *purple)], (0, 0, 0), ca)
    assert np.allclose(back, 1.0)                        # behind the surface: no light
    assert front[0] > front[1] and front[2] > front[1]   # purple: red and blue up most
    assert np.allclose(front, 1 + 0.6 * purple[0] / (0.6 + ca), atol=1e-6)
    far = vl.factor(n, p, [((0, 0, 40.0), *purple)], (0, 0, 0), ca)
    assert np.allclose(far, 1.0)                         # past the range
    assert vl.ramp(0.0) == 0.0 and vl.ramp(1.0) == 1.0 and 0.0 < vl.ramp(0.3) < 1.0


def test_toon_split_follows_the_character_light():
    n, p = (0.0, 0.0, 1.0), (0.0, 0.0, 0.0)
    f, toon = vl.factor(n, p, [], (0, 0, 0), 0.39, to_main=(0.0, 0.0, 1.0))
    assert np.allclose(f, 1.0) and toon == 1.0          # facing the light: the light bake
    _, toon = vl.factor(n, p, [], (0, 0, 0), 0.39, to_main=(0.0, 1.0, 0.0))
    assert toon == 0.0                                   # side on: the dark bake
    _, toon = vl.factor(n, p, [], (0, 0, 0), 0.39, to_main=(0.0, 0.0, -1.0))
    assert toon == 0.0                                   # from behind
    purple = (np.array([0.95, 0.22, 0.99]), 25.0 / 34.379 ** 2)
    _, toon = vl.factor(n, p, [((0, 0, 1.0), *purple)], (0, 0, 0), 0.39, to_main=(0.0, 1.0, 0.0))
    assert toon == 1.0                                   # a vertex light lifts the split too, as in xukmi


def test_toon_split_is_on():
    # 0.1.18: on, with the character light's shadow measured by EEVEE (vertex_lights._group)
    assert vl.TOON_SPLIT is True


def test_which_materials_take_the_toon_split():
    assert vl.takes_toon("xukmi/HairPlus", "hair")
    assert vl.takes_toon("Shader Forge/main_skin", "face")
    assert vl.takes_toon("Shader Forge/main_item", None)
    for shader, role in (("Shader Forge/toon_eye_lod0", "eye_l"), ("Shader Forge/toon_eyew_lod0", "eyebrow"),
                         ("Shader Forge/main_alpha", "eyeline_upper"), ("Shader Forge/toon_nose_lod0", "nose_line"),
                         ("Shader Forge/main_item", "teeth"), ("Shader Forge/toon_glasses_lod0", "tears")):
        assert not vl.takes_toon(shader, role), (shader, role)


def test_character_light_direction_from_the_bake():
    # Unity: a light with identity rotation shines down +Z; one turned 90 degrees about X shines down -Y.
    rows = np.zeros((2, 20))
    rows[0, :12] = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]
    rows[1, :12] = [1, 0, 0, 0, 0, 0, -1, 0, 0, 1, 0, 0]
    d = vl.main_dir(rows)
    assert np.allclose(np.linalg.norm(d, axis=1), 1.0)
    from kk2blender import space
    want0 = -(space.C_UNITY[:3, :3] @ np.array([0.0, 0.0, 1.0]))
    want1 = -(space.C_UNITY[:3, :3] @ np.array([0.0, -1.0, 0.0]))
    assert np.allclose(d[0], want0) and np.allclose(d[1], want1)
