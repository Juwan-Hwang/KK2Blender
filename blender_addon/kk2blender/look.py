"""The camera's look per frame (exporter 0.1.8, scene track "effects", scene.json "look") turned into
plans the Blender side applies: colour grading weights per LUT, sun beams, the background behind the
scene, the toon shaders' globals (ambient shadow, line width) and Post Processing Stack v2 settings.
Pure numpy; effects.py, lighting.py, character.py and staging.py apply the plans.

Amplify Color (Studio's colour grading, and TwoLut's second LUT) draws lerp(LUT, blend LUT, blend),
with no LUT meaning the identity. Both LUT textures are in luts/ (32 x 1024 strips: x = red + 32 x blue
slice, y = green), indexed by the track's ace_lut / ace_lut_blend columns.
"""

from __future__ import annotations

import numpy as np

# Unity's CameraClearFlags.
CLEAR_SKYBOX, CLEAR_COLOR, CLEAR_DEPTH, CLEAR_NOTHING = 1, 2, 3, 4

# KKBP's outline thickness (its builtin/outlines.py) is the look at the maker's line width (its models'
# LINE_WIDTH, the "Line width" template default): Studio's global line width scales it from there.
KKBP_OUTLINE = 0.0005
MAKER_LINE_WIDTH = 0.32


def channels(tracks) -> dict | None:
    """{column name: (frames,) array} from the "effects" channel, or None for exports before 0.1.8.
    Rows without a sample take the nearest sampled one."""
    if tracks is None or "effects" not in tracks:
        return None
    layout = tracks.header.get("effects_layout") or []
    data = np.asarray(tracks.full("effects"), dtype=np.float64)
    if data.ndim != 2 or not layout:
        return None
    data = _fill_rows(data)
    return {name: data[:, i] for i, name in enumerate(layout) if i < data.shape[1]}


def _fill_rows(t: np.ndarray) -> np.ndarray:
    ok = ~np.isnan(t).all(axis=1)
    if not ok.any():
        return t
    idx = np.where(ok, np.arange(len(t)), -1)
    idx = np.maximum.accumulate(idx)
    idx[idx < 0] = int(np.argmax(ok))
    return t[idx]


def held_rows(data) -> np.ndarray:
    """A per-frame channel with its gaps filled: the bake pads the frames a renderer wasn't drawn (hidden,
    or not created yet) with NaN. Those frames hold the record before them (the first record before the
    first one), so a gap isn't taken for a change and never reaches a key as NaN."""
    data = np.asarray(data, dtype=np.float64)
    if data.ndim != 2 or not np.isnan(data).any():
        return data
    masked = data.copy()
    masked[np.isnan(data).any(axis=1)] = np.nan
    return _fill_rows(masked)


def get(ch: dict, name: str, default: float = np.nan) -> np.ndarray:
    n = len(next(iter(ch.values()))) if ch else 0
    v = ch.get(name) if ch else None
    if v is None:
        return np.full(n, default, dtype=np.float64)
    return np.where(np.isnan(v), default, v)


def changes(v, eps: float = 1e-5) -> bool:
    v = np.asarray(v, dtype=np.float64)
    return bool(len(v) > 1 and np.nanmax(np.abs(v - v[:1])) > eps)


# --- colour grading -------------------------------------------------------------------------------

def lut_weights(ch: dict, lut_count: int) -> tuple[np.ndarray, np.ndarray]:
    """((frames, lut_count) weight of each LUT, (frames,) weight of the ungraded colour) per frame:
    Amplify's lerp(LUT, blend LUT, blend), a missing LUT (-1, or a file that couldn't be written,
    index >= lut_count) counting as the identity."""
    a = np.rint(get(ch, "ace_lut", -1)).astype(int)
    b = np.rint(get(ch, "ace_lut_blend", -1)).astype(int)
    t = np.clip(get(ch, "ace_blend", 0.0), 0.0, 1.0)
    n = len(t)
    w = np.zeros((n, max(lut_count, 0)), dtype=np.float64)
    ident = np.zeros(n, dtype=np.float64)
    rows = np.arange(n)
    for idx, weight in ((a, 1.0 - t), (b, t)):
        valid = (idx >= 0) & (idx < lut_count)
        if lut_count:
            np.add.at(w, (rows[valid], idx[valid]), weight[valid])
        ident += np.where(valid, 0.0, weight)
    return w, ident


