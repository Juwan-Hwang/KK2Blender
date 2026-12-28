"""Additive Studio items (add-on 0.1.22): main_item_studio_add adds its glow, its black adds nothing."""

import numpy as np

from kk2blender import item_additive


def test_shader_kinds():
    assert item_additive.kind("Shader Forge/main_item_studio_add") == "studio_add"
    assert item_additive.kind("Koikano/main_add") == "add"
    assert item_additive.kind("Legacy Shaders/Particles/Additive") == "add"
    for s in ("Shader Forge/main_item_studio", "Shader Forge/main_item_studio_alpha", "KKUTS", "", None,
              "Shader Forge/main_item_ditherd"):
        assert item_additive.kind(s) is None, s


def test_studio_add_matches_the_game_program():
    # Export kk2b_20261218_153304, 色影 on tokai teio's face: red radial texture on black, colour 1 magenta.
    magenta = (1.0, 0.0, 0.857142448)
    black = item_additive.studio_add_rgb([0, 0, 0, 1], magenta, (0.96,) * 3, (0.96,) * 3)
    assert np.allclose(black, 0.0)  # the card's black part adds nothing (Blend One One)
    centre = item_additive.studio_add_rgb([223 / 255, 0, 0, 1], magenta, (0.96,) * 3, (0.96,) * 3)
    assert np.allclose(centre, np.array(magenta) * 223 / 255)
    # Green and blue pick colours 2 and 3; the brightest channel wins (max), alpha scales all.
    out = item_additive.studio_add_rgb([[0, 1, 0], [0, 0, 1], [1, 1, 0]], (1, 0, 0), (0, 1, 0), (0, 0, 1), 0.5)
    assert np.allclose(out, [[0, 0.5, 0], [0, 0, 0.5], [0, 0.5, 0]])
    # Red is masked by the other channels to the 8th power, as the bytecode does.
    r = item_additive.studio_add_rgb([0.9, 0.8, 0.0], (1, 1, 1), (0, 0, 0), (0, 0, 0))
    assert np.allclose(r, 0.9 - 0.8 ** 8)


def test_item_colours_follow_the_item_or_the_material():
    st = {"colors": np.tile(np.array([[1, 0, 0.5, 1], [0.2, 0.3, 0.4, 1], [0.5, 0.5, 0.5, 1]] + [[1, 1, 1, 1]] * 5),
                            (3, 1, 1))}
    c = item_additive.item_colors(st, 3, (0, 1, 0, 1), True)
    assert c.shape == (3, 3, 3) and np.allclose(c[0, 0], (1, 0, 0.5)) and np.allclose(c[2, 1], (0.2, 0.3, 0.4))
    c = item_additive.item_colors(st, 3, (0, 1, 0, 1), False)
    assert np.allclose(c[:, 0], (0, 1, 0)) and np.allclose(c[:, 1:], 1.0)


def test_plain_add_uses_texture_alpha():
    # Particles/Additive (map sky and candle cards): tex.rgb x tex.a with the default tint.
    out = item_additive.plain_add_rgb([[1, 0.5, 0, 0.5], [1, 1, 1, 0]], (1, 1, 1))
    assert np.allclose(out, [[0.5, 0.25, 0], [0, 0, 0]])
