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
