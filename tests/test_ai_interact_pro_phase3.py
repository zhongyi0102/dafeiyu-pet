# -*- coding: utf-8 -*-
"""test_ai_interact_pro_phase3.py — Phase 3（打扰代价 + 分级触达 + 记忆面板 + runtime_hooks 闭环）隔离测试。"""
from __future__ import annotations

import os
import time

from petcore.dialogue.runtime_hooks import (
    build_turn_runtime_context,
    get_runtime_relationship_engine,
    get_runtime_visual_timeline,
    reset_runtime_hooks,
)
from petcore.events import EVT_PROACTIVE_DELIVERED, PetEventBus
from petcore.memory.dream_engine import DreamConsolidationEngine
from petcore.memory.fact_ledger import FactLedger
from petcore.memory.relationship_stage import RelationshipStageEngine
from petcore.proactive.dispatcher import ProactiveCompanionDispatcher
from petcore.proactive.interruptibility import InterruptibilityInput, InterruptibilityScorer
from petcore.settings.partner_memory_panel import (
    forget_fact,
    load_partner_memory_snapshot,
    toggle_fact_lock,
)


def test_interruptibility_scorer_levels_veto_and_latency():
    scorer = InterruptibilityScorer()

    # 性能：<1ms
    t0 = time.perf_counter()
    for _ in range(100):
        scorer.evaluate(InterruptibilityInput(keys_per_min=20, window_category="casual"))
    avg_ms = (time.perf_counter() - t0) * 1000.0 / 100.0
    assert avg_ms < 1.0

    # 休闲低负荷 -> speak
    r_speak = scorer.evaluate(InterruptibilityInput(keys_per_min=5, window_category="music"))
    assert r_speak.level == "speak"
    assert 0.0 <= r_speak.score < 0.30

    # 中等负荷 -> bubble
    r_bubble = scorer.evaluate(
        InterruptibilityInput(keys_per_min=80, window_category="reading", focus_minutes=20)
    )
    assert r_bubble.level == "bubble"

    # 较高负荷 -> badge_only
    r_badge = scorer.evaluate(
        InterruptibilityInput(keys_per_min=130, window_category="coding", focus_minutes=50)
    )
    assert r_badge.level == "badge_only"

    # 极高负荷或多次被无视 -> silent
    r_silent = scorer.evaluate(
        InterruptibilityInput(
            keys_per_min=160,
            window_category="meeting",
            focus_minutes=90,
            recent_ignored_count=3,
        )
    )
    assert r_silent.level == "silent"

    # 全屏 / 免打扰 / 隐私黑名单一票否决
    assert scorer.evaluate({"fullscreen": True}).level == "silent"
    assert scorer.evaluate({"fullscreen": True}).vetoed is True
    assert scorer.evaluate({"dnd": True}).level == "silent"
    assert scorer.evaluate({"privacy_blocked": True}).level == "silent"
    assert scorer.evaluate({"app_name": "1Password.exe"}).level == "silent"
    assert scorer.evaluate({"window_title": "微信"}).level == "silent"


