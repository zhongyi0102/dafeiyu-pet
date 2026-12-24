# -*- coding: utf-8 -*-
"""tests/test_companion_bridge.py — CompanionProactiveBridge 单元测试。"""
from __future__ import annotations

import json
import os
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
    CAP_MILESTONE_GREETING,
    CAP_MORNING_RITUAL,
    CAP_NIGHT_RITUAL,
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
        now=1_700_000_000.0,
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

    # 冷却期满后允许再次触发
    third = bridge.evaluate_proactive_tick(signals, now=1_700_002_000.0)
    assert len(third) == 1
    assert third[0]["name"] == CAP_CARE_FOLLOWUP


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
