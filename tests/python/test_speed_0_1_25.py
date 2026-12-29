"""Add-on 0.1.25: faster EEVEE renders (shadow resolution 0.5 and 32 samples for Final; a slow 64-sample
Final HQ at full shadow resolution kept) and additive cards out of the shadows."""
import importlib
import sys
import types


def _render_settings():
    sys.modules.setdefault("bpy", types.ModuleType("bpy"))
    return importlib.import_module("kk2blender.render_settings")


def test_final_is_the_fast_preset_and_hq_keeps_the_old_quality():
    rs = _render_settings()
    final, hq = rs.PRESETS["final"], rs.PRESETS["final_hq"]
    assert final.engine == "BLENDER_EEVEE" and final.width == 1920
    assert final.samples == 32 and final.shadow_resolution == 0.5
    assert hq.samples == 64 and hq.shadow_resolution == 1.0 and hq.width == 1920
    assert rs.PRESETS["preview"].shadow_resolution == 0.5


class FakeMat(dict):
    pass


class FakeObj:
    def __init__(self, mats, kind="MESH"):
        self.type = kind
        self.data = types.SimpleNamespace(materials=mats)
        self.animation_data = None
        self.visible_shadow = True


def test_only_meshes_drawn_entirely_with_additive_cards_drop_their_shadow():
    from kk2blender import item_additive as ia
    card = FakeMat(); card[ia.TAG] = "studio_add"
    plain = FakeMat()
    glow = FakeObj([card, card])
    mixed = FakeObj([card, plain])
    empty = FakeObj([])
    hole = FakeObj([card, None])
    assert ia.only_additive(glow) and not ia.only_additive(mixed)
    assert not ia.only_additive(empty) and not ia.only_additive(hole)
    assert ia.no_shadows([glow, mixed, empty, hole, FakeObj([card], "EMPTY")]) == 1
    assert glow.visible_shadow is False and mixed.visible_shadow is True


def test_renderer_shadow_keys_skip_additive_cards():
    from pathlib import Path
    from kk2blender import item_additive as ia
    src = (Path(ia.__file__).parent / "staging.py").read_text(encoding="utf-8")
    body = src.split("def _apply_part_shadows", 1)[1].split("\ndef ", 1)[0]
    assert "item_additive.only_additive(part)" in body
