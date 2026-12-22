# -*- coding: utf-8 -*-
"""test_cover_cancel_and_intent.py — 翻唱误触发过滤与一键/口头取消单测。"""
from __future__ import annotations

import os
import types

os.environ["DFY_TEST_MODE"] = "1"

from petcore.chat.cover_cancel import cancel_cover_task, is_cover_cancel_text
from petcore.voice.tts import is_cover_request, is_sing_request


def test_capability_questions_do_not_trigger_cover():
    for q in (
        "你会唱歌吗?",
        "你会唱歌吗？",
        "你会唱吗",
        "你能唱歌吗",
        "你喜欢唱歌吗",
        "你唱歌好听吗",
        "你会唱什么歌",
        "别唱了",
        "取消翻唱",
    ):
        assert is_cover_request(q) is False, f"unexpected cover trigger: {q}"
        assert is_sing_request(q) is False, f"unexpected sing trigger: {q}"


def test_explicit_song_requests_still_trigger_cover():
    for q in ("能唱一首指纹吗", "给我唱首稻香", "来一首晴天", "唱个七里香"):
        assert is_cover_request(q) is True, f"missed cover request: {q}"
        assert is_sing_request(q) is True, f"missed sing request: {q}"


def test_cover_cancel_text_and_state_abort():
    for t in ("取消", "别唱了", "不要唱了", "取消翻唱", "停下", "算了别唱了"):
        assert is_cover_cancel_text(t) is True
    assert is_cover_cancel_text("今天天气真好") is False

    notices = []
    closed = []
    win = types.SimpleNamespace(
        _cover_session_id="sess-1",
        _cover_job_gen=1,
        _pending_voice_text="hi",
        _pending_voice_usage={"t": 1},
        _close_cover_status=lambda: closed.append(True),
        _add_notice=lambda m: notices.append(m),
        _set_usage_label=lambda s: None,
    )
    assert cancel_cover_task(win, notify=True) is True
    assert win._cover_job_gen == 2
    assert closed == [True]
    assert notices and "已取消" in notices[0]
    # 无任务时返回 False
    win._cover_session_id = None
    assert cancel_cover_task(win, notify=True) is False


def test_cancel_sets_cover_cancel_event():
    import threading
    ev = threading.Event()
    win = types.SimpleNamespace(
        _cover_session_id="s", _cover_job_gen=0, _cover_cancel_event=ev,
        _pending_voice_text="", _pending_voice_usage=None,
    )
    assert cancel_cover_task(win, notify=False) is True
    assert ev.is_set()
