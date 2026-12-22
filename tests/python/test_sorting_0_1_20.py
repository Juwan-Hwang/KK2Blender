"""Add-on 0.1.20: blended materials in front of the characters draw dithered (EEVEE sorts blended
surfaces by object origin; a character's origin can sit behind the camera)."""
from pathlib import Path

from kk2blender import sorting


class FakeMat(dict):
    def __init__(self, name, method):
        super().__init__()
        self.name = name
        self.surface_render_method = method
        self.use_transparent_shadow = False


def test_dither_turns_blended_into_dithered_once():
    cube = FakeMat("m_koi_stu_kihon01_02", "BLENDED")
    solid = FakeMat("solid", "DITHERED")
    done = sorting.dither([cube, solid, cube, None])
    assert done == ["m_koi_stu_kihon01_02"]
    assert cube.surface_render_method == "DITHERED" and cube[sorting.TAG]
    assert cube.use_transparent_shadow
    assert solid.surface_render_method == "DITHERED" and sorting.TAG not in solid
    assert sorting.dither([cube]) == []


def test_items_and_subtitles_are_not_blended():
    src = Path(sorting.__file__).parent
    staging = (src / "staging.py").read_text(encoding="utf-8")
    assert "sorting.dither(" in staging
    texts = (src / "texts.py").read_text(encoding="utf-8")
    assert 'surface_render_method = "BLENDED"' not in texts


def test_character_dithers_hair_and_cloth_but_not_face_overlays():
    hair = FakeMat("hair_alpha", "BLENDED"); hair["kkbp_role"] = "hair"
    veil = FakeMat("veil", "BLENDED"); veil["kkbp_id"] = 7
    eye = FakeMat("cf_m_hitomi", "BLENDED"); eye["kkbp_role"] = "eye_l"
    brow = FakeMat("brow", "BLENDED"); brow["kkbp_id"] = 9
    line = FakeMat("cf_m_eyeline_up", "BLENDED")          # no role at all: by name
    outline = FakeMat("hair outline", "BLENDED"); outline["kkbp_outline"] = "3"
    done = sorting.dither_character([hair, veil, eye, brow, line, outline], {7: "clothes", 9: "eyebrow"})
    assert done == ["hair_alpha", "veil"]
    for m in (eye, brow, line, outline):
        assert m.surface_render_method == "BLENDED"


def test_character_apply_wires_dither():
    src = (Path(sorting.__file__).parent / "character.py").read_text(encoding="utf-8")
    assert "sorting.dither_character(" in src
