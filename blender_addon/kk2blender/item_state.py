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
        g = float(global_width)
    except (TypeError, ValueError):
        g = 0.5
    return 0.0015 * lw * (max(g, 0.0) / 0.5)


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

def scene_warnings(effects: dict | None, map_info: dict | None = None) -> list[str]:
    """What Studio's scene settings do in the game that the Blender scene doesn't reproduce."""
    out = []
    e = effects or {}
    ace = e.get("ace") or {}
    if ace.get("no", 0) not in (0, None, -1) and float(ace.get("blend", 0) or 0) > 0:
        out.append(f"colour grading (Amplify Color LUT {ace.get('no')}, blend {float(ace.get('blend')):.2f}) "
                   "isn't reproduced; grade in the compositor if needed")
    if (e.get("sun_shafts") or {}).get("enable"):
        out.append("sun shafts aren't reproduced")
    if e.get("shadow") is False:
        out.append("Studio's shadows are off: the Studio lights were set not to cast shadows")
    amb = e.get("ambient_shadow")
    if amb and any(abs(float(c) - 0.5019608) > 0.02 for c in list(amb)[:3]):
        out.append("Studio's ambient shadow colour changes the toon shadow tint in the game; the add-on's "
                   "toon shadow keeps its own")
    if map_info and map_info.get("sun") not in (None, 0):
        names = {1: "evening", 2: "night"}
        out.append(f"the map is set to {names.get(map_info.get('sun'), map_info.get('sun'))}: its objects and "
                   "its own lights are exported that way; the add-on's lighting presets don't change with it")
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
