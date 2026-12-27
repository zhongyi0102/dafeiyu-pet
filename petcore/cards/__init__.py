# -*- coding: utf-8 -*-
"""petcore.cards — 聊天原生交互卡（协议解析 + Qt 卡片控件）。

schema 子模块保持零 Qt；控件按需惰性导入。
"""
from __future__ import annotations

from petcore.cards.schema import (
    LiveCardSpec,
    build_card_protocol_hint,
    build_local_checklist_card,
    build_local_timer_card,
    detect_card_intent,
    parse_live_cards,
)

__all__ = [
    "LiveCardSpec",
    "parse_live_cards",
    "detect_card_intent",
    "build_card_protocol_hint",
    "build_local_timer_card",
    "build_local_checklist_card",
    "build_live_card_widget",
]


def __getattr__(name: str):
    if name == "build_live_card_widget":
        from petcore.cards.widgets_interactive import build_live_card_widget

        return build_live_card_widget
    raise AttributeError(f"module 'petcore.cards' has no attribute {name!r}")
