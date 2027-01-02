"""Chunk pipeline: phase import|sim|unity|blender, each a fresh process.

usage: venv52/bin/python kk2b_render_chunk.py -- <export_dir> <out_dir> phase import|sim|unity|blender [res 1080] [frames all|A-B] [audio 0|1]
       [audio_wav <wav>] [refresh_look 0|1] [vignette 0|1] [exposure <stops>] [lighting <preset>] [text_font 0|1]
       [max_frame N] [grading_off 0|1] [frames_dir <dir>] [video <mp4>] [encode 0|1] [samples N] [engine eevee|cycles]
       [sim all|cloth,bones,item_bones,particles] [blend <file>]
audio_wav: the chunk's own slice of the whole timeline's sound (tools/audio_mix.py) instead of the
chunk scene's strips (which can't know sounds that started before the chunk). refresh_look: bring a
blend imported by an older add-on to the installed add-on's real lights (build.refresh_lights, 0.1.19)
and rebuild the compositor; vignette: keep the scene vignette in that rebuild; exposure: stops before the grading in
that rebuild (default: the add-on's); lighting: switch the blend's lighting preset (soft|studio|...) and
rebuild the look; text_font 1: rewrite the Text Plugin subtitles with a Blender font (fonts in
/var/lib/kk2b-render/fonts) instead of the export's pictures; max_frame: no frame past it is ever
rendered (the 30 s trial passes 900). grading_off 1: render without the compositor (no grading, bloom or
vignette; the user's usual choice). frames: all, A-B, or several ranges "40-50,60-62" (one process
renders them all). frames_dir / video: where the PNGs and the MP4 go (default <out_dir>/<mode>/frames and
.../video.mp4); encode 0: no video (PNGs only); the video is made only for one contiguous range.
patch_video <mp4>: also encode all the PNGs, one after another, as a lossless silent MP4 through the same
encode (kk2b-rerender splices its frames into an existing chunk). samples / engine: override the blend's render samples / engine
(default: keep what the import set, as the chunk queue does).
char_cache <dir>: (import) keep each character's KKBP import in <dir> and append it from there on the next
import of the same export (build.import_scene character_cache, add-on 0.1.26+): a chunked render
imports the export once per chunk, and KKBP was ~95% of that import.
sim <list>: (phase sim) the Blender simulations to switch on, comma separated from cloth, bones (characters'
dynamic bones), item_bones (props' dynamic bones), particles, or "all": loads <out_dir>/scene.blend, sets
them up for every character / prop, bakes cloth and particles once over the whole frame range (frames
A-B, default the scene's) and saves <out_dir>/sim.blend, so every chunk rendered from it plays the same
simulation instead of starting it again; prints SIM_* seconds per stage. blend <file>: (unity/blender
phases) render this blend instead of <out_dir>/scene.blend (e.g. sim.blend).
import: build scene from export, save <out_dir>/scene.blend, exit (frees import transients).
unity/blender: load scene.blend, render frames to <out_dir>/<mode>/frames, encode video.mp4.
User parameters unchanged: full length, 1080p, subdivision 1, blender mode all extras on.
"""
import sys, os, time, traceback, gc
from pathlib import Path

args = sys.argv[sys.argv.index("--") + 1:]
exp, out = Path(args[0]), Path(args[1])
opt = dict(zip(args[2::2], args[3::2]))
phase = opt.get("phase", "import")
res = int(opt.get("res", "1080"))
frames = opt.get("frames", "all")
audio = opt.get("audio", "1") == "1"
audio_wav = opt.get("audio_wav")
refresh_look = opt.get("refresh_look", "0") == "1"
keep_vignette = opt.get("vignette", "0") == "1"
exposure = opt.get("exposure")
lighting_preset = opt.get("lighting")
text_font = opt.get("text_font", "0") == "1"
max_frame = int(opt["max_frame"]) if "max_frame" in opt else None
grading_off = opt.get("grading_off", "0") == "1"
frames_dir = opt.get("frames_dir")
video_path = opt.get("video")
do_encode = opt.get("encode", "1") == "1"
patch_video = opt.get("patch_video")
samples = int(opt["samples"]) if "samples" in opt else None
engine = opt.get("engine")
char_cache = opt.get("char_cache")
sim = opt.get("sim", "")
blend_in = opt.get("blend")
SIMS = ("cloth", "bones", "item_bones", "particles")
sims = set(SIMS) if sim == "all" else {x for x in sim.split(",") if x}
assert sims <= set(SIMS), f"sim wants some of {SIMS} or all"
if lighting_preset or exposure is not None:
    refresh_look = True
