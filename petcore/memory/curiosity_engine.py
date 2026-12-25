# -*- coding: utf-8 -*-
"""petcore.memory.curiosity_engine — 好奇心轻追问引擎（纯 Python 零 Qt）。

扫描 `user_portrait` 与 `FactLedger` 中的空白陪伴维度，仅在气氛轻松且满足
硬性防打扰频控时，生成 1 条极轻的尾段提示，绝不强求或盘问：
  - 每天最多触发 5 次，两次之间至少间隔 45 分钟；
  - `pending_slot` 悬空超过 2 小时自动释放，不长期卡死；
  - 仅当用户明确拒绝/跳过（`mark_nudge_ignored` / `has_ignore_cue`）时，
    该维度自动冷却 3 天；
  - 情绪低落、深夜催睡时段、正在查资料/问技术问题时不触发；
  - 状态持久化至 `memory/curiosity_state.json`。
"""
from __future__ import annotations

import logging
import os
import re
import time
from datetime import datetime
from typing import Any

from petcore import json_store
from petcore.memory import know_me_quiz, user_portrait
from petcore.memory.fact_ledger import FactLedger

_log = logging.getLogger(__name__)

CURIOSITY_FILENAME = "curiosity_state.json"
MAX_DAILY_NUDGES = 5
MIN_NUDGE_GAP_SEC = 45 * 60
PENDING_TIMEOUT_SEC = 2 * 3600
COOLDOWN_DAYS = 3
COOLDOWN_SECONDS = COOLDOWN_DAYS * 86400.0
LATE_NIGHT_START_HOUR = 23
LATE_NIGHT_END_HOUR = 6

_LOW_MOODS = frozenset({
    "sad", "down", "low", "anxious", "stressed", "angry", "upset",
    "tired", "depressed", "lonely", "crying", "hurt", "negative", "frustrated",
})

_DISTRESS_RE = re.compile(
    r"(难过|伤心|崩溃|好累|累死|委屈|烦死|抑郁|想哭|焦虑|失眠|头疼|发烧|生病|撑不住|不开心|心塞)"
)
_SLEEP_RE = re.compile(r"(去睡|睡觉|好困|困了|困死|晚安|准备睡|熬夜|先睡)")
_LOOKUP_RE = re.compile(
    r"(查一下|帮我查|搜一下|搜索|怎么写|报错|代码|文档|翻译|计算|公式|教程|原理|"
    r"如何解决|什么意思|百科|资料|论文|配置|命令行|python|sql|api|bug|error|traceback)",
    re.I,
)
_IGNORE_CUE_RE = re.compile(
    r"(不想聊|别问|换个话题|跳过|不聊这个|先不说这个|懒得说|不想说)"
)

