"""Studio items drawn with an additive shader, as the game draws them.

KK's "Shader Forge/main_item_studio_add" (Studio's 色影 "colour shadow" glow cards and other light
effects) is an unlit additive shader: Blend One One, no depth write, back faces culled, Transparent
queue. Its fragment program (the game's own d3d11 bytecode in abdata/studio/mat/00.unity3d, read
2026-12-29) is, with t the main texture (UV through _MainTex_ST):

    red   = saturate(t.r - max(t.g, t.b)^8) * _Color
    green = saturate(t.g - t.b^8)           * _Color2
    blue  = t.b                             * _Color3
    out   = max(blue, max(red, green)) * _alpha       (rgb added to what is behind; alpha unused)

so a black-and-red card adds a soft glow in colour 1 and its black part adds nothing. The glb carries
the material as glTF alphaMode BLEND (the exporter's choice for every Transparent-queue item), which
Blender drew as an opaque black card with a red blob: two such cards on tokai teio's face in export
kk2b_20261218_153304 (s002, ~82 s) hid her eyes.

Other shaders whose name says they add (".../main_add", Unity's "Particles/Additive" on map parts)
get the plain additive card tex.rgb x tex.a x colour 1 x alpha: Unity's legacy Particles/Additive
(Blend SrcAlpha One, 2 x _TintColor x texture, default tint 0.5) adds tex.rgb x tex.a. Inferred for
the rest: their programs were not read; "Additive (Soft)" (One OneMinusSrcColor) is drawn as a plain
add, a little brighter where it overlaps something bright.

The game works in gamma space, so the sums above are taken on gamma values (the texture decoded back
with gamma 1/2.2) and the result is turned back to linear (gamma 2.2) before Blender adds it.

Cost (0.1.25). A card adds light and blocks none, so a mesh drawn only with additive materials casts no
shadow (`visible_shadow` off, Renderer Editor's shadow keys dropped): EEVEE then leaves it out of its
shadow maps, which it updates on every sample, instead of evaluating the transparent card there. Its look
is unchanged (a fully transparent surface cast nothing before either).

`studio_add_rgb` is the pure model (tested without Blender); `apply` rebuilds the Blender materials.
"""

from __future__ import annotations

import numpy as np

STUDIO_ADD = "shader forge/main_item_studio_add"
TAG = "kk2b_additive"
GAMMA = 2.2
COLOR_NODES = ("KK2Blender additive colour 1", "KK2Blender additive colour 2", "KK2Blender additive colour 3")
ALPHA_NODE = "KK2Blender additive alpha"


def kind(shader: str | None) -> str | None:
    """"studio_add" for main_item_studio_add, "add" for another additive shader, else None."""
    s = str(shader or "").strip().lower()
    if not s:
        return None
    if s == STUDIO_ADD:
        return "studio_add"
    leaf = s.rsplit("/", 1)[-1]
    if "additive" in s or leaf == "add" or leaf.endswith("_add") or leaf.startswith("add_"):
        return "add"
    return None


def studio_add_rgb(tex, color1, color2=(1, 1, 1), color3=(1, 1, 1), alpha=1.0):
    """The game's main_item_studio_add output (gamma rgb added to the frame) for texture values `tex`
    (..., 3 or 4, gamma 0..1)."""
    t = np.asarray(tex, dtype=np.float64)
    r, g, b = t[..., 0], t[..., 1], t[..., 2]
    red = np.clip(r - np.maximum(g, b) ** 8, 0.0, 1.0)[..., None] * np.asarray(color1, dtype=np.float64)[:3]
    green = np.clip(g - b ** 8, 0.0, 1.0)[..., None] * np.asarray(color2, dtype=np.float64)[:3]
    blue = b[..., None] * np.asarray(color3, dtype=np.float64)[:3]
    return np.maximum(blue, np.maximum(red, green)) * np.asarray(alpha, dtype=np.float64)[..., None]


def plain_add_rgb(tex, color1, alpha=1.0):
    """The plain additive card: tex.rgb x tex.a x colour 1 x alpha (gamma; tex.a 1 when missing)."""
    t = np.asarray(tex, dtype=np.float64)
    a = t[..., 3:4] if t.shape[-1] > 3 else 1.0
    return t[..., :3] * a * np.asarray(color1, dtype=np.float64)[:3] * np.asarray(alpha, dtype=np.float64)[..., None]


def item_colors(state, n: int, base_color, takes_item_colors: bool) -> np.ndarray:
    """(n, 3, 3) colours 1-3 per frame: the item's (Studio colours or the material's own recorded
    values) when the material takes them, else its glTF base colour as colour 1 and white (the
    shader's defaults) for 2 and 3."""
    out = np.ones((n, 3, 3))
    if takes_item_colors and state is not None and "colors" in state:
        c = np.asarray(state["colors"], dtype=np.float64)[:, :3, :3]
        if len(c) == n:
            return np.clip(c, 0.0, None)
        return np.repeat(np.clip(c[:1], 0.0, None), n, axis=0)
    if base_color is not None:
        out[:, 0, :] = np.asarray(base_color, dtype=np.float64)[:3]
    return out


