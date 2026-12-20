"""Add-on 0.1.18: the characters' main light, xukmi's KKP rim, empty emblems, subtitle size."""
import numpy as np

from kk2blender import emblems, texts, vertex_lights as vl


def _light(rot_fwd, colour=(1, 1, 1), intensity=1.0, on=1.0, shadow=0.8, n=3):
    """Rows of a baked directional light: identity-ish matrix with Unity +Z = rot_fwd."""
    fwd = np.asarray(rot_fwd, dtype=float) / np.linalg.norm(rot_fwd)
    up = np.array([0.0, 1.0, 0.0]) if abs(fwd[1]) < 0.9 else np.array([1.0, 0.0, 0.0])
    right = np.cross(up, fwd); right /= np.linalg.norm(right)
    up = np.cross(fwd, right)
    m = np.column_stack([right, up, fwd])
    row = list(np.column_stack([m, np.zeros(3)]).ravel()) + [*colour, intensity, 10.0, 30.0, on, shadow]
    return np.tile(np.asarray(row, dtype=float), (n, 1))


def test_main_light_is_the_brightest_directional_light_per_frame():
    a = _light((0, 0, -1), intensity=1.0)
    b = _light((1, 0, 0), intensity=0.5)
    b[2, 15] = 2.0                                     # the second light wins on the last frame
    cands = [(a, vl.light_rows(a)), (b, vl.light_rows(b))]
    col, to, best = vl.pick_main(cands, with_index=True)
    assert list(best) == [0, 0, 1]
    assert np.allclose(to[0], vl.main_dir(a)[0]) and np.allclose(to[2], vl.main_dir(b)[2])
    assert np.allclose(col[2], vl.light_rows(b)["col"][2])


def test_directional_lights_that_light_the_characters():
    assert vl.lights_characters({"type": "directional", "culling_mask": -1, "owner": "studio_light"})
    assert vl.lights_characters({"type": "directional", "name": "Directional Chara", "culling_mask": 1024})
    assert not vl.lights_characters({"type": "directional", "culling_mask": 1, "owner": "map"})
    assert not vl.lights_characters({"type": "point", "culling_mask": -1, "owner": "studio_light"})


def test_kkp_rim_settings_and_reference():
    colours = {"_KKPRimColor": [0.7387, 0.7996, 0.83, 1]}
    floats = {"_UseKKPRim": 1, "_KKPRimIntensity": 0.75, "_KKPRimSoft": 1.5, "_KKPRimAsDiffuse": 0}
    rim = vl.kkp_rim(colours, floats)
    assert rim is not None and not rim["as_diffuse"]
    assert np.allclose(rim["color"], vl.srgb_to_linear([0.7387, 0.7996, 0.83]))
    white = np.ones(3)
    assert np.allclose(vl.rim_reference(white, 1.0, rim), white)          # facing the camera: none
    edge = vl.rim_reference(white, 0.3, rim)                             # at a grazing angle: darker
    assert np.all(edge < 0.75) and np.all(edge > 0.4)
    assert vl.kkp_rim(colours, {**floats, "_UseKKPRim": 0}) is None
    assert vl.kkp_rim({"_KKPRimColor": [1, 1, 1, 0]}, floats) is None


def test_empty_emblem_is_left_undrawn():
    empty = {"shader": "Shader Forge/main_emblem", "textures": [
        {"raw": "_MainTex", "variant": "light", "file": "textures/0342.png"},
        {"raw": "_MainTex", "variant": "dark", "file": "textures/0343.png"}]}
    chosen = {"shader": "Shader Forge/main_emblem", "textures": [
        {"raw": "_MainTex", "file": "textures/0100.png"},
        {"raw": "_MainTex", "variant": "light", "file": "textures/0101.png"}]}
    assert emblems.is_empty_emblem(empty)
    assert not emblems.is_empty_emblem(chosen)
    assert not emblems.is_empty_emblem({"shader": "xukmi/MainItemPlus", "textures": []})


def test_subtitle_fits_the_games_text_bounds():
    rect = [-0.0106, -0.00099, 0.0106, 0.00099]
    assert np.isclose(texts.rect_fit((0.0212, 0.00198), rect), 1.0)
    assert np.isclose(texts.rect_fit((0.0212 * 0.7, 0.00198 * 0.7), rect), 1 / 0.7)
    assert texts.rect_fit((0, 1), rect) == 1.0
    # a Blender font wider than the game's: fitted to the width, so it stays inside the game's text
    assert np.isclose(texts.rect_fit((0.0212 * 1.5, 0.00198), rect), 1 / 1.5)
    # a game height far below the width's is ignored
    assert np.isclose(texts.rect_fit((0.0212, 0.00198), [-0.0106, -1e-5, 0.0106, 1e-5]), 1.0)


def test_kk_lit_shaders_take_the_scene_light_level():
    # the bake's own level (KK's default ambient, a white main light) leaves the bake as it is
    assert np.allclose(vl.stock_factor([0, 0, 0], [vl.BAKE_AMBIENT] * 3), 1.0)
    # the PA-15 night forest: about 0.68, the level the in-game screenshot's skin fits
    f = vl.stock_factor([-0.0245] * 3, vl.srgb_to_linear([0.318, 0.3405, 0.3885]))
    assert np.all((f > 0.64) & (f < 0.74)), f
    assert vl.takes_stock("Shader Forge/main_skin", "body")
    assert not vl.takes_stock("xukmi/SkinPlus", "body")      # xukmi keeps its _CustomAmbient
    assert not vl.takes_stock("Shader Forge/main_eye", "eye_l")
    assert not vl.takes_stock(None, "body")
