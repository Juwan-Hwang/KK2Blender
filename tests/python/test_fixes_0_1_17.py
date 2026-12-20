"""Add-on 0.1.17 look fixes that run without Blender."""


def test_subtitle_font_found_in_extra_font_folder(tmp_path, monkeypatch):
    from kk2blender import texts
    font = tmp_path / "NotoSansCJK-Bold.ttc"
    font.write_bytes(b"\0")
    monkeypatch.setenv(texts.FONT_DIRS_ENV, str(tmp_path))
    assert texts._font_file("Segoe UI", "みんなさん! welcome") == str(font)
    monkeypatch.setenv(texts.FONT_DIRS_ENV, "")
    found = texts._font_file("Segoe UI", "みんなさん!")
    assert found is None or not found.startswith(str(tmp_path))
