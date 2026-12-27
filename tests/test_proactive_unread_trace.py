# -*- coding: utf-8 -*-
"""主动搭话桌面留痕 + 点开即带短选项 隔离回归测试。"""

from __future__ import annotations

import logging
import os
import time

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage, QPainter

from petcore.app.controls import ControlsDomain
from petcore.pet import input_events
from petcore.pet.unread_badge import paint_unread_badge
from petcore.pet.window import PetWindow
from petcore.proactive.app_proactive import ProactiveDomain
from petcore.proactive.companion_tick import deliver_companion_item


def _ensure_qapp():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _isolate_env(monkeypatch, tmp_path):
    app_dir = str(tmp_path / "app")
    os.makedirs(app_dir, exist_ok=True)
    monkeypatch.setenv("DFY_APP_DIR", app_dir)
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    return app_dir


class _DummyChipsBar:
    def __init__(self):
        self.received: list[list[str]] = []

    def set_chips(self, chips):
        self.received.append(list(chips))


class _DummyChatWindow:
    def __init__(self):
        self.shown = 0
        self.messages = []
        self.appended: list[tuple[str, str]] = []
        self.quick_chips_bar = _DummyChipsBar()

    def show_window(self):
        self.shown += 1

    def append_external(self, role, content):
        self.appended.append((role, content))
        self.messages.append({"role": role, "content": content})


class _DummyProState:
    def __init__(self):
        self.used = 0
        self.clicked = 0
        self.adopted = 0
        self.shown = 0

    def mark_fire(self, _line):
        self.used += 1

    def mark_shown(self):
        self.shown += 1

    def mark_clicked(self):
        self.clicked += 1

    def mark_adopted(self):
        self.adopted += 1


class _StubPet:
    """复用 PetWindow 的未读留痕方法与输入命中逻辑，不弹窗。"""

    mark_proactive_unread = PetWindow.mark_proactive_unread
    clear_proactive_unread = PetWindow.clear_proactive_unread
    _in_bubble_area = input_events._in_bubble_area
    _hit_unread_badge = input_events._hit_unread_badge

    def __init__(self, app=None):
        self.app = app
        self.t = 40  # 40 * 50ms = 2.0s
        self.cur_w = 140
        self.cur_h = 140
        self._w = 240
        self._h = 260
        self.bubble_text = ""
        self.bubble_until = 0.0
        self.proactive_unread_count = 0
        self.proactive_unread_preview = ""
        self._unread_badge_rect = None
        self.tooltip = ""
        self.updates = 0
        self.remind_origin = None
        self.remind_text = ""

    def width(self):
        return self._w

    def height(self):
        return self._h

    def say(self, text):
        self.bubble_text = text

    def setToolTip(self, text):
        self.tooltip = text

    def update(self):
        self.updates += 1


class _DummyHost(ControlsDomain, ProactiveDomain):
    def __init__(self, app_dir: str, *, chat_open: bool = False):
        self.created_chat_windows: list[_DummyChatWindow] = []
        self._app_runtime = {
            "APP_DIR": app_dir,
            "TICK": 50,
            "time": time,
            "logging": logging,
            "log": lambda *a, **kw: None,
            "TEST_MODE": True,
            "ChatWindow": self._make_chat_window,
        }
        self.main_pet = _StubPet(app=self)
        self.chat_window = _DummyChatWindow() if chat_open else None
        self._work_state = "idle"
        self._pro_state = _DummyProState()
        self._pro_last_info = {"proc": "Code.exe"}
        self._pro_pending = None
        self.persisted_pairs: list[list[tuple[str, str]]] = []

    def _make_chat_window(self, _app):
        cw = _DummyChatWindow()
        self.created_chat_windows.append(cw)
        return cw

    def set_work_state(self, state):
        self._work_state = state

    def _append_pairs_to_chat_file(self, pairs):
        self.persisted_pairs.append(list(pairs))


