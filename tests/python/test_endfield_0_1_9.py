"""Endfield look 0.1.9: the maths (endfield_math) against the constants of Talos Shader's CharacterNPR
programs and its plugin's values, the numbers file, and the material classifier.

The decompiled shader text is not part of the repository. When TALOS_GLSL points at a folder of the
decompiled programs (see docs/endfield-look.md), the constants are also looked up in that text."""

import glob
import json
import math
import os

import numpy as np
import pytest

from kk2blender import endfield_classify as cls
from kk2blender import endfield_math as em

DATA = os.path.join(os.path.dirname(em.__file__), "endfield_data.json")
GLSL = os.environ.get("TALOS_GLSL", "/workspace/work/talos/shaders/asm")


# --- the numbers file -----------------------------------------------------------------------------------

def _walk(x, path=""):
    if isinstance(x, dict):
        for k, v in x.items():
            yield from _walk(v, f"{path}/{k}")
    elif isinstance(x, list):
        yield path, x
        for v in x:
            yield from _walk(v, path + "[]")
    else:
        yield path, x


def test_data_is_numbers_and_names_only():
    raw = open(DATA, encoding="utf-8").read()
    assert len(raw) < 400_000
    d = json.loads(raw)
    for path, v in _walk(d):
        if isinstance(v, list):
            # no pixel arrays: the longest lists are the coarse ramp control points and page-light lists
            assert len(v) <= 64, (path, len(v))
        elif isinstance(v, str):
            assert len(v) < 120, path  # names, ids and labels; no encoded blobs
        else:
            assert v is None or isinstance(v, (int, float, bool)), path
    for name, r in d["fallback_ramps"].items():
        assert 2 <= len(r["points"]) <= 32
        us = [p[0] for p in r["points"]]
        assert us == sorted(us) and 0.0 <= us[0] and us[-1] <= 1.0


def test_material_values_follow_apply_light_rig():
    # Talos's ApplyLightRig: LightRigFloats, then the rig's values under the material property names
    r = em.rig()
    m = em.material_values(r)
    for k, v in em.light_rig_floats().items():
        assert m[k] == v
    assert m["_KeyRadiance"] == r["KeyRadiance"] and m["_DirectMul"] == r["DirectMul"]
    assert m["_ShadowIntensity"] == r["EnvMul"] and m["_AmbientMul"] == r["EnvShadowMul"]
    assert m["_AmbientIntensity"] == r["Ambient"] and m["_ShadowOffset"] == r["RangeBias"]
    assert m["_IgnoreShadow"] == 1.0
    # the values the plugin ships (EndFieldStudio LightRigFloats)
    lr = em.light_rig_floats()
    assert (lr["_FillOffset"], lr["_FillScale"], lr["_FillBias"], lr["_FillAngleX"]) == (0.15, 1.5, 0.5, 90.0)
    assert lr["_DisableBackLitFlatten"] == 1.0 and lr["_FlatAmbient"] == 1.0


def test_every_page_has_a_rig_and_sane_lights():
    d = em.data()
    ids = {r["Id"] for r in d["rigs"]}
    assert d["default_rig"] in ids
    for pid, lights in d["pages"].items():
        assert pid in ids
        assert 1 <= len(lights) <= 13
        for l in lights:
            u = em.page_light_uniforms(l)
            assert u["type"] in (0, 1, 2, 3, 4)
            assert u["inv_range"] > 0 and u["inv_cone"] > 0
            assert -1.0 <= u["outer_cos"] <= 1.0


def test_profiles_take_the_game_class_values():
    for kind in cls.KINDS:
        if kind == "skip":
            continue
        p = em.profile(kind)
        assert p["class"] in ("body", "face", "hair", "cloth", "iris", "brow")
        for k in ("_ShadowColorBrightness", "_Specular", "_Smoothness", "_Metallic"):
            assert isinstance(p.get(k), float), (kind, k)
    assert em.profile("face")["_UseSDFLightmap"] == 1.0
    assert em.profile("metal")["_Metallic"] >= 0.5
    assert em.profile("cloth")["textures"]["_DiffRampMap"].startswith("T_actor_common_cloth_")


# --- the formulas ------------------------------------------------------------------------------------------

def test_no_ramp_smoothstep():
    assert em.no_ramp(0.25) == pytest.approx(0.0)
    assert em.no_ramp(1.0) == pytest.approx(1.0)
    assert em.no_ramp(0.625) == pytest.approx(0.5)
    assert em.no_ramp(-1.0) == 0.0


def test_ramp_u_keeps_half_a_texel_off_the_edges():
    assert em.ramp_u(-1.0, 1 / 256) == pytest.approx(0.5 / 256)
    assert em.ramp_u(1.0, 1 / 256) == pytest.approx(1 - 0.5 / 256)
    assert em.ramp_u(0.0) == pytest.approx(0.5)


