# -*- coding: utf-8 -*-
"""self_model.py — 自我认知的自动更新

设计依据（private-machine 的 A18 设计）
----------------------------------------
> 「A one-off private speculation **must not** become a permanent identity
> verdict.」（**一次性的私下猜测不能变成永久的身份判断**）

> 「Distinguish **current self-concept** from **autobiographical narrative**.
> Both remain revisable. **Neither can replace original events.**」

> 「New evidence can change a narrative while **preserving its prior versions**.」

三条铁律
--------
1. **单次观察不写死**：同一条认识要重复出现 ≥2 次才进 self_model
2. **保留历史版本**：每次更新都记下旧值，可回滚
3. **只写自省层**：宪法层（身份/性格/底线）永不触碰

纯逻辑模块：不依赖 Qt（worker 在 app_self.py 里）。
"""

import hashlib
import json
import logging
import os
from petcore import json_store
import re

_log = logging.getLogger(__name__)

# 同一条认识要出现几次才采信
CONFIRM_COUNT = 2

# self_model 最多几条（预算 200 字，每条约 40 字）
MAX_ITEMS = 4

# 历史版本最多保留几条
MAX_HISTORY = 10

CACHE_NAME = "self_model.json"


def cache_path(app_dir):
    """自我认知缓存路径（data\\memory\\self_model.json）。"""
    try:
        from petcore import consts as _C
        if app_dir and os.path.abspath(app_dir) == os.path.abspath(_C.APP_DIR):
            return os.path.join(_C.DATA_MEMORY_DIR, CACHE_NAME)
    except Exception:
        pass
    return os.path.join(app_dir, "data", "memory", CACHE_NAME)


def _as_str(v):
    try:
        return str(v or "").strip()
    except Exception:
        return ""


def load_state(app_dir):
    """读自我认知状态。返回 {"items": [...], "history": [...], "seen": {...}}。"""
    p = cache_path(app_dir)
    try:
        with open(p, "r", encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict):
            raise ValueError("bad")
        return {
            "items": [str(x) for x in (d.get("items") or []) if str(x).strip()],
            "history": list(d.get("history") or [])[-MAX_HISTORY:],
            "seen": dict(d.get("seen") or {}),
        }
    except Exception:
        return {"items": [], "history": [], "seen": {}}


def save_state(app_dir, state):
    try:
        json_store.save(cache_path(app_dir), {
            "items": list(state.get("items") or [])[:MAX_ITEMS],
            "history": list(state.get("history") or [])[-MAX_HISTORY:],
            "seen": dict(state.get("seen") or {}),
        })
    except Exception as ex:
        _log.warning("保存自我认知失败: %s: %s", type(ex).__name__, ex)


def _norm_key(text):
    """归一化文本作为去重键（去标点空白、转小写）。"""
    t = re.sub(r"[\s，。、；：！？,.;:!?「」『』\"'（）()…—-]+", "", _as_str(text))
    return t.lower()[:80]


def observe(app_dir, candidates):
    """提交一批「她对自己的新观察」，按确认次数决定是否采信。

    candidates: 文本列表（一次反思产出的几条）
    返回 (采信的条目列表, 状态)。

    规则（照 A18 的「一次性猜测不能变永久结论」）：
      第一次看到 → 只记次数，不进 self_model
      第二次看到 → 采信，写入 items
      已经在 items 里的 → 只更新时间
    """
    st = load_state(app_dir)
    seen = dict(st.get("seen") or {})
    items = list(st.get("items") or [])
    adopted = []

    for raw in (candidates or []):
        text = _as_str(raw)
        if not text or len(text) < 4:
            continue
        # 单条太长截断（self_model 预算有限）
        text = text[:80]
        key = _norm_key(text)
        if not key:
            continue
        cnt = int(seen.get(key) or 0) + 1
        seen[key] = cnt

        if cnt < CONFIRM_COUNT:
            _log.info("[自省] 首次观察（不采信）: %s", text[:30])
            continue
        # 已经在 items 里就不重复加
        if any(_norm_key(x) == key for x in items):
            continue
        items.append(text)
        adopted.append(text)

    # 超预算：丢最早的
    if len(items) > MAX_ITEMS:
        items = items[-MAX_ITEMS:]

    # 有采信就记历史
    if adopted:
        st["history"].append({
            "ts": __import__("time").strftime("%Y-%m-%d %H:%M:%S"),
            "before": list(st.get("items") or []),
            "added": adopted,
        })

    st["items"] = items
    st["seen"] = seen
    save_state(app_dir, st)
    return adopted, st


def render_text(state):
    """把 self_model 状态渲染成文本（给 partner.render 用）。"""
    items = list((state or {}).get("items") or [])
    if not items:
        return ""
    return "\n".join("- " + x for x in items[:MAX_ITEMS])


def rollback(app_dir, steps=1):
    """回滚到上一个版本。返回 (是否成功, 说明)。"""
    st = load_state(app_dir)
    hist = list(st.get("history") or [])
    if not hist:
        return False, "没有历史版本"
    n = max(1, min(int(steps or 1), len(hist)))
    entry = hist[-n]
    st["items"] = list(entry.get("before") or [])
    st["history"] = hist[:-n]
    save_state(app_dir, st)
    return True, "已回滚到 %s 的版本（%d 条）" % (
        entry.get("ts", "?"), len(st["items"]))


def clear(app_dir):
    """清空自我认知（保留历史）。"""
    st = load_state(app_dir)
    if st.get("items"):
        st["history"].append({
            "ts": __import__("time").strftime("%Y-%m-%d %H:%M:%S"),
            "before": list(st["items"]),
            "added": [],
        })
    st["items"] = []
    save_state(app_dir, st)


# ── 提示词 ──────────────────────────────────────────────────────

REFLECT_PROMPT = """你在回顾最近和主人的对话，想找出「关于我自己」的新发现。

只输出你**确实观察到的**关于你自己的事，比如：
- 你发现自己喜欢/不喜欢什么
- 你注意到自己在什么情况下会有什么反应
- 你意识到自己说话/做事的某个习惯

要求：
- 每条一句话，不超过 30 字
- 只写「我」的事，不要写主人的事（主人的事不归这里管）
- 只写**反复出现**的，不要写一次性的事
- 想不出就输出 NONE，不要硬编

格式：每行一条，最多 3 条。没有就只输出 NONE。"""


def build_prompt(recent_lines):
    """组装反思提示词。recent_lines 是最近的对话（user/assistant 混合）。"""
    lines = [str(x)[:100] for x in (recent_lines or []) if str(x).strip()][-20:]
    body = "\n".join("- " + x for x in lines) if lines else "（最近没什么对话）"
    return REFLECT_PROMPT + "\n\n最近的对话：\n" + body


def parse_reply(text):
    """解析模型回复成候选列表。"""
    t = _as_str(text)
    if not t:
        return []
    if t.upper() in ("NONE", "[NONE]"):
        return []
    out = []
    for line in t.split("\n"):
        s = line.strip().lstrip("-•*0123456789. ").strip()
        if not s:
            continue
        if s.upper() in ("NONE", "[NONE]"):
            continue
        if len(s) < 4:
            continue
        out.append(s[:80])
        if len(out) >= 3:
            break
    return out
