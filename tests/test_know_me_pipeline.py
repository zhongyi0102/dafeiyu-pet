# -*- coding: utf-8 -*-
"""Wave 18 Slice A：按日成长日志补跑 + 高频好奇心/了解你小问答链路（隔离单测）。"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime

import pytest

os.environ["DFY_TEST_MODE"] = "1"

from petcore.app import dream as dream_mod
from petcore.memory import curiosity_engine
from petcore.proactive.companion_bridge import (
    CAP_KNOW_ME_QUIZ,
    CompanionProactiveBridge,
)


def _ts(year: int, month: int, day: int, hour: int, minute: int = 0) -> float:
    return datetime(year, month, day, hour, minute).timestamp()


def test_curiosity_engine_allows_five_per_day_with_45min_gap(tmp_path):
    app_dir = str(tmp_path)
    base = _ts(2026, 6, 1, 9, 0)
    for i in range(curiosity_engine.MAX_DAILY_NUDGES):
        now = base + i * (curiosity_engine.MIN_NUDGE_GAP_SEC + 60)
        text = curiosity_engine.maybe_pick_nudge(
            app_dir, user_query="今天天气真好", mood="happy", now=now
        )
        assert text.startswith("[好奇心轻提示]")
    state = curiosity_engine.load_curiosity_state(app_dir)
    assert state["daily_count"] == curiosity_engine.MAX_DAILY_NUDGES

    # 每日 5 次上限：同日再满足间隔也不触发
    blocked = curiosity_engine.maybe_pick_nudge(
        app_dir, user_query="哈哈哈", mood="happy", now=base + 6 * 3600
    )
    assert blocked == ""

    # 次日配额重置后可继续
    next_day = _ts(2026, 6, 2, 10, 0)
    assert curiosity_engine.maybe_pick_nudge(
        app_dir, user_query="早安呀", mood="happy", now=next_day
    ).startswith("[好奇心轻提示]")


def test_pending_slot_auto_released_after_two_hours(tmp_path):
    app_dir = str(tmp_path)
    t0 = _ts(2026, 6, 1, 10, 0)
    assert curiosity_engine.maybe_pick_nudge(
        app_dir, user_query="聊聊天", mood="happy", now=t0
    )
    state = curiosity_engine.load_curiosity_state(app_dir)
    old_slot = state["pending_slot"]
    assert old_slot

    # 模拟 pending_slot 悬空 3 小时仍未回复
    state["pending_ts"] = t0 - 3 * 3600
    state["last_triggered_ts"] = t0 - 3 * 3600
    state["daily_date"] = "2026-06-01"
    state["daily_count"] = 1
    curiosity_engine.save_curiosity_state(app_dir, state)

    t1 = t0 + curiosity_engine.MIN_NUDGE_GAP_SEC + 1
    nxt = curiosity_engine.maybe_pick_nudge(
        app_dir, user_query="聊聊天", mood="happy", now=t1
    )
    assert nxt.startswith("[好奇心轻提示]")
    state2 = curiosity_engine.load_curiosity_state(app_dir)
    assert state2["pending_ts"] == t1
    assert state2["cooldown_until"].get(old_slot, 0.0) <= t1


def test_mark_nudge_ignored_cools_only_refused_slot(tmp_path):
    app_dir = str(tmp_path)
    t0 = _ts(2026, 6, 1, 10, 0)
    assert curiosity_engine.maybe_pick_nudge(
        app_dir, user_query="聊聊天", mood="happy", now=t0
    )
    refused = curiosity_engine.load_curiosity_state(app_dir)["pending_slot"]
    assert refused
    assert curiosity_engine.has_ignore_cue("不想聊这个，换个话题") is True
    assert curiosity_engine.mark_nudge_ignored(app_dir, now=t0 + 60) is True
    state = curiosity_engine.load_curiosity_state(app_dir)
    assert state["pending_slot"] == ""
    assert state["cooldown_until"][refused] >= t0 + 60 + 3 * 86400 - 1

    refused_nudge = next(
        s["nudge"] for s in curiosity_engine.CURIOSITY_SLOTS if s["id"] == refused
    )
    for i in range(4):
        now = t0 + (i + 1) * (curiosity_engine.MIN_NUDGE_GAP_SEC + 10)
        text = curiosity_engine.maybe_pick_nudge(
            app_dir, user_query="聊聊天", mood="happy", now=now
        )
        assert text != refused_nudge


def test_companion_bridge_quiz_quota_and_hard_guards(tmp_path):
    bridge = CompanionProactiveBridge(str(tmp_path))
    spec = bridge.router.get(CAP_KNOW_ME_QUIZ)
    assert spec is not None
    assert spec.daily_limit == curiosity_engine.MAX_DAILY_NUDGES
    assert spec.cooldown_sec == float(curiosity_engine.MIN_NUDGE_GAP_SEC)

    base = _ts(2026, 6, 1, 21, 0)
    signals = {
        "today_str": "2026-06-01",
        "hour": 21,
        "allow_know_me_quiz": True,
    }
    res = bridge.evaluate_proactive_tick(signals, now=base)
    assert len(res) == 1
    assert res[0]["name"] == CAP_KNOW_ME_QUIZ

    # 45 分钟冷却内被拦截（不再受旧工作时段/每日 2 次限制）
    early = bridge.evaluate_proactive_tick(signals, now=base + 600)
    assert early == []

    # 免打扰 / 全屏 / 锁屏硬门禁拦截
    for key in ("in_dnd", "is_fullscreen", "locked"):
        b = CompanionProactiveBridge(str(tmp_path / key))
        blocked = b.evaluate_proactive_tick(
            {key: True, **signals}, now=base
        )
        assert blocked == []


class _GrowthApp(dream_mod.DreamDomain):
    def __init__(self, app_dir, now_ts):
        self._app_runtime = {
            "APP_DIR": str(app_dir),
            "TEST_MODE": True,
            "time": time,
        }
        self._growth_now_ts = now_ts
        self.bubble_called = False

    def say_main(self, *_args, **_kwargs):
        self.bubble_called = True

    def speak_voice(self, *_args, **_kwargs):
        self.bubble_called = True


def _patch_growth_jobs(monkeypatch: pytest.MonkeyPatch, calls: dict):
    import petcore.memory.persona_evolution as pe
    import petcore.memory.ritual_digest as rd
    import petcore.memory.self_checkup as sc

    def _checkup(app_dir, **kwargs):
        calls["checkup"] += 1
        return {"suggestions": [{"title": "测试建议"}]}

    def _evolve(app_dir, episodes, **kwargs):
        calls["persona"] += 1
        return []

    def _ritual(app_dir, **kwargs):
        calls["ritual"] += 1
        return {"date": kwargs.get("date_str", "")}

    monkeypatch.setattr(sc, "run_self_checkup", _checkup)
    monkeypatch.setattr(pe, "evolve_persona_from_episodes", _evolve)
    monkeypatch.setattr(rd, "run_ritual_digests_safe", _ritual)


def test_daily_growth_catchup_cross_day_runs_once(tmp_path, monkeypatch):
    assert dream_mod.CHECK_INTERVAL_MS == 30 * 60 * 1000
    calls = {"checkup": 0, "persona": 0, "ritual": 0}
    _patch_growth_jobs(monkeypatch, calls)

    state_path = tmp_path / "data" / "state" / "growth_catchup.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps({"last_date": "2026-06-01"}), encoding="utf-8")

    app = _GrowthApp(tmp_path, _ts(2026, 6, 2, 10, 30))
    assert app._daily_growth_catchup() is True
    assert calls == {"checkup": 1, "persona": 1, "ritual": 1}
    data = json.loads(state_path.read_text(encoding="utf-8"))
    assert data["last_date"] == "2026-06-02"
    assert app.bubble_called is False

    # 同日第二次调用不重复执行
    assert app._daily_growth_catchup() is False
    assert calls == {"checkup": 1, "persona": 1, "ritual": 1}


def test_daily_growth_catchup_evening_first_start_and_daytime_skip(
    tmp_path, monkeypatch
):
    calls = {"checkup": 0, "persona": 0, "ritual": 0}
    _patch_growth_jobs(monkeypatch, calls)

    evening_dir = tmp_path / "evening"
    app = _GrowthApp(evening_dir, _ts(2026, 6, 2, 20, 5))
    assert app._daily_growth_catchup() is True
    state_path = evening_dir / "data" / "state" / "growth_catchup.json"
    assert json.loads(state_path.read_text(encoding="utf-8"))["last_date"] == "2026-06-02"

    # 无历史状态且未到 20 点：不补跑
    day_dir = tmp_path / "daytime"
    app2 = _GrowthApp(day_dir, _ts(2026, 6, 3, 10, 0))
    assert app2._daily_growth_catchup() is False
    assert not (day_dir / "data" / "state" / "growth_catchup.json").exists()
