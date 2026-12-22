# -*- coding: utf-8 -*-
"""petcore.memory.relationship_milestones — 共同里程碑与默契梗。

记录与主人的长期陪伴里程碑（初见时间、语音通话统计与成就、专属称呼、
共同默契梗、已庆祝纪念日），并在合适时机生成简短的动态用户侧提示
（不改动静态 system prompt 前缀，以保持前缀缓存稳定）。

纯逻辑零 Qt：仅依赖标准库与 ``petcore.json_store``。
"""

import logging
import os
import re
import time

from petcore import json_store

_log = logging.getLogger(__name__)

MILESTONES_FILENAME = "relationship_milestones.json"
MILESTONE_DAYS = (7, 30, 100, 180, 365)
MAX_INSIDE_JOKES = 8
MAX_JOKE_CHARS = 60
MAX_NICKNAME_CHARS = 24
MAX_HINT_CHARS = 160
LONGEST_CALL_MIN_SEC = 180.0
LONGEST_CALL_DELTA_SEC = 30.0
SECONDS_PER_DAY = 86400.0

_PUNCT_RE = re.compile(r"[\s，。、；：！？,.;:!?「」『』\"'（）()【】\[\]…—\-]+")
_WS_RE = re.compile(r"\s+")


def _resolve_now(now: float | None) -> float:
    if now is None:
        return time.time()
    try:
        return float(now)
    except (TypeError, ValueError):
        return time.time()


def _to_float(value, default: float = 0.0) -> float:
    try:
        val = float(value)
    except (TypeError, ValueError):
        return default
    return val if val >= 0.0 else default


def _to_int(value, default: int = 0) -> int:
    try:
        val = int(value)
    except (TypeError, ValueError):
        return default
    return val if val >= 0 else default


def _clean_text(value, limit: int) -> str:
    if value is None:
        return ""
    text = _WS_RE.sub(" ", str(value)).strip()
    return text[:limit].strip()


def _norm_key(text: str) -> str:
    return _PUNCT_RE.sub("", text).lower()[:MAX_JOKE_CHARS]


def _normalize_jokes(raw) -> list[str]:
    if not isinstance(raw, list):
        return []
    jokes: list[str] = []
    seen: set[str] = set()
    for item in raw:
        text = _clean_text(item, MAX_JOKE_CHARS)
        key = _norm_key(text)
        if not text or not key or key in seen:
            continue
        seen.add(key)
        jokes.append(text)
    return jokes[-MAX_INSIDE_JOKES:]


def _normalize_days(raw) -> list[int]:
    if not isinstance(raw, list):
        return []
    days: set[int] = set()
    for item in raw:
        try:
            d = int(item)
        except (TypeError, ValueError):
            continue
        if d > 0:
            days.add(d)
    return sorted(days)


def _normalize_state(raw, *, fallback_first_ts: float) -> dict:
    data = raw if isinstance(raw, dict) else {}
    first_ts = _to_float(data.get("first_met_ts"), 0.0)
    if first_ts <= 0.0:
        first_ts = fallback_first_ts
    nickname = _clean_text(data.get("custom_nickname"), MAX_NICKNAME_CHARS)
    locked = bool(data.get("nickname_locked")) if nickname else False
    return {
        "first_met_ts": first_ts,
        "total_calls": _to_int(data.get("total_calls"), 0),
        "total_call_sec": round(_to_float(data.get("total_call_sec"), 0.0), 2),
        "longest_call_sec": round(_to_float(data.get("longest_call_sec"), 0.0), 2),
        "first_late_night_ts": _to_float(data.get("first_late_night_ts"), 0.0),
        "inside_jokes": _normalize_jokes(data.get("inside_jokes")),
        "custom_nickname": nickname,
        "nickname_locked": locked,
        "celebrated_days": _normalize_days(data.get("celebrated_days")),
    }


def milestones_path(app_dir) -> str:
    """返回关系里程碑 JSON 路径（当 app_dir == APP_DIR 时优先使用 consts.DATA_MEMORY_DIR）。"""
    base = os.fspath(app_dir) if app_dir else ""
    try:
        from petcore import consts as _consts

        if base and os.path.abspath(base) == os.path.abspath(_consts.APP_DIR):
            return os.path.join(_consts.DATA_MEMORY_DIR, MILESTONES_FILENAME)
    except (ImportError, AttributeError, OSError) as exc:
        _log.debug("consts 不可用，回退到默认里程碑路径: %s", exc)
    return os.path.join(base, "data", "memory", MILESTONES_FILENAME)


def load_milestones(app_dir, *, now: float | None = None) -> dict:
    """读取关系里程碑状态；首次初始化时写入 first_met_ts 并落盘。"""
    path = milestones_path(app_dir)
    raw = json_store.load(path, None)
    ts = _resolve_now(now)
    has_first = isinstance(raw, dict) and _to_float(raw.get("first_met_ts"), 0.0) > 0.0
    state = _normalize_state(raw, fallback_first_ts=ts)
    if not has_first and app_dir:
        if not json_store.save(path, state):
            _log.warning("初始化保存关系里程碑失败: %s", path)
    return state