def lut_lookup(rgb: np.ndarray, lut: np.ndarray) -> np.ndarray:
    """Reference for the compositor group: sRGB colours (..., 3) through a strip LUT (size, size*size,
    3+) as Amplify's Standard quality samples it (bilinear in a slice, slices mixed by blue)."""
    rgb = np.clip(np.asarray(rgb, dtype=np.float64), 0, 1)
    size = lut.shape[0]
    width = lut.shape[1]
    z = rgb[..., 2] * (size - 1)
    low = np.floor(z)
    frac = z - low
    high = np.minimum(low + 1, size - 1)
    u = (rgb[..., 0] * (size - 1) + 0.5)
    v = rgb[..., 1] * (size - 1) + 0.5

    def bilinear(x, y):
        x0 = np.clip(np.floor(x - 0.5), 0, width - 1).astype(int)
        y0 = np.clip(np.floor(y - 0.5), 0, size - 1).astype(int)
        x1 = np.minimum(x0 + 1, width - 1)
        y1 = np.minimum(y0 + 1, size - 1)
        fx = np.clip(x - 0.5 - x0, 0, 1)[..., None]
        fy = np.clip(y - 0.5 - y0, 0, 1)[..., None]
        c = lut[..., :3]
        return ((c[y0, x0] * (1 - fx) + c[y0, x1] * fx) * (1 - fy) + (c[y1, x0] * (1 - fx) + c[y1, x1] * fx) * fy)

    a = bilinear(u + low * size, v)
    c = bilinear(u + high * size, v)
    return a * (1 - frac[..., None]) + c * frac[..., None]


def amplify_encode(rgb_linear, exposure=1.0) -> np.ndarray:
    """What Amplify Color's linear-space HDR pass looks the LUT up with: the colour times the exposure,
    then 1.055 x^(1/2.4) - 0.055 (a pure power, no linear toe), saturated."""
    x = np.clip(np.asarray(rgb_linear, dtype=np.float64) * exposure, 0.0, None)
    return np.clip(1.055 * np.power(x, 1.0 / 2.4) - 0.055, 0.0, 1.0)


def amplify_decode(c) -> np.ndarray:
    """Amplify's way back to linear after the LUT: the cubic x (x (0.305306011 x + 0.682171111) +
    0.012522878)."""
    c = np.asarray(c, dtype=np.float64)
    return c * (c * (c * 0.305306011 + 0.682171111) + 0.012522878)


def amplify_grade(rgb_linear, lut, exposure=1.0) -> np.ndarray:
    """Reference for the compositor's Amplify grading: linear colours through a strip LUT (rows from
    the bottom: row = green) as the game's linear HDR pass draws them."""
    return amplify_decode(lut_lookup(amplify_encode(rgb_linear, exposure), lut))


# --- Post Processing Stack v2 colour grading ----------------------------------------------------------
# The grading PostProcessingEffect's volume asks for, written from the published formulas of the
# stack's HDR path (ACES working spaces, log contrast, neutral tonemapper) and baked, as the stack
# itself does, into a LUT addressed in ARRI LogC.

_LOGC = (0.011361, 5.555556, 0.047996, 0.244161, 0.386036, 5.301883, 0.092819)  # cut a b c d e f
ACESCC_MIDGRAY = 0.4135884
_SRGB_TO_AP0 = np.array([[0.4397010, 0.3829780, 0.1773350],
                         [0.0897923, 0.8134230, 0.0967616],
                         [0.0175440, 0.1115440, 0.8707040]])
_AP0_TO_AP1 = np.array([[1.4514393161, -0.2365107469, -0.2149285693],
                        [-0.0765537734, 1.1762296998, -0.0996759264],
                        [0.0083161484, -0.0060324498, 0.9977163014]])
