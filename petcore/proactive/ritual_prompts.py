# -*- coding: utf-8 -*-
"""petcore.proactive.ritual_prompts — 时光胶囊与了解你小问答轻气泡文案助手（纯 Python 零 Qt）。

供 `companion_bridge.py` 复用，负责：
- 到期时光胶囊检测（优先 `signals['due_capsule']`，其次安全查询本地胶囊）；
- 了解你小问答候选挑选（显式 `quiz_prompt` / `allow_know_me_quiz` / 长空闲）；
- 生成活人微信感短句（经 `clean_pet_text` 清洗）与 2–3 条 ≤10 字短点击选项。
"""
from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Mapping, Sequence
from typing import Any

from petcore.dialogue.text_polish import clean_pet_text
from petcore.memory import curiosity_engine, know_me_quiz
from petcore.memory.know_me_quiz import next_question as next_know_me_question

LOG = logging.getLogger(__name__)

CAP_TIME_CAPSULE = "time_capsule"
CAP_KNOW_ME_QUIZ = "know_me_quiz"

_CAPSULE_QUICK_OPTIONS = ("现在拆开", "晚点再看")
_QUIZ_DEFAULT_OPTIONS = ("现在聊聊", "晚点再答", "先跳过")
_QUIZ_OPTIONS_BY_ID: dict[str, tuple[str, ...]] = {
    "taste": ("偏辣重口", "清淡甜口", "都挺爱吃"),
    "taboo": ("晚点告诉你", "暂时没有", "先跳过"),
    "sleep_routine": ("11点前睡", "深夜夜猫子", "看当天情况"),
    "music_taste": ("流行抒情", "摇滚说唱", "轻音乐纯音"),
    "media_taste": ("追番看剧", "打游戏", "看书听播客"),
    "comfort_mode": ("安静听我说", "聊点轻松的", "陪着就行"),
    "nickname": ("直接叫名字", "叫我昵称吧", "先这样就好"),
    "little_ritual": ("早晚打招呼", "睡前听首歌", "周末喝奶茶"),
}


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def sanitize_quick_options(
    raw: Any,
    fallback: tuple[str, ...],
    *,
    max_chars: int = 10,
) -> list[str]:
    """规整 2–3 条短点击选项，每条长度不超过 max_chars。"""
    cleaned: list[str] = []
    if isinstance(raw, (list, tuple)):
        for item in raw:
            text = clean_pet_text(str(item or ""), max_chars=max_chars).strip("，。！？~～ ")
            if text and len(text) <= max_chars and text not in cleaned:
                cleaned.append(text)
            if len(cleaned) >= 3:
                break
    return cleaned if len(cleaned) >= 2 else list(fallback)


def _is_capsule_opened(item: Mapping[str, Any]) -> bool:
    return bool(item.get("opened") or item.get("unsealed") or item.get("read_flag"))


def _normalize_skip_ids(skip_ids: Sequence[str] | set[str] | str | None) -> set[str]:
    if not skip_ids:
        return set()
    if isinstance(skip_ids, str):
        raw = [skip_ids]
    else:
        raw = list(skip_ids)
    return {str(item).strip() for item in raw if str(item or "").strip()}


def _capsule_skipped(item: Mapping[str, Any] | None, skip: set[str]) -> bool:
    if not skip:
        return False
    if not isinstance(item, Mapping):
        return False
    for key in ("id", "capsule_id", "title", "name"):
        value = str(item.get(key) or "").strip()
        if value and value in skip:
            return True
    return False


