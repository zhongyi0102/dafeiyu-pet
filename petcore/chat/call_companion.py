# -*- coding: utf-8 -*-
"""call_companion.py — 语音通话记忆沉淀与情绪陪伴闭环（纯 Python，零 Qt）。

职责：
  1. CallMoodTracker：记录单次通话的轮次、SenseVoice 情绪标签与最近发言摘要；
     挂断时将轻量 last_call_mood 持久化到宿主的 pet.state / pet._last_call_mood，
     并静默触发一次长期记忆提取（win._mem_maybe_extract(force=True)）。
  2. recent_call_mood_context：供主动关怀读取最近 24 小时内的通话情绪上下文，
     拼入动态 user 上下文，不触碰 system 提示词前缀缓存。
"""
from __future__ import annotations

import logging
import os
import re
import time

from petcore.consts import log

_EMOTION_RE = re.compile(r"\[用户当前语气\s*[:：]\s*([^\]\r\n]+)\]")
_MAX_SNIPPET_LEN = 60
DEFAULT_CALL_MOOD_MAX_AGE_SEC = 24 * 3600


def extract_emotion_label(emotion_hint: str) -> str:
    """从提示串中提取 `[用户当前语气: xxx]` 内的情绪标签。"""
    if not emotion_hint:
        return ""
    m = _EMOTION_RE.search(str(emotion_hint))
    return m.group(1).strip() if m else ""


def _trim_snippet(text: str, max_len: int = _MAX_SNIPPET_LEN) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max(1, max_len - 1)] + "…"


class CallMoodTracker:
    """单次语音通话的情绪与对话摘要追踪器。"""

    def __init__(self, *, allow_extract: bool | None = None) -> None:
        self._allow_extract = allow_extract
        self._turns: int = 0
        self._last_emotion: str = ""
        self._last_snippet: str = ""

    @property
    def turns(self) -> int:
        return self._turns

    @property
    def last_emotion(self) -> str:
        return self._last_emotion

    @property
    def last_snippet(self) -> str:
        return self._last_snippet

    def reset(self) -> None:
        self._turns = 0
        self._last_emotion = ""
        self._last_snippet = ""

    def record_utterance(self, text: str, emotion_hint: str = "") -> None:
        """记录用户在本次通话中的一句有效发言与可选情绪提示。"""
        snippet = _trim_snippet(text)
        if not snippet:
            return
        self._turns += 1
        self._last_snippet = snippet
        label = extract_emotion_label(emotion_hint)
        if label:
            self._last_emotion = label

    def _should_trigger_extract(self) -> bool:
        if self._allow_extract is not None:
            return bool(self._allow_extract)
        return os.environ.get("DFY_TEST_MODE") != "1"

    def on_call_ended(self, win) -> dict | None:
        """通话挂断时持久化轻量情绪状态并静默触发记忆提取，随后重置计数器。"""
        turns = self._turns
        emotion = self._last_emotion
        snippet = self._last_snippet
        self.reset()

        if turns < 1:
            return None

        mood = {
            "emotion": emotion,
            "snippet": snippet,
            "turns": turns,
            "ts": time.time(),
        }

        pet = getattr(win, "pet", None)
        if pet is not None:
            st = getattr(pet, "state", None)
            if isinstance(st, dict):
                st["last_call_mood"] = dict(mood)
            try:
                pet._last_call_mood = dict(mood)
            except Exception:
                pass

        if self._should_trigger_extract():
            try:
                from petcore.consts import APP_DIR
                from petcore.chat.call_diary import save_call_diary_and_portrait
                app_dir = str(getattr(pet, "app_dir", "") or APP_DIR)
                msgs = list(getattr(win, "messages", None) or ())[-max(2, turns * 2):]
                diary_turns = [
                    {"role": m.get("role", "user"), "text": m.get("content", "")}
                    for m in msgs if isinstance(m, dict) and (m.get("content") or "").strip()
                ]
                if not diary_turns and snippet:
                    diary_turns = [{"role": "assistant", "text": snippet}]
                save_call_diary_and_portrait(
                    app_dir, diary_turns, float(turns * 15), emotion=emotion
                )
            except Exception as ex:
                log("[语音通话] 挂断写入语音日记失败（忽略）: %s" % ex, logging.DEBUG)
            fn = getattr(win, "_mem_maybe_extract", None)
            if callable(fn):
                try:
                    fn(force=True)
                except Exception as ex:
                    log(
                        "[语音通话] 挂断触发记忆提取失败（忽略）: %s: %s"
                        % (type(ex).__name__, ex),
                        logging.DEBUG,
                    )

        return mood


def recent_call_mood_context(
    app,
    max_age_sec: float = DEFAULT_CALL_MOOD_MAX_AGE_SEC,
    *,
    now: float | None = None,
) -> str:
    """读取最近一次语音通话的情绪上下文；超时或为空时返回空串。"""
    if app is None:
        return ""
    mood = None
    st = getattr(app, "state", None)
    if isinstance(st, dict) and isinstance(st.get("last_call_mood"), dict):
        mood = st.get("last_call_mood")
    elif isinstance(getattr(app, "_last_call_mood", None), dict):
        mood = getattr(app, "_last_call_mood", None)
    if not mood:
        return ""

    try:
        ts = float(mood.get("ts") or 0.0)
    except (TypeError, ValueError):
        return ""
    now_ts = time.time() if now is None else float(now)
    if ts <= 0.0 or (now_ts - ts) > float(max_age_sec) or (now_ts - ts) < 0.0:
        return ""

    emotion = str(mood.get("emotion") or "").strip()
    snippet = str(mood.get("snippet") or "").strip()
    if emotion and snippet:
        return "最近一次语音通话中，用户语气偏%s，提到：「%s」" % (emotion, snippet)
    if emotion:
        return "最近一次语音通话中，用户语气偏%s" % emotion
    if snippet:
        return "最近一次语音通话中，用户提到：「%s」" % snippet
    return ""
