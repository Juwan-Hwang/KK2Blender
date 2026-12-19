"""Add-on 0.1.17 look fixes that run without Blender."""
from kk2blender import vertex_lights as vl


def test_only_point_lights_take_vertex_slots():
    assert vl.takes_slot({"type": "point", "owner": "studio_light"})
    assert vl.takes_slot({"type": "point", "owner": "map"})
    assert not vl.takes_slot({"type": "spot", "owner": "studio_light"})   # was drawn as a point light before
    assert not vl.takes_slot({"type": "directional", "owner": "studio_light"})
    assert not vl.takes_slot({"type": "point", "owner": "camera"})
