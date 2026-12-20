"""Import All: builds the Blender scene from an export folder."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import bpy

from . import audio, character, effects, kkbp_link, lighting, look, render_settings, scenefile, staging

FRAME_START = 1


@dataclass
class Extras:
    """Optional Blender alternatives and enhancements; all off by default, which leaves the import as
    it always was. The experimental ones can also be switched on (and off) after import from the panel."""

    simulate_cloth: bool = False      # Blender Cloth instead of the Unity cloth cache (experimental)
    simulate_bones: bool = False      # spring-bone simulation of the dynamic bone chains (experimental)
    particles: bool = False           # approximate particle systems for Studio's effects (experimental)
    subdivision: bool = False
    subdivision_levels: int = 1
    motion_blur: bool = False
    shutter: float = 0.5
    volumetric_fog: bool = False
    scene_vignette: bool = False      # Studio's / the post processing stack's vignette (off: dropped)
    prop_scene_light: bool = True     # props and maps lit at Unity's ambient level (toon.set_scene_light)
    exposure: float = 0.0             # stops before the grading (effects.DEFAULT_EXPOSURE)
    subtitle_font: bool = False       # Text Plugin subtitles with a Blender font instead of the export's pictures

    def any(self) -> bool:
        return any((self.simulate_cloth, self.simulate_bones, self.particles, self.subdivision, self.motion_blur,
                    self.volumetric_fog))


@dataclass
class Report:
    lines: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def info(self, text):
        print("KK2Blender:", text)
        self.lines.append(text)

    def warn(self, text):
        print("KK2Blender warning:", text)
        self.warnings.append(text)


def _clear_startup_scene():
    """Removes Blender's startup cube, camera and light when the file holds nothing else, so the
    imported scene starts clean (the same rule KKBP uses)."""
    defaults = {"Cube": "MESH", "Camera": "CAMERA", "Light": "LIGHT"}
    objs = list(bpy.data.objects)
    if len(objs) != 3 or any(defaults.get(o.name) != o.type for o in objs):
        return
    stores = {"MESH": bpy.data.meshes, "CAMERA": bpy.data.cameras, "LIGHT": bpy.data.lights}
    for o in objs:
        data, kind = o.data, o.type
        bpy.data.objects.remove(o)
        if data is not None and data.users == 0:
            stores[kind].remove(data)


def release_image_buffers(images) -> int:
    """Frees the decoded pixels of images Blender can load again unchanged (a file on disk or packed
    data, not edited since): KKBP reads a character's textures while it builds the materials, and a
    scene of many characters would otherwise hold gigabytes of pixels it doesn't need until it renders,
    when Blender loads each image again as it would after reopening the .blend. Returns how many."""
    import os
    freed = 0
    for img in images:
        try:
            if not img.has_data or img.source != "FILE" or img.is_dirty:
                continue
            if img.packed_file is None and not os.path.isfile(bpy.path.abspath(img.filepath, library=img.library)):
                continue
            img.buffers_free()
            freed += 1
        except ReferenceError:  # removed while the character was built
            continue
    return freed


def trim_heap():
    """Hands memory the import freed back to the system (glibc keeps freed blocks of large numpy work
    arrays mapped otherwise, so a scene of many characters looks as big as all their peaks together).
    Linux only; elsewhere the allocator returns large blocks by itself."""
    import sys
    if not sys.platform.startswith("linux"):
        return
    try:
        import ctypes
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass


def import_scene(path, lighting_preset="soft", render_preset="final", import_characters=True,
                 map_from_library=True, light_factor=1.0, extras: Extras | None = None) -> Report:
    report = Report()
    extras = extras or Extras()
    started = time.time()
    folder = scenefile.open_folder(path)
    for note in folder.notes:
        report.warn(note)
    _clear_startup_scene()
    scene = bpy.context.scene
    scene.render.fps = folder.fps
    scene.render.fps_base = 1.0
    scene.frame_start = FRAME_START
    scene.frame_end = FRAME_START + folder.frame_count - 1
    scene.frame_set(FRAME_START)
    scene["kk2b_folder"] = str(folder.path)

    root = staging._collection(f"KK2Blender {folder.path.name}")
    stage = bpy.data.collections.new("Stage")
    root.children.link(stage)

    camera = staging.build_camera(folder.scene_tracks, FRAME_START, stage)
    staging.apply_depth_of_field(camera, folder, FRAME_START)
    if camera is not None:
        staging.build_studio_cameras(folder, FRAME_START, stage, camera.data.lens)
    map_root = staging.build_map(folder, FRAME_START, stage, report.info)
    owners = ("studio_light", "camera", "map") if map_root is not None else ("studio_light", "camera")
    effects_info = folder.scene.get("effects") or {}
    studio_lights = staging.build_lights(folder.scene_tracks, FRAME_START, stage, which=owners, factor=light_factor,
                                         shadows=effects_info.get("shadow", True) is not False)
    try:
        from . import vertex_lights
        vertex_lights.key_scene(scene, folder.scene_tracks, FRAME_START, report.info,
                                shadows=effects_info.get("shadow", True) is not False,
                                ambient=effects_info.get("ambient"))
    except Exception as e:  # a look match; never lose the scene over it
        report.warn(f"Studio lights for the xukmi shaders not keyed: {e}")
    look_channels = look.channels(folder.scene_tracks)
    toon_globals = look.toon_globals(look_channels, effects_info)
    staging.build_items(folder, FRAME_START, stage, log=report.info, toon_globals=toon_globals,
                        exact_subframes=extras.motion_blur)
    if extras.prop_scene_light:
        try:
            from . import toon
            toon.set_scene_light(effects_info.get("ambient") if effects_info else None, log=report.info)
        except Exception as e:
            report.warn(f"props' scene light not set: {e}")
    try:
        from . import texts
        texts.build(folder, FRAME_START, stage, log=report.warn, pictures=not extras.subtitle_font)
    except Exception as e:  # subtitles are a nicety; never lose the scene over them
        report.warn(f"Text Plugin texts not built: {e}")
    from . import item_state
    for w in item_state.scene_warnings(effects_info, folder.scene.get("map"), has_look=look_channels is not None):
        report.warn(f"scene: {w}")
    for w in (folder.scene.get("warnings") or []):
        report.warn(f"exporter: {w}")
    if map_root is None and map_from_library:
        staging.link_map(folder, stage, report.info)

    if import_characters and folder.scene.get("characters"):
        if not kkbp_link.available():
            report.warn("KKBP isn't enabled, so characters were skipped. Install KKBP (Blender 5.2+) and import again.")
        elif not kkbp_link.pillow_ready():
            report.warn("KKBP can't load Pillow, so characters were skipped. KK2Blender ships Pillow as a wheel that "
                        "Blender installs with the add-on: reinstall KK2Blender from its zip (Edit > Preferences > "
                        "Get Extensions > Install from Disk), restart Blender, then import again.")
        else:
            for ch_info in folder.scene.get("characters", []):
                bundle_path = folder.bundles.get(ch_info["id"])
                if bundle_path is None:
                    continue
                t0 = time.time()
                try:
                    ch, result = kkbp_link.import_character(bundle_path)
                    for w in result.warnings:
                        report.warn(f"{ch_info['name']}: KKBP: {w}")
                    tracks = folder.character_tracks(ch_info)
                    character.apply(ch, ch.bundle(), tracks, FRAME_START,
                                    lambda text, n=ch_info["name"]: report.info(f"{n}: {text}"), folder.path,
                                    toon_globals=toon_globals, character_id=ch_info.get("id"),
                                    extras=extras if extras.any() else None)
                    report.info(f"{ch_info['name']}: done in {time.time() - t0:.1f} s")
                except Exception as e:  # one character failing shouldn't lose the rest of the scene
                    import traceback
                    traceback.print_exc()  # the system console keeps the details
                    report.warn(f"{ch_info['name']}: {type(e).__name__}: {e}")
                finally:
                    release_image_buffers(bpy.data.images)
                    trim_heap()

    try:
        from . import vertex_lights
        vertex_lights.link_main_light(scene)
        from . import emblems
        emblems.hide_empty(vertex_lights.bundle_material_info(report.info), report.info)
    except Exception as e:  # a look match; never lose the scene over it
        report.warn(f"the character light's shadows not linked: {e}")
    aspect = 16 / 9
    screen = folder.scene.get("screen")
    if screen and screen[1]:
        aspect = screen[0] / screen[1]
    lighting.apply(lighting_preset, camera, studio_lights, ambient=(folder.scene.get("effects") or {}).get("ambient"))
    try:
        lighting.apply_background(folder, lighting_preset, FRAME_START, report.info)
    except Exception as e:  # the background is a look match; never lose the scene over it
        report.warn(f"background not applied: {e}")
    render_settings.apply(render_preset, aspect)
    try:
        fog_volume = None
        if extras.volumetric_fog:
            from . import enhance
            fog_volume = enhance.add_volumetric_fog(folder, FRAME_START, report.info)
        effects.apply(folder.scene.get("effects"), extra_bloom=lighting.PRESETS[lighting_preset].bloom,
                      folder=folder, frame_start=FRAME_START, log=lambda t: report.warn(f"scene: {t}"),
                      mist=fog_volume is None, vignette=extras.scene_vignette,
                      exposure=extras.exposure)
    except Exception as e:
        report.warn(f"scene effects not applied: {e}")
    effects.apply_ambient_occlusion(folder.scene.get("effects"), folder)
    effects.apply_camera_post(camera, folder)
    try:
        if audio.apply(folder, FRAME_START, report.info):
            render_settings.audio_output()
            report.info("sound: FFmpeg output set to MP4 with AAC audio (set Media Type to Video to render a film with it)")
    except Exception as e:
        report.warn(f"sound not added: {e}")
    if extras.particles:
        try:
            from . import particles
            particles.build(folder, FRAME_START, report.info)
        except Exception as e:  # experimental; never lose the scene over it
            report.warn(f"particles not built: {e}")
    if extras.subdivision or extras.motion_blur:
        from . import enhance
        if extras.subdivision:
            n = enhance.add_subdivision(enhance.character_meshes(), extras.subdivision_levels)
            report.info(f"subdivision: {n} character mesh(es) smoothed at render level {extras.subdivision_levels}")
        if extras.motion_blur:
            enhance.set_motion_blur(True, extras.shutter)
            report.info(f"motion blur on, shutter {extras.shutter:g} frames")
    scene.frame_set(FRAME_START)
    report.info(f"scene built in {time.time() - started:.1f} s: {folder.frame_count} frames at {folder.fps} fps")
    return report