_AP1_TO_SRGB = np.array([[1.70505, -0.62179, -0.08326],
                         [-0.13026, 1.14080, -0.01055],
                         [-0.02400, -0.12897, 1.15297]])
_AP1_Y = np.array([0.2722287168, 0.6740817658, 0.0536895174])
_REC709_Y = np.array([0.2126729, 0.7151522, 0.0721750])
PP_HDR_LUT_SIZE = 33
PP_LDR_LUT_SIZE = 32


def logc_encode(x) -> np.ndarray:
    cut, a, b, c, d, e, f = _LOGC
    x = np.asarray(x, dtype=np.float64)
    return np.where(x > cut, c * np.log10(np.maximum(a * x + b, 1e-12)) + d, e * x + f)


def logc_decode(t) -> np.ndarray:
    cut, a, b, c, d, e, f = _LOGC
    t = np.asarray(t, dtype=np.float64)
    return np.where(t > e * cut + f, (np.power(10.0, (t - d) / c) - b) / a, (t - f) / e)


def _aces_to_acescc(x):
    x = np.asarray(x, dtype=np.float64)
    tiny = 2.0 ** -16
    return np.where(x <= 0.0, (np.log2(tiny) + 9.72) / 17.52,
                    np.where(x < 2.0 ** -15, (np.log2(tiny + np.maximum(x, 0.0) * 0.5) + 9.72) / 17.52,
                             (np.log2(np.maximum(x, 1e-30)) + 9.72) / 17.52))


def _acescc_to_aces(x):
    x = np.asarray(x, dtype=np.float64)
    top = (np.log2(65504.0) + 9.72) / 17.52
    return np.where(x < -0.3013698630, (np.power(2.0, x * 17.52 - 9.72) - 2.0 ** -16) * 2.0,
                    np.where(x < top, np.power(2.0, x * 17.52 - 9.72), 65504.0))


def neutral_tonemap(x) -> np.ndarray:
    """The stack's Neutral tonemapper (a filmic curve white-scaled at 5.3)."""
    a, b, c, d, e, f = 0.2, 0.29, 0.24, 0.272, 0.02, 0.3

    def curve(v):
        return ((v * (a * v + c * b) + d * e) / (v * (a * v + b) + d * f)) - e / f
    scale = 1.0 / curve(5.3)
    return curve(np.asarray(x, dtype=np.float64) * scale) * scale


def _mixer(cg: dict) -> np.ndarray | None:
    """The channel mixer as a matrix (rows: output red, green, blue), None when it's the identity."""
    m = np.eye(3)
    for r, o in enumerate(("Red", "Green", "Blue")):
        for c, i in enumerate(("Red", "Green", "Blue")):
            v = cg.get(f"mixer{o}Out{i}In")
            if v is not None:
                m[r, c] = float(v) / 100.0
    return None if np.allclose(m, np.eye(3)) else m


def _filter(cg: dict) -> np.ndarray:
    # ColorGradingRenderer hands the colour to the baker as it is (no gamma conversion).
    f = cg.get("colorFilter")
    if isinstance(f, (list, tuple)) and len(f) >= 3:
        return np.asarray(f[:3], dtype=np.float64)
    return np.ones(3)


def pp_grading_mode(cg: dict) -> str:
    mode = str(cg.get("gradingMode", "HighDefinitionRange"))
    return "LDR" if mode in ("LowDefinitionRange", "0") else ("EXTERNAL" if mode in ("External", "2") else "HDR")


def pp_tonemapper(cg: dict) -> str:
    t = str(cg.get("tonemapper", "None"))
    return {"0": "None", "1": "Neutral", "2": "ACES", "3": "Custom"}.get(t, t)


