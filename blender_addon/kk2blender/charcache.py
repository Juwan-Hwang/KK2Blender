"""Character cache: each KKBP character import saved once in a .blend of its own and appended from there
by later imports of the same export (a chunked render imports the export once per chunk).

KKBP's import of one character takes minutes (on the render board 2-6 min each, ~65 min for a
16-character scene) and its result depends only on the bundle, KKBP's version and the import options,
never on the bake. So the import with a cache folder works in two passes:

  1. ensure(): every bundle without an up-to-date cache file is imported by KKBP into the still empty
     file (before the stage is built), each character's collections are written to
     <cache>/<name>-<key>.blend with bpy.data.libraries.write, and everything the pass made is removed
     again.
  2. append(): each character is appended from its file at the point the plain import would call KKBP,
     and the rest of the import (character.apply, the bake) runs on it unchanged.

Both a fresh and a cached import therefore build the scene from the same appended data. The key of a
cache file covers its format, the KKBP version, Blender's version, the import options and the bundle's
files (path, size, time), so upgrading KKBP, Blender or the bundle makes a new file; the bundle's older
file is deleted when the new one is written. This module only uses KKBP's import call (kkbp_link) and its Character lookup,
never its pipeline, so it doesn't depend on KKBP's internals.

What a .blend doesn't keep is carried in a JSON file beside it: the view layer's state of each object
and collection (hidden, excluded, holdout, indirect only), KKBP's warnings and the character key. Each
append gives the character a new key (KKBP makes a new one per import), so two instances of the same
bundle stay two characters. Node groups and images that KKBP shares between characters (marked with
the same custom properties and name) are shared again after the append instead of being duplicated.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import uuid
from pathlib import Path

import bpy

from . import kkbp_link

FORMAT = 1
STAMP = "kk2b_cache_id"  # on each object/collection while it is written: matches the JSON's view-layer states
ID_KINDS = ("objects", "collections", "meshes", "armatures", "materials", "node_groups", "images", "shape_keys",
            "actions", "curves", "lattices", "lights", "cameras", "textures", "texts", "worlds")
SHARED_KINDS = ("node_groups", "images")
_SUFFIX = re.compile(r"\.\d{3,}$")


def base_name(name: str) -> str:
    return _SUFFIX.sub("", name)


def kkbp_version() -> str:
    """KKBP's version from its manifest (or bl_info), 'unknown' if neither can be read."""
    return kkbp_link.version()


IMPORTER_WRITES = ("kkbp_cache",)  # folders the importer writes into the bundle (its log, made textures)


def bundle_signature(bundle_path) -> str:
    """Hash of the bundle's file list with sizes and modification times (fast: no file is read), without
    what the importer itself writes into the bundle on every import."""
    root = Path(bundle_path)
    h = hashlib.sha1()
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).parts
        if rel and (rel[0] in IMPORTER_WRITES or rel[0].startswith(".")):
            continue
        if p.is_file():
            st = p.stat()
            h.update(f"{p.relative_to(root).as_posix()}\0{st.st_size}\0{st.st_mtime_ns}\n".encode())
    return h.hexdigest()


def cache_key(bundle_path, options: dict, kkbp: str | None = None) -> str:
    data = {"format": FORMAT, "kkbp": kkbp if kkbp is not None else kkbp_version(),
            "blender": bpy.app.version_string, "options": options,
            "bundle": str(Path(bundle_path).resolve()), "files": bundle_signature(bundle_path)}
    return hashlib.sha1(json.dumps(data, sort_keys=True).encode()).hexdigest()[:16]


def cache_paths(cache_dir, bundle_path, options: dict, kkbp: str | None = None) -> tuple[Path, Path]:
    name = re.sub(r"[^\w-]+", "_", Path(bundle_path).name).strip("_")[:60] or "character"
    stem = f"{name}-{cache_key(bundle_path, options, kkbp)}"
    return Path(cache_dir) / (stem + ".blend"), Path(cache_dir) / (stem + ".json")


def _snapshot():
    return {k: set(getattr(bpy.data, k)) for k in ID_KINDS if hasattr(bpy.data, k)}


def _new_since(before):
    return {k: [d for d in getattr(bpy.data, k) if d not in before[k]] for k in before}


def _layer_collections(layer):
    yield layer
    for child in layer.children:
        yield from _layer_collections(child)


def _object_layer_state(obj, view_layer):
    try:
        hidden = obj.hide_get(view_layer=view_layer)
    except RuntimeError:  # not in the view layer
        hidden = None
    return {"hide": hidden}


