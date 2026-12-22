"""Add-on 0.1.21: PostProcessingEffect's bloom drawn as the stack draws it (soft-knee threshold, a
pyramid of levels added back up, 2^(intensity/10) - 1) instead of one Blender glare above the
threshold, which drew nothing where the scene stays under 1.0."""
from pathlib import Path

import numpy as np

from kk2blender import look

PA15_BLOOM = {"intensity": 5.78, "threshold": 1.0, "softKnee": 0.5, "clamp": 65472, "diffusion": 7,
              "anamorphicRatio": 0, "color": [1, 1, 1, 1], "enabled": True}


def test_plan_follows_the_stack():
    plan = look.pp_bloom_plan(PA15_BLOOM, 1920, 1080)
    assert abs(plan["gain"] - (2 ** 0.578 - 1)) < 1e-9
    assert plan["threshold"] == 1.0 and abs(plan["knee"] - 0.5) < 1e-4
    # floor(log2(960) + 7 - 10) = 6 levels at 1080p and at 720p, 7 at 4K
    assert plan["levels"] == 6 and len(plan["sigmas"]) == 6
    assert look.pp_bloom_plan(PA15_BLOOM, 1280, 720)["levels"] == 6
    assert look.pp_bloom_plan(PA15_BLOOM, 3840, 2160)["levels"] == 7
    assert look.pp_bloom_plan({"intensity": 0}, 1920, 1080) is None
    assert look.pp_bloom_plan(None, 1920, 1080) is None
    # the threshold is a gamma value taken to linear (Mathf.GammaToLinearSpace)
    assert abs(look.pp_bloom_plan({"intensity": 1, "threshold": 0.5}, 64, 64)["threshold"] - 0.214) < 1e-3


def test_soft_knee_gathers_below_the_threshold():
    plan = look.pp_bloom_plan(PA15_BLOOM, 1920, 1080)
    pre = look.pp_bloom_prefilter(np.array([[0.4, 0.4, 0.4], [0.75, 0.75, 0.75], [1.0, 1.0, 1.0],
                                            [2.0, 1.0, 0.5]]), plan)
    assert np.all(pre[0] == 0)  # under threshold - knee: nothing
    assert np.allclose(pre[1], 0.75 * (0.25 ** 2 / 2.0) / 0.75, atol=1e-4)  # the quadratic knee
    assert np.allclose(pre[2], 0.125, atol=1e-4)  # at the threshold: (knee)^2 / (4 knee)
    assert np.allclose(pre[3], np.array([2.0, 1.0, 0.5]) * 0.5, atol=1e-4)  # above: (br - thr) / br


def test_bloom_lifts_a_dark_piece_beside_white_hair():
    """A 0.07 grey strip beside a white (1.0) area comes out lifted enough that the PA-15 scene's
    grading leaves it dark rather than black."""
    plan = look.pp_bloom_plan(PA15_BLOOM, 256, 128)
    img = np.full((128, 256, 3), 0.07)
    img[:, :120] = 1.0
    out = look.pp_bloom(img, plan)
    beside = out[64, 126, 0]
    assert 0.1 < beside < 0.3, beside
    far = out[64, 250, 0]
    assert far < beside


def test_effects_draw_the_stack_bloom_before_its_grading():
    src = (Path(look.__file__).parent / "effects.py").read_text(encoding="utf-8")
    assert "def add_pp_bloom(" in src and "look.pp_bloom_plan(" in src
    i_bloom = src.index("current = add_pp_bloom(b, current, bloom_plan)")
    i_grade = src.index("current = add_pp_grading(b, current, cg)")
    assert i_bloom < i_grade