os.environ.setdefault("KK2BLENDER_FONTS", "/var/lib/kk2b-render/fonts")
out.mkdir(parents=True, exist_ok=True)
status = out / "STATUS"


def say(t):
    print(t, flush=True)
    status.write_text(t + "\n")


import bpy, addon_utils
for m in ("bl_ext.user_default.kkbp", "bl_ext.user_default.kk2blender"):
    addon_utils.enable(m, default_set=True, handle_error=None)
from bl_ext.user_default.kk2blender import build, physics


DISPLAY_SPACE = ("sRGB", "sRGB IEC61966-2.1")  # Blender 5's name for the sRGB display encoding first


def _set_space(cs, names):
    """cs.name = the first of names this OCIO config knows; returns the name set."""
    for n in names:
        try:
            cs.name = n
            return n
        except (TypeError, ValueError):
            continue
    raise RuntimeError(f"none of the colour spaces {names} exists")


def encode_colour_passthrough(enc, strip, src=None):
    """Make the encode scene a pass-through for the rendered PNGs, so the video equals the PNGs up to
    the H.264 loss: view Standard, look None, exposure 0, gamma 1, no curves, the PNGs and the sequencer
    both in the sRGB display encoding the PNGs were saved in (render_settings sets the render's view to
    Standard, so its PNGs are sRGB display values). A new scene defaults to AgX, which applied a second
    tone curve to already-tonemapped frames."""
    if src is not None:
        try:
            enc.display_settings.display_device = src.display_settings.display_device
        except (TypeError, ValueError):
            pass
    vs = enc.view_settings
    vs.view_transform = "Standard"
    vs.look = "None"
    vs.exposure = 0.0
    vs.gamma = 1.0
    vs.use_curve_mapping = False
    if hasattr(vs, "use_white_balance"):
        vs.use_white_balance = False
    space = _set_space(strip.colorspace_settings, DISPLAY_SPACE)
    _set_space(enc.sequencer_colorspace_settings, (space,) + DISPLAY_SPACE)
    im = enc.render.image_settings
    if hasattr(im, "color_management"):
        im.color_management = "FOLLOW_SCENE"
    print("ENCODE_COLOUR", enc.display_settings.display_device, vs.view_transform, vs.look,
          strip.colorspace_settings.name, enc.sequencer_colorspace_settings.name, flush=True)


def encode(src, o2, patch=None):
    """The PNGs as an MP4 through a fresh sequencer scene, with the sound. patch: a lossless, silent MP4
    of the PNGs one after another (gaps between ranges closed up) that kk2b-rerender splices into a chunk
    made by this same encode, so the patched frames get exactly the colour handling of the frames around
    them. The PNGs already carry the render's look, so the encode scene passes them through unchanged
    (encode_colour_passthrough); before 2026-12-29 a fresh scene's default AgX view was applied a second
    time, which made every video greyer than its PNGs (PNG 221 -> video ~180)."""
    pngs = sorted(Path(frames_dir or (o2 / "frames")).glob("*.png"))
    if not pngs:
        return
    enc = bpy.data.scenes.new("kk2b_encode")
    enc.render.fps, enc.render.fps_base = src.render.fps, src.render.fps_base
    enc.render.resolution_x, enc.render.resolution_y = src.render.resolution_x, src.render.resolution_y
    enc.render.resolution_percentage = 100
    ed = enc.sequence_editor_create()
    strips = ed.strips if hasattr(ed, "strips") else ed.sequences
    st = strips.new_image("frames", str(pngs[0]), 1, src.frame_start)
    for f in pngs[1:]:
        st.elements.append(f.name)
    encode_colour_passthrough(enc, st, src)
    if patch:
        pass
    elif audio and audio_wav and Path(audio_wav).exists():
        strips.new_sound("scene audio", str(audio_wav), 2, src.frame_start)
        print("AUDIO_WAV", audio_wav, flush=True)
    elif audio and src.sequence_editor:
        for s in (src.sequence_editor.strips_all if hasattr(src.sequence_editor, "strips_all") else src.sequence_editor.sequences_all):
            if s.type == "SOUND":
                strips.new_sound(s.name, bpy.path.abspath(s.sound.filepath), 2, int(s.frame_start))
    enc.frame_start, enc.frame_end = src.frame_start, src.frame_start + len(pngs) - 1
    r = enc.render
    if hasattr(r.image_settings, "media_type"):
        r.image_settings.media_type = "VIDEO"
    r.image_settings.file_format = "FFMPEG"
    f = r.ffmpeg
    f.format, f.codec, f.constant_rate_factor = "MPEG4", "H264", "LOSSLESS" if patch else "HIGH"
    f.audio_codec, f.audio_bitrate = "AAC", 192
    r.use_sequencer = True
    r.use_compositing = False
    r.filepath = str(patch or video_path or (o2 / "video.mp4"))
    with bpy.context.temp_override(scene=enc):
        bpy.ops.render.render(animation=True, scene=enc.name)