CURIOSITY_SLOTS: tuple[dict[str, Any], ...] = (
    {
        "id": "taste",
        "label": "口味与夜宵",
        "fact_attrs": ("taste_preference", "favorite_food", "food_preference"),
        "portrait_dim": "likes_dislikes",
        "portrait_keywords": ("口味", "爱吃", "夜宵", "辣", "甜", "零食", "奶茶", "咖啡"),
        "nudge": "[好奇心轻提示] 若气氛轻松，可顺口轻问一句对方平时喜欢什么口味的夜宵或零食，绝不强求或盘问",
    },
    {
        "id": "music_taste",
        "label": "喜欢的歌与曲风",
        "fact_attrs": ("music_preference", "favorite_song", "favorite_singer"),
        "portrait_dim": "likes_dislikes",
        "portrait_keywords": ("歌", "曲风", "音乐", "歌手", "听歌", "单曲"),
        "nudge": "[好奇心轻提示] 若气氛轻松，可顺口轻问一句对方平时戴耳机最常听什么歌或曲风，绝不强求或盘问",
    },
    {
        "id": "media_taste",
        "label": "书影番与游戏",
        "fact_attrs": ("media_preference", "favorite_movie", "favorite_book", "favorite_anime"),
        "portrait_dim": "likes_dislikes",
        "portrait_keywords": ("电影", "追番", "动漫", "看书", "小说", "游戏", "作品", "剧"),
        "nudge": "[好奇心轻提示] 若气氛轻松，可顺口轻问一句对方最近放松时爱看什么书、电影或番，绝不强求或盘问",
    },
    {
        "id": "sleep_routine",
        "label": "作息习惯",
        "fact_attrs": ("sleep_routine", "bedtime", "routine"),
        "portrait_dim": "routine",
        "portrait_keywords": ("睡", "熬夜", "夜猫", "早起", "作息", "起床"),
        "nudge": "[好奇心轻提示] 若气氛轻松，可顺口轻问一句对方平时大概几点睡、是不是夜猫子，绝不强求或盘问",
    },
    {
        "id": "comfort_mode",
        "label": "难过时的陪伴方式",
        "fact_attrs": ("comfort_preference", "comfort_style"),
        "portrait_dim": "comfort_style",
        "portrait_keywords": ("安抚", "安慰", "倾听", "转移注意力", "陪着"),
        "nudge": "[好奇心轻提示] 若气氛轻松，可顺口轻问一句对方心情闷时更喜欢安静陪着还是转移注意力，绝不强求或盘问",
    },
    {
        "id": "little_ritual",
        "label": "生活小仪式",
        "fact_attrs": ("little_ritual", "daily_ritual"),
        "portrait_dim": "routine",
        "portrait_keywords": ("仪式", "早安", "晚安", "周末", "习惯"),
        "nudge": "[好奇心轻提示] 若气氛轻松，可顺口轻问一句对方生活里有没有特别在意的小仪式，绝不强求或盘问",
    },
    {
        "id": "taboo",
        "label": "忌口与雷区",
        "fact_attrs": ("taboo_dislike", "dislike", "allergy"),
        "portrait_dim": "likes_dislikes",
        "portrait_keywords": ("雷区", "忌口", "讨厌", "不吃", "过敏", "避开"),
        "nudge": "[好奇心轻提示] 若气氛轻松，可顺口轻问一句对方有没有什么忌口或不想踩的雷区，绝不强求或盘问",
    },
)

_SLOT_IDS = frozenset(slot["id"] for slot in CURIOSITY_SLOTS)


def _resolve_now(now: float | None) -> float:
    if now is None:
        return time.time()
    try:
        return float(now)
    except (TypeError, ValueError):
        return time.time()


