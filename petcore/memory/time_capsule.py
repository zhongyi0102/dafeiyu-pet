# -*- coding: utf-8 -*-
"""time_capsule.py — 伴侣记忆时光胶囊（Companion Memory Time Capsule）。

一键导出与恢复 `<app_dir>/data/memory/` 下的全部伴侣记忆文件
（长期记忆、用户画像、惦记清单、自我模型、关系里程碑、摘要、日记等）
为单个可移植 `.zip` 压缩包，并附带 `manifest.json`（版本、导出时间、
文件清单、SHA-256 校验和与文件总数）。

安全与工程约束：
- 严格零 Qt 依赖，仅使用 Python 标准库。
- 导出绝不包含 API Key、`config.json` 或 `data/memory/` 之外的任何文件。
- 恢复严格校验 zip 路径（拒绝 `..` 路径穿越、绝对路径、符号链接、非白名单扩展名）、
  校验 SHA-256、恢复前自动备份既有目录，并逐文件原子写入。
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import shutil
import stat
import tempfile
import zipfile
from typing import Any

CAPSULE_VERSION = 1
MANIFEST_FILENAME = "manifest.json"
MEMORY_PREFIX = "memory/"
ALLOWED_EXTENSIONS = frozenset({".json", ".jsonl", ".md", ".txt"})
MAX_MEMBER_BYTES = 50 * 1024 * 1024
MAX_TOTAL_BYTES = 200 * 1024 * 1024


def _memory_dir(app_dir: str | os.PathLike[str]) -> str:
    """返回 `<app_dir>/data/memory` 绝对路径。"""
    return os.path.join(os.path.abspath(os.fspath(app_dir)), "data", "memory")


def _utc_now_iso() -> str:
    """返回 UTC ISO-8601 时间戳（精确到秒）。"""
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256_bytes(data: bytes) -> str:
    """计算字节串的 SHA-256 十六进制摘要。"""
    return hashlib.sha256(data).hexdigest()


def _is_within(root: str, candidate: str) -> bool:
    """判断 candidate 规范路径是否位于 root 目录内部。"""
    root_abs = os.path.abspath(root)
    cand_abs = os.path.abspath(candidate)
    try:
        return os.path.commonpath([root_abs, cand_abs]) == root_abs
    except ValueError:
        return False


def _is_zip_symlink(info: zipfile.ZipInfo) -> bool:
    """检查 ZipInfo 是否为符号链接条目。"""
    mode = (info.external_attr >> 16) & 0o170000
    return mode == stat.S_IFLNK


def _validate_member_name(name: str) -> tuple[str | None, str]:
    """校验压缩包内成员路径，返回 (目标相对路径, 错误信息)。

    对于目录条目或 manifest.json，由调用方单独处理；此函数用于普通数据文件。
    """
    if not name or "\x00" in name:
        return None, f"invalid member name: {name!r}"
    if "\\" in name or name.startswith("/"):
        return None, f"unsafe path separator or absolute path: {name}"
    if len(name) >= 2 and name[1] == ":":
        return None, f"drive-qualified path rejected: {name}"

    parts = name.split("/")
    for part in parts:
        if part in ("", ".", ".."):
            return None, f"path traversal or empty segment rejected: {name}"

    rel = name[len(MEMORY_PREFIX):] if name.startswith(MEMORY_PREFIX) else name
    if not rel:
        return None, f"empty relative path: {name}"

    ext = os.path.splitext(rel)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        return None, f"disallowed file extension: {name}"

    return rel, ""


def _collect_memory_files(mem_dir: str) -> list[tuple[str, str]]:
    """收集 `<app_dir>/data/memory/` 下所有白名单普通文件，返回 (arcname, full_path) 列表。"""
    if not os.path.isdir(mem_dir):
        return []
    mem_real = os.path.realpath(mem_dir)
    collected: list[tuple[str, str]] = []

    for dirpath, dirnames, filenames in os.walk(mem_dir, followlinks=False):
        dirnames[:] = sorted(
            d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))
        )
        for fname in sorted(filenames):
            full = os.path.join(dirpath, fname)
            if os.path.islink(full) or not os.path.isfile(full):
                continue
            real_file = os.path.realpath(full)
            if not _is_within(mem_real, real_file):
                continue
            ext = os.path.splitext(fname)[1].lower()
            if ext not in ALLOWED_EXTENSIONS:
                continue
            rel = os.path.relpath(full, mem_dir).replace("\\", "/")
            collected.append((f"{MEMORY_PREFIX}{rel}", full))

    collected.sort(key=lambda item: item[0])
    return collected


def _atomic_write_bytes(dest_path: str, data: bytes) -> None:
    """将字节内容原子写入目标路径。"""
    parent = os.path.dirname(os.path.abspath(dest_path))
    os.makedirs(parent, exist_ok=True)
    tmp_path = ""
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=parent, prefix=".tmp_capsule_", delete=False
        ) as fp:
            tmp_path = fp.name
            fp.write(data)
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(tmp_path, dest_path)
    except Exception:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise


def _parse_and_validate_zip(
    zf: zipfile.ZipFile,
) -> tuple[dict[str, Any] | None, list[tuple[str, str, bytes]], str]:
    """校验打开的 ZipFile，返回 (manifest, [(arcname, rel_path, data)], error)。"""
    infos = zf.infolist()
    manifest_info: zipfile.ZipInfo | None = None
    data_entries: list[tuple[zipfile.ZipInfo, str]] = []
    seen_rels: set[str] = set()
    total_bytes = 0

    for info in infos:
        if _is_zip_symlink(info):
            return None, [], f"symlink entry rejected: {info.filename}"
        if info.is_dir():
            if ".." in info.filename.replace("\\", "/").split("/"):
                return None, [], f"unsafe directory entry: {info.filename}"
            continue
        if info.filename == MANIFEST_FILENAME:
            if manifest_info is not None:
                return None, [], "duplicate manifest.json"
            manifest_info = info
            continue

        rel, err = _validate_member_name(info.filename)
        if err or rel is None:
            return None, [], err
        if rel in seen_rels:
            return None, [], f"duplicate target path: {rel}"
        seen_rels.add(rel)

        if info.file_size > MAX_MEMBER_BYTES:
            return None, [], f"member exceeds size limit: {info.filename}"
        total_bytes += info.file_size
        if total_bytes > MAX_TOTAL_BYTES:
            return None, [], "archive exceeds total extracted size limit"
        data_entries.append((info, rel))

    if manifest_info is None:
        return None, [], "missing manifest.json"

    try:
        manifest = json.loads(zf.read(manifest_info).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, OSError) as exc:
        return None, [], f"invalid manifest.json: {exc}"
    if not isinstance(manifest, dict):
        return None, [], "manifest.json must be a JSON object"

    checksums = manifest.get("checksums")
    if checksums is not None and not isinstance(checksums, dict):
        return None, [], "manifest checksums must be a JSON object"

    payloads: list[tuple[str, str, bytes]] = []
    present_names: set[str] = set()
    for info, rel in data_entries:
        raw = zf.read(info)
        if len(raw) > MAX_MEMBER_BYTES:
            return None, [], f"member exceeds size limit: {info.filename}"
        present_names.add(info.filename)
        if isinstance(checksums, dict) and info.filename in checksums:
            expected = str(checksums[info.filename]).lower()
            actual = _sha256_bytes(raw)
            if actual != expected:
                return None, [], f"checksum mismatch: {info.filename}"
        payloads.append((info.filename, rel, raw))

    if isinstance(checksums, dict):
        for listed in checksums:
            if listed not in present_names:
                return None, [], f"missing file listed in manifest: {listed}"

    return manifest, payloads, ""


def _create_backup_dir(app_dir: str, mem_dir: str) -> str:
    """当 mem_dir 存在且非空时，在 `<app_dir>/data/memory_backup_<ts>/` 创建备份。"""
    if not os.path.isdir(mem_dir):
        return ""
    has_any = any(os.scandir(mem_dir))
    if not has_any:
        return ""

    data_root = os.path.join(os.path.abspath(app_dir), "data")
    os.makedirs(data_root, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = os.path.join(data_root, f"memory_backup_{ts}")
    if os.path.exists(backup_dir):
        ms = datetime.datetime.now().strftime("%f")
        backup_dir = os.path.join(data_root, f"memory_backup_{ts}_{ms}")

    shutil.copytree(mem_dir, backup_dir, symlinks=False)
    return backup_dir


def export_time_capsule(app_dir: str, dest_zip: str) -> dict[str, Any]:
    """将 `<app_dir>/data/memory/` 打包为时光胶囊 `.zip` 文件。"""
    mem_dir = _memory_dir(app_dir)
    dest_abs = os.path.abspath(os.fspath(dest_zip))
    dest_parent = os.path.dirname(dest_abs)
    os.makedirs(dest_parent, exist_ok=True)

    entries = _collect_memory_files(mem_dir)
    file_list: list[str] = []
    checksums: dict[str, str] = {}

    tmp_path = ""
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=dest_parent, prefix=".tmp_capsule_", suffix=".zip", delete=False
        ) as fp:
            tmp_path = fp.name

        with zipfile.ZipFile(tmp_path, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            for arcname, full_path in entries:
                with open(full_path, "rb") as src:
                    raw = src.read()
                zf.writestr(arcname, raw)
                file_list.append(arcname)
                checksums[arcname] = _sha256_bytes(raw)

            manifest: dict[str, Any] = {
                "version": CAPSULE_VERSION,
                "exported_at": _utc_now_iso(),
                "total_files": len(file_list),
                "files": file_list,
                "checksums": checksums,
            }
            manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
            zf.writestr(MANIFEST_FILENAME, manifest_bytes)

        os.replace(tmp_path, dest_abs)
    except Exception:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise

    return {
        "path": os.fspath(dest_zip),
        "files": len(file_list),
        "bytes": os.path.getsize(dest_abs),
        "manifest": manifest,
    }


def inspect_time_capsule(zip_path: str) -> dict[str, Any]:
    """在不解压的前提下校验并汇总时光胶囊内容。"""
    path = os.fspath(zip_path)
    if not os.path.isfile(path):
        return {"valid": False, "files": 0, "exported_at": "", "error": "file not found"}
    try:
        with zipfile.ZipFile(path, mode="r") as zf:
            manifest, payloads, err = _parse_and_validate_zip(zf)
    except (zipfile.BadZipFile, OSError) as exc:
        return {"valid": False, "files": 0, "exported_at": "", "error": str(exc)}

    if err or manifest is None:
        return {"valid": False, "files": 0, "exported_at": "", "error": err or "invalid capsule"}

    return {
        "valid": True,
        "files": len(payloads),
        "exported_at": str(manifest.get("exported_at") or ""),
        "error": "",
    }


def restore_time_capsule(
    app_dir: str,
    zip_path: str,
    *,
    create_backup: bool = True,
) -> dict[str, Any]:
    """校验时光胶囊并将记忆文件原子恢复至 `<app_dir>/data/memory/`。"""
    path = os.fspath(zip_path)
    if not os.path.isfile(path):
        raise ValueError(f"time capsule not found: {path}")

    try:
        with zipfile.ZipFile(path, mode="r") as zf:
            manifest, payloads, err = _parse_and_validate_zip(zf)
    except (zipfile.BadZipFile, OSError) as exc:
        raise ValueError(f"invalid zip archive: {exc}") from exc

    if err or manifest is None:
        raise ValueError(err or "invalid time capsule")

    mem_dir = _memory_dir(app_dir)
    backup_dir = _create_backup_dir(app_dir, mem_dir) if create_backup else ""

    os.makedirs(mem_dir, exist_ok=True)
    restored = 0
    for _arcname, rel_path, raw in payloads:
        target = os.path.abspath(os.path.join(mem_dir, *rel_path.split("/")))
        if not _is_within(mem_dir, target):
            raise ValueError(f"resolved target escapes memory dir: {rel_path}")
        _atomic_write_bytes(target, raw)
        restored += 1

    return {"restored": restored, "backup_dir": backup_dir}
