# -*- coding: utf-8 -*-
"""petcore.events — 纯 Python 零 Qt 轻量事件总线子包。"""
from petcore.events.bus import PetEventBus, get_event_bus, reset_event_bus
from petcore.events.gate import (
    DEFAULT_PRIVACY_KEYWORDS,
    EventGate,
    GateDecision,
    is_privacy_sensitive,
)
from petcore.events.schema import (
    CORE_EVENT_TYPES,
    EVT_CHAT_REPLY_DONE,
    EVT_ESM_MOOD_CHANGED,
    EVT_MUSIC_TRACK_CHANGED,
    EVT_PARTNER_DREAM_WRITTEN,
    EVT_PARTNER_STAGE_CHANGED,
    EVT_PET_TOUCHED,
    EVT_PROACTIVE_DELIVERED,
    EVT_SCENE_APP_CHANGED,
    EVT_TOOL_TODO_UPDATED,
    EVT_TOOL_WEATHER_QUERIED,
    EVT_VISION_EVENT_LOGGED,
    PetEvent,
)

__all__ = [
    "CORE_EVENT_TYPES",
    "DEFAULT_PRIVACY_KEYWORDS",
    "EVT_CHAT_REPLY_DONE",
    "EVT_ESM_MOOD_CHANGED",
    "EVT_MUSIC_TRACK_CHANGED",
    "EVT_PARTNER_DREAM_WRITTEN",
    "EVT_PARTNER_STAGE_CHANGED",
    "EVT_PET_TOUCHED",
    "EVT_PROACTIVE_DELIVERED",
    "EVT_SCENE_APP_CHANGED",
    "EVT_TOOL_TODO_UPDATED",
    "EVT_TOOL_WEATHER_QUERIED",
    "EVT_VISION_EVENT_LOGGED",
    "EventGate",
    "GateDecision",
    "PetEvent",
    "PetEventBus",
    "get_event_bus",
    "is_privacy_sensitive",
    "reset_event_bus",
]
