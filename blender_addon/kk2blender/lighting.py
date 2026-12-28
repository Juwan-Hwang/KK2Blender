"""Automatic lighting: presets that light the scene well with no manual work.

"Studio lights" (the default) is the game's own lighting as real Blender lights (toon_lights.py,
staging.build_lights). The other presets are looks of their own: a rig of sun lights parented to the
camera, so the characters stay lit the same way however the camera moves, plus a world colour for the
ambient term. Suns have no position, so the rig works at any scene scale.

A preset's key sun plays the part the game's main light plays with "Studio lights" (0.1.23): the
characters' and props' toon groups measure the light toward `kk2b_main_dir` / `kk2b_prop_dir`, so
those are keyed per frame to the key sun's direction (camera rotation x the key's camera-space
direction), and the game's own keys are stashed and put back when "Studio lights" is applied again.
The suns are in the toon materials' units (toon_lights.light_power: a Unity intensity I is a sun of
0.6 pi I), so a key of intensity 1 over a world of KK's default ambient draws the game's bakes. The
world stays below the key, or the toon split (E(N) / E(L) between toon_lights.RATIO_FROM and RATIO_TO)
has no shaded side left. The suns cast no shadow, like Studio's own suns on the characters (a shadow
only picks the toon shade in the game; in Blender it took the whole light away).

The export's colour grading (its LUTs and the post processing stack's grading) was set for the game's
lighting, so the presets that aren't the game's switch it off (`Preset.grading`, effects.set_grading);
bloom, fog and the rest stay.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import bpy
from mathutils import Euler, Quaternion

RIG_NAME = "KK2Blender Light Rig"
STASH = "kk2b_studio_"   # the game's keys of the toon groups' inputs while a preset replaces them


@dataclass(frozen=True)
class Sun:
    name: str
    yaw: float  # degrees, around the camera's up axis; 0 = from behind the camera, + = from the left
    pitch: float  # degrees above the camera's horizon
    intensity: float  # as a Unity light's intensity: the sun gets 0.6 pi I (toon_lights.light_power)
    color: tuple
    angle: float = 3.0  # degrees of softness
    key: bool = False  # the toon split measures toward this one (the game's main light)

    @property
    def strength(self) -> float:
        from .toon_lights import light_power
        return light_power("directional", self.intensity, 0.0)


@dataclass(frozen=True)
class Preset:
    id: str
    label: str
    description: str
    world: tuple  # RGB, linear
    world_strength: float
    suns: tuple
    keep_studio_lights: bool = False
    exposure: float = 0.0
    bloom: float = 0.0
    grading: bool = True  # the export's colour grading (LUTs) on


PRESETS = {
    p.id: p for p in (
        Preset("studio", "Studio lights", "Studio's own lights as they were set, as real Blender lights, "
               "with Unity's ambient light as the world. The default.",
               (0.40, 0.40, 0.40), 1.0, (), keep_studio_lights=True),
        Preset("soft", "Soft anime", "A soft key from the upper left of the camera, a gentle fill and a "
               "thin rim; clean, even skin.",
               (0.62, 0.64, 0.70), 0.45,
               (Sun("Key", 20, 25, 0.8, (1.0, 0.97, 0.93), 4.0, key=True),
                Sun("Fill", -50, 10, 0.1, (0.88, 0.92, 1.0), 15.0),
                Sun("Rim", 160, 25, 0.35, (1.0, 1.0, 1.0), 2.0)),
               bloom=0.1, grading=False),
        Preset("cinematic", "Cinematic", "Low warm key from the side, cool ambient, strong rim and bloom.",
               (0.30, 0.36, 0.48), 0.25,
               (Sun("Key", 70, 15, 1.0, (1.0, 0.78, 0.55), 2.0, key=True),
                Sun("Rim", -150, 30, 1.2, (0.65, 0.80, 1.0), 1.5)),
               exposure=-0.15, bloom=0.25, grading=False),
        Preset("daylight", "Daylight", "A bright high sun and sky, for outdoor maps.",
               (0.55, 0.70, 0.95), 0.45,
               (Sun("Sun", 25, 45, 1.05, (1.0, 0.95, 0.82), 1.0, key=True),),
               bloom=0.08, grading=False),
    )
}


def _world(color, strength):
    world = bpy.context.scene.world or bpy.data.worlds.new("KK2Blender World")
    bpy.context.scene.world = world
    world.use_nodes = True
    nodes = world.node_tree.nodes
    bg = next((n for n in nodes if n.type == "BACKGROUND" and n.name != "KK2Blender camera background"), None)
    if bg is None:
        bg = nodes.new("ShaderNodeBackground")
        out = next((n for n in nodes if n.type == "OUTPUT_WORLD"), None) or nodes.new("ShaderNodeOutputWorld")
        world.node_tree.links.new(bg.outputs[0], out.inputs[0])
    bg.inputs["Color"].default_value = (*color, 1.0)
    bg.inputs["Strength"].default_value = strength


def remove_rig():
    rig = bpy.data.objects.get(RIG_NAME)
    if rig is None:
        return
    for child in list(rig.children):
        data = child.data
        bpy.data.objects.remove(child)
        if data is not None and data.users == 0:
            bpy.data.lights.remove(data)
    bpy.data.objects.remove(rig)


def srgb_to_linear(c):
    import numpy as np
    c = np.clip(np.asarray(c, dtype=np.float64), 0.0, None)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def studio_world(preset_id: str, ambient) -> tuple:
    """The world colour for a preset: Studio match takes the game's ambient light (scene.json
    effects.ambient, exporter 0.1.7+) when the export has it."""
    preset = PRESETS[preset_id]
    if preset.keep_studio_lights and ambient and len(ambient) >= 3:
        # Unity's ambient light is a gamma colour; the world is linear
        return tuple(float(c) for c in srgb_to_linear(ambient[:3]))
    return preset.world


def _scene_curves(scene):
    from . import anim
    return anim.Curves(scene, "KK2Blender Studio lights")


def _stash_keys():
    from . import toon, toon_lights
    return (toon_lights.MAIN_DIR, toon_lights.MAIN_ON, toon_lights.WORLD_AMBIENT, toon.PROP_DIR, toon.PROP_ON)


def _value(v):
    return v.to_list() if hasattr(v, "to_list") else v


def has_stash(scene) -> bool:
    return any(STASH + k in scene for k in _stash_keys())


def stash_game_keys(scene):
    """Moves the game's keys of the toon groups' inputs (the main light's direction, the props'
    direction, the world's colour) aside, curves and values, before a preset keys its own."""
    if has_stash(scene):
        return
    curves = _scene_curves(scene)
    for k in _stash_keys():
        if k not in scene:
            continue
        scene[STASH + k] = _value(scene[k])
        for fc in curves.fcurves:
            if fc.data_path == f'["{k}"]':
                fc.data_path = f'["{STASH + k}"]'


def restore_game_keys(scene) -> bool:
    """Puts the game's keys back (stash_game_keys), dropping a preset's. Returns whether there were any."""
    if not has_stash(scene):
        return False
    curves = _scene_curves(scene)
    for k in _stash_keys():
        if STASH + k not in scene:
            continue
        for fc in [fc for fc in curves.fcurves if fc.data_path == f'["{k}"]']:
            curves.fcurves.remove(fc)
        for fc in curves.fcurves:
            if fc.data_path == f'["{STASH + k}"]':
                fc.data_path = f'["{k}"]'
        scene[k] = _value(scene[STASH + k])
        del scene[STASH + k]
    return True


def drop_stash(scene):
    """Forgets stashed game keys (toon_lights.key_scene keys the game's light afresh)."""
    if not has_stash(scene):
        return
    curves = _scene_curves(scene)
    for k in _stash_keys():
        for fc in [fc for fc in curves.fcurves if fc.data_path == f'["{STASH + k}"]']:
            curves.fcurves.remove(fc)
        if STASH + k in scene:
            del scene[STASH + k]


WORLD_STASH = STASH + "world"   # the world's Background colour and strength under "Studio lights"


def _world_background():
    world = bpy.context.scene.world
    if world is None or not world.use_nodes or world.node_tree is None:
        return None
    return next((n for n in world.node_tree.nodes if n.type == "BACKGROUND" and n.name != CAMERA_BG), None)


def _world_colour_curves(bg):
    """The F-curves of the world Background's colour and strength (build.refresh_lights keys the game's
    ambient light there), without making an Action when there is none."""
    tree = bg.id_data
    ad = tree.animation_data
    if ad is None or ad.action is None:
        return []
    from . import anim
    paths = (f'nodes["{bg.name}"].inputs[0].default_value', f'nodes["{bg.name}"].inputs[1].default_value')
    return [fc for fc in anim.Curves(tree, "World (KK2Blender)").fcurves if fc.data_path in paths]


def hold_studio_world(scene):
    """Before a preset sets its constant world: keeps the Studio colour aside and mutes its curves."""
    bg = _world_background()
    if bg is None:
        return
    if WORLD_STASH not in scene:
        scene[WORLD_STASH] = [*bg.inputs["Color"].default_value[:3], bg.inputs["Strength"].default_value]
    for fc in _world_colour_curves(bg):
        fc.mute = True


def release_studio_world(scene, keep_colour: bool):
    """"Studio lights" again: unmutes the world's curves and, unless the caller set the colour from the
    export (`keep_colour`), puts the kept colour back."""
    bg = _world_background()
    # copied first: the property's array is freed with it
    held = [float(v) for v in scene[WORLD_STASH]] if WORLD_STASH in scene else None
    if WORLD_STASH in scene:
        del scene[WORLD_STASH]
    if bg is None:
        return
    for fc in _world_colour_curves(bg):
        fc.mute = False
    if held is not None and not keep_colour:
        bg.inputs["Color"].default_value = (*held[:3], 1.0)
        bg.inputs["Strength"].default_value = held[3]


def camera_rotations(camera, frames):
    """(n, 3, 3) the camera's world rotation per frame, read from its keyed rotation (no frame
    change, so cheap on a heavy scene); a camera with a parent or constraints keeps its current
    rotation. Without a camera, the identity."""
    import numpy as np
    n = len(frames)
    if camera is None:
        return np.repeat(np.eye(3)[None], n, axis=0)
    static = np.asarray(camera.matrix_world.to_3x3().normalized(), dtype=np.float64)
    ad = camera.animation_data
    if ad is None or ad.action is None or camera.parent is not None or len(camera.constraints):
        return np.repeat(static[None], n, axis=0)
    from . import anim
    fcs = {}
    for fc in anim.Curves(camera, "camera").fcurves:
        fcs[(fc.data_path, fc.array_index)] = fc
    quat = camera.rotation_mode == "QUATERNION"
    path = "rotation_quaternion" if quat else "rotation_euler"
    if not any(p == path for p, _ in fcs):
        return np.repeat(static[None], n, axis=0)
    base = camera.rotation_quaternion if quat else camera.rotation_euler
    out = np.empty((n, 3, 3))
    for i, f in enumerate(frames):
        v = [fcs[(path, c)].evaluate(float(f)) if (path, c) in fcs else base[c] for c in range(4 if quat else 3)]
        rot = Quaternion(v).normalized().to_matrix() if quat else Euler(v, camera.rotation_mode).to_matrix()
        out[i] = np.asarray(rot, dtype=np.float64)
    return out


def sun_local_rotation(sun: Sun) -> Euler:
    # Camera space: the camera looks down -Z with +Y up. A sun shines down its own -Z, so it starts
    # aligned with the view (light from behind the camera), is tipped to come from above (X, applied
    # first) and swung to come from the left for a positive yaw (Y).
    return Euler((math.radians(-sun.pitch), math.radians(-sun.yaw), 0.0), "XYZ")


def key_toward(scene, camera, sun: Sun) -> int:
    """Keys the toon groups' main and props' directions to `sun`, the preset's key (the direction to
    it in the world, per frame, as the rig parented to the camera turns). Returns the keys made."""
    import numpy as np
    from . import toon, toon_lights
    frames = np.arange(scene.frame_start, scene.frame_end + 1, dtype=np.float64)
    local = np.asarray(sun_local_rotation(sun).to_matrix(), dtype=np.float64) @ np.array([0.0, 0.0, 1.0])
    to = camera_rotations(camera, frames) @ local
    to /= np.maximum(np.linalg.norm(to, axis=1, keepdims=True), 1e-9)
    curves = _scene_curves(scene)
    paths = (f'["{toon_lights.MAIN_DIR}"]', f'["{toon.PROP_DIR}"]')
    for fc in [fc for fc in curves.fcurves if fc.data_path in paths or fc.data_path in (
            f'["{toon_lights.MAIN_ON}"]', f'["{toon.PROP_ON}"]')]:
        curves.fcurves.remove(fc)
    scene[toon_lights.MAIN_ON] = 1.0
    scene[toon.PROP_ON] = 1.0
    made = 0
    moves = bool(np.ptp(to, axis=0).max() > 1e-6) if len(to) > 1 else False
    for prop in (toon_lights.MAIN_DIR, toon.PROP_DIR):
        scene[prop] = [float(x) for x in to[0]]
        if moves:
            for c in range(3):
                curves.curve(f'["{prop}"]', c, frames, to[:, c], group="Lighting preset")
                made += 1
    return made


def apply(preset_id: str, camera: bpy.types.Object | None, studio_lights=(), ambient=None):
    """Sets the world, replaces the light rig, shows or hides the Studio lights and points the toon
    groups at the light that leads (the game's main light, or the preset's key)."""
    preset = PRESETS[preset_id]
    scene = bpy.context.scene
    from . import toon_lights
    if preset.keep_studio_lights:
        has_ambient = bool(ambient and len(ambient) >= 3)
        if has_ambient or WORLD_STASH not in scene:
            _world(studio_world(preset_id, ambient), preset.world_strength)
        release_studio_world(scene, keep_colour=has_ambient)
        restore_game_keys(scene)
    else:
        hold_studio_world(scene)
        _world(studio_world(preset_id, ambient), preset.world_strength)
        stash_game_keys(scene)
        # the toon group swaps the world's share for xukmi's own ambient (toon_lights): a preset's
        # world is a constant colour
        curves = _scene_curves(scene)
        for fc in [fc for fc in curves.fcurves if fc.data_path == f'["{toon_lights.WORLD_AMBIENT}"]']:
            curves.fcurves.remove(fc)
        scene[toon_lights.WORLD_AMBIENT] = [float(c) * preset.world_strength for c in preset.world]
    remove_rig()
    main = bpy.data.objects.get(toon_lights.SUN_NAME)
    for obj in list(studio_lights) + ([main] if main is not None else []):
        obj.hide_render = obj.hide_viewport = not preset.keep_studio_lights
    if preset.suns:
        rig = bpy.data.objects.new(RIG_NAME, None)
        scene.collection.objects.link(rig)
        if camera is not None:
            rig.parent = camera
        for sun in preset.suns:
            data = bpy.data.lights.new(f"KK2Blender {sun.name}", "SUN")
            data.energy = sun.strength
            data.color = sun.color
            data.angle = math.radians(sun.angle)
            data.use_shadow = False
            obj = bpy.data.objects.new(data.name, data)
            scene.collection.objects.link(obj)
            obj.parent = rig
            obj.rotation_euler = sun_local_rotation(sun)
        key = next((s for s in preset.suns if s.key), preset.suns[0])
        key_toward(scene, camera, key)
    scene.view_settings.exposure = preset.exposure
    scene["kk2b_bloom"] = preset.bloom
    scene["kk2b_lighting"] = preset.id
    from . import effects
    effects.set_grading(scene, preset.grading)


CAMERA_BG = "KK2Blender camera background"


def apply_background(folder, preset_id: str, frame_start: int = 1, log=print):
    """What the camera sees behind the scene (exporter 0.1.8): the camera's background colour, the
    skybox when it clears to one, Studio's or the map's background picture (stretched over the frame,
    as Studio draws it), switched per frame. Only camera rays see it; everything else is lit by the
    preset's world colour, which with "Studio match" follows Unity's ambient light per frame (the map's
    time of day changes it)."""
    import numpy as np
    from . import anim, look
    ch = look.channels(folder.scene_tracks)
    if ch is None:
        return False
    info = folder.scene.get("look") or {}
    world = bpy.context.scene.world or bpy.data.worlds.new("KK2Blender World")
    bpy.context.scene.world = world
    world.use_nodes = True
    tree = world.node_tree
    nodes, links = tree.nodes, tree.links
    light_bg = next((n for n in nodes if n.type == "BACKGROUND" and n.name != CAMERA_BG), None)
    out = next((n for n in nodes if n.type == "OUTPUT_WORLD"), None)
    if light_bg is None or out is None:
        return False
    frames = np.arange(len(look.get(ch, "clear_flags")), dtype=np.float64) + frame_start
    curves = anim.Curves(world.node_tree, "World (KK2Blender)")
    if PRESETS[preset_id].keep_studio_lights:
        amb = look.srgb_to_linear(look.ambient(ch))   # Unity's ambient is a gamma colour
        light_bg.inputs["Color"].default_value = (*amb[0], 1.0)
        if look.changes(amb):
            for i in range(3):
                curves.curve(f'nodes["{light_bg.name}"].inputs[0].default_value', i, frames, amb[:, i], group="Ambient")
    plan = look.background(ch, len(info.get("skyboxes") or []), len(info.get("background_images") or []))
    rgb = nodes.new("ShaderNodeRGB")
    rgb.location = (-900, 300)
    col = look.srgb_to_linear(plan["color"])
    rgb.outputs[0].default_value = (*col[0], 1.0)
    if look.changes(col):
        for i in range(3):
            curves.curve(f'nodes["{rgb.name}"].outputs[0].default_value', i, frames, col[:, i], group="Background")
    current = rgb.outputs[0]

    def layer(tex_node, weights, label):
        nonlocal current
        mix = nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        mix.label = label
        mix.location = (tex_node.location.x + 300, tex_node.location.y)
        links.new(current, mix.inputs[6])
        links.new(tex_node.outputs["Color"], mix.inputs[7])
        mix.inputs[0].default_value = float(weights[0])
        if look.changes(weights):
            curves.curve(f'nodes["{mix.name}"].inputs[0].default_value', 0, frames, weights, group="Background",
                         interpolation="CONSTANT")
        current = mix.outputs[2]

    used = 0
    for i, sky in enumerate(info.get("skyboxes") or []):
        p = folder.path / sky["file"] if sky.get("file") else None
        if p is None or not p.exists() or not plan["sky"][:, i].any():
            continue
        env = nodes.new("ShaderNodeTexEnvironment")
        env.location = (-900, 0 - 300 * i)
        env.image = bpy.data.images.load(str(p), check_existing=True)
        layer(env, plan["sky"][:, i], f"skybox {i}")
        used += 1
    coord = None
    for j, img in enumerate(info.get("background_images") or []):
        p = folder.path / img["file"] if img.get("file") else None
        if p is None or not p.exists() or not plan["image"][:, j].any():
            continue
        if coord is None:
            coord = nodes.new("ShaderNodeTexCoord")
            coord.location = (-1200, -600)
        tex = nodes.new("ShaderNodeTexImage")
        tex.location = (-900, -600 - 300 * j)
        tex.image = bpy.data.images.load(str(p), check_existing=True)
        tex.extension = "EXTEND"
        links.new(coord.outputs["Window"], tex.inputs["Vector"])
        layer(tex, plan["image"][:, j], f"background picture {j}")
        used += 1
    cam_bg = nodes.new("ShaderNodeBackground")
    cam_bg.name = cam_bg.label = CAMERA_BG
    cam_bg.location = (-200, 300)
    links.new(current, cam_bg.inputs["Color"])
    path = nodes.new("ShaderNodeLightPath")
    path.location = (-200, 600)
    mix = nodes.new("ShaderNodeMixShader")
    mix.location = (100, 300)
    links.new(path.outputs["Is Camera Ray"], mix.inputs[0])
    links.new(light_bg.outputs[0], mix.inputs[1])
    links.new(cam_bg.outputs[0], mix.inputs[2])
    links.new(mix.outputs[0], out.inputs["Surface"])
    log(f"background: the camera's colour{', ' + str(used) + ' skybox/picture layers' if used else ''}")
    return True
