"""Endfield look: an Arknights: Endfield style toon layer over KKBP's character materials, in one click.

What it does is described in docs/endfield-look.md. Every KKBP light/dark material keeps its own nodes;
the layer computes the Endfield colour with the steps of Talos Shader's CharacterNPR shaders (read
from their compiled programs: camera-following key light, the diffuse ramp with its terminator tint
and luminance keep, the shadow colour from the albedo or the shadow LUT, the flat ambient through the
fill, GGX specular, the face SDF, the skin edge tint, the hair band, the eye matcap, the character
page's point / spot / rim / fog lights and the grade LUT) and feeds it into both the Light and the Dark
input of KKBP's shader group, so KKBP's alpha masks, Hidden keys and outlines keep working. Removing
the layer relinks KKBP's own textures; applying it again first removes it, so nothing stacks.

The formulas are in endfield_math.py (numpy), which the tests compare against these node groups; the
numbers (light rigs, page lights, material values) in endfield_data.json.
"""

from __future__ import annotations

import math
import os
import sys

import bpy
from mathutils import Matrix, Vector

from . import endfield_classify as cls
from . import endfield_math as em

VERSION = 3
SETTINGS = "KK2Blender Endfield Settings"
COORDS = "KK2Blender Endfield Coords"
LIGHT = "KK2Blender Endfield Light"
SHADE = "KK2Blender Endfield Shade"
GRADE_GROUP = "KK2Blender Endfield Grade"
SPEC_UV = "KK2Blender Endfield Spec Ramp UV"
HAIR_UV = "KK2Blender Endfield Hair Ramp UV"
BANGS = "KK2Blender Endfield Through Bangs"
PREFIX = "EF "                 # every node the layer adds to a material
TAG = "kk2b_endfield"          # on a material the layer drives: its kind
OUTLINE = "kkbp_outline"
KEY = "kkbp_key"
THROUGH_ATTR = "kk2b_through"
MI_ATTR = "kk2b_material_index"   # the bangs copies' material index, kept by value
HEAD_EMPTY = "KK2Blender Endfield Head"
PAGE_EMPTY = "KK2Blender Endfield Page Light"
SUN = "KK2Blender Endfield Key"
STAGE = "KK2Blender Endfield Stage"
CAMERA = "KK2Blender Endfield Camera"
GRADE = "KK2Blender Endfield Grade"   # the 0.1.9 compositor grade (removed on apply; the grade is in the materials now)
MAX_PAGE = 13                  # the most page lights a Talos character page has
GRADE_LUT = "endfield_grade_lut"

# The default grade's grey response, sampled from Talos's grade LUT at its 32 grey cells (scene-linear
# in -> linear out): only used when no Talos folder is set, as a per-channel tone curve.
GRADE_IN = (0.0, 0.0207, 0.0452, 0.0903, 0.1255, 0.1732, 0.2378, 0.3254, 0.4442, 0.6052, 0.8235, 1.1194, 1.5205, 2.0642)
GRADE_OUT = (0.0, 0.0060, 0.0142, 0.0369, 0.0612, 0.0999, 0.1620, 0.2462, 0.3467, 0.5089, 0.6724, 0.8148, 0.9301, 1.0)

# Per-material inputs the UI shows for override (group, name, min, max).
MATERIAL_INPUTS = (
    (SHADE, "Shadow Brightness", 0.0, 1.0), (SHADE, "Shadow Saturation", 0.0, 2.0), (SHADE, "Metallic", 0.0, 1.0),
    (SHADE, "Specular", 0.0, 1.0), (SHADE, "Smoothness", 0.0, 1.0), (LIGHT, "Rim Off Scale", 0.0, 1.5),
    (SHADE, "Hair Band", 0.0, 1.0), (SHADE, "Band Intensity", 0.0, 3.0), (SHADE, "Matcap Strength", 0.0, 2.0),
)


def _globals():
    g = {
        "Layer Strength": ("VALUE", 1.0),
        "Key": ("VECTOR", (0.0, -0.8, 0.53)),
        "Cam Back": ("VECTOR", (0.0, -1.0, 0.0)),
        "Key Radiance": ("VALUE", 1.6243868),
        "Direct Mul": ("VALUE", 1.0),
        "Shadow Intensity": ("VALUE", 0.65),
        "Ambient Intensity": ("VALUE", 0.28772247),
        "Shadow Offset": ("VALUE", -0.1),
        "Cloth Ambient": ("VECTOR", (1.0, 1.0, 1.0)),
        "Skin Ambient": ("VECTOR", (1.0, 1.0, 1.0)),
        "Skin Main": ("VECTOR", (1.0, 1.0, 1.0)),
        "Fill Dir": ("VECTOR", (0.0, 0.0, 1.0)),
        "Fill Offset": ("VALUE", 0.15),
        "Fill Scale": ("VALUE", 1.5),
        "Fill Bias": ("VALUE", 0.5),
        "Flat Ambient": ("VALUE", 1.0),
        "Spec Mul": ("VALUE", 1.0),
        "Page On": ("VALUE", 1.0),
        "Grade On": ("VALUE", 1.0),
        "Grade Exposure": ("VALUE", 1.0),
        "Through Opacity": ("VALUE", 0.75),
    }
    for i in range(MAX_PAGE):
        g[f"PL{i} Pos"] = ("VECTOR", (0.0, 0.0, -1000.0))
        g[f"PL{i} Dir"] = ("VECTOR", (0.0, 0.0, -1.0))
        g[f"PL{i} Color"] = ("VECTOR", (0.0, 0.0, 0.0))
        g[f"PL{i} A"] = ("VECTOR", (1.0, -1.0, 0.0))      # 1 / range, falloff exponent, type
        g[f"PL{i} B"] = ("VECTOR", (0.0, -1.0, 1.0))      # spot, cos(outer / 2), 1 / (cos(inner / 2) - cos(outer / 2))
        g[f"PL{i} D"] = ("VECTOR", (0.0, 0.0, 0.0))       # Data.x, Data.y, Data.w
        g[f"PL{i} Spec"] = ("VALUE", 0.0)
    return g


GLOBALS = _globals()


def log_default(msg):
    print("[KK2Blender Endfield]", msg)


# --- a small node builder ------------------------------------------------------------------------

