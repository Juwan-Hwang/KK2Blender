"""0.1.13: colour grading as the game draws it (Amplify Color's linear HDR pass, PostProcessingEffect's
grading baked like the post processing stack, the stack before Amplify) and Text Plugin subtitles."""

import numpy as np
import pytest

from kk2blender import look, texts


def identity_lut(size=32):
    lut = np.zeros((size, size * size, 3))
    for b in range(size):
        for g in range(size):
            lut[g, b * size:(b + 1) * size, 0] = np.arange(size) / (size - 1)
            lut[g, b * size:(b + 1) * size, 1] = g / (size - 1)
            lut[g, b * size:(b + 1) * size, 2] = b / (size - 1)
    return lut


# --- Amplify Color -------------------------------------------------------------------------------------

def test_amplify_encode_is_the_shaders_pure_power():
    # The compiled pass: pow(x, 1/2.4) * 1.055 - 0.055, saturated (no linear toe like sRGB's).
    x = np.array([0.0, 0.001, 0.18, 1.0, 4.0])
    want = np.clip(1.055 * x ** (1 / 2.4) - 0.055, 0, 1)
    assert np.allclose(look.amplify_encode(x), want)
    assert look.amplify_encode(np.array([0.001]))[0] == pytest.approx(0.0044, abs=1e-4)
    assert look.amplify_encode(np.array([0.5]), exposure=2.0)[0] == pytest.approx(1.0)


def test_amplify_decode_is_the_shaders_cubic():
    c = np.linspace(0, 1, 11)
    assert np.allclose(look.amplify_decode(c), c * (c * (c * 0.305306011 + 0.682171111) + 0.012522878))
    assert look.amplify_decode(1.0) == pytest.approx(1.0, abs=1e-3)


def test_neutral_lut_is_amplifys_round_trip():
    rgb = np.random.default_rng(1).random((200, 3))
    out = look.amplify_grade(rgb, identity_lut())
    assert np.allclose(out, look.amplify_decode(look.amplify_encode(rgb)), atol=1e-6)
    assert np.allclose(out, rgb, atol=0.01)  # the round trip is close to the identity


def test_lut_rows_count_green_from_the_bottom():
    # Unity samples (g * 31 + 0.5) / 32 from the bottom of the strip: a LUT that only maps green
    # (row index = green) must leave red and blue alone and give green back.
    lut = identity_lut()
    got = look.lut_lookup(np.array([[0.2, 0.9, 0.4]]), lut)[0]
    assert np.allclose(got, [0.2, 0.9, 0.4], atol=1e-6)
    flipped = lut[::-1]
    assert look.lut_lookup(np.array([[0.2, 0.9, 0.4]]), flipped)[0][1] == pytest.approx(0.1, abs=1e-6)


# --- the post processing stack's grading ---------------------------------------------------------------

def test_logc_round_trip():
    x = np.array([0.0, 0.005, 0.18, 1.0, 20.0, 58.0])
    assert np.allclose(look.logc_decode(look.logc_encode(x)), x, rtol=1e-6, atol=1e-9)
    assert look.logc_encode(0.18) == pytest.approx(0.391, abs=2e-3)


def test_pp_defaults_are_the_identity():
    rgb = np.random.default_rng(2).random((100, 3)) * 4
    assert np.allclose(look.pp_grade(rgb, {"tonemapper": "None"}), rgb, rtol=1e-3, atol=1e-4)
    # ... and the 33^3 LogC LUT the stack bakes keeps it within its own quantisation
    assert np.allclose(look.pp_apply(rgb, {}), rgb, rtol=0.03, atol=2e-3)


def test_pp_hdr_contrast_is_logarithmic_around_mid_grey():
    cg = {"contrast": 70, "tonemapper": "None"}
    assert np.allclose(look.pp_grade(np.array([0.18, 0.18, 0.18]), cg), 0.18, rtol=2e-3)
    dark = look.pp_grade(np.array([0.02, 0.06, 0.02]), cg)
    assert dark.min() > 0.0  # a power curve, not a linear contrast that clips the darks to black
    bright = look.pp_grade(np.array([0.5, 0.5, 0.5]), cg)
    assert bright[0] > 0.5


def test_neutral_tonemapper():
    t = look.neutral_tonemap(np.array([0.0, 0.18, 1.0, 5.3, 1000.0]))
    assert t[0] == pytest.approx(0.0, abs=1e-6)
    assert np.all(np.diff(t) > 0)
    assert t[-1] == pytest.approx(1.226, abs=2e-3)  # its shoulder ends above 1; the output is clamped later


