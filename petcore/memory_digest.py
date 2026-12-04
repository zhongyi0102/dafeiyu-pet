# -*- coding: utf-8 -*-
"""记忆层级摘要（日 → 周 → 月）。

解决「长期对话后细节淹没」：碎片记忆按时间归拢，逐层压缩成结论。
只有最上层（月）进 prompt，避免 token 爆炸。

存储：memory_digest.json
  {
    "day":   {"2026-11-28": {"text": "...", "ids": [1,2,3]}},
    "week":  {"2026-W48":   {"text": "...", "days": ["2026-11-24", ...]}},
    "month": {"2026-11":    {"text": "...", "weeks": ["2026-W48", ...]}}
  }

职责单一：只做归档与渲染。调模型的部分在 app 层，本模块只提供 prompt 与解析。
"""
import datetime as _dt
import json
import logging
import os

from petcore import json_store
from petcore.consts import log

CACHE_NAME = "memory_digest.json"
MAX_MONTH_INJECT = 3       # 最多注入几个月
MAX_WEEK_INJECT = 4

DIGEST_PROMPT = """把下面这些记忆压缩成一段简短结论。

要求：
- 只保留「关于用户的事实」，不写过程、不写对话
- 合并同类项，去掉重复
- 每条不超过 40 字，总共不超过 {budget} 字
- 输出纯文本，每行一条，不要编号，不要解释

## 待压缩的记忆
{memories}"""


def cache_path(app_dir):
    """记忆摘要缓存路径（data\\memory\\memory_digest.json）。"""
    try:
        from petcore import consts as _C
        if app_dir and os.path.abspath(app_dir) == os.path.abspath(_C.APP_DIR):
            return os.path.join(_C.DATA_MEMORY_DIR, CACHE_NAME)
    except Exception:
        pass
    return os.path.join(app_dir, "data", "memory", CACHE_NAME)


def load(app_dir):
    """读摘要缓存；损坏或不存在返回空结构。"""
    empty = {"day": {}, "week": {}, "month": {}}
    p = cache_path(app_dir)
    if not os.path.exists(p):
        return empty
    try:
        with open(p, "r", encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict):
            return empty
        for k in ("day", "week", "month"):
            if not isinstance(d.get(k), dict):
                d[k] = {}
        return d
    except Exception as ex:
        log("[摘要] 读取失败: %s" % ex, logging.WARNING)
        return empty


def save(app_dir, data):
    p = cache_path(app_dir)
    try:
        json_store.save(p, data, indent=1)
        return True
    except Exception as ex:
        log("[摘要] 保存失败: %s" % ex, logging.WARNING)
        return False


# ---------- 时间归组 ----------

def day_key(ts):
    """'2026-11-28 10:00:00' → '2026-11-28'。"""
    s = str(ts or "").strip()
    return s[:10] if len(s) >= 10 else ""


def week_key(ts):
    """'2026-11-28 10:00:00' → '2026-W48'。"""
    s = str(ts or "").strip()[:10]
    try:
        d = _dt.date.fromisoformat(s)
        y, w, _ = d.isocalendar()
        return "%d-W%02d" % (y, w)
    except Exception:
        return ""


def month_key(ts):
    """'2026-11-28 10:00:00' → '2026-11'。"""
    s = str(ts or "").strip()
    return s[:7] if len(s) >= 7 else ""


def group_items(items, level="day"):
    """按层级把记忆分组。返回 {key: [记忆]}。"""
    fn = {"day": day_key, "week": week_key, "month": month_key}.get(level, day_key)
    out = {}
    for m in items:
        k = fn(m.get("time"))
        if not k:
            continue
        out.setdefault(k, []).append(m)
    return out


# ---------- prompt 与解析 ----------

def build_prompt(items, budget=120):
    """把一组记忆拼成压缩提示词。"""
    lines = []
    for m in items:
        t = (m.get("text") or "").strip()
        if t:
            lines.append("- " + t[:120])
    return DIGEST_PROMPT.replace("{budget}", str(budget)).replace(
        "{memories}", "\n".join(lines) if lines else "（无）")


def parse_digest(raw_text, max_chars=400):
    """解析压缩结果：按行取，去空行，去编号。"""
    txt = (raw_text or "").strip()
    if not txt:
        return ""
    if txt.startswith("```"):
        txt = "\n".join(ln for ln in txt.split("\n")
                        if not ln.strip().startswith("```")).strip()
    out = []
    for ln in txt.split("\n"):
        s = ln.strip().lstrip("-•*·").strip()
        s = __import__("re").sub(r"^\d+[.、)]\s*", "", s)
        if s:
            out.append(s)
    return "\n".join(out)[:max_chars]


# ---------- 渲染进 prompt ----------

def render(data, month_limit=MAX_MONTH_INJECT):
    """把摘要渲染成可注入 prompt 的文本。只取最近的几个月。"""
    try:
        months = sorted((data.get("month") or {}).items(), reverse=True)
        months = months[:month_limit]
        if not months:
            return ""
        lines = []
        for k, v in months:
            t = (v or {}).get("text") or ""
            if t:
                lines.append("【%s】\n%s" % (k, t))
        if not lines:
            return ""
        return "\n\n【长期印象】\n" + "\n\n".join(lines)
    except Exception:
        return ""


def upsert(data, level, key, text, refs=None):
    """写入一条摘要。level: day / week / month。"""
    try:
        bucket = data.setdefault(level, {})
        old = bucket.get(key) or {}
        rec = {"text": text}
        rk = {"day": "ids", "week": "days", "month": "weeks"}[level]
        merged = list(old.get(rk) or [])
        for r in (refs or []):
            if r not in merged:
                merged.append(r)
        rec[rk] = merged
        bucket[key] = rec
        return True
    except Exception:
        return False


def prune(data, keep_days=60):
    """清掉太老的日摘要（周/月保留）。"""
    try:
        cutoff = (_dt.date.today() - _dt.timedelta(days=keep_days)).isoformat()
        days = data.get("day") or {}
        for k in list(days.keys()):
            if k < cutoff:
                del days[k]
        return True
    except Exception:
        return False