class _B:
    def __init__(self, tree):
        self.tree, self.nodes, self.links = tree, tree.nodes, tree.links
        self.x = 0

    def _set(self, sock, v):
        if isinstance(v, bpy.types.NodeSocket):
            self.links.new(v, sock)
        elif v is not None:
            try:
                sock.default_value = v
            except (TypeError, ValueError):
                n = len(sock.default_value)
                sock.default_value = tuple(v)[:n] if len(v) >= n else (*v, *([1.0] * (n - len(v))))

    def node(self, idname, **props):
        n = self.nodes.new(idname)
        for k, v in props.items():
            setattr(n, k, v)
        self.x += 1
        n.location = ((self.x % 40) * 180, -(self.x // 40) * 300)
        return n

    def math(self, op, a, b=0.0, c=0.0, clamp=False):
        n = self.node("ShaderNodeMath", operation=op, use_clamp=clamp)
        self._set(n.inputs[0], a)
        self._set(n.inputs[1], b)
        self._set(n.inputs[2], c)
        return n.outputs[0]

    def add(self, a, b):
        return self.math("ADD", a, b)

    def sub(self, a, b):
        return self.math("SUBTRACT", a, b)

    def mul(self, a, b):
        return self.math("MULTIPLY", a, b)

    def mad(self, a, b, c):
        return self.math("MULTIPLY_ADD", a, b, c)

    def sat(self, a):
        return self.math("ADD", a, 0.0, clamp=True)

    def lerp(self, a, b, t):
        """a + (b - a) t on floats, t unclamped."""
        return self.mad(self.sub(b, a), t, a)

    def vec(self, op, a, b=None, scale=None):
        n = self.node("ShaderNodeVectorMath", operation=op)
        self._set(n.inputs[0], a)
        if b is not None:
            self._set(n.inputs[1], b)
        if scale is not None:
            self._set(n.inputs[3], scale)
        return n.outputs["Value"] if op in ("DOT_PRODUCT", "LENGTH", "DISTANCE") else n.outputs["Vector"]

    def vadd(self, a, b):
        return self.vec("ADD", a, b)

    def vsub(self, a, b):
        return self.vec("SUBTRACT", a, b)

    def vmul(self, a, b):
        return self.vec("MULTIPLY", a, b)

    def vscale(self, a, s):
        return self.vec("SCALE", a, scale=s)

    def dot(self, a, b):
        return self.vec("DOT_PRODUCT", a, b)

    def norm(self, a):
        return self.vec("NORMALIZE", a)

    def vlerp(self, a, b, t):
        """a + (b - a) t on vectors/colours, t unclamped (a float socket or number)."""
        return self.vadd(a, self.vscale(self.vsub(b, a), t))

    def splat(self, s):
        return self.comb(s, s, s)

    def smooth01(self, t):
        """t clamped to 0..1, then t^2 (3 - 2t), as the shaders write it."""
        t = self.sat(t)
        return self.mul(self.mul(t, t), self.mad(t, -2.0, 3.0))

    def sep(self, v):
        n = self.node("ShaderNodeSeparateXYZ")
        self._set(n.inputs[0], v)
        return n.outputs[0], n.outputs[1], n.outputs[2]

    def comb(self, x, y, z):
        n = self.node("ShaderNodeCombineXYZ")
        for i, v in enumerate((x, y, z)):
            self._set(n.inputs[i], v)
        return n.outputs[0]

    def lum(self, c):
        x, y, z = self.sep(c)
        return self.add(self.add(self.mul(x, float(em.LUM[0])), self.mul(y, float(em.LUM[1]))), self.mul(z, float(em.LUM[2])))

    def vmax3(self, c):
        x, y, z = self.sep(c)
        return self.math("MAXIMUM", self.math("MAXIMUM", x, y), z)

    def vmin3(self, c):
        x, y, z = self.sep(c)
        return self.math("MINIMUM", self.math("MINIMUM", x, y), z)

    def srgb_encode(self, x):
        """max(x,0)^(1/2.4) * 1.055 - 0.055, clamped at 0: the shaders' linear -> sRGB step."""
        return self.math("MAXIMUM", self.mad(self.math("POWER", self.math("MAXIMUM", x, 0.0), 1.0 / 2.4), 1.055, -0.055), 0.0)

    def vsrgb_encode(self, c):
        x, y, z = self.sep(c)
        return self.comb(self.srgb_encode(x), self.srgb_encode(y), self.srgb_encode(z))


def _iface(tree, name, in_out, kind, default=None, lo=None, hi=None):
    st = {"VALUE": "NodeSocketFloat", "RGBA": "NodeSocketColor", "VECTOR": "NodeSocketVector",
          "SHADER": "NodeSocketShader"}[kind]
    s = tree.interface.new_socket(name, in_out=in_out, socket_type=st)
    if default is not None and hasattr(s, "default_value"):
        if kind == "RGBA" and len(default) == 3:
            default = (*default, 1.0)
        s.default_value = default
    if lo is not None:
        s.min_value = lo
    if hi is not None:
        s.max_value = hi
    return s


def _fresh_group(name, kind="ShaderNodeTree", force=False):
    g = bpy.data.node_groups.get(name)
    if g is not None and g.get("kk2b_endfield_version") == VERSION and not force:
        return g, False
    if g is not None:
        g.name = name + " (old)"
    g = bpy.data.node_groups.new(name, kind)
    g["kk2b_endfield_version"] = VERSION
    return g, True


def _drop_old_groups():
    for g in [g for g in bpy.data.node_groups if g.name.startswith("KK2Blender Endfield") and "(old)" in g.name]:
        if g.users == 0:
            bpy.data.node_groups.remove(g)


# --- the settings group: the scene's global values, read by every material -------------------------

def settings_group():
    g, new = _fresh_group(SETTINGS)
    if not new:
        return g
    out = g.nodes.new("NodeGroupOutput")
    out.location = (600, 0)
    for i, (name, (kind, default)) in enumerate(GLOBALS.items()):
        _iface(g, name, "OUTPUT", kind)
        if kind == "VALUE":
            n = g.nodes.new("ShaderNodeValue")
            n.outputs[0].default_value = default
        else:
            n = g.nodes.new("ShaderNodeCombineXYZ")
            for j in range(3):
                n.inputs[j].default_value = default[j]
        n.name = n.label = name
        n.location = (0, -120 * i)
        g.links.new(n.outputs[0], out.inputs[name])
    return g


def set_global(name, value):
    g = settings_group()
    n = g.nodes.get(name)
    if n is None:
        return
    if GLOBALS[name][0] == "VALUE":
        n.outputs[0].default_value = float(value)
    else:
        for j in range(3):
            if not n.inputs[j].is_linked and not _driven(n.inputs[j]):
                n.inputs[j].default_value = float(value[j])


def _driven(sock):
    ad = sock.id_data.animation_data
    if ad is None:
        return False
    path = sock.path_from_id("default_value")
    return any(fc.data_path == path for fc in ad.drivers)


def get_global(name):
    n = settings_group().nodes.get(name)
    if GLOBALS[name][0] == "VALUE":
        return n.outputs[0].default_value
    return tuple(n.inputs[j].default_value for j in range(3))


# --- the key light: Talos's camera-following key (NprLights.KeyDir) ---------------------------------

def _key_expressions(bias_x, bias_y):
    """Driver expressions for the key direction (toward the light, Blender space) from the camera's
    matrix: a, b, c its third column (the camera's back), d, e, g its second (its up). This is
    em.key_direction with the camera's own up, as KeyDir takes it."""
    bx = math.radians(bias_x)
    by = math.radians(bias_y)
    el = f"max({bx:.6f},asin(clamp(c,-1.0,1.0)))"
    h = f"(atan2(a*g-d*c,b*g-e*c)+{by:.6f})"
    return (f"sin{h}*cos({el})", f"cos{h}*cos({el})", f"sin({el})",
            # the key sun's Euler X and Z (its -Z toward the scene, +Z toward the light)
            f"{math.pi / 2:.6f}-{el}", f"atan2(sin{h},-cos{h})")


def _camera_vars(fc, camera, names=("a", "b", "c", "d", "e", "g")):
    drv = fc.driver
    drv.type = "SCRIPTED"
    for v in list(drv.variables):
        drv.variables.remove(v)
    # an RNA path indexes matrix_world column first: matrix_world[c][r] is the matrix's row r, column c
    paths = {"a": "matrix_world[2][0]", "b": "matrix_world[2][1]", "c": "matrix_world[2][2]",
             "d": "matrix_world[1][0]", "e": "matrix_world[1][1]", "g": "matrix_world[1][2]"}
    for name in names:
        var = drv.variables.new()
        var.name, var.type = name, "SINGLE_PROP"
        var.targets[0].id_type = "OBJECT"
        var.targets[0].id = camera
        var.targets[0].data_path = paths[name]


def drive_key(camera, bias_x=32.0, bias_y=12.0, sun=None):
    """Makes the key direction (and the key sun, when given) and the camera back vector follow `camera`
    as Talos's key does."""
    g = settings_group()
    node, back = g.nodes["Key"], g.nodes["Cam Back"]
    exprs = _key_expressions(bias_x, bias_y)
    for j in range(3):
        node.inputs[j].driver_remove("default_value")
        back.inputs[j].driver_remove("default_value")
    if camera is None:
        d = em.key_direction((0.0, 1.0, -0.2), bias_x, bias_y)
        for j in range(3):
            node.inputs[j].default_value = d[j]
            back.inputs[j].default_value = (0.0, -1.0, 0.2)[j]
    else:
        for j in range(3):
            fc = node.inputs[j].driver_add("default_value")
            _camera_vars(fc, camera)
            fc.driver.expression = exprs[j]
            fc = back.inputs[j].driver_add("default_value")
            _camera_vars(fc, camera, ("abc"[j],))
            fc.driver.expression = "abc"[j]
    if sun is not None:
        sun.driver_remove("rotation_euler")
        sun.rotation_mode = "XYZ"
        if camera is None:
            d = Vector(em.key_direction((0.0, 1.0, -0.2), bias_x, bias_y))
            sun.rotation_euler = d.to_track_quat("Z", "Y").to_euler()
        else:
            for axis, expr in ((0, exprs[3]), (2, exprs[4])):
                fc = sun.driver_add("rotation_euler", axis)
                _camera_vars(fc, camera)
                fc.driver.expression = expr
            sun.rotation_euler[1] = 0.0


# --- the user's Talos folder: the texture contract ----------------------------------------------------

_INDEX = {}


def talos_index(folder):
    """{lower-case file stem: path} of the images under the user's Talos folder (the game folder, the
    EndFieldStudio plugin folder or an unpacked texture pack). Cached per folder."""
    folder = bpy.path.abspath(folder) if folder else ""
    if not folder or not os.path.isdir(folder):
        return {}
    if folder in _INDEX:
        return _INDEX[folder]
    out = {}
    for root, _dirs, files in os.walk(folder):
        for f in files:
            stem, ext = os.path.splitext(f)
            if ext.lower() in (".png", ".tga", ".jpg", ".exr"):
                key = stem.lower()
                # prefer the shared renderkit/common copy over a character's own copy
                if key not in out or "common" in root.lower():
                    out[key] = os.path.join(root, f)
    _INDEX[folder] = out
    return out


def _load_image(path, colorspace):
    try:
        img = bpy.data.images.load(path, check_existing=True)
    except RuntimeError:
        return None
    try:
        img.colorspace_settings.name = colorspace
    except TypeError:
        pass
    img.alpha_mode = "CHANNEL_PACKED"
    return img


def _ramp_colorramps(b, points):
    """Two ColorRamps holding a fallback ramp's colour and its alpha."""
    col = b.node("ShaderNodeValToRGB")
    alp = b.node("ShaderNodeValToRGB")
    for node, pick in ((col, lambda p: (*p[1], 1.0)), (alp, lambda p: (p[2], p[2], p[2], 1.0))):
        el = node.color_ramp.elements
        node.color_ramp.interpolation = "LINEAR"
        while len(el) < len(points):
            el.new(0.5)
        for e, p in zip(el, points):
            e.position = p[0]
            e.color = pick(p)
    return col, alp


# --- the node groups ----------------------------------------------------------------------------------

def _head_inputs(g):
    _iface(g, "Head Right", "INPUT", "VECTOR", (-1.0, 0.0, 0.0))
    _iface(g, "Head Up", "INPUT", "VECTOR", (0.0, 0.0, 1.0))
    _iface(g, "Head Forward", "INPUT", "VECTOR", (0.0, -1.0, 0.0))


def _settings_node(b):
    st = b.node("ShaderNodeGroup")
    st.node_tree = settings_group()
    return st.outputs


def coords_group():
    """Where a material's Talos textures are read: the face SDF (mirrored by the key's side of the
    head), the matcap (view-space normal); and the key in the head's horizontal plane."""
    g, new = _fresh_group(COORDS)
    if not new:
        return g
    _head_inputs(g)
    for name in ("SDF UV", "Matcap UV"):
        _iface(g, name, "OUTPUT", "VECTOR")
    for name in ("Light Right", "Light Front"):
        _iface(g, name, "OUTPUT", "VALUE")
    b = _B(g)
    I = b.node("NodeGroupInput").outputs
    O = b.node("NodeGroupOutput").inputs
    S = _settings_node(b)
    key = b.norm(S["Key"])
    lr = b.dot(key, b.norm(I["Head Right"]))
    lf = b.dot(key, b.norm(I["Head Forward"]))
    ln = b.math("SQRT", b.add(b.add(b.mul(lr, lr), b.mul(lf, lf)), 1e-8))
    lr, lf = b.math("DIVIDE", lr, ln), b.math("DIVIDE", lf, ln)
    b.links.new(lr, O["Light Right"])
    b.links.new(lf, O["Light Front"])
    tc = b.node("ShaderNodeTexCoord")
    u, v, _ = b.sep(tc.outputs["UV"])
    left = b.math("LESS_THAN", lr, 0.0)  # read as is when L.right >= 0, mirrored otherwise
    b.links.new(b.comb(b.mad(b.sub(1.0, b.mul(u, 2.0)), left, u), v, 0.0), O["SDF UV"])
    geo = b.node("ShaderNodeNewGeometry")
    vt = b.node("ShaderNodeVectorTransform", vector_type="NORMAL", convert_from="WORLD", convert_to="CAMERA")
    b._set(vt.inputs[0], geo.outputs["Normal"])
    nx, ny, _ = b.sep(b.norm(vt.outputs[0]))
    b.links.new(b.comb(b.mad(nx, 0.5, 0.5), b.mad(ny, 0.5, 0.5), 0.0), O["Matcap UV"])
    return g


def light_group():
    """The shading N.L (the face SDF on faces), the ramp coordinate, the skin edge tint on the albedo
    and the shadow LUT coordinates (CharacterNPR_Skin's first half)."""
    g, new = _fresh_group(LIGHT)
    if not new:
        return g
    _iface(g, "Albedo", "INPUT", "RGBA", (0.8, 0.8, 0.8))
    for name, d in (("Skin", 0.0), ("Use SDF", 0.0), ("SDF R", 0.5), ("SDF G", 0.5), ("Mask R", 0.0), ("Mask G", 0.0),
                    ("Mask B", 0.0), ("Light Front", 0.0), ("Rim Off", 0.0), ("Rim Off Scale", 0.8),
                    ("Face Rim Off Scale", 1.0), ("Ramp Texel", 1.0 / 256.0), ("Outline", 0.0),
                    ("Outline Brightness", 0.3), ("Outline Saturation", 2.0)):
        _iface(g, name, "INPUT", "VALUE", d)
    _iface(g, "Rim Color", "INPUT", "RGBA", (0.675, 0.513, 0.473))
    _head_inputs(g)
    _iface(g, "Albedo", "OUTPUT", "RGBA")
    for name in ("NdotL", "LUT Blend"):
        _iface(g, name, "OUTPUT", "VALUE")
    for name in ("Ramp UV", "LUT UV0", "LUT UV1"):
        _iface(g, name, "OUTPUT", "VECTOR")
    b = _B(g)
    I = b.node("NodeGroupInput").outputs
    O = b.node("NodeGroupOutput").inputs
    S = _settings_node(b)
    geo = b.node("ShaderNodeNewGeometry")
    n = geo.outputs["Normal"]
    key = b.norm(S["Key"])
    # N.L with the range bias (_ShadowOffset x _DisableBackLitFlatten, which Talos sets to 1)
    ndl = b.math("MAXIMUM", b.math("MINIMUM", b.add(b.dot(n, key), S["Shadow Offset"]), 1.0), -1.0)
    # the face SDF: threshold from the key's front component, the map's two distance channels averaged
    half = b.mul(I["Light Front"], 0.5)
    thr = b.math("MAXIMUM", b.math("MINIMUM", b.sub(0.5, half), 0.999), 0.001)
    lo = b.math("MAXIMUM", b.sub(b.mul(thr, 2.0), 1.0), 0.0)
    hi = b.math("MINIMUM", b.mul(thr, 2.0), 1.0)
    sdf = b.mul(b.add(I["SDF R"], I["SDF G"]), 0.5)
    s = b.smooth01(b.math("DIVIDE", b.sub(sdf, lo), b.math("MAXIMUM", b.sub(hi, lo), 1e-6)))
    face = b.sub(b.mul(b.math("ABSOLUTE", b.sub(b.mul(b.mul(half, b.math("CEIL", half)), -1.0), s)), 2.0), 1.0)
    face = b.lerp(face, ndl, I["Mask G"])        # the mask's G keeps the plain N.L
    ndl = b.lerp(ndl, face, I["Use SDF"])
    b.links.new(ndl, O["NdotL"])
    tex = I["Ramp Texel"]
    u = b.math("MINIMUM", b.math("MAXIMUM", b.mad(ndl, 0.5, 0.5), b.mul(tex, 0.5)), b.sub(1.0, b.mul(tex, 0.5)))
    b.links.new(b.comb(u, 0.5, 0.0), O["Ramp UV"])
    # skin edge tint: toward _SDFRimColor at grazing angles
    nv = b.sat(b.dot(n, geo.outputs["Incoming"]))
    f0 = b.sub(1.0, b.mad(nv, 0.85, 0.15))
    plain = b.sat(b.mul(f0, I["Rim Off Scale"]))
    cb = b.norm(S["Cam Back"])
    vr = b.dot(cb, b.norm(I["Head Right"]))
    vf = b.dot(cb, b.norm(I["Head Forward"]))
    vf = b.math("DIVIDE", vf, b.math("SQRT", b.add(b.add(b.mul(vr, vr), b.mul(vf, vf)), 1e-10)))
    t = b.sat(b.add(vf, 0.5))
    t = b.mad(I["Mask G"], b.sub(1.0, t), t)
    scale = b.lerp(I["Face Rim Off Scale"], I["Rim Off Scale"], I["Mask B"])
    faced = b.sat(b.mul(b.mul(b.mul(t, I["Mask R"]), f0), scale))
    f = b.mul(b.lerp(plain, faced, I["Use SDF"]), b.mul(I["Rim Off"], I["Skin"]))
    albedo = b.vmul(I["Albedo"], b.vlerp((1.0, 1.0, 1.0), I["Rim Color"], f))
    # outline pass colour: brightness then saturation around the luminance
    oc = b.vscale(albedo, I["Outline Brightness"])
    ol = b.lum(oc)
    oc = b.vadd(b.splat(ol), b.vscale(b.vsub(oc, b.splat(ol)), I["Outline Saturation"]))
    albedo = b.vlerp(albedo, oc, I["Outline"])
    b.links.new(albedo, O["Albedo"])
    # the shadow LUT's coordinates (32 slices along u, blue picks the slice)
    e = b.vsrgb_encode(albedo)
    r, gg, bb = b.sep(e)
    r, gg, bb = b.sat(r), b.sat(gg), b.sat(bb)
    sl = b.math("FLOOR", b.mul(bb, 31.0))
    u0 = b.add(b.mul(sl, 0.03125), b.mad(r, 0.0302734375, 0.00048828125))
    v = b.mad(gg, 0.96875, 0.015625)
    b.links.new(b.comb(u0, v, 0.0), O["LUT UV0"])
    b.links.new(b.comb(b.add(u0, 0.03125), v, 0.0), O["LUT UV1"])
    b.links.new(b.sub(b.mul(bb, 31.0), sl), O["LUT Blend"])
    return g


def _key_half(b, S, key, view):
    """The shaders' view-biased half vector of the key: 2 (camera back across, key's height) + L + 3 V."""
    cb = b.norm(S["Cam Back"])
    cbx, cby, _ = b.sep(cb)
    _, _, kz = b.sep(key)
    hv = b.vadd(b.vadd(b.vscale(b.norm(b.comb(cbx, cby, kz)), 2.0), key), b.vscale(view, 3.0))
    return b.norm(hv)


def spec_uv_group():
    """Where the specular ramp is read (CharacterNPR's _SpecRampMap with _SpecRampIridescentMode 0):
    u = saturate(a^2 D) (the GGX lobe over its peak), v = saturate(roughness x (1 - metallic)), both kept
    half a texel inside the map."""
    g, new = _fresh_group(SPEC_UV)
    if not new:
        return g
    for name, d in (("Smoothness", 0.5), ("Metallic", 0.0), ("Texel U", 1.0 / 256.0), ("Texel V", 1.0 / 16.0)):
        _iface(g, name, "INPUT", "VALUE", d)
    _iface(g, "UV", "OUTPUT", "VECTOR")
    b = _B(g)
    I = b.node("NodeGroupInput").outputs
    O = b.node("NodeGroupOutput").inputs
    S = _settings_node(b)
    geo = b.node("ShaderNodeNewGeometry")
    n, view = geo.outputs["Normal"], geo.outputs["Incoming"]
    key = b.norm(S["Key"])
    hv = _key_half(b, S, key, view)
    rough = b.sub(1.0, I["Smoothness"])
    a = b.math("MAXIMUM", b.mul(rough, rough), 0.0078125)
    a2 = b.mul(a, a)
    nh = b.sat(b.dot(n, hv))
    den = b.mad(b.mul(nh, nh), b.sub(a2, 1.0), 1.0)
    u = b.sat(b.math("DIVIDE", b.mul(a2, a2), b.math("MAXIMUM", b.mul(den, den), 1e-7)))
    v = b.sat(b.mul(rough, b.sub(1.0, I["Metallic"])))
    hu, hvv = b.mul(I["Texel U"], 0.5), b.mul(I["Texel V"], 0.5)
    u = b.math("MINIMUM", b.math("MAXIMUM", u, hu), b.sub(1.0, hu))
    v = b.math("MINIMUM", b.math("MAXIMUM", v, hvv), b.sub(1.0, hvv))
    b.links.new(b.comb(u, v, 0.0), O["UV"])
    return g


def _hair_bands(b, n, view, key, I):
    """Band 1 (saturate(_Specular x sin^200)), band 2 (sin^floor(200 (1 - range2))) and the edge fade of
    the hair shader, on the tangent the head's up axis gives; and band 1's T.H."""
    up = b.norm(I["Head Up"])
    t = b.norm(b.vsub(up, b.vscale(n, b.dot(n, up))))
    hh = b.norm(b.vadd(key, view))
    out = []
    for val, expo in ((I["Band Value"], 200.0), (I["Band Value 2"], None)):
        tt = b.norm(b.vadd(t, b.vscale(n, b.sub(b.mul(val, 2.0), 1.0))))
        th = b.dot(tt, hh)
        sinth = b.math("MAXIMUM", b.math("SQRT", b.math("MAXIMUM", b.sub(1.0, b.mul(th, th)), 0.0)), 1e-4)
        if expo is None:
            expo = b.math("FLOOR", b.mul(b.math("MAXIMUM", b.sub(1.0, I["Band Range 2"]), 0.0), 200.0))
        out.append((b.math("POWER", sinth, expo), th))
    band = b.sat(b.mul(I["Specular"], out[0][0]))
    hr = b.norm(I["Head Right"])
    hf = b.norm(I["Head Forward"])
    nh = b.norm(b.comb(b.dot(n, hr), b.dot(n, hf), 1e-5))
    vh = b.norm(b.comb(b.dot(view, hr), b.dot(view, hf), 1e-5))
    edge = b.math("POWER", b.sat(b.dot(nh, vh)), I["Band Edge Fade"])
    return band, out[1][0], edge, out[0][1]


def hair_uv_group():
    """Where the hair shader reads its specular ramp: u = band 1, v = (T.H > 0) x min(edge fade^2, 1)."""
    g, new = _fresh_group(HAIR_UV)
    if not new:
        return g
    for name, d in (("Specular", 1.0), ("Band Value", 0.49), ("Band Value 2", 0.22), ("Band Range 2", 0.7),
                    ("Band Edge Fade", 2.4), ("Texel U", 1.0 / 256.0), ("Texel V", 1.0 / 256.0)):
        _iface(g, name, "INPUT", "VALUE", d)
    _head_inputs(g)
    _iface(g, "UV", "OUTPUT", "VECTOR")
    b = _B(g)
    I = b.node("NodeGroupInput").outputs
    O = b.node("NodeGroupOutput").inputs
    S = _settings_node(b)
    geo = b.node("ShaderNodeNewGeometry")
    key = b.norm(S["Key"])
    band, _band2, edge, th = _hair_bands(b, geo.outputs["Normal"], geo.outputs["Incoming"], key, I)
    v = b.mul(b.math("GREATER_THAN", th, 0.0), b.math("MINIMUM", b.mul(edge, edge), 1.0))
    hu, hvv = b.mul(I["Texel U"], 0.5), b.mul(I["Texel V"], 0.5)
    u = b.math("MINIMUM", b.math("MAXIMUM", band, hu), b.sub(1.0, hu))
    v = b.math("MINIMUM", b.math("MAXIMUM", v, hvv), b.sub(1.0, hvv))
    b.links.new(b.comb(u, v, 0.0), O["UV"])
    return g


def _ggx(b, n_dot_h, n_dot_v, a):
    """D x V of the shaders' GGX: a = roughness^2, clamp(D * 0.5 / (2 N.V + a) - 6.1e-5, 0, 20)."""
    a2 = b.mul(a, a)
    nh = b.sat(n_dot_h)
    den = b.mad(b.mul(nh, nh), b.sub(a2, 1.0), 1.0)
    d = b.math("DIVIDE", a2, b.math("MAXIMUM", b.mul(den, den), 1e-7))
    vis = b.math("DIVIDE", 0.5, b.add(b.mad(b.sat(n_dot_v), 2.0, a), 1e-4))
    return b.math("MINIMUM", b.math("MAXIMUM", b.sub(b.mul(d, vis), 6.1e-5), 0.0), 20.0)


def shade_group():
    """The Endfield colour of one material before the grade (see endfield_math.shade)."""
    g, new = _fresh_group(SHADE)
    if not new:
        return g
    _iface(g, "Albedo", "INPUT", "RGBA", (0.8, 0.8, 0.8))
    _iface(g, "Ramp RGB", "INPUT", "RGBA", (1.0, 1.0, 1.0))
    _iface(g, "Shadow LUT", "INPUT", "RGBA", (0.5, 0.5, 0.5))
    _iface(g, "Matcap", "INPUT", "RGBA", (0.0, 0.0, 0.0))
    _iface(g, "Spec Ramp RGB", "INPUT", "RGBA", (1.0, 1.0, 1.0))
    _iface(g, "Hair Ramp RGB", "INPUT", "RGBA", (1.0, 1.0, 1.0))
    for name, d in (("NdotL", 0.0), ("Use Spec Ramp", 0.0), ("Use Hair Ramp", 0.0), ("Ramp A", 1.0), ("Use Ramp", 0.0), ("Use Shadow LUT", 0.0), ("Skin", 0.0),
                    ("Shadow Brightness", 0.55), ("Shadow Saturation", 1.0), ("Metallic", 0.0), ("Specular", 1.0),
                    ("Smoothness", 0.5), ("Hair Band", 0.0), ("Band Value", 0.49), ("Band Intensity", 1.7),
                    ("Band Edge Fade", 2.4), ("Band Value 2", 0.22), ("Band Range 2", 0.7), ("Matcap Alpha", 0.0),
                    ("Use Matcap", 0.0), ("Matcap Strength", 1.0)):
        _iface(g, name, "INPUT", "VALUE", d)
    _iface(g, "Band Color 2", "INPUT", "RGBA", (0.26, 0.26, 0.26))
    _head_inputs(g)
    _iface(g, "Color", "OUTPUT", "RGBA")
    b = _B(g)
    I = b.node("NodeGroupInput").outputs
    O = b.node("NodeGroupOutput").inputs
    S = _settings_node(b)
    geo = b.node("ShaderNodeNewGeometry")
    n, view, pos = geo.outputs["Normal"], geo.outputs["Incoming"], geo.outputs["Position"]
    key = b.norm(S["Key"])
    ndl = I["NdotL"]
    albedo = I["Albedo"]
    one = (1.0, 1.0, 1.0)
    # the ramp, or the smoothstep the shaders use without one
    no_ramp = b.smooth01(b.mul(b.sub(ndl, 0.25), 4.0 / 3.0))
    ra = b.lerp(no_ramp, I["Ramp A"], I["Use Ramp"])
    rgb = b.vlerp(one, I["Ramp RGB"], I["Use Ramp"])
    chroma = b.sub(b.vmax3(rgb), b.vmin3(rgb))
    lit = ra
    w = b.mul(b.sub(1.0, I["Metallic"]), 0.96)
    # the shadow albedo: the LUT, or brightness then saturation around the luminance
    ab = b.vscale(albedo, I["Shadow Brightness"])
    la = b.lum(ab)
    sa = b.vadd(b.splat(la), b.vscale(b.vsub(ab, b.splat(la)), I["Shadow Saturation"]))
    sa = b.vlerp(sa, I["Shadow LUT"], I["Use Shadow LUT"])
    ad = b.vscale(albedo, w)
    shadow = b.vscale(sa, b.mul(w, S["Shadow Intensity"]))
    base = b.vlerp(shadow, ad, lit)
    tinted = b.vmul(base, b.vadd(b.vscale(rgb, chroma), b.splat(b.sub(1.0, chroma))))
    k = b.math("MINIMUM", b.math("MAXIMUM", b.math("DIVIDE", b.lum(base), b.math("MAXIMUM", b.lum(tinted), 0.001)), 0.0), 1.5)
    col = b.vscale(tinted, k)
    # the light: the key (skin: the skin light colour), grey in shadow, plus the flat ambient through the fill
    keyc = b.vscale(b.vlerp(one, S["Skin Main"], I["Skin"]), S["Key Radiance"])
    lk = b.lum(keyc)
    key_d = b.vlerp(b.splat(lk), keyc, lit)
    amb = b.vlerp(S["Cloth Ambient"], S["Skin Ambient"], I["Skin"])
    obj = b.node("ShaderNodeObjectInfo")
    rx, ry, _ = b.sep(b.vsub(pos, obj.outputs["Location"]))
    radial = b.norm(b.comb(rx, ry, 1e-4))
    fill = b.mad(b.sat(b.add(b.dot(radial, S["Fill Dir"]), S["Fill Offset"])), S["Fill Scale"], S["Fill Bias"])
    a1 = b.vscale(b.vlerp(amb, one, b.mul(lit, S["Flat Ambient"])), fill)
    ai = b.math("MINIMUM", b.math("MAXIMUM", S["Ambient Intensity"], 0.0), 1.5)
    light = b.vscale(b.vadd(b.vscale(a1, ai), key_d), S["Direct Mul"])
    out = b.vmul(col, light)
    sl = b.mul(b.mad(lit, 0.5, 0.5), b.lerp(S["Shadow Intensity"], 1.0, lit))
    spec_light = b.vscale(light, sl)
    # GGX from the key with the shaders' view-biased half vector: 2 (camera back across, key's height) + L + 3 V
    hv = _key_half(b, S, key, view)
    a = b.math("MAXIMUM", b.math("POWER", b.sub(1.0, I["Smoothness"]), 2.0), 0.0078125)
    nv = b.dot(n, view)
    spec = _ggx(b, b.dot(n, hv), nv, a)
    f0 = b.vlerp(b.splat(b.mul(I["Specular"], 0.04)), albedo, I["Metallic"])
    # the specular ramp (_SpecRampMap) tints the key's specular colour: f0 x ramp(D / D_max, roughness x (1 - metallic))
    f0k = b.vmul(f0, b.vlerp((1.0, 1.0, 1.0), I["Spec Ramp RGB"], I["Use Spec Ramp"]))
    out = b.vadd(out, b.vscale(b.vmul(f0k, spec_light), b.mul(spec, S["Spec Mul"])))
    # hair: the strand band (Kajiya-Kay on the head's up axis, two bands, faded at the edges); the hair
    # shader colours band 1 with its specular ramp and lets it cover band 2 by the ramped band's peak
    band, band2, edge, _th = _hair_bands(b, n, view, key, I)
    core = b.mul(band, edge)
    rampc = b.vlerp((1.0, 1.0, 1.0), I["Hair Ramp RGB"], I["Use Hair Ramp"])
    b1 = b.mul(b.mul(core, b.mul(I["Specular"], 0.04)), b.mul(I["Band Intensity"], 5.0))
    b2 = b.vscale(I["Band Color 2"], b.mul(b.mul(band2, edge), I["Smoothness"]))
    cover = b.sat(b.vmax3(b.vscale(rampc, core)))
    hair = b.vadd(b.vscale(b2, b.sub(1.0, cover)), b.vscale(rampc, b1))
    out = b.vadd(out, b.vscale(b.vmul(hair, spec_light), b.mul(I["Hair Band"], S["Spec Mul"])))
    # eyes: the matcap (its RGB plus its alpha), lit like the specular
    mc = b.vadd(I["Matcap"], b.splat(I["Matcap Alpha"]))
    out = b.vadd(out, b.vscale(b.vmul(mc, spec_light), b.mul(I["Use Matcap"], I["Matcap Strength"])))
    # bright colours a little more saturated
    lo_ = b.lum(out)
    sb = b.math("MINIMUM", b.math("MAXIMUM", b.sub(lo_, 0.5), 0.0), 0.5)
    out = b.vadd(b.splat(lo_), b.vscale(b.vsub(out, b.splat(lo_)), b.mad(sb, sb, 1.0)))
    # the character page lights, in Talos's order (a fog light pulls what came before toward its colour)
    out = _page_lights(b, S, out, albedo, ad, sa, n, view, pos, f0, a, I["Metallic"], I["Smoothness"])
    b.links.new(out, O["Color"])
    return g


def _page_lights(b, S, acc, albedo, ad, sa, n, view, pos, f0, a, metal, smooth):
    on = S["Page On"]
    nv = b.dot(n, view)
    edge = b.sub(1.0, b.math("ABSOLUTE", nv))
    cb = b.norm(S["Cam Back"])
    rough = b.sub(1.0, smooth)
    for i in range(MAX_PAGE):
        A, B, D = b.sep(S[f"PL{i} A"]), b.sep(S[f"PL{i} B"]), b.sep(S[f"PL{i} D"])
        inv_r, falloff, typ = A
        spot, outer, inv_cone = B
        dx, dy, dw = D
        colour = S[f"PL{i} Color"]
        lp = b.vsub(S[f"PL{i} Pos"], pos)
        d2 = b.math("MAXIMUM", b.dot(lp, lp), 1e-6)
        ld = b.vscale(lp, b.math("INVERSE_SQRT", d2))
        is4 = b.mul(b.math("GREATER_THAN", typ, 3.5), b.math("LESS_THAN", typ, 4.5))
        expo = b.lerp(falloff, b.math("MAXIMUM", b.mul(dy, 2.0), 0.1), is4)
        q = b.mul(d2, b.mul(inv_r, inv_r))
        att_s = b.mul(b.math("DIVIDE", 1.0, b.add(d2, 1.0)), b.math("POWER", b.math("MAXIMUM", b.sub(1.0, b.mul(q, q)), 0.0), 2.0))
        att_e = b.math("POWER", b.math("MAXIMUM", b.sub(1.0, b.sat(q)), 1e-12), expo)
        att = b.lerp(att_e, att_s, b.math("LESS_THAN", expo, 0.0))
        cone = b.sat(b.mul(b.sub(b.dot(ld, b.vscale(b.norm(S[f"PL{i} Dir"]), -1.0)), outer), inv_cone))
        att = b.mul(att, b.mad(spot, b.sub(b.mul(cone, cone), 1.0), 1.0))
        att = b.mul(att, on)
        nl = b.dot(n, ld)
        nls = b.sat(nl)
        is0 = b.math("LESS_THAN", typ, 0.5)
        is3 = b.mul(b.math("GREATER_THAN", typ, 2.5), b.math("LESS_THAN", typ, 3.5))
        is1 = b.mul(b.math("GREATER_THAN", typ, 0.5), b.math("LESS_THAN", typ, 1.5))
        is2 = b.mul(b.math("GREATER_THAN", typ, 1.5), b.math("LESS_THAN", typ, 2.5))
        # type 4, fog: pull the colour so far toward the light's colour
        tw = b.sat(b.mul(b.mul(att, dx), b.mad(b.smooth01(b.add(nl, 0.5)), dw, b.sub(1.0, dw))))
        acc = b.vlerp(acc, colour, b.mul(tw, is4))
        # type 0, toon point: wrapped, its peak softened by Data.y, on the diffuse albedo
        peak = b.math("MAXIMUM", b.mul(b.vmax3(b.vscale(colour, att)), 0.75), 1.0)
        k0 = b.mad(b.math("DIVIDE", 1.0, peak), dy, b.sub(1.0, dy))
        wrap0 = b.mad(b.sat(b.add(nl, 0.5)), b.mad(dx, -0.5, 1.0), b.mul(dx, 0.5))
        s0 = b.mul(b.mul(k0, wrap0), is0)
        c0 = b.vscale(b.vmul(colour, ad), b.mul(att, s0))
        # type 1, toon: shadow albedo x Data.y to the albedo across N.L + Data.x
        n1 = b.sat(b.add(nl, dx))
        c1 = b.vscale(b.vmul(colour, b.vlerp(b.vscale(sa, dy), albedo, n1)), b.mul(att, is1))
        # type 3, rim: silhouette x the light's side on screen, on a grey-mixed albedo
        wr = b.smooth01(b.math("DIVIDE", b.sub(edge, b.mad(dx, -0.6, 0.8)), b.math("MAXIMUM", b.mad(dx, 0.2, 0.1), 1e-4)))
        wr = b.mul(wr, b.sat(b.add(nl, 1.0)))
        lperp = b.norm(b.vsub(ld, b.vscale(cb, b.dot(ld, cb))))
        m3 = b.sat(b.dot(n, lperp))
        base3 = b.vadd((0.5, 0.5, 0.5), b.vscale(b.vsub(ad, (0.5, 0.5, 0.5)), dy))
        c3 = b.vscale(b.vmul(colour, base3), b.mul(b.mul(att, wr), b.mul(m3, is3)))
        # specular of types 0, 1, 2 (type 2 is specular only, gated to smooth surfaces)
        gate = b.smooth01(b.mul(b.sub(rough, b.add(dx, 0.05)), -10.0))
        mask2 = b.mul(gate, b.lerp(1.0, metal, dw))
        smask = b.add(b.add(b.mul(b.mul(is0, s0), nls), b.mul(is1, n1)), b.mul(is2, b.mul(mask2, nls)))
        a_i = b.lerp(a, 0.01, b.mul(dy, is2))
        h = b.norm(b.vadd(ld, view))
        spec = _ggx(b, b.dot(n, h), nv, a_i)
        spec = b.mul(b.mul(spec, smask), b.mul(att, S[f"PL{i} Spec"]))
        cs = b.vscale(b.vmul(f0, colour), spec)
        acc = b.vadd(acc, b.vadd(b.vadd(c0, c1), b.vadd(c3, cs)))
    return acc


def grade_group(lut_path=""):
    """Talos's grade, inside the material as Talos does it: LogC of (colour x exposure) through the
    1024 x 32 grade LUT, or the measured grey curve without one; then the layer strength."""
    cur = bpy.data.node_groups.get(GRADE_GROUP)
    stale = cur is not None and cur.get("lut", "") != (lut_path or "")
    g, new = _fresh_group(GRADE_GROUP, force=stale)
    if not new:
        return g
    g["lut"] = lut_path or ""
    _iface(g, "Color", "INPUT", "RGBA", (0.5, 0.5, 0.5))
    _iface(g, "Original", "INPUT", "RGBA", (0.5, 0.5, 0.5))
    _iface(g, "Color", "OUTPUT", "RGBA")
    b = _B(g)
    I = b.node("NodeGroupInput").outputs
    O = b.node("NodeGroupOutput").inputs
    S = _settings_node(b)
    c = b.vscale(I["Color"], S["Grade Exposure"])
    img = _load_image(lut_path, "sRGB") if lut_path else None
    if img is not None:
        x, y, z = b.sep(c)
        logc = [b.sat(b.mad(b.math("LOGARITHM", b.math("MAXIMUM", b.mad(ch, 5.555556, 0.047996), 1e-10), 2.0),
                            0.0734998, 0.386036)) for ch in (x, y, z)]
        r, gg, bb = logc
        sl = b.math("FLOOR", b.mul(bb, 31.0))
        u0 = b.add(b.mul(sl, 0.03125), b.mad(r, 0.0302734375, 0.00048828125))
        v = b.mad(gg, 0.96875, 0.015625)
        cols = []
        for uu in (u0, b.add(u0, 0.03125)):
            t = b.node("ShaderNodeTexImage", image=img, interpolation="Linear", extension="EXTEND")
            b._set(t.inputs["Vector"], b.comb(uu, v, 0.0))
            cols.append(t.outputs["Color"])
        graded = b.vlerp(cols[0], cols[1], b.sub(b.mul(bb, 31.0), sl))
    else:
        chans = []
        for ch in b.sep(c):
            acc = b.mul(ch, 0.0)
            xc = b.math("MAXIMUM", ch, 0.0)
            for i in range(len(GRADE_IN) - 1):
                x0, x1, y0, y1 = GRADE_IN[i], GRADE_IN[i + 1], GRADE_OUT[i], GRADE_OUT[i + 1]
                acc = b.add(acc, b.mul(b.sub(b.math("MINIMUM", b.math("MAXIMUM", xc, x0), x1), x0), (y1 - y0) / (x1 - x0)))
            chans.append(acc)
        graded = b.comb(*chans)
    out = b.vlerp(I["Color"], graded, S["Grade On"])
    out = b.vlerp(I["Original"], out, S["Layer Strength"])
    b.links.new(out, O["Color"])
    return g


# --- material discovery and classification -----------------------------------------------------------

def _kkbp_templates():
    try:
        from . import kkbp_link
        pkg = kkbp_link.api().__name__.rpartition(".")[0]
    except Exception:
        return None
    return sys.modules.get(pkg + ".templates")


def _bundle_materials(objects):
    """Game values of the bundle's materials (shader, blend mode, floats) by material Id, read with
    KKBP's own reader from the bundle path KKBP left on the character's parts. Empty when unavailable."""
    out = {}
    try:
        from . import kkbp_link
        pkg = kkbp_link.api().__name__.rpartition(".")[0]
        reader = sys.modules.get(pkg + ".bundle")
        open_bundle = getattr(reader, "open_bundle", None)
    except Exception:
        open_bundle = None
    if open_bundle is None:
        return out
    paths = {o.get("kkbp_bundle") for o in objects if o.get("kkbp_bundle")}
    for p in paths:
        try:
            b = open_bundle(p)
            for m in b.materials:
                out[m.id] = m
        except Exception:
            continue
    return out


def characters(scene):
    """{character key: [objects]} for every KKBP character in the scene."""
    out = {}
    for o in scene.objects:
        k = o.get(KEY)
        if k is not None:
            out.setdefault(k, []).append(o)
    return out


def _shader_node(mat):
    if mat is None or not mat.use_nodes:
        return None
    n = mat.node_tree.nodes.get("shader")
    if n is None or n.type != "GROUP":
        return None
    if n.inputs.get("Light") is None or n.inputs.get("Dark") is None:
        return None
    return n


def info_of(mat, bundle_mats) -> cls.MaterialInfo:
    bm = bundle_mats.get(mat.get("kkbp_id"))
    return cls.MaterialInfo(
        name=mat.name, game_name=getattr(bm, "name", "") or "", role=mat.get("kkbp_role"),
        template=mat.get("kkbp_template"), blend_mode=getattr(bm, "blend_mode", None),
        shader=getattr(bm, "shader", "") or "", floats=dict(getattr(bm, "floats", {}) or {}))


def kind_of(mat, bundle_mats):
    """(kind, reason, through_bangs) for a material, with the user's override when set."""
    c = cls.classify(info_of(mat, bundle_mats))
    props = getattr(mat, "kk2b_endfield", None)
    over = getattr(props, "kind", "AUTO") if props is not None else "AUTO"
    if over != "AUTO" and c.drivable:
        return over.lower(), "set by the user", c.through_bangs
    if c.drivable and _shader_node(mat) is None:
        return "skip", "no Light/Dark shader group", False
    return c.kind, c.reason, c.through_bangs



# --- wiring one material ------------------------------------------------------------------------

def _source(links, sock):
    lk = next((l for l in links if l.to_socket == sock), None)
    return lk.from_socket if lk is not None else None


def _texture_settings(mat, kind, scene):
    """The override texture paths for a material: its own, else its kind's (UI), else ''."""
    own = getattr(mat, "kk2b_endfield", None)
    st = getattr(scene, "kk2b_endfield", None)
    by_kind = None
    if st is not None:
        by_kind = next((t for t in st.class_textures if t.kind == kind.upper()), None)
    out = {}
    for field in ("ramp_path", "sdf_path", "facemask_path", "lut_path", "matcap_path", "spec_ramp_path"):
        v = getattr(own, field, "") if own is not None else ""
        if not v and by_kind is not None:
            v = getattr(by_kind, field, "")
        out[field] = bpy.path.abspath(v) if v else ""
    return out


def _talos_textures(prof, index):
    """Paths of the profile's textures in the user's Talos folder (texture contract), by role."""
    t = prof.get("textures", {})
    pick = lambda prop, *alts: next((index[n.lower()] for n in ([t[prop]] if prop in t else []) + list(alts)
                                     if n and n.lower() in index), "")
    return {
        "ramp_path": pick("_DiffRampMap") if prof.get("_UseDiffRampMap", 0) >= 0.5 else "",
        "lut_path": pick("_ShadowLutTex") if prof.get("_UseShadowLutTex", 0) >= 0.5 else "",
        "sdf_path": pick("_SDFLightmap", "T_actor_common_female_face_01_SDF") if prof.get("_UseSDFLightmap", 0) >= 0.5 else "",
        "facemask_path": pick("_SDFMask", "T_actor_common_female_face_01_cm_M") if prof.get("_UseSDFLightmap", 0) >= 0.5 else "",
        "matcap_path": pick("_MatcapTex", "T_actor_common_matcap_08_D") if prof.get("_UseMatcap", 0) >= 0.5 else "",
        "spec_ramp_path": pick("_SpecRampMap") if prof.get("_UseSpecRampMap", 0) >= 0.5 else "",
    }


def _img_node(tree, name, img, x, y, interp="Linear", ext="EXTEND"):
    t = tree.nodes.new("ShaderNodeTexImage")
    t.name = t.label = PREFIX + name
    t.image, t.interpolation, t.extension = img, interp, ext
    t.location = (x, y)
    return t


def _group_node(tree, group, name, x, y):
    n = tree.nodes.new("ShaderNodeGroup")
    n.node_tree = group
    n.name = n.label = PREFIX + name
    n.location = (x, y)
    return n


def wire_material(mat, kind, scene, keep=None, head=None, log=log_default, talos=None):
    """Adds the Endfield groups to `mat` and feeds their colour to KKBP's Light and Dark inputs. Returns
    the Shade node. `keep`: input values to restore (the user's overrides from before a re-apply);
    `talos`: the Talos folder index (talos_index)."""
    tree = mat.node_tree
    nodes, links = tree.nodes, tree.links
    sh = _shader_node(mat)
    light_src = _source(links, sh.inputs["Light"])
    dark_src = _source(links, sh.inputs["Dark"])
    x0, y0 = sh.location.x - 1500, sh.location.y + 300
    prof = em.profile(kind)
    outline = mat.get(OUTLINE) is not None
    skin = prof["class"] in ("body", "face")
    # textures: the material's own, its kind's, else the Talos folder's (the texture contract)
    tex = _texture_settings(mat, kind, scene)
    tal = _talos_textures(prof, talos or {})
    for k, v in tal.items():
        if not tex.get(k):
            tex[k] = v
    coords = _group_node(tree, coords_group(), "Coords", x0, y0)
    lightn = _group_node(tree, light_group(), "Light", x0 + 500, y0)
    shade = _group_node(tree, shade_group(), "Shade", x0 + 1000, y0)
    grade = _group_node(tree, grade_group(scene.get("kk2b_endfield_grade_lut", "")), "Grade", x0 + 1250, y0)
    # the KKBP colour (Dark kept on an unused socket so removal can relink it)
    keep_dark = nodes.new("NodeReroute")
    keep_dark.name = keep_dark.label = PREFIX + "Dark"
    keep_dark.location = (x0, y0 + 200)
    for target in (lightn.inputs["Albedo"], grade.inputs["Original"]):
        if light_src is not None:
            links.new(light_src, target)
        else:
            target.default_value = sh.inputs["Light"].default_value
    if dark_src is not None:
        links.new(dark_src, keep_dark.inputs[0])
    else:
        keep_dark["dark"] = tuple(sh.inputs["Dark"].default_value)
    # head axes (driven from the character's head empty)
    if head is not None:
        for name, col in (("Head Right", 0), ("Head Forward", 1), ("Head Up", 2)):
            c = nodes.new("ShaderNodeCombineXYZ")
            c.name = c.label = PREFIX + name
            c.location = (x0 - 300, y0 - 140 * col)
            for j in range(3):
                fc = c.inputs[j].driver_add("default_value")
                fc.driver.type = "AVERAGE"
                var = fc.driver.variables.new()
                var.type = "SINGLE_PROP"
                var.targets[0].id_type = "OBJECT"
                var.targets[0].id = head
                var.targets[0].data_path = f"matrix_world[{col}][{j}]"  # column first (RNA)
            for grp in (coords, lightn, shade):
                links.new(c.outputs[0], grp.inputs[name])
    # the Light group's values
    L = lightn.inputs
    L["Skin"].default_value = 1.0 if skin else 0.0
    L["Rim Off"].default_value = float(prof.get("_SkinRimOff", 0.0)) if skin else 0.0
    L["Rim Off Scale"].default_value = float(prof.get("_SkinRimOffScale", 0.8))
    L["Face Rim Off Scale"].default_value = float(prof.get("_FaceRimOffScale", 1.0))
    L["Rim Color"].default_value = (*prof.get("_SDFRimColor", (1, 1, 1, 1))[:3], 1.0)
    L["Outline"].default_value = 1.0 if outline else 0.0
    links.new(coords.outputs["Light Front"], L["Light Front"])
    b = _B(tree)
    if tex["sdf_path"]:
        img = _load_image(tex["sdf_path"], "Non-Color")
        if img is not None:
            t = _img_node(tree, "SDF", img, x0 + 250, y0 - 100)
            links.new(coords.outputs["SDF UV"], t.inputs["Vector"])
            sep = nodes.new("ShaderNodeSeparateColor")
            sep.name = PREFIX + "SDF Channels"
            links.new(t.outputs["Color"], sep.inputs[0])
            links.new(sep.outputs[0], L["SDF R"])
            links.new(sep.outputs[1], L["SDF G"])
            L["Use SDF"].default_value = 1.0
        else:
            log(f"{mat.name}: couldn't read the face SDF {tex['sdf_path']}")
    if tex["facemask_path"] and L["Use SDF"].default_value > 0.5:
        img = _load_image(tex["facemask_path"], "Non-Color")
        if img is not None:
            t = _img_node(tree, "Face Mask", img, x0 + 250, y0 - 400)
            sep = nodes.new("ShaderNodeSeparateColor")
            sep.name = PREFIX + "Face Mask Channels"
            links.new(t.outputs["Color"], sep.inputs[0])
            for i, nm in enumerate(("Mask R", "Mask G", "Mask B")):
                links.new(sep.outputs[i], L[nm])
    # the ramp: the Talos texture, else the fallback control points of its family
    Sh = shade.inputs
    use_ramp = prof.get("_UseDiffRampMap", 0.0) >= 0.5
    if use_ramp and tex["ramp_path"]:
        img = _load_image(tex["ramp_path"], "Non-Color")
        if img is not None:
            L["Ramp Texel"].default_value = 1.0 / max(img.size[0], 1)
            t = _img_node(tree, "Ramp", img, x0 + 750, y0 - 100)
            links.new(lightn.outputs["Ramp UV"], t.inputs["Vector"])
            links.new(t.outputs["Color"], Sh["Ramp RGB"])
            links.new(t.outputs["Alpha"], Sh["Ramp A"])
        else:
            use_ramp = False
    elif use_ramp:
        pts = em.fallback_ramp(em.RAMP_OF_CLASS[prof["class"]])
        if pts:
            col, alp = _ramp_colorramps(b, pts)
            for n_ in (col, alp):
                n_.name = PREFIX + n_.name
            u = b.sep(lightn.outputs["Ramp UV"])[0]
            links.new(u, col.inputs[0])
            links.new(u, alp.inputs[0])
            links.new(col.outputs[0], Sh["Ramp RGB"])
            links.new(alp.outputs[0], Sh["Ramp A"])
        else:
            use_ramp = False
    Sh["Use Ramp"].default_value = 1.0 if use_ramp else 0.0
    # the shadow LUT (skin): two reads of the 32-slice strip
    if prof.get("_UseShadowLutTex", 0.0) >= 0.5 and tex["lut_path"]:
        img = _load_image(tex["lut_path"], "sRGB")
        if img is not None:
            t0 = _img_node(tree, "Shadow LUT 0", img, x0 + 750, y0 - 400)
            t1 = _img_node(tree, "Shadow LUT 1", img, x0 + 750, y0 - 650)
            links.new(lightn.outputs["LUT UV0"], t0.inputs["Vector"])
            links.new(lightn.outputs["LUT UV1"], t1.inputs["Vector"])
            mix = b.vlerp(t0.outputs["Color"], t1.outputs["Color"], lightn.outputs["LUT Blend"])
            links.new(mix, Sh["Shadow LUT"])
            Sh["Use Shadow LUT"].default_value = 1.0
    # the eye matcap
    if prof.get("_UseMatcap", 0.0) >= 0.5 and tex["matcap_path"]:
        img = _load_image(tex["matcap_path"], "sRGB")
        if img is not None:
            t = _img_node(tree, "Matcap", img, x0 + 750, y0 - 900)
            links.new(coords.outputs["Matcap UV"], t.inputs["Vector"])
            links.new(t.outputs["Color"], Sh["Matcap"])
            links.new(t.outputs["Alpha"], Sh["Matcap Alpha"])
            Sh["Use Matcap"].default_value = 1.0
            Sh["Matcap Strength"].default_value = float(prof.get("_MatcapStrength", 1.0))
    # the Shade group's values (the profile)
    links.new(lightn.outputs["Albedo"], Sh["Albedo"])
    links.new(lightn.outputs["NdotL"], Sh["NdotL"])
    Sh["Skin"].default_value = 1.0 if skin else 0.0
    for sock, prop, d in (("Shadow Brightness", "_ShadowColorBrightness", 0.55), ("Shadow Saturation", "_ShadowColorSaturation", 1.0),
                          ("Metallic", "_Metallic", 0.0), ("Specular", "_Specular", 1.0), ("Smoothness", "_Smoothness", 0.5)):
        Sh[sock].default_value = float(prof.get(prop, d))
    if prof["class"] == "hair":
        Sh["Hair Band"].default_value = 1.0
        for sock, prop in (("Band Value", "_AnisotropyValue"), ("Band Intensity", "_AnisotropyIntensity"),
                           ("Band Edge Fade", "_AnisotropyEdgeFade"), ("Band Value 2", "_AnisotropyValue2"),
                           ("Band Range 2", "_AnisotropyRange2")):
            if prop in prof:
                Sh[sock].default_value = float(prof[prop])
        if "_AnisotropyColor2" in prof:
            Sh["Band Color 2"].default_value = (*prof["_AnisotropyColor2"][:3], 1.0)
    for k, v in (keep or {}).items():
        grp, _, nm = k.partition(":")
        node = {"Shade": shade, "Light": lightn}.get(grp)
        if node is not None and nm in node.inputs and not node.inputs[nm].is_linked:
            try:
                node.inputs[nm].default_value = v
            except (TypeError, ValueError):
                pass
    # the specular ramp (after the overrides: its coordinates take the material's smoothness and metallic)
    if prof.get("_UseSpecRampMap", 0.0) >= 0.5 and tex.get("spec_ramp_path") and prof["class"] == "hair":
        img = _load_image(tex["spec_ramp_path"], "Non-Color")
        if img is not None:
            hu = _group_node(tree, hair_uv_group(), "Hair Ramp UV", x0 + 500, y0 - 1150)
            for nm in ("Specular", "Band Value", "Band Value 2", "Band Range 2", "Band Edge Fade"):
                hu.inputs[nm].default_value = Sh[nm].default_value
            hu.inputs["Texel U"].default_value = 1.0 / max(img.size[0], 1)
            hu.inputs["Texel V"].default_value = 1.0 / max(img.size[1], 1)
            if head is not None:
                for nm in ("Head Right", "Head Forward", "Head Up"):
                    c = nodes.get(PREFIX + nm)
                    if c is not None:
                        links.new(c.outputs[0], hu.inputs[nm])
            t = _img_node(tree, "Hair Ramp", img, x0 + 750, y0 - 1150)
            links.new(hu.outputs["UV"], t.inputs["Vector"])
            links.new(t.outputs["Color"], Sh["Hair Ramp RGB"])
            Sh["Use Hair Ramp"].default_value = 1.0
    elif prof.get("_UseSpecRampMap", 0.0) >= 0.5 and tex.get("spec_ramp_path"):
        img = _load_image(tex["spec_ramp_path"], "Non-Color")
        if img is not None:
            su = _group_node(tree, spec_uv_group(), "Spec Ramp UV", x0 + 500, y0 - 1150)
            su.inputs["Smoothness"].default_value = Sh["Smoothness"].default_value
            su.inputs["Metallic"].default_value = Sh["Metallic"].default_value
            su.inputs["Texel U"].default_value = 1.0 / max(img.size[0], 1)
            su.inputs["Texel V"].default_value = 1.0 / max(img.size[1], 1)
            t = _img_node(tree, "Spec Ramp", img, x0 + 750, y0 - 1150)
            links.new(su.outputs["UV"], t.inputs["Vector"])
            links.new(t.outputs["Color"], Sh["Spec Ramp RGB"])
            Sh["Use Spec Ramp"].default_value = 1.0
    links.new(shade.outputs["Color"], grade.inputs["Color"])
    links.new(grade.outputs["Color"], sh.inputs["Light"])
    links.new(grade.outputs["Color"], sh.inputs["Dark"])
    if outline:
        outline_backfaces(mat)
    _tag_new(tree)
    mat[TAG] = kind
    return shade


def outline_backfaces(mat):
    """KKBP's outline shell (an inverted hull) relies on backface culling, which Cycles ignores: the
    shell's camera-facing side then covers the whole character. The layer hides the shell's back faces
    through KKBP's own Hidden input (max of what drove it before and Geometry > Backfacing), which draws
    the same in EEVEE and in Cycles."""
    sh = _shader_node(mat)
    if sh is None or sh.inputs.get("Hidden") is None or mat.node_tree.nodes.get(PREFIX + "Outline Hidden"):
        return False
    tree = mat.node_tree
    nodes, links = tree.nodes, tree.links
    src = _source(links, sh.inputs["Hidden"])
    geo = nodes.new("ShaderNodeNewGeometry")
    geo.name = geo.label = PREFIX + "Outline Geometry"
    mx = nodes.new("ShaderNodeMath")
    mx.operation = "MAXIMUM"
    mx.name = mx.label = PREFIX + "Outline Hidden"
    mx.location = (sh.location.x - 200, sh.location.y - 500)
    geo.location = (sh.location.x - 400, sh.location.y - 500)
    if src is not None:
        links.new(src, mx.inputs[0])
    else:
        mx.inputs[0].default_value = sh.inputs["Hidden"].default_value
        mx["hidden"] = float(sh.inputs["Hidden"].default_value)
    links.new(geo.outputs["Backfacing"], mx.inputs[1])
    links.new(mx.outputs[0], sh.inputs["Hidden"])
    return True


def _tag_new(tree):
    """Prefixes every helper node the builder made (math, mix, ramps) so removal finds them."""
    for n in tree.nodes:
        if not n.name.startswith(PREFIX) and n.bl_idname in ("ShaderNodeMath", "ShaderNodeVectorMath", "ShaderNodeMix",
                                                             "ShaderNodeSeparateXYZ", "ShaderNodeCombineXYZ",
                                                             "ShaderNodeValToRGB"):
            if any(l.to_node.name.startswith(PREFIX) or l.from_node.name.startswith(PREFIX)
                   for s in list(n.outputs) + list(n.inputs) for l in s.links):
                n.name = PREFIX + n.name


def unwire_material(mat):
    """Removes the layer from `mat`: KKBP's own Light and Dark sources go back to its shader group.
    Returns the overridable inputs' values (so a re-apply can keep the user's overrides)."""
    if mat is None or not mat.use_nodes:
        return None
    tree = mat.node_tree
    nodes, links = tree.nodes, tree.links
    sh = _shader_node(mat)
    kept = None
    shade, lightn, grade = (nodes.get(PREFIX + n) for n in ("Shade", "Light", "Grade"))
    if shade is not None or lightn is not None:
        kept = {}
        for grp, node in (("Shade", shade), ("Light", lightn)):
            if node is None:
                continue
            for s in node.inputs:
                if not s.is_linked and hasattr(s, "default_value"):
                    kept[f"{grp}:{s.name}"] = tuple(s.default_value) if hasattr(s.default_value, "__len__") else s.default_value
    if sh is not None:
        light_src = _source(links, grade.inputs["Original"]) if grade is not None else None
        if light_src is None and lightn is not None:
            light_src = _source(links, lightn.inputs["Albedo"])
        dk = nodes.get(PREFIX + "Dark")
        dark_src = _source(links, dk.inputs[0]) if dk is not None else None
        if grade is not None or lightn is not None:
            for src, kk in ((light_src, "Light"), (dark_src, "Dark")):
                if src is not None:
                    links.new(src, sh.inputs[kk])
                else:
                    for l in [l for l in links if l.to_socket == sh.inputs[kk]]:
                        links.remove(l)
                    if kk == "Dark" and dk is not None and "dark" in dk:
                        sh.inputs[kk].default_value = tuple(dk["dark"])
        # the 0.1.8 layer (one Shade node with Albedo / Dark inputs)
        old = nodes.get(PREFIX + "Shade")
        if old is not None and old.inputs.get("Dark") is not None:
            for ef, kk in (("Albedo", "Light"), ("Dark", "Dark")):
                src = _source(links, old.inputs[ef])
                if src is not None:
                    links.new(src, sh.inputs[kk])
    oh = nodes.get(PREFIX + "Outline Hidden")
    if oh is not None and sh is not None:
        src = _source(links, oh.inputs[0])
        if src is not None:
            links.new(src, sh.inputs["Hidden"])
        else:
            for l in [l for l in links if l.to_socket == sh.inputs["Hidden"]]:
                links.remove(l)
            sh.inputs["Hidden"].default_value = oh.get("hidden", oh.inputs[0].default_value)
    mul = nodes.get(PREFIX + "Through Alpha")
    if mul is not None and sh is not None:
        src = _source(links, mul.inputs[0])
        if src is not None:
            links.new(src, sh.inputs["Light alpha"])
        else:
            for l in [l for l in links if l.to_socket == sh.inputs["Light alpha"]]:
                links.remove(l)
    for occ in [n for n in nodes if n.name.startswith(PREFIX + "Through Occluder") and n.bl_idname == "ShaderNodeMixShader"
                and n.inputs[1].is_linked and not n.inputs[1].links[0].from_node.name.startswith(PREFIX)]:
        src = occ.inputs[1].links[0].from_socket
        for l in list(occ.outputs[0].links):
            links.new(src, l.to_socket)
    for n in [n for n in nodes if n.name.startswith(PREFIX)]:
        for s in n.inputs:
            try:
                s.driver_remove("default_value")
            except (TypeError, AttributeError):
                pass
        nodes.remove(n)
    mat.pop(TAG, None)
    return kept


def _changed(kept, kind):
    """The inputs of a previous application that differ from what a fresh wire sets: the user's
    overrides (only the inputs the UI offers)."""
    if not kept:
        return {}
    allowed = {f"{'Shade' if g == SHADE else 'Light'}:{n}" for g, n, _lo, _hi in MATERIAL_INPUTS}
    prof = em.profile(kind)
    fresh = {"Shade:Shadow Brightness": prof.get("_ShadowColorBrightness"), "Shade:Shadow Saturation": prof.get("_ShadowColorSaturation"),
             "Shade:Metallic": prof.get("_Metallic"), "Shade:Specular": prof.get("_Specular"),
             "Shade:Smoothness": prof.get("_Smoothness"), "Light:Rim Off Scale": prof.get("_SkinRimOffScale", 0.8),
             "Shade:Hair Band": 1.0 if prof["class"] == "hair" else 0.0,
             "Shade:Band Intensity": prof.get("_AnisotropyIntensity", 1.7), "Shade:Matcap Strength": prof.get("_MatcapStrength", 1.0)}
    out = {}
    for k, v in kept.items():
        if k in allowed and not hasattr(v, "__len__") and fresh.get(k) is not None and abs(float(v) - float(fresh[k])) > 1e-6:
            out[k] = v
    return out


# --- head anchors (face SDF, hair band, skin edge) ----------------------------------------------------

def _armature(objs):
    return next((o for o in objs if o.type == "ARMATURE"), None)


def _head_bone(arm):
    names = [b.name for b in arm.data.bones]
    for want in ("cf_j_head", "cf_J_Head", "head", "Head"):
        if want in names:
            return want
    return next((n for n in names if "head" in n.lower() and "end" not in n.lower()), None)


def head_anchor(key, objs, face_mats, log=log_default):
    """An empty on the character's head bone: its origin is the centre of the sphere the face normals
    are bent toward, its +Y the face's forward and its +X the character's right (from the face mesh's
    own normals). Returns it, or None without a face or a head bone."""
    arm = _armature(objs)
    if arm is None or not face_mats:
        return None
    bone = _head_bone(arm)
    if bone is None:
        log("no head bone: the face uses plain normals")
        return None
    dg = bpy.context.evaluated_depsgraph_get()
    total, normal, area = Vector((0, 0, 0)), Vector((0, 0, 0)), 0.0
    xs = []
    for o in objs:
        if o.type != "MESH":
            continue
        idx = {i for i, m in enumerate(o.data.materials) if m in face_mats}
        if not idx:
            continue
        ev = o.evaluated_get(dg)
        me = ev.to_mesh()
        mw = o.matrix_world
        rot = mw.to_3x3()
        for p in me.polygons:
            if p.material_index in idx:
                c = mw @ p.center
                total += c * p.area
                normal += (rot @ p.normal) * p.area
                area += p.area
                xs.append(c)
        ev.to_mesh_clear()
    if area <= 0:
        return None
    centre = total / area
    fwd = Vector((normal.x, normal.y, 0.0))
    fwd = fwd.normalized() if fwd.length > 1e-6 else Vector((0, -1, 0))
    right = fwd.cross(Vector((0, 0, 1))).normalized()
    width = max((c - centre).dot(right) for c in xs) - min((c - centre).dot(right) for c in xs)
    width = width if width > 1e-4 else 0.12
    origin = centre - fwd * width * 0.6
    name = f"{HEAD_EMPTY} {key}"
    emp = bpy.data.objects.get(name) or bpy.data.objects.new(name, None)
    if emp.name not in bpy.context.scene.collection.objects:
        bpy.context.scene.collection.objects.link(emp)
    emp.empty_display_type, emp.empty_display_size = "ARROWS", width * 0.5
    emp.hide_render = True
    emp.parent = None
    m = Matrix((right.to_4d(), fwd.to_4d(), Vector((0, 0, 1, 0)), origin.to_4d())).transposed()
    m[3][3] = 1.0
    emp.matrix_world = m
    emp.parent = arm
    emp.parent_type = "BONE"
    emp.parent_bone = bone
    bpy.context.view_layer.update()
    emp.matrix_world = m
    emp["kk2b_endfield"] = True
    return emp


# --- eyes and brows through the bangs ----------------------------------------------------------------

def bangs_group(materials, distance=0.03):
    """Per-object GN group: the faces of `materials` are copied, moved toward the camera along their
    own view ray (so they keep their place on screen) and tagged, so they draw over the bangs; the
    materials fade the copies to the Through Opacity."""
    g = bpy.data.node_groups.new(BANGS, "GeometryNodeTree")
    g["kk2b_endfield_version"] = VERSION
    g.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    dist = g.interface.new_socket("Distance", in_out="INPUT", socket_type="NodeSocketFloat")
    dist.default_value = float(distance)
    g.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    n, l = g.nodes, g.links
    gin, gout = n.new("NodeGroupInput"), n.new("NodeGroupOutput")
    sel = None
    for m in materials:
        ms = n.new("GeometryNodeMaterialSelection")
        ms.inputs["Material"].default_value = m
        if sel is None:
            sel = ms.outputs[0]
        else:
            orn = n.new("FunctionNodeBooleanMath")
            orn.operation = "OR"
            l.new(sel, orn.inputs[0])
            l.new(ms.outputs[0], orn.inputs[1])
            sel = orn.outputs[0]
    # keep each face's material index by value: after the Outline (Solidify) modifier the joined copies
    # otherwise land on a new, empty material slot (they rendered as white patches)
    keep_mi = n.new("GeometryNodeStoreNamedAttribute")
    keep_mi.data_type = "INT"
    keep_mi.domain = "FACE"
    keep_mi.inputs["Name"].default_value = MI_ATTR
    l.new(gin.outputs["Geometry"], keep_mi.inputs["Geometry"])
    l.new(n.new("GeometryNodeInputMaterialIndex").outputs[0],
          next(s for s in keep_mi.inputs if s.name == "Value" and s.type == "INT"))
    dup = n.new("GeometryNodeDuplicateElements")
    dup.domain = "FACE"
    l.new(keep_mi.outputs[0], dup.inputs["Geometry"])
    if sel is not None:
        l.new(sel, dup.inputs["Selection"])
    try:
        cam = n.new("GeometryNodeInputActiveCamera")
        info = n.new("GeometryNodeObjectInfo")
        info.transform_space = "RELATIVE"
        l.new(cam.outputs[0], info.inputs["Object"])
        cam_pos = info.outputs["Location"]
    except RuntimeError:
        info = n.new("GeometryNodeObjectInfo")
        info.transform_space = "RELATIVE"
        info.inputs["Object"].default_value = bpy.context.scene.camera
        cam_pos = info.outputs["Location"]
    pos = n.new("GeometryNodeInputPosition")
    to_cam = n.new("ShaderNodeVectorMath")
    to_cam.operation = "SUBTRACT"
    l.new(cam_pos, to_cam.inputs[0])
    l.new(pos.outputs[0], to_cam.inputs[1])
    norm = n.new("ShaderNodeVectorMath")
    norm.operation = "NORMALIZE"
    l.new(to_cam.outputs[0], norm.inputs[0])
    scale = n.new("ShaderNodeVectorMath")
    scale.operation = "SCALE"
    l.new(norm.outputs[0], scale.inputs[0])
    l.new(gin.outputs["Distance"], scale.inputs[3])
    setp = n.new("GeometryNodeSetPosition")
    l.new(dup.outputs["Geometry"], setp.inputs["Geometry"])
    l.new(scale.outputs[0], setp.inputs["Offset"])
    store = n.new("GeometryNodeStoreNamedAttribute")
    store.data_type = "FLOAT"
    store.domain = "FACE"
    store.inputs["Name"].default_value = THROUGH_ATTR
    l.new(setp.outputs[0], store.inputs["Geometry"])
    vin = next(s for s in store.inputs if s.name == "Value" and s.type == "VALUE")
    vin.default_value = 1.0
    join = n.new("GeometryNodeJoinGeometry")
    l.new(store.outputs[0], join.inputs[0])
    l.new(keep_mi.outputs[0], join.inputs[0])
    is_copy = n.new("GeometryNodeInputNamedAttribute")
    is_copy.data_type = "FLOAT"
    is_copy.inputs["Name"].default_value = THROUGH_ATTR
    mi = n.new("GeometryNodeInputNamedAttribute")
    mi.data_type = "INT"
    mi.inputs["Name"].default_value = MI_ATTR
    gt = n.new("FunctionNodeCompare")
    gt.data_type = "FLOAT"
    gt.operation = "GREATER_THAN"
    l.new(is_copy.outputs["Attribute"], gt.inputs["A"])
    gt.inputs["B"].default_value = 0.5
    setmi = n.new("GeometryNodeSetMaterialIndex")
    l.new(join.outputs[0], setmi.inputs["Geometry"])
    l.new(gt.outputs[0], setmi.inputs["Selection"])
    l.new(mi.outputs["Attribute"], setmi.inputs["Material Index"])
    l.new(setmi.outputs[0], gout.inputs["Geometry"])
    return g


def through_alpha(mat, occluder=False):
    """The copies the bangs modifier makes fade to the Through Opacity (KKBP's Light alpha input).

    Talos draws the eyes and brows over the bangs with a stencil; Blender has none, so the layer copies
    those faces toward the camera. The face's own faces are copied too, as invisible occluders
    (`occluder`): to camera rays a face copy is clear glass (IOR 1, so it bends nothing), to every other
    ray it is transparent. A copy of an eye or brow reached through a face copy (transmission depth > 0)
    is dropped, so the parts of the eye mesh the eyelids cover stay covered. Transmission depth, not
    transparent depth: the eyeline and lash copies in front of the eye are alpha cards, and a ray through
    their clear texels must still see the eye copies behind them."""
    sh = _shader_node(mat)
    if sh is None or sh.inputs.get("Light alpha") is None:
        return False
    tree = mat.node_tree
    nodes, links = tree.nodes, tree.links
    attr = nodes.new("ShaderNodeAttribute")
    attr.name = attr.label = PREFIX + "Through Attr"
    attr.attribute_name = THROUGH_ATTR
    if occluder:
        outs = [o for o in nodes if o.bl_idname == "ShaderNodeOutputMaterial" and o.inputs["Surface"].is_linked]
        if not outs:
            nodes.remove(attr)
            return False
        lp = nodes.new("ShaderNodeLightPath")
        lp.name = lp.label = PREFIX + "Through Path"
        glass = nodes.new("ShaderNodeBsdfGlass")
        glass.name = glass.label = PREFIX + "Through Glass"
        glass.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
        glass.inputs["Roughness"].default_value = 0.0
        glass.inputs["IOR"].default_value = 1.0
        clear = nodes.new("ShaderNodeBsdfTransparent")
        clear.name = clear.label = PREFIX + "Through Clear"
        occ = nodes.new("ShaderNodeMixShader")
        occ.name = occ.label = PREFIX + "Through Occluder Shader"
        links.new(lp.outputs["Is Camera Ray"], occ.inputs[0])
        links.new(clear.outputs[0], occ.inputs[1])
        links.new(glass.outputs[0], occ.inputs[2])
        for o in outs:
            src = o.inputs["Surface"].links[0].from_socket
            mix = nodes.new("ShaderNodeMixShader")
            mix.name = mix.label = PREFIX + "Through Occluder"
            mix.location = (o.location.x - 200, o.location.y)
            links.new(attr.outputs["Fac"], mix.inputs[0])
            links.new(src, mix.inputs[1])
            links.new(occ.outputs[0], mix.inputs[2])
            links.new(mix.outputs[0], o.inputs["Surface"])
        return True
    src = _source(links, sh.inputs["Light alpha"])
    st = nodes.new("ShaderNodeGroup")
    st.node_tree = settings_group()
    st.name = st.label = PREFIX + "Settings"
    b = _B(tree)
    lp = nodes.new("ShaderNodeLightPath")
    lp.name = lp.label = PREFIX + "Through Path"
    first = b.math("LESS_THAN", lp.outputs["Transmission Depth"], 0.5)
    opacity = b.math("MULTIPLY", st.outputs["Through Opacity"], first)
    fac = b.math("SUBTRACT", 1.0, b.math("MULTIPLY", attr.outputs["Fac"], b.math("SUBTRACT", 1.0, opacity)))
    mul = nodes.new("ShaderNodeMath")
    mul.operation = "MULTIPLY"
    mul.name = mul.label = PREFIX + "Through Alpha"
    if src is not None:
        links.new(src, mul.inputs[0])
    else:
        mul.inputs[0].default_value = sh.inputs["Light alpha"].default_value
    links.new(fac, mul.inputs[1])
    links.new(mul.outputs[0], sh.inputs["Light alpha"])
    # name every helper node the builder made so removal finds them
    _tag_helpers(tree, mul)
    return True


def _tag_helpers(tree, start):
    """Prefixes every upstream node of `start` that isn't KKBP's (helper math nodes)."""
    seen, stack = set(), [start]
    while stack:
        n = stack.pop()
        if n.name in seen:
            continue
        seen.add(n.name)
        for s in n.inputs:
            for l in s.links:
                f = l.from_node
                if f.bl_idname in ("ShaderNodeMath", "ShaderNodeAttribute", "ShaderNodeGroup", "ShaderNodeLightPath") and (
                        f.bl_idname != "ShaderNodeGroup" or f.node_tree == bpy.data.node_groups.get(SETTINGS)):
                    if not f.name.startswith(PREFIX):
                        f.name = PREFIX + f.name
                    stack.append(f)


def add_bangs_modifier(obj, materials, distance):
    mod = obj.modifiers.get(BANGS)
    if mod is None:
        mod = obj.modifiers.new(BANGS, "NODES")
    mod.node_group = bangs_group(materials, distance)  # one group per object: its default is the value
    return mod


def remove_bangs_modifiers(scene):
    for o in scene.objects:
        mod = o.modifiers.get(BANGS) if o.type == "MESH" else None
        if mod is not None:
            g = mod.node_group
            o.modifiers.remove(mod)
            if g is not None and g.users == 0:
                bpy.data.node_groups.remove(g)


# --- outlines ----------------------------------------------------------------------------------------

def scale_outlines(objs, scale):
    n = 0
    for o in objs:
        mod = o.modifiers.get("Outline Modifier") if o.type == "MESH" else None
        if mod is None or mod.type != "SOLIDIFY":
            continue
        if "kk2b_ef_outline" not in o:
            o["kk2b_ef_outline"] = mod.thickness
        mod.thickness = o["kk2b_ef_outline"] * scale
        n += 1
    return n


def restore_outlines(scene):
    for o in scene.objects:
        if "kk2b_ef_outline" in o:
            mod = o.modifiers.get("Outline Modifier")
            if mod is not None:
                mod.thickness = o["kk2b_ef_outline"]
            del o["kk2b_ef_outline"]




# --- skin tone (Talos's card colour fix) ----------------------------------------------------------------

def _light_image(mat):
    sh = _shader_node(mat)
    if sh is None:
        return None
    lightn = mat.node_tree.nodes.get(PREFIX + "Light")
    sock = lightn.inputs["Albedo"] if lightn is not None else sh.inputs["Light"]
    src = _source(mat.node_tree.links, sock)
    img = getattr(src.node, "image", None) if src is not None else None
    return img if img is not None and img.size[0] else None


def card_skin_stats(mats):
    """Talos's skin statistics (sRGB mean, std) of the card's body texture, or None."""
    import numpy as np
    for m in mats:
        img = _light_image(m)
        if img is None:
            continue
        px = np.empty(img.size[0] * img.size[1] * 4, dtype=np.float32)
        img.pixels.foreach_get(px)
        stats = em.skin_stats(px, srgb=not img.is_float and img.colorspace_settings.name == "sRGB")
        if stats is not None:
            return stats
    return None


def card_skin_colour(mats):
    s = card_skin_stats(mats)
    if s is None:
        return None
    dec = lambda c: ((c + 0.055) / 1.055) ** 2.4 if c > 0.04045 else c / 12.92
    return tuple(dec(c) for c in s[0])


def set_skin_tone(scene, target=None, on=True):
    """Talos's colour fix on every body skin material: the card's skin statistics taken to `target`
    (a linear colour: its mean, with the card's own spread) or left as they are. Applied in the Light
    group's albedo as Talos's _AlbedoCorr* do (sRGB gain / offset)."""
    out = []
    for key, objs in characters(scene).items():
        mats = {m for o in objs if o.type == "MESH" for m in o.data.materials
                if m is not None and m.get(TAG) == "skin" and m.get("kkbp_role") == "body"}
        if not mats:
            mats = {m for o in objs if o.type == "MESH" for m in o.data.materials if m is not None and m.get(TAG) == "skin"}
        card = card_skin_stats(mats)
        if card is None:
            continue
        enc = lambda c: 1.055 * max(c, 0.0) ** (1 / 2.4) - 0.055 if c > 0.0031308 else 12.92 * c
        tgt = ((tuple(enc(c) for c in target), card[1]) if target is not None else card)
        g, off = em.skin_tone(card, tgt)
        for m in mats:
            _set_albedo_fix(m, g, off, 1.0 if on else 0.0)
        out.append((key, card[0], tgt[0], g))
    return out


def _set_albedo_fix(mat, gain, offset, strength):
    tree = mat.node_tree
    lightn = tree.nodes.get(PREFIX + "Light")
    if lightn is None:
        return
    fix = tree.nodes.get(PREFIX + "Albedo Fix")
    if fix is None:
        src = _source(tree.links, lightn.inputs["Albedo"])
        if src is None:
            return
        b = _B(tree)
        enc = b.vsrgb_encode(src)
        offn = b.node("ShaderNodeCombineXYZ")
        offn.name = PREFIX + "Albedo Fix Offset"
        gn = b.node("ShaderNodeValue")
        gn.name = PREFIX + "Albedo Fix Gain"
        c = b.vscale(b.vsub(enc, offn.outputs[0]), gn.outputs[0])
        cx, cy, cz = b.sep(c)
        lin = []
        for ch in (cx, cy, cz):
            ch = b.sat(ch)
            lin.append(b.mul(ch, b.mad(ch, b.mad(ch, 0.305306011, 0.682171111), 0.012522878)))
        fixed = b.comb(*lin)
        fix = b.node("ShaderNodeMix", data_type="RGBA", clamp_factor=True)
        fix.name = PREFIX + "Albedo Fix"
        b._set(fix.inputs[6], src)
        b._set(fix.inputs[7], fixed)
        tree.links.new(fix.outputs[2], lightn.inputs["Albedo"])
        _tag_new(tree)
    tree.nodes[PREFIX + "Albedo Fix Gain"].outputs[0].default_value = gain
    o = tree.nodes[PREFIX + "Albedo Fix Offset"]
    for j in range(3):
        o.inputs[j].default_value = offset[j]
    fix.inputs[0].default_value = strength


# --- the character page lights (OverviewLights) ---------------------------------------------------------

def _bone(arm, names):
    have = {b.name.lower(): b.name for b in arm.data.bones}
    for n in names:
        if n.lower() in have:
            return have[n.lower()]
    return None


def remove_page_lights(scene):
    for o in [o for o in bpy.data.objects if o.name.startswith(PAGE_EMPTY)]:
        bpy.data.objects.remove(o)
    if bpy.data.node_groups.get(SETTINGS) is None:
        return
    g = settings_group()
    for i in range(MAX_PAGE):
        for nm in ("Pos", "Dir"):
            n = g.nodes.get(f"PL{i} {nm}")
            for j in range(3):
                n.inputs[j].driver_remove("default_value")
        set_global(f"PL{i} Pos", (0.0, 0.0, -1000.0))
        set_global(f"PL{i} Color", (0.0, 0.0, 0.0))


def page_lights(scene, objs, page_id, log=log_default):
    """Talos's character page lights for `page_id` around the character `objs`: empties at the lights
    (on the root, the hips or the head bone, as each light follows), driving the Settings group's
    light slots. Returns how many were placed."""
    remove_page_lights(scene)
    page = em.data()["pages"].get(page_id)
    arm = _armature(objs)
    if not page or arm is None:
        return 0
    root = arm.matrix_world.translation.copy()
    fwd = arm.matrix_world.to_3x3() @ Vector((0.0, -1.0, 0.0))
    yaw = math.degrees(math.atan2(-fwd.x, -fwd.y))
    pelvis_name = _bone(arm, ("cf_J_Hips", "cf_j_hips", "Hips"))
    head_name = _bone(arm, ("cf_J_Head", "cf_j_head", "Head"))
    bone_pos = lambda nm: (arm.matrix_world @ arm.pose.bones[nm].matrix).translation if nm else None
    pelvis = (tuple(bone_pos(pelvis_name)), None) if pelvis_name else None
    head = (tuple(bone_pos(head_name)), [[1, 0, 0], [0, 1, 0], [0, 0, 1]]) if head_name else None
    g = settings_group()
    for i, light in enumerate(page[:MAX_PAGE]):
        pos, d = em.page_light_world(light, tuple(root), yaw, head=head, pelvis=pelvis)
        emp = bpy.data.objects.new(f"{PAGE_EMPTY} {i}", None)
        scene.collection.objects.link(emp)
        emp.empty_display_type = "SINGLE_ARROW"
        emp.empty_display_size = 0.15
        emp.hide_render = True
        emp["kk2b_endfield"] = True
        emp["talos_light"] = light.get("Name", "")
        m = Vector(d).to_track_quat("Z", "Y").to_matrix().to_4x4()
        m.translation = Vector(pos)
        follow = int(light.get("FollowNode", 0))
        bone = {1: pelvis_name, 2: head_name}.get(follow)
        emp.parent = arm
        if bone:
            emp.parent_type, emp.parent_bone = "BONE", bone
        bpy.context.view_layer.update()
        emp.matrix_world = m
        u = em.page_light_uniforms(light)
        set_global(f"PL{i} Color", u["colour"])
        set_global(f"PL{i} A", (u["inv_range"], u["falloff"], float(u["type"])))
        set_global(f"PL{i} B", (u["spot"], u["outer_cos"], u["inv_cone"]))
        set_global(f"PL{i} D", (u["data"][0], u["data"][1], u["data"][3]))
        set_global(f"PL{i} Spec", u["specular"])
        for nm, col in (("Pos", 3), ("Dir", 2)):
            n = g.nodes[f"PL{i} {nm}"]
            for j in range(3):
                fc = n.inputs[j].driver_add("default_value")
                fc.driver.type = "AVERAGE"
                for v in list(fc.driver.variables):
                    fc.driver.variables.remove(v)
                var = fc.driver.variables.new()
                var.type = "SINGLE_PROP"
                var.targets[0].id_type = "OBJECT"
                var.targets[0].id = emp
                var.targets[0].data_path = f"matrix_world[{col}][{j}]"  # column first (RNA)
    log(f"page lights '{page_id}': {min(len(page), MAX_PAGE)} lights around {arm.name}")
    return min(len(page), MAX_PAGE)


# --- lighting, stage, camera ---------------------------------------------------------------------------

def _bounds(objs):
    pts = []
    for o in objs:
        if o.type == "MESH" and not o.hide_render:
            pts += [o.matrix_world @ Vector(c) for c in o.bound_box]
    if not pts:
        return None
    lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    return lo, hi


def key_sun(scene, camera, bias_x, bias_y, strength=3.0, angle_deg=1.0):
    """A sun along the key, for the floor shadow on the stage (the characters' own shading never reads
    it: Talos's self-shadow is off by default)."""
    sun = bpy.data.objects.get(SUN)
    if sun is None:
        data = bpy.data.lights.new(SUN, "SUN")
        sun = bpy.data.objects.new(SUN, data)
        scene.collection.objects.link(sun)
    sun.data.energy = strength
    sun.data.angle = math.radians(angle_deg)
    sun.data.use_shadow = True
    sun.data.color = (1.0, 1.0, 1.0)
    drive_key(camera, bias_x, bias_y, sun)
    return sun


def world_page(scene, colour=(0.30, 0.33, 0.38), strength=1.0):
    from . import lighting
    lighting._world(colour, strength)


def stage(scene, centre, radius, height_z, reflection=0.0):
    """A round display stage under the characters: it takes the key's shadow (the floor shadow) and,
    when `reflection` > 0, mirrors them a little."""
    obj = bpy.data.objects.get(STAGE)
    if obj is not None:
        me = obj.data
        bpy.data.objects.remove(obj)
        if me.users == 0:
            bpy.data.meshes.remove(me)
    import bmesh
    me = bpy.data.meshes.new(STAGE)
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, segments=96, radius1=radius, radius2=radius, depth=radius * 0.04)
    bm.to_mesh(me)
    bm.free()
    for p in me.polygons:
        p.use_smooth = False
    obj = bpy.data.objects.new(STAGE, me)
    scene.collection.objects.link(obj)
    obj.location = (centre[0], centre[1], height_z - radius * 0.02)
    mat = bpy.data.materials.get(STAGE) or bpy.data.materials.new(STAGE)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = (0.62, 0.65, 0.70, 1.0)
    bsdf.inputs["Roughness"].default_value = 1.0 - 0.85 * reflection
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.5 * reflection
    me.materials.append(mat)
    obj["kk2b_endfield"] = True
    return obj


def page_camera(scene, objs_by_char, focal=50.0):
    """A camera framing every character from the front of the first one's face, as a character page
    shot (head to feet, centred)."""
    allobjs = [o for objs in objs_by_char.values() for o in objs]
    bb = _bounds(allobjs)
    if bb is None:
        return None
    lo, hi = bb
    centre = (lo + hi) / 2
    height = hi.z - lo.z
    fwd = Vector((0, -1, 0))
    for emp in [o for o in scene.objects if o.name.startswith(HEAD_EMPTY)]:
        f = emp.matrix_world.to_3x3() @ Vector((0, 1, 0))
        fwd = Vector((f.x, f.y, 0)).normalized()
        break
    cam = bpy.data.objects.get(CAMERA)
    if cam is None:
        cam = bpy.data.objects.new(CAMERA, bpy.data.cameras.new(CAMERA))
        scene.collection.objects.link(cam)
    cam.data.lens = focal
    cam.data.sensor_fit = "VERTICAL"
    vfov = 2 * math.atan(cam.data.sensor_width / 2 / focal)
    cam.data.sensor_height = cam.data.sensor_width
    dist = (height * 1.12 / 2) / math.tan(vfov / 2)
    target = Vector((centre.x, centre.y, lo.z + height * 0.52))
    cam.location = target + fwd * dist + Vector((0, 0, height * 0.04))
    cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
    cam.data.clip_start = 0.01
    scene.camera = cam
    return cam


def remove_grade(scene):
    """Removes the compositor grade older versions added (the grade is in the materials now)."""
    if scene.compositing_node_group is not None and scene.compositing_node_group.name == GRADE:
        prev = scene.get("kk2b_endfield_prev_comp")
        scene.compositing_node_group = bpy.data.node_groups.get(prev) if prev else None
    g = bpy.data.node_groups.get(GRADE)
    if g is not None and g.bl_idname == "CompositorNodeTree":
        bpy.data.node_groups.remove(g)
    scene.pop("kk2b_endfield_prev_comp", None)


# --- the one-click apply / remove ---------------------------------------------------------------------

def rig_values(st):
    """The light rig the scene uses: the chosen Talos preset with the user's edits."""
    return {"KeyRadiance": st.key_radiance, "DirectMul": st.direct_mul, "EnvMul": st.env_mul,
            "EnvShadowMul": st.env_shadow_mul, "Ambient": st.ambient, "RangeBias": st.range_bias,
            "Cloth": (*st.cloth_ambient, 1.0), "Skin": (*st.skin_ambient, 1.0), "SkinMain": (*st.skin_main, 1.0),
            "BiasX": st.key_bias_x, "BiasY": st.key_bias_y}


def push_settings(scene):
    """Writes the scene's Endfield settings into the shared Settings group."""
    st = scene.kk2b_endfield
    m = em.material_values(rig_values(st))
    set_global("Layer Strength", st.strength)
    set_global("Key Radiance", m["_KeyRadiance"])
    set_global("Direct Mul", m["_DirectMul"])
    set_global("Shadow Intensity", m["_ShadowIntensity"])
    set_global("Ambient Intensity", m["_AmbientIntensity"])
    set_global("Shadow Offset", m["_ShadowOffset"] * m["_DisableBackLitFlatten"])
    set_global("Cloth Ambient", tuple(em.hue_normalise(m["_AmbientColor"])))
    set_global("Skin Ambient", tuple(em.hue_normalise(m["_SkinAmbientColor"])))
    set_global("Skin Main", m["_SkinMainLightColor"] if m["_UseSkinTint"] >= 0.5 else (1.0, 1.0, 1.0))
    ax, ay = math.radians(m["_FillAngleX"]), math.radians(m["_FillAngleY"])
    set_global("Fill Dir", em.unity_to_blender((math.cos(ax) * math.sin(ay), math.sin(ax), math.cos(ax) * math.cos(ay))))
    set_global("Fill Offset", m["_FillOffset"])
    set_global("Fill Scale", m["_FillScale"])
    set_global("Fill Bias", m["_FillBias"])
    set_global("Flat Ambient", m["_FlatAmbient"])
    set_global("Spec Mul", m["_SpecularMul"] * st.spec_strength)
    set_global("Page On", 1.0 if st.page_lights else 0.0)
    set_global("Grade On", 1.0 if st.grading else 0.0)
    set_global("Grade Exposure", st.grade_exposure)
    set_global("Through Opacity", st.through_opacity)


def update_engine(scene=None, *_):
    """Kept for the 0.1.8 handler name: nothing depends on the engine any more."""
    return None


def remove(scene, log=log_default):
    """Takes the whole layer off: materials, head and page-light empties, bangs modifiers, outlines,
    light, stage and grade. KKBP's materials end as they were."""
    n = 0
    for m in bpy.data.materials:
        if m.use_nodes and (m.get(TAG) or any(nd.name.startswith(PREFIX) for nd in m.node_tree.nodes)):
            unwire_material(m)
            n += 1
    remove_bangs_modifiers(scene)
    restore_outlines(scene)
    remove_page_lights(scene)
    for o in [o for o in scene.objects if o.name.startswith(HEAD_EMPTY) or o.name in (SUN, STAGE)]:
        data = o.data
        bpy.data.objects.remove(o)
        if data is not None and data.users == 0:
            if isinstance(data, bpy.types.Light):
                bpy.data.lights.remove(data)
            elif isinstance(data, bpy.types.Mesh):
                bpy.data.meshes.remove(data)
    remove_grade(scene)
    for name in scene.get("kk2b_endfield_hidden_lights", []):
        o = scene.objects.get(name)
        if o is not None:
            o.hide_render = o.hide_viewport = False
    scene.pop("kk2b_endfield_hidden_lights", None)
    vt = scene.get("kk2b_endfield_view")
    if vt:
        try:
            scene.view_settings.view_transform, scene.view_settings.look = vt[0], vt[1]
        except TypeError:
            pass
    scene.pop("kk2b_endfield_view", None)
    for g in [g for g in bpy.data.node_groups if g.name.startswith("KK2Blender Endfield") and g.users == 0]:
        bpy.data.node_groups.remove(g)
    scene["kk2b_endfield_report"] = f"Endfield look removed from {n} materials"
    log(scene["kk2b_endfield_report"])
    return n


def apply(scene, log=log_default):
    """One click: the Endfield look on every KKBP character in the scene. Applying again removes the
    previous application first, keeping per-material overrides. Returns the report lines."""
    st = scene.kk2b_endfield
    kept = {}
    for m in bpy.data.materials:
        if m.use_nodes and any(nd.name.startswith(PREFIX) for nd in m.node_tree.nodes):
            had = m.node_tree.nodes.get(PREFIX + "Shade") is not None
            vals = unwire_material(m)
            if had:
                kept[m.name] = (m.get(TAG), vals)
    remove_bangs_modifiers(scene)
    remove_grade(scene)
    try:  # imports from before add-on 0.1.10 left the o_Mask quad showing as a dark plate on the face
        from .character import hide_game_mask
        hide_game_mask(scene.objects, log)
    except Exception as e:
        log(f"o_Mask quad not hidden: {e}")
    index = talos_index(st.talos_dir)
    lut = index.get(GRADE_LUT, "") if st.grading else ""
    scene["kk2b_endfield_grade_lut"] = lut
    for fn in (settings_group, coords_group, light_group, shade_group, spec_uv_group, hair_uv_group):
        fn()
    grade_group(lut)
    push_settings(scene)
    lines = []
    if st.talos_dir and not index:
        lines.append(f"Talos folder {st.talos_dir}: no images found (using the built-in fallbacks)")
    chars = characters(scene)
    counts, skipped = {}, []
    camera = scene.camera
    for key, objs in chars.items():
        bundle_mats = _bundle_materials(objs)
        mats = {}
        for o in objs:
            if o.type != "MESH":
                continue
            for m in o.data.materials:
                if m is not None and m.use_nodes:
                    mats.setdefault(m.name, (m, []))[1].append(o)
        face_mats = set()
        plan = {}
        for name, (m, users) in mats.items():
            try:
                if m.get(OUTLINE) is not None:
                    plan[name] = ("cloth" if _shader_node(m) is not None else "skip", "outline", False)
                    continue
                k, why, through = kind_of(m, bundle_mats)
            except Exception as e:  # never let one odd material stop the rest
                k, why, through = "skip", f"error: {e}", False
            plan[name] = (k, why, through)
            if k == "face":
                face_mats.add(m)
        head = head_anchor(key, objs, face_mats, log) if st.face_shading else None
        through_by_obj = {}
        for name, (k, why, through) in plan.items():
            m, users = mats[name]
            if k == "skip":
                skipped.append(f"{name} ({why})")
                continue
            prev_kind, prev_vals = kept.get(name, (None, None))
            try:
                wire_material(m, k, scene, keep=_changed(prev_vals, prev_kind or k), head=head, log=log, talos=index)
            except Exception as e:
                import traceback
                traceback.print_exc()
                unwire_material(m)
                skipped.append(f"{name} (failed: {e})")
                continue
            counts[k] = counts.get(k, 0) + 1
            if (through or k == "face") and st.through_bangs and k != "skip":
                if through_alpha(m, occluder=not through):
                    for o in users:
                        through_by_obj.setdefault(o.name, []).append(m)
        bb = _bounds(objs)
        height = (bb[1].z - bb[0].z) if bb else 1.6
        if st.through_bangs:
            for oname, ms in through_by_obj.items():
                if all(m.get(TAG) == "face" for m in ms):
                    continue  # only occluders: nothing to draw through the bangs
                add_bangs_modifier(scene.objects[oname], ms, st.through_distance * max(height, 0.3) / 1.6)
        n_out = scale_outlines(objs, st.outline_scale)
        lines.append(f"character {key}: {sum(1 for p in plan.values() if p[0] != 'skip')} materials driven, "
                     f"{n_out} outlines x{st.outline_scale:.2f}{', head axes from the head bone' if head else ''}")
    lines.insert(0, f"Endfield look on {len(chars)} characters: " +
                 ", ".join(f"{v} {k}" for k, v in sorted(counts.items())) if chars else "No KKBP characters found")
    tex_found = [k for k in ("T_actor_common_body_01_RD", "T_actor_common_female_face_01_SDF", GRADE_LUT)
                 if k.lower() in index]
    lines.append("Talos textures: " + (", ".join(tex_found) if tex_found else
                                       "none (fallback ramps, no face SDF, measured grade curve)"))
    if skipped:
        lines.append(f"left as KKBP drew them ({len(skipped)}): " + "; ".join(skipped[:12]) +
                     (" ..." if len(skipped) > 12 else ""))
    if st.lighting:
        from . import lighting
        lighting.remove_rig()
        hidden = []
        for o in scene.objects:
            if o.type == "LIGHT" and o.name != SUN and not o.hide_render:
                o.hide_render = o.hide_viewport = True
                hidden.append(o.name)
        scene["kk2b_endfield_hidden_lights"] = hidden
        if st.page_camera and chars:
            camera = page_camera(scene, chars)
            lines.append("character page camera placed")
        key_sun(scene, camera, st.key_bias_x, st.key_bias_y, strength=st.sun_strength, angle_deg=st.floor_shadow_softness)
        world_page(scene)
        lines.append(f"key light follows the camera (elevation >= {st.key_bias_x:.0f} deg, yaw {st.key_bias_y:+.0f} deg), "
                     f"rig '{st.rig}'")
    else:
        drive_key(camera, st.key_bias_x, st.key_bias_y)
    if st.page_lights and chars:
        first = next(iter(chars.values()))
        npl = page_lights(scene, first, st.rig, log)
        if npl:
            lines.append(f"{npl} character page lights ('{st.rig}')")
    else:
        remove_page_lights(scene)
    if st.stage and chars:
        allobjs = [o for objs in chars.values() for o in objs]
        bb = _bounds(allobjs)
        if bb:
            lo, hi = bb
            c = (lo + hi) / 2
            r = max((hi - lo).x, (hi - lo).y, (hi.z - lo.z) * 0.45) * 0.75
            stage(scene, (c.x, c.y), r, lo.z, st.floor_reflection)
            lines.append("display stage with floor shadow" + (" and reflection" if st.floor_reflection > 0 else ""))
    if st.grading:
        if "kk2b_endfield_view" not in scene:
            scene["kk2b_endfield_view"] = [scene.view_settings.view_transform, scene.view_settings.look]
        scene.view_settings.view_transform = "Standard"
        scene.view_settings.look = "None"
        lines.append("Endfield grade in the materials " + ("(Talos grade LUT)" if lut else "(measured grey curve)"))
    if st.skin_tone_on:
        res = set_skin_tone(scene, tuple(st.skin_target) if st.skin_target_set else None, True)
        if res:
            lines.append(f"skin tone matched on {len(res)} characters")
    _drop_old_groups()
    scene["kk2b_endfield_report"] = "\n".join(lines)
    for line in lines:
        log(line)
    return lines


def register():
    pass


def unregister():
    pass