def test_pp_lut_layout_and_domain():
    lut, domain = look.pp_lut({})
    assert domain == "logc" and lut.shape == (33, 33 * 33, 3)
    # row g, column b * 33 + r holds the LogC grid point (r, g, b) decoded and graded (identity here)
    g, b, r = 5, 7, 30
    want = look.logc_decode(np.array([r, g, b]) / 32)
    assert np.allclose(lut[g, b * 33 + r], want, rtol=2e-3)  # the ACES matrices round trip to 1e-4
    ldr, d2 = look.pp_lut({"gradingMode": "LowDefinitionRange"})
    assert d2 == "srgb" and ldr.shape == (32, 1024, 3)


def test_pp_notes():
    lookinfo = {"post_processing": {"layer": True, "volumes": [{"weight": 1, "priority": 0, "effects": [
        {"type": "ColorGrading", "params": {
            "enabled": {"value": True, "override": True},
            "tonemapper": {"value": "ACES", "override": True},
            "lift": {"value": [1, 0.9, 1, 0], "override": True},
            "gain": {"value": [1, 1, 1, 0], "override": True}}}]}]}}
    pp, notes = look.post_processing(lookinfo)
    assert any("ACES tonemapper" in n for n in notes)
    assert any("lift" in n for n in notes)
    assert not any("gain" in n for n in notes)
    lookinfo["post_processing"]["volumes"][0]["effects"][0]["params"]["tonemapper"]["value"] = "Neutral"
    _, notes = look.post_processing(lookinfo)
    assert not any("tonemapper" in n for n in notes)


# --- Text Plugin subtitles --------------------------------------------------------------------------------

def _text_folders():
    return [
        {"key": 14, "name": "text", "parent": 13, "track": "folder:14"},
        {"key": 23, "name": "-Text Plugin:みんなさん！ \\n welcome back!", "parent": 14, "track": "folder:23"},
        {"key": 24, "name": "-Text Config", "parent": 23, "track": "folder:24"},
        {"key": 25, "name": "-Text Font:Segoe UI", "parent": 24, "track": "folder:25"},
        {"key": 26, "name": "-Text FontSize:0.007000003", "parent": 24, "track": "folder:26"},
        {"key": 27, "name": "-Text FontStyle:Bold", "parent": 24, "track": "folder:27"},
        {"key": 28, "name": "-Text Color:#FF0000C0", "parent": 24, "track": "folder:28"},
        {"key": 29, "name": "-Text Anchor:LowerLeft", "parent": 24, "track": "folder:29"},
        {"key": 30, "name": "-Text Align:Right", "parent": 24, "track": "folder:30"},
        {"key": 40, "name": "-Text Plugin:NewText", "parent": 14, "track": "folder:40"},
    ]


def test_text_plugin_folders_parse():
    found = texts.from_folders(_text_folders())
    assert [t["key"] for t in found] == [23, 40]
    t = found[0]
    assert t["text"] == "みんなさん！ \n welcome back!"
    assert t["font"] == "Segoe UI" and t["style"] == "Bold"
    assert t["character_size"] == pytest.approx(0.002 * 0.007000003)
    assert t["font_size"] == 500
    assert np.allclose(t["color"], [1.0, 0.0, 0.0, 0xC0 / 255])
    assert t["anchor"] == "LowerLeft" and t["alignment"] == "Right"
    # a text without its config folders takes the plugin's defaults
    d = found[1]
    assert d["text"] == "NewText" and d["anchor"] == "MiddleCenter" and d["alignment"] == "Center"
    assert d["character_size"] == pytest.approx(0.002)


def test_text_config_folders_are_not_texts():
    keys = texts.config_folder_keys(_text_folders())
    assert keys == {24, 25, 26, 27, 28, 29, 30}


def test_text_layout():
    # TextMesh: a line is fontSize * characterSize / 10 units high; the anchor puts the block's corner or
    # centre at the origin; the plugin turns the text 180 degrees about Y.
    h = texts.line_height(500, 0.002)
    assert h == pytest.approx(0.1)
    assert texts.anchor_offset("MiddleCenter", 2.0, 1.0) == pytest.approx((-1.0, 0.5))
    assert texts.anchor_offset("UpperLeft", 2.0, 1.0) == pytest.approx((0.0, 0.0))
    assert texts.anchor_offset("LowerRight", 2.0, 1.0) == pytest.approx((-2.0, 1.0))
