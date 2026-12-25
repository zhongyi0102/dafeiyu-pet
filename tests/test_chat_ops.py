# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import shutil
import tempfile
from types import SimpleNamespace

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTDIR = os.path.join(tempfile.gettempdir(), "dfy-chat-ops")
shutil.rmtree(TESTDIR, ignore_errors=True)
os.makedirs(TESTDIR, exist_ok=True)
os.environ.setdefault("DFY_APP_DIR", TESTDIR)
os.environ.setdefault("DFY_BUNDLE_DIR", BASE)
os.environ["DFY_TEST_MODE"] = "1"

from petcore.chat.chat_ops import (
    filter_messages_for_llm,
    make_context_break_msg,
    recall_message_at,
    remove_context_break_at,
)


def test_context_break_message_shape():
    msg = make_context_break_msg(123.0)
    assert msg == {
        "role": "system",
        "kind": "context_break",
        "content": "以上内容已清除上下文",
        "ts": 123.0,
    }
    assert make_context_break_msg()["ts"] > 0


def test_filter_without_break_preserves_all():
    messages = [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}]
    assert filter_messages_for_llm(messages) == (messages, False)


def test_filter_single_break_and_recalled():
    messages = [
        {"role": "user", "content": "old"},
        make_context_break_msg(1),
        {"role": "user", "content": "new"},
        {"role": "assistant", "content": "answer", "recalled": True},
    ]
    filtered, has_break = filter_messages_for_llm(messages)
    assert has_break is True
    assert filtered == [{"role": "user", "content": "new"}]


def test_filter_multiple_breaks_uses_last():
    messages = [
        make_context_break_msg(1),
        {"role": "user", "content": "first"},
        make_context_break_msg(2),
        {"role": "assistant", "content": "second"},
    ]
    filtered, has_break = filter_messages_for_llm(messages)
    assert has_break is True
    assert filtered == [{"role": "assistant", "content": "second"}]


def test_remove_context_break_only_at_valid_marker():
    marker = make_context_break_msg(1)
    messages = [{"role": "user", "content": "hi"}, marker]
    assert remove_context_break_at(messages, 0) is False
    assert remove_context_break_at(messages, 1) is True
    assert messages == [{"role": "user", "content": "hi"}]
    assert remove_context_break_at(messages, 99) is False


def test_recall_user_and_following_assistant():
    messages = [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "reply"},
        {"role": "user", "content": "next"},
    ]
    result = recall_message_at(messages, 0)
    assert result == {
        "ok": True,
        "recalled_text": "hello",
        "removed_assistant": True,
        "index": 0,
    }
    assert messages[0] == {
        "role": "user",
        "recalled": True,
        "recalled_text": "hello",
        "content": "",
        "kind": "recalled",
    }
    assert messages[1:] == [{"role": "user", "content": "next"}]
    assert recall_message_at(messages, 0)["ok"] is False


def test_recall_tail_user_keeps_single_message():
    messages = [
        {"role": "assistant", "content": "reply"},
        {"role": "user", "content": "tail"},
    ]
    result = recall_message_at(messages, 1)
    assert result["removed_assistant"] is False
    assert len(messages) == 2
    assert messages[1]["recalled_text"] == "tail"
    assert recall_message_at(messages, 2)["ok"] is False


def test_stop_stream_cancels_voice_and_resets_busy():
    import petcore.chat.window  # noqa: F401
    from petcore.chat.requests import ChatRequestDomain

    calls = []

    class Worker:
        def request_stop(self):
            calls.append("worker")

    class VC:
        def barge_in_voice(self):
            calls.append("barge")

    class FakeSelf(ChatRequestDomain):
        def __init__(self):
            self.pet = SimpleNamespace(_voice_coordinator=VC())
            self.busy = True
            self._stop_seen = False
            self.worker = Worker()
            self._prep_seq = 0
            self._pending_voice_text = "pending"
            self._voice_pending_bubble = object()
            self._cover_session_id = "cover"
            self._chat_runtime = {
                "log": lambda *args, **kwargs: None,
                "logging": SimpleNamespace(WARNING=30),
            }

        def _drop_voice_pending_bubble(self):
            calls.append("drop")
            self._voice_pending_bubble = None

        def cancel_cover_task(self, notify=True):
            calls.append("cover")
            self._cover_session_id = None

        def _set_usage_label(self, value):
            calls.append(value)

        def _finalize_stop(self):
            self.busy = False

    state = FakeSelf()
    state.stop_stream()
    assert "barge" in calls
    assert "drop" in calls
    assert "cover" in calls
    assert "" in calls
    assert "worker" in calls
    assert state._stop_seen is True
    assert state.busy is False
    assert state._live_synth_worker is None


