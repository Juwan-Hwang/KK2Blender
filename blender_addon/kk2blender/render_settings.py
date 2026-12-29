"""Render presets: the engine, samples, colour management and output for a finished render.

Speed (0.1.25, measured on the render board, DRIVE AGX Orin, bpy 5.2.4, a 16-character Studio scene at
1080p): an EEVEE frame costs a fixed ~10 s (syncing the characters' meshes, KKBP's Shader to RGB
materials) plus the shadows, which EEVEE updates on every sample: at 64 samples and shadow resolution
1.0 the shadows were ~80% of the frame. Shadow resolution 0.5 cuts their cost to about a quarter
(the Studio point light's shadow is soft anyway: its radius is range / 5), and 32 samples halve what is
left; together a frame went from 48.6 s to about 14.5 s, and a busy one from 105 s to 16 s. The look
changes little: shadow edges a little softer, slightly more sampling noise in soft shadows and motion.
Final HQ keeps the old 64 samples at full shadow resolution. Tried and left alone because they changed
nothing measurable: ray tracing, fast GI, a 2048 texture limit, a bigger shadow pool, shadow steps,
characters left out of the point light's shadow, additive cards dithered or hidden.
"""

from __future__ import annotations

from dataclasses import dataclass

import bpy


@dataclass(frozen=True)
class RenderPreset:
    id: str
    label: str
    engine: str
    samples: int
    width: int
    raytracing: bool = True
    denoise: bool = True
    shadow_resolution: float = 0.5    # EEVEE shadow_resolution_scale (see the module notes)


PRESETS = {
    p.id: p for p in (
        RenderPreset("preview", "Preview (EEVEE, 720p)", "BLENDER_EEVEE", 16, 1280, raytracing=False),
        RenderPreset("final", "Final (EEVEE, 1080p)", "BLENDER_EEVEE", 32, 1920),
        RenderPreset("final_hq", "Final HQ (EEVEE, 1080p, slow)", "BLENDER_EEVEE", 64, 1920, shadow_resolution=1.0),
        RenderPreset("final_4k", "Final (EEVEE, 4K)", "BLENDER_EEVEE", 64, 3840),
        RenderPreset("cycles", "Cycles (1080p)", "CYCLES", 256, 1920),
    )
}


def _even(v: float) -> int:
    v = int(round(v))
    return v + (v % 2)


def apply(preset_id: str, aspect: float = 16 / 9, output: str = "//render/frame_"):
    p = PRESETS[preset_id]
    scene = bpy.context.scene
    r = scene.render
    r.engine = p.engine
    r.resolution_x = p.width
    r.resolution_y = _even(p.width / max(aspect, 0.1))
    r.resolution_percentage = 100
    r.film_transparent = False
    r.filepath = output
    r.image_settings.file_format = "PNG"
    r.image_settings.color_mode = "RGB"
    r.use_persistent_data = True

    # Anime colours: the Standard view keeps KK's flat colours; AgX/Filmic would desaturate them.
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"

    if p.engine == "BLENDER_EEVEE":
        e = scene.eevee
        e.taa_render_samples = p.samples
        e.taa_samples = 16
        for attr, value in (("use_raytracing", p.raytracing), ("use_shadows", True),
                            ("shadow_resolution_scale", p.shadow_resolution), ("use_gtao", True)):
            if hasattr(e, attr):
                setattr(e, attr, value)
    else:
        c = scene.cycles
        c.samples = p.samples
        c.use_adaptive_sampling = True
        c.adaptive_threshold = 0.02
        c.use_denoising = p.denoise
        c.device = "GPU"
        prefs = bpy.context.preferences.addons.get("cycles")
        if prefs is not None:
            cp = prefs.preferences
            for backend in ("OPTIX", "CUDA", "HIP", "ONEAPI", "METAL"):
                try:
                    cp.compute_device_type = backend
                    cp.get_devices()
                    if any(d.type == backend for d in cp.devices):
                        for d in cp.devices:
                            d.use = d.type == backend
                        break
                except (TypeError, ValueError):
                    continue
            else:
                c.device = "CPU"
    scene["kk2b_render"] = p.id


def audio_output():
    """The scene has sound strips: FFmpeg output set to MP4 (H.264) with AAC audio, so a Video render
    carries the sound. The frames still go to PNG until Media Type is set to Video in Output Properties."""
    scene = bpy.context.scene
    f = scene.render.ffmpeg
    for attr, value in (("format", "MPEG4"), ("codec", "H264"), ("constant_rate_factor", "HIGH"),
                        ("audio_codec", "AAC"), ("audio_bitrate", 192), ("audio_channels", "STEREO"),
                        ("audio_mixrate", 48000)):
        try:
            setattr(f, attr, value)
        except (TypeError, ValueError, AttributeError):
            pass
    scene.render.use_sequencer = True
    scene["kk2b_audio"] = True
