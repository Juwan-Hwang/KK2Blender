"""Camera, Studio lights, props and the map: everything in the scene that isn't a character."""

from __future__ import annotations

import math

import bpy
import numpy as np
from mathutils import Matrix

from . import anim, pose, space

# A Unity camera or light points along its local +Z with +Y up; a Blender one along -Z with +Y up.
# After the space conversion the Unity axes sit at Blender local (-X, +Z, -Y) for (+X, +Y, +Z),
# so this fixed rotation lines a Blender camera or light up with them.
UNITY_LOOK = np.array([[-1.0, 0, 0, 0], [0, 0, 1.0, 0], [0, 1.0, 0, 0], [0, 0, 0, 1.0]])

SENSOR_HEIGHT = 24.0


def _frames(n, start):
    return np.arange(n, dtype=np.float64) + start


def _key_transform(curves, frames, m, eps=1e-6):
    loc, quat, scale = space.decompose(m)
    curves.id.rotation_mode = "QUATERNION"
    for i in range(3):
        curves.curve("location", i, frames, loc[:, i], group="Object Transforms", eps=eps)
    for i in range(4):
        curves.curve("rotation_quaternion", i, frames, quat[:, i], group="Object Transforms", eps=eps)
    for i in range(3):
        curves.curve("scale", i, frames, scale[:, i], group="Object Transforms", eps=1e-5)


def _collection(name: str) -> bpy.types.Collection:
    col = bpy.data.collections.get(name)
    if col is None:
        col = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(col)
    return col


def build_camera(tracks, frame_start, collection) -> bpy.types.Object | None:
    if tracks is None or "camera" not in tracks:
        return None
    data = pose.fill_gaps(tracks.full("camera"))
    n = len(data)
    cam_data = bpy.data.cameras.new("Studio Camera")
    cam_data.sensor_fit = "VERTICAL"
    cam_data.sensor_height = SENSOR_HEIGHT
    obj = bpy.data.objects.new("Studio Camera", cam_data)
    collection.objects.link(obj)
    frames = _frames(n, frame_start)

    m = space.unity_to_blender(space.rows_to_matrices(data[:, :12])) @ UNITY_LOOK
    _key_transform(anim.Curves(obj, "Studio Camera (KK2Blender)"), frames, m)

    fov = np.radians(np.clip(data[:, 12], 1e-3, 179.0))
    lens = (SENSOR_HEIGHT / 2.0) / np.tan(fov / 2.0)
    cam_data.lens = float(lens[0])
    cam_data.clip_start = float(max(np.nanmin(data[:, 13]), 1e-4))
    cam_data.clip_end = float(np.nanmax(data[:, 14]))
    curves = anim.Curves(cam_data, "Studio Camera lens (KK2Blender)")
    curves.curve("lens", 0, frames, lens, group="Lens", eps=1e-4)
    if np.nanmax(data[:, 15]) > 0.5:
        cam_data.type = "ORTHO"
        cam_data.ortho_scale = float(data[0, 16] * 2.0)
    bpy.context.scene.camera = obj
    return obj


def srgb_to_linear(c):
    c = np.clip(np.asarray(c, dtype=np.float64), 0.0, None)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


from .toon_lights import light_power, lights_only_characters, point_radius  # noqa: E402,F401  (pure; tested without Blender)


def build_lights(tracks, frame_start, collection, which=("studio_light", "camera"), factor=1.0, shadows=True):
    """Unity lights as Blender lights. `which` picks owners: studio_light (lights added in Studio),
    camera (Studio's character light), map (the map's own), other. Colour, power (on/off), spot angle,
    range and shadow on/off follow the bake per frame. `shadows` False (Studio's shadow switch off)
    makes none cast shadows."""
    from . import item_state
    if tracks is None:
        return []
    info = tracks.header.get("lights", {})
    made = []
    for name, meta in info.items():
        owner = meta.get("owner")
        if item_state.is_chara_light(meta):
            owner = "camera"
        if owner not in which or name not in tracks or lights_only_characters(meta):
            continue
        data = pose.fill_gaps(tracks.full(name))
        n = len(data)
        kind = meta.get("type", "point")
        btype = {"directional": "SUN", "spot": "SPOT", "point": "POINT"}.get(kind, "POINT")
        ld = bpy.data.lights.new(f"{meta.get('name', name)}", btype)
        obj = bpy.data.objects.new(ld.name, ld)
        obj["kk2b_owner"] = owner or ""
        collection.objects.link(obj)
        frames = _frames(n, frame_start)
        m = space.unity_to_blender(space.rows_to_matrices(data[:, :12])) @ UNITY_LOOK
        _key_transform(anim.Curves(obj, f"{ld.name} (KK2Blender)"), frames, m)
        lin = srgb_to_linear(np.nan_to_num(data[:, 12:15]))   # Blender's light colour is linear
        ld.color = tuple(float(c) for c in lin[0])
        power = np.array([light_power(kind, i, r, factor) for i, r in zip(data[:, 15], data[:, 16])])
        power = power * (np.nan_to_num(data[:, 18]) > 0.5)
        lc = anim.Curves(ld, f"{ld.name} light (KK2Blender)")
        ld.energy = float(power[0])
        lc.curve("energy", 0, frames, power, group="Light")
        if btype == "SUN":
            ld.angle = math.radians(2.0)
        else:
            ld.shadow_soft_size = 0.05
            # Unity's range is where a point or spot light stops; EEVEE's custom distance does the same.
            rng = np.clip(np.nan_to_num(data[:, 16], nan=10.0), 0.01, None)
            if hasattr(ld, "use_custom_distance"):
                ld.use_custom_distance = True
                ld.cutoff_distance = float(rng[0])
                lc.curve("cutoff_distance", 0, frames, rng, group="Light", eps=1e-4)
            if btype == "POINT":
                # Unity's point light falls off as 1 / (1 + 25 d^2 / range^2) = R^2 / (d^2 + R^2) with
                # R = range / 5; a Blender point light of radius R with soft falloff reads P / (4 pi^2
                # (d^2 + R^2)) (measured in EEVEE, bpy 5.2), so with light_power's watts it draws the
                # game's light at every distance instead of an inverse square that blows up next to it
                radius = point_radius(rng)
                ld.shadow_soft_size = float(radius[0])
                if hasattr(ld, "use_soft_falloff"):
                    ld.use_soft_falloff = True
                lc.curve("shadow_soft_size", 0, frames, radius, group="Light", eps=1e-4)
            if btype == "SPOT":
                spot = np.radians(np.clip(np.nan_to_num(data[:, 17], nan=30.0), 1, 179))
                ld.spot_size = float(spot[0])
                ld.spot_blend = 0.15
                lc.curve("spot_size", 0, frames, spot, group="Light", eps=1e-5)
        for i in range(3):
            lc.curve("color", i, frames, lin[:, i], group="Light")
        shadow = item_state.light_shadow(data) & bool(shadows)
        if btype == "SUN":
            # Studio's directional lights draw no shadows in Blender (0.1.19): the PA-15 night forest is
            # evenly lit in the game though its light comes in low under the trees' canopy, and with
            # the canopy's shadow it went near black (inferred: Unity's shadow distance and cascades
            # don't reach most of a Studio map; not confirmed in the game)
            shadow = np.zeros_like(shadow)
        ld.use_shadow = bool(shadow[0])
        if shadow.any() and not shadow.all():
            lc.curve("use_shadow", 0, frames, shadow.astype(float), group="Light", interpolation="CONSTANT")
        made.append(obj)
    return made


