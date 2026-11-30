"""Endfield look: the maths of the layer in plain Python (numpy, no bpy).

These are the formulas the Shade node group in endfield.py builds, written once more so the tests can
check the node graph against them on sample inputs. They follow Talos Shader Tech Preview v0.1.8's
CharacterNPR shaders as read from its compiled DX11 programs (decompiled for reference, see
docs/endfield-look.md): the same steps, the same constants. Our own code: nothing of Talos is pasted
here, and its numbers (light rig presets, page lights, material values) live in endfield_data.json.

Conventions: colours are linear RGB; vectors are unit vectors in one space (any); `n_dot_l` etc. are
plain dot products. Where the shader runs a branch on a material flag the function takes the flag.
"""

from __future__ import annotations

import functools
import json
import math
import os

import numpy as np

LUM = np.array([0.21267291, 0.71515220, 0.07217500])  # the shader's luminance weights

# --- the numbers -----------------------------------------------------------------------------------


@functools.lru_cache(maxsize=1)
def data() -> dict:
    with open(os.path.join(os.path.dirname(__file__), "endfield_data.json"), encoding="utf-8") as f:
        return json.load(f)


def rig(rig_id: str | None = None) -> dict:
    """A Talos light rig preset (RigValues): KeyRadiance, DirectMul, EnvMul, EnvShadowMul, Ambient,
    RangeBias, Cloth, Skin, SkinMain, BiasX, BiasY. Default: Talos's default profile."""
    d = data()
    rid = rig_id or d["default_rig"]
    for r in d["rigs"]:
        if r["Id"] == rid:
            return r
    return dict(d["rig_class_defaults"], Id="default", Name="Default")


def rig_ids():
    return [(r["Id"], r["Name"]) for r in sorted(data()["rigs"], key=lambda r: r["Name"].lower())]


def light_rig_floats() -> dict:
    return dict(data()["light_rig_floats"])


def material_values(rig_values: dict) -> dict:
    """What Talos's ApplyLightRig writes on every Endfield material: LightRigFloats plus the rig."""
    v = light_rig_floats()
    v.update({"_KeyRadiance": rig_values["KeyRadiance"], "_DirectMul": rig_values["DirectMul"],
              "_ShadowIntensity": rig_values["EnvMul"], "_AmbientMul": rig_values["EnvShadowMul"],
              "_AmbientIntensity": rig_values["Ambient"], "_ShadowOffset": rig_values["RangeBias"],
              "_IgnoreShadow": 1.0,  # self-shadow off (Talos's default)
              "_AmbientColor": tuple(rig_values["Cloth"][:3]), "_SkinAmbientColor": tuple(rig_values["Skin"][:3]),
              "_SkinMainLightColor": tuple(rig_values["SkinMain"][:3])})
    return v


# KK2Blender kind -> Talos material class whose game values it takes.
CLASS_OF_KIND = {"skin": "body", "face": "face", "mouth": "body", "hair": "hair", "cloth": "cloth",
                 "gloss": "cloth", "metal": "cloth", "glass": "cloth", "eye": "iris", "line": "brow"}
SHADER_OF_CLASS = {"body": "CharacterNPR_Skin", "face": "CharacterNPR_Skin", "hair": "CharacterNPR_Hair",
                   "cloth": "CharacterNPR", "iris": "CharacterNPR_Eye", "brow": "CharacterNPR_Eye"}
PROFILE_KEYS = ("_ShadowColorBrightness", "_ShadowColorSaturation", "_Metallic", "_Specular", "_Smoothness",
                "_UseDiffRampMap", "_UseSpecRampMap", "_UseShadowLutTex", "_SkinRimOff", "_SkinRimOffScale",
                "_FaceRimOffScale", "_SDFRimColor", "_UseSDFLightmap", "_AnisotropyValue", "_AnisotropyIntensity",
                "_AnisotropyEdgeFade", "_AnisotropyDirX", "_AnisotropyValue2", "_AnisotropyRange2",
                "_AnisotropyColor2", "_MatcapStrength", "_UseMatcap", "_OutlineWidth", "_OutlineColor")