def ensure(cache_dir, bundles, log=print, options: dict | None = None) -> dict:
    """Writes a cache file for every bundle in `bundles` that has none, importing them with KKBP into the
    current (empty) file and removing what the imports made afterwards. Returns {bundle: (blend, json)}."""
    options = dict(kkbp_link.IMPORT_OPTIONS) if options is None else options
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    kkbp = kkbp_version()
    paths, missing = {}, []
    for b in dict.fromkeys(Path(x) for x in bundles):
        blend, meta = cache_paths(cache_dir, b, options, kkbp)
        paths[b] = (blend, meta)
        if not (blend.is_file() and meta.is_file()):
            missing.append(b)
    if not missing:
        return paths
    log(f"character cache: importing {len(missing)} of {len(paths)} character(s) with KKBP {kkbp} once")
    scene = bpy.context.scene
    view_layer = bpy.context.view_layer
    for b in missing:
        tmp = None
        start = _snapshot()
        try:
            t0 = time.time()
            top_before = set(scene.collection.children)
            loose_before = set(scene.collection.objects)
            before = _snapshot()
            ch, result = kkbp_link.import_character(b, options)
            t_import = time.time() - t0
            new = _new_since(before)
            tops = [c for c in scene.collection.children if c not in top_before]
            loose = [o for o in scene.collection.objects if o not in loose_before]
            objects, collections = {}, {}
            for i, obj in enumerate(new["objects"]):
                obj[STAMP] = i
                objects[str(i)] = _object_layer_state(obj, view_layer)
            stamped = {}
            for i, coll in enumerate(new["collections"]):
                coll[STAMP] = i
                stamped[coll.name] = str(i)
            for lc in _layer_collections(view_layer.layer_collection):
                sid = stamped.get(lc.collection.name)
                if sid is not None and lc.collection in new["collections"]:
                    collections[sid] = {"exclude": lc.exclude, "hide_viewport": lc.hide_viewport,
                                        "holdout": lc.holdout, "indirect_only": lc.indirect_only}
            blend, meta = paths[b]
            fixed = repair_shape_key_owners(new["meshes"])
            if fixed:
                log(f"character cache: {', '.join(fixed)}: shape keys had no owner; re-owned before writing")
            tmp = blend.with_name(blend.name + f".{os.getpid()}.part")
            bpy.data.libraries.write(str(tmp), set(tops) | set(loose), path_remap="ABSOLUTE", fake_user=False,
                                     compress=False)
            info = {"format": FORMAT, "kkbp": kkbp, "bundle": str(b.resolve()), "character_key": ch.key,
                    "character_name": result.character_name if hasattr(result, "character_name") else ch.name,
                    "collections": [c.name for c in tops], "objects": [o.name for o in loose],
                    "object_states": objects, "collection_states": collections,
                    "warnings": list(getattr(result, "warnings", []) or []),
                    "import_seconds": round(t_import, 1), "written": time.strftime("%Y-%m-%d %H:%M:%S")}
            os.replace(tmp, blend)
            meta.write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
            _drop_older(blend)
            log(f"character cache: {info['character_name']} imported in {t_import:.1f} s, saved "
                f"{blend.stat().st_size / 1048576:.0f} MB in {time.time() - t0 - t_import:.1f} s")
        except Exception as e:  # e.g. a full disk: imported the plain way in the scene instead
            import traceback
            traceback.print_exc()
            log(f"character cache: {Path(b).name} not cached ({type(e).__name__}: {str(e).splitlines()[0]}); "
                f"it is imported with KKBP in the scene instead")
            paths.pop(b, None)
            if tmp is not None and Path(tmp).exists():
                Path(tmp).unlink()
        finally:
            _remove_made(start)
    return paths


def repair_shape_key_owners(meshes) -> list:
    """Gives every mesh whose shape keys have no owner (Key.user unset) a copy of itself, which copies the
    keys with a valid owner, and moves every user of the mesh and of its old keys (objects, driver
    targets) to the copies. KKBP v2026.12.21 sometimes leaves a character's body key ("cf_O_face") with
    an empty owner pointer; Blender's partial write then reports "'from' pointer is invalid" as an error
    and bpy.data.libraries.write raises, so that character could not be cached. Returns the mesh names."""
    fixed = []
    for me in list(meshes):
        try:
            key = me.shape_keys
        except ReferenceError:
            continue
        if key is None or key.user == me:
            continue
        reown_shape_keys(me)
        fixed.append(me.name.removesuffix(".kk2b_unowned_keys"))
    return fixed


def reown_shape_keys(me):
    """repair_shape_key_owners for one mesh; returns the copy that replaces it (same name)."""
    key = me.shape_keys
    name, key_name = me.name, key.name if key is not None else None
    copy = me.copy()
    new_key = copy.shape_keys
    me.user_remap(copy)
    if new_key is not None:
        key.user_remap(new_key)
    me.name = name + ".kk2b_unowned_keys"
    copy.name = name
    if new_key is not None:
        key.name = key_name + ".kk2b_unowned"
        new_key.name = key_name
    return copy