# --- Blender -----------------------------------------------------------------------------------

def _upstream(links, socket, keep):
    for link in links:
        if link.to_socket == socket and link.from_node not in keep:
            keep.add(link.from_node)
            for s in link.from_node.inputs:
                _upstream(links, s, keep)


def build(mat, mode: str, colors: np.ndarray, alpha: np.ndarray, frames=None):
    """Rebuilds `mat` as the additive card: its main image (and whatever maps its UVs) kept, the rest
    replaced by the shader's sum feeding an Emission added to a Transparent BSDF. Colours (n, 3, 3)
    and alpha (n,) are keyed when they change. Returns False when the material has no image."""
    from . import anim
    if mat is None or not mat.use_nodes:
        return False
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    img = next((x for x in nodes if x.type == "TEX_IMAGE" and x.image is not None), None)
    if img is None:
        return False
    keep = {img}
    _upstream(links, img.inputs["Vector"], keep)
    for node in [x for x in nodes if x not in keep]:
        nodes.remove(node)
    x0 = img.location.x + 300

    def node(kind_, x, y, **props):
        n = nodes.new(kind_)
        n.location = (x0 + x, img.location.y + y)
        for k, v in props.items():
            setattr(n, k, v)
        return n

    def math(op, a, b, x, y, clamp=False):
        n = node("ShaderNodeMath", x, y, operation=op, use_clamp=clamp)
        for i, v in enumerate((a, b)):
            if isinstance(v, (int, float)):
                n.inputs[i].default_value = float(v)
            else:
                links.new(v, n.inputs[i])
        return n.outputs[0]

    def vmath(op, a, b, x, y):
        n = node("ShaderNodeVectorMath", x, y, operation=op)
        links.new(a, n.inputs[0])
        if op == "SCALE":
            links.new(b, n.inputs["Scale"])
        else:
            links.new(b, n.inputs[1])
        return n.outputs[0]

    to_gamma = node("ShaderNodeGamma", 0, 0)
    to_gamma.inputs[1].default_value = 1.0 / GAMMA
    links.new(img.outputs["Color"], to_gamma.inputs[0])
    sep = node("ShaderNodeSeparateColor", 180, 0)
    links.new(to_gamma.outputs[0], sep.inputs[0])
    r, g, b = sep.outputs[0], sep.outputs[1], sep.outputs[2]
    rgb_nodes = []
    for i, name in enumerate(COLOR_NODES):
        c = node("ShaderNodeRGB", 360, -300 - 200 * i)
        c.name = c.label = name
        c.outputs[0].default_value = (*[float(v) for v in colors[0, i]], 1.0)
        rgb_nodes.append(c)
    a_node = node("ShaderNodeValue", 360, -900)
    a_node.name = a_node.label = ALPHA_NODE
    a_node.outputs[0].default_value = float(alpha[0])
    if mode == "studio_add":
        red = math("SUBTRACT", r, math("POWER", math("MAXIMUM", g, b, 360, 200), 8.0, 540, 200), 720, 200, clamp=True)
        green = math("SUBTRACT", g, math("POWER", b, 8.0, 540, 0), 720, 0, clamp=True)
        c1 = vmath("SCALE", rgb_nodes[0].outputs[0], red, 900, 200)
        c2 = vmath("SCALE", rgb_nodes[1].outputs[0], green, 900, 0)
        c3 = vmath("SCALE", rgb_nodes[2].outputs[0], b, 900, -200)
        total = vmath("MAXIMUM", c3, vmath("MAXIMUM", c1, c2, 1080, 100), 1260, 0)
    else:
        total = vmath("SCALE", vmath("MULTIPLY", to_gamma.outputs[0], rgb_nodes[0].outputs[0], 900, 0),
                      img.outputs["Alpha"], 1080, 0)
    total = vmath("SCALE", total, a_node.outputs[0], 1440, 0)
    to_linear = node("ShaderNodeGamma", 1620, 0)
    to_linear.inputs[1].default_value = GAMMA
    links.new(total, to_linear.inputs[0])
    emit = node("ShaderNodeEmission", 1800, 0)
    emit.inputs["Strength"].default_value = 1.0
    links.new(to_linear.outputs[0], emit.inputs["Color"])
    transp = node("ShaderNodeBsdfTransparent", 1800, 200)
    add = node("ShaderNodeAddShader", 2000, 100)
    links.new(transp.outputs[0], add.inputs[0])
    links.new(emit.outputs[0], add.inputs[1])
    out = node("ShaderNodeOutputMaterial", 2200, 100)
    links.new(add.outputs[0], out.inputs["Surface"])
    # Blend One One: order-independent, so it stays blended (sorting by origin can't misorder a sum);
    # no depth write; back faces culled as the game's Cull Back; nothing it casts (fully transparent;
    # a mesh drawn only with such cards is left out of the shadows altogether, no_shadows).
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "BLENDED"
    mat.use_backface_culling = True
    if hasattr(mat, "use_transparency_overlap"):
        mat.use_transparency_overlap = True
    if hasattr(mat, "use_transparent_shadow"):
        mat.use_transparent_shadow = True
    for key in ("kk2b_toon", "kk2b_dithered"):
        if key in mat:
            del mat[key]
    mat[TAG] = mode
    if frames is not None and len(frames) == len(alpha):
        curves = None
        for i, rgb in enumerate(rgb_nodes):
            col = colors[:, i, :]
            if np.ptp(col, axis=0).max(initial=0.0) > 1e-5:
                curves = curves or anim.Curves(mat.node_tree, f"{mat.name} additive (KK2Blender)")
                for k in range(3):
                    curves.curve(f'nodes["{rgb.name}"].outputs[0].default_value', k, frames, col[:, k],
                                 group="Item colours")
        if np.ptp(alpha) > 1e-5:
            curves = curves or anim.Curves(mat.node_tree, f"{mat.name} additive (KK2Blender)")
            curves.curve(f'nodes["{ALPHA_NODE}"].outputs[0].default_value', 0, frames, alpha, group="Item Alpha")
    return True