def pp_grade(rgb_linear, cg: dict) -> np.ndarray:
    """The stack's colour grading of linear colours (..., 3), before its LUT quantisation: HDR mode
    contrast in ACEScc around mid grey, then colour filter, channel mixer and saturation in ACEScg, then
    the tonemapper (Neutral or none); LDR mode brightness, linear contrast around 0.5^2.2, filter, mixer
    and saturation in linear sRGB, saturated. Post exposure is not part of it (the stack multiplies before the LUT)."""
    rgb = np.asarray(rgb_linear, dtype=np.float64)
    sat = float(cg.get("saturation") or 0.0) / 100.0 + 1.0
    con = float(cg.get("contrast") or 0.0) / 100.0 + 1.0
    filt = _filter(cg)
    mix = _mixer(cg)
    if pp_grading_mode(cg) == "LDR":
        c = rgb * ((float(cg.get("brightness") or 0.0) + 100.0) / 100.0)
        mid = 0.5 ** 2.2  # LDR contrast is linear, around this grey
        c = np.maximum((c - mid) * con + mid, 0.0)
        c = c * filt
        if mix is not None:
            c = c @ mix.T
        c = np.maximum(c, 0.0)
        y = (c @ _REC709_Y)[..., None]
        return np.clip(y + sat * (c - y), 0.0, 1.0)
    aces = rgb @ _SRGB_TO_AP0.T
    cc = (_aces_to_acescc(aces) - ACESCC_MIDGRAY) * con + ACESCC_MIDGRAY
    cg_lin = _acescc_to_aces(cc) @ _AP0_TO_AP1.T
    cg_lin = cg_lin * filt
    if mix is not None:
        cg_lin = cg_lin @ mix.T
    cg_lin = np.maximum(cg_lin, 0.0)
    y = (cg_lin @ _AP1_Y)[..., None]
    cg_lin = y + sat * (cg_lin - y)
    out = cg_lin @ _AP1_TO_SRGB.T
    if pp_tonemapper(cg) == "Neutral":
        out = neutral_tonemap(out)
    return np.maximum(out, 0.0)


def pp_lut(cg: dict) -> tuple[np.ndarray, str]:
    """(LUT, domain): the stack's grading baked into a strip LUT (rows from the bottom: row = green),
    addressed in LogC for HDR mode (as the stack's own 33^3 LUT) or in sRGB-encoded linear 0..1 for
    LDR mode (domain "logc" or "srgb")."""
    mode = pp_grading_mode(cg)
    size = PP_HDR_LUT_SIZE if mode != "LDR" else PP_LDR_LUT_SIZE
    t = np.arange(size, dtype=np.float64) / (size - 1)
    b, g, r = np.meshgrid(t, t, t, indexing="ij")
    grid = np.stack([r, g, b], axis=-1)  # [b][g][r]
    lin = logc_decode(grid) if mode != "LDR" else srgb_to_linear(grid)
    graded = pp_grade(lin, cg)
    lut = np.transpose(graded, (1, 0, 2, 3)).reshape(size, size * size, 3)  # [g][b*size + r]
    return lut, ("logc" if mode != "LDR" else "srgb")


def pp_apply(rgb_linear, cg: dict) -> np.ndarray:
    """Reference for the compositor's stack grading: post exposure, then the baked LUT."""
    lut, domain = pp_lut(cg)
    x = np.asarray(rgb_linear, dtype=np.float64) * 2.0 ** float(cg.get("postExposure") or 0.0)
    coords = np.clip(logc_encode(x), 0, 1) if domain == "logc" else np.clip(linear_to_srgb(x), 0, 1)
    return lut_lookup(coords, lut)


def linear_to_srgb(c):
    c = np.clip(np.asarray(c, dtype=np.float64), 0, None)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * np.power(c, 1 / 2.4) - 0.055)


# --- sun shafts -----------------------------------------------------------------------------------