def test_proactive_dispatcher_tiered_delivery_and_user_fadeout(tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))

    bus = PetEventBus()
    delivered_events = []
    bus.subscribe(EVT_PROACTIVE_DELIVERED, lambda ev: delivered_events.append(ev))

    rel = RelationshipStageEngine(str(tmp_path), event_bus=bus)
    rel.set_nickname("小鱼主")

    calls = []
    fades = []
    dispatcher = ProactiveCompanionDispatcher(
        relationship=rel,
        event_bus=bus,
        on_speak=lambda msg, meta: calls.append(("speak", msg, meta["preferred_address"])),
        on_bubble=lambda msg, meta: calls.append(("bubble", msg, meta["preferred_address"])),
        on_badge=lambda msg, meta: calls.append(("badge_only", msg, meta["preferred_address"])),
        on_fade_out=lambda reason: fades.append(reason),
    )

    # 轻柔语音播报
    r1 = dispatcher.dispatch("听歌听得开心吗？", signals={"window_category": "music", "keys_per_min": 0})
    assert r1["delivered"] is True and r1["level"] == "speak"
    assert calls[-1] == ("speak", "听歌听得开心吗？", "小鱼主")
    assert len(delivered_events) == 1

    # 用户开始打字 -> 立即回调淡出停止
    assert dispatcher.on_user_activity("typing") is True
    assert fades == ["typing"]
    assert dispatcher.on_user_activity("speaking") is False

    # 全屏一票否决不触达
    r_veto = dispatcher.dispatch("想陪你聊会儿", signals={"fullscreen": True})
    assert r_veto["delivered"] is False and r_veto["level"] == "silent"
    assert len(delivered_events) == 1

    # 连续被无视自动降级退避
    dispatcher.record_ignored()
    dispatcher.record_ignored()
    r2 = dispatcher.dispatch("喝口水吧", signals={"window_category": "reading", "keys_per_min": 20})
    assert r2["level"] in ("bubble", "badge_only", "silent")
    dispatcher.record_engaged()


def test_runtime_hooks_partner_stage_and_visual_timeline_loop(tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    monkeypatch.setenv("DFY_PARTNER_STAGE_HOOK", "1")
    monkeypatch.setenv("DFY_VISUAL_TIMELINE_HOOK", "1")
    reset_runtime_hooks(str(tmp_path))

    try:
        rel = get_runtime_relationship_engine(str(tmp_path))
        rel.set_nickname("阿鱼")
        tl = get_runtime_visual_timeline(str(tmp_path))
        tl.log_event("在看一只橘猫打滚的视频", app_name="B站")

        out = build_turn_runtime_context(str(tmp_path), "sess-1", "刚才我在看什么呀")
        assert "[partner_stage]" in out["partner_stage_tag"]
        assert "阿鱼" in out["partner_stage_tag"]
        assert "[recent_visual]" in out["visual_context"]
        assert "橘猫打滚" in out["visual_context"]
        assert "<runtime_context>" in out["runtime_context"]
        assert "橘猫打滚" in out["runtime_context"]

        # 环境变量开关可独立关闭
        monkeypatch.setenv("DFY_VISUAL_TIMELINE_HOOK", "0")
        out_off = build_turn_runtime_context(str(tmp_path), "sess-1", "你好")
        assert out_off["visual_context"] == ""
        assert "[partner_stage]" in out_off["partner_stage_tag"]
    finally:
        reset_runtime_hooks(str(tmp_path))


def test_partner_memory_panel_snapshot_lock_and_forget(tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))

    db_path = os.path.join(str(tmp_path), "memory", "facts_ledger.sqlite3")
    ledger = FactLedger(db_path)
    ledger.upsert_fact("主人", "喜欢的饮品", "生椰拿铁")
    ledger.upsert_fact("主人", "养的宠物", "橘猫")
    ledger.close()

    DreamConsolidationEngine(str(tmp_path)).run_cycle(["今天和橘猫一起晒太阳"], date_str="2026-12-23")

    snap = load_partner_memory_snapshot(str(tmp_path))
    assert snap["stage"]["stage_id"] == "stranger"
    assert len(snap["diaries"]) == 1
    assert len(snap["facts"]) == 2

    # 锁定后禁止遗忘
    assert toggle_fact_lock(str(tmp_path), "主人", "养的宠物") is True
    res_locked = forget_fact(str(tmp_path), "主人", "养的宠物")
    assert res_locked["ok"] is False and res_locked["reason"] == "locked"

    # 解锁后可正常遗忘
    assert toggle_fact_lock(str(tmp_path), "主人", "养的宠物") is False
    res_ok = forget_fact(str(tmp_path), "主人", "养的宠物")
    assert res_ok["ok"] is True and res_ok["retracted"] == 1

    snap2 = load_partner_memory_snapshot(str(tmp_path))
    assert len(snap2["facts"]) == 1
    assert snap2["facts"][0]["attr"] == "喜欢的饮品"