def _date_str(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def _local_hour(ts: float) -> int:
    return datetime.fromtimestamp(ts).hour


def curiosity_path(app_dir: str | os.PathLike[str]) -> str:
    """返回好奇心状态文件路径：`memory/curiosity_state.json`。"""
    base = os.fspath(app_dir) if app_dir else ""
    return os.path.join(base, "memory", CURIOSITY_FILENAME)


def _normalize_state(raw: Any) -> dict[str, Any]:
    data = raw if isinstance(raw, dict) else {}
    cooldowns: dict[str, float] = {}
    raw_cd = data.get("cooldown_until")
    if isinstance(raw_cd, dict):
        for k, v in raw_cd.items():
            ks = str(k or "").strip()
            if ks not in _SLOT_IDS:
                continue
            try:
                ts = float(v)
            except (TypeError, ValueError):
                continue
            if ts > 0.0:
                cooldowns[ks] = ts

    pending = str(data.get("pending_slot") or "").strip()
    if pending not in _SLOT_IDS:
        pending = ""

    def _to_float(val: Any) -> float:
        try:
            return float(val)
        except (TypeError, ValueError):
            return 0.0

    last_date = str(data.get("last_triggered_date") or "").strip()
    daily_date = str(data.get("daily_date") or "").strip() or last_date
    try:
        daily_count = max(0, int(data.get("daily_count") or 0))
    except (TypeError, ValueError):
        daily_count = 0
    if daily_count == 0 and daily_date and last_date == daily_date:
        daily_count = 1

    return {
        "last_triggered_date": last_date,
        "last_triggered_ts": _to_float(data.get("last_triggered_ts")),
        "daily_date": daily_date,
        "daily_count": daily_count,
        "pending_slot": pending,
        "pending_ts": _to_float(data.get("pending_ts")),
        "cooldown_until": cooldowns,
    }


def load_curiosity_state(app_dir: str | os.PathLike[str]) -> dict[str, Any]:
    """读取好奇心频控与冷却状态。"""
    raw = json_store.load(curiosity_path(app_dir), {})
    return _normalize_state(raw)


def save_curiosity_state(app_dir: str | os.PathLike[str], state: dict[str, Any]) -> None:
    """原子保存好奇心频控状态。"""
    normalized = _normalize_state(state)
    ok = json_store.save(curiosity_path(app_dir), normalized)
    if not ok:
        _log.warning("保存好奇心状态失败: %s", curiosity_path(app_dir))


def _roll_daily(state: dict[str, Any], today: str) -> bool:
    if state.get("daily_date") == today:
        return False
    state["daily_date"] = today
    state["daily_count"] = 0
    return True


def can_trigger_nudge(
    app_dir: str | os.PathLike[str],
    *,
    now: float | None = None,
) -> bool:
    """仅检查 45 分钟间隔与每日 5 次配额（供小问答与好奇心链路共用）。"""
    ts = _resolve_now(now)
    state = load_curiosity_state(app_dir)
    today = _date_str(ts)
    count = int(state["daily_count"]) if state["daily_date"] == today else 0
    if count >= MAX_DAILY_NUDGES:
        return False
    last_ts = float(state["last_triggered_ts"] or 0.0)
    if last_ts > 0.0 and 0.0 <= ts - last_ts < MIN_NUDGE_GAP_SEC:
        return False
    return last_ts <= ts


def record_nudge_triggered(
    app_dir: str | os.PathLike[str],
    slot_id: str = "",
    *,
    now: float | None = None,
) -> bool:
    """记录一次轻追问触发，并共享每日 5 次 / 45 分钟冷却配额。"""
    ts = _resolve_now(now)
    state = load_curiosity_state(app_dir)
    today = _date_str(ts)
    _roll_daily(state, today)
    state["daily_count"] = min(MAX_DAILY_NUDGES, int(state["daily_count"]) + 1)
    state["last_triggered_date"] = today
    state["last_triggered_ts"] = ts
    sid = str(slot_id or "").strip()
    if sid in _SLOT_IDS:
        state["pending_slot"] = sid
        state["pending_ts"] = ts
    save_curiosity_state(app_dir, state)
    return True


def _load_active_fact_attrs(
    app_dir: str | os.PathLike[str],
    ledger: FactLedger | None,
) -> set[str]:
    attrs: set[str] = set()
    if ledger is not None:
        rows = ledger.query_active_facts(limit=200)
        return {str(r.get("attr") or "").strip() for r in rows if r.get("value")}

    db_path = know_me_quiz.ledger_db_path(app_dir)
    if not os.path.isfile(db_path):
        return attrs
    opened = FactLedger(db_path)
    try:
        rows = opened.query_active_facts(limit=200)
        for r in rows:
            if r.get("value"):
                attrs.add(str(r.get("attr") or "").strip())
    finally:
        opened.close()
    return attrs


def _slot_is_filled(
    slot: dict[str, Any],
    portrait_dims: dict[str, list[str]],
    fact_attrs: set[str],
    quiz_answers: dict[str, Any],
) -> bool:
    if slot["id"] in quiz_answers:
        return True
    if any(attr in fact_attrs for attr in slot["fact_attrs"]):
        return True
    dim = slot["portrait_dim"]
    items = portrait_dims.get(dim) or []
    if not items:
        return False
    joined = " ".join(str(x) for x in items)
    return any(kw in joined for kw in slot["portrait_keywords"])


def find_blank_dimensions(
    app_dir: str | os.PathLike[str],
    *,
    ledger: FactLedger | None = None,
) -> list[dict[str, Any]]:
    """扫描用户画像、FactLedger 与小问答记录，返回尚未了解的空白维度列表。"""
    portrait = user_portrait.load_portrait(app_dir)
    portrait_dims = portrait.get("dimensions") or {}
    fact_attrs = _load_active_fact_attrs(app_dir, ledger)
    quiz_answers = know_me_quiz.load_quiz_state(app_dir).get("answers") or {}

    blanks: list[dict[str, Any]] = []
    for slot in CURIOSITY_SLOTS:
        if not _slot_is_filled(slot, portrait_dims, fact_attrs, quiz_answers):
            blanks.append(dict(slot))
    return blanks


def is_inappropriate_moment(
    user_query: str = "",
    *,
    mood: str = "neutral",
    now: float | None = None,
) -> tuple[bool, str]:
    """判定当前是否不适合轻追问（情绪低落/深夜催睡/正在查资料）。"""
    mood_norm = str(mood or "neutral").strip().lower()
    if mood_norm in _LOW_MOODS:
        return True, "low_mood"

    ts = _resolve_now(now)
    hour = _local_hour(ts)
    if hour >= LATE_NIGHT_START_HOUR or hour < LATE_NIGHT_END_HOUR:
        return True, "late_night"

    text = str(user_query or "").strip()
    if text:
        if _DISTRESS_RE.search(text):
            return True, "distress_text"
        if _SLEEP_RE.search(text):
            return True, "sleep_topic"
        if _LOOKUP_RE.search(text):
            return True, "lookup_query"
    return False, ""


def mark_nudge_ignored(
    app_dir: str | os.PathLike[str],
    slot_id: str = "",
    *,
    now: float | None = None,
) -> bool:
    """标记某维度被用户忽略或跳过，自动写入 3 天冷却期。"""
    ts = _resolve_now(now)
    state = load_curiosity_state(app_dir)
    target = str(slot_id or "").strip() or state["pending_slot"]
    if not target or target not in _SLOT_IDS:
        return False
    state["cooldown_until"][target] = ts + COOLDOWN_SECONDS
    if state["pending_slot"] == target:
        state["pending_slot"] = ""
        state["pending_ts"] = 0.0
    save_curiosity_state(app_dir, state)
    return True


def mark_nudge_answered(
    app_dir: str | os.PathLike[str],
    slot_id: str = "",
) -> bool:
    """用户自然回应了轻追问，清空待回应标记且不加冷却。"""
    state = load_curiosity_state(app_dir)
    target = str(slot_id or "").strip() or state["pending_slot"]
    if not target or state["pending_slot"] != target:
        return False
    state["pending_slot"] = ""
    state["pending_ts"] = 0.0
    save_curiosity_state(app_dir, state)
    return True


def has_ignore_cue(user_text: str) -> bool:
    """判断用户回复是否明显表达跳过/不想聊该话题。"""
    return bool(_IGNORE_CUE_RE.search(str(user_text or "")))


def maybe_pick_nudge(
    app_dir: str | os.PathLike[str],
    *,
    user_query: str = "",
    mood: str = "neutral",
    now: float | None = None,
    ledger: FactLedger | None = None,
    record_trigger: bool = True,
) -> str:
    """在气氛合适且满足频控时，挑选 1 条空白维度轻追问提示；否则返回空串。"""
    ts = _resolve_now(now)
    blocked, _ = is_inappropriate_moment(user_query, mood=mood, now=ts)
    if blocked:
        return ""

    state = load_curiosity_state(app_dir)
    today = _date_str(ts)
    dirty = _roll_daily(state, today)
    if state["daily_count"] >= MAX_DAILY_NUDGES:
        if dirty:
            save_curiosity_state(app_dir, state)
        return ""
    last_ts = float(state["last_triggered_ts"] or 0.0)
    if last_ts > 0.0 and 0.0 <= ts - last_ts < MIN_NUDGE_GAP_SEC:
        if dirty:
            save_curiosity_state(app_dir, state)
        return ""
    if last_ts > ts:
        if dirty:
            save_curiosity_state(app_dir, state)
        return ""

    blanks = find_blank_dimensions(app_dir, ledger=ledger)
    prev_pending = state["pending_slot"]
    if prev_pending:
        pending_ts = float(state["pending_ts"] or 0.0)
        if pending_ts <= 0.0 or (ts - pending_ts) >= PENDING_TIMEOUT_SEC:
            state["pending_slot"] = ""
            state["pending_ts"] = 0.0
            dirty = True

    ordered = list(blanks)
    if prev_pending:
        ordered.sort(key=lambda s: 1 if s["id"] == prev_pending else 0)
    chosen: dict[str, Any] | None = None
    for slot in ordered:
        cd_until = state["cooldown_until"].get(slot["id"], 0.0)
        if cd_until > ts:
            continue
        chosen = slot
        break

    if chosen is None:
        if dirty:
            save_curiosity_state(app_dir, state)
        return ""

    if record_trigger:
        _roll_daily(state, today)
        state["daily_count"] = min(MAX_DAILY_NUDGES, int(state["daily_count"]) + 1)
        state["last_triggered_date"] = today
        state["last_triggered_ts"] = ts
        state["pending_slot"] = chosen["id"]
        state["pending_ts"] = ts
        save_curiosity_state(app_dir, state)
    elif dirty:
        save_curiosity_state(app_dir, state)

    return str(chosen["nudge"])
