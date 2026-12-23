# -*- coding: utf-8 -*-
"""cover_sepcache.py — 翻唱「下载+人声分离」结果缓存（重唱同曲直接跳过两步）。

缓存目录：<cover_dir>/_sep_cache/<key>/{vocals.wav, inst.wav, meta.json}

key 防误命中：sha1(严格归一化的整条查询 | quick 标志 | 分离参数指纹)
  - 严格归一化保留歌手词（不像 norm_song_key 只取首词），避免同名不同歌手/版本串缓存
  - 分离参数指纹 = _separate.py 内容哈希 + DFY_UVR_MODEL/SEGMENT 环境变量 + 缓存格式版本
    （换模型/改脚本/改参数后旧缓存自动失效）
  - 条目有 TTL（默认 30 天），过期视为未命中

容量：最近使用 LRU，最多 MAX_ENTRIES 首 / MAX_BYTES 字节。
cover_library.cleanup_cover_dir 必须跳过本目录（见 CACHE_DIRNAME）。
"""
import hashlib
import json
import logging
import os
import re
import shutil
import time

CACHE_DIRNAME = "_sep_cache"
CACHE_VERSION = "1"
MAX_ENTRIES = 8
MAX_BYTES = 2 * 1024 ** 3
TTL_SEC = 30 * 86400
_META = "meta.json"

_logger = logging.getLogger("dafeiyu")


def _strict_norm(text):
    return re.sub(r"[\W_]+", "", str(text or "").casefold())


def params_fingerprint(script_path=""):
    h = hashlib.sha1()
    h.update(CACHE_VERSION.encode())
    for k in ("DFY_UVR_MODEL", "DFY_UVR_SEGMENT", "DFY_VOCAL_SEP_ENGINE",
              "DFY_VOCAL_SEP_MODEL", "DFY_VOCAL_SEP_OVERLAP"):
        h.update(("%s=%s;" % (k, os.environ.get(k, ""))).encode())
    try:
        with open(script_path, "rb") as f:
            h.update(f.read())
    except OSError:
        h.update(b"noscript")
    return h.hexdigest()[:12]


def make_key(query, quick, script_path=""):
    raw = "%s|%d|%s" % (_strict_norm(query), 1 if quick else 0,
                        params_fingerprint(script_path))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _root(work):
    return os.path.join(work, CACHE_DIRNAME)


def _dir_bytes(d):
    n = 0
    for f in os.listdir(d):
        try:
            n += os.path.getsize(os.path.join(d, f))
        except OSError:
            pass
    return n


def lookup(work, key, out_dir):
    """命中则把 vocals/inst 复制进 out_dir，返回 (vocals, inst, name, artist)；否则 None。"""
    d = os.path.join(_root(work), key)
    try:
        with open(os.path.join(d, _META), encoding="utf-8") as f:
            meta = json.load(f)
        voc = os.path.join(d, "vocals.wav")
        inst = os.path.join(d, "inst.wav")
        if meta.get("key") != key or os.path.getsize(voc) < 1000:
            return None
        if time.time() - float(meta.get("created", 0)) > TTL_SEC:
            return None
        has_inst = bool(meta.get("has_inst")) and os.path.isfile(inst)
        ov = os.path.join(out_dir, "vocals.wav")
        shutil.copy2(voc, ov)
        oi = ""
        if has_inst:
            oi = os.path.join(out_dir, "inst.wav")
            shutil.copy2(inst, oi)
        meta["last_used"] = time.time()
        with open(os.path.join(d, _META), "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False)
        return ov, oi, meta.get("name", ""), meta.get("artist", "")
    except (OSError, ValueError):
        return None


def store(work, key, vocals, inst, name, artist):
    """写入缓存（先写临时目录再改名，防止半成品被命中），随后做 LRU 清理。失败只记日志。"""
    try:
        root = _root(work)
        os.makedirs(root, exist_ok=True)
        tmp = os.path.join(root, "%s.tmp%d" % (key, os.getpid()))
        shutil.rmtree(tmp, ignore_errors=True)
        os.makedirs(tmp)
        shutil.copy2(vocals, os.path.join(tmp, "vocals.wav"))
        has_inst = bool(inst) and os.path.isfile(inst)
        if has_inst:
            shutil.copy2(inst, os.path.join(tmp, "inst.wav"))
        now = time.time()
        with open(os.path.join(tmp, _META), "w", encoding="utf-8") as f:
            json.dump({"key": key, "name": name, "artist": artist,
                       "has_inst": has_inst, "created": now, "last_used": now},
                      f, ensure_ascii=False)
        final = os.path.join(root, key)
        shutil.rmtree(final, ignore_errors=True)
        os.replace(tmp, final)
        prune(work)
    except OSError as ex:
        _logger.warning("[翻唱] 分离缓存写入失败（不影响翻唱）: %s", ex)


def prune(work, max_entries=MAX_ENTRIES, max_bytes=MAX_BYTES):
    """按最近使用时间淘汰，直到条目数/总大小满足上限；清掉残留临时目录与过期条目。"""
    root = _root(work)
    if not os.path.isdir(root):
        return 0
    items = []
    removed = 0
    for e in os.scandir(root):
        if not e.is_dir():
            continue
        try:
            with open(os.path.join(e.path, _META), encoding="utf-8") as f:
                m = json.load(f)
            used = float(m.get("last_used", 0))
            created = float(m.get("created", 0))
        except (OSError, ValueError):
            shutil.rmtree(e.path, ignore_errors=True)  # 无 meta 的残留/半成品
            removed += 1
            continue
        if time.time() - created > TTL_SEC:
            shutil.rmtree(e.path, ignore_errors=True)
            removed += 1
            continue
        items.append([used, e.path, _dir_bytes(e.path)])
    items.sort(key=lambda x: x[0], reverse=True)
    total = 0
    for i, (_u, path, size) in enumerate(items):
        total += size
        if i >= max_entries or total > max_bytes:
            shutil.rmtree(path, ignore_errors=True)
            total -= size
            removed += 1
    return removed
