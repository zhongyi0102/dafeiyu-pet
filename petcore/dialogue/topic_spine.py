# -*- coding: utf-8 -*-
"""topic_spine.py — 长对话轻量话题脉络锚点（零 Qt，零 LLM 阻塞）。

用于防止 10+ 轮长对话在滑窗截断或历史摘要后出现失忆、跑题或遗忘未完事项：
  - `active_topic`: 当前主话题（简短附和/追问时自动沿用，不覆盖）
  - `open_loops`: 未完事项 / 待续问题（最多 3 条）
  - `recent_entities`: 最近提及的核心实体/地名/书名/歌名/专名（最多 6 个）
  - `format_spine_hint(session_id)`: 输出极简 1–2 行（≤160 字）注入 `<runtime_context>`。
"""
from __future__ import annotations

import re
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import List, Sequence

from petcore.dialogue.web_tools import CITY_COORDS

_MAX_OPEN_LOOPS = 3
_MAX_ENTITIES = 6
_MAX_HINT_CHARS = 160

_QUOTED_ENTITY_RE = re.compile(r"[《「“\"]([^《》「」“”\"\n]{1,18})[》」”\"]")
_ASCII_ENTITY_RE = re.compile(r"\b([A-Za-z][A-Za-z0-9_.\-]{1,18})\b")
_MOVE_CITY_RE = re.compile(r"(?:搬到|住在|去了|来到|在|坐标)([\u4e00-\u9fff]{2,4})")
_FOLLOWUP_ONLY = frozenset({
    "嗯", "嗯嗯", "哦", "哦哦", "好", "好的", "好呀", "好吧", "行", "行吧",
    "哈哈", "哈哈哈", "哈哈哈哈", "笑死", "确实", "是的", "对", "对呀", "继续",
    "然后呢", "后来呢", "再说说", "还有呢", "展开说说", "真的吗", "真的假的",
    "谢谢", "多谢", "收到", "明白", "了解", "ok", "okay", "yes", "no",
})
_OPEN_LOOP_HINTS = (
    "待会", "一会儿", "等下", "等会", "回头", "下次", "明天", "今晚",
    "记得", "顺便", "还没", "先这样", "稍后", "再聊", "再帮我", "还要",
)
_CLOSE_LOOP_HINTS = ("搞定了", "完成了", "已经好了", "不用了", "算了", "取消吧", "都弄好了")
_NOISE_PREFIX_RE = re.compile(r"^(?:对了|话说|那个|哎|诶|请问|帮我|我想问|顺便问下)[，,\s]*")
_CLEAN_TAIL_RE = re.compile(r"[，。！？!?~\s]+$")


@dataclass
class TopicSpineState:
    """单个会话的轻量话题脉络快照。"""
    active_topic: str = ""
    open_loops: List[str] = field(default_factory=list)
    recent_entities: List[str] = field(default_factory=list)
    turn_count: int = 0


def _clean_phrase(text: str, max_len: int = 28) -> str:
    s = " ".join((text or "").strip().split())
    s = _NOISE_PREFIX_RE.sub("", s).strip()
    s = _CLEAN_TAIL_RE.sub("", s).strip()
    if len(s) > max_len:
        return s[: max_len - 1].rstrip() + "…"
    return s


def _is_followup_utterance(text: str) -> bool:
    s = _CLEAN_TAIL_RE.sub("", (text or "").strip()).lower()
    if not s:
        return True
    if s in _FOLLOWUP_ONLY:
        return True
    return len(s) <= 3 and not any(c in s for c in ("？", "?"))


def _extract_entities(text: str) -> List[str]:
    raw = (text or "").strip()
    if not raw:
        return []
    found: List[str] = []
    for m in _QUOTED_ENTITY_RE.findall(raw):
        val = m.strip()
        if val and val not in found:
            found.append(val)
    for city in CITY_COORDS:
        if city in raw and city not in found:
            found.append(city)
    for m in _MOVE_CITY_RE.findall(raw):
        val = m.strip()
        if val in CITY_COORDS and val not in found:
            found.append(val)
    for m in _ASCII_ENTITY_RE.findall(raw):
        if m.lower() not in ("ok", "okay", "yes", "no", "hi", "hello") and m not in found:
            found.append(m)
    return found


def _should_add_open_loop(user_text: str) -> bool:
    u = (user_text or "").strip()
    if len(u) < 4:
        return False
    return any(k in u for k in _OPEN_LOOP_HINTS)