from .rigs import RIG_SHAPE_BUNDLE, rig_markers  # noqa: E402,F401  (kept here for callers)


def build_items(folder, frame_start, collection, hide_rig_markers=True, log=print, toon_globals=None,
                exact_subframes=False):
    """Props: an empty per item keyed with its baked transform and visibility (named after the item and
    carrying its game asset), with the item's glb meshes under it. Each mesh follows its own renderer's
    visibility, and the item's Studio colours, emission, light cancel and line (item_state.py)."""
    from . import item_alpha, item_state
    tracks = folder.scene_tracks
    made = []
    markers = rig_markers(folder) if hide_rig_markers else set()
    effects = dict(folder.scene.get("effects") or {})
    if toon_globals and "line_width" in toon_globals and len(toon_globals["line_width"]) > 1:
        effects["line_width"] = np.asarray(toon_globals["line_width"])  # per frame (exporter 0.1.8)
    effect_items = []
    skin_stats = {}
    for item in folder.scene.get("items", []):
        name = item.get("track")
        if tracks is None or name not in tracks:
            continue
        data = pose.fill_gaps(tracks.full(name))
        obj = bpy.data.objects.new(item.get("name") or name, None)
        obj.empty_display_type = "CUBE"
        obj.empty_display_size = 0.1
        obj["kk2b_item"] = f"{item.get('group')}/{item.get('category')}/{item.get('no')}"
        obj["kk2b_key"] = item.get("key", -1)
        asset = item.get("asset") or {}
        if asset:
            obj["kk2b_bundle"] = asset.get("bundle", "")
            obj["kk2b_file"] = asset.get("file", "")
        collection.objects.link(obj)
        model = item.get("model")
        alpha_hide = None
        parts = []
        glb_mats = []
        mat_state = item_state.mat_track(tracks.full(f"{name}:mat")) if f"{name}:mat" in tracks else None
        if model and (folder.path / model).exists():
            from . import toon
            glb_mats = item_alpha.glb_materials(folder.path / model)
            parts = _attach_model(obj, folder.path / model, collection)
            try:
                alpha_hide = _apply_item_alpha(folder, item, data, parts, frame_start)
            except Exception as e:  # never lose the scene over the item's alpha
                log(f"{item.get('name')}: item alpha not applied: {e}")
            state_for = _material_states(tracks, item, parts, mat_state, len(data), log)
            try:
                _apply_item_colors(parts, state_for, frame_start)
                _apply_texture_transform(parts, state_for, frame_start)
            except Exception as e:
                log(f"{item.get('name')}: item colours not applied: {e}")
            for part in parts:
                if part.type == "MESH":
                    for m in part.data.materials:
                        toon.apply(m)
            # Blended item materials draw dithered: EEVEE sorts blended surfaces by object origin and
            # a character's origin can lie anywhere (sorting.py).
            from . import sorting
            sorting.dither(m for part in parts if part.type == "MESH" for m in part.data.materials)
            try:
                _apply_light_cancel(parts, state_for, frame_start)
                _apply_shadow_tint(parts, state_for, toon_globals, frame_start)
                _apply_item_outline(parts, state_for, effects, frame_start)
            except Exception as e:
                log(f"{item.get('name')}: light cancel / shadow tint / outline not applied: {e}")
            try:
                # Additive shaders (Studio's glow cards): rebuilt last, replacing the toon surface.
                from . import item_additive
                version = (folder.scene.get("exporter") or {}).get("version")
                item_additive.apply(parts, glb_mats, state_for, item_alpha.alpha_per_frame(data, item.get("alpha")),
                                    item_alpha.driven_material_names(glb_mats, item_alpha.marks_item_alpha(version)),
                                    frame_start, log, item.get("name") or name)
            except Exception as e:
                log(f"{item.get('name')}: additive materials not applied: {e}")
            try:
                _apply_item_skins(folder, item, name, parts, frame_start, exact_subframes, skin_stats)
            except Exception as e:  # an animated prop's motion is a nicety; never lose the scene over it
                log(f"{item.get('name')}: skinned motion not applied: {e}")
        frames = _frames(len(data), frame_start)
        m = space.unity_to_blender(space.rows_to_matrices(data[:, :12]))
        curves = anim.Curves(obj, f"{obj.name} (KK2Blender)")
        _key_transform(curves, frames, m)
        screen_effect = item_state.is_screen_effect(item, glb_mats)
        if item.get("key") in markers or screen_effect:
            # A rig handle or a screen-space effect's carrier mesh: kept (a handle carries the rig's
            # motion) but hidden; unhide it in the outliner.
            obj["kk2b_rig_marker" if not screen_effect else "kk2b_screen_effect"] = True
            if screen_effect:
                effect_items.append(item.get("name") or name)
            for o in [obj] + list(obj.children_recursive):
                o.hide_render = True
                o.hide_viewport = True
            made.append(obj)
            continue
        hidden = np.nan_to_num(data[:, 12]) < 0.5
        if alpha_hide is not None:
            # Every material of the item follows its Alpha, and the Alpha is 0: the game draws nothing.
            hidden = hidden | alpha_hide
        if hidden.any():
            fh = hidden.astype(float)
            curves.curve("hide_render", 0, frames, fh, group="Visibility", interpolation="CONSTANT")
            curves.curve("hide_viewport", 0, frames, fh, group="Visibility", interpolation="CONSTANT")
        # Hiding the empty doesn't hide its children: each mesh is keyed with the item's frames and its
        # own renderer's (an option-hidden part of the item, a renderer a plugin switched off).
        vis = tracks.full(f"{name}:vis") if f"{name}:vis" in tracks else None
        if f"{name}:shadow" in tracks:
            _apply_part_shadows(parts, tracks.full(f"{name}:shadow"), frames)
        for part in parts:
            ph = item_state.part_hidden(hidden, vis, item_state.renderer_index(part), part.get("kk2b_active"))
            if not ph.any():
                continue
            if ph.all():
                part.hide_render = part.hide_viewport = True
                continue
            pc = anim.Curves(part, f"{part.name} (KK2Blender)")
            pc.curve("hide_render", 0, frames, ph.astype(float), group="Visibility", interpolation="CONSTANT")
            pc.curve("hide_viewport", 0, frames, ph.astype(float), group="Visibility", interpolation="CONSTANT")
        made.append(obj)
    if skin_stats:
        log(f"animated props: point caches on {skin_stats['meshes']} meshes, {skin_stats['bytes'] / 2**20:.0f} MB "
            f"(each pose stored once; {skin_stats['full'] / 2**20:.0f} MB with one sample per frame)")
    if effect_items:
        log(f"hid {len(effect_items)} screen-effect items (their mesh only carries a camera effect): "
            f"{', '.join(effect_items[:6])}")
    return made


