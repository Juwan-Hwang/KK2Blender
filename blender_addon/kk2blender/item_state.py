"""A Studio item's per-frame state beyond its transform, and the scene-wide settings the add-on mirrors
or can only warn about. Pure functions (numpy only); staging.py applies them to Blender objects.

What the bake carries (exporter 0.1.7+), next to the item's "item:<key>" matrix track:

- "item:<key>:vis": one bool per renderer of the item (renderer.enabled and its GameObject active),
  in the order of `GetComponentsInChildren<Renderer>(true)` below the item. The prop's glb marks each
  mesh node with that renderer's index (node extras "kk2b_renderer", which the glTF importer keeps as
  the object's custom property) and whether it showed when the glb was written ("kk2b_active").
  Items whose option toggles hide child parts (and RendererEditor's renderer switch) land here.
- "item:<key>:mat": the item's Studio material settings (ITEM_MAT below): its eight colours, emission
  colour and power, light cancel, line colour and width, as Studio or the Timeline set them.

Exports from before 0.1.7 have neither: every mesh of the prop shows while the item shows, and its
colours are the ones baked into its textures at export.
"""

from __future__ import annotations

import numpy as np

# "item:<key>:mat" layout.
ITEM_MAT = {
    "colors": slice(0, 32),  # OIItemInfo.color[0..7], RGBA each
    "emission": slice(32, 36),
    "emission_power": 36,
    "light_cancel": 37,
    "line_color": slice(38, 42),
    "line_width": 42,
}
ITEM_MAT_WIDTH = 43

# Which clothes state (ChaFileStatus.clothesState[0], the top) gives which body alpha-mask flags
# (_alpha_a, _alpha_b), as ChaControl.UpdateVisible sets them: dressed, half off (two ways), off.
_ALPHA_FLAGS = np.array([[1, 1], [0, 1], [0, 1], [0, 0]], dtype=np.float64)


# --- per-renderer visibility ----------------------------------------------------------------------

def renderer_index(obj_props: dict):
    """The game renderer index a prop mesh object was written from (glb node extras), or None."""
    v = obj_props.get("kk2b_renderer") if obj_props is not None else None
    try:
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def part_hidden(item_hidden: np.ndarray, vis_track, index, active_at_export) -> np.ndarray:
    """(frames,) bool: frames on which one mesh of an item is hidden.

    item_hidden: the item's own hidden frames. vis_track: the "item:<key>:vis" array (frames, renderers)
    or None (old export). index: the mesh's renderer index or None. active_at_export: the node's
    "kk2b_active" or None. Without a per-frame track, a mesh that didn't show at export stays hidden."""
    hidden = np.asarray(item_hidden, dtype=bool).copy()
    if index is not None and vis_track is not None:
        v = np.asarray(vis_track, dtype=np.float64)
        if v.ndim == 2 and 0 <= index < v.shape[1]:
            col = v[:, index]
            # NaN (no sample) counts as shown, like the item tracks.
            return hidden | (np.nan_to_num(col, nan=1.0) < 0.5)
    if active_at_export is not None and not bool(active_at_export):
        hidden[:] = True
    return hidden


# --- material settings ----------------------------------------------------------------------------

def mat_track(track) -> dict | None:
    """Splits an "item:<key>:mat" array into named arrays, or None when it is missing or too short."""
    if track is None:
        return None
    t = np.asarray(track, dtype=np.float64)
    if t.ndim != 2 or t.shape[1] < ITEM_MAT_WIDTH:
        return None
    t = _fill(t)
    return {
        "colors": t[:, ITEM_MAT["colors"]].reshape(len(t), 8, 4),
        "emission": t[:, ITEM_MAT["emission"]],
        "emission_power": t[:, ITEM_MAT["emission_power"]],
        "light_cancel": t[:, ITEM_MAT["light_cancel"]],
        "line_color": t[:, ITEM_MAT["line_color"]],
        "line_width": t[:, ITEM_MAT["line_width"]],
    }


