"""Add-on 0.1.17 look fixes that run without Blender."""
from kk2blender import vertex_lights as vl


def test_only_point_lights_take_vertex_slots():
    assert vl.takes_slot({"type": "point", "owner": "studio_light"})
    assert vl.takes_slot({"type": "point", "owner": "map"})
    assert not vl.takes_slot({"type": "spot", "owner": "studio_light"})   # was drawn as a point light before
    assert not vl.takes_slot({"type": "directional", "owner": "studio_light"})
    assert not vl.takes_slot({"type": "point", "owner": "camera"})


def test_subtitle_font_found_in_extra_font_folder(tmp_path, monkeypatch):
    from kk2blender import texts
    font = tmp_path / "NotoSansCJK-Bold.ttc"
    font.write_bytes(b"\0")
    monkeypatch.setenv(texts.FONT_DIRS_ENV, str(tmp_path))
    assert texts._font_file("Segoe UI", "みんなさん! welcome") == str(font)
    monkeypatch.setenv(texts.FONT_DIRS_ENV, "")
    found = texts._font_file("Segoe UI", "みんなさん!")
    assert found is None or not found.startswith(str(tmp_path))


def test_props_light_level_is_unity_ambient_times_intensity():
    from kk2blender import toon
    assert toon.scene_light_level(None) is None
    assert toon.scene_light_level([0.5, 0.5]) is None
    lv = toon.scene_light_level([0.318, 0.3405, 0.3885, 1.5])   # the night forest scene
    assert all(abs(a - b) < 1e-6 for a, b in zip(lv, (0.477, 0.51075, 0.58275)))
    assert toon.scene_light_level([0.9, 0.2, 1.0, 2.0]) == (1.0, 0.4, 1.0)   # at most 1 per channel
    assert toon.scene_light_level([0.4, 0.4, 0.4]) == (0.4, 0.4, 0.4)