def _mesh_materials(parts):
    seen, out = set(), []
    for part in parts:
        if part.type != "MESH":
            continue
        for m in part.data.materials:
            if m is not None and m.name not in seen:
                seen.add(m.name)
                out.append(m)
    return out


def _feeding(links, socket):
    return next((x for x in links if x.to_socket == socket), None)


def _material_states(tracks, item, parts, mat_state, n, log):
    """state_for(material) -> the item's look as that material saw it per frame (item_state.override_state):
    its own recorded values (exporter 0.1.8: Studio's settings and Material Editor's edits) where the
    bake has them, else the item's Studio settings."""
    from . import item_alpha, item_state
    header = tracks.header.get("materials", {}) if tracks is not None else {}
    renderer_of = {}
    for part in parts:
        if part.type == "MESH":
            ri = item_state.renderer_index(part)
            for m in part.data.materials:
                if m is not None:
                    renderer_of.setdefault(m.name, ri)
    cache = {}
    swapped = set()

    def state_for(mat):
        if mat.name in cache:
            return cache[mat.name]
        ch = item_state.item_material_channel(header, item.get("key"), renderer_of.get(mat.name), item_alpha.base_name(mat.name))
        st = mat_state
        if ch is not None and ch in tracks:
            values = item_state.material_values(header[ch], tracks.full(ch))
            st = item_state.override_state(mat_state, values, n)
            swapped.update(item_state.texture_swapped({k: v for k, v in values.items() if k in header[ch].get("textures", [])}))
            if swapped:
                log(f"{item.get('name')}: textures changed during the clip ({', '.join(sorted(swapped))}); the prop keeps the one at export")
        cache[mat.name] = st
        return st
    return state_for


