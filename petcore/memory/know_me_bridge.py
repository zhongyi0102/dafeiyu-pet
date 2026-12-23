# -*- coding: utf-8 -*-
"""petcore.memory.know_me_bridge — 伴侣记忆与懂你系统的统一一行接入点（纯 Python 零 Qt）。

供 `runtime_hooks.py` 合并后一行调用：
  1. `build_know_me_context(app_dir, user_query, ...)`：
     纯本地 <10ms 汇聚主人画像、到期关心事项、关系里程碑、共同回忆与好奇心轻提示，
     严格裁剪在 `max_chars`（默认 320）内，专供 `<runtime_context>` 尾段注入，
     绝不污染静态 `system` 前缀。
  2. `record_know_me_turn(app_dir, user_text, assistant_text)`：
     对话结束后同步/轻量沉淀 `care_threads` 与 `shared_memories`，并处理显式跳过冷却。
"""
from __future__ import annotations

import logging
import os
from typing import Any

from petcore.memory import (
    care_threads,
    curiosity_engine,
    relationship_milestones,
    shared_memories,
    user_portrait,
)
from petcore.memory.fact_ledger import FactLedger

_log = logging.getLogger(__name__)


def _safe_call(name: str, fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except Exception as exc:
        _log.debug("know_me_bridge.%s 调用降级跳过: %s", name, exc)
        return None


def _pack_segments(segments: list[str], max_chars: int) -> str:
    """按优先级拼接多个提示段，严格保证总长度 <= max_chars。"""
    if max_chars <= 0:
        return ""
    kept: list[str] = []
    used = 0
    for seg in segments:
        text = str(seg or "").strip()
        if not text:
            continue
        sep = 1 if kept else 0
        if used + sep + len(text) <= max_chars:
            kept.append(text)
            used += sep + len(text)
            continue
        remain = max_chars - used - sep
        if remain >= 12:
            kept.append(text[: remain - 1].rstrip("；、，。 ") + "…")
        break
    return "\n".join(kept)


def build_know_me_context(
    app_dir: str | os.PathLike[str],
    user_query: str = "",
    *,
    mood: str = "neutral",
    allow_curiosity: bool = True,
    max_chars: int = 320,
    now: float | None = None,
    ledger: FactLedger | None = None,
) -> str:
    """纯本地 <10ms 汇聚 5 路陪伴上下文，严格裁剪在 `max_chars` 内。"""
    budget = int(max_chars)
    if budget <= 0 or not app_dir:
        return ""

    segments: list[str] = []

    portrait_budget = min(140, budget)
    portrait_text = _safe_call(
        "render_portrait_context",
        user_portrait.render_portrait_context,
        app_dir,
        max_chars=portrait_budget,
    )
    if portrait_text:
        segments.append(str(portrait_text))

    due_thread = _safe_call("pick_due_thread", care_threads.pick_due_thread, app_dir, now=now)
    if due_thread:
        followup = _safe_call("build_followup_hint", care_threads.build_followup_hint, due_thread)
        if followup:
            segments.append(str(followup))

    milestone = _safe_call(
        "build_milestone_hint",
        relationship_milestones.build_milestone_hint,
        app_dir,
        now=now,
        mark_celebrated=False,
    )
    if milestone:
        segments.append(str(milestone))

    recalled = _safe_call(
        "recall_shared_memories",
        shared_memories.recall_shared_memories,
        app_dir,
        user_query,
        limit=3,
    )
    if recalled:
        mem_hint = shared_memories.format_shared_memories_hint(recalled, max_chars=110)
        if mem_hint:
            segments.append(mem_hint)

    if allow_curiosity:
        nudge = _safe_call(
            "maybe_pick_nudge",
            curiosity_engine.maybe_pick_nudge,
            app_dir,
            user_query=user_query,
            mood=mood,
            now=now,
            ledger=ledger,
        )
        if nudge:
            segments.append(str(nudge))

    return _pack_segments(segments, budget)


def record_know_me_turn(
    app_dir: str | os.PathLike[str],
    user_text: str,
    assistant_text: str = "",
    *,
    now: float | None = None,
) -> dict[str, Any]:
    """对话结束后同步/轻量沉淀关心事项、共同记忆与好奇心跳过信号。"""
    if not app_dir:
        return {"care_threads": [], "shared_memories": [], "curiosity_ignored": False}

    added_threads = (
        _safe_call(
            "record_utterance_threads",
            care_threads.record_utterance_threads,
            app_dir,
            user_text,
            now=now,
        )
        or []
    )
    added_memories = (
        _safe_call(
            "record_shared_memories",
            shared_memories.record_shared_memories,
            app_dir,
            user_text,
            assistant_text,
            now=now,
        )
        or []
    )

    curiosity_ignored = False
    if curiosity_engine.has_ignore_cue(user_text):
        curiosity_ignored = bool(
            _safe_call(
                "mark_nudge_ignored",
                curiosity_engine.mark_nudge_ignored,
                app_dir,
                now=now,
            )
        )

    return {
        "care_threads": added_threads,
        "shared_memories": added_memories,
        "curiosity_ignored": curiosity_ignored,
    }
