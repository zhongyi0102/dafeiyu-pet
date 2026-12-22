# -*- coding: utf-8 -*-
"""test_call_invite.py — Stage 18C 主动语音通话邀请的单元测试。"""

from __future__ import annotations

import ast
import os
from pathlib import Path
from types import SimpleNamespace

os.environ["DFY_TEST_MODE"] = "1"

from petcore.chat.call_invite_ui import show_call_invite_banner
from petcore.proactive.call_invite import (
    INVITE_ALLOWED_TIERS,
    INVITE_COOLDOWN_SEC,
    INVITE_MISS_THRESHOLD,
    build_call_invite_line,
    should_invite_voice_call,
)

BASE = Path(__file__).resolve().parent.parent


class _StubCare:
    def __init__(
        self,
        tier: str = "normal",
        *,
        daily_limit: bool = False,
        muted_today: bool = False,
        global_muted: float = 0.0,
    ):
        self._tier = tier
        self._daily_limit = daily_limit
        self._muted_today = muted_today
        self._global_muted = global_muted

    def affection_tier(self) -> str:
        return self._tier

    def daily_limit_reached(self) -> bool:
        return self._daily_limit

    def is_muted_today(self) -> bool:
        return self._muted_today

    def global_muted_left(self, now=None) -> float:
        return self._global_muted


def _ready_needs(miss: float = 0.85):
    return SimpleNamespace(miss=miss)


def test_constants():
    assert INVITE_MISS_THRESHOLD == 0.78
    assert INVITE_COOLDOWN_SEC == 4 * 3600
    assert INVITE_ALLOWED_TIERS == ("normal", "clingy")


def test_should_invite_all_guardrails():
    now = 100_000.0
    needs = _ready_needs(0.85)
    care = _StubCare("normal")

    assert should_invite_voice_call(needs, care, in_dnd=True, now=now) == (False, "dnd")
    assert should_invite_voice_call(needs, care, in_call=True, now=now) == (False, "already_in_call")
    assert should_invite_voice_call(needs, care, is_night=True, now=now) == (False, "quiet_night")
    assert should_invite_voice_call(needs, care, user_active=False, now=now) == (False, "user_away")
    assert should_invite_voice_call(
        needs, care, last_invite_ts=now - INVITE_COOLDOWN_SEC + 10, now=now
    ) == (False, "cooldown")
    assert should_invite_voice_call(needs, _StubCare("cold"), now=now) == (False, "tier_cold")
    assert should_invite_voice_call(_ready_needs(0.77), care, now=now) == (False, "low_miss")

    assert should_invite_voice_call(needs, care, now=now) == (True, "ready")
    assert should_invite_voice_call(
        _ready_needs(INVITE_MISS_THRESHOLD),
        _StubCare("clingy"),
        last_invite_ts=now - INVITE_COOLDOWN_SEC,
        now=now,
    ) == (True, "ready")


def test_should_invite_care_guard():
    now = 100_000.0
    needs = _ready_needs(0.9)

    assert should_invite_voice_call(
        needs, _StubCare("normal", daily_limit=True), now=now
    ) == (False, "care_guard")
    assert should_invite_voice_call(
        needs, _StubCare("clingy", muted_today=True), now=now
    ) == (False, "care_guard")
    assert should_invite_voice_call(
        needs, _StubCare("normal", global_muted=120.0), now=now
    ) == (False, "care_guard")


def test_build_call_invite_line():
    normal_line = build_call_invite_line("normal")
    clingy_line = build_call_invite_line("clingy")
    nick_normal = build_call_invite_line("normal", custom_nickname="阿明")
    nick_clingy = build_call_invite_line("clingy", custom_nickname="  阿明  ")
    blank_nick = build_call_invite_line("normal", custom_nickname="   ")

    for line in (normal_line, clingy_line, nick_normal, nick_clingy, blank_nick):
        assert isinstance(line, str) and line.strip()
        assert "\n" not in line

    assert "阿明" in nick_normal
    assert "阿明" in nick_clingy
    assert blank_nick == normal_line


def test_call_invite_has_zero_qt_imports():
    path = BASE / "petcore" / "proactive" / "call_invite.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    qt_prefixes = ("PySide6", "PyQt5", "PyQt6", "qtpy")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith(qt_prefixes), f"Forbidden Qt import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert not mod.startswith(qt_prefixes), f"Forbidden Qt import: {mod}"


def test_banner_safe_skip_in_headless_test_mode():
    called = []
    dummy_win = SimpleNamespace(
        _in_voice_call=False,
        toggle_voice_call=lambda: called.append("toggle"),
    )
    res = show_call_invite_banner(dummy_win, "有点想听你声音啦")
    assert res is None
    assert called == []