def _apply_item_colors(parts, state_for, frame_start):
    """Studio's colour 1 and emission as they change during the clip. The glb's texture is tinted with
    the colours at export (material extras "kk2b_tint"); a multiply by now/then follows colour 1 where
    the material takes it ("kk2b_color1"); emission colour x power is keyed on the emission input."""
    from . import item_state
    for mat in _mesh_materials(parts):
        st = state_for(mat)
        if st is None or not mat.use_nodes:
            continue
        n = len(st["colors"])
        frames = _frames(n, frame_start)
        emission = item_state.emission_rgb(st)
        nodes, links = mat.node_tree.nodes, mat.node_tree.links
        bsdf = next((x for x in nodes if x.type == "BSDF_PRINCIPLED"), None)
        if bsdf is None:
            continue
        if mat.get("kk2b_color1"):
            ratio = item_state.tint_ratio(st["colors"][:, 0, :], list(mat.get("kk2b_tint") or []) or None)
            if ratio is not None and nodes.get("KK2Blender item colour") is None:
                base = bsdf.inputs["Base Color"]
                mix = nodes.new("ShaderNodeMix")
                mix.name = mix.label = "KK2Blender item colour"
                mix.data_type, mix.blend_type = "RGBA", "MULTIPLY"
                mix.inputs[0].default_value = 1.0
                mix.location = (bsdf.location.x - 220, bsdf.location.y + 200)
                link = _feeding(links, base)
                if link is not None:
                    links.new(link.from_socket, mix.inputs[6])
                else:
                    mix.inputs[6].default_value = base.default_value
                links.new(mix.outputs[2], base)
                mix.inputs[7].default_value = (*ratio[0], 1.0)
                c = anim.Curves(mat.node_tree, f"{mat.name} colours (KK2Blender)")
                for i in range(3):
                    c.curve(f'nodes["{mix.name}"].inputs[7].default_value', i, frames, ratio[:, i], group="Item colours")
        if mat.get("kk2b_emission") and item_state.changes(emission) and nodes.get("KK2Blender item emission") is None:
            target = bsdf.inputs.get("Emission Color") or bsdf.inputs.get("Emission")
            if target is None:
                continue
            rgb = nodes.new("ShaderNodeRGB")
            rgb.name = rgb.label = "KK2Blender item emission"
            rgb.location = (bsdf.location.x - 220, bsdf.location.y - 200)
            rgb.outputs[0].default_value = (*np.clip(emission[0], 0, 1), 1.0)
            links.new(rgb.outputs[0], target)
            if "Emission Strength" in bsdf.inputs:
                bsdf.inputs["Emission Strength"].default_value = 1.0
            c = anim.Curves(mat.node_tree, f"{mat.name} colours (KK2Blender)")
            for i in range(3):
                c.curve(f'nodes["{rgb.name}"].outputs[0].default_value', i, frames, emission[:, i], group="Item emission")


def _apply_texture_transform(parts, state_for, frame_start):
    """The main texture's offset and scale as Material Editor or a plugin moves them (Unity's
    uv * scale + offset), on the image nodes' coordinates."""
    from . import item_state
    for mat in _mesh_materials(parts):
        st = state_for(mat)
        mt = st.get("main_tex") if st is not None else None
        if mt is None or not mat.use_nodes or not item_state.changes(mt[:, 1:5]):
            continue
        nodes, links = mat.node_tree.nodes, mat.node_tree.links
        frames = _frames(len(mt), frame_start)
        for img in [x for x in nodes if x.type == "TEX_IMAGE"]:
            mapping = nodes.new("ShaderNodeMapping")
            mapping.label = "KK2Blender texture offset"
            coord = nodes.new("ShaderNodeTexCoord")
            old = _feeding(links, img.inputs["Vector"])
            links.new(old.from_socket if old is not None else coord.outputs["UV"], mapping.inputs["Vector"])
            links.new(mapping.outputs["Vector"], img.inputs["Vector"])
            c = anim.Curves(mat.node_tree, f"{mat.name} colours (KK2Blender)")
            # glTF flips V (v' = 1 - v): Unity's v*s + o becomes 1 - ((1 - v')*s + o) = v'*s + (1 - s - o).
            loc_y = 1.0 - mt[:, 4] - mt[:, 2]
            c.curve(f'nodes["{mapping.name}"].inputs["Location"].default_value', 0, frames, mt[:, 1], group="Texture offset")
            c.curve(f'nodes["{mapping.name}"].inputs["Location"].default_value', 1, frames, loc_y, group="Texture offset")
            c.curve(f'nodes["{mapping.name}"].inputs["Scale"].default_value', 0, frames, mt[:, 3], group="Texture offset")
            c.curve(f'nodes["{mapping.name}"].inputs["Scale"].default_value', 1, frames, mt[:, 4], group="Texture offset")
            break


def _apply_part_shadows(parts, shadow_track, frames):
    """Renderer Editor's shadow casting per renderer: Blender's object shadow visibility per frame; a
    renderer set to shadows only is hidden from the camera but casts."""
    from . import item_additive, item_state, look
    t = np.asarray(shadow_track, dtype=np.float64)
    for part in parts:
        ri = item_state.renderer_index(part)
        if part.type != "MESH" or ri is None or t.ndim != 2 or ri >= t.shape[1]:
            continue
        if item_additive.only_additive(part):
            continue  # an additive card casts nothing (item_additive.no_shadows)
        casts, only = look.shadow_modes(t[:, ri])
        if casts.all() and not only.any():
            continue
        part.visible_shadow = bool(casts[0])
        c = anim.Curves(part, f"{part.name} (KK2Blender)")
        c.curve("visible_shadow", 0, frames, casts.astype(float), group="Shadows", interpolation="CONSTANT")
        if only.any():
            part.visible_camera = not bool(only[0])
            c.curve("visible_camera", 0, frames, (~only).astype(float), group="Shadows", interpolation="CONSTANT")