def only_additive(obj) -> bool:
    """Whether every material slot of a mesh holds an additive card."""
    mats = [m for m in getattr(getattr(obj, "data", None), "materials", None) or []]
    return bool(mats) and all(m is not None and m.get(TAG) for m in mats)


def no_shadows(parts) -> int:
    """Meshes drawn only with additive cards cast no shadow (see the module notes): `visible_shadow`
    off and any keyed shadow casting removed. Returns how many."""
    n = 0
    for part in parts:
        if getattr(part, "type", None) != "MESH" or not only_additive(part):
            continue
        ad = part.animation_data
        if ad is not None and ad.action is not None:
            from . import anim
            c = anim.Curves(part, f"{part.name} (KK2Blender)")
            for fc in [fc for fc in c.fcurves if fc.data_path == "visible_shadow"]:
                c.fcurves.remove(fc)
        part.visible_shadow = False
        n += 1
    return n


def apply(parts, glb_materials, state_for, item_alpha_values, driven, frame_start, log=print, item_name=""):
    """Rebuilds every additive material among the item's meshes (by the glb's "kk2b_shader"). Returns
    the names of the materials made additive."""
    from . import item_alpha
    from .staging import _frames, _mesh_materials
    by_name = {}
    for m in glb_materials or []:
        by_name.setdefault(m.get("name", ""), m)
    done = []
    for mat in _mesh_materials(parts):
        if mat.get(TAG):
            continue
        glb = by_name.get(item_alpha.base_name(mat.name))
        if glb is None:
            continue
        extras = glb.get("extras") or {}
        mode = kind(extras.get("kk2b_shader"))
        if mode is None:
            continue
        st = state_for(mat) if state_for is not None else None
        n = len(item_alpha_values) if item_alpha_values is not None else 1
        if st is not None and "colors" in st:
            n = max(n, len(st["colors"]))
        alpha = np.ones(n)
        if item_alpha_values is not None and item_alpha.base_name(mat.name) in (driven or ()):
            a = np.asarray(item_alpha_values, dtype=np.float64)
            alpha = a if len(a) == n else np.full(n, float(a[0]))
        base = (glb.get("pbrMetallicRoughness") or {}).get("baseColorFactor")
        colors = item_colors(st, n, base, bool(extras.get("kk2b_color1")))
        if build(mat, mode, colors, alpha, _frames(n, frame_start)):
            done.append(mat.name)
    if done:
        no_shadows(parts)
        log(f"{item_name}: {len(done)} additive material(s) drawn as the game adds them: {', '.join(done[:4])}")
    return done


def refresh(folder, log=print) -> int:
    """Brings the props of a scene imported by an older add-on to the additive cards (0.1.22): each
    item empty ("kk2b_key") is matched to its scene item and glb. Returns the materials rebuilt."""
    import bpy
    from . import item_alpha, item_state, pose
    from .staging import _material_states
    tracks = folder.scene_tracks
    items = {it.get("key"): it for it in folder.scene.get("items", [])}
    version = (folder.scene.get("exporter") or {}).get("version")
    start = bpy.context.scene.frame_start
    total = 0
    for obj in [o for o in bpy.data.objects if o.type == "EMPTY" and o.get("kk2b_key") is not None]:
        item = items.get(obj.get("kk2b_key"))
        if item is None or not item.get("model") or not (folder.path / item["model"]).exists():
            continue
        glb_mats = item_alpha.glb_materials(folder.path / item["model"])
        if not any(kind((m.get("extras") or {}).get("kk2b_shader")) for m in glb_mats):
            continue
        name = item.get("track")
        if tracks is None or name not in tracks:
            continue
        data = pose.fill_gaps(tracks.full(name))
        parts = [c for c in obj.children_recursive if c.type == "MESH"]
        mat_state = item_state.mat_track(tracks.full(f"{name}:mat")) if f"{name}:mat" in tracks else None
        state_for = _material_states(tracks, item, parts, mat_state, len(data), log)
        total += len(apply(parts, glb_mats, state_for, item_alpha.alpha_per_frame(data, item.get("alpha")),
                           item_alpha.driven_material_names(glb_mats, item_alpha.marks_item_alpha(version)),
                           start, log, item.get("name") or name))
    return total