def profile(kind: str) -> dict:
    """The material values a kind starts from: the shader's defaults overlaid with the most common
    value among Talos's game materials of the same class (EndField.materials.gz)."""
    d = data()
    cls = CLASS_OF_KIND.get(kind, "cloth")
    out = {}
    sd = d["shader_defaults"].get(SHADER_OF_CLASS[cls], {})
    gp = d["class_profiles"].get(cls, {}).get("values", {})
    for k in PROFILE_KEYS:
        if k in gp:
            out[k] = gp[k]["mode"]
        elif k in sd:
            out[k] = sd[k]
    if kind in ("metal", "gloss"):
        for k, v in d["class_profiles"].get(f"cloth_{kind}", {}).get("values", {}).items():
            out[k] = v["mode"]
    out["textures"] = {k: v["name"] for k, v in d["class_profiles"].get(cls, {}).get("textures", {}).items()}
    out["class"] = cls
    return out


# --- small helpers (the same steps the node graph takes) --------------------------------------------

def _a(x):
    return np.asarray(x, dtype=np.float64)


def sat(x):
    return np.clip(_a(x), 0.0, 1.0)


def smoothstep01(t):
    t = sat(t)
    return t * t * (3.0 - 2.0 * t)


def smoothstep(e0, e1, x):
    return smoothstep01((_a(x) - e0) / np.maximum(_a(e1) - e0, 1e-9))


def lum(c):
    return _a(c) @ LUM


def hue_normalise(c):
    """The flat ambient colour step: c scaled so its brightest channel sits at 2/(2 - spread)."""
    c = _a(c)
    mx, mn = c.max(), c.min()
    if mx < 1e-5:
        return np.zeros(3)
    return c * ((2.0 / (2.0 - (mx - mn) / mx)) / mx)


# --- the diffuse ramp ---------------------------------------------------------------------------------

def fallback_ramp(name: str):
    """Coarse control points (u, RGB, A) of a common ramp, used when no Talos folder is set."""
    r = data()["fallback_ramps"].get(name)
    return r["points"] if r else None


RAMP_OF_CLASS = {"body": "skin", "face": "skin", "iris": "skin", "brow": "skin", "hair": "hair", "cloth": "cloth"}


def ramp_u(n_dot_l, texel=1.0 / 256.0):
    return np.clip(_a(n_dot_l) * 0.5 + 0.5, texel * 0.5, 1.0 - texel * 0.5)


def ramp_sample(points, u):
    xs = [p[0] for p in points]
    u = _a(u)
    rgb = np.stack([np.interp(u, xs, [p[1][i] for p in points]) for i in range(3)], axis=-1)
    a = np.interp(u, xs, [p[2] for p in points])
    return rgb, a


def no_ramp(n_dot_l):
    """The lit amount without a ramp map: smoothstep of (N.L - 0.25) / 0.75."""
    return smoothstep01((_a(n_dot_l) - 0.25) * (4.0 / 3.0))


# --- the face SDF ---------------------------------------------------------------------------------------

def sdf_u(u, light_right):
    """The face map is read as is when the light is on the head's right (L.right >= 0) and mirrored
    (1 - u) otherwise."""
    return np.where(_a(light_right) >= 0.0, _a(u), 1.0 - _a(u))


def face_sdf(r, g, light_front, light_back_flatten=0.0):
    """The face's pseudo N.L (-1..1) from the SDF texel (R, G: the two distance channels, averaged) and
    the light's front component (L.forward, after normalising L in the head's horizontal plane).
    `light_back_flatten` is the back-lit flatten weight (0 with Talos's _DisableBackLitFlatten = 1)."""
    f = _a(light_front)
    f = f + _a(light_back_flatten) * ((0.5 - 0.5 * f * f) - f)
    half = 0.5 * f
    thr = np.clip(0.5 - half, 0.001, 0.999)
    lo = np.maximum(thr - (1.0 - thr), 0.0)
    hi = np.minimum(2.0 * thr, 1.0)
    s = smoothstep01((0.5 * (_a(r) + _a(g)) - lo) / np.maximum(hi - lo, 1e-9))
    return 2.0 * np.abs(-half * np.ceil(half) - s) - 1.0


# --- the skin edge tint ---------------------------------------------------------------------------------

def skin_rim_off(n_dot_v, scale, colour, on=1.0):
    """Skin darkens toward _SDFRimColor at grazing angles: albedo multiplier."""
    f = sat((1.0 - (0.15 + 0.85 * sat(n_dot_v))) * scale) * on
    return 1.0 + (_a(colour) - 1.0) * _a(f)[..., None]


