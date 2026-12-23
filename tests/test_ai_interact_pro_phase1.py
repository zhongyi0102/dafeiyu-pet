# -*- coding: utf-8 -*-
"""test_ai_interact_pro_phase1.py — Phase 1（Event Bus + Dream Engine + Relationship Stage）隔离测试。"""
from __future__ import annotations

import os
import time

from petcore.events import (
    CORE_EVENT_TYPES,
    EVT_CHAT_REPLY_DONE,
    EVT_PARTNER_DREAM_WRITTEN,
    EVT_PARTNER_STAGE_CHANGED,
    EVT_PET_TOUCHED,
    EventGate,
    PetEvent,
    PetEventBus,
    get_event_bus,
    reset_event_bus,
)
from petcore.memory.dream_engine import DreamConsolidationEngine
from petcore.memory.fact_ledger import FactLedger
from petcore.memory.relationship_stage import RelationshipStageEngine


def test_event_schema_and_derive():
    assert len(CORE_EVENT_TYPES) == 11
    root = PetEvent(type=EVT_CHAT_REPLY_DONE, source="chat", payload={"len": 12}, priority=80)
    child = root.derive(EVT_PET_TOUCHED, source="pet", payload={"zone": "head"})
    assert child.trace_id == root.trace_id
    assert child.depth == 1
    assert child.priority == 80
    assert child.to_dict()["type"] == EVT_PET_TOUCHED


def test_event_gate_loop_depth_debounce_cooldown_and_veto():
    gate = EventGate(max_depth=2)
    gate.set_debounce(EVT_PET_TOUCHED, 1.0)
    gate.set_cooldown(EVT_CHAT_REPLY_DONE, 5.0)

    t0 = 1000.0
    ev = PetEvent(type=EVT_PET_TOUCHED, source="pet")
    assert gate.evaluate(ev, now_ts=t0).allowed is True
    # 同 trace_id + type 防循环
    assert gate.evaluate(ev, now_ts=t0 + 2.0).reason == "loop_detected"

    # depth > 2 拦截
    deep = PetEvent(type=EVT_PET_TOUCHED, source="pet", depth=3)
    assert gate.evaluate(deep, now_ts=t0 + 3.0).reason == "max_depth_exceeded"

    # debounce 拦截
    ev2 = PetEvent(type=EVT_PET_TOUCHED, source="pet")
    assert gate.evaluate(ev2, now_ts=t0 + 0.3).reason == "debounced"
    assert gate.evaluate(ev2, now_ts=t0 + 1.5).allowed is True

    # cooldown 拦截
    c1 = PetEvent(type=EVT_CHAT_REPLY_DONE, source="chat")
    c2 = PetEvent(type=EVT_CHAT_REPLY_DONE, source="chat")
    assert gate.evaluate(c1, now_ts=t0 + 2.0).allowed is True
    assert gate.evaluate(c2, now_ts=t0 + 4.0).reason == "cooldown_active"
    assert gate.evaluate(c2, now_ts=t0 + 8.0).allowed is True

    # 全屏 / 免打扰 / 隐私黑名单一票否决
    v_ev = PetEvent(type=EVT_CHAT_REPLY_DONE, source="chat")
    assert gate.evaluate(v_ev, context={"fullscreen": True}, now_ts=t0 + 20.0).reason == "fullscreen_veto"
    assert gate.evaluate(v_ev, context={"dnd": True}, now_ts=t0 + 21.0).reason == "dnd_veto"
    assert (
        gate.evaluate(v_ev, context={"window_title": "1Password Vault"}, now_ts=t0 + 22.0).reason
        == "privacy_veto"
    )
    assert (
        gate.evaluate(v_ev, context={"app_name": "WeChat.exe"}, now_ts=t0 + 23.0).reason
        == "privacy_veto"
    )


def test_event_bus_priority_isolation_and_ring_buffer():
    bus = reset_event_bus()
    assert get_event_bus() is bus
    order = []

    def bad_handler(_ev: PetEvent):
        order.append("bad")
        raise RuntimeError("boom")

    def low_handler(_ev: PetEvent):
        order.append("low")

    def high_handler(_ev: PetEvent):
        order.append("high")

    def wild_handler(ev: PetEvent):
        order.append(f"wild:{ev.type}")

    bus.subscribe(EVT_PET_TOUCHED, low_handler, priority=10)
    bus.subscribe(EVT_PET_TOUCHED, bad_handler, priority=60)
    bus.subscribe(EVT_PET_TOUCHED, high_handler, priority=90)
    wid = bus.subscribe("*", wild_handler, priority=5)

    res = bus.publish(PetEvent(type=EVT_PET_TOUCHED, source="pet"))
    assert res["accepted"] is True
    assert res["delivered"] == 3
    assert len(res["errors"]) == 1
    assert order == ["high", "bad", "low", "wild:pet.touched"]

    assert bus.unsubscribe(wid) is True
    assert bus.unsubscribe(wid) is False

    # 环形日志上限 200
    for i in range(210):
        bus.publish(PetEvent(type=EVT_PET_TOUCHED, source=f"s{i}", payload={"i": i}))
    hist = bus.recent_events(limit=200)
    assert len(hist) == 200
    assert hist[-1]["event"]["payload"]["i"] == 209


