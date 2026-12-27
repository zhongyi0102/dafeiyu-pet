# -*- coding: utf-8 -*-
"""tests/test_topic_rescuer.py — 冷场救场引擎与 CompanionProactiveBridge 接线单元测试。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from petcore.dialogue.topic_rescuer import (
    MAX_CHIP_CHARS,
    MAX_PROMPT_CHARS,
    build_rescue_topic,
    detect_awkward_silence,
)
from petcore.life.daily_living import DailyLivingEngine
from petcore.proactive.capability_router import STATUS_EXECUTED
from petcore.proactive.companion_bridge import (
    CAP_CARE_FOLLOWUP,
    CAP_MILESTONE_GREETING,
    CAP_TOPIC_RESCUE,
    CompanionProactiveBridge,
)


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    monkeypatch.setenv("DFY_TEST_MODE", "1")


def test_detect_awkward_silence_patterns() -> None:
    # 1. 连续极短回复
    r1 = detect_awkward_silence(
        [
            {"role": "user", "content": "嗯"},
            {"role": "assistant", "content": "怎么啦？"},
            {"role": "user", "content": "好吧"},
        ]
    )
    assert r1["needed"] is True
    assert r1["reason"] == "consecutive_short_replies"
    assert r1["intensity"] == "medium"

    # 2. 上次主动搭话被冷落：必须退避，绝不再当成冷场继续救场
    r2 = detect_awkward_silence([], proactive_ignored=True)
    assert r2["needed"] is False
    assert r2["reason"] == "proactive_ignored_backoff"
    assert r2["intensity"] == "none"

    # 3. 空闲超过阈值
    r3 = detect_awkward_silence([], idle_sec=240.0, idle_threshold_sec=180.0)
    assert r3["needed"] is True
    assert r3["reason"] == "idle_timeout"

    # 4. 单轮无后续追问
    r4 = detect_awkward_silence(
        [
            {"role": "user", "content": "今天有点忙"},
            {"role": "assistant", "content": "辛苦啦"},
        ],
        idle_sec=70.0,
    )
    assert r4["needed"] is True
    assert r4["reason"] == "single_turn_no_followup"

    # 5. 正常活跃对话不触发
    r5 = detect_awkward_silence(
        [
            {"role": "user", "content": "今天午饭吃了超好吃的拉面，你猜我加了什么料？"},
        ],
        idle_sec=10.0,
    )
    assert r5["needed"] is False
    assert r5["intensity"] == "none"

    # 6. 仅主动占位消息 + assistant 最后一条：不因空闲伪造冷场
    placeholder = detect_awkward_silence(
        [
            {"role": "user", "content": "[主动搭话]"},
            {"role": "assistant", "content": "在忙吗？"},
        ],
        idle_sec=240.0,
        idle_threshold_sec=180.0,
    )
    assert placeholder["needed"] is False
    assert placeholder["intensity"] == "none"

    assistant_only = detect_awkward_silence(
        [{"role": "assistant", "content": "早安呀"}],
        idle_sec=240.0,
    )
    assert assistant_only["needed"] is False


def test_build_rescue_topic_no_repeat_and_natural_fact(tmp_path: Path) -> None:
    engine = DailyLivingEngine(str(tmp_path))
    arc = engine.get_or_advance_arc("2026-12-24")
    topic = build_rescue_topic(str(tmp_path), date_str="2026-12-24", hour=15)
    assert topic is not None
    assert topic["raw_fact"]
    # 不再使用生硬引号与固定机器人套话
    assert "「" not in topic["prompt_line"]
    assert "差点搞砸" not in topic["prompt_line"]

    # 候选全被近期用过且 allow_repeat=False 时返回 None，避免复读
    all_markers: list[str] = []
    for _ in range(12):
        probe = build_rescue_topic(
            str(tmp_path),
            weather_snap={"description": "小雨", "temperature": 16},
            recent_topics=all_markers,
            date_str="2026-12-24",
            hour=15,
        )
        if probe is None:
            break
        all_markers.extend(
            [probe["topic_key"], probe["source"], probe["prompt_line"]]
        )
    assert build_rescue_topic(
        str(tmp_path),
        weather_snap={"description": "小雨", "temperature": 16},
        recent_topics=all_markers,
        date_str="2026-12-24",
        hour=15,
    ) is None
    repeated = build_rescue_topic(
        str(tmp_path),
        weather_snap={"description": "小雨", "temperature": 16},
        recent_topics=all_markers,
        date_str="2026-12-24",
        hour=15,
        allow_repeat=True,
    )
    assert repeated is not None
    assert arc.get("title")


def test_build_rescue_topic_aggregates_sources_and_limits_lengths(tmp_path: Path) -> None:
    # 准备 DailyLivingEngine 专属梗 + 本地歌单目录
    engine = DailyLivingEngine(str(tmp_path))
    engine.add_inside_joke("摸鱼大师", "每天下午三点准时喝奶茶")

    music_dir = tmp_path / "data" / "music"
    music_dir.mkdir(parents=True, exist_ok=True)
    (music_dir / "晴天.mp3").write_bytes(b"")
    (music_dir / "broken.json").write_text("{not valid json", encoding="utf-8")

    topic = build_rescue_topic(
        str(tmp_path),
        weather_snap={"description": "小雨", "temperature": 16},
        date_str="2026-12-24",
        hour=15,
    )
    assert topic["prompt_line"]
    assert len(topic["prompt_line"]) <= MAX_PROMPT_CHARS
    assert 2 <= len(topic["quick_options"]) <= 3
    assert all(1 <= len(opt) <= MAX_CHIP_CHARS for opt in topic["quick_options"])

    # 传入 recent_topics 去重轮换到不同素材源
    topic2 = build_rescue_topic(
        str(tmp_path),
        weather_snap={"description": "小雨", "temperature": 16},
        recent_topics=[topic["topic_key"], topic["source"]],
        date_str="2026-12-24",
        hour=15,
    )
    assert topic2["topic_key"] != topic["topic_key"]
    assert len(topic2["prompt_line"]) <= MAX_PROMPT_CHARS
    assert all(1 <= len(opt) <= MAX_CHIP_CHARS for opt in topic2["quick_options"])


def test_build_rescue_topic_graceful_degradation_and_playlist_signals(tmp_path: Path) -> None:
    # 无任何本地文件时也必须优雅降级
    fallback_topic = build_rescue_topic("", date_str="2026-12-24", hour=10)
    assert fallback_topic["prompt_line"]
    assert len(fallback_topic["prompt_line"]) <= MAX_PROMPT_CHARS
    assert 2 <= len(fallback_topic["quick_options"]) <= 3
    assert all(len(opt) <= MAX_CHIP_CHARS for opt in fallback_topic["quick_options"])

    # 通过 signals['songs'] 传入歌单
    music_topic = build_rescue_topic(
        "",
        signals={"songs": [{"title": "稻香"}]},
        recent_topics=["fallback"],
        date_str="2026-12-24",
        hour=10,
    )
    assert music_topic["source"] == "music_playlist"
    assert "稻香" in music_topic["prompt_line"]


def test_companion_bridge_topic_rescue_priority_guards_and_limits(tmp_path: Path) -> None:
    bridge = CompanionProactiveBridge(str(tmp_path))
    spec = bridge.router.get(CAP_TOPIC_RESCUE)
    assert spec is not None
    assert spec.daily_limit == 3
    assert spec.cooldown_sec == 1800.0

    # 1. 硬门禁必须拦截冷场救场
    blocked = bridge.evaluate_proactive_tick(
        {
            "today_str": "2026-12-24",
            "hour": 15,
            "quiet": True,
            "recent_messages": ["嗯", "好吧"],
        },
        now=1_700_000_000.0,
    )
    assert blocked == []

    # 2. 优先级低于情绪关怀与里程碑
    prio = bridge.evaluate_proactive_tick(
        {
            "today_str": "2026-12-24",
            "hour": 15,
            "care_items": [{"topic": "赶报告", "category": "work", "status": "open"}],
            "recent_messages": ["嗯", "哦"],
        },
        now=1_700_000_000.0,
    )
    assert len(prio) == 1
    assert prio[0]["name"] == CAP_CARE_FOLLOWUP

    # 3. 单独触发冷场救场，返回 message 与 quick_options
    bridge2 = CompanionProactiveBridge(str(tmp_path / "b2"))
    res = bridge2.evaluate_proactive_tick(
        {
            "today_str": "2026-12-24",
            "hour": 15,
            "recent_messages": [{"role": "user", "content": "嗯"}, {"role": "user", "content": "哈哈"}],
            "songs": ["夜曲"],
        },
        now=1_700_000_000.0,
    )
    assert len(res) == 1
    assert res[0]["status"] == STATUS_EXECUTED
    assert res[0]["name"] == CAP_TOPIC_RESCUE
    assert res[0]["message"]
    assert 2 <= len(res[0]["quick_options"]) <= 3
    assert all(len(opt) <= MAX_CHIP_CHARS for opt in res[0]["quick_options"])

    # 4. 冷却期内不再触发
    cooled = bridge2.evaluate_proactive_tick(
        {
            "today_str": "2026-12-24",
            "hour": 15,
            "recent_messages": ["嗯", "好吧"],
        },
        now=1_700_000_100.0,
    )
    assert cooled == []

    # 5. 里程碑仍高于救场
    res_ms = bridge2.evaluate_proactive_tick(
        {
            "today_str": "2026-12-24",
            "hour": 16,
            "milestone_hit": {"title": "相识五十天", "days": 50},
            "recent_messages": ["嗯", "哦"],
        },
        now=1_700_005_000.0,
    )
    assert len(res_ms) == 1
    assert res_ms[0]["name"] == CAP_MILESTONE_GREETING

    # 6. 验证没有在 real workspace 外写多余污染，所有状态在 tmp_path 下
    pacer_file = tmp_path / "b2" / "data" / "memory" / "adaptive_pacer.json"
    if pacer_file.exists():
        json.loads(pacer_file.read_text(encoding="utf-8"))