def _remove_made(start):
    """Removes what one character's import made once it is written, so the next one is imported into an
    empty file (each import alone: faster, and memory stays at one character) and the scene goes on from
    the same state as a cached import. Their data goes as orphans; what KKBP keeps on purpose (fake users:
    its template materials and the node groups they share) stays, as it would after a plain import."""
    made = _new_since(start)
    for obj in made["objects"]:
        bpy.data.objects.remove(obj)
    for coll in made["collections"]:
        bpy.data.collections.remove(coll)
    bpy.data.orphans_purge(do_local_ids=True, do_linked_ids=True, do_recursive=True)
    from . import build  # loaded already: build imports this module lazily
    build.release_image_buffers(bpy.data.images)
    build.trim_heap()


def _drop_older(blend: Path):
    """Deletes this bundle's cache files with another key (an older KKBP, Blender or bundle)."""
    name, _, _key = blend.stem.rpartition("-")
    for p in blend.parent.glob(f"{glob_escape(name)}-*"):
        if p.stem.rpartition("-")[0] == name and p.stem != blend.stem and p.suffix in (".blend", ".json"):
            try:
                p.unlink()
            except OSError:
                pass


def glob_escape(text: str) -> str:
    return re.sub(r"([*?\[])", r"[\1]", text)


def _props(idb) -> dict:
    out = {}
    for k in idb.keys():
        if k == STAMP:
            continue
        v = idb[k]
        try:
            json.dumps(v)
        except TypeError:
            v = repr(v)
        out[k] = v
    return out


def _share(new: dict, before: dict, log) -> int:
    """Remaps appended node groups/images onto the copy the file already has when the two carry the same
    name and the same (non-empty) custom properties, which is how KKBP marks what it shares."""
    shared = 0
    for kind in SHARED_KINDS:
        store = getattr(bpy.data, kind)
        index = {}
        for d in before[kind]:
            try:
                p = _props(d)
            except ReferenceError:
                continue
            if p and d.library is None:
                index.setdefault((base_name(d.name), json.dumps(p, sort_keys=True)), d)
        for d in new[kind]:
            p = _props(d)
            if not p:
                continue
            keep = index.get((base_name(d.name), json.dumps(p, sort_keys=True)))
            if keep is not None and keep != d:
                if kind == "images" and (keep.filepath != d.filepath or keep.size[:] != d.size[:]):
                    continue
                d.user_remap(keep)
                store.remove(d)
                shared += 1
    return shared


def append(blend, meta, log=print):
    """Appends one cached character into the current scene; returns (KKBP Character, KKBP warnings)."""
    info = json.loads(Path(meta).read_text(encoding="utf-8"))
    scene = bpy.context.scene
    view_layer = bpy.context.view_layer
    before = _snapshot()
    libs_before = set(bpy.data.libraries)
    with bpy.data.libraries.load(str(blend), link=False) as (src, dst):
        dst.collections = [n for n in info["collections"] if n in src.collections]
        dst.objects = [n for n in info["objects"] if n in src.objects]
    for c in dst.collections:
        if c is not None:
            scene.collection.children.link(c)
    for o in dst.objects:
        if o is not None:
            scene.collection.objects.link(o)
    for lib in set(bpy.data.libraries) - libs_before:  # Blender keeps the file's Library after an append
        if not any(d.library == lib for k in ID_KINDS if hasattr(bpy.data, k) for d in getattr(bpy.data, k)):
            try:
                bpy.data.libraries.remove(lib)
            except (RuntimeError, ReferenceError):
                pass
    new = _new_since(before)
    shared = _share(new, before, log)
    new = _new_since(before)
    # view-layer state the .blend didn't keep
    by_stamp = {str(c[STAMP]): c for c in new["collections"] if STAMP in c}
    states = info.get("collection_states", {})
    for lc in _layer_collections(view_layer.layer_collection):
        coll = lc.collection
        if coll in new["collections"] and STAMP in coll:
            s = states.get(str(coll[STAMP]))
            if s:
                lc.exclude = s["exclude"]
                lc.hide_viewport = s["hide_viewport"]
                lc.holdout = s["holdout"]
                lc.indirect_only = s["indirect_only"]
    ostates = info.get("object_states", {})
    for obj in new["objects"]:
        s = ostates.get(str(obj.get(STAMP)))
        if s and s.get("hide") is not None:
            try:
                obj.hide_set(s["hide"], view_layer=view_layer)
            except RuntimeError:  # excluded collection
                pass
    for obj in new["objects"]:
        if STAMP in obj:
            del obj[STAMP]
    for coll in by_stamp.values():
        if STAMP in coll:
            del coll[STAMP]
    # a new character key, as a fresh KKBP import has
    old, key = info["character_key"], uuid.uuid4().hex
    for items in new.values():
        for d in items:
            for k in list(d.keys()):
                v = d[k]
                if isinstance(v, str) and v == old:
                    d[k] = key
    for ch in kkbp_link.api().Character.all(scene):
        if ch.key == key:
            log(f"{info.get('character_name')}: appended from the character cache"
                f"{f' ({shared} shared node groups/images)' if shared else ''}")
            return ch, list(info.get("warnings", []))
    raise RuntimeError(f"{blend}: no KKBP character in the cached file")
