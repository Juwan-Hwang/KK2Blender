"""0.1.16: what the PA-15 headphone audit found.

- Material Editor's BetterMatcap draws its `_Matcap` texture (a lit metal sphere) by the view-space
  reflection, unlit; KKBP bakes it to the matcap's flat average, a dark grey the grading takes to black
  (matcap.py draws the lookup instead).
"""

from pathlib import Path
from types import SimpleNamespace

import numpy as np

from kk2blender import matcap

PKG = Path(__file__).resolve().parents[2] / "blender_addon" / "kk2blender"


def test_matcap_shaders_are_recognised_but_not_xukmi():
    tex = SimpleNamespace(raw="_Matcap", file=Path("/x/textures/0088.png"))
    main = SimpleNamespace(raw="_MainTex", file=Path("/x/textures/0089.png"))
    m = SimpleNamespace(shader="BetterMatcap", textures=(tex, main))
    assert matcap.matcap_texture(m) is tex
    assert matcap.matcap_texture(SimpleNamespace(shader="Goo", textures=(tex,))) is None
    assert matcap.matcap_texture(SimpleNamespace(shader="BetterMatcap2", textures=(tex,))) is tex
    assert matcap.matcap_texture(SimpleNamespace(shader="xukmi/MainItemPlus", textures=(tex,))) is None
    assert matcap.matcap_texture(SimpleNamespace(shader="BetterMatcap", textures=(main,))) is None


def test_matcap_uv_follows_better_matcap():
    # a surface facing the camera reflects straight back: the matcap's centre
    assert np.allclose(matcap.matcap_uv([0, 0, -1.5], [0, 0, 1]), [0.5, 0.5])
    # BetterMatcap's own formula on an unnormalised position, checked by hand
    p, n = np.array([0.2, 0.1, -1.0]), np.array([0.6, 0.0, 0.8])
    r = p - 2 * (p @ n) * n
    want = r[:2] / (2 * np.sqrt(r[0] ** 2 + r[1] ** 2 + (r[2] + 1) ** 2)) + 0.5
    assert np.allclose(matcap.matcap_uv(p, n), np.clip(want, 0, 1))
    # a normal turned right moves the lookup right
    assert matcap.matcap_uv([0, 0, -1.5], [0.5, 0, 0.866])[0] > 0.5


def test_mean_linear_is_the_srgb_average_linearised():
    px = np.array([[0.25, 0.5, 1.0, 1.0], [0.25, 0.5, 1.0, 0.0]], dtype=np.float32).ravel()
    got = matcap.mean_linear(px, 4)
    assert np.allclose(got, matcap.srgb_to_linear([0.25, 0.5, 1.0]))