# --- the main light ----------------------------------------------------------------------------------------

def key_direction_unity(cam_forward, bias_x, bias_y, cam_up=(0.0, 1.0, 0.0)):
    """NprLights.KeyDir in Unity space (Y up): the direction toward the key light."""
    fx, fy, fz = cam_forward
    ux, uy, uz = cam_up
    pitch = -math.degrees(math.asin(max(-1.0, min(1.0, fy))))
    yaw = math.degrees(math.atan2(fx * uy - ux * fy, fz * uy - uz * fy))
    e = math.radians(max(bias_x, pitch))
    h = math.radians(yaw + bias_y)
    return (-math.sin(h) * math.cos(e), math.sin(e), -math.cos(h) * math.cos(e))


def unity_to_blender(v):
    """Unity (left-handed, Y up, a character facing +Z) to Blender (Z up, a character facing -Y)."""
    x, y, z = v
    return (-x, -z, y)


def blender_to_unity(v):
    x, y, z = v
    return (-x, z, -y)


def key_direction(cam_forward_blender, bias_x, bias_y):
    """The key light direction (toward the light) in Blender space for a camera looking along
    `cam_forward_blender` (its up taken as world up, as for a level-roll camera)."""
    f = blender_to_unity(cam_forward_blender)
    n = math.sqrt(sum(c * c for c in f)) or 1.0
    f = tuple(c / n for c in f)
    return unity_to_blender(key_direction_unity(f, bias_x, bias_y))