def _should_close_open_loop(user_text: str, tool_names: Sequence[str]) -> bool:
    u = (user_text or "").strip()
    if any(k in u for k in _CLOSE_LOOP_HINTS):
        return True
    return "set_reminder" in set(tool_names or ())


class TopicSpineTracker:
    """线程安全的会话级话题脉络追踪器（零 LLM 阻塞）。"""

    def __init__(self, *, max_sessions: int = 64) -> None:
        self._max_sessions = max(4, int(max_sessions))
        self._lock = threading.Lock()
        self._sessions: "OrderedDict[str, TopicSpineState]" = OrderedDict()

    def _get_or_create_locked(self, session_id: str) -> TopicSpineState:
        sid = (session_id or "default").strip() or "default"
        if sid in self._sessions:
            self._sessions.move_to_end(sid)
            return self._sessions[sid]
        st = TopicSpineState()
        self._sessions[sid] = st
        while len(self._sessions) > self._max_sessions:
            self._sessions.popitem(last=False)
        return st

    def update_from_turn(
        self,
        session_id: str,
        user_text: str,
        assistant_text: str = "",
        tool_names: Sequence[str] = (),
    ) -> TopicSpineState:
        """基于本轮对话零延迟更新主话题、未完事项与核心实体。"""
        u = (user_text or "").strip()
        a = (assistant_text or "").strip()
        if not u and not a:
            return self.get_state(session_id)

        entities = _extract_entities(u) + _extract_entities(a)
        with self._lock:
            st = self._get_or_create_locked(session_id)
            st.turn_count += 1

            # 1) 更新核心实体（最近提及排最前，最多 6 个）
            if entities:
                merged: List[str] = []
                for ent in entities:
                    if ent and ent not in merged:
                        merged.append(ent)
                for old in st.recent_entities:
                    if old not in merged:
                        merged.append(old)
                st.recent_entities = merged[:_MAX_ENTITIES]

            # 2) 更新主话题（纯附和/简短追问保留原主话题，避免长对话失忆）
            if u and not _is_followup_utterance(u):
                cand = _clean_phrase(u, max_len=28)
                if cand and (not st.active_topic or len(cand) >= 4):
                    st.active_topic = cand

            # 3) 维护未完事项（最多 3 条）
            if u and _should_close_open_loop(u, tool_names) and st.open_loops:
                st.open_loops.pop(0)
            if u and _should_add_open_loop(u):
                loop_item = _clean_phrase(u, max_len=26)
                if loop_item and loop_item not in st.open_loops:
                    st.open_loops.append(loop_item)
                    if len(st.open_loops) > _MAX_OPEN_LOOPS:
                        st.open_loops = st.open_loops[-_MAX_OPEN_LOOPS:]

            return TopicSpineState(
                active_topic=st.active_topic,
                open_loops=list(st.open_loops),
                recent_entities=list(st.recent_entities),
                turn_count=st.turn_count,
            )

    def get_state(self, session_id: str) -> TopicSpineState:
        sid = (session_id or "default").strip() or "default"
        with self._lock:
            st = self._sessions.get(sid)
            if st is None:
                return TopicSpineState()
            return TopicSpineState(
                active_topic=st.active_topic,
                open_loops=list(st.open_loops),
                recent_entities=list(st.recent_entities),
                turn_count=st.turn_count,
            )

    def clear_session(self, session_id: str) -> None:
        sid = (session_id or "default").strip() or "default"
        with self._lock:
            self._sessions.pop(sid, None)

    def format_spine_hint(self, session_id: str) -> str:
        """输出极简 1–2 行话题脉络锚点（严格 ≤160 字），无内容时返回空串。"""
        st = self.get_state(session_id)
        if not st.active_topic and not st.open_loops and not st.recent_entities:
            return ""
        parts: List[str] = []
        if st.active_topic:
            parts.append(f"当前话题：{st.active_topic}")
        if st.recent_entities:
            parts.append("提及实体：" + "、".join(st.recent_entities[:_MAX_ENTITIES]))
        line1 = "【话题脉络】" + " | ".join(parts) if parts else "【话题脉络】"
        lines = [line1]
        if st.open_loops:
            lines.append("待续事项：" + "；".join(st.open_loops[:_MAX_OPEN_LOOPS]))
        out = "\n".join(lines).strip()
        if len(out) > _MAX_HINT_CHARS:
            return out[: _MAX_HINT_CHARS - 1].rstrip() + "…"
        return out