def _fill(t: np.ndarray) -> np.ndarray:
    """NaN rows (the item didn't exist yet) take the nearest sampled row."""
    t = t.copy()
    ok = ~np.isnan(t).any(axis=1)
    if not ok.any():
        return np.nan_to_num(t)
    idx = np.where(ok, np.arange(len(t)), -1)
    idx = np.maximum.accumulate(idx)
    first = int(np.argmax(ok))
    idx[idx < 0] = first
    return t[idx]


def changes(values: np.ndarray, eps: float = 1e-4) -> bool:
    v = np.asarray(values, dtype=np.float64)
    return bool(len(v) > 1 and np.nanmax(np.abs(v - v[:1])) > eps)


def tint_ratio(colors_now: np.ndarray, baked: list | None) -> np.ndarray | None:
    """(frames, 3) factor that turns a texture tinted with colour 1 as `baked` into colour 1 as it is
    on each frame: now / baked per channel (a black baked channel can't be recovered: factor 1).
    None when colour 1 never differs from the baked one."""
    if baked is None:
        return None
    now = np.asarray(colors_now, dtype=np.float64)[:, :3]
    b = np.asarray(baked, dtype=np.float64)[:3]
    if not np.any(np.abs(now - b[None, :]) > 1e-4):
        return None
    safe = np.where(b > 1e-4, b, 1.0)
    ratio = np.where(b[None, :] > 1e-4, now / safe[None, :], 1.0)
    return np.clip(ratio, 0.0, 64.0)


def emission_rgb(m: dict) -> np.ndarray:
    """(frames, 3) emission the item shaders add: colour x power."""
    return np.clip(m["emission"][:, :3] * m["emission_power"][:, None], 0.0, None)


def outline_thickness(line_width, global_width) -> np.ndarray:
    """Metres of inverted-hull outline for an item line width (Studio's per-item slider, default 1)
    and the scene's global line width (Studio's default 0.5). KK's item outline grows with both; the
    scale is matched by eye to Studio's default look (about 1.5 mm at the defaults)."""
    lw = np.clip(np.asarray(line_width, dtype=np.float64), 0.0, None)
    try:
        g = np.clip(np.asarray(global_width, dtype=np.float64), 0.0, None)
    except (TypeError, ValueError):
        g = np.array(0.5)
    g = np.where(np.isnan(g), 0.5, g)
    if g.ndim == 0 or g.size == 1:
        g = float(g.reshape(-1)[0]) if g.size else 0.5
    elif lw.ndim == 1 and len(lw) == 1:
        lw = np.repeat(lw, len(g))
    return 0.0015 * lw * (g / 0.5)


# --- character body alpha mask ------------------------------------------------------------------

def body_mask_flags(clothes: np.ndarray) -> np.ndarray:
    """(frames, 2) the body material's (_alpha_a, _alpha_b) from the "clothes" channel (its first
    column is the top's state: 0 on, 1-2 half off, 3 off). 1 = the outfit's alpha mask cuts the
    skin away under the clothes, 0 = the skin shows everywhere."""
    c = np.asarray(clothes, dtype=np.float64)
    if c.ndim == 1:
        c = c[:, None]
    state = np.clip(np.nan_to_num(c[:, 0], nan=0.0).round().astype(int), 0, 3)
    return _ALPHA_FLAGS[state]


def mask_off_frames(clothes: np.ndarray) -> np.ndarray:
    """(frames,) bool: frames on which the game draws the whole body (both flags 0), so Blender must
    not apply the outfit's alpha mask (else the skin under the removed clothes turns see-through)."""
    f = body_mask_flags(clothes)
    return (f[:, 0] < 0.5) & (f[:, 1] < 0.5)


# Renderers whose material ChaControl.ChangeAlphaMask gives the top's (_alpha_a, _alpha_b) besides the
# body: the bra's two meshes (ObjBraDef/ObjBraNuge, which carry the top's bra mask) and the top's inner
# meshes (ObjInnerDef/ObjInnerNuge). Every other clothing material keeps its own flags.
TOP_MASKED_RENDERERS = ("o_bra_a", "o_bra_b", "o_inner_a", "o_inner_b")


def top_masked(role, renderer_names) -> bool:
    """Whether a material's alpha mask follows the top's clothes state: the body's, and a material drawn
    by one of TOP_MASKED_RENDERERS (`renderer_names`: the leaf names of the renderers that draw it)."""
    if role == "body":
        return True
    return any(str(n).rsplit("/", 1)[-1] in TOP_MASKED_RENDERERS for n in (renderer_names or ()))