def shade(albedo, n_dot_l, n_dot_v, kind_values, rig_values, *, skin=False, lit_extra=1.0, ramp=None,
          ramp_rgb=None, ramp_a=None, shadow_lut=None, n_dot_h=None, spec_on=True, sdf_mask_g=0.0,
          spec_ramp_rgb=None):
    """The diffuse + key specular of one pixel, before the page lights and the grade.

    albedo: card colour (linear); n_dot_l: the shading N.L (already the face SDF value on faces);
    kind_values: profile(kind) (or overrides); rig_values: rig(); skin: the Skin shader's skin-light
    colours apply; lit_extra: cast shadow x AO (1 = none); ramp: control points or None;
    ramp_rgb/ramp_a: a sampled ramp (overrides `ramp`); shadow_lut: shadow colour already looked up;
    n_dot_h: N.H for the GGX lobe (None = no specular)."""
    m = material_values(rig_values)
    kv = kind_values
    albedo = _a(albedo)
    ndl = np.clip(_a(n_dot_l) + m["_ShadowOffset"] * m["_DisableBackLitFlatten"], -1.0, 1.0)
    # rim-off edge tint (skin)
    if skin:
        albedo = albedo * skin_rim_off(n_dot_v, kv.get("_SkinRimOffScale", 0.8), kv.get("_SDFRimColor", (1, 1, 1, 1))[:3],
                                       kv.get("_SkinRimOff", 1.0))
    # ramp
    if ramp_rgb is not None:
        rgb, ra = _a(ramp_rgb), _a(ramp_a)
    elif kv.get("_UseDiffRampMap", 0.0) >= 0.5 and ramp is not None:
        rgb, ra = ramp_sample(ramp, ramp_u(ndl))
    else:
        ra = no_ramp(ndl)
        rgb = np.ones(np.shape(ra) + (3,))
    chroma = rgb.max(axis=-1) - rgb.min(axis=-1)
    if np.ndim(chroma) == 0 and np.ndim(rgb) > 0 and rgb.ndim == 1:
        chroma = float(chroma)
    lit = np.minimum(ra, lit_extra)
    metal = kv.get("_Metallic", 0.0)
    w = (1.0 - metal) * 0.96
    # shadow albedo: the LUT, or brightness then saturation around the luminance
    if shadow_lut is not None:
        sa = _a(shadow_lut)
    else:
        ab = albedo * kv.get("_ShadowColorBrightness", 0.55)
        L = lum(ab)
        sa = L[..., None] + kv.get("_ShadowColorSaturation", 1.0) * (ab - L[..., None]) if np.ndim(L) else \
            L + kv.get("_ShadowColorSaturation", 1.0) * (ab - L)
    ad = albedo * w
    shadow_col = sa * w * m["_ShadowIntensity"]
    s65 = shadow_col * 0.65
    L65 = lum(s65)
    deep = (L65[..., None] if np.ndim(L65) else L65) + 1.2 * (s65 - (L65[..., None] if np.ndim(L65) else L65))
    mid = deep + (shadow_col - deep) * _x(sat(lit_extra + ra))
    base = mid + (ad - mid) * _x(lit)
    tint = rgb * _x(chroma) + (1.0 - _x(chroma))
    tinted = base * tint
    k = np.clip(lum(base) / np.maximum(lum(tinted), 0.001), 0.0, 1.5)
    col = tinted * _x(k)
    # the light: key (desaturated in shadow) plus the flat ambient through the fill
    key = np.array([1.0, 1.0, 1.0]) * m["_KeyRadiance"]
    amb_c = m["_SkinAmbientColor"] if skin else m["_AmbientColor"]
    if skin and m["_UseSkinTint"] >= 0.5:
        key = key * _a(m["_SkinMainLightColor"])
    amb = hue_normalise(amb_c)
    fill_dir_y = math.sin(math.radians(m["_FillAngleX"]))  # the fill comes from above; the fill normal is horizontal
    fill = sat(0.0 * fill_dir_y + m["_FillOffset"]) * m["_FillScale"] + m["_FillBias"]
    a1 = fill * (amb + (1.0 - amb) * _x(lit * m["_FlatAmbient"]))
    key_d = lum(key) + (key - lum(key)) * _x(lit)
    light = (a1 * min(max(m["_AmbientIntensity"], 0.0), 1.5) + key_d) * m["_DirectMul"]
    out = col * light
    # GGX specular from the key
    if spec_on and n_dot_h is not None and kv.get("_Specular", 0.0) > 0.0:
        rough = max((1.0 - kv.get("_Smoothness", 0.5)) ** 2, 0.0078125)
        f0 = 0.04 * kv.get("_Specular", 1.0) + (albedo - 0.04 * kv.get("_Specular", 1.0)) * metal
        if spec_ramp_rgb is not None:
            f0 = f0 * _a(spec_ramp_rgb)
        nh = sat(n_dot_h)
        d = rough * rough / np.maximum((nh * nh * (rough * rough - 1.0) + 1.0) ** 2, 1e-7)
        vis = 0.5 / (2.0 * sat(n_dot_v) + rough + 1e-4)
        spec = np.clip(d * vis - 6.1e-5, 0.0, 20.0)
        sl = (_x(lit) * 0.5 + 0.5) * (m["_ShadowIntensity"] + (1.0 - m["_ShadowIntensity"]) * _x(lit))
        out = out + f0 * _x(spec) * light * sl * m["_SpecularMul"]
    return saturation_boost(out)


def spec_ramp_uv(n_dot_h, smoothness, metallic, texel=(1.0 / 256.0, 1.0 / 16.0)):
    """Where the specular ramp (_SpecRampMap, _SpecRampIridescentMode 0) is read: u = saturate(a^2 D),
    the GGX lobe over its peak (a = max(roughness^2, 1/128), D = a^2 / ((N.H)^2 (a^2 - 1) + 1)^2);
    v = saturate(roughness x (1 - metallic)); both half a texel inside the map."""
    rough = 1.0 - smoothness
    a = max(rough * rough, 0.0078125)
    nh = sat(n_dot_h)
    den = nh * nh * (a * a - 1.0) + 1.0
    u = sat(a ** 4 / np.maximum(den * den, 1e-7))
    v = sat(rough * (1.0 - metallic))
    u = np.clip(u, texel[0] * 0.5, 1.0 - texel[0] * 0.5)
    v = np.clip(v, texel[1] * 0.5, 1.0 - texel[1] * 0.5)
    return u, v


def _x(v):
    v = _a(v)
    return v[..., None] if v.ndim else v


def saturation_boost(c):
    """Bright colours get more saturated: 1 + clamp(lum - 0.5, 0, 0.5)^2 around the luminance."""
    c = _a(c)
    L = lum(c)
    s = np.clip(L - 0.5, 0.0, 0.5)
    return _x(L) + (c - _x(L)) * _x(1.0 + s * s)


# --- the page lights (NprLights / OverviewLights) ------------------------------------------------------

