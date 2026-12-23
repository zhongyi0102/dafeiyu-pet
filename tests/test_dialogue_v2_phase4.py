# -*- coding: utf-8 -*-
"""test_dialogue_v2_phase4.py — Deep Dialogue Engine V2 Phase 4 隔离单元测试。"""
from __future__ import annotations

import json
import os
import time

from petcore.dialogue.esm_state import ESMStateMachine
from petcore.dialogue.style_router import (
    ANTI_AI_SLOP_RULES,
    detect_ai_slop,
    route_style_hint,
)
from petcore.dialogue.telemetry import DialogueTelemetry, compute_cache_hit_ratio


def test_esm_exponential_smoothing_halflife_decay_and_persistence(tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    state_file = os.path.join(str(tmp_path), "esm_state.json")
    now = [10000.0]

    esm = ESMStateMachine(
        persist_path=state_file,
        persist_interval_sec=60.0,
        jump_threshold=0.20,
        clock=lambda: now[0],
    )
    # 初始基线 valence=0.20；delta=1.0 -> 0.7 * 0.20 + 0.3 * 1.0 = 0.44（跳变 0.24 >= 0.20 触发异步落盘）
    s1 = esm.update(valence=1.0, arousal=0.9, affection=0.9, fatigue=0.1, now_ts=now[0])
    assert abs(s1["valence"] - 0.44) < 1e-6
    assert abs(s1["arousal"] - (0.7 * 0.40 + 0.3 * 0.9)) < 1e-6

    # 等待后台异步落盘完成
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline and not os.path.isfile(state_file):
        time.sleep(0.02)
    assert os.path.isfile(state_file)

    # 1 行极短标签格式校验
    tag = esm.format_runtime_tag()
    assert "\n" not in tag
    assert tag.startswith("[ESM:") and tag.endswith("]")
    assert "mood=warm" in tag

    # 模拟 4 小时无互动 -> valence 向基线 0.20 半衰期衰减一半（0.44 -> 0.32）
    now[0] += 4.0 * 3600.0
    s2 = esm.apply_decay(now_ts=now[0])
    assert abs(s2["valence"] - 0.32) < 1e-3

    # 重启重新加载校验持久化一致性
    assert esm.flush_now() is True
    esm2 = ESMStateMachine(persist_path=state_file, clock=lambda: now[0])
    assert abs(esm2.state["valence"] - s2["valence"]) < 1e-4


def test_style_router_anti_slop_and_mode_routing():
    assert "作为一个AI" in ANTI_AI_SLOP_RULES
    voice_hint = route_style_hint("voice", esm_tag="[ESM: mood=warm energy=calm closeness=high fatigue=low]")
    text_hint = route_style_hint("text")
    assert "1–2 句" in voice_hint and "Markdown" in voice_hint and "[ESM:" in voice_hint
    assert "文字聊天" in text_hint

    assert detect_ai_slop("当然可以！作为一个AI，希望这对你有帮助。") == [
        "作为一个AI",
        "当然可以！",
        "希望这对你有帮助",
    ]
    assert detect_ai_slop("重庆明天有小雨，出门记得带伞。") == []


def test_dialogue_telemetry_jsonl_and_summary_stats(tmp_path):
    log_path = os.path.join(str(tmp_path), "dialogue_telemetry.jsonl")
    tel = DialogueTelemetry(log_path=log_path)

    assert compute_cache_hit_ratio(1000, 800) == 0.8
    assert compute_cache_hit_ratio(0, 0) == 0.0

    r1 = tel.record_turn(
        mode="voice",
        ttft_ms=320.5,
        usage={"prompt_tokens": 1000, "cached_tokens": 850},
        tool_calls=[{"name": "get_weather", "source": "open_meteo", "elapsed_ms": 140.0, "circuit_open": False}],
        esm_tag="[ESM: mood=warm energy=calm closeness=mid fatigue=low]",
        steps_used=2,
    )
    r2 = tel.record_turn(
        mode="text",
        ttft_ms=480.5,
        usage={"prompt_tokens": 1200, "cached_tokens": 900},
        tool_calls=[{"name": "web_search", "source": "bing_rss", "elapsed_ms": 5.0, "circuit_open": True}],
        esm_tag="[ESM: mood=steady energy=calm closeness=mid fatigue=low]",
        steps_used=2,
    )
    assert r1.cache_hit_ratio == 0.85
    assert r2.cache_hit_ratio == 0.75

    stats = tel.summary_stats()
    assert stats["total_turns"] == 2
    assert stats["avg_ttft_ms"] == 400.5
    assert stats["avg_cache_hit_ratio"] == 0.8
    assert stats["tool_call_count"] == 2
    assert stats["circuit_open_count"] == 1

    # 校验 JSONL 文件可读且含完整结构化字段
    with open(log_path, "r", encoding="utf-8") as f:
        lines = [json.loads(line) for line in f.read().splitlines() if line.strip()]
    assert len(lines) == 2
    assert lines[0]["esm_tag"].startswith("[ESM:")
    assert lines[1]["tool_calls"][0]["circuit_open"] is True