def test_face_sdf_threshold_moves_with_the_light():
    r = np.linspace(0, 1, 101)
    front = em.face_sdf(r, r, 1.0)          # light straight ahead: the whole face lit
    side = em.face_sdf(r, r, 0.0)           # light from the side: half of the map's range lit
    back = em.face_sdf(r, r, -1.0)          # light from behind: unlit
    # the shader's value is not clamped here (the ramp coordinate clamps it): 2|-h ceil(h) - s| - 1
    assert front[50:].min() >= 1.0                       # light ahead: the face lit
    assert back[:-1].max() <= -0.99                      # light behind: unlit
    assert side[0] == pytest.approx(-1.0) and side[-1] == pytest.approx(1.0)
    assert side[50] == pytest.approx(0.0, abs=1e-9)      # side light: the map's middle is the terminator
    # monotonic in the light's front component for a given texel
    vals = [float(em.face_sdf(0.6, 0.6, f)) for f in np.linspace(-1, 1, 21)]
    assert all(b >= a - 1e-9 for a, b in zip(vals, vals[1:]))


def test_face_sdf_mirrors_by_the_lights_side():
    u = np.array([0.1, 0.3, 0.9])
    assert np.allclose(em.sdf_u(u, 0.5), u)
    assert np.allclose(em.sdf_u(u, -0.5), 1 - u)


def test_key_direction_follows_camera_with_talos_bias():
    # a level camera looking along +Y (Blender) toward a character facing -Y
    d = em.key_direction((0.0, 1.0, 0.0), 32.0, 12.0)
    assert np.linalg.norm(d) == pytest.approx(1.0)
    assert d[2] == pytest.approx(math.sin(math.radians(32.0)), abs=1e-9)   # elevation floor
    # the key sits on the camera's side of the character (toward -Y), yawed 12 degrees
    assert d[1] < 0
    horiz = math.degrees(math.atan2(abs(d[0]), -d[1]))
    assert horiz == pytest.approx(12.0, abs=1e-6)
    # a camera looking down steeper than the floor keeps its own pitch
    f = (0.0, math.cos(math.radians(50)), -math.sin(math.radians(50)))
    d2 = em.key_direction(f, 32.0, 0.0)
    assert d2[2] == pytest.approx(math.sin(math.radians(50)), abs=1e-6)


def test_unity_blender_axes_roundtrip():
    v = (0.3, -0.2, 0.9)
    assert np.allclose(em.blender_to_unity(em.unity_to_blender(v)), v)
    assert em.unity_to_blender((0, 1, 0)) == (-0, -0, 1)   # Unity up is Blender up


def test_skin_rim_off_tints_only_grazing_angles():
    c = (0.7, 0.5, 0.45)
    assert np.allclose(em.skin_rim_off(1.0, 0.8, c), 1.0)
    g = em.skin_rim_off(0.0, 0.8, c)
    assert np.allclose(g, 1 + (np.array(c) - 1) * 0.68)


def test_shade_lit_vs_shadow_and_specular():
    kv = em.profile("cloth")
    r = em.rig()
    lit = em.shade((0.6, 0.6, 0.6), 1.0, 1.0, kv, r)
    dark = em.shade((0.6, 0.6, 0.6), -1.0, 1.0, kv, r)
    assert np.all(lit > dark) and np.all(dark > 0)
    spec = em.shade((0.6, 0.6, 0.6), 1.0, 1.0, kv, r, n_dot_h=1.0)
    assert np.all(spec >= lit)
    # the lit colour takes the rig's (bluish) cloth ambient through the flat ambient
    r_ = em.rig()
    assert lit[2] >= lit[0] if r_["Cloth"][2] >= r_["Cloth"][0] else lit[2] <= lit[0]


def test_saturation_boost_keeps_luminance():
    c = np.array([0.9, 0.6, 0.3])
    assert em.lum(em.saturation_boost(c)) == pytest.approx(em.lum(c))
    assert np.allclose(em.saturation_boost([0.2, 0.2, 0.2]), 0.2)


def test_page_attenuation_and_rim():
    assert em.page_attenuation(0.0, 1.0, 2.0) == pytest.approx(1.0)
    assert em.page_attenuation(1.0, 1.0, 2.0) == pytest.approx(0.0)
    # Unity's smooth falloff (negative exponent)
    assert em.page_attenuation(0.25, 1.0, -1.0) == pytest.approx((1 / 1.25) * (1 - 0.0625 ** 2) ** 2 * 1.0, rel=1e-6) \
        or em.page_attenuation(0.25, 1.0, -1.0) == pytest.approx((1 / 1.25) * (1 - 0.0625) ** 2, rel=1e-6)
    assert em.rim_width_mask(1.0, 0.4) == pytest.approx(1.0)
    assert em.rim_width_mask(0.0, 0.4) == pytest.approx(0.0)


