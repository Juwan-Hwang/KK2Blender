"""Add-on 0.1.27 targets KKBP v2026.12.21 only: its import option names (armature/separate_clothing) and
a version check that stops the import on an older KKBP. The face side (Eye Wide Open held at 1) is tested
in Blender (run_kkbp_integration)."""
import importlib
import sys
import tomllib
import types
from pathlib import Path

import pytest


def _link():
    sys.modules.setdefault("bpy", types.ModuleType("bpy"))
    return importlib.import_module("kk2blender.kkbp_link")


def test_options_are_kkbp_1221_names():
    assert _link().IMPORT_OPTIONS == {"armature": "fk", "separate_clothing": True}


def test_version_gate():
    k = _link()
    for ok in ("2026.12.21", "2026.12.22", "2027.1.3", "2026.12.21.1"):
        assert k.version_ok(ok), ok
    for old in ("2026.12.20", "2026.12.14", "2026.11.25", "unknown", ""):
        assert not k.version_ok(old), old


def test_too_old_message(monkeypatch):
    k = _link()
    monkeypatch.setattr(k, "version", lambda: "2026.11.25")
    with pytest.raises(k.KkbpTooOld) as e:
        k.require_version()
    assert str(e.value).startswith("KK2Blender " + k.ADDON_VERSION + " needs KKBP v2026.12.21 or newer")
    monkeypatch.setattr(k, "version", lambda: "2026.12.21")
    k.require_version()


def test_addon_version_matches_manifest():
    k = _link()
    manifest = Path(k.__file__).with_name("blender_manifest.toml")
    assert tomllib.loads(manifest.read_text())["version"] == k.ADDON_VERSION


def _cc():
    bpy = sys.modules.setdefault("bpy", types.ModuleType("bpy"))
    if not hasattr(bpy, "app"):
        bpy.app = types.SimpleNamespace(version_string="5.2.4")
    return importlib.import_module("kk2blender.charcache")


class _Key:
    def __init__(self, name, user=None):
        self.name, self.user, self.remapped = name, user, None

    def user_remap(self, other):
        self.remapped = other


class _Mesh:
    def __init__(self, name, key=None):
        self.name, self.shape_keys, self.remapped = name, key, None

    def copy(self):
        c = _Mesh(self.name + ".001")
        c.shape_keys = _Key(self.shape_keys.name + ".001", user=c) if self.shape_keys else None
        return c

    def user_remap(self, other):
        self.remapped = other


def test_unowned_shape_keys_are_reowned_before_the_cache_write():
    """KKBP v2026.12.21 can leave a body key without an owner, and bpy.data.libraries.write then raises
    ("'from' pointer is invalid"): the mesh is replaced by a copy whose key the copy owns, under the old names."""
    cc = _cc()
    owned = _Mesh("Hair")
    owned.shape_keys = _Key("Hair", user=owned)
    plain = _Mesh("Shoes")
    bad_key = _Key("cf_O_face", user=None)
    bad = _Mesh("Body festival man 3", bad_key)
    assert cc.repair_shape_key_owners([owned, plain, bad]) == ["Body festival man 3"]
    assert owned.remapped is None and plain.remapped is None
    copy = bad.remapped
    assert copy.name == "Body festival man 3" and bad.name.endswith(".kk2b_unowned_keys")
    assert bad_key.remapped is copy.shape_keys and copy.shape_keys.user is copy
    assert copy.shape_keys.name == "cf_O_face" and bad_key.name == "cf_O_face.kk2b_unowned"