TOON_SHADOW = 0.72
# KK's maker light (KKBP's defaults), for exports that don't carry the scene's ambient shadow.
DEFAULT_AMBIENT = (0.15, 0.15, 0.15)
DEFAULT_AMBIENT_STRENGTH = 0.15


def _apply_light_cancel(parts, state_for, frame_start):
    """Studio's Light Cancel: 1 draws the item's colour unlit. The toon group's shadow floor goes from
    its usual value to 1 (no shading) with it, keyed when the Timeline changes it."""
    from . import toon
    for mat in _mesh_materials(parts):
        if not mat.use_nodes or not mat.get("kk2b_light_cancel_prop"):
            continue
        st = state_for(mat)
        values = np.clip(st["light_cancel"], 0.0, 1.0) if st is not None else np.array([float(mat.get("kk2b_light_cancel", 0.0))])
        if np.all(values <= 1e-4):
            continue
        group = next((x for x in mat.node_tree.nodes if x.type == "GROUP" and x.node_tree is not None
                      and x.node_tree.name.startswith(toon.GROUP)), None)
        if group is None:
            continue
        floor = TOON_SHADOW + (1.0 - TOON_SHADOW) * values
        group.inputs["Shadow"].default_value = float(floor[0])
        if len(values) > 1 and np.ptp(values) > 1e-4:
            anim.Curves(mat.node_tree, f"{mat.name} colours (KK2Blender)").curve(
                f'nodes["{group.name}"].inputs[1].default_value', 0, _frames(len(values), frame_start), floor, group="Light cancel")


def _apply_shadow_tint(parts, state_for, toon_globals, frame_start):
    """KK's shadow colour (item colour 7, `_ShadowColor`) with the scene's ambient shadow tints the toon
    group's shaded side (look.shadow_tint, KKBP's model of the game's shaders); light cancel lifts it."""
    from . import look, toon
    g = toon_globals or {}
    amb = np.asarray(g.get("ambient", [DEFAULT_AMBIENT]), dtype=np.float64)
    strength = np.asarray(g.get("ambient_strength", [DEFAULT_AMBIENT_STRENGTH]), dtype=np.float64)
    for mat in _mesh_materials(parts):
        st = state_for(mat)
        if st is None or not mat.use_nodes:
            continue
        group = next((x for x in mat.node_tree.nodes if x.type == "GROUP" and x.node_tree is not None
                      and x.node_tree.name == toon.GROUP), None)
        if group is None or "Shadow Tint" not in group.inputs:
            continue
        sc = st["colors"][:, 6, :3]
        n = len(sc)
        a = amb if len(amb) == n else np.repeat(amb[:1], n, axis=0)
        s = strength if len(strength) == n else np.repeat(strength[:1], n)
        tint = look.shadow_tint(sc, a, s)
        lc = np.clip(st["light_cancel"], 0, 1)[:, None] if mat.get("kk2b_light_cancel_prop") else 0.0
        tint = tint + (1.0 - tint) * lc
        if np.all(np.abs(tint - 1.0) < 1e-4):
            continue
        group.inputs["Shadow Tint"].default_value = (*tint[0], 1.0)
        if look.changes(tint):
            c = anim.Curves(mat.node_tree, f"{mat.name} colours (KK2Blender)")
            for i in range(3):
                c.curve(f'nodes["{group.name}"].inputs[3].default_value', i, _frames(n, frame_start), tint[:, i], group="Shadow tint")


OUTLINE_MOD = "KK2Blender outline"


def _outline_material(color):
    name = "KK2Blender item outline %02x%02x%02x" % tuple(int(np.clip(c, 0, 1) * 255) for c in color[:3])
    mat = bpy.data.materials.get(name)
    if mat is not None:
        return mat
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    mat.use_backface_culling = True
    nodes = mat.node_tree.nodes
    for x in list(nodes):
        nodes.remove(x)
    emit = nodes.new("ShaderNodeEmission")
    emit.inputs["Color"].default_value = (*[float(c) for c in color[:3]], 1.0)
    out = nodes.new("ShaderNodeOutputMaterial")
    mat.node_tree.links.new(emit.outputs[0], out.inputs["Surface"])
    return mat


def _apply_item_outline(parts, state_for, effects, frame_start):
    """KK's item shaders draw an outline (line colour and width per item, scaled by the scene's global
    line width); here an inverted hull, as KKBP outlines characters: a Solidify shell with flipped
    normals drawn in the line colour with backface culling."""
    from . import item_state
    global_width = (effects or {}).get("line_width", 0.5)
    for part in parts:
        if part.type != "MESH" or part.modifiers.get(OUTLINE_MOD) is not None:
            continue
        mats = [m for m in part.data.materials if m is not None and m.get("kk2b_line")]
        if not mats:
            continue
        mat_state = state_for(mats[0])
        if mat_state is not None:
            width, color = mat_state["line_width"], mat_state["line_color"][0]
        else:
            width = np.array([float(mats[0].get("kk2b_line_width", 1.0))])
            color = list(mats[0].get("kk2b_line_color") or [0, 0, 0, 1])
        thickness = item_state.outline_thickness(width, global_width)
        if np.all(thickness <= 1e-6):
            continue
        outline = _outline_material(color)
        part.data.materials.append(outline)
        mod = part.modifiers.new(OUTLINE_MOD, "SOLIDIFY")
        mod.use_flip_normals = True
        mod.use_rim = False
        mod.offset = 1.0
        mod.material_offset = len(part.data.materials) - 1
        mod.thickness = float(thickness[0])
        if len(thickness) > 1 and np.ptp(thickness) > 1e-7:
            anim.Curves(part, f"{part.name} (KK2Blender)").curve(
                f'modifiers["{OUTLINE_MOD}"].thickness', 0, _frames(len(thickness), frame_start), thickness, group="Outline")