def pick_due_capsule(
    signals: Mapping[str, Any],
    app_dir: str,
    ts: float,
    skip_ids: Sequence[str] | set[str] | None = None,
) -> dict[str, Any] | None:
    """优先读 signals['due_capsule']，否则安全检查本地未拆封到期胶囊。"""
    skip = _normalize_skip_ids(skip_ids)
    if "due_capsule" in signals:
        raw = signals.get("due_capsule")
        if not raw:
            return None
        if isinstance(raw, str):
            title = raw.strip()
            if not title or title in skip:
                return None
            return {"title": title}
        if isinstance(raw, Mapping):
            if _is_capsule_opened(raw):
                return None
            if _capsule_skipped(raw, skip):
                return None
            due_at = _safe_float(raw.get("due_at") or raw.get("unlock_at"), 0.0)
            if due_at > 0.0 and ts < due_at:
                return None
            return dict(raw)
        return None

    json_path = os.path.join(app_dir, "data", "memory", "time_capsules.json")
    if os.path.isfile(json_path):
        try:
            with open(json_path, "r", encoding="utf-8") as fp:
                data = json.load(fp)
            items = (
                data
                if isinstance(data, list)
                else (data.get("items") or data.get("capsules") or [] if isinstance(data, Mapping) else [])
            )
            for item in items:
                if not isinstance(item, Mapping):
                    continue
                if _is_capsule_opened(item):
                    continue
                if _capsule_skipped(item, skip):
                    continue
                due_at = _safe_float(item.get("due_at") or item.get("unlock_at"), 0.0)
                if due_at > 0.0 and ts < due_at:
                    continue
                return dict(item)
        except Exception as exc:
            LOG.debug("[ritual_prompts] 读取 time_capsules.json 失败: %s", exc)

    for rel_parts in (("data", "memory", "life_ledger.sqlite3"), ("memory", "life_ledger.sqlite3")):
        db_path = os.path.join(app_dir, *rel_parts)
        if not os.path.isfile(db_path):
            continue
        ledger = None
        try:
            from petcore.life.life_ledger import LifeLedger

            ledger = LifeLedger(db_path)
            for entry in ledger.list_unread_journals(kind="capsule", limit=5):
                due_at = _safe_float(
                    getattr(entry, "due_at", None) or getattr(entry, "unlock_at", None),
                    0.0,
                )
                if due_at > 0.0 and ts < due_at:
                    continue
                entry_id = str(entry.id)
                entry_title = str(entry.title or "").strip()
                if skip and (entry_id in skip or (entry_title and entry_title in skip)):
                    continue
                return {"id": entry_id, "title": entry.title, "source": "life_ledger"}
        except Exception as exc:
            LOG.debug("[ritual_prompts] 查询本地时光胶囊失败: %s", exc)
        finally:
            if ledger is not None:
                ledger.close()
    return None


def build_time_capsule_message(params: Mapping[str, Any]) -> dict[str, Any]:
    """生成到期时光胶囊轻提醒文案与短选项，绝不抛异常。"""
    try:
        preset = str(params.get("message") or "").strip()
        title = str(params.get("title") or params.get("label") or "").strip()
        if preset:
            raw_msg = preset
        elif title:
            raw_msg = f"之前封起来的{title}时光胶囊到期了，要不要现在拆开看看？"
        else:
            raw_msg = "之前封起来的时光胶囊今天到期了，要不要现在拆开看看？"
        msg = clean_pet_text(raw_msg, max_chars=96) or "之前封起来的时光胶囊今天到期了，要不要现在拆开看看？"
        opts = sanitize_quick_options(params.get("quick_options"), _CAPSULE_QUICK_OPTIONS)
        return {
            "kind": CAP_TIME_CAPSULE,
            "message": msg,
            "quick_options": opts,
            "capsule_id": str(params.get("id") or ""),
            "title": title,
        }
    except Exception as exc:
        LOG.debug("[ritual_prompts] 生成时光胶囊文案异常: %s", exc)
        return {
            "kind": CAP_TIME_CAPSULE,
            "message": "之前封起来的时光胶囊今天到期了，要不要现在拆开看看？",
            "quick_options": list(_CAPSULE_QUICK_OPTIONS),
        }


