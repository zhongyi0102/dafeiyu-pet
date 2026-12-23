# -*- coding: utf-8 -*-
"""schema.py — 大肥鱼轻量事件总线标准事件模型与核心事件常量（纯 Python，零 Qt）。"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict

# 核心事件名常量
EVT_CHAT_REPLY_DONE = "chat.reply_done"
EVT_ESM_MOOD_CHANGED = "esm.mood_changed"
EVT_TOOL_WEATHER_QUERIED = "tool.weather_queried"
EVT_TOOL_TODO_UPDATED = "tool.todo_updated"
EVT_MUSIC_TRACK_CHANGED = "music.track_changed"
EVT_PET_TOUCHED = "pet.touched"
EVT_VISION_EVENT_LOGGED = "vision.event_logged"
EVT_SCENE_APP_CHANGED = "scene.app_changed"
EVT_PROACTIVE_DELIVERED = "proactive.delivered"
EVT_PARTNER_STAGE_CHANGED = "partner.stage_changed"
EVT_PARTNER_DREAM_WRITTEN = "partner.dream_written"

CORE_EVENT_TYPES = frozenset({
    EVT_CHAT_REPLY_DONE,
    EVT_ESM_MOOD_CHANGED,
    EVT_TOOL_WEATHER_QUERIED,
    EVT_TOOL_TODO_UPDATED,
    EVT_MUSIC_TRACK_CHANGED,
    EVT_PET_TOUCHED,
    EVT_VISION_EVENT_LOGGED,
    EVT_SCENE_APP_CHANGED,
    EVT_PROACTIVE_DELIVERED,
    EVT_PARTNER_STAGE_CHANGED,
    EVT_PARTNER_DREAM_WRITTEN,
})


def _new_id() -> str:
    return uuid.uuid4().hex[:16]


@dataclass(frozen=True)
class PetEvent:
    """标准桌宠事件对象。

    字段：
      - event_id: 全局唯一事件 ID
      - type: 点分事件名（如 ``chat.reply_done``）
      - source: 触发模块名（如 ``stream_handler`` / ``dream_engine``）
      - ts: Unix 秒级时间戳
      - priority: 优先级 0..100（越高越先分发）
      - payload: 结构化事件载荷字典
      - trace_id: 因果链路 ID（跨派生事件保持一致，用于防循环）
      - depth: 派生深度（根事件为 0，每派生一层 +1；depth > 2 被门控阻断）
    """

    type: str
    source: str = ""
    payload: Dict[str, Any] = field(default_factory=dict)
    priority: int = 50
    ts: float = field(default_factory=time.time)
    event_id: str = field(default_factory=_new_id)
    trace_id: str = field(default_factory=_new_id)
    depth: int = 0

    def __post_init__(self) -> None:
        ev_type = str(self.type or "").strip()
        if not ev_type:
            raise ValueError("PetEvent.type 不能为空")
        object.__setattr__(self, "type", ev_type)
        object.__setattr__(self, "source", str(self.source or "").strip())
        object.__setattr__(self, "priority", max(0, min(100, int(self.priority))))
        object.__setattr__(self, "ts", float(self.ts))
        object.__setattr__(self, "depth", max(0, int(self.depth)))
        if not isinstance(self.payload, dict):
            object.__setattr__(self, "payload", dict(self.payload or {}))

    def derive(
        self,
        event_type: str,
        *,
        source: str = "",
        payload: Dict[str, Any] | None = None,
        priority: int | None = None,
    ) -> "PetEvent":
        """沿当前因果链派生子事件（保持 trace_id，depth + 1）。"""
        return PetEvent(
            type=event_type,
            source=source or self.source,
            payload=dict(payload or {}),
            priority=self.priority if priority is None else priority,
            trace_id=self.trace_id,
            depth=self.depth + 1,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "event_id": self.event_id,
            "type": self.type,
            "source": self.source,
            "ts": self.ts,
            "priority": self.priority,
            "payload": dict(self.payload),
            "trace_id": self.trace_id,
            "depth": self.depth,
        }
