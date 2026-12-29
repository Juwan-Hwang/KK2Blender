"""The board chunk encode (tools/board/kk2b_render_chunk.py) passes the rendered PNGs through unchanged.

A new Blender scene defaults to the AgX view; the encode scene used to apply it a second time to
already-tonemapped PNGs, so every chunk video was greyer than its frames (PNG 221 -> video ~180).
The script imports bpy at the top, so the helpers are lifted out with ast and run on stand-ins."""
import ast
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "tools" / "board" / "kk2b_render_chunk.py"


def _helpers():
    tree = ast.parse(SRC.read_text())
    keep = [n for n in tree.body
            if (isinstance(n, ast.FunctionDef) and n.name in ("_set_space", "encode_colour_passthrough"))
            or (isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "DISPLAY_SPACE" for t in n.targets))]
    ns = {}
    exec(compile(ast.Module(body=keep, type_ignores=[]), str(SRC), "exec"), ns)
    return ns


class _Space:
    """A colour-space setting that only accepts names the config knows, like bpy's enum."""

    def __init__(self, known, name):
        object.__setattr__(self, "known", known)
        object.__setattr__(self, "name", name)

    def __setattr__(self, key, value):
        if key == "name" and value not in self.known:
            raise TypeError(f"enum {value!r} not found")
        object.__setattr__(self, key, value)


def _scene(known):
    view = SimpleNamespace(view_transform="AgX", look="AgX - Punchy", exposure=0.5, gamma=1.2,
                           use_curve_mapping=True, use_white_balance=True)
    return SimpleNamespace(view_settings=view, display_settings=SimpleNamespace(display_device="sRGB"),
                           sequencer_colorspace_settings=_Space(known, "Linear Rec.709"),
                           render=SimpleNamespace(image_settings=SimpleNamespace(color_management="OVERRIDE")))


def test_encode_scene_is_a_passthrough():
    ns = _helpers()
    known = {"sRGB", "Linear Rec.709", "Non-Color"}
    enc, strip = _scene(known), SimpleNamespace(colorspace_settings=_Space(known, "Linear Rec.709"))
    src = _scene(known)
    ns["encode_colour_passthrough"](enc, strip, src)
    v = enc.view_settings
    assert (v.view_transform, v.look, v.exposure, v.gamma) == ("Standard", "None", 0.0, 1.0)
    assert not v.use_curve_mapping and not v.use_white_balance
    assert strip.colorspace_settings.name == "sRGB"
    assert enc.sequencer_colorspace_settings.name == "sRGB"
    assert enc.render.image_settings.color_management == "FOLLOW_SCENE"


def test_other_config_name_for_srgb():
    ns = _helpers()
    known = {"sRGB IEC61966-2.1", "Linear Rec.709"}
    enc, strip = _scene(known), SimpleNamespace(colorspace_settings=_Space(known, "Linear Rec.709"))
    ns["encode_colour_passthrough"](enc, strip)
    assert strip.colorspace_settings.name == enc.sequencer_colorspace_settings.name == "sRGB IEC61966-2.1"


def test_every_encode_goes_through_the_passthrough():
    tree = ast.parse(SRC.read_text())
    enc = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "encode")
    calls = [c.func.id for c in ast.walk(enc) if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)]
    assert "encode_colour_passthrough" in calls
    # only one place creates a sequencer scene, and it is that encode
    news = [n for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr == "sequence_editor_create"]
    assert len(news) == 1
