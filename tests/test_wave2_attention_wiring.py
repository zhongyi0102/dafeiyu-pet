# -*- coding: utf-8 -*-
"""Wave 2B 注意力总闸接线测试：宿主方法 / 主动搭话 / 节日 / 菜单入口。"""
from __future__ import annotations

import logging
import os
import time
from datetime import datetime as _real_datetime
from types import SimpleNamespace

import pytest

from petcore.app.controls import ControlsDomain
from petcore.app.seasonal import SeasonalDomain
from petcore.proactive.app_proactive import ProactiveDomain


class _FakeDatetimeModule:
    def __init__(self, now):
        self._now = now
        self.date = lambda: now.date()
        self.datetime = lambda: now


class _Host(ControlsDomain, ProactiveDomain, SeasonalDomain):
    def __init__(self, tmp_path, *, now=None):
        now = now or _real_datetime.now()
        self.cfg = {}
        self.said = []
        self.logs = []
        self.main_pet = None
        self.pets = []
        self.chat_window = None
        state_dir = str(tmp_path / "state")
        app_dir = str(tmp_path / "app")
        os.makedirs(state_dir, exist_ok=True)
        os.makedirs(app_dir, exist_ok=True)
        self._app_runtime = {
            "DATA_STATE_DIR": state_dir,
            "APP_DIR": app_dir,
            "TEST_MODE": True,
            "logging": logging,
            "log": lambda *a, **kw: self.logs.append(a),
            "datetime": _FakeDatetimeModule(now),
            "time": time,
            "FESTIVAL_MD": {"圣诞节": {"md": "12-25", "ahead": 0, "span": 1, "after": 0}},
            "LUNAR_FESTIVAL_DATES": {},
            "FESTIVAL_LINES": {"圣诞节": ["圣诞快乐！"]},
            "BIRTHDAY_LINES": [],
            "SEASONAL_EFFECTS": {},
            "SEASONAL_DEFAULT_ON": True,
            "SEASONAL_AUTO_COOLDOWN": 60,
        }
        self._in_dnd = lambda: False
        self._notification_paused = lambda: False

    def say_main(self, text, inner=False, voice=False):
        self.said.append(text)

    def is_enabled(self, key):
        return True

    def _pick_line(self, pool, key, pool_name=""):
        return pool[0] if pool else ""

    def _in_window(self, d, md, win=None):
        return (d.strftime("%m-%d") == md, "当天")


def test_controls_quiet_mode_closed_loop(tmp_path) -> None:
    host = _Host(tmp_path)
    gate = host.attention_gate()
    assert host.attention_gate() is gate
    assert host.is_quiet_mode() is False
    assert host.quiet_mode_label() == ""

    until = host.set_quiet_hours(1.0)
    assert until > time.time()
    assert host.is_quiet_mode() is True
    assert "安静中" in host.quiet_mode_label()
    assert any("1 小时" in s for s in host.said)

    dec = host.allow_proactive_attention("proactive_chat")
    assert dec.allowed is False and dec.reason == "manual_quiet"

    # 紧急来源 / urgent 标记豁免
    assert host.allow_proactive_attention("urgent_todo").allowed is True
    assert host.allow_proactive_attention("proactive_chat", urgent=True).allowed is True

    host.clear_quiet_mode()
    assert host.is_quiet_mode() is False
    assert host.quiet_mode_label() == ""
    assert host.allow_proactive_attention("proactive_chat").allowed is True

    host.set_quiet_until_tomorrow()
    assert host.is_quiet_mode() is True
    assert any("明天 8 点" in s for s in host.said)
    host.clear_quiet_mode()


