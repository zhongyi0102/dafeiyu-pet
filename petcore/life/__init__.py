# -*- coding: utf-8 -*-
"""petcore.life — 纯 Python 零 Qt 真实室友与伴随体验子包。"""
from __future__ import annotations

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

__all__ = [
    "DEFAULT_BOOK_ID",
    "DEFAULT_WEB_COOLDOWN_SEC",
    "JournalEntry",
    "LifeContextInput",
    "LifeLedger",
    "LifeSnapshot",
    "LivingLifeScheduler",
    "MusicState",
    "ReadingProgress",
    "WebBrowseNote",
    "build_default_classics_text",
    "build_life_runtime_context",
]