class _FakeMouseEvent:
    def __init__(self, button, pt: QPointF):
        self._button = button
        self._pt = pt

    def button(self):
        return self._button

    def position(self):
        return self._pt


def test_unread_state_accumulate_truncate_and_clear(monkeypatch, tmp_path):
    _isolate_env(monkeypatch, tmp_path)
    pet = _StubPet()

    long_msg = "今天写代码辛苦啦要不要起来伸个懒腰顺便喝一口温水呀我看你盯屏幕好久了"
    pet.mark_proactive_unread(long_msg)
    assert pet.proactive_unread_count == 1
    assert len(pet.proactive_unread_preview) == 28
    assert pet.proactive_unread_preview.endswith("…")
    assert "她刚找过你：「" in pet.tooltip
    assert pet.updates == 1

    for _ in range(120):
        pet.mark_proactive_unread("再戳你一下")
    assert pet.proactive_unread_count == 99
    assert pet.proactive_unread_preview == "再戳你一下"

    pet._unread_badge_rect = object()
    pet.clear_proactive_unread()
    assert pet.proactive_unread_count == 0
    assert pet.proactive_unread_preview == ""
    assert pet._unread_badge_rect is None
    assert pet.tooltip == ""


def test_proactive_say_extends_bubble_to_15s_and_marks_unread(monkeypatch, tmp_path):
    app_dir = _isolate_env(monkeypatch, tmp_path)
    host = _DummyHost(app_dir, chat_open=False)
    host.main_pet.t = 100  # 100 * 50ms = 5.0s

    host._on_proactive_say("刚忙完这一段吗？", False)

    assert abs(host.main_pet.bubble_until - 20.0) < 1e-6
    assert host.main_pet.proactive_unread_count == 1
    assert host.main_pet.proactive_unread_preview == "刚忙完这一段吗？"
    assert host._pro_pending is not None
    assert host._pro_pending["line"] == "刚忙完这一段吗？"
    assert len(host.persisted_pairs) == 1


