"""Text Plugin (jim60105's KK_StudioTextPlugin) subtitles in Blender.

In Studio a text is a folder named "-Text Plugin:<text>" (a newline written as the two characters \\n)
holding a Unity TextMesh, child "TextObj", turned 180 degrees about Y; the plugin also keeps its settings
as child folders under "-Text Config" ("-Text Font:<name>", "-Text FontSize:<n>", "-Text FontStyle:",
"-Text Color:#RRGGBBAA", "-Text Anchor:", "-Text Align:"). The TextMesh has fontSize 500 and characterSize
0.002 x FontSize, and its shader (GUI/3D Text Shader) draws the glyphs unlit in the text's colour,
blended, depth tested, both sides.

Exporter 0.1.11 draws each text with the game's own font into texts/text_NNN.png (its coverage) and
records where it sits and, per frame, whether it shows and its colour ("folder:<key>:text"): Blender gets a
plane with that picture. Older exports only have the folder names: the text is written with a Blender
font and an approximate size, and left hidden, since the exports don't say when the plugin shows it.

The pure parts are tested without Blender; build() needs bpy.
"""

from __future__ import annotations

import os

import numpy as np

PREFIX = "-Text Plugin:"
CONFIG = "-Text Config"
_SETTINGS = {
    "-Text Font:": "font",
    "-Text FontSize:": "size",
    "-Text FontStyle:": "style",
    "-Text Color:": "color",
    "-Text Anchor:": "anchor",
    "-Text Align:": "alignment",
}
# The plugin's own defaults (its config's default values).
DEFAULTS = {"font": "MS Gothic", "size": 1.0, "style": "Normal", "color": "#FFFFFFFF", "anchor": "MiddleCenter",
            "alignment": "Center"}
FONT_SIZE = 500  # TextPlugin.MakeTextObj
CHARACTER_SIZE_PER_SIZE = 0.002  # TextPlugin.SetCharacterSize


def _colour(hexstr: str) -> list[float]:
    h = (hexstr or "").strip().lstrip("#")
    if len(h) == 6:
        h += "FF"
    try:
        return [int(h[i:i + 2], 16) / 255.0 for i in range(0, 8, 2)]
    except ValueError:
        return [1.0, 1.0, 1.0, 1.0]


def from_folders(folders: list[dict]) -> list[dict]:
    """The texts among scene.json's folders, in folder order: {key, track, text, font, style, font_size,
    character_size, color (gamma RGBA), anchor, alignment, export (the exporter's own entry or None)}."""
    by_parent: dict = {}
    for f in folders or []:
        by_parent.setdefault(f.get("parent"), []).append(f)
    out = []
    for f in folders or []:
        name = f.get("name") or ""
        if not name.startswith(PREFIX):
            continue
        settings = dict(DEFAULTS)
        for cfg in by_parent.get(f.get("key"), []):
            if (cfg.get("name") or "") != CONFIG:
                continue
            for s in by_parent.get(cfg.get("key"), []):
                sname = s.get("name") or ""
                for prefix, field in _SETTINGS.items():
                    if sname.startswith(prefix):
                        settings[field] = sname[len(prefix):]
        try:
            size = float(settings["size"])
        except (TypeError, ValueError):
            size = 1.0
        exp = f.get("text") if isinstance(f.get("text"), dict) else None
        t = {
            "key": f.get("key"),
            "track": f.get("track"),
            "text": name[len(PREFIX):].replace("\\n", "\n"),
            "font": settings["font"],
            "style": settings["style"],
            "font_size": FONT_SIZE,
            "character_size": CHARACTER_SIZE_PER_SIZE * size,
            "color": _colour(settings["color"]),
            "anchor": settings["anchor"],
            "alignment": settings["alignment"],
            "export": exp,
        }
        if exp:
            for k_exp, k in (("string", "text"), ("font", "font"), ("style", "style"), ("font_size", "font_size"),
                             ("character_size", "character_size"), ("anchor", "anchor"), ("alignment", "alignment")):
                if exp.get(k_exp) is not None:
                    t[k] = exp[k_exp]
            if isinstance(exp.get("color"), list) and len(exp["color"]) >= 4:
                t["color"] = [float(v) for v in exp["color"][:4]]
        out.append(t)
    return out


def config_folder_keys(folders: list[dict]) -> set:
    """Keys of the plugin's settings folders ("-Text Config" and its children)."""
    by_parent: dict = {}
    for f in folders or []:
        by_parent.setdefault(f.get("parent"), []).append(f)
    keys, stack = set(), [f.get("key") for f in folders or [] if (f.get("name") or "") == CONFIG]
    while stack:
        k = stack.pop()
        if k in keys:
            continue
        keys.add(k)
        stack.extend(c.get("key") for c in by_parent.get(k, []))
    return keys


