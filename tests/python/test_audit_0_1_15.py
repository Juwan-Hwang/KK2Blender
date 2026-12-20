"""0.1.15: what the frame-61 audit of the PA-15 character found.

- A hidden hair part's outline copy kept drawing: its black shell covered the side of the face and the
  eye (outlines.copies_of; character.apply_hidden_materials hides both).
- A renderer's hidden frames (NaN in the bake) were taken for a material value change.
- The character light's direction is the light's Unity +Z (not its +Y after the axis swap).
(0.1.19 took the material-side light fakes of this audit out: toon_lights draws real Blender lights.)
"""

import numpy as np

from kk2blender import look, outlines, toon_lights as vl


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


def test_bake_level_is_linear():
    assert abs(vl.bake_level("xukmi/HairPlus", {"_CustomAmbient": [0.66, 0.66, 0.66, 1]}) - (0.6 + 0.3936)) < 1e-3
    assert vl.bake_level("Shader Forge/main_skin", {"_CustomAmbient": [0.1, 0.1, 0.1, 1]}) == 0.6 + vl.BAKE_AMBIENT
    assert vl.bake_level("xukmi/HairPlus", {}) == 0.6 + vl.BAKE_AMBIENT


def test_light_rows():
    rows = np.zeros((3, 20))
    rows[:, 12:15] = [0.936, 0.482, 0.952]
    rows[:, 15] = 1.106
    rows[:, 18] = [1, 1, 0]                              # switched off on the last frame
    got = vl.light_rows(rows)
    assert np.allclose(got["col"][0], vl.srgb_to_linear([0.936, 0.482, 0.952]) * 1.106)
    assert np.allclose(got["col"][2], 0.0)


def test_real_light_factor_and_split():
    # lit as the bake was drawn (white light 0.6 + ambient 0.4, facing it): the bake as it is
    assert np.allclose(vl.colour_factor([1.0] * 3, [1.0] * 3, 1.0), 1.0)
    # the shaded side still takes the main light in full (the game's flat light term)
    assert np.allclose(vl.colour_factor([0.4] * 3, [1.0] * 3, 1.0), 1.0)
    # a coloured light facing the surface adds its colour
    f = vl.colour_factor([1.2, 1.0, 1.3], [1.0] * 3, 1.0)
    assert f[0] > 1.0 and f[2] > 1.0 and np.isclose(f[1], 1.0)
    assert vl.ratio_split(1.0, 1.0) == 1.0               # facing the main light: the light bake
    assert vl.ratio_split(0.1, 1.0) == 0.0               # turned away: the dark bake
    assert 0.0 < vl.ratio_split((vl.RATIO_FROM + vl.RATIO_TO) / 2, 1.0) < 1.0


def test_main_sun_strength():
    s, rgb = vl.main_strength(np.array([[1.0, 1.0, 1.0], [0.5, 0.25, 0.0], [0, 0, 0]]))
    assert np.allclose(s, [0.6 * np.pi, 0.3 * np.pi, 0.0])
    assert np.allclose(rgb[1], [1.0, 0.5, 0.0]) and np.allclose(rgb[2], 1.0)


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