def force_visibility(clothes: np.ndarray, normal: float = 2.0) -> np.ndarray:
    """(frames,) KKBP "Force visibility" for a material whose alpha mask follows the top's state.

    The game keeps a texel where min(max(1 - _alpha_a, R), max(1 - _alpha_b, G)) >= 0.5 (R, G: the
    mask's channels). KKBP's alpha-mask parser keeps it where R is white at Force visibility 2, where R or
    G is white at 1, and everywhere at 0 (KKBP ADR 0057). So: top on (1, 1) -> `normal` (KKBP's 2), half
    off (0, 1) -> 1 (G alone; KK masks are white in G wherever they are white in R), off (0, 0) -> 0."""
    f = body_mask_flags(clothes)
    normal = float(normal)
    out = np.full(len(f), normal)
    half = (f[:, 0] < 0.5) & (f[:, 1] >= 0.5)
    out[half] = min(normal, 1.0)
    out[(f[:, 0] < 0.5) & (f[:, 1] < 0.5)] = 0.0
    return out


def alpha_mask_uv(floats) -> int:
    """Which UV set the game samples a clothing material's alpha mask with: 1 when the material's
    `_AlphaMaskuv` toggle is on (Shader Forge/main_opaque2 and the Koikano clothes shaders; a body-tights
    bra carries the top's bra mask in its second UV set, laid out like the body), else 0."""
    try:
        v = float((floats or {}).get("_AlphaMaskuv", 0.0))
    except (TypeError, ValueError):
        return 0
    return 1 if v >= 0.5 else 0


# --- lights ---------------------------------------------------------------------------------------

def light_shadow(track: np.ndarray) -> np.ndarray:
    """(frames,) bool: whether the light casts shadows (its shadow strength column, 0 when off)."""
    t = np.asarray(track, dtype=np.float64)
    if t.ndim != 2 or t.shape[1] < 20:
        return np.zeros(len(t), dtype=bool)
    return np.nan_to_num(t[:, 19]) > 0.0


def is_chara_light(meta: dict) -> bool:
    """Studio's character light (StudioScene/Light Chara/Directional Chara), which lights only the
    characters' layer: the add-on treats it like the camera's light."""
    path = (meta.get("path") or "").replace("\\", "/")
    return meta.get("owner") == "camera" or "Light Chara" in path or meta.get("name") == "Directional Chara"


# --- scene settings: mirrored or warned -------------------------------------------------------

def scene_warnings(effects: dict | None, map_info: dict | None = None, has_look: bool = False) -> list[str]:
    """What Studio's scene settings do in the game that the Blender scene doesn't reproduce. `has_look`:
    the export carries the per-frame camera look (exporter 0.1.8), which mirrors the colour grading,
    sun shafts, ambient shadow, line width and the map's time of day; older exports are told so."""
    out = []
    e = effects or {}
    old = " (exporter 0.1.8 exports it: re-export to get it)"
    if not has_look:
        ace = e.get("ace") or {}
        if ace.get("no", 0) not in (0, None, -1) and float(ace.get("blend", 0) or 0) < 1:
            out.append(f"colour grading (Amplify Color LUT {ace.get('no')}, blend {float(ace.get('blend') or 0):.2f}) "
                       "isn't reproduced" + old)
        if (e.get("sun_shafts") or {}).get("enable"):
            out.append("sun shafts aren't reproduced" + old)
        amb = e.get("ambient_shadow")
        if amb and e.get("ambient_shadow_strength") is None and any(abs(float(c) - 0.5019608) > 0.02 for c in list(amb)[:3]):
            out.append("Studio's ambient shadow tints the toon shadows in the game; without its strength the "
                       "add-on keeps KKBP's" + old)
        if map_info and map_info.get("sun") not in (None, 0):
            names = {1: "evening", 2: "night"}
            out.append(f"the map is set to {names.get(map_info.get('sun'), map_info.get('sun'))}: its objects and "
                       "its own lights are exported that way; the world and background don't follow it" + old)
    if e.get("shadow") is False:
        out.append("Studio's shadows are off: the Studio lights were set not to cast shadows")
    return out


