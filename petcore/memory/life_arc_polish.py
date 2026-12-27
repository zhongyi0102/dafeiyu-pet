# -*- coding: utf-8 -*-
"""生活故事线异步润色（纯逻辑，零 Qt）。

在本地离线模板生成 LifeArcEntry 之后，可选地用一次轻量模型调用把近期
日记 / 梦境 / 聊天里的生活细节自然融进条目摘要。任何失败都无损回退
本地模板，绝不阻塞、绝不报错。
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any, Callable

from petcore.memory.diary import Diary
from petcore.memory.dream_engine import DreamConsolidationEngine

MIN_SUMMARY_LEN = 8
MAX_SUMMARY_LEN = 90

_KEY_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9._\-]+", re.IGNORECASE),
    re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"),
    re.compile(r"\b\d{11}\b"),
)


def _clean_text(text: Any, limit: int = 120) -> str:
    raw = " ".join(str(text or "").split())
    if not raw:
        return ""
    for pat in _KEY_PATTERNS:
        raw = pat.sub("***", raw)
    if limit > 0 and len(raw) > limit:
        raw = raw[: limit - 1].rstrip("，、。；： ") + "…"
    return raw


def _read_recent_diaries(app_dir: str, days: int = 2) -> list[str]:
    out: list[str] = []
    try:
        diary = Diary(app_dir)
        names = diary.days(limit=days)
        for day in names:
            body = _clean_text(diary.read_day(day), limit=140)
            if body:
                out.append(body)
    except Exception:
        return []
    return out


def _read_recent_dreams(app_dir: str, count: int = 2) -> list[str]:
    out: list[str] = []
    try:
        engine = DreamConsolidationEngine(app_dir)
        items = engine.load_diaries(limit=count)
    except Exception:
        return []
    for item in reversed(items):
        if not isinstance(item, dict):
            continue
        parts = [_clean_text(item.get("content"), limit=100)]
        highlights = item.get("highlights") or ()
        if isinstance(highlights, (list, tuple)):
            for h in list(highlights)[:2]:
                cleaned = _clean_text(h, limit=40)
                if cleaned:
                    parts.append(cleaned)
        body = "；".join(p for p in parts if p)
        if body:
            out.append(body)
    return out


def _read_recent_chat(recent_messages: list[dict] | None, count: int = 4) -> list[str]:
    if not recent_messages:
        return []
    snippets: list[str] = []
    for msg in list(recent_messages)[-count * 3:]:
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role") or msg.get("sender") or "").lower()
        if role in ("system", "tool"):
            continue
        text = _clean_text(msg.get("content") or msg.get("text"), limit=50)
        if text:
            snippets.append(text)
        if len(snippets) >= count:
            break
    return snippets


def gather_recent_personal_context(
    app_dir: str,
    recent_messages: list[dict] | None = None,
    max_chars: int = 360,
) -> str:
    """汇总近 2 天日记、最近 2 条梦境与近期聊天摘要，裁剪脱敏后拼装上下文。"""
    try:
        limit = max(0, int(max_chars))
    except (TypeError, ValueError):
        limit = 360
    if limit == 0:
        return ""
    root = str(app_dir or "").strip()
    if not root:
        return ""
    sections: list[str] = []
    diaries = _read_recent_diaries(root)
    if diaries:
        sections.append("最近的日记：" + " / ".join(diaries))
    dreams = _read_recent_dreams(root)
    if dreams:
        sections.append("最近的小梦：" + " / ".join(dreams))
    chat = _read_recent_chat(recent_messages)
    if chat:
        sections.append("最近聊到：" + " / ".join(chat))
    if not sections:
        return ""
    merged = "\n".join(sections)
    if len(merged) > limit:
        merged = merged[: max(0, limit - 1)].rstrip("，、。；： /\n") + "…"
    return merged


def build_life_arc_polish_prompt(
    entry_title: str,
    entry_summary: str,
    personal_context: str,
    weather: str = "",
) -> str:
    """构造简洁的中文润色指令，输出 1-2 句温暖短文本。"""
    title = _clean_text(entry_title, limit=30) or "小日常"
    summary = _clean_text(entry_summary, limit=120)
    context = _clean_text(personal_context, limit=400)
    weather_line = ""
    if str(weather or "").strip():
        weather_line = f"\n今天窗外：{_clean_text(weather, limit=20)}"
    return (
        "你是桌宠大肥鱼的生活小记润色助手。\n"
        f"故事主题：{title}\n"
        f"本地原句：{summary}\n"
        f"近期生活细节：{context}{weather_line}\n"
        "要求：\n"
        "1. 保留原句温暖轻松的基调，自然融入近期生活细节；\n"
        "2. 只输出 1-2 句中文短文本，总长度不超过 70 字，不要引号或解释；\n"
        "3. 绝不编造不存在的日程、时间或约定；\n"
        "4. 绝不使用愧疚、催促或惩罚缺席的语气。"
    )


def _clean_llm_summary(text: Any) -> str:
    raw = " ".join(str(text or "").split())
    raw = raw.strip("\"'“”‘’「」")
    if len(raw) < MIN_SUMMARY_LEN or len(raw) > MAX_SUMMARY_LEN:
        return ""
    return raw


def polish_life_arc_entry(
    store: Any,
    entry: Any,
    *,
    app_dir: str,
    recent_messages: list[dict] | None = None,
    llm_polish: Callable[[str], str] | None = None,
    weather: str = "",
) -> tuple[object, bool]:
    """可选异步润色一条生活故事线条目；失败无损回退本地离线模板。"""
    if store is None or entry is None:
        return entry, False
    day_str = str(getattr(entry, "date_str", "") or "")
    if not day_str:
        day_str = date.today().strftime("%Y-%m-%d")
    try:
        if store.last_polish_day() == day_str:
            return entry, False
    except Exception:
        return entry, False
    if not callable(llm_polish):
        return entry, False
    personal_context = gather_recent_personal_context(app_dir, recent_messages)
    if not personal_context:
        return entry, False
    prompt = build_life_arc_polish_prompt(
        str(getattr(entry, "title", "") or ""),
        str(getattr(entry, "summary", "") or ""),
        personal_context,
        weather=str(weather or getattr(entry, "weather", "") or ""),
    )
    try:
        raw_result = llm_polish(prompt)
    except Exception:
        return entry, False
    cleaned = _clean_llm_summary(raw_result)
    if not cleaned:
        return entry, False
    try:
        updated = store.mark_polished(str(getattr(entry, "arc_id", "") or ""), cleaned, day_str)
    except Exception:
        updated = None
    if updated is None:
        return entry, False
    return updated, True


__all__ = [
    "build_life_arc_polish_prompt",
    "gather_recent_personal_context",
    "polish_life_arc_entry",
]