def _apply_item_alpha(folder, item, data, parts, frame_start):
    """Studio's item Alpha: multiplies it into the materials that follow it (keyed per frame when the
    Timeline animates it) and returns the frames on which the whole item is invisible, or None."""
    from . import item_alpha
    version = (folder.scene.get("exporter") or {}).get("version")
    glb = folder.path / item.get("model")
    driven = item_alpha.driven_material_names(item_alpha.glb_materials(glb), item_alpha.marks_item_alpha(version))
    if not driven:
        return None
    alpha = item_alpha.alpha_per_frame(data, item.get("alpha"))
    mats = []
    for part in parts:
        if part.type == "MESH":
            mats.extend(m for m in part.data.materials if m is not None)
    hide, fade = item_alpha.plan(alpha, [m.name for m in mats], driven)
    if fade is not None:
        frames = _frames(len(fade), frame_start)
        done = set()
        for m in mats:
            if m.name in done or item_alpha.base_name(m.name) not in driven:
                continue
            done.add(m.name)
            _fade_material(m, fade, frames)
    return hide


def _fade_material(mat, fade, frames):
    """Multiplies the Principled BSDF's alpha by the item's Alpha (before toon.apply, which keeps it)."""
    from . import item_alpha
    if not mat.use_nodes:
        return
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = next((x for x in nodes if x.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None or bsdf.inputs.get("Alpha") is None or nodes.get(item_alpha.NODE_NAME) is not None:
        return
    alpha = bsdf.inputs["Alpha"]
    mul = nodes.new("ShaderNodeMath")
    mul.name = mul.label = item_alpha.NODE_NAME
    mul.operation = "MULTIPLY"
    mul.location = (bsdf.location.x - 200, bsdf.location.y - 300)
    link = next((x for x in links if x.to_socket == alpha), None)
    if link is not None:
        links.new(link.from_socket, mul.inputs[0])
    else:
        mul.inputs[0].default_value = alpha.default_value
    links.new(mul.outputs[0], alpha)
    values = np.asarray(fade, dtype=np.float64)
    mul.inputs[1].default_value = float(values[0])
    if np.any(np.abs(values - values[0]) > 1e-6):
        curves = anim.Curves(mat.node_tree, f"{mat.name} alpha (KK2Blender)")
        curves.curve(f'nodes["{item_alpha.NODE_NAME}"].inputs[1].default_value', 0, frames, values, group="Item Alpha")
    if getattr(mat, "surface_render_method", None) not in (None, "BLENDED", "DITHERED"):
        mat.surface_render_method = "DITHERED"


def _point_attr(mesh, *names):
    for n in names:
        a = mesh.attributes.get(n)
        if a is not None and a.domain == "POINT":
            vals = np.zeros(len(mesh.vertices), dtype=np.float64)
            a.data.foreach_get("value", vals)
            return np.rint(vals).astype(np.int64)
    return None


def _apply_item_skins(folder, item, track, parts, frame_start, exact_subframes=False, stats=None):
    """Animated props (their own skeleton or Animator): the bake carries every skinned vertex every
    frame ("<item>:skin:<n>"); played back as a point cache on the prop's matching mesh. The channel
    is streamed into the cache a block of frames at a time and each distinct pose is stored once
    (pointcache.py): a long clip's prop channel can be tens of gigabytes decoded."""
    tracks = folder.scene_tracks
    if tracks is None:
        return
    from . import pointcache
    cache_dir = folder.path / "blender_cache"
    for part in parts:
        if part.type != "MESH":
            continue
        me = part.data
        ordinal = _point_attr(me, "_KK_MESH", "KK_MESH")
        index = _point_attr(me, "_KK_VERTEX", "KK_VERTEX")
        if ordinal is None or index is None or len(ordinal) == 0:
            continue
        name = f"{track}:skin:{int(ordinal[0])}"
        if name not in tracks:
            continue
        if index.max() >= tracks.channels[name].width // 3:
            continue
        path, slot, linear = pointcache.write_cache(
            lambda name=name: tracks.iter_bits(name), lambda rows, frames, index=index: skin_positions(rows, index),
            cache_dir, f"{bpy.path.clean_name(part.name)}_{item.get('key')}.pc2", tracks.frame_count,
            float(frame_start), exact_subframes)
        mod = part.modifiers.new("KK2Blender motion", "MESH_CACHE")
        mod.cache_format = "PC2"
        mod.filepath = str(path)
        mod.frame_start = float(frame_start)
        play_cache(part, mod, slot, linear, frame_start)
        if stats is not None:
            stats["meshes"] = stats.get("meshes", 0) + 1
            stats["bytes"] = stats.get("bytes", 0) + path.stat().st_size
            stats["full"] = stats.get("full", 0) + 32 + len(slot) * len(index) * 12


def skin_positions(rows, index):
    """A prop's baked skin rows (frames, vertices * 3, glTF space) to its mesh's vertex positions:
    the vertices `index` picks, glTF (Y up) to Blender (Z up) the way the glTF importer converts the
    mesh itself."""
    g = np.asarray(rows).reshape(len(rows), -1, 3)[:, index, :]
    return np.stack([g[..., 0], -g[..., 2], g[..., 1]], axis=-1).astype(np.float32)


def play_cache(obj, mod, slot, linear, frame_start):
    """A deduplicated cache (pointcache.py) plays each frame's sample through a keyed eval_frame; a
    cache with one sample per frame plays by scene frame as before."""
    from . import pointcache
    if pointcache.identity(slot):
        return
    mod.play_mode = "CUSTOM"
    mod.time_mode = "FRAME"
    idx, values, lin = pointcache.eval_keys(slot, linear)
    anim.Curves(obj, f"{obj.name} (KK2Blender)").keys(f'modifiers["{mod.name}"].eval_frame', 0,
                                                       idx.astype(np.float64) + frame_start, values, lin,
                                                       group="Point cache")


def _attach_model(empty, path, collection):
    """Imports a prop's .glb (written in the item's own space) and parents it under the item's empty,
    so it follows the item's baked transform."""
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(path))
    new = [o for o in bpy.data.objects if o not in before]
    for o in new:
        for c in list(o.users_collection):
            c.objects.unlink(o)
        collection.objects.link(o)
        if o.parent is None:
            basis = o.matrix_basis.copy()
            o.parent = empty
            o.matrix_parent_inverse.identity()
            o.matrix_basis = basis
    if new:
        empty.empty_display_size = 0.02
    return new


def link_map(folder, collection, log):
    """Links the scene's map from a kkbp-maps library, when one is installed and has it."""
    info = folder.scene.get("map")
    if not info:
        return None
    name = info.get("name")
    libs = bpy.context.preferences.filepaths.asset_libraries
    candidates = []
    for lib in libs:
        from pathlib import Path
        root = Path(bpy.path.abspath(lib.path))
        if root.is_dir():
            candidates += [p for p in root.rglob("*.blend") if name and name.lower() in p.stem.lower()]
    if not candidates:
        log(f"map '{name}' (no {info.get('no')}): no kkbp-maps library entry found; the scene has no map")
        return None
    path = str(candidates[0])
    with bpy.data.libraries.load(path, link=True) as (src, dst):
        dst.collections = [c for c in src.collections if name.lower() in c.lower()][:1] or src.collections[:1]
    linked = None
    for col in dst.collections:
        inst = bpy.data.objects.new(f"Map {name}", None)
        inst.instance_type = "COLLECTION"
        inst.instance_collection = col
        collection.objects.link(inst)
        tracks = folder.scene_tracks
        if tracks is not None and "map" in tracks:
            m = space.unity_to_blender(space.rows_to_matrices(pose.fill_gaps(tracks.full("map"))[:1, :12]))[0]
            inst.matrix_world = Matrix(m.tolist())
        linked = inst
    log(f"map '{name}' linked from {path}")
    return linked


def _matrix_rows_to_blender(rows) -> Matrix:
    return Matrix(space.unity_to_blender(space.rows_to_matrices(np.asarray(rows, dtype=np.float64)[None]))[0].tolist())


def apply_depth_of_field(camera, folder, frame_start):
    """Studio focuses its depth of field on the point its camera orbits; the camera keeps that
    distance per frame. The f-stop is mapped from Studio's aperture to look about as soft."""
    dof = (folder.scene.get("effects") or {}).get("dof") or {}
    tracks = folder.scene_tracks
    if camera is None or not dof.get("enable") or tracks is None or "camera_target" not in tracks:
        return
    data = pose.fill_gaps(tracks.full("camera_target"))
    cam = camera.data
    cam.dof.use_dof = True
    aperture = float(dof.get("aperture", 0.5))
    cam.dof.aperture_fstop = float(np.clip(2.8 / max(aperture, 0.05), 0.7, 32.0))
    distance = np.maximum(data[:, 3], 0.05)
    cam.dof.focus_distance = float(distance[0])
    anim.Curves(cam, "Studio Camera lens (KK2Blender)").curve(
        "dof.focus_distance", 0, _frames(len(data), frame_start), distance, group="Lens", eps=1e-4)


def build_studio_cameras(folder, frame_start, collection, lens):
    """The camera objects placed in Studio, and its saved camera views, as Blender cameras; the
    render camera stays the baked Studio view."""
    made = []
    tracks = folder.scene_tracks
    for info in folder.scene.get("studio_cameras", []):
        name = info.get("track")
        if tracks is None or name not in tracks:
            continue
        data = pose.fill_gaps(tracks.full(name))
        cd = bpy.data.cameras.new(info.get("name") or name)
        cd.sensor_fit, cd.sensor_height, cd.lens = "VERTICAL", SENSOR_HEIGHT, lens
        obj = bpy.data.objects.new(cd.name, cd)
        collection.objects.link(obj)
        m = space.unity_to_blender(space.rows_to_matrices(data[:, :12])) @ UNITY_LOOK
        curves = anim.Curves(obj, f"{obj.name} (KK2Blender)")
        frames = _frames(len(data), frame_start)
        _key_transform(curves, frames, m)
        hidden = (np.nan_to_num(data[:, 12]) < 0.5).astype(float)
        if hidden.any():
            curves.curve("hide_viewport", 0, frames, hidden, group="Visibility", interpolation="CONSTANT")
        made.append(obj)
    views = folder.scene.get("saved_views", [])
    if views:
        col = bpy.data.collections.new("Saved views")
        collection.children.link(col)
        for v in views:
            cd = bpy.data.cameras.new(f"Studio view {v['index'] + 1}")
            cd.sensor_fit, cd.sensor_height = "VERTICAL", SENSOR_HEIGHT
            cd.lens = float((SENSOR_HEIGHT / 2.0) / math.tan(math.radians(np.clip(v.get("fov", 23.0), 1, 179)) / 2.0))
            cd.dof.focus_distance = float(v.get("distance", 10.0))
            obj = bpy.data.objects.new(cd.name, cd)
            col.objects.link(obj)
            obj.matrix_world = _matrix_rows_to_blender(v["matrix"]) @ Matrix(UNITY_LOOK.tolist())
            made.append(obj)
    return made


def _lightmap_material(mat):
    """A map material with a baked lightmap: Unity draws it as albedo × lightmap, unlit. Here the
    same product goes to emission and the surface takes no other light. The lightmap holds Unity's
    RGBM (colour × alpha × 5, in gamma space), decoded in the node tree."""
    if mat is None or not mat.use_nodes:
        return
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        return
    # The glTF importer puts the occlusion image (our lightmap, on the second UV set) into its
    # settings group; find the image node that isn't the base colour's.
    base_link = next((l for l in links if l.to_socket == bsdf.inputs["Base Color"]), None)
    base_image = base_link.from_node if base_link is not None else None
    lightmap = next((n for n in nodes if n.type == "TEX_IMAGE" and n != base_image), None)
    if lightmap is None:
        return
    for l in list(lightmap.outputs[0].links) + list(lightmap.outputs[1].links):
        links.remove(l)
    if lightmap.image is not None:
        lightmap.image.colorspace_settings.name = "Non-Color"
    # rgb * a * 5, then to linear (gamma 2.2).
    mul_a = nodes.new("ShaderNodeVectorMath")
    mul_a.operation = "SCALE"
    links.new(lightmap.outputs["Color"], mul_a.inputs[0])
    scale = nodes.new("ShaderNodeMath")
    scale.operation = "MULTIPLY"
    scale.inputs[1].default_value = 5.0
    links.new(lightmap.outputs["Alpha"], scale.inputs[0])
    links.new(scale.outputs[0], mul_a.inputs["Scale"])
    gamma = nodes.new("ShaderNodeGamma")
    gamma.inputs["Gamma"].default_value = 2.2
    links.new(mul_a.outputs[0], gamma.inputs["Color"])
    lit = nodes.new("ShaderNodeMix")
    lit.data_type = "RGBA"
    lit.blend_type = "MULTIPLY"
    lit.inputs[0].default_value = 1.0
    if base_link is not None:
        links.new(base_link.from_socket, lit.inputs[6])
    else:
        lit.inputs[6].default_value = bsdf.inputs["Base Color"].default_value
    links.new(gamma.outputs[0], lit.inputs[7])
    emission = bsdf.inputs.get("Emission Color") or bsdf.inputs.get("Emission")
    links.new(lit.outputs[2], emission)
    bsdf.inputs["Emission Strength"].default_value = 1.0
    if base_link is not None:
        links.remove(base_link)
    bsdf.inputs["Base Color"].default_value = (0.0, 0.0, 0.0, 1.0)
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.0
    bsdf.inputs["Roughness"].default_value = 1.0


def build_map(folder, frame_start, collection, log):
    """The map exported from Studio: each part's .glb under one empty that follows the baked map
    root. Returns the empty, or None when the export has no map meshes."""
    info = folder.scene.get("map") or {}
    parts = info.get("parts") or []
    if not parts:
        return None
    root = bpy.data.objects.new(f"Map {info.get('name', '')}".strip(), None)
    root.empty_display_size = 0.5
    collection.objects.link(root)
    tracks = folder.scene_tracks
    if tracks is not None and "map" in tracks:
        data = pose.fill_gaps(tracks.full("map"))
        curves = anim.Curves(root, f"{root.name} (KK2Blender)")
        _key_transform(curves, _frames(len(data), frame_start), space.unity_to_blender(space.rows_to_matrices(data[:, :12])))
    col = bpy.data.collections.new(root.name)
    collection.children.link(col)
    for part in parts:
        path = folder.path / part["file"]
        if not path.exists():
            continue
        holder = bpy.data.objects.new(part.get("name") or path.stem, None)
        holder.empty_display_size = 0.1
        col.objects.link(holder)
        holder.parent = root
        holder.matrix_parent_inverse.identity()
        holder.matrix_basis = _matrix_rows_to_blender(part["matrix"])
        new = _attach_model(holder, path, col)
        for o in new:
            if o.type == "MESH":
                for m in o.data.materials:
                    if m is not None and m.get("kk2b_lightmap"):
                        _lightmap_material(m)
        vt = part.get("vis_track")
        if tracks is not None and vt and vt in tracks:
            # Map options / time of day switched during the clip (exporter 0.1.7): per renderer.
            from . import item_state
            vis = tracks.full(vt)
            frames = _frames(len(vis), frame_start)
            none = np.zeros(len(vis), dtype=bool)
            for o in new:
                if o.type != "MESH":
                    continue
                ph = item_state.part_hidden(none, vis, item_state.renderer_index(o), o.get("kk2b_active"))
                if ph.all():
                    o.hide_render = o.hide_viewport = True
                elif ph.any():
                    pc = anim.Curves(o, f"{o.name} (KK2Blender)")
                    pc.curve("hide_render", 0, frames, ph.astype(float), group="Visibility", interpolation="CONSTANT")
                    pc.curve("hide_viewport", 0, frames, ph.astype(float), group="Visibility", interpolation="CONSTANT")
    log(f"map '{info.get('name')}': {len(parts)} parts")
    return root

