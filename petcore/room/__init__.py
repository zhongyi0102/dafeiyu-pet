# -*- coding: utf-8 -*-
"""伴侣小屋 UI 包：主题令牌 + 小屋舞台 + 明信片手账 + 记忆本 + 中心容器。"""
from __future__ import annotations

from petcore.room.hub_widget import CompanionHubWidget
from petcore.room.memory_sheet import MemorySheetWidget
from petcore.room.postcard_deck import PostcardDeckWidget
from petcore.room.room_stage import CompanionRoomStage
from petcore.room.theme_tokens import RoomPalette, resolve_room_palette
from petcore.room.window_bridge import CompanionRoomBridge, bind_companion_hub_to_window

__all__ = [
    "CompanionHubWidget",
    "CompanionRoomBridge",
    "CompanionRoomStage",
    "PostcardDeckWidget",
    "MemorySheetWidget",
    "RoomPalette",
    "bind_companion_hub_to_window",
    "resolve_room_palette",
]