def frame_ranges(sc):
    """[(first, last), ...] to render: frames=all is the scene's own range."""
    if frames == "all":
        rs = [(sc.frame_start, sc.frame_end)]
    else:
        rs = []
        for part in frames.split(","):
            a, _, b = part.strip().partition("-")
            rs.append((int(a), int(b or a)))
    for a, b in rs:
        assert 1 <= a <= b, f"bad frame range {a}-{b}"
        assert max_frame is None or b <= max_frame, "frames past max_frame"
    return rs


def setup_render(sc):
    r = sc.render
    w = round(res * 16 / 9 / 2) * 2
    r.resolution_x, r.resolution_y, r.resolution_percentage = w, res, 100
    if frames != "all":
        rs = frame_ranges(sc)
        sc.frame_start, sc.frame_end = rs[0][0], rs[-1][1]
    if max_frame is not None:
        sc.frame_end = min(sc.frame_end, max_frame)
        assert sc.frame_start <= sc.frame_end <= max_frame, "frames past max_frame"
    if engine:
        r.engine = {"eevee": "BLENDER_EEVEE", "cycles": "CYCLES"}.get(engine.lower(), engine)
    if samples is not None:
        if r.engine == "CYCLES":
            sc.cycles.samples = samples
        else:
            sc.eevee.taa_render_samples = samples
    r.image_settings.file_format = "PNG"
    r.use_sequencer = False
    return w