def save_milestones(app_dir, state: dict) -> None:
    """原子保存关系里程碑状态；已持久化的 first_met_ts 永不被覆盖。"""
    path = milestones_path(app_dir)
    existing = json_store.load(path, None)
    existing_first = (
        _to_float(existing.get("first_met_ts"), 0.0)
        if isinstance(existing, dict)
        else 0.0
    )
    fallback_ts = existing_first if existing_first > 0.0 else time.time()
    normalized = _normalize_state(state, fallback_first_ts=fallback_ts)
    if existing_first > 0.0:
        normalized["first_met_ts"] = existing_first
    if not json_store.save(path, normalized):
        _log.warning("保存关系里程碑失败: %s", path)


def record_call_milestone(
    app_dir,
    duration_sec: float,
    *,
    is_night: bool = False,
    now: float | None = None,
) -> list[str]:
    """记录一次语音通话并检测新解锁成就，原子落盘后返回本次新解锁标签列表。"""
    ts = _resolve_now(now)
    state = load_milestones(app_dir, now=ts)
    dur = round(_to_float(duration_sec, 0.0), 2)
    unlocked: list[str] = []

    if state["total_calls"] == 0:
        unlocked.append("第一次语音通话")

    if is_night and state["first_late_night_ts"] <= 0.0:
        state["first_late_night_ts"] = ts
        unlocked.append("第一次深夜通话")

    prev_longest = state["longest_call_sec"]
    if dur >= LONGEST_CALL_MIN_SEC and dur >= prev_longest + LONGEST_CALL_DELTA_SEC:
        unlocked.append("刷新最长通话记录")
    if dur > prev_longest:
        state["longest_call_sec"] = dur

    state["total_calls"] += 1
    state["total_call_sec"] = round(state["total_call_sec"] + dur, 2)
    save_milestones(app_dir, state)
    return unlocked


def add_inside_joke(app_dir, phrase: str) -> bool:
    """添加一条共同默契梗（去重、单条 <= 60 字、最多保留 8 条）。"""
    text = _clean_text(phrase, MAX_JOKE_CHARS)
    key = _norm_key(text)
    if not text or not key:
        return False

    state = load_milestones(app_dir)
    jokes = list(state["inside_jokes"])
    if any(_norm_key(item) == key for item in jokes):
        return False

    jokes.append(text)
    state["inside_jokes"] = jokes[-MAX_INSIDE_JOKES:]
    save_milestones(app_dir, state)
    return True


def set_nickname(app_dir, nickname: str, *, locked: bool = True) -> dict:
    """设置或清空对主人的专属称呼，并返回最新状态。"""
    state = load_milestones(app_dir)
    clean = _clean_text(nickname, MAX_NICKNAME_CHARS)
    state["custom_nickname"] = clean
    state["nickname_locked"] = bool(locked) if clean else False
    save_milestones(app_dir, state)
    return state


def days_together(state: dict, *, now: float | None = None) -> int:
    """计算从 first_met_ts 起至今的相伴天数（至少为 1）。"""
    if not isinstance(state, dict):
        return 1
    first_ts = _to_float(state.get("first_met_ts"), 0.0)
    if first_ts <= 0.0:
        return 1
    ts = _resolve_now(now)
    elapsed = max(0.0, ts - first_ts)
    return max(1, int(elapsed // SECONDS_PER_DAY))


def _fit_jokes_segment(jokes: list[str], budget: int) -> str:
    prefix = "默契梗："
    if not jokes or budget <= len(prefix) + 2:
        return ""
    picked: list[str] = []
    used = len(prefix)
    for item in reversed(jokes):
        sep = 1 if picked else 0
        if used + sep + len(item) <= budget:
            picked.append(item)
            used += sep + len(item)
        elif not picked:
            avail = budget - len(prefix) - 1
            if avail >= 2:
                picked.append(item[:avail] + "…")
            break
        else:
            break
    picked.reverse()
    return f"{prefix}{'、'.join(picked)}" if picked else ""


def build_milestone_hint(
    app_dir,
    *,
    now: float | None = None,
    mark_celebrated: bool = False,
) -> str:
    """生成单行动态用户侧里程碑提示（<= 160 字）；无亮点时返回空串。"""
    ts = _resolve_now(now)
    state = load_milestones(app_dir, now=ts)
    days = days_together(state, now=ts)

    parts: list[str] = []
    hit_milestone = days in MILESTONE_DAYS and days not in state["celebrated_days"]
    if hit_milestone:
        parts.append(f"今天是认识第{days}天纪念日")
        if mark_celebrated:
            state["celebrated_days"] = sorted(set(state["celebrated_days"]) | {days})
            save_milestones(app_dir, state)

    nick = state["custom_nickname"]
    if nick:
        parts.append(f"专属称呼「{nick}」")

    jokes = state["inside_jokes"]
    if not parts and not jokes:
        return ""

    header = "[关系里程碑] "
    base = header + "；".join(parts)
    if jokes:
        sep = "；" if parts else ""
        remain = MAX_HINT_CHARS - len(base) - len(sep)
        joke_seg = _fit_jokes_segment(jokes, remain)
        if joke_seg:
            base = f"{base}{sep}{joke_seg}"

    line = _WS_RE.sub(" ", base).strip()
    if len(line) > MAX_HINT_CHARS:
        line = line[: MAX_HINT_CHARS - 1].rstrip("；、 ") + "…"
    return line