def page_attenuation(dist2, inv_range, falloff_exp, spot=0.0, cos_angle=1.0, outer_cos=-1.0, inv_cone=1.0):
    """A page light's attenuation at squared distance `dist2`."""
    q = _a(dist2) * inv_range * inv_range
    if falloff_exp < 0:
        att = (1.0 / (_a(dist2) + 1.0)) * np.maximum(1.0 - q * q, 0.0) ** 2
    else:
        att = (1.0 - sat(q)) ** falloff_exp
    cone = sat((_a(cos_angle) - outer_cos) * inv_cone)
    return att * (1.0 + spot * (cone * cone - 1.0))


def rim_width_mask(edge, width):
    """smoothstep(0.8 - 0.6 w, 0.9 - 0.4 w, 1 - |N.V|)."""
    return smoothstep(0.8 - 0.6 * width, 0.9 - 0.4 * width, edge)


def page_rim(colour, att, n_dot_v, ng_dot_l, n_dot_lperp, width, albedo_mix, albedo_diffuse):
    """A type 3 (rim) page light's added colour."""
    w = rim_width_mask(1.0 - np.abs(_a(n_dot_v)), width) * sat(_a(ng_dot_l) + 1.0)
    base = 0.5 + albedo_mix * (_a(albedo_diffuse) - 0.5)
    return _a(colour) * _x(att * w * sat(n_dot_lperp)) * base


def page_toon(colour, att, n_dot_l, wrap, soft, albedo_diffuse, lit_scale=1.0):
    """A type 0 page light: wrapped diffuse on the diffuse albedo, its peak softened by Data.y."""
    c = _a(colour) * att
    peak = max(c.max() * lit_scale, 1.0) if np.ndim(att) == 0 else np.maximum(c.max(axis=-1) * lit_scale, 1.0)
    k = (1.0 / peak) * soft + (1.0 - soft)
    wrapd = 0.5 * wrap + sat(_a(n_dot_l) + 0.5) * (1.0 - 0.5 * wrap)
    return _a(colour) * _x(att * k * wrapd) * _a(albedo_diffuse)


def page_tint(accum, colour, att, n_dot_l, strength, wrap_amt):
    """A type 4 (fog) page light: pulls the colour so far toward the light's colour."""
    t = sat(att * strength * (1.0 - wrap_amt + smoothstep01(_a(n_dot_l) + 0.5) * wrap_amt))
    return _a(accum) + (_a(colour) - _a(accum)) * _x(t)


def page_light_world(light, anchor_pos, yaw_deg, head=None, pelvis=None):
    """A page light's position and direction in Blender space. anchor_pos: the character root;
    yaw_deg: the character's heading (Unity yaw); head / pelvis: (position, rest-relative rotation
    matrix 3x3 in Blender space) of the follow nodes, or None."""
    yaw = math.radians(yaw_deg)

    def ry(v, a):
        x, y, z = v
        return (x * math.cos(a) + z * math.sin(a), y, -x * math.sin(a) + z * math.cos(a))

    def rx(v, a):
        x, y, z = v
        return (x, y * math.cos(a) - z * math.sin(a), y * math.sin(a) + z * math.cos(a))

    def rz(v, a):
        x, y, z = v
        return (x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a), z)

    ex, ey, ez = (math.radians(c) for c in light["Euler"])
    d = ry(rx(rz((0.0, 0.0, 1.0), ez), ex), ey)
    d = ry(d, yaw)
    pos_u = ry(tuple(light["Pos"]), yaw)
    pos = tuple(a + b for a, b in zip(anchor_pos, unity_to_blender(pos_u)))
    follow = int(light.get("FollowNode", 0))
    if follow == 1 and pelvis is not None:
        pos = tuple(a + b for a, b in zip(pelvis[0], unity_to_blender(ry(tuple(light["Offset"]), yaw))))
    elif follow == 2 and head is not None:
        lp = unity_to_blender(ry(tuple(light["LocalPos"]), yaw))
        rot = np.asarray(head[1])
        pos = tuple(np.asarray(head[0]) + rot @ np.asarray(lp))
        d = unity_to_blender(d)
        return pos, tuple(rot @ np.asarray(d))
    return pos, unity_to_blender(d)


