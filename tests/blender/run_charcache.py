"""Character cache (charcache, 0.1.26) with the real KKBP importer and the sample bundle the plugin's C#
writer makes (kk_plugin/tests, WritesASampleBundle):

    K2T_SAMPLE_DIR=/tmp/k2t blender -b --factory-startup --python-exit-code 1 --python tests/blender/run_charcache.py

Checks: a cold ensure() writes the cache and leaves the file without the imported character; append()
brings back a character equal to a plain KKBP import (objects, meshes, shape keys, materials, bones,
modifiers, view-layer state); two appends of one cache are two characters with their own keys; a second
ensure() imports nothing; a different KKBP version string makes a different cache file.
"""

import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

import bpy
import addon_utils

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "blender_addon"))
from kk2blender import charcache, kkbp_link  # noqa: E402

for mod in addon_utils.modules():
    if mod.__name__.rpartition(".")[2] == "kkbp":
        addon_utils.enable(mod.__name__, default_set=True)
assert kkbp_link.available(), "KKBP isn't installed"


def bundle_dir():
    root = Path(os.environ.get("K2T_SAMPLE_DIR", "/tmp/k2t")) / "bundle"
    found = sorted(root.glob("*_Sample Chara"))
    assert found, f"no sample bundle under {root}; run the C# tests first"
    return found[-1]


def empty():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    for mod in addon_utils.modules():
        if mod.__name__.rpartition(".")[2] == "kkbp":
            addon_utils.enable(mod.__name__, default_set=True)


def signature(ch):
    """What a character is made of, by base names (suffixes differ between files)."""
    vl = bpy.context.view_layer
    out = []
    for o in sorted(ch.parts(), key=lambda o: charcache.base_name(o.name)):
        row = [charcache.base_name(o.name), o.type, o.hide_render, o.hide_viewport,
               tuple(m.type for m in o.modifiers), o.hide_get(view_layer=vl)]
        if o.type == "MESH":
            d = o.data
            row += [len(d.vertices), len(d.polygons),
                    tuple(k.name for k in d.shape_keys.key_blocks) if d.shape_keys else (),
                    tuple(charcache.base_name(m.name) if m else None for m in d.materials),
                    len(d.shape_keys.animation_data.drivers) if d.shape_keys and d.shape_keys.animation_data else 0]
        if o.type == "ARMATURE":
            row += [len(o.data.bones), tuple(sorted(b.name for b in o.data.bones))[:5]]
        out.append(tuple(row))
    return out


def run():
    bundle = bundle_dir()
    empty()
    ch, _ = kkbp_link.import_character(bundle)
    plain = signature(ch)
    plain_key = ch.key

    cache = Path(tempfile.mkdtemp(prefix="kk2b_charcache_"))
    empty()
    t = time.time()
    paths = charcache.ensure(cache, [bundle], print)
    print("cold ensure", round(time.time() - t, 1), "s")
    blend, meta = paths[bundle]
    assert blend.is_file() and meta.is_file(), "cache not written"
    assert not [o for o in bpy.data.objects], f"cache pass left objects: {[o.name for o in bpy.data.objects][:5]}"
    assert not list(bpy.data.collections), "cache pass left collections"

    t = time.time()
    ch1, warnings = charcache.append(blend, meta, print)
    print("append", round(time.time() - t, 1), "s")
    got = signature(ch1)
    assert got == plain, "appended character differs from a plain import:\n" + "\n".join(
        f"plain {a}\n  got {b}" for a, b in zip(plain, got) if a != b) + f"\n{len(plain)} vs {len(got)} parts"
    assert ch1.key != plain_key
    assert ch1.armature is not None and ch1.body is not None
    assert all(o.get("kk2b_cache_id") is None for o in bpy.data.objects), "stamps left on objects"
    for lib in bpy.data.libraries:
        users = [(k, d.name) for k in charcache.ID_KINDS if hasattr(bpy.data, k)
                 for d in getattr(bpy.data, k) if d.library == lib]
        print("LIB", lib.filepath, lib.users, users[:10])
    assert not [l for l in bpy.data.libraries if l.filepath == str(blend)], "library reference to the cache left"
    mats = [m for m in bpy.data.materials if m.get("kkbp_key") == ch1.key]
    assert mats, "materials not re-keyed"
    groups_before = len(bpy.data.node_groups)

    ch2, _ = charcache.append(blend, meta, print)
    assert ch2.key != ch1.key
    keys = {c.key for c in kkbp_link.api().Character.all(bpy.context.scene)}
    assert keys == {ch1.key, ch2.key}, keys
    assert signature(ch2) == plain
    shared = len(bpy.data.node_groups) - groups_before
    print("node groups added by the second append:", shared)
    ch2.bundle()  # the bundle path still resolves

    empty()
    t = time.time()
    again = charcache.ensure(cache, [bundle], print)
    assert again == paths and time.time() - t < 30, "second ensure imported again"
    other = charcache.cache_paths(cache, bundle, dict(kkbp_link.IMPORT_OPTIONS), kkbp="9999.1.1")
    assert other[0] != blend, "KKBP version not in the cache key"
    print("charcache: all checks passed")


try:
    run()
except Exception:
    traceback.print_exc()
    sys.exit(1)
