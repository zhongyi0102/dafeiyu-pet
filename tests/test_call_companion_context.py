# -*- coding: utf-8 -*-
"""test_call_companion_context.py — 真人伴侣全维动态上下文编排集成单测。"""
from __future__ import annotations

import os
import types

os.environ["DFY_TEST_MODE"] = "1"

from petcore.chat.call_companion_context import (
    build_real_partner_turn_context,
    record_call_hangup_milestones,
)
from petcore.memory.care_threads import record_utterance_threads
from petcore.memory.relationship_milestones import set_nickname
from petcore.memory.user_portrait import observe_portrait


def test_real_partner_context_integrates_all_six_modules(tmp_path):
    app_dir = str(tmp_path)
    now = 1_700_000_000.0
    # 15A 活体懂你档案（强制确认）
    observe_portrait(
        app_dir,
        [{"dim": "comfort_style", "text": "累的时候喜欢被温柔哄着，别讲道理"}],
        force=True,
    )
    # 15B 惦记清单（写入 10 小时前的感冒悬念，现已到期）
    record_utterance_threads(app_dir, "这两天有点感冒发烧，嗓子疼", now=now - 10 * 3600)
    # 16B 专属称呼
    set_nickname(app_dir, "阿鱼", locked=True)

    win = types.SimpleNamespace(
        app_dir=app_dir,
        pet=types.SimpleNamespace(app_dir=app_dir, _weather_text="小雨", _current_action="music"),
    )
    hint = build_real_partner_turn_context(
        win,
        "今天加班好累呀，压力好大",
        emotion_label="疲惫",
        screen_on=False,
        turns=1,
        now=now,
    )
    assert "感冒" in hint or "发烧" in hint  # 15B 到期惦记顺嘴关心
    assert "温柔" in hint or "说教" in hint or "建议" in hint  # 16A 共情模式 + 15A 偏好
    assert "阿鱼" in hint  # 16B 专属称呼
    assert "小日常" in hint  # 16C 生活呼吸感


def test_followup_thread_asked_once_and_hangup_milestone_recorded(tmp_path):
    app_dir = str(tmp_path)
    now = 1_700_000_000.0
    record_utterance_threads(app_dir, "明早有个重要面试好紧张", now=now - 10 * 3600)
    win = types.SimpleNamespace(app_dir=app_dir, pet=None)

    h1 = build_real_partner_turn_context(win, "你在干嘛呢", turns=1, now=now)
    assert "面试" in h1
    # 再次首轮不会重复追问同一件事
    h2 = build_real_partner_turn_context(win, "你在干嘛呢", turns=1, now=now + 60)
    assert "面试" not in h2
    # 挂断记录共同里程碑
    unlocked = record_call_hangup_milestones(win, duration_sec=240.0, now=now)
    assert len(unlocked) >= 1