def sun_beams(ch: dict) -> dict | None:
    """Unity's SunShafts as Blender's Sun Beams glare: position (viewport, bottom-left origin, as both
    use), strength 0 where the shafts are off or the sun is behind the camera (SunShafts draws no
    colour then), ray length from the shafts' max radius, threshold and tint. None when never on."""
    on = get(ch, "sun_shafts_on", 0.0) > 0.5
    z = get(ch, "sun_z", 0.0)
    if not on.any():
        return None
    strength = np.where(on & (z >= 0), np.clip(get(ch, "sun_intensity", 1.15), 0, 10) * 0.5, 0.0)
    thr = np.stack([get(ch, f"sun_threshold_{c}", 0.5) for c in "rgb"], axis=1).mean(axis=1)
    return {
        "x": get(ch, "sun_x", 0.5), "y": get(ch, "sun_y", 0.5), "strength": strength,
        "size": np.clip(get(ch, "sun_max_radius", 0.75), 0.05, 1.0),
        "threshold": np.clip(thr, 0.0, 1.0),
        "color": np.stack([get(ch, f"sun_{c}", 1.0) for c in "rgb"], axis=1),
    }


# --- background -----------------------------------------------------------------------------------

def background(ch: dict, sky_count: int, image_count: int) -> dict:
    """What the camera sees behind the scene per frame: a background picture (Studio's or the map's)
    over the skybox (when the camera clears to it) over the camera's background colour. Returns the
    colour (frames, 3, gamma), and the weight (frames, n) of each skybox and image (0 or 1)."""
    flags = np.rint(get(ch, "clear_flags", CLEAR_COLOR)).astype(int)
    sky = np.rint(get(ch, "skybox", -1)).astype(int)
    img = np.rint(get(ch, "bg_image", -1)).astype(int)
    n = len(flags)
    sky_w = np.zeros((n, sky_count))
    img_w = np.zeros((n, image_count))
    rows = np.arange(n)
    ok = (flags == CLEAR_SKYBOX) & (sky >= 0) & (sky < sky_count)
    sky_w[rows[ok], sky[ok]] = 1.0
    ok = (img >= 0) & (img < image_count)
    img_w[rows[ok], img[ok]] = 1.0
    color = np.stack([get(ch, f"bg_{c}", 0.0) for c in "rgb"], axis=1)
    return {"color": color, "sky": sky_w, "image": img_w}


def ambient(ch: dict) -> np.ndarray:
    """(frames, 3) Unity's ambient light (it follows the map's time of day)."""
    return np.stack([get(ch, f"ambient_{c}", 0.5) for c in "rgb"], axis=1)


def srgb_to_linear(c):
    c = np.clip(np.asarray(c, dtype=np.float64), 0, None)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


# --- toon globals ---------------------------------------------------------------------------------

def toon_globals(ch: dict | None, effects: dict | None) -> dict:
    """The globals KK's toon shaders read, per frame where the track has them, as KKBP's template
    parameters: ambient (`_ambientshadowG.rgb`), ambient_strength (its alpha), line_width
    (`_linewidthG`), line_color_alpha (`_LineColorG.a`). Older exports give what scene.json has:
    the line width and colour always, the ambient shadow only with its strength (0.1.8)."""
    out = {}
    if ch is not None:
        rgb = np.stack([get(ch, f"ambient_shadow_{c}") for c in "rgb"], axis=1)
        a = get(ch, "ambient_shadow_a")
        if not np.isnan(rgb).any() and not np.isnan(a).any():
            out["ambient"] = rgb
            out["ambient_strength"] = a
        lw = get(ch, "line_width")
        if not np.isnan(lw).any():
            out["line_width"] = lw
        la = get(ch, "line_color_a")
        if not np.isnan(la).any():
            out["line_color_alpha"] = la
        return out
    e = effects or {}
    if e.get("line_width") is not None:
        out["line_width"] = np.array([float(e["line_width"])])
    if e.get("line_color") is not None:
        out["line_color_alpha"] = np.array([1.0 - float(e["line_color"])])
    if e.get("ambient_shadow") is not None and e.get("ambient_shadow_strength") is not None:
        out["ambient"] = np.array([list(e["ambient_shadow"])[:3]], dtype=np.float64)
        out["ambient_strength"] = np.array([1.0 - float(e["ambient_shadow_strength"])])
    return out


def outline_thickness(line_width) -> np.ndarray:
    """KKBP's character outline thickness at Studio's global line width."""
    return KKBP_OUTLINE * np.clip(np.asarray(line_width, dtype=np.float64), 0.0, None) / MAKER_LINE_WIDTH


