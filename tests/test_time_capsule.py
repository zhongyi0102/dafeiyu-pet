# -*- coding: utf-8 -*-
"""Tests for petcore.memory.time_capsule (Companion Memory Time Capsule)."""

from __future__ import annotations

import json
import os
import stat
import zipfile

import pytest

os.environ["DFY_TEST_MODE"] = "1"

from petcore.memory.time_capsule import (
    MANIFEST_FILENAME,
    export_time_capsule,
    inspect_time_capsule,
    restore_time_capsule,
)


def _seed_memory(app_dir) -> None:
    mem = app_dir / "data" / "memory"
    (mem / "diaries").mkdir(parents=True, exist_ok=True)
    (mem / "user_portrait.json").write_text(
        json.dumps({"name": "大肥鱼主人", "likes": ["奶茶"]}, ensure_ascii=False),
        encoding="utf-8",
    )
    (mem / "care_threads.json").write_text(
        json.dumps([{"id": "t1", "topic": "面试"}], ensure_ascii=False),
        encoding="utf-8",
    )
    (mem / "self_model.json").write_text('{"mood": "warm"}', encoding="utf-8")
    (mem / "relationship_milestones.json").write_text('[{"day": 100}]', encoding="utf-8")
    (mem / "events.jsonl").write_text('{"k": 1}\n{"k": 2}\n', encoding="utf-8")
    (mem / "diaries" / "2026-12-22.md").write_text("# 今天很开心\n一起散步了。", encoding="utf-8")
    (mem / "digest.txt").write_text("daily summary", encoding="utf-8")


def test_round_trip_export_inspect_restore(tmp_path):
    src_app = tmp_path / "src_app"
    dst_app = tmp_path / "dst_app"
    _seed_memory(src_app)

    capsule_zip = tmp_path / "out" / "capsule.zip"
    exported = export_time_capsule(str(src_app), str(capsule_zip))

    assert exported["path"] == str(capsule_zip)
    assert exported["files"] == 7
    assert exported["bytes"] > 0
    assert exported["manifest"]["total_files"] == 7
    assert len(exported["manifest"]["checksums"]) == 7

    info = inspect_time_capsule(str(capsule_zip))
    assert info["valid"] is True
    assert info["files"] == 7
    assert info["exported_at"] == exported["manifest"]["exported_at"]
    assert info["error"] == ""

    restored = restore_time_capsule(str(dst_app), str(capsule_zip))
    assert restored["restored"] == 7
    assert restored["backup_dir"] == ""

    assert json.loads((dst_app / "data" / "memory" / "user_portrait.json").read_text("utf-8")) == {
        "name": "大肥鱼主人",
        "likes": ["奶茶"],
    }
    assert (dst_app / "data" / "memory" / "diaries" / "2026-12-22.md").read_text("utf-8") == (
        "# 今天很开心\n一起散步了。"
    )
    assert (dst_app / "data" / "memory" / "digest.txt").read_text("utf-8") == "daily summary"


def test_restore_creates_pre_restore_backup(tmp_path):
    src_app = tmp_path / "src_app"
    dst_app = tmp_path / "dst_app"
    _seed_memory(src_app)

    old_mem = dst_app / "data" / "memory"
    old_mem.mkdir(parents=True)
    (old_mem / "user_portrait.json").write_text('{"name": "old"}', encoding="utf-8")

    capsule_zip = tmp_path / "capsule.zip"
    export_time_capsule(str(src_app), str(capsule_zip))

    res = restore_time_capsule(str(dst_app), str(capsule_zip), create_backup=True)
    assert res["restored"] == 7
    assert res["backup_dir"] != ""
    assert os.path.isdir(res["backup_dir"])
    assert "memory_backup_" in os.path.basename(res["backup_dir"])
    assert json.loads(
        (dst_app / "data" / os.path.basename(res["backup_dir"]) / "user_portrait.json").read_text("utf-8")
    ) == {"name": "old"}
    assert json.loads((old_mem / "user_portrait.json").read_text("utf-8"))["name"] == "大肥鱼主人"


