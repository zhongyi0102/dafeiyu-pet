# -*- coding: utf-8 -*-
"""petcore.life — 纯 Python 零 Qt 真实室友与伴随体验子包。"""
from __future__ import annotations

from petcore.life.companion_trigger import (
    SPOILER_GUARD_DIRECTIVE,
    CompanionDecision,
    MediaCompanionTrigger,
    SpoilerGuard,
    format_timecode,
)
from petcore.life.life_ledger import (
    DEFAULT_BOOK_ID,
    DEFAULT_WEB_COOLDOWN_SEC,
    JournalEntry,
    LifeLedger,
    MusicState,
    ReadingProgress,
    WebBrowseNote,
    build_default_classics_text,
)
from petcore.life.life_scheduler import (
    LifeContextInput,
    LifeSnapshot,
    LivingLifeScheduler,
    build_life_runtime_context,
)
from petcore.life.media_observer import (
    GSMTCMediaObserver,
    MediaSnapshot,
    detect_media_platform,
    read_windows_gsmtc_snapshot,
)

__all__ = [
    "CompanionDecision",
    "DEFAULT_BOOK_ID",
    "DEFAULT_WEB_COOLDOWN_SEC",
    "GSMTCMediaObserver",
    "JournalEntry",
    "LifeContextInput",
    "LifeLedger",
    "LifeSnapshot",
    "LivingLifeScheduler",
    "MediaCompanionTrigger",
    "MediaSnapshot",
    "MusicState",
    "ReadingProgress",
    "SPOILER_GUARD_DIRECTIVE",
    "SpoilerGuard",
    "WebBrowseNote",
    "build_default_classics_text",
    "build_life_runtime_context",
    "detect_media_platform",
    "format_timecode",
    "read_windows_gsmtc_snapshot",
]