def line_height(font_size: float, character_size: float) -> float:
    """A TextMesh line's height in its own units: a font pixel is a tenth of the character size."""
    return float(font_size) * float(character_size) / 10.0


def anchor_offset(anchor: str, width: float, height: float) -> tuple[float, float]:
    """Where a text block's upper-left corner sits relative to the TextMesh's origin (x right, y up)."""
    a = (anchor or "MiddleCenter").lower()
    x = 0.0 if a.endswith("left") else (-width if a.endswith("right") else -width / 2.0)
    y = 0.0 if a.startswith("upper") else (height if a.startswith("lower") else height / 2.0)
    return x, y


def srgb_to_linear(c):
    c = np.clip(np.asarray(c, dtype=np.float64), 0, None)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


# --- Blender ------------------------------------------------------------------------------------------

# Windows font files for the names the plugin offers most (Blender text objects need a file; a font
# with Japanese covers both scripts, as the game's font fallback does).
_FONT_FILES = {
    "segoe ui": ("segoeuib.ttf", "segoeui.ttf"),
    "ms gothic": ("msgothic.ttc",),
    "yu gothic": ("YuGothB.ttc", "YuGothM.ttc"),
    "meiryo": ("meiryob.ttc", "meiryo.ttc"),
    "arial": ("arialbd.ttf", "arial.ttf"),
}
_CJK_FALLBACK = ("YuGothB.ttc", "meiryob.ttc", "msgothic.ttc", "NotoSansCJK-Bold.ttc", "NotoSansCJK-Regular.ttc")


def _needs_cjk(s: str) -> bool:
    return any(ord(ch) > 0x2E7F for ch in s)


FONT_DIRS_ENV = "KK2BLENDER_FONTS"  # extra font folders (os.pathsep separated), searched first


def _font_file(name: str, text: str):
    extra = [d for d in os.environ.get(FONT_DIRS_ENV, "").split(os.pathsep) if d]
    dirs = extra + [os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"),
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Windows", "Fonts"),
            "/usr/share/fonts/opentype/noto", "/usr/share/fonts/truetype/noto", "/usr/share/fonts"]
    wanted = list(_CJK_FALLBACK) if _needs_cjk(text) else []
    wanted += list(_FONT_FILES.get((name or "").lower(), ()))
    for f in wanted:
        for d in dirs:
            p = os.path.join(d, f)
            if os.path.isfile(p):
                return p
    return None


def _text_material(name: str, image, colour, frames, colour_track):
    import bpy
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    if hasattr(mat, "surface_render_method"):
        # Dithered, not blended: EEVEE orders blended surfaces by object origin only, so a character's
        # blended eyes or hair could be drawn over the subtitles (sorting.py).
        mat.surface_render_method = "DITHERED"
    mat.use_backface_culling = False
    t = mat.node_tree
    for n in list(t.nodes):
        t.nodes.remove(n)
    out = t.nodes.new("ShaderNodeOutputMaterial")
    em = t.nodes.new("ShaderNodeEmission")
    em.name = em.label = "KK2Blender text colour"
    tr = t.nodes.new("ShaderNodeBsdfTransparent")
    mix = t.nodes.new("ShaderNodeMixShader")
    alpha = t.nodes.new("ShaderNodeMath")
    alpha.operation = "MULTIPLY"
    alpha.name = alpha.label = "KK2Blender text alpha"
    c = list(colour) + [1.0] * (4 - len(colour))
    em.inputs["Color"].default_value = (*srgb_to_linear(c[:3]), 1.0)
    em.inputs["Strength"].default_value = 1.0
    alpha.inputs[1].default_value = float(c[3])
    if image is not None:
        tex = t.nodes.new("ShaderNodeTexImage")
        tex.image = image
        tex.interpolation = "Linear"
        t.links.new(tex.outputs["Alpha"], alpha.inputs[0])
    else:
        alpha.inputs[0].default_value = 1.0
    t.links.new(alpha.outputs[0], mix.inputs[0])
    t.links.new(tr.outputs[0], mix.inputs[1])
    t.links.new(em.outputs[0], mix.inputs[2])
    t.links.new(mix.outputs[0], out.inputs["Surface"])
    if colour_track is not None and frames is not None:
        from . import anim
        rgba = np.asarray(colour_track, dtype=np.float64)
        if len(rgba) > 1 and np.nanmax(np.abs(rgba - rgba[:1])) > 1e-5:
            lin = srgb_to_linear(rgba[:, :3])
            curves = anim.Curves(t, f"{name} (KK2Blender)")
            path = em.inputs["Color"].path_from_id() + ".default_value"
            for i in range(3):
                curves.curve(path, i, frames, lin[:, i], group="Text")
            curves.curve(alpha.inputs[1].path_from_id() + ".default_value", 0, frames, rgba[:, 3], group="Text")
    return mat