def shadow_tint(shadow_color, ambient_rgb, strength) -> np.ndarray:
    """KK's lit shaders' shadow tint (KKBP's `.KK shadow tint`): the shadow colour's overlay with the
    ambient shadow S = 1 - (1 - strength)(1 - ambient). Arrays broadcast; returns (..., 3)."""
    sc = np.asarray(shadow_color, dtype=np.float64)[..., :3]
    amb = np.asarray(ambient_rgb, dtype=np.float64)[..., :3]
    a = np.asarray(strength, dtype=np.float64)[..., None]
    s = 1.0 - (1.0 - a) * (1.0 - amb)
    return np.clip(np.where(sc > 0.5, 1.0 - (2.0 - 2.0 * sc) * (1.0 - s), 2.0 * s * sc), 0.0, 1.0)


# --- shadow casting -------------------------------------------------------------------------------

def shadow_modes(values) -> tuple[np.ndarray, np.ndarray]:
    """(casts, shadow only) bools from the exporter's shadow mode (cast mode 0-3 + 4 x receive)."""
    v = np.rint(np.nan_to_num(np.asarray(values, dtype=np.float64), nan=5.0)).astype(int)
    mode = v % 4
    return mode != 0, mode == 3


# --- Post Processing Stack v2 -----------------------------------------------------------------------

PP_MIRRORED = ("Bloom", "Vignette", "DepthOfField", "ColorGrading", "AmbientOcclusion", "MotionBlur",
               "ChromaticAberration")

# The stack's bloom, written from its published algorithm: a soft-knee threshold (the threshold taken
# from gamma to linear, knee = threshold x soft knee), a pyramid of floor(log2(max(w, h) / 2) +
# min(diffusion, 10) - 10) levels from half resolution down, each blurred and added back up, the sum
# times 2^(intensity / 10) - 1 and the colour (linear), added to the picture before the grading. The
# compositor has no pyramid; each level stands as a Gaussian of PP_BLOOM_SIGMA0 x PP_BLOOM_STEP^i
# pixels (i = 1..levels) at full weight, which follows a model of the pyramid's response to a small
# bright patch within a few percent of its peak out to 80 px (1280 x 720). The previous stand-in (one
# Blender glare above the threshold, without the knee) drew no bloom at all where the scene stays
# under 1.0, and the haze the game lays over dark pieces next to white hair went missing: the
# grading then took those pieces to black (PA-15 scene: the stack's bloom at intensity 5.78 lifts a
# 0.07 grey beside the hair to ~0.10-0.14, where the scene's LUTs turn it dark purple, not black).
PP_BLOOM_SIGMA0 = 0.6
PP_BLOOM_STEP = 2.4


def gamma_to_linear(x: float) -> float:
    """Unity's Mathf.GammaToLinearSpace (the sRGB curve)."""
    return float(srgb_to_linear(np.asarray([float(x)]))[0])


def pp_bloom_plan(pb: dict | None, width: int, height: int) -> dict | None:
    """The stack's bloom settings for a picture of width x height, None when it adds nothing."""
    if not pb:
        return None
    intensity = float(pb.get("intensity") or 0.0)
    gain = 2.0 ** (intensity / 10.0) - 1.0
    if gain <= 1e-6:
        return None
    thr = gamma_to_linear(float(pb.get("threshold") if pb.get("threshold") is not None else 1.0))
    soft = float(pb.get("softKnee") if pb.get("softKnee") is not None else 0.5)
    knee = thr * soft + 1e-5
    diffusion = float(pb.get("diffusion") if pb.get("diffusion") is not None else 7.0)
    logs = np.log2(max(max(int(width), 2), max(int(height), 2)) / 2.0) + min(diffusion, 10.0) - 10.0
    levels = int(np.clip(np.floor(logs), 1, 16))
    c = pb.get("color")
    tint = srgb_to_linear(list(c)[:3]) if isinstance(c, (list, tuple)) and len(c) >= 3 else np.ones(3)
    return {"threshold": thr, "knee": knee, "clamp": float(pb.get("clamp") or 65472.0), "levels": levels,
            "sigmas": [PP_BLOOM_SIGMA0 * PP_BLOOM_STEP ** i for i in range(1, levels + 1)],
            "gain": gain, "tint": np.asarray(tint, dtype=np.float64)}