def test_manual_quiet_never_cleared_by_record_and_urgent_not_counted(tmp_path) -> None:
    host = _Host(tmp_path)
    gate = host.attention_gate()
    host.set_quiet_hours(1.0)
    assert host.is_quiet_mode() is True

    # 触达记录（含紧急来源）绝不能清除手动安静
    host.record_proactive_attention("urgent_todo")
    assert host.is_quiet_mode() is True
    host.record_proactive_attention("proactive_chat")
    assert host.is_quiet_mode() is True

    # 紧急来源不占用非紧急 5 分钟冷却与每小时 4 次配额
    host.record_proactive_attention("alarm")
    host.record_proactive_attention("todo_urgent")
    snap = gate.snapshot()
    assert snap["fires_last_hour"] == 1
    host.clear_quiet_mode()
    assert host.is_quiet_mode() is False


def test_quiet_blocks_proactive_and_festival_but_allows_urgent(tmp_path) -> None:
    now = _real_datetime(2026, 12, 25, 10, 0, 0)
    host = _Host(tmp_path, now=now)
    host.set_quiet_hours(2.0)

    ready_calls = []
    host._proactive_chat_ready = lambda: (ready_calls.append(1), (False, "", "", ""))[1]
    host._pro_fire({}, {}, 0.0)
    assert ready_calls == []
    host.clear_quiet_mode()
    host._pro_fire({}, {}, 0.0)
    assert ready_calls == [1]

    pet_said = []
    host.main_pet = SimpleNamespace(
        say=lambda s: pet_said.append(s), t=0.0, update=lambda: None
    )
    host.set_quiet_hours(2.0)
    host._on_proactive_say("不该出现", False)
    assert pet_said == []

    allowed, _state, why = host._festival_allowed(now)
    assert allowed is False and why
    assert host._festival_say(now) is False

    host._festival_record_say(now)
    # 触达记录不清除手动安静：安静期内仍为 manual_quiet
    assert host.allow_proactive_attention("festival").reason == "manual_quiet"
    assert host.is_quiet_mode() is True
    assert host.allow_proactive_attention("urgent_todo").allowed is True
    host.clear_quiet_mode()
    assert host.allow_proactive_attention("proactive_chat").reason == "global_cooldown"


class _FakeSignal:
    def __init__(self):
        self._slots = []

    def connect(self, fn):
        self._slots.append(fn)

    def emit(self):
        for fn in list(self._slots):
            fn()


class _FakeAction:
    def __init__(self, label):
        self.label = label
        self.enabled = True
        self.triggered = _FakeSignal()

    def setEnabled(self, on):
        self.enabled = bool(on)


class _FakeMenu:
    def __init__(self):
        self.actions = []
        self.submenus = []

    def addMenu(self, title):
        sub = _FakeMenu()
        sub.title = title
        self.submenus.append(sub)
        return sub

    def addAction(self, label):
        act = _FakeAction(label)
        self.actions.append(act)
        return act


def test_pet_menu_quiet_submenu_triggers(tmp_path) -> None:
    menus = pytest.importorskip("petcore.app.menus")
    host = _Host(tmp_path)
    menu = _FakeMenu()
    menus._add_quiet_mode_menu(host, menu)
    assert len(menu.submenus) == 1
    sub = menu.submenus[0]
    assert sub.title == "安静模式"
    assert len(sub.actions) == 3

    sub.actions[0].triggered.emit()
    assert host.is_quiet_mode() is True
    sub.actions[1].triggered.emit()
    assert host.is_quiet_mode() is True
    sub.actions[2].triggered.emit()
    assert host.is_quiet_mode() is False


def test_island_dock_menu_quiet_submenu_triggers(tmp_path) -> None:
    dock_menu = pytest.importorskip("petcore.island.dock_menu")
    host = _Host(tmp_path)
    window = SimpleNamespace(owner=SimpleNamespace(app=host))
    menu = _FakeMenu()
    sub = dock_menu._add_island_quiet_menu(menu, window)
    assert sub is not None
    assert len(menu.submenus) == 1
    assert len(sub.actions) == 3

    sub.actions[0].triggered.emit()
    assert host.is_quiet_mode() is True
    sub.actions[1].triggered.emit()
    assert host.is_quiet_mode() is True
    sub.actions[2].triggered.emit()
    assert host.is_quiet_mode() is False
