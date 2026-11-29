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
    if cg and str(cg.get("tonemapper", "None")) not in ("None", "0"):
        notes.append(f"PostProcessingEffect's {cg.get('tonemapper')} tonemapper isn't reproduced")
    return on, notes
