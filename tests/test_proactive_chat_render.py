# -*- coding: utf-8 -*-
"""切片 A：主动搭话占位符不渲染蓝色用户气泡、改居中灰色提示条 + 用户发消息解锁刹车。"""
from __future__ import annotations

import os
import tempfile
from types import SimpleNamespace

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if not os.environ.get("DFY_APP_DIR"):
    _tmp = os.path.join(tempfile.gettempdir(), "dfy-proactive-render")
    os.makedirs(_tmp, exist_ok=True)
    os.environ["DFY_APP_DIR"] = _tmp
os.environ.setdefault("DFY_BUNDLE_DIR", BASE)
os.environ["DFY_TEST_MODE"] = "1"


def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _make_window(monkeypatch=None):
    _app()
    import petcore.consts as consts
    from petcore.chat.window import ChatWindow

    assert os.path.abspath(consts.APP_DIR) != os.path.abspath(BASE)

    pet = SimpleNamespace(cfg={}, chat_paused=False)
    win = ChatWindow.__new__(ChatWindow)
    from PySide6.QtWidgets import QVBoxLayout, QWidget
    QWidget.__init__(win, None)
    win.pet = pet
    win._chat_runtime = dict(vars(__import__("petcore.chat.window", fromlist=["x"])))
    win.msg_layout = QVBoxLayout(win)
    win.msg_layout.addStretch(1)
    win.load_more_btn = QWidget(win)
    win.messages = []
    win.sessions = []
    win.current_id = None
    win.busy = False
    win._last_role = None
    win._last_msg_ts = None
    win._avatar_small = None
    win._flush_timer = None
    win._stream_buf = ""
    win._pending_atts = []
    win._empty_state = QWidget(win)
    win.session_list = SimpleNamespace()
    win.new_btn = SimpleNamespace()
    win.memory_action = SimpleNamespace()
    win._rebuilding = True
    sess = {"id": "s1", "title": "t", "messages": [],
            "summary": "", "summarized_upto": 0, "mem_extracted_upto": 0,
            "created": "2026-01-01 00:00:00", "updated": "2026-01-01 00:00:00"}
    win.sessions = [sess]
    win.current_id = "s1"
    win.messages = sess["messages"]
    win.summary = ""
    win.summarized_upto = 0
    win._mem_extracted_upto = 0
    win._render_limit = 50
    win._saved = []
    win.save_history = lambda: win._saved.append(list(win.messages))
    win._update_empty_state = lambda: None
    win._scroll_bottom_if_follow = lambda: None
    win._scroll_bottom = lambda: None
    win._scroll_bottom_force = lambda: None
    win._update_busy_ui = lambda: None
    win._hide_typing = lambda: None
    win._restore_cover_status = lambda: None
    win._relink_cover_songs = lambda: None
    win._repair_voice_msgs = lambda: None
    win._show_typing = lambda: None
    win._set_usage_label = lambda *a, **k: None
    win._refresh_attach_bar = lambda: None
    win._refresh_combo = lambda: None
    win._update_multi_select_hint = lambda: None
    return win


def _bubbles(win):
    from petcore.chat.widgets import ChatBubble
    out = []
    for i in range(win.msg_layout.count()):
        it = win.msg_layout.itemAt(i)
        w = it.widget() if it is not None else None
        if w is None:
            continue
        for b in w.findChildren(ChatBubble):
            out.append(b)
    return out


def _labels(win):
    from PySide6.QtWidgets import QLabel
    out = []
    for i in range(win.msg_layout.count()):
        it = win.msg_layout.itemAt(i)
        w = it.widget() if it is not None else None
        if w is None:
            continue
        for lb in w.findChildren(QLabel):
            out.append(lb.text())
    return out


def test_proactive_notice_text_mapping():
    from petcore.chat.format import (
        PROACTIVE_PLACEHOLDERS, _is_proactive_placeholder, _proactive_label_text,
        _proactive_notice_text,
    )
    assert "[主动搭话]" in PROACTIVE_PLACEHOLDERS
    assert _is_proactive_placeholder("[主动搭话]")
    assert _proactive_label_text("[主动打招呼]") == "主动打招呼"
    assert _proactive_notice_text("[主动打招呼]") == "大肥鱼主动打了个招呼"
    assert _proactive_notice_text(" [主动打招呼] ") == "大肥鱼主动打了个招呼"
    assert _proactive_notice_text("[主动搭话]") == "大肥鱼主动找你聊了句"
    assert _proactive_notice_text("[宠物主动搭话]") == "大肥鱼主动找你聊了句"