def pp_bloom_prefilter(rgb, plan: dict) -> np.ndarray:
    """What the bloom gathers from each pixel: the stack's quadratic soft-knee threshold."""
    c = np.minimum(np.asarray(rgb, dtype=np.float64), plan["clamp"])
    br = c.max(axis=-1, keepdims=True)
    thr, knee = plan["threshold"], plan["knee"]
    rq = np.clip(br - (thr - knee), 0.0, 2.0 * knee)
    rq = rq * rq * (0.25 / knee)
    return c * np.maximum(rq, br - thr) / np.maximum(br, 1e-4)


def _gaussian(img: np.ndarray, sigma: float) -> np.ndarray:
    r = max(int(np.ceil(3.0 * sigma)), 1)
    x = np.arange(-r, r + 1)
    k = np.exp(-0.5 * (x / sigma) ** 2)
    k /= k.sum()
    out = img
    for axis in (0, 1):
        pad = [(0, 0)] * out.ndim
        pad[axis] = (r, r)
        p = np.pad(out, pad, mode="constant")
        acc = np.zeros_like(out)
        for i, kv in enumerate(k):
            sl = [slice(None)] * out.ndim
            sl[axis] = slice(i, i + out.shape[axis])
            acc += kv * p[tuple(sl)]
        out = acc
    return out


def pp_bloom(img, plan: dict) -> np.ndarray:
    """Reference for the compositor's bloom: the picture (h, w, 3, linear) with the bloom added."""
    img = np.asarray(img, dtype=np.float64)
    pre = pp_bloom_prefilter(img, plan)
    bloom = sum(_gaussian(pre, s) for s in plan["sigmas"])
    return img + bloom * plan["gain"] * plan["tint"]


def post_processing(look: dict | None) -> tuple[dict, list[str]]:
    """{effect type: {param: value}} for the PPv2 effects that are on (volumes merged by priority, a
    parameter counting where it is overridden, `enabled` included), and notes on those that are on
    but not mirrored."""
    pp = (look or {}).get("post_processing") or {}
    if not pp or not pp.get("layer"):
        return {}, []
    merged: dict = {}
    volumes = sorted(pp.get("volumes") or [], key=lambda v: float(v.get("priority") or 0))
    for vol in volumes:
        if float(vol.get("weight") if vol.get("weight") is not None else 1) <= 0:
            continue
        for eff in vol.get("effects") or []:
            params = eff.get("params") or {}
            target = merged.setdefault(eff.get("type"), {})
            for name, p in params.items():
                if isinstance(p, dict) and "value" in p:
                    if p.get("override") or name == "enabled":
                        target[name] = p["value"]
    on = {t: p for t, p in merged.items() if p.get("enabled") is True}
    notes = [f"PostProcessingEffect's {t} isn't reproduced" for t in on if t not in PP_MIRRORED]
    cg = on.get("ColorGrading") or {}
    for key in ("temperature", "tint", "hueShift"):
        if abs(float(cg.get(key) or 0)) > 1e-3:
            notes.append(f"PostProcessingEffect's colour grading {key} isn't reproduced")
    if cg and pp_tonemapper(cg) not in ("None", "Neutral"):
        notes.append(f"PostProcessingEffect's {pp_tonemapper(cg)} tonemapper isn't reproduced")
    if cg and pp_grading_mode(cg) == "EXTERNAL":
        notes.append("PostProcessingEffect's external LUT grading isn't reproduced")
    for key in ("lift", "gamma", "gain"):
        v = cg.get(key)
        if isinstance(v, (list, tuple)) and len(v) >= 4 and not np.allclose(v[:4], [1, 1, 1, 0]):
            notes.append(f"PostProcessingEffect's colour grading {key} isn't reproduced")
    return on, notes
