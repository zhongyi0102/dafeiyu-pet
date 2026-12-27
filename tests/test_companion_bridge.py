# -*- coding: utf-8 -*-
"""tests/test_companion_bridge.py — CompanionProactiveBridge 单元测试。"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from petcore.proactive.adaptive_pacer import AdaptivePacer
from petcore.proactive.capability_router import (
    STATUS_EXECUTED,
    TIER_DIRECT,
    CapabilityRouter,
    CapabilitySpec,
)
from petcore.proactive.companion_bridge import (
    CAP_CARE_FOLLOWUP,
    CAP_KNOW_ME_QUIZ,
    CAP_MILESTONE_GREETING,
    CAP_MORNING_RITUAL,
    CAP_NIGHT_RITUAL,
    CAP_TIME_CAPSULE,
    CAP_TOPIC_RESCUE,
    CAP_WATCH_ALONG,
    RITUAL_CAPABILITIES,
    CompanionProactiveBridge,
)


def _write_care_threads(app_dir: Path, payload: object) -> Path:
    path = app_dir / "data" / "memory" / "care_threads.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def test_morning_ritual_trigger_and_same_day_dedup(tmp_path: Path) -> None:
    bridge = CompanionProactiveBridge(str(tmp_path))
    signals = {
        "today_str": "2026-12-24",
        "hour": 8,
        "minute": 30,
        "city": "上海",
        "weather_snap": {"description": "晴", "temperature": 18},
        "todo_count": 2,
    }
    first = bridge.evaluate_proactive_tick(signals, now=1_700_000_000.0)
    assert len(first) == 1
    assert first[0]["status"] == STATUS_EXECUTED
    assert first[0]["name"] == CAP_MORNING_RITUAL
    assert "上海今天晴 18°C" in first[0]["message"]
    assert "2 项待办" in first[0]["message"]
    assert bridge.last_morning_date == "2026-12-24"

    # 同日再次 tick（即使跳过冷却时间）也不应重复触发早安仪式
    second = bridge.evaluate_proactive_tick(signals, now=1_700_010_000.0)
    assert second == []


def test_night_ritual_trigger_and_same_day_dedup(tmp_path: Path) -> None:
    bridge = CompanionProactiveBridge(str(tmp_path))
    # 非晚安窗口不触发
    afternoon = bridge.evaluate_proactive_tick(
        {"today_str": "2026-12-24", "hour": 15, "minute": 0, "todo_undone": 3},
        now=1_700_000_000.0,
    )
    assert afternoon == []

    # 深夜窗口 23:45 触发并记录 last_night_date
    night = bridge.evaluate_proactive_tick(
        {"today_str": "2026-12-24", "hour": 23, "minute": 45, "todo_undone": 3},
        now=1_700_000_100.0,
    )
    assert len(night) == 1
    assert night[0]["name"] == CAP_NIGHT_RITUAL
    assert "3 项待办" in night[0]["message"]
    assert bridge.last_night_date == "2026-12-24"

    # 同日再次 tick 去重
    repeat = bridge.evaluate_proactive_tick(
        {"today_str": "2026-12-24", "hour": 23, "minute": 55, "todo_undone": 3},
        now=1_700_008_000.0,
    )
    assert repeat == []


def test_care_followup_from_signals_and_disk_threads(tmp_path: Path) -> None:
    # 1) 优先从 signals['care_items'] 取待跟进项
    bridge = CompanionProactiveBridge(str(tmp_path))
    res = bridge.evaluate_proactive_tick(
        {
            "today_str": "2026-12-24",
            "hour": 14,
            "care_items": [
                {"topic": "已问过的事", "category": "work", "status": "asked"},
                {"topic": "发烧头疼", "category": "health", "status": "open"},
            ],
        },
        now=1_700_000_000.0,
    )
    assert len(res) == 1
    assert res[0]["name"] == CAP_CARE_FOLLOWUP
    assert "发烧头疼" in res[0]["message"]

    # 2) 未传 care_items 时安全读取 <app_dir>/data/memory/care_threads.json
    _write_care_threads(
        tmp_path,
        [
            {"id": "1", "topic": "已完成", "category": "work", "status": "resolved"},
            {"id": "2", "topic": "明天的面试", "category": "work", "status": "open"},
        ],
    )
    bridge2 = CompanionProactiveBridge(str(tmp_path))
    res2 = bridge2.evaluate_proactive_tick(
        {"today_str": "2026-12-24", "hour": 15},
        now=1_700_002_000.0,
    )
    assert len(res2) == 1
    assert res2[0]["name"] == CAP_CARE_FOLLOWUP
    assert "明天的面试" in res2[0]["message"]


def test_milestone_priority_and_max_one_per_tick(tmp_path: Path) -> None:
    bridge = CompanionProactiveBridge(str(tmp_path))
    # 同时满足 里程碑 + 早安仪式 + 情绪关怀，单次 tick 必须只发 1 条且里程碑优先
    signals = {
        "today_str": "2026-12-24",
        "hour": 9,
        "minute": 0,
        "city": "北京",
        "todo_count": 1,
        "care_items": [{"topic": "赶方案", "category": "work", "status": "open"}],
        "milestone_hit": {"title": "相识一百天", "days": 100},
    }
    res = bridge.evaluate_proactive_tick(signals, now=1_700_000_000.0)
    assert len(res) == 1
    assert res[0]["name"] == CAP_MILESTONE_GREETING
    assert "相识一百天" in res[0]["message"]
    assert "100" in res[0]["message"]
    # 早安尚未被触发，因此 last_morning_date 仍为空
    assert bridge.last_morning_date == ""

    # 下一次 tick（里程碑冷却中）才轮到早安仪式，依旧最多 1 条
    res2 = bridge.evaluate_proactive_tick(signals, now=1_700_000_010.0)
    assert len(res2) == 1
    assert res2[0]["name"] == CAP_MORNING_RITUAL
    assert bridge.last_morning_date == "2026-12-24"


@pytest.mark.parametrize(
    "guard_key",
    ["quiet", "fullscreen", "privacy_blocked", "boot_guard"],
)
def test_hard_guards_block_all_proactive_ticks(tmp_path: Path, guard_key: str) -> None:
    bridge = CompanionProactiveBridge(str(tmp_path))
    signals = {
        guard_key: True,
        "today_str": "2026-12-24",
        "hour": 8,
        "minute": 0,
        "milestone_hit": "一周年",
        "care_items": ["头疼"],
    }
    res = bridge.evaluate_proactive_tick(signals, now=1_700_000_000.0)
    assert res == []
    assert bridge.last_morning_date == ""


def test_user_reaction_pacer_cooling_and_warming(tmp_path: Path) -> None:
    bridge = CompanionProactiveBridge(str(tmp_path))
    base_mult = bridge.pacer.cooldown_multiplier

    # 连续忽略 -> 降温（倍率上升，并持久化到 adaptive_pacer.json）
    m1 = bridge.record_user_reaction(False)
    m2 = bridge.record_user_reaction(False)
    assert m1 > base_mult
    assert m2 > m1
    assert bridge.pacer.consecutive_ignored == 2
    assert os.path.isfile(tmp_path / "data" / "memory" / "adaptive_pacer.json")

    # 用户互动 -> 升温（倍率下降，连续忽略归零）
    m3 = bridge.record_user_reaction(True)
    assert m3 < m2
    assert bridge.pacer.consecutive_ignored == 0


def test_cooldown_prevents_repeated_care_spam(tmp_path: Path) -> None:
    bridge = CompanionProactiveBridge(str(tmp_path))
    signals = {
        "today_str": "2026-12-24",
        "hour": 14,
        "care_items": ["最近失眠"],
    }
    first = bridge.evaluate_proactive_tick(signals, now=1_700_000_000.0)
    assert len(first) == 1
    assert first[0]["name"] == CAP_CARE_FOLLOWUP

    # 冷却期内再次 tick 不应刷屏
    second = bridge.evaluate_proactive_tick(signals, now=1_700_000_300.0)
    assert second == []

    # 冷却期满后同一惦记条目仍在 24h 防复读冷却中，不再重复追问
    third = bridge.evaluate_proactive_tick(signals, now=1_700_002_000.0)
    assert third == []

    # 换一条新的惦记事项则允许触发
    other = bridge.evaluate_proactive_tick(
        {"today_str": "2026-12-24", "hour": 14, "care_items": ["明天要早起"]},
        now=1_700_002_100.0,
    )
    assert len(other) == 1
    assert other[0]["name"] == CAP_CARE_FOLLOWUP
    assert "明天要早起" in other[0]["message"]


def test_exception_isolation_corrupt_json_and_bad_inputs(tmp_path: Path) -> None:
    bad_path = tmp_path / "data" / "memory" / "care_threads.json"
    bad_path.parent.mkdir(parents=True, exist_ok=True)
    bad_path.write_text("{broken json!!!", encoding="utf-8")

    bridge = CompanionProactiveBridge(str(tmp_path))
    # 损坏 JSON 不应崩溃
    assert bridge.evaluate_proactive_tick({"today_str": "2026-12-24", "hour": 14}, now=1_700_000_000.0) == []
    # 非字典 signals 不应崩溃
    assert bridge.evaluate_proactive_tick(None, now=1_700_000_000.0) == []  # type: ignore[arg-type]


def test_exception_isolation_broken_custom_handler_falls_through(tmp_path: Path) -> None:
    pacer = AdaptivePacer(tmp_path / "data" / "memory" / "adaptive_pacer.json")
    router = CapabilityRouter(pacer=pacer)

    def _boom(_params: dict) -> dict:
        raise RuntimeError("simulated handler crash")

    router.register(
        CapabilitySpec(
            name=CAP_MILESTONE_GREETING,
            tier=TIER_DIRECT,
            description="boom",
            handler=_boom,
            daily_limit=3,
            cooldown_sec=60.0,
        )
    )
    bridge = CompanionProactiveBridge(str(tmp_path), router=router, pacer=pacer)
    res = bridge.evaluate_proactive_tick(
        {
            "today_str": "2026-12-24",
            "hour": 14,
            "milestone_hit": "一周年",
            "care_items": ["有点累"],
        },
        now=1_700_000_000.0,
    )
    # 里程碑 handler 异常被 router 吞掉并返回 error，bridge 顺滑降级到情绪关怀且不崩溃
    assert len(res) == 1
    assert res[0]["name"] == CAP_CARE_FOLLOWUP
    assert "有点累" in res[0]["message"]


def _local_noon_ts(year: int, month: int, day: int, hour: int = 12, minute: int = 0) -> float:
    return time.mktime((year, month, day, hour, minute, 0, 0, 0, -1))


def test_ritual_and_care_state_persist_across_restart(tmp_path: Path) -> None:
    day = "2026-12-24"
    base = _local_noon_ts(2026, 12, 24)

    ritual_dir = tmp_path / "ritual"
    b1 = CompanionProactiveBridge(str(ritual_dir))
    morning = b1.evaluate_proactive_tick(
        {"today_str": day, "hour": 8, "minute": 30, "city": "上海"},
        now=base,
    )
    assert len(morning) == 1 and morning[0]["name"] == CAP_MORNING_RITUAL
    assert (ritual_dir / "data" / "state" / "companion_bridge_state.json").exists()
    assert (ritual_dir / "data" / "state" / "capability_router_state.json").exists()
    assert not list((ritual_dir / "data" / "state").glob("*.tmp"))

    b2 = CompanionProactiveBridge(str(ritual_dir))
    assert b2.last_morning_date == day
    assert b2.evaluate_proactive_tick(
        {"today_str": day, "hour": 8, "minute": 45, "city": "上海"},
        now=base + 600.0,
    ) == []

    night = b2.evaluate_proactive_tick(
        {"today_str": day, "hour": 23, "minute": 45, "todo_undone": 2},
        now=base + 12 * 3600.0,
    )
    assert len(night) == 1 and night[0]["name"] == CAP_NIGHT_RITUAL
    b3 = CompanionProactiveBridge(str(ritual_dir))
    assert b3.last_night_date == day
    assert b3.evaluate_proactive_tick(
        {"today_str": day, "hour": 23, "minute": 55, "todo_undone": 2},
        now=base + 12 * 3600.0 + 600.0,
    ) == []

    care_dir = tmp_path / "care"
    c1 = CompanionProactiveBridge(str(care_dir))
    care_sig = {
        "today_str": day,
        "hour": 14,
        "care_items": [{"id": "c1", "topic": "头疼", "category": "health", "status": "open"}],
    }
    first = c1.evaluate_proactive_tick(care_sig, now=base)
    assert len(first) == 1 and first[0]["name"] == CAP_CARE_FOLLOWUP
    c2 = CompanionProactiveBridge(str(care_dir))
    assert c2.evaluate_proactive_tick(care_sig, now=base + 2000.0) == []
    other = c2.evaluate_proactive_tick(
        {
            "today_str": day,
            "hour": 14,
            "care_items": [{"id": "c2", "topic": "赶报告", "category": "work", "status": "open"}],
        },
        now=base + 2100.0,
    )
    assert len(other) == 1 and other[0]["name"] == CAP_CARE_FOLLOWUP
    assert "赶报告" in other[0]["message"]


def test_capsule_watch_and_rescue_anti_repeat_across_restart(tmp_path: Path) -> None:
    day = "2026-12-24"
    base = _local_noon_ts(2026, 12, 24)

    capsule_dir = tmp_path / "capsule"
    c1 = CompanionProactiveBridge(str(capsule_dir))
    cap_sig = {
        "today_str": day,
        "hour": 14,
        "due_capsule": {"id": "cap_1", "title": "给年底的自己"},
    }
    first = c1.evaluate_proactive_tick(cap_sig, now=base)
    assert len(first) == 1 and first[0]["name"] == CAP_TIME_CAPSULE
    assert "「" not in first[0]["message"]
    c2 = CompanionProactiveBridge(str(capsule_dir))
    assert "cap_1" in c2._reminded_capsules
    assert c2.evaluate_proactive_tick(cap_sig, now=base + 4000.0) == []

    watch_dir = tmp_path / "watch"
    w1 = CompanionProactiveBridge(str(watch_dir))
    watch_sig = {
        "today_str": day,
        "hour": 14,
        "music_title": "晴天",
        "music_artist": "周杰伦",
        "music_app": "网易云音乐",
    }
    w_first = w1.evaluate_proactive_tick(watch_sig, now=base)
    assert len(w_first) == 1 and w_first[0]["name"] == CAP_WATCH_ALONG
    w2 = CompanionProactiveBridge(str(watch_dir))
    assert "晴天" in w2._recent_watch_titles
    assert w2.evaluate_proactive_tick(watch_sig, now=base + 2000.0) == []

    rescue_dir = tmp_path / "rescue"
    r1 = CompanionProactiveBridge(str(rescue_dir))
    rescue_sig = {
        "today_str": day,
        "hour": 14,
        "recent_messages": [
            {"role": "user", "content": "嗯"},
            {"role": "user", "content": "哈哈"},
        ],
    }
    r_first = r1.evaluate_proactive_tick(rescue_sig, now=base)
    assert len(r_first) == 1 and r_first[0]["name"] == CAP_TOPIC_RESCUE
    assert r1._recent_rescue_topics
    first_key = r1._recent_rescue_topics[-1]
    r2 = CompanionProactiveBridge(str(rescue_dir))
    assert first_key in r2._recent_rescue_topics
    r_second = r2.evaluate_proactive_tick(rescue_sig, now=base + 2000.0)
    if r_second:
        assert r_second[0]["name"] == CAP_TOPIC_RESCUE
        assert r_second[0]["result"]["topic_key"] != first_key
    assert "「" not in r_first[0]["message"]


def test_quiz_pending_slot_skipped_after_restart(tmp_path: Path) -> None:
    day = "2026-12-24"
    base = _local_noon_ts(2026, 12, 24)
    bridge_dir = tmp_path / "quiz"
    b1 = CompanionProactiveBridge(str(bridge_dir))
    sig = {"today_str": day, "hour": 12, "allow_know_me_quiz": True}
    first = b1.evaluate_proactive_tick(sig, now=base)
    assert len(first) == 1 and first[0]["name"] == CAP_KNOW_ME_QUIZ
    first_qid = first[0]["result"].get("question_id")
    assert first_qid == "taste"

    b2 = CompanionProactiveBridge(str(bridge_dir))
    later = b2.evaluate_proactive_tick(sig, now=base + 15000.0)
    assert len(later) == 1 and later[0]["name"] == CAP_KNOW_ME_QUIZ
    assert later[0]["result"].get("question_id") != "taste"


def test_allowed_capabilities_filters_candidates(tmp_path: Path) -> None:
    assert RITUAL_CAPABILITIES == frozenset(
        {CAP_MORNING_RITUAL, CAP_NIGHT_RITUAL, CAP_MILESTONE_GREETING, CAP_TIME_CAPSULE}
    )
    day = "2026-12-24"
    base = _local_noon_ts(2026, 12, 24)
    bridge = CompanionProactiveBridge(str(tmp_path))
    signals = {
        "today_str": day,
        "hour": 8,
        "minute": 30,
        "care_items": [{"topic": "赶方案", "category": "work", "status": "open"}],
    }
    only_morning = bridge.evaluate_proactive_tick(
        signals,
        now=base,
        allowed_capabilities={CAP_MORNING_RITUAL},
    )
    assert len(only_morning) == 1
    assert only_morning[0]["name"] == CAP_MORNING_RITUAL

    other_dir = tmp_path / "empty_allowed"
    bridge2 = CompanionProactiveBridge(str(other_dir))
    assert bridge2.evaluate_proactive_tick(
        signals,
        now=base,
        allowed_capabilities=[],
    ) == []