def _blocked_quiz_ids(app_dir: str, now_ts: float | None = None) -> set[str]:
    """返回待答悬空与仍在冷却中的维度 id，避免连续追问同一题。"""
    try:
        state = curiosity_engine.load_curiosity_state(app_dir)
    except Exception as exc:
        LOG.debug("[ritual_prompts] 读取好奇心状态失败: %s", exc)
        return set()
    ts = time.time() if now_ts is None else float(now_ts)
    blocked: set[str] = set()
    pending = str(state.get("pending_slot") or "").strip()
    if pending:
        blocked.add(pending)
    cooldowns = state.get("cooldown_until")
    if isinstance(cooldowns, Mapping):
        for qid, until in cooldowns.items():
            try:
                until_ts = float(until)
            except (TypeError, ValueError):
                continue
            if until_ts > ts:
                blocked.add(str(qid))
    return blocked


def pick_quiz_candidate(signals: Mapping[str, Any], app_dir: str) -> dict[str, Any] | None:
    """按显式提示、allow_know_me_quiz 或长空闲条件挑选一条了解你小问答。"""
    explicit = signals.get("quiz_prompt")
    if explicit:
        if isinstance(explicit, str):
            text = explicit.strip()
            return {"prompt": text} if text else None
        if isinstance(explicit, Mapping):
            return dict(explicit)

    allow_flag = signals.get("allow_know_me_quiz")
    long_idle = (
        allow_flag is not False
        and _safe_float(signals.get("idle_sec"), 0.0)
        >= _safe_float(signals.get("quiz_idle_threshold_sec"), 900.0)
    )
    if not (allow_flag or long_idle):
        return None
    blocked = _blocked_quiz_ids(app_dir)
    try:
        first = next_know_me_question(app_dir)
    except Exception as exc:
        LOG.debug("[ritual_prompts] 读取了解你小问答题目失败: %s", exc)
        return None
    if first is None:
        return None
    if str(first.get("id") or "").strip() not in blocked:
        return first
    try:
        progress = know_me_quiz.quiz_progress(app_dir)
        for qid in progress.get("remaining_ids") or []:
            sid = str(qid).strip()
            if not sid or sid in blocked:
                continue
            question = know_me_quiz.get_question(sid)
            if question is not None:
                return question
    except Exception as exc:
        LOG.debug("[ritual_prompts] 跳过冷却题目失败: %s", exc)
    return None


def build_know_me_quiz_message(params: Mapping[str, Any]) -> dict[str, Any]:
    """生成了解你小问答轻互动短句与 ≤10 字短选项，绝不抛异常。"""
    try:
        qid = str(params.get("id") or "").strip()
        raw_msg = str(
            params.get("prompt") or params.get("message") or params.get("question") or ""
        ).strip()
        if not raw_msg:
            raw_msg = "顺口问个小问题，平时放松的时候你最爱干嘛？"
        msg = clean_pet_text(raw_msg, max_chars=96) or "顺口问个小问题，平时放松的时候你最爱干嘛？"
        fallback = _QUIZ_OPTIONS_BY_ID.get(qid, _QUIZ_DEFAULT_OPTIONS)
        opts = sanitize_quick_options(params.get("quick_options"), fallback)
        return {
            "kind": CAP_KNOW_ME_QUIZ,
            "message": msg,
            "quick_options": opts,
            "question_id": qid,
        }
    except Exception as exc:
        LOG.debug("[ritual_prompts] 生成小问答文案异常: %s", exc)
        return {
            "kind": CAP_KNOW_ME_QUIZ,
            "message": "顺口问个小问题，平时放松的时候你最爱干嘛？",
            "quick_options": list(_QUIZ_DEFAULT_OPTIONS),
        }


__all__ = [
    "CAP_KNOW_ME_QUIZ",
    "CAP_TIME_CAPSULE",
    "build_know_me_quiz_message",
    "build_time_capsule_message",
    "pick_due_capsule",
    "pick_quiz_candidate",
    "sanitize_quick_options",
]
