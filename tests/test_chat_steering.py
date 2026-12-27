# -*- coding: utf-8 -*-
"""Track A1 聊天随时插话（Steering）隔离单测：不弹窗、不碰真实数据。"""
from __future__ import annotations

import os
import time
import types

os.environ.setdefault("DFY_TEST_MODE", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from petcore.chat import steering  # noqa: E402
from petcore.chat.requests import ChatRequestDomain  # noqa: E402


class _FakeCoordinator:
    def __init__(self):
        self.barged = 0

    def barge_in_voice(self):
        self.barged += 1


class _FakeInput:
    def __init__(self, text: str = ""):
        self.text = text

    def toPlainText(self) -> str:
        return self.text

    def setPlainText(self, s: str):
        self.text = s

    def clear(self):
        self.text = ""


class _FakeWin(ChatRequestDomain):
    """复用真实 _finalize_stop 逻辑的最小宿主替身。"""

    def __init__(self, *, busy: bool = True, current_text: str = "", session=True):
        self.busy = busy
        self.current_text = current_text
        self.current_bubble = None
        self.messages: list[dict] = []
        self._pace_open = True
        self._pace_pending = ""
        self._pace_timer = None
        self._stop_seen = False
        self._pending_atts: list = []
        self._session = object() if session else None
        self._voice_busy_flag = False
        self.input = _FakeInput()
        self.pet = types.SimpleNamespace(_voice_coordinator=_FakeCoordinator())
        self.sent: list[tuple[str, bool]] = []
        self.bubbles: list = []
        self.saved = 0
        self._chat_runtime = {
            "time": types.SimpleNamespace(time=time.time),
            "logging": types.SimpleNamespace(WARNING=30),
            "log": lambda *a, **k: None,
        }

    def _voice_busy(self):
        return self._voice_busy_flag

    def _current_session(self):
        return self._session

    def _hide_typing(self):
        pass

    def _show_typing(self):
        pass

    def _pace_reset(self):
        self._pace_open = True
        self._pace_pending = ""

    def _add_bubble(self, role, text, **kw):
        b = types.SimpleNamespace(role=role, text=text)
        self.bubbles.append(b)
        return b

    def _remove_bubble(self, b):
        if b in self.bubbles:
            self.bubbles.remove(b)

    def _set_usage_label(self, s):
        pass

    def save_history(self):
        self.saved += 1

    def _update_busy_ui(self):
        pass

    def _finish_busy(self):
        self.busy = False
        self._update_busy_ui()

    def stop_stream(self):
        self._stop_seen = True
        self._finalize_stop()

    def send_message(self):
        self.sent.append((self.input.toPlainText(), self.busy))


def test_can_steer_send_matrix():
    win = _FakeWin(busy=True)
    assert steering.can_steer_send(win, "新消息", []) is True
    assert steering.can_steer_send(win, "   ", []) is False
    assert steering.can_steer_send(win, "新消息", [{"kind": "image"}]) is False
    win.busy = False
    assert steering.can_steer_send(win, "新消息", []) is False
    win._voice_busy_flag = True
    assert steering.can_steer_send(win, "新消息", []) is True
    win._voice_busy_flag = False
    win.busy = True
    win._session = None
    assert steering.can_steer_send(win, "新消息", []) is False


def test_steer_mid_generation_keeps_partial_and_resends():
    win = _FakeWin(busy=True, current_text="已经说了一半")
    assert steering.steer_active_turn(win, "换个话题") is True
    # 旧流停止，半句保留并标记 interrupted
    assert len(win.messages) == 1
    msg = win.messages[0]
    assert msg["role"] == "assistant"
    assert msg["content"] == "已经说了一半"
    assert msg["interrupted"] is True
    assert "ts" in msg
    # 语音打断 + 新轮次已发出且旧 busy 已清理
    assert win.pet._voice_coordinator.barged >= 1
    assert win.sent == [("换个话题", False)]
    assert win._steer_seq == 1
    assert win._steering_in_progress is False


def test_steer_empty_partial_leaves_no_empty_bubble():
    win = _FakeWin(busy=True, current_text="")
    win.current_bubble = types.SimpleNamespace(role="assistant", text="")
    assert steering.steer_active_turn(win, "新问题") is True
    assert win.messages == []
    assert win.current_bubble is None
    assert win.bubbles == []
    assert win.sent == [("新问题", False)]


def test_busy_empty_or_attachment_does_not_steer():
    win = _FakeWin(busy=True, current_text="半句")
    win.input = _FakeInput("")
    ChatRequestDomain.send_message(win)
    assert win.sent == [] and win.busy is True and not hasattr(win, "_steer_seq")

    win2 = _FakeWin(busy=True, current_text="半句")
    win2.input = _FakeInput("带图消息")
    win2._pending_atts = [{"kind": "image", "path": "x.png"}]
    ChatRequestDomain.send_message(win2)
    assert win2.sent == [] and win2.busy is True and not hasattr(win2, "_steer_seq")


def test_steering_recursion_guard():
    win = _FakeWin(busy=True, current_text="半句")
    win._steering_in_progress = True
    assert steering.steer_active_turn(win, "嵌套") is False
    assert win.sent == []
    assert not hasattr(win, "_steer_seq")
    assert win.busy is True
    assert win.pet._voice_coordinator.barged == 0