# --- screen-effect items ------------------------------------------------------------------------

# Items that are camera effects drawn by their shader in screen space (xukmi's FX pack: Vignette and
# friends). Their mesh is only a carrier (Vignette is a 50 km cube around the scene); drawn as a
# surface in Blender it boxes the scene in or floats as a dark shape.
SCREEN_EFFECT_BUNDLES = ("xukmifx",)
SCREEN_EFFECT_SHADER_WORDS = ("vignette", "screenspace", "screen space", "imageeffect", "postprocess", "xukmi/fx")


def is_screen_effect(item: dict, glb_materials: list[dict] | None = None) -> bool:
    asset = item.get("asset") or {}
    bundle = str(asset.get("bundle", "")).replace("\\", "/").lower()
    if any(w in bundle for w in SCREEN_EFFECT_BUNDLES):
        return True
    shaders = [str((m.get("extras") or {}).get("kk2b_shader", "")).lower() for m in (glb_materials or [])]
    return bool(shaders) and all(any(w in s for w in SCREEN_EFFECT_SHADER_WORDS) for s in shaders)


# --- Material Editor and other material changes on items (exporter 0.1.8) ---------------------------

def material_values(meta: dict, data) -> dict:
    """{property: (frames, comps)} from a "mat:item:<key>:<renderer>:<slot>" channel and its header
    entry (MaterialSampler's layout: colours 4, floats 1, vectors 4, textures 5 = name index, offset xy,
    scale xy). Rows without a sample take the nearest one."""
    d = _fill(np.asarray(data, dtype=np.float64))
    out, at = {}, 0
    for kind, width in (("colors", 4), ("floats", 1), ("vectors", 4), ("textures", 5)):
        for prop in meta.get(kind, []):
            out[prop] = d[:, at:at + width]
            at += width
    return out


def item_material_channel(header_materials: dict, key, renderer: int | None, material_name: str) -> str | None:
    """The channel of one prop material: same item, renderer and game material name (the glb's, without
    Blender's ".001" suffix)."""
    if renderer is None:
        return None
    prefix = f"mat:item:{key}:{renderer}:"
    for name, meta in (header_materials or {}).items():
        if name.startswith(prefix) and meta.get("material") == material_name:
            return name
    return None


def override_state(base: dict | None, values: dict, n: int) -> dict:
    """The item's look for one material: what the material itself held each frame (Studio's settings
    and Material Editor's edits both land there) where the channel has the property, else the item's
    Studio settings (`base`, mat_track's dict)."""
    st = {k: v.copy() for k, v in (base or {}).items()}
    if not st:
        st = {"colors": np.ones((n, 8, 4)), "emission": np.zeros((n, 4)), "emission_power": np.zeros(n),
              "light_cancel": np.zeros(n), "line_color": np.zeros((n, 4)), "line_width": np.ones(n)}
    if "_Color" in values:
        st["colors"][:, 0, :] = values["_Color"]
    if "_Color2" in values:
        st["colors"][:, 1, :] = values["_Color2"]
    if "_Color3" in values:
        st["colors"][:, 2, :] = values["_Color3"]
    if "_ShadowColor" in values:
        st["colors"][:, 6, :] = values["_ShadowColor"]
    if "_EmissionColor" in values:
        st["emission"] = values["_EmissionColor"]
    if "_EmissionPower" in values:
        st["emission_power"] = values["_EmissionPower"][:, 0]
    if "_LightCancel" in values:
        st["light_cancel"] = values["_LightCancel"][:, 0]
    if "_LineColor" in values:
        st["line_color"] = values["_LineColor"]
    if "_LineWidthS" in values:
        st["line_width"] = values["_LineWidthS"][:, 0]
    if "_MainTex" in values:
        st["main_tex"] = values["_MainTex"]  # name index, offset xy, scale xy
    return st


def texture_swapped(values: dict) -> list[str]:
    """Texture slots whose texture changes during the clip (the prop keeps the one at export)."""
    out = []
    for prop, v in values.items():
        if v.shape[1] == 5 and prop.startswith("_") and len(v) > 1 and np.ptp(v[:, 0]) > 0.5:
            out.append(prop)
    return out