def test_rejects_path_traversal_zip(tmp_path):
    bad_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("../evil.txt", b"pwned")
        zf.writestr(
            MANIFEST_FILENAME,
            json.dumps({"version": 1, "exported_at": "2026-12-22T00:00:00Z", "files": [], "checksums": {}}),
        )

    info = inspect_time_capsule(str(bad_zip))
    assert info["valid"] is False
    assert info["error"] != ""

    target_app = tmp_path / "target_app"
    with pytest.raises(ValueError):
        restore_time_capsule(str(target_app), str(bad_zip))
    assert not (target_app / "data" / "evil.txt").exists()


def test_rejects_symlink_and_disallowed_extension(tmp_path):
    sym_zip = tmp_path / "symlink.zip"
    with zipfile.ZipFile(sym_zip, "w") as zf:
        zi = zipfile.ZipInfo("memory/link.json")
        zi.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(zi, b"/etc/passwd")
        zf.writestr(
            MANIFEST_FILENAME,
            json.dumps({"version": 1, "exported_at": "2026-12-22T00:00:00Z", "files": [], "checksums": {}}),
        )
    assert inspect_time_capsule(str(sym_zip))["valid"] is False

    ext_zip = tmp_path / "bad_ext.zip"
    with zipfile.ZipFile(ext_zip, "w") as zf:
        zf.writestr("memory/payload.py", b"print('boom')")
        zf.writestr(
            MANIFEST_FILENAME,
            json.dumps({"version": 1, "exported_at": "2026-12-22T00:00:00Z", "files": [], "checksums": {}}),
        )
    assert inspect_time_capsule(str(ext_zip))["valid"] is False
    with pytest.raises(ValueError):
        restore_time_capsule(str(tmp_path / "app"), str(ext_zip))


def test_rejects_tampered_checksum(tmp_path):
    src_app = tmp_path / "src_app"
    _seed_memory(src_app)
    capsule_zip = tmp_path / "capsule.zip"
    export_time_capsule(str(src_app), str(capsule_zip))

    tampered_zip = tmp_path / "tampered.zip"
    with zipfile.ZipFile(capsule_zip, "r") as zin, zipfile.ZipFile(tampered_zip, "w") as zout:
        for item in zin.infolist():
            data = zin.read(item)
            if item.filename == "memory/self_model.json":
                data = b'{"mood": "tampered"}'
            zout.writestr(item, data)

    info = inspect_time_capsule(str(tampered_zip))
    assert info["valid"] is False
    assert "checksum" in info["error"].lower()

    dst_app = tmp_path / "dst_app"
    with pytest.raises(ValueError, match="checksum"):
        restore_time_capsule(str(dst_app), str(tampered_zip))
    assert not (dst_app / "data" / "memory" / "self_model.json").exists()


def test_handles_empty_memory_cleanly(tmp_path):
    empty_app = tmp_path / "empty_app"
    capsule_zip = tmp_path / "empty_capsule.zip"

    exported = export_time_capsule(str(empty_app), str(capsule_zip))
    assert exported["files"] == 0
    assert exported["bytes"] > 0
    assert exported["manifest"]["total_files"] == 0

    info = inspect_time_capsule(str(capsule_zip))
    assert info["valid"] is True
    assert info["files"] == 0

    dst_app = tmp_path / "dst_app"
    restored = restore_time_capsule(str(dst_app), str(capsule_zip))
    assert restored["restored"] == 0
    assert restored["backup_dir"] == ""


def test_never_leaks_config_json_or_non_memory_files(tmp_path):
    app_dir = tmp_path / "app"
    _seed_memory(app_dir)
    (app_dir / "config.json").write_text('{"api_key": "sk-secret-do-not-leak"}', encoding="utf-8")
    (app_dir / "data" / "config.json").write_text('{"api_key": "sk-secret-2"}', encoding="utf-8")
    (app_dir / "data" / "memory" / "binary.exe").write_bytes(b"MZ...")

    capsule_zip = tmp_path / "safe.zip"
    exported = export_time_capsule(str(app_dir), str(capsule_zip))
    assert exported["files"] == 7

    with zipfile.ZipFile(capsule_zip, "r") as zf:
        names = set(zf.namelist())
        assert not any("config.json" in n for n in names)
        assert not any(n.endswith(".exe") for n in names)
        for n in names:
            assert b"sk-secret" not in zf.read(n)