def test_append_external_proactive_no_user_bubble():
    win = _make_window()
    msg = win.append_external("user", "[主动搭话]")
    assert msg is not None and msg["role"] == "user"
    assert win.messages and win.messages[-1]["content"] == "[主动搭话]"
    assert win._saved, "必须落盘历史"
    assert _bubbles(win) == [], "绝不渲染用户蓝色气泡"
    assert any("大肥鱼主动找你聊了句" in t for t in _labels(win))
    assert win._last_role == "system_notice"


def test_append_external_real_user_still_renders_bubble():
    win = _make_window()
    win.append_external("user", "你好呀")
    assert len(_bubbles(win)) == 1
    assert not any("主动找你聊了句" in t for t in _labels(win))


def test_render_current_session_matches_realtime():
    win = _make_window()
    win.messages.extend([
        {"role": "user", "content": "[主动搭话]", "ts": 1000.0},
        {"role": "assistant", "content": "在干嘛呀", "ts": 1001.0},
        {"role": "user", "content": "[主动打招呼]", "ts": 2000.0},
        {"role": "assistant", "content": "早呀", "ts": 2001.0},
    ])
    win._render_current_session()
    bs = _bubbles(win)
    assert len(bs) == 2 and all(b.role == "assistant" for b in bs)
    labels = _labels(win)
    assert any("大肥鱼主动找你聊了句" in t for t in labels)
    assert any("大肥鱼主动打了个招呼" in t for t in labels)


def test_append_external_to_session_proactive_uses_divider():
    win = _make_window()
    win.append_external_to_session("s1", "user", "[主动搭话]")
    assert len(win.sessions[0]["messages"]) == 1
    assert _bubbles(win) == []
    assert any("大肥鱼主动找你聊了句" in t for t in _labels(win))


class _DummyInput:
    def __init__(self, text=""):
        self._t = text

    def toPlainText(self):
        return self._t

    def clear(self):
        self._t = ""


def test_send_message_unlocks_proactive_brake(monkeypatch):
    import petcore.chat.requests as req
    from PySide6.QtWidgets import QWidget
    _app()

    called = []

    class Host(QWidget):
        send_message = req.ChatRequestDomain.send_message

        def __init__(self):
            super().__init__()
            self._current_session = lambda: {"id": "s1", "messages": []}
            self._t = "[主动搭话]"
            self.input = _DummyInput("嗯嗯")
            self.busy = False
            self._pending_atts = []
            self.pet = SimpleNamespace(
                _voice_coordinator=None,
                cfg={}, chat_paused=False,
                handle_remind_chat=lambda t: False,
            )
            self._chat_runtime = {"log": lambda *a, **k: None, "logging": SimpleNamespace(WARNING=1)}
            self.app = SimpleNamespace(_on_user_chat_replied=lambda: called.append("hook"))
            self._refresh_attach_bar = lambda: None
            self._ensure_image_privacy_ok = lambda: True
            self.save_history = lambda: None
            self._mem_after_user_message = lambda t: None
            self._extract_memory = lambda t: ""
            self._add_notice = lambda *a, **k: None
            self._finish_busy = lambda: None

    h = Host()
    import petcore.chat.growth_reply as gr
    monkeypatch.setattr(gr, "maybe_handle_local_reply", lambda w, t: False)
    import petcore.chat.cover_cancel as cc
    monkeypatch.setattr(cc, "maybe_cancel_cover_on_text", lambda w, t: False)
    import petcore.chat.quote_reply_bar as qrb
    monkeypatch.setattr(qrb, "record_user_turn_with_quote", lambda w, t: None)
    import petcore.chat.composer_tools as ct
    monkeypatch.setattr(ct, "dispatch_slash_command", lambda w, t: True)
    h.send_message()
    assert called == ["hook"]

    # 回退路径：没有 hook 时调用 _pro_state.mark_clicked
    clicked = []

    class St:
        def mark_clicked(self):
            clicked.append(True)

    class Host2(Host):
        def __init__(self):
            super().__init__()
            self.app = SimpleNamespace(_pro_state=St())

    h2 = Host2()
    h2.send_message()
    assert clicked == [True]
