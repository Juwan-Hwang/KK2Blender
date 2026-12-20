"""Add-on 0.1.19: every light is a real Blender light; nothing multiplies a material by a scene value."""
import math

import numpy as np

from kk2blender import toon_lights as vl


def test_light_units_match_the_toon_measure():
    from kk2blender.toon_lights import light_power, lights_only_characters
    # a sun of strength S reads S / pi on a white diffuse: Unity intensity 1 -> 0.6
    assert math.isclose(light_power("directional", 1.0, 10.0) / math.pi, 0.6)
    # a point light reads P / (4 pi^2 d^2): 0.6 I at a fifth of its range
    p = light_power("point", 1.106, 34.379)
    d = 34.379 / 5
    assert math.isclose(p / (4 * math.pi ** 2 * d * d), 0.6 * 1.106)
    assert lights_only_characters({"culling_mask": 1024})
    assert not lights_only_characters({"culling_mask": -1})
    assert not lights_only_characters({})


def test_no_material_light_fakes_left():
    from pathlib import Path
    src = Path(vl.__file__).parent
    assert not (src / "vertex_lights.py").exists()
    text = "\n".join(p.read_text(encoding="utf-8") for p in src.glob("*.py"))
    for gone in ("set_scene_light", "stock_factor", "pick_slots", "takes_point_lights", "prop_scene_light"):
        assert gone not in text, gone