def _plane(name: str, rect):
    """A quad over rect (x0, y0, x1, y1) in the TextObj's Unity space, UVs 0..1, in Blender's axes."""
    import bpy
    from . import space
    x0, y0, x1, y1 = (float(v) for v in rect)
    corners = np.array([[x0, y0, 0.0], [x1, y0, 0.0], [x1, y1, 0.0], [x0, y1, 0.0]])
    verts = [tuple(v) for v in space.unity_point(corners)]
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], [(0, 1, 2, 3)])
    uv = me.uv_layers.new(name="UVMap")
    for loop, (u, v) in zip(uv.data, ((0, 0), (1, 0), (1, 1), (0, 1))):
        loop.uv = (u, v)
    return me


def _font_object(name: str, t: dict, log):
    """Older exports: the words as a Blender text object, laid out like the TextMesh as far as known."""
    import bpy
    cu = bpy.data.curves.new(name, "FONT")
    cu.body = t["text"]
    path = _font_file(t.get("font"), t["text"])
    if path:
        try:
            cu.font = bpy.data.fonts.load(path, check_existing=True)
        except Exception as e:  # a font file Blender can't read: keep its default font
            log(f"text font {path} not loaded: {e}")
    size = line_height(t["font_size"], t["character_size"])
    cu.size = size
    cu.align_x = {"left": "LEFT", "right": "RIGHT"}.get(str(t.get("alignment", "")).lower(), "CENTER")
    a = str(t.get("anchor", "MiddleCenter")).lower()
    cu.align_y = "TOP" if a.startswith("upper") else ("BOTTOM" if a.startswith("lower") else "CENTER")
    obj = bpy.data.objects.new(name, cu)
    # The curve is drawn in Blender's XY; the TextMesh in Unity's XY. Unity (x, y, 0) is Blender
    # (-x, 0, y) in the TextObj's frame: turn the text into that plane.
    # (C maps (x, y, 0) there too, but mirrors; a flat text only needs the proper rotation that agrees.)
    rot = np.eye(4)
    rot[:3, :3] = [[-1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, 1.0, 0.0]]
    return obj, rot


def rect_fit(text_size, rect) -> float:
    """The factor that brings a text block of `text_size` (width, height) inside the game's own text
    bounds `rect` ([x0, y0, x1, y1] in the TextMesh's units, recorded by the exporter): the smaller of
    the width and height ratios, so a Blender font wider than the game's (CJK fallback fonts are) never
    runs past the game's text and off its panel. A height far below the width's (a line of symbols the
    game measured without its glyphs) is ignored. 1 when either size is unknown."""
    try:
        w, h = float(text_size[0]), float(text_size[1])
        tw, th = float(rect[2]) - float(rect[0]), float(rect[3]) - float(rect[1])
    except (TypeError, ValueError, IndexError):
        return 1.0
    if min(w, tw) <= 0.0:
        return 1.0
    fit = tw / w
    if h > 0.0 and th > 0.0 and th / h > 0.25 * fit:
        fit = min(fit, th / h)
    return float(np.clip(fit, 0.25, 4.0))


def _fit_to_rect(items):
    """Blender-font texts fitted inside the game's text bounds (rect_fit): Blender's and Unity's fonts don't
    share a size unit (the PA-15 scene's subtitles came out at 0.7 of the game's). Each text is measured
    on its own as a mesh (one depsgraph pass for all would evaluate the whole scene)."""
    import bpy
    for obj, rect in items:
        try:
            tmp = bpy.data.meshes.new_from_object(obj)
        except RuntimeError:
            continue
        if len(tmp.vertices):
            co = np.empty(len(tmp.vertices) * 3)
            tmp.vertices.foreach_get("co", co)
            co = co.reshape(-1, 3)
            size = co.max(axis=0) - co.min(axis=0)
            obj.data.size *= rect_fit(size[:2], rect)
        bpy.data.meshes.remove(tmp)


