# -*- coding: utf-8 -*-
"""check_state.py — 校验结果的持久化（给设置页显示「上次校验」用）

依据 Browser-Limit #38 的诉求：
  「Store validation status in SettingsManager for quick display」

用户测过一次 Key 之后，下次打开设置应该能看到「上次校验：成功 · 1.2 秒 · 3 分钟前」，
而不是一片空白让人怀疑到底测没测过。

设计原则：
- 只存「非敏感」信息：成功/失败、耗时、时间戳、模型数。
  **绝不存 Key 本身**，只存它的短哈希前缀，用于判断「Key 变了没」。
- 按 (服务名, Key 哈希) 隔离：换了 Key，旧结果自动失效。
- 坏数据不崩，直接当没有。
"""

import hashlib
import json
import logging
import os
from petcore import json_store
import time

_log = logging.getLogger(__name__)

CACHE_NAME = "check_state.json"


def _key_fp(key):
    """Key 的短指纹（不存原文）。空 Key 返回空串。"""
    k = (key or "").strip()
    if not k:
        return ""
    try:
        return hashlib.sha256(k.encode("utf-8")).hexdigest()[:12]
    except Exception:
        return ""


def _path(app_dir):
    """校验结果文件路径（data\\state\\check_state.json）。

    优先用 consts 里算好的 DATA_STATE_DIR；app_dir 只作为回退
    （某些测试会直接传临时目录，那里没有 consts 的常量）。
    """
    try:
        from petcore import consts as _C
        if app_dir and os.path.abspath(app_dir) == os.path.abspath(_C.APP_DIR):
            return os.path.join(_C.DATA_STATE_DIR, CACHE_NAME)
    except Exception:
        pass
    return os.path.join(app_dir or ".", "data", "state", CACHE_NAME)


def _load(app_dir):
    try:
        with open(_path(app_dir), "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save(app_dir, data):
    if not json_store.save(_path(app_dir), data):
        _log.debug("保存校验状态失败")


def record(app_dir, kind, key, ok, elapsed_ms=0, models=0, err=""):
    """记一次校验结果。

    kind: "chat" / "vision"
    key:  用户的 Key（只取指纹，不存原文）
    ok:   成功与否
    elapsed_ms: 耗时（毫秒）
    models: 找到几个可用模型
    err:  失败原因（截断保存）
    """
    fp = _key_fp(key)
    if not fp:
        return
    data = _load(app_dir)
    bucket = data.get(kind) if isinstance(data.get(kind), dict) else {}
    bucket[fp] = {
        "ok": bool(ok),
        "ts": time.time(),
        "elapsed_ms": int(elapsed_ms or 0),
        "models": int(models or 0),
        "err": str(err or "")[:120],
    }
    # 每个 kind 最多留 8 条，避免无限增长
    if len(bucket) > 8:
        items = sorted(bucket.items(), key=lambda kv: kv[1].get("ts") or 0)
        bucket = dict(items[-8:])
    data[kind] = bucket
    _save(app_dir, data)


def get(app_dir, kind, key):
    """取上次校验结果。没有 / Key 变了 → None。"""
    fp = _key_fp(key)
    if not fp:
        return None
    data = _load(app_dir)
    bucket = data.get(kind)
    if not isinstance(bucket, dict):
        return None
    rec = bucket.get(fp)
    return rec if isinstance(rec, dict) else None


def clear(app_dir, kind, key):
    """清掉某条记录（改 Key 或清除 Key 时用）。"""
    fp = _key_fp(key)
    if not fp:
        return
    data = _load(app_dir)
    bucket = data.get(kind)
    if isinstance(bucket, dict) and fp in bucket:
        bucket.pop(fp, None)
        data[kind] = bucket
        _save(app_dir, data)


def ago_text(ts):
    """把时间戳转成「3 分钟前」这种口语。"""
    try:
        d = max(0, time.time() - float(ts or 0))
    except Exception:
        return ""
    if d < 60:
        return "刚刚"
    if d < 3600:
        return "%d 分钟前" % int(d // 60)
    if d < 86400:
        return "%d 小时前" % int(d // 3600)
    return "%d 天前" % int(d // 86400)


def summary_line(rec):
    """把一条记录渲染成一行给人看的文字。"""
    if not isinstance(rec, dict):
        return ""
    ago = ago_text(rec.get("ts"))
    if rec.get("ok"):
        ms = int(rec.get("elapsed_ms") or 0)
        n = int(rec.get("models") or 0)
        bits = ["上次校验：成功"]
        if ms > 0:
            bits.append("%.1f 秒" % (ms / 1000.0))
        if n > 0:
            bits.append("%d 个模型" % n)
        if ago:
            bits.append(ago)
        return " · ".join(bits)
    err = str(rec.get("err") or "失败")[:40]
    return "上次校验：失败（%s）%s" % (err, (" · " + ago) if ago else "")