def test_dream_consolidation_three_stages_and_offline_fallback(tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))

    bus = PetEventBus()
    received = []
    bus.subscribe(EVT_PARTNER_DREAM_WRITTEN, lambda ev: received.append(ev))

    ledger = FactLedger(os.path.join(str(tmp_path), "memory", "facts_ledger.sqlite3"))
    now = time.time()
    ledger.upsert_fact("主人", "喜欢的饮品", "冰美式", confidence=0.95, now_ts=now)

    engine = DreamConsolidationEngine(str(tmp_path), ledger=ledger, event_bus=bus)
    candidates = [
        {"entity": "主人", "attr": "晚间爱好", "value": "听轻音乐", "confidence": 0.9, "emotion": 0.8, "updated_at": now},
        {"entity": "主人", "attr": "晚间爱好", "value": "看恐怖片", "confidence": 0.4, "emotion": 0.2, "updated_at": now - 86400 * 20},
    ]
    episodes = [
        "嗯",
        {"summary": "晚上一起听了一首温柔的钢琴曲", "mood": "warm", "emotion": 0.85, "ts": now},
        {"summary": "晚上一起听了一首温柔的钢琴曲", "mood": "warm", "emotion": 0.9, "ts": now},
    ]
    result = engine.run_cycle(episodes, candidate_facts=candidates, date_str="2026-12-23", now_ts=now)
    assert len(result["light"]["episodes"]) == 1
    assert len(result["rem"]["conflicts"]) == 1
    assert result["rem"]["conflicts"][0]["kept"] == "听轻音乐"
    assert result["diary"]["source"] == "offline_deterministic"
    assert os.path.isfile(engine.diary_path)
    assert len(received) == 1
    assert "大肥鱼梦境日记" in engine.export_markdown(limit=5)

    # 验证自定义 LLM 润色与异常回退
    polished_engine = DreamConsolidationEngine(
        str(tmp_path),
        event_bus=bus,
        llm_polish=lambda draft: f"（星光润色版）{draft}",
    )
    r2 = polished_engine.run_cycle(["今天一起散步吹风很开心"], date_str="2026-12-24", now_ts=now + 60)
    assert r2["diary"]["source"] == "llm_polished"
    assert r2["diary"]["content"].startswith("（星光润色版）")
    assert len(polished_engine.load_diaries(limit=10)) == 2
    ledger.close()


def test_relationship_stage_evolution_and_runtime_tag(tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))

    bus = PetEventBus()
    stage_events = []
    bus.subscribe(EVT_PARTNER_STAGE_CHANGED, lambda ev: stage_events.append(ev))

    eng = RelationshipStageEngine(str(tmp_path), event_bus=bus)
    assert eng.get_state()["stage_id"] == "stranger"

    eng.set_nickname("阿鱼")
    eng.add_anniversary("第一次一起看晚霞", "12-23")

    # 推动关系一路升阶
    eng.record_interaction(turns=30, affection_delta=20.0, milestone="第一次听歌", date_str="2026-12-23")
    st1 = eng.get_state(today_str="2026-12-23")
    assert st1["stage_id"] in ("familiar", "tacit", "close_partner", "soulmate")
    assert st1["anniversary_hint"] == "第一次一起看晚霞"
    assert len(stage_events) >= 1

    tag = eng.format_runtime_tag(today_str="2026-12-23")
    assert tag.startswith("[partner_stage] ")
    assert "阿鱼" in tag
    assert "第一次一起看晚霞" in tag
    assert len(tag) <= 120

    # 持久化和升到最高阶
    eng2 = RelationshipStageEngine(str(tmp_path), event_bus=bus)
    eng2.record_interaction(turns=400, affection_delta=80.0, milestone="一起跨年", date_str="2026-12-24")
    assert eng2.get_state()["stage_id"] == "soulmate"
