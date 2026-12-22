"""Add-on 0.1.21: a Studio point light draws Unity's falloff: radius a fifth of its range with soft
falloff, P / (4 pi^2 (d^2 + R^2)), instead of an inverse square fitted at the characters' centre."""
import math
from pathlib import Path

import numpy as np

from kk2blender import toon_lights


def test_radius_gives_unitys_falloff():
    rng, inten = 34.379, 1.106
    p = toon_lights.light_power("point", inten, rng)
    r = float(toon_lights.point_radius(rng))
    assert math.isclose(r, rng / 5)
    for d in (0.0, 0.5, 1.15, 3.46, 10.0, 30.0):
        blender = p / (4 * math.pi ** 2 * (d * d + r * r))
        unity = 0.6 * inten / (1 + 25 * d * d / rng ** 2)
        assert math.isclose(blender, unity, rel_tol=1e-9), (d, blender, unity)
    assert np.allclose(toon_lights.point_radius([10.0, 0.0]), [2.0, 0.02])


def test_no_inverse_square_fit_left():
    src = Path(toon_lights.__file__).parent
    text = "\n".join(p.read_text(encoding="utf-8") for p in src.glob("*.py"))
    assert "fit_point_lights" not in text and "kk2b_fitted" not in text
    staging = (src / "staging.py").read_text(encoding="utf-8")
    assert "point_radius(rng)" in staging and "use_soft_falloff = True" in staging
