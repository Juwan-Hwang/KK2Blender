"""Automatic lighting: presets that light the scene well with no manual work.

Studio lights the characters with one directional "character light" that follows the camera. The
presets keep that idea: a rig of sun lights parented to the camera, so the characters stay lit the
same way however the camera moves, plus a world colour for the ambient term. Suns have no position,
so the rig works at any scene scale.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import bpy
from mathutils import Euler

RIG_NAME = "KK2Blender Light Rig"


@dataclass(frozen=True)
class Sun:
    name: str
    yaw: float  # degrees, around the camera's up axis; 0 = from behind the camera, + = from the left
    pitch: float  # degrees above the camera's horizon
    strength: float
    color: tuple
    angle: float = 3.0  # degrees of softness
    shadow: bool = True


@dataclass(frozen=True)
class Preset:
    id: str
    label: str
    description: str
    world: tuple  # RGB
    world_strength: float
    suns: tuple
    keep_studio_lights: bool = False
    exposure: float = 0.0
    bloom: float = 0.0


PRESETS = {
    p.id: p for p in (
        Preset("studio", "Studio lights", "Studio's own lights as they were set, as real Blender lights, "
               "with Unity's ambient light as the world. The default.",
               (0.40, 0.40, 0.40), 1.0, (), keep_studio_lights=True),
        Preset("soft", "Soft anime", "A soft key from the upper left of the camera, a gentle fill and a "
               "thin rim; clean, even skin.",
               (0.62, 0.64, 0.70), 0.7,
               (Sun("Key", 35, 40, 3.2, (1.0, 0.97, 0.93), 4.0),
                Sun("Fill", -50, 10, 0.8, (0.88, 0.92, 1.0), 15.0, shadow=False),
                Sun("Rim", 160, 25, 2.4, (1.0, 1.0, 1.0), 2.0, shadow=False)),
               bloom=0.15),
        Preset("cinematic", "Cinematic", "Low warm key from the side, cool ambient, strong rim and bloom.",
               (0.30, 0.36, 0.48), 0.45,
               (Sun("Key", 70, 18, 4.0, (1.0, 0.86, 0.70), 2.0),
                Sun("Rim", -150, 30, 3.5, (0.75, 0.85, 1.0), 1.5, shadow=False)),
               exposure=-0.2, bloom=0.35),
        Preset("daylight", "Daylight", "A bright high sun and sky, for outdoor maps.",
               (0.55, 0.70, 0.95), 1.0,
               (Sun("Sun", 30, 55, 4.5, (1.0, 0.96, 0.88), 1.0),),
               bloom=0.1),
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


def apply(preset_id: str, camera: bpy.types.Object | None, studio_lights=(), ambient=None):
    """Sets the world, replaces the light rig and shows or hides the Studio lights."""
    preset = PRESETS[preset_id]
    scene = bpy.context.scene
    _world(studio_world(preset_id, ambient), preset.world_strength)
    if not preset.keep_studio_lights:
        # the toon group swaps the world's share for xukmi's own ambient (toon_lights): a preset's
        # world is a constant colour
        from . import anim, toon_lights
        curves = anim.Curves(scene, "KK2Blender Studio lights")
        for fc in [fc for fc in curves.fcurves if fc.data_path == f'["{toon_lights.WORLD_AMBIENT}"]']:
            curves.fcurves.remove(fc)
        scene[toon_lights.WORLD_AMBIENT] = [float(c) * preset.world_strength for c in preset.world]
    remove_rig()
    from . import toon_lights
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
            data.use_shadow = sun.shadow
            obj = bpy.data.objects.new(data.name, data)
            scene.collection.objects.link(obj)
            obj.parent = rig
            # Camera space: the camera looks down -Z with +Y up. A sun shines down its own -Z, so it
            # starts aligned with the view (light from behind the camera), is tipped to come from
            # above (X, applied first) and swung to come from the left for a positive yaw (Y).
            obj.rotation_euler = Euler((math.radians(-sun.pitch), math.radians(-sun.yaw), 0.0), "XYZ")
    scene.view_settings.exposure = preset.exposure
    scene["kk2b_bloom"] = preset.bloom
    scene["kk2b_lighting"] = preset.id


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