def build(folder, frame_start: int, collection, log=print, pictures: bool = True) -> list:
    """Text objects for the export's Text Plugin texts, keyed with their folder's transform and, with
    exporter 0.1.11, the text's own visibility and colour. `pictures` False writes every text with a
    Blender font even where the export drew it (the Studio plugin 0.1.11 and 0.1.12 drew subtitles set
    at a large font size with glyphs missing); they still show on their frames, in their colour."""
    import bpy
    from . import anim, pose, space
    found = from_folders(folder.scene.get("folders") or [])
    if not found:
        return []
    tracks = folder.scene_tracks
    made = []
    legacy = 0
    to_fit = []
    for i, t in enumerate(found):
        name = f"Text {t['key']}: {t['text'].splitlines()[0][:24] if t['text'] else ''}"
        track = t.get("track")
        if tracks is None or track not in tracks:
            continue
        data = pose.fill_gaps(tracks.full(track))
        frames = np.arange(len(data), dtype=np.float64) + frame_start
        exp = t.get("export") or {}
        local = np.eye(4)
        if isinstance(exp.get("local"), list) and len(exp["local"]) == 12:
            local = space.rows_to_matrices(np.asarray(exp["local"], dtype=np.float64))
        else:
            local[:3, :3] = np.diag([-1.0, 1.0, -1.0])  # the plugin's 180 degrees about Y
        text_track = f"{track}:text"
        vis_rgba = pose.fill_gaps(tracks.full(text_track)) if text_track in tracks else None
        pic = exp.get("file")
        image = None
        if pic and (folder.path / pic).exists():
            image = bpy.data.images.load(str(folder.path / pic), check_existing=True)
            image.colorspace_settings.name = "Non-Color"
            image.alpha_mode = "STRAIGHT"
        if not pictures:
            image = None
        if image is not None and isinstance(exp.get("rect"), list):
            obj = bpy.data.objects.new(name, _plane(name, exp["rect"]))
            extra = np.eye(4)
        else:
            obj, extra = _font_object(name, t, log)
            legacy += 1
        mat = _text_material(name, image, t["color"], frames, vis_rgba[:, 1:5] if vis_rgba is not None else None)
        obj.data.materials.append(mat)
        obj.visible_shadow = False
        obj["kk2b_text"] = t["text"]
        obj["kk2b_key"] = t["key"]
        collection.objects.link(obj)
        if obj.type == "FONT" and exp and isinstance(exp.get("rect"), list):
            to_fit.append((obj, exp["rect"]))
        world = space.unity_to_blender(space.rows_to_matrices(data[:, :12]) @ local) @ extra
        curves = anim.Curves(obj, f"{obj.name} (KK2Blender)")
        loc, quat, scale = space.decompose(world)
        obj.rotation_mode = "QUATERNION"
        for k in range(3):
            curves.curve("location", k, frames, loc[:, k], group="Object Transforms")
        for k in range(4):
            curves.curve("rotation_quaternion", k, frames, quat[:, k], group="Object Transforms")
        for k in range(3):
            curves.curve("scale", k, frames, scale[:, k], group="Object Transforms", eps=1e-7)
        if vis_rgba is not None:
            hidden = (np.nan_to_num(vis_rgba[:, 0]) < 0.5) | (np.nan_to_num(data[:, 12]) < 0.5)
        else:
            hidden = np.ones(len(data), dtype=bool)  # older exports don't say when the plugin shows it
        if hidden.all():
            obj.hide_render = obj.hide_viewport = True
        elif hidden.any():
            fh = hidden.astype(float)
            curves.curve("hide_render", 0, frames, fh, group="Visibility", interpolation="CONSTANT")
            curves.curve("hide_viewport", 0, frames, fh, group="Visibility", interpolation="CONSTANT")
        made.append(obj)
    if to_fit:
        _fit_to_rect(to_fit)
    if legacy and not pictures:
        log(f"{legacy} Text Plugin texts were written with a Blender font (as asked)")
    elif legacy:
        log(f"{legacy} Text Plugin texts were written with a Blender font and left hidden: this export doesn't "
            f"record when the plugin shows each one; re-export with the Studio plugin 0.1.11 to get them drawn "
            f"with the game's font and shown on their frames")
    return made


def rebuild(folder, frame_start: int, log=print, pictures: bool = True) -> list:
    """Replaces the scene's Text Plugin texts (an imported blend's) with new ones, e.g. written with a
    Blender font instead of the export's pictures."""
    import bpy
    olds = [o for o in bpy.data.objects if "kk2b_text" in o.keys()]
    collection = olds[0].users_collection[0] if olds and olds[0].users_collection else bpy.context.scene.collection
    for o in olds:
        data, mats = o.data, [m for m in getattr(o.data, "materials", []) if m is not None]
        bpy.data.objects.remove(o)
        if data is not None and data.users == 0:
            (bpy.data.meshes if isinstance(data, bpy.types.Mesh) else bpy.data.curves).remove(data)
        for m in mats:
            if m.users == 0:
                bpy.data.materials.remove(m)
    return build(folder, frame_start, collection, log=log, pictures=pictures)
