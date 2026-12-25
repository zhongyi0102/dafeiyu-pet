# -*- coding: utf-8 -*-
"""tests/test_curiosity_engine.py — 好奇心轻追问高频配额与悬空锁隔离单测。"""
from __future__ import annotations

import os
from datetime import datetime

os.environ["DFY_TEST_MODE"] = "1"

from petcore.memory import curiosity_engine


def _ts(year: int, month: int, day: int, hour: int, minute: int = 0) -> float:
    return datetime(year, month, day, hour, minute).timestamp()


def test_curiosity_constants_and_same_day_five_triggers(tmp_path):
    app_dir = str(tmp_path)
    assert curiosity_engine.MAX_DAILY_NUDGES == 5
    assert curiosity_engine.MIN_NUDGE_GAP_SEC == 45 * 60

    base = _ts(2026, 6, 1, 9, 0)
    # 间隔不足 45 分钟不触发
    assert curiosity_engine.maybe_pick_nudge(
        app_dir, user_query="天气不错", mood="happy", now=base
    )
    assert curiosity_engine.maybe_pick_nudge(
        app_dir, user_query="天气不错", mood="happy",
        now=base + curiosity_engine.MIN_NUDGE_GAP_SEC - 1,
    ) == ""

    for i in range(1, 5):
        now = base + i * (curiosity_engine.MIN_NUDGE_GAP_SEC + 60)
        assert curiosity_engine.maybe_pick_nudge(
            app_dir, user_query="天气不错", mood="happy", now=now
        ).startswith("[好奇心轻提示]")
    state = curiosity_engine.load_curiosity_state(app_dir)
    assert state["daily_count"] == 5
    assert curiosity_engine.maybe_pick_nudge(
        app_dir, user_query="天气不错", mood="happy", now=base + 6 * 3600
    ) == ""


def test_curiosity_pending_timeout_and_explicit_ignore(tmp_path):
    app_dir = str(tmp_path)
    t0 = _ts(2026, 6, 1, 10, 0)
    assert curiosity_engine.maybe_pick_nudge(
        app_dir, user_query="聊聊", mood="happy", now=t0
    )
    state = curiosity_engine.load_curiosity_state(app_dir)
    refused = state["pending_slot"]
    assert refused

    # 悬空超 2 小时自动释放，不冷却该维度
    state["pending_ts"] = t0 - curiosity_engine.PENDING_TIMEOUT_SEC - 1
    state["last_triggered_ts"] = t0 - curiosity_engine.PENDING_TIMEOUT_SEC - 1
    curiosity_engine.save_curiosity_state(app_dir, state)
    t1 = t0 + curiosity_engine.MIN_NUDGE_GAP_SEC + 1
    assert curiosity_engine.maybe_pick_nudge(
        app_dir, user_query="聊聊", mood="happy", now=t1
    ).startswith("[好奇心轻提示]")
    state_after = curiosity_engine.load_curiosity_state(app_dir)
    assert state_after["cooldown_until"].get(refused, 0.0) <= t1

    # 明确拒绝才进入 3 天冷却
    pending = state_after["pending_slot"]
    assert curiosity_engine.mark_nudge_ignored(app_dir, pending, now=t1 + 10) is True
    cooled = curiosity_engine.load_curiosity_state(app_dir)
    assert cooled["cooldown_until"][pending] == t1 + 10 + curiosity_engine.COOLDOWN_SECONDS
    assert cooled["pending_slot"] == ""