def test_unread_badge_paints_only_after_bubble_expires(monkeypatch, tmp_path):
    _isolate_env(monkeypatch, tmp_path)
    _ensure_qapp()
    pet = _StubPet()
    pet.say("刚想问你晚饭吃啥")
    pet.bubble_until = 17.0
    pet.mark_proactive_unread("刚想问你晚饭吃啥")

    img = QImage(pet.width(), pet.height(), QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    painter = QPainter(img)
    try:
        # 气泡仍在显示期：不画角标
        rect_during = paint_unread_badge(pet, painter, now=10.0)
        assert rect_during is None
        assert pet._unread_badge_rect is None

        # 气泡收起后：绘制留痕角标并记录命中矩形
        rect_after = paint_unread_badge(pet, painter, now=18.5)
        assert rect_after is not None
        assert pet._unread_badge_rect == rect_after
        assert rect_after.width() >= 20.0
        assert rect_after.height() >= 20.0
        assert pet._hit_unread_badge(rect_after.center().toPoint()) is True
        assert pet._hit_unread_badge(QPointF(1.0, 1.0).toPoint()) is False
    finally:
        painter.end()


def test_click_unread_badge_opens_chat_clears_trace_and_populates_chips(monkeypatch, tmp_path):
    app_dir = _isolate_env(monkeypatch, tmp_path)
    _ensure_qapp()
    host = _DummyHost(app_dir, chat_open=False)
    assert host.chat_window is None

    item = {
        "capability": "morning_ritual",
        "message": "刚发呆呢？要不要聊聊？",
        "quick_options": ["在摸鱼", "刚忙完", "先不聊"],
    }
    assert deliver_companion_item(host, item) is True
    assert host.main_pet.proactive_unread_count == 1
    assert host._pro_pending["quick_options"] == ["在摸鱼", "刚忙完", "先不聊"]

    # 模拟气泡已收起，绘制未读留痕角标
    img = QImage(host.main_pet.width(), host.main_pet.height(), QImage.Format.Format_ARGB32)
    painter = QPainter(img)
    try:
        rect = paint_unread_badge(host.main_pet, painter, now=host.main_pet.bubble_until + 2.0)
    finally:
        painter.end()
    assert rect is not None

    # 右键不应触发主动接续
    right_ev = _FakeMouseEvent(Qt.MouseButton.RightButton, rect.center())
    input_events.mousePressEvent(host.main_pet, right_ev)
    assert host.chat_window is None
    assert host.main_pet.proactive_unread_count == 1

    # 左键点中留痕角标：自动打开聊天窗、清零留痕并带出短选项
    left_ev = _FakeMouseEvent(Qt.MouseButton.LeftButton, rect.center())
    input_events.mousePressEvent(host.main_pet, left_ev)

    assert host.chat_window is not None
    assert host.chat_window.shown == 1
    assert host.main_pet.proactive_unread_count == 0
    assert host.main_pet._unread_badge_rect is None
    assert host.chat_window.quick_chips_bar.received == [["在摸鱼", "刚忙完", "先不聊"]]
    # 点桌面气泡只记采纳统计，不调用 mark_clicked 解锁未回应刹车
    assert host._pro_state.clicked == 0
    assert host._pro_state.adopted == 1


def test_open_chat_directly_clears_unread_and_carries_quick_options_once(monkeypatch, tmp_path):
    app_dir = _isolate_env(monkeypatch, tmp_path)
    host = _DummyHost(app_dir, chat_open=False)

    deliver_companion_item(
        host,
        {
            "capability": "night_ritual",
            "message": "外面起风了记得加件外套",
            "quick_options": ["穿上了", "在室内", "谢啦"],
        },
    )
    assert host.main_pet.proactive_unread_count == 1

    # 通过托盘/菜单等其他方式直接打开聊天窗
    host._open_chat()
    assert host.chat_window is not None
    assert host.chat_window.shown == 1
    assert host.main_pet.proactive_unread_count == 0
    assert host.chat_window.quick_chips_bar.received == [["穿上了", "在室内", "谢啦"]]

    # 再次打开聊天窗不会重复注入已消费的短选项
    host._open_chat()
    assert host.chat_window.quick_chips_bar.received == [["穿上了", "在室内", "谢啦"]]


def test_callback_gates_fullscreen_paused_awaiting_reply_and_lock(monkeypatch, tmp_path):
    from petcore.proactive import companion_tick as ct
    from petcore.proactive import engine as pro_engine

    app_dir = _isolate_env(monkeypatch, tmp_path)
    base_ts = 1_760_000_000.0

    class _FakePet:
        def __init__(self):
            self.app_dir = app_dir
            self._voice_call_active = False
            self._pro_last_info = {}
            self.chat_paused = False
            self._pro_state = None

        def _in_dnd(self):
            return False

        def show_incoming_callback_card(self):
            self.shown = getattr(self, "shown", 0) + 1

    pet = _FakePet()
    monkeypatch.setattr(pro_engine, "screen_locked", lambda: False)
    assert ct.maybe_trigger_companion_callback(
        pet, now=base_ts, force_allow_test=True) is True

    pet2 = _FakePet()
    pet2._pro_last_info = {"fullscreen": True}
    assert ct.maybe_trigger_companion_callback(
        pet2, now=base_ts, force_allow_test=True) is False

    pet3 = _FakePet()
    pet3.chat_paused = True
    assert ct.maybe_trigger_companion_callback(
        pet3, now=base_ts, force_allow_test=True) is False

    class _Awaiting:
        def awaiting_reply(self, max_unanswered=None):
            return True

    pet4 = _FakePet()
    pet4._pro_state = _Awaiting()
    assert ct.maybe_trigger_companion_callback(
        pet4, now=base_ts, force_allow_test=True) is False

    pet5 = _FakePet()
    monkeypatch.setattr(pro_engine, "screen_locked", lambda: True)
    assert ct.maybe_trigger_companion_callback(
        pet5, now=base_ts, force_allow_test=True) is False