def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _make_win(messages=None):
    from PySide6.QtWidgets import QPlainTextEdit, QVBoxLayout, QWidget

    host = QWidget()
    layout = QVBoxLayout(host)
    layout.addStretch(1)
    calls = {"save": 0, "render": 0}
    win = SimpleNamespace(
        messages=list(messages or []),
        msg_layout=layout,
        input=QPlainTextEdit(host),
        busy=False,
        save_history=lambda: calls.__setitem__("save", calls["save"] + 1),
        _render_current_session=lambda: calls.__setitem__("render", calls["render"] + 1),
    )
    return win, host, calls


def test_recalled_strip_reedit_and_attach():
    _app()
    from PySide6.QtWidgets import QPlainTextEdit, QPushButton, QVBoxLayout, QWidget
    from petcore.chat.chat_ops_ui import (
        attach_special_message, build_recalled_strip, fill_input_for_reedit,
    )

    host = QWidget()
    layout = QVBoxLayout(host)
    layout.addStretch(1)
    win = SimpleNamespace(
        input=QPlainTextEdit(host),
        msg_layout=layout,
    )
    strip = build_recalled_strip("原话", lambda t: fill_input_for_reedit(win, t))
    btn = strip.findChild(QPushButton, "RecalledLinkBtn")
    assert btn is not None
    btn.click()
    assert win.input.toPlainText() == "原话"

    msg = {"role": "user", "content": "", "kind": "recalled",
           "recalled": True, "recalled_text": "旧消息"}
    assert attach_special_message(win, msg) is True
    assert layout.count() == 2
    host.close()


def test_context_break_strip_undo_and_clear_command():
    _app()
    from PySide6.QtWidgets import QPushButton
    from petcore.chat.chat_ops_ui import (
        attach_special_message, insert_context_break, undo_context_break,
    )
    from petcore.chat.composer_tools import dispatch_slash_command, SLASH_COMMANDS

    assert any(c[0] == "/clear" for c in SLASH_COMMANDS)
    win, host, calls = _make_win([{"role": "user", "content": "hi"}])
    assert dispatch_slash_command(win, "/clear") is True
    assert win.messages[-1].get("kind") == "context_break"
    assert insert_context_break(win) is False  # 末尾已是分隔线不重复
    marker = win.messages[-1]
    assert attach_special_message(win, marker) is True
    strip = win.msg_layout.itemAt(0).widget()
    btn = strip.findChild(QPushButton, "UndoLinkBtn")
    assert btn is not None
    btn.click()
    assert all(m.get("kind") != "context_break" for m in win.messages)
    assert undo_context_break(win, marker) is False
    assert calls["save"] >= 2 and calls["render"] >= 2
    host.close()


def test_user_bubble_context_menu_has_recall_and_recalls():
    _app()
    from PySide6.QtWidgets import QMenu
    from petcore.chat.bubble_actions import (
        attach_bubble_controls, bind_bubble_actions, populate_bubble_context_menu,
    )
    from petcore.chat.chat_ops_ui import recall_bubble
    from petcore.chat.widgets import ChatBubble

    user_msg = {"role": "user", "content": "hello"}
    asst_msg = {"role": "assistant", "content": "reply"}
    win, host, calls = _make_win([user_msg, asst_msg])
    bubble = ChatBubble("user", "hello")
    attach_bubble_controls(bubble)
    bind_bubble_actions(win, bubble, msg_ref=user_msg)
    menu = QMenu()
    populate_bubble_context_menu(bubble, menu)
    labels = [a.text() for a in menu.actions()]
    assert "撤回消息" in labels
    assert recall_bubble(win, bubble) is True
    assert user_msg.get("recalled") is True and user_msg.get("kind") == "recalled"
    assert len(win.messages) == 1
    assert calls["save"] == 1 and calls["render"] == 1
    menu.deleteLater()
    bubble.deleteLater()
    host.close()