def page_light_uniforms(light):
    """The _EFPL_* values NprLights.Apply computes for one light."""
    spot = bool(light.get("Spot", False))
    outer = min(light["Outer"], 179.0) if spot else 180.0
    inner = min(light["Inner"], 178.0) if spot else 180.0
    oc = math.cos(math.radians(outer * 0.5))
    ic = math.cos(math.radians(inner * 0.5))
    return {"inv_range": 1.0 / max(light["Range"], 1e-4), "type": int(light["Type"]), "spot": 1.0 if spot else 0.0,
            "outer_cos": oc, "inv_cone": 1.0 / max(ic - oc, 0.001), "falloff": light["FalloffExp"],
            "specular": light["Specular"], "data": tuple(light["Data"]), "colour": tuple(light["Color"][:3])}


# --- the grade --------------------------------------------------------------------------------------------

def grade_coords(rgb, exposure=1.0):
    """The LUT coordinates the grade reads: LogC of (colour x exposure), then the 32-slice strip's
    (u0, u1, v, blend) for a 1024 x 32 LUT."""
    c = np.maximum(_a(rgb) * exposure * 5.555556 + 0.047996, 1e-10)
    x = sat(np.log2(c) * 0.0734998 + 0.386036)
    r, g, b = x[..., 0], x[..., 1], x[..., 2]
    sl = np.floor(b * 31.0)
    u0 = sl * 0.03125 + r * 0.0302734375 + 0.00048828125
    v = g * 0.96875 + 0.015625
    return u0, u0 + 0.03125, v, b * 31.0 - sl


def _srgb_encode(c):
    c = np.maximum(_a(c), 0.0)
    return np.where(c > 0.0031308, 1.055 * c ** (1 / 2.4) - 0.055, 12.92 * c)


def skin_stats(pixels, srgb=False):
    """Talos's SkinStats on a body texture (rgba floats, any shape): texels with an RGB sum over 0.15,
    then three passes keeping those within 0.06 chromaticity and 0.6x..1.4x luminance of the median;
    returns (mean, standard deviation) in sRGB 0..1, or None. `srgb`: the pixels already are sRGB."""
    px = np.asarray(pixels, dtype=np.float64).reshape(-1, 4)[:, :3]
    step = max(1, len(px) // 250000)
    px = px[::step]
    if not srgb:
        px = _srgb_encode(px)
    px = np.round(px * 255.0) / 255.0
    px = px[px.sum(axis=1) > 0.15]
    if len(px) < 64:
        return None
    lw = np.array([0.2127, 0.7152, 0.0722])
    keep = px
    med = np.median(keep, axis=0)
    for _ in range(3):
        chroma = np.abs(px / np.maximum(px.sum(axis=1, keepdims=True), 1e-4) - med / max(med.sum(), 1e-4)).sum(axis=1)
        L, Lm = px @ lw, med @ lw
        keep = px[(chroma < 0.06) & (L > Lm * 0.6) & (L < Lm * 1.4)]
        if len(keep) < 64:
            return None
        med = np.median(keep, axis=0)
    return tuple(keep.mean(axis=0)), tuple(keep.std(axis=0))


def skin_tone(card, target):
    """Talos's CardSkinTone: (gain, offset) of the colour fix taking the card's skin statistics to the
    target's (each (mean, std) in sRGB): gain = luminance of the std ratio clamped to 0.7..1.3, offset
    = card mean - target mean / gain. The shader then computes clamp((srgb - offset) * gain)."""
    lw = (0.2127, 0.7152, 0.0722)
    lum_ = lambda c: sum(a * b for a, b in zip(lw, c))
    g = min(max(lum_(target[1]) / max(lum_(card[1]), 0.001), 0.7), 1.3)
    return g, tuple(card[0][i] - target[0][i] / g for i in range(3))


def albedo_fix(albedo, gain, offset, strength=1.0):
    """The shader's colour fix on a linear albedo: to sRGB, (x - offset) * gain clamped, back to linear
    (the shader's cubic sRGB decode), blended by strength."""
    e = _srgb_encode(albedo)
    c = np.clip((e - _a(offset)) * gain, 0.0, 1.0)
    lin = c * (c * (c * 0.305306011 + 0.682171111) + 0.012522878)
    return _a(albedo) + (lin - _a(albedo)) * min(max(strength, 0.0), 1.0)
