"""charcache.reown_shape_keys / repair_shape_key_owners (0.1.27), no KKBP needed:

    blender -b --factory-startup --python-exit-code 1 --python tests/blender/run_reown_keys.py

KKBP v2026.12.21 can leave a body mesh's shape keys without an owner (Key.user unset), which makes
bpy.data.libraries.write raise. The data API can't make such a key, so this checks the re-owning itself on
a normal mesh: the object, its key values, a driver on another mesh's key that reads the body key, and the
names all move to the copy, the copy's key has the copy as its owner, and a partial write of the result
succeeds and appends back with the same shape keys. repair_shape_key_owners leaves owned keys alone.
"""

import sys
import tempfile
from pathlib import Path

import bpy

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "blender_addon"))
from kk2blender import charcache  # noqa: E402

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
coll = bpy.data.collections.new("Character")
scene.collection.children.link(coll)


def keyed_object(name, keys):
    bpy.ops.mesh.primitive_cube_add()
    obj = bpy.context.active_object
    for c in obj.users_collection:
        c.objects.unlink(obj)
    coll.objects.link(obj)
    obj.name = obj.data.name = name
    obj.shape_key_add(name="Basis")
    for k in keys:
        kb = obj.shape_key_add(name=k)
        kb.data[0].co.x += 1.0
    obj.data.shape_keys.name = "cf_O_face" if name.startswith("Body") else name
    return obj


body = keyed_object("Body test", ["Eye Wide Open", "smile"])
tears = keyed_object("Tears test", ["Eye Wide Open"])
body.data.shape_keys.key_blocks["smile"].value = 0.25
fc = tears.data.shape_keys.key_blocks["Eye Wide Open"].driver_add("value")
var = fc.driver.variables.new()
var.targets[0].id_type = "KEY"
var.targets[0].id = body.data.shape_keys
var.targets[0].data_path = 'key_blocks["Eye Wide Open"].value'
fc.driver.expression = var.name

assert charcache.repair_shape_key_owners(list(bpy.data.meshes)) == [], "owned keys must stay"
old_mesh, old_key = body.data, body.data.shape_keys
copy = charcache.reown_shape_keys(old_mesh)
assert body.data == copy and copy.name == "Body test", (body.data.name, copy.name)
assert copy.shape_keys is not None and copy.shape_keys != old_key
assert copy.shape_keys.user == copy, "the copy's key must be owned by the copy"
assert copy.shape_keys.name == "cf_O_face"
assert copy.shape_keys.key_blocks["smile"].value == 0.25
assert [k.name for k in copy.shape_keys.key_blocks] == ["Basis", "Eye Wide Open", "smile"]
target = tears.data.shape_keys.animation_data.drivers[0].driver.variables[0].targets[0].id
assert target == copy.shape_keys, f"driver target not moved: {target}"
assert old_mesh.users == 0

with tempfile.TemporaryDirectory() as d:
    path = Path(d) / "c.blend"
    bpy.data.libraries.write(str(path), {coll}, path_remap="ABSOLUTE", fake_user=False, compress=False)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    with bpy.data.libraries.load(str(path), link=False) as (src, dst):
        dst.collections = ["Character"]
    bpy.context.scene.collection.children.link(dst.collections[0])
    b = bpy.data.objects["Body test"]
    assert b.data.shape_keys.user == b.data
    assert b.data.shape_keys.key_blocks["smile"].value == 0.25
    t = bpy.data.objects["Tears test"]
    assert t.data.shape_keys.animation_data.drivers[0].driver.variables[0].targets[0].id == b.data.shape_keys
print("reown_keys: all checks passed")