try:
    if phase == "import":
        say("importing")
        t = time.time()
        kw = {"character_cache": char_cache} if char_cache else {}
        rep = build.import_scene(str(exp / "scene.json"), "studio", "final", True, False, 1.0, **kw)
        (out / "import_report.txt").write_text(
            "\n".join(rep.lines + ["WARN " + w for w in rep.warnings]), encoding="utf-8")
        print("IMPORT_SECONDS", round(time.time() - t, 1), flush=True)
        sc = bpy.context.scene
        setup_render(sc)
        gc.collect()
        t = time.time()
        bpy.ops.wm.save_as_mainfile(filepath=str(out / "scene.blend"), compress=True)
        print("SAVE_SECONDS", round(time.time() - t, 1),
              "BLEND_MB", round((out / "scene.blend").stat().st_size / 1048576, 1), flush=True)
        say("imported")
    elif phase == "sim":
        say("loading blend for sim")
        t = time.time()
        bpy.ops.wm.open_mainfile(filepath=str(out / "scene.blend"))
        print("LOAD_SECONDS", round(time.time() - t, 1), flush=True)
        sc = bpy.context.scene
        if frames != "all":
            rs = frame_ranges(sc)
            sc.frame_start, sc.frame_end = rs[0][0], rs[-1][1]
        if max_frame is not None:
            sc.frame_end = min(sc.frame_end, max_frame)
        print("SIM_RANGE", sc.frame_start, sc.frame_end, "SIMS", sorted(sims), flush=True)
        arms = [o for o in bpy.data.objects if o.type == "ARMATURE" and "kk2b_character" in o.keys()]
        lines = []
        if "cloth" in sims:
            t = time.time()
            objs = []
            for arm in arms:
                try:
                    physics.use_blender_cloth(arm, log=lines.append)
                    objs += [o for o, _, _ in physics.cloth_objects(arm) if o.modifiers.get(physics.SIM_MODIFIER)]
                except Exception as e:
                    print("cloth fail", arm.name, e, flush=True)
            print("SIM_CLOTH_SETUP_SECONDS", round(time.time() - t, 1), "cloth objects", len(objs), flush=True)
        if "bones" in sims:
            t = time.time()
            nb = 0
            for arm in arms:
                try:
                    nb += physics.bake_bone_physics(arm, frame_start=1, log=lines.append)
                except Exception as e:
                    print("bone fail", arm.name, e, flush=True)
            print("SIM_BONES_SECONDS", round(time.time() - t, 1), "chains", nb, flush=True)
        if "item_bones" in sims:
            t = time.time()
            ni = 0
            props = physics.items_with_chains()
            for item in props:
                try:
                    ni += physics.bake_item_bone_physics(item, log=lines.append)
                except Exception as e:
                    print("prop bone fail", item.name, e, flush=True)
            print("SIM_ITEM_BONES_SECONDS", round(time.time() - t, 1), "props", len(props), "chains", ni, flush=True)
        if "particles" in sims:
            from bl_ext.user_default.kk2blender import particles, scenefile
            t = time.time()
            made = particles.build(scenefile.open_folder(str(exp / "scene.json")), 1, lines.append)
            print("SIM_PARTICLES_BUILD_SECONDS", round(time.time() - t, 1), "emitters", len(made), flush=True)
        if sims & {"cloth", "particles"}:
            print("SIM_BAKE_SECONDS", round(physics.bake_caches(), 1), "(cloth + particles, one pass)", flush=True)
        for line in lines:
            print("SIMLOG", line, flush=True)
        t = time.time()
        bpy.ops.wm.save_as_mainfile(filepath=str(out / "sim.blend"), compress=True)
        print("SAVE_SECONDS", round(time.time() - t, 1), flush=True)
        say("simulated")
    else:
        mode = phase
        say(f"loading blend for {mode}")
        t = time.time()
        bpy.ops.wm.open_mainfile(filepath=str(Path(blend_in) if blend_in else out / "scene.blend"))
        print("LOAD_SECONDS", round(time.time() - t, 1), flush=True)
        # MapUV black-frame fix: UV Z component must be 1 (Blender 5.x manual);
        # plugin builds CombineXYZ with Z=0 -> LUT grading outputs pure black.
        # Plugin effects.py patched on board 2026-12-17; this covers old blends.
        patched_z = 0
        for ng in bpy.data.node_groups:
            for n in ng.nodes:
                if n.bl_idname == "CompositorNodeMapUV":
                    for link in n.inputs["UV"].links:
                        if link.from_node.bl_idname == "ShaderNodeCombineXYZ":
                            link.from_node.inputs[2].default_value = 1.0
                            patched_z += 1
        print("MAPUV_Z_PATCHED", patched_z, flush=True)
        sc = bpy.context.scene
        if refresh_look or text_font:
            from bl_ext.user_default.kk2blender import effects, lighting, scenefile, texts
            folder = scenefile.open_folder(str(exp / "scene.json"))
        if refresh_look:
            print("REAL_LIGHTS", build.refresh_lights(folder, print), flush=True)
            preset = "studio"
            if lighting_preset and lighting_preset != preset:
                studio = [o for o in bpy.data.objects if o.type == "LIGHT" and o.get("kk2b_owner") is not None]
                lighting.apply(lighting_preset, sc.camera, studio, ambient=(folder.scene.get("effects") or {}).get("ambient"))
                preset = lighting_preset
                print("LIGHTING", preset, len(studio), "studio lights", flush=True)
            kw = {} if exposure is None else {"exposure": float(exposure)}
            tree = effects.apply(folder.scene.get("effects"), extra_bloom=lighting.PRESETS[preset].bloom,
                                 folder=folder, frame_start=sc.frame_start, vignette=keep_vignette, **kw)
            print("EFFECTS_REBUILT", tree.name if tree else None, "vignette", keep_vignette, kw, flush=True)
        if text_font:
            print("TEXTS_REBUILT", len(texts.rebuild(folder, sc.frame_start, print, pictures=False)), flush=True)
        if grading_off:
            sc.render.use_compositing = False
            print("GRADING_OFF use_compositing", sc.render.use_compositing, flush=True)
        ranges = frame_ranges(sc)
        w = setup_render(sc)
        r = sc.render
        print("ENGINE", r.engine, "SAMPLES", sc.cycles.samples if r.engine == "CYCLES" else sc.eevee.taa_render_samples,
              "RANGES", ranges, flush=True)
        if mode == "blender":
            say("switching to blender physics")
            arms = [o for o in bpy.data.objects if o.type == "ARMATURE" and "kk2b_character" in o.keys()]
            nc = nb = 0
            for arm in arms:
                try:
                    objs = physics.cloth_objects(arm)
                    nc += physics.use_blender_cloth(arm)
                    physics.bake_cloth(objs)
                except Exception as e:
                    print("cloth fail", arm.name, e, flush=True)
                try:
                    nb += physics.bake_bone_physics(arm, frame_start=sc.frame_start)
                    physics.set_bone_physics_mode(arm, "blender")
                except Exception as e:
                    print("bone fail", arm.name, e, flush=True)
            print("SWITCHED cloth", nc, "bone", nb, flush=True)
            try:
                from bl_ext.user_default.kk2blender import particles, enhance, scenefile, physics_math
                folder = scenefile.open_folder(str(exp / "scene.json"))
                t = time.time()
                print("particles", len(particles.build(folder, sc.frame_start)),
                      "PARTICLES_SECONDS", round(time.time() - t, 1), flush=True)
                # Fast subdivision: plugin add_subdivision creates each SUBSURF at
                # default viewport level 1 then moves it via operator, forcing a
                # depsgraph evaluation per mesh (395 meshes -> ~18GB balloon, OOM
                # 2026-12-17). Preset levels 0/render 1 + hide viewport first and
                # reorder via modifiers.move when available. Same final params.
                # Prune empty vertex groups (lossless: no weights = no deform)
                # and disable limit surface: with plugin defaults (quality 3 +
                # limit surface) subdiv depsgraph eval ballooned RSS 5.6->26GB
                # and OOM-killed every blender-mode render (2026-12-17 diag:
                # hair/bodies/rest subsets each peaked >28GB; prune+nolimit
                # renders frame 450 in 52.1s at RSS 15.2GB, subdiv level 1
                # Catmull-Clark unchanged).
                t = time.time()
                gb = ga = 0
                for obj in enhance.character_meshes():
                    used = set()
                    for v in obj.data.vertices:
                        for g in v.groups:
                            if g.weight > 0:
                                used.add(g.group)
                    gb += len(obj.vertex_groups)
                    for i in range(len(obj.vertex_groups) - 1, -1, -1):
                        if i not in used:
                            obj.vertex_groups.remove(obj.vertex_groups[i])
                    ga += len(obj.vertex_groups)
                print("prune_vgroups", gb, "->", ga,
                      "PRUNE_SECONDS", round(time.time() - t, 1), flush=True)
                t = time.time()
                done = 0
                for obj in enhance.character_meshes():
                    mod = obj.modifiers.get(enhance.SUBSURF)
                    if mod is None:
                        mod = obj.modifiers.new(enhance.SUBSURF, "SUBSURF")
                        mod.levels = 0
                        mod.render_levels = 1
                        mod.use_limit_surface = False
                        mod.show_viewport = False
                        mod.show_render = True
                        index = physics_math.subdivision_index(
                            [m.type for m in obj.modifiers if m != mod])
                        cur = list(obj.modifiers).index(mod)
                        if cur != index:
                            if hasattr(obj.modifiers, "move"):
                                obj.modifiers.move(cur, index)
                            else:
                                with bpy.context.temp_override(object=obj):
                                    bpy.ops.object.modifier_move_to_index(
                                        modifier=mod.name, index=index)
                    else:
                        mod.levels = 0
                        mod.render_levels = 1
                        mod.use_limit_surface = False
                        mod.show_viewport = False
                        mod.show_render = True
                    done += 1
                print("subdivision", done, "SUBDIV_SECONDS",
                      round(time.time() - t, 1), flush=True)
                enhance.set_motion_blur(True, 0.5)
                print("motion blur on", flush=True)
                print("volumetric fog", enhance.add_volumetric_fog(folder, sc.frame_start) is not None, flush=True)
            except Exception as e:
                print("extras fail", e, flush=True)
        o2 = out / mode
        fdir = Path(frames_dir) if frames_dir else o2 / "frames"
        fdir.mkdir(parents=True, exist_ok=True)
        r.filepath = str(fdir) + "/"
        r.use_overwrite = False
        n = sum(b - a + 1 for a, b in ranges)
        say(f"rendering {mode} {n} frames {w}x{res} {r.engine}")
        t = time.time()
        for a, b in ranges:
            sc.frame_start, sc.frame_end = a, b
            bpy.ops.render.render(animation=True)
        print("RENDER_SECONDS", mode, round(time.time() - t, 1), flush=True)
        if do_encode:
            if len(ranges) != 1:
                raise RuntimeError("a video needs one contiguous frame range")
            sc.frame_start, sc.frame_end = ranges[0]
            encode(sc, o2)
        if patch_video:
            sc.frame_start = ranges[0][0]
            encode(sc, o2, patch=patch_video)
            print("PATCH_VIDEO", patch_video, flush=True)
        say(f"done {mode}")
except Exception:
    traceback.print_exc()
    say("failed: " + traceback.format_exc().splitlines()[-1])
    sys.exit(1)
