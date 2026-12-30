"""Add-on 0.1.26: character cache keys (charcache). The Blender side (write, append, re-key, view-layer
state) is tested with the real KKBP in tests/blender/run_charcache.py."""
import importlib
import os
import sys
import types


def _charcache():
    bpy = sys.modules.setdefault("bpy", types.ModuleType("bpy"))
    if not hasattr(bpy, "app"):
        bpy.app = types.SimpleNamespace(version_string="5.2.4")
    return importlib.import_module("kk2blender.charcache")


def _bundle(tmp_path):
    b = tmp_path / "20261218_Chara"
    (b / "textures").mkdir(parents=True)
    (b / "manifest.json").write_text("{}")
    (b / "textures" / "0001.png").write_bytes(b"x" * 10)
    return b


def test_signature_ignores_what_the_importer_writes_but_sees_bundle_changes(tmp_path):
    cc = _charcache()
    b = _bundle(tmp_path)
    s0 = cc.bundle_signature(b)
    (b / "kkbp_cache" / "log").mkdir(parents=True)
    (b / "kkbp_cache" / "log" / "log.txt").write_text("import log")
    assert cc.bundle_signature(b) == s0
    (b / "textures" / "0001.png").write_bytes(b"y" * 11)
    assert cc.bundle_signature(b) != s0
    s1 = cc.bundle_signature(b)
    st = (b / "manifest.json").stat()
    os.utime(b / "manifest.json", ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))
    assert cc.bundle_signature(b) != s1


def test_key_covers_kkbp_version_options_and_path(tmp_path):
    cc = _charcache()
    b = _bundle(tmp_path)
    opts = {"use_rigify": False, "separation_type": "by_material"}
    k = cc.cache_key(b, opts, kkbp="2026.11.25")
    assert k == cc.cache_key(b, dict(opts), kkbp="2026.11.25")
    assert k != cc.cache_key(b, opts, kkbp="2026.12.21")
    assert k != cc.cache_key(b, {**opts, "use_rigify": True}, kkbp="2026.11.25")
    blend, meta = cc.cache_paths(tmp_path / "cache", b, opts, kkbp="2026.11.25")
    assert blend.suffix == ".blend" and meta.suffix == ".json" and blend.stem == meta.stem
    assert blend.stem.startswith("20261218_Chara-") and k in blend.stem


def test_base_name_strips_blender_suffixes():
    cc = _charcache()
    assert cc.base_name("cf_m_tooth.002") == "cf_m_tooth"
    assert cc.base_name("Body Shader") == "Body Shader"
    assert cc.base_name("v1.2") == "v1.2"


def test_a_new_cache_file_drops_only_that_bundles_older_files(tmp_path):
    cc = _charcache()
    for n in ("Chara-aaaa.blend", "Chara-aaaa.json", "Chara-bbbb.blend", "Chara-bbbb.json",
              "Chara 2-cccc.blend", "Other-aaaa.blend"):
        (tmp_path / n).write_text("x")
    cc._drop_older(tmp_path / "Chara-bbbb.blend")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["Chara 2-cccc.blend", "Chara-bbbb.blend",
                                                          "Chara-bbbb.json", "Other-aaaa.blend"]


def test_names_with_dots_and_spaces_keep_their_key(tmp_path):
    cc = _charcache()
    b = tmp_path / "20261218163807_Ltsuki_綾波1.0 "
    b.mkdir()
    (b / "manifest.json").write_text("{}")
    blend, meta = cc.cache_paths(tmp_path, b, {}, kkbp="x")
    assert blend.name.endswith(".blend") and meta.name.endswith(".json")
    assert blend.stem == meta.stem and "." not in blend.stem
    assert blend.stem.rpartition("-")[2] == cc.cache_key(b, {}, kkbp="x")