def test_grade_coords_strip_layout():
    u0, u1, v, t = (float(x) for x in em.grade_coords(np.array([0.18, 0.18, 0.18])))
    assert u1 - u0 == pytest.approx(1 / 32)
    assert 0 < u0 < 1 and 0 < v < 1 and 0 <= t < 1
    # LogC of mid grey
    x = math.log2(0.18 * 5.555556 + 0.047996) * 0.0734998 + 0.386036
    assert v == pytest.approx(x * 0.96875 + 0.015625)


def test_skin_tone_gain_is_clamped():
    g, off = em.skin_tone(((0.8, 0.6, 0.5), (0.01, 0.01, 0.01)), ((0.8, 0.6, 0.5), (0.5, 0.5, 0.5)))
    assert g == pytest.approx(1.3)
    assert np.allclose(em.albedo_fix((0.3, 0.3, 0.3), 1.0, (0, 0, 0), 0.0), 0.3)


# --- the constants are the shader's own ---------------------------------------------------------------------

SHADER_CONSTANTS = {
    # luminance weights (em.LUM)
    "0.21267290413379669189453125": "EndField_CharacterNPR",
    "0.715152204036712646484375": "EndField_CharacterNPR",
    # grade LogC and the 32-slice strip
    "5.555555820465087890625": "EndField_CharacterNPR",
    "0.04799599945545196533203125": "EndField_CharacterNPR",
    "0.07349978387355804443359375": "EndField_CharacterNPR",
    "0.3860360085964202880859375": "EndField_CharacterNPR",
    "0.0302734375": "EndField_CharacterNPR",
    "0.00048828125": "EndField_CharacterNPR",
    # rim width smoothstep
    "-0.60000002384185791015625": "EndField_CharacterNPR",
    "0.800000011920928955078125": "EndField_CharacterNPR",
}


@pytest.mark.skipif(not os.path.isdir(GLSL), reason="decompiled Talos programs not available (TALOS_GLSL)")
def test_constants_are_in_the_talos_programs():
    for const, shader in SHADER_CONSTANTS.items():
        files = glob.glob(os.path.join(GLSL, shader, "ForwardLit_ps_*.glsl")) + \
            glob.glob(os.path.join(GLSL, shader, "CharacterOutline_ps_*.glsl"))
        assert files
        assert any(const in open(f, encoding="utf-8").read() for f in files), const
    # our float constants equal the shader's to float precision
    assert abs(em.LUM[0] - 0.21267290413379669189453125) < 1e-7
    assert abs(em.LUM[1] - 0.715152204036712646484375) < 1e-7


# --- the classifier -----------------------------------------------------------------------------------------

def C(**kw):
    kw.setdefault("template", "KK Light Dark")
    return cls.classify(cls.MaterialInfo(**kw))


def test_classifier_roles_and_templates():
    assert C(role="face").kind == "face"
    assert C(role="body").kind == "skin"
    assert C(role="hair").kind == "hair"
    assert C(role="eye_l", template="KK Eye").kind == "eye"
    assert C(role="eyebrow").kind == "line" and C(role="eyebrow").through_bangs
    assert C(role="teeth").kind == "mouth"
    assert C(role="tears", template="KK Tears").kind == "skip"
    assert not C(name="x", template="KK Tears").drivable


def test_classifier_names_and_game_values():
    assert C(name="o_acs_ear_clamps00", game_name="earring_gold").kind == "metal"
    assert C(name="belt_leather").kind == "gloss"
    assert C(name="cloth", floats={"_Metallic": 0.8}).kind == "metal"
    assert C(name="cloth", floats={"_Glossiness": 0.9}).kind == "gloss"
    assert C(name="megane", blend_mode="glasses").kind == "glass"
    assert C(name="n_top_b1").kind == "cloth"
    assert C(name="maegami_01").kind == "hair"
    assert C(name="x", shader="Shader Forge/main_skin").kind == "skin"


def test_every_kind_has_a_talos_class():
    for k in cls.KINDS:
        if k != "skip":
            assert k in em.CLASS_OF_KIND


def test_game_mask_quad_is_skipped():
    # the head's o_Mask quad (old exports) is never drawn by the game: skip it, never drive it
    assert C(name="m_Mask").kind == "skip" and not C(name="m_Mask").drivable
    assert C(name="m_Mask.001").kind == "skip"
    assert cls.is_game_mask("o_Mask(Clone)")
    assert not cls.is_game_mask("cf_m_face_00", "mask_cloth")
