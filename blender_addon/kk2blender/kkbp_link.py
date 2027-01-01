"""Finding and calling KKBP, which this add-on builds on. KKBP is a Blender extension, so its module
name depends on the repository it was installed from; it is found among the enabled add-ons."""

from __future__ import annotations

import sys

import bpy


class KkbpMissing(Exception):
    pass


def api():
    """KKBP's public API module, or raise KkbpMissing."""
    for name in bpy.context.preferences.addons.keys():
        if name.rpartition(".")[2] == "kkbp":
            module = sys.modules.get(name)
            if module is not None and hasattr(module, "api"):
                return module.api
    raise KkbpMissing("KKBP isn't enabled. Install the KKBP add-on (Blender 5.2+) and enable it.")


def available() -> bool:
    try:
        api()
        return True
    except KkbpMissing:
        return False


def pillow_ready() -> bool:
    """KKBP needs Pillow before it imports anything. KK2Blender ships Pillow wheels that Blender installs
    with the add-on; KKBP can also download it from its sidebar tab."""
    import importlib
    for name in ("bl_ext.user_default.kkbp.pillow", "kkbp.pillow"):
        try:
            return bool(importlib.import_module(name).available())
        except Exception:
            continue
    return True  # unknown layout: let the import report what's wrong


# The KKBP release this add-on is written against: its import option names (`armature`,
# `separate_clothing`, KKBP 2026.12.02) and its rest face on "Eye Default" (2026.12.11, see
# character.hold_eyes_wide_open). Older KKBP isn't supported.
MIN_VERSION = (2026, 12, 21)
ADDON_VERSION = "0.1.28"

# Import Options KK2Blender needs: the deform armature is what the bake drives, so the plain FK armature
# (no Rigify, no FBX export prep); clothing is separated per material so each piece can be shown and
# hidden as the game did.
IMPORT_OPTIONS = {"armature": "fk", "separate_clothing": True}


class KkbpTooOld(Exception):
    pass


def version() -> str:
    """KKBP's version from its manifest (or bl_info), 'unknown' if neither can be read."""
    import re
    from pathlib import Path
    try:
        pkg = api().__name__.rpartition(".")[0]
        mod = sys.modules.get(pkg)
        text = (Path(mod.__file__).parent / "blender_manifest.toml").read_text(encoding="utf-8")
        m = re.search(r'^version\s*=\s*"([^"]+)"', text, re.M)
        if m:
            return m.group(1)
        return ".".join(str(x) for x in getattr(mod, "bl_info", {}).get("version", ())) or "unknown"
    except Exception:
        return "unknown"


def version_ok(text: str) -> bool:
    try:
        return tuple(int(x) for x in text.split(".")[:3]) >= MIN_VERSION
    except ValueError:
        return False


def require_version():
    """Raise KkbpTooOld unless the installed KKBP is MIN_VERSION or newer."""
    found = version()
    if not version_ok(found):
        need = "v" + ".".join(f"{x:02d}" if i else str(x) for i, x in enumerate(MIN_VERSION))
        raise KkbpTooOld(f"KK2Blender {ADDON_VERSION} needs KKBP {need} or newer (installed: {found}). "
                         f"Install the newer KKBP extension zip and import again.")


def import_character(bundle_path, extra_options: dict | None = None):
    """Imports one bundle; returns (kkbp Character, ImportResult)."""
    require_version()
    kkbp = api()
    options = dict(IMPORT_OPTIONS)
    options.update(extra_options or {})
    result = kkbp.import_bundle(str(bundle_path), options)
    if not result.ok:
        raise RuntimeError(f"KKBP couldn't import {bundle_path}: step {result.failed_step}: {result.error}")
    for ch in kkbp.Character.all(bpy.context.scene):
        if ch.key == result.character_key:
            return ch, result
    raise RuntimeError(f"KKBP imported {bundle_path} but its Character wasn't found")
