# -*- coding: utf-8 -*-
"""test_call_partner_sync.py — Stage 14 Partner ↔ 语音通话双向同步与 13C 纪要接线单测。"""
from __future__ import annotations

import ast
import os
from types import SimpleNamespace

from petcore.chat.call_partner_sync import (
    CALL_REFLECT_MIN_GAP,
    build_partner_call_greeting,
    build_partner_turn_hint,
    get_affection_tier,
    sync_call_hangup_to_partner,
)
from petcore.chat.call_summary import CallSummaryRecorder
from petcore.proactive.care import CareState
from petcore.proactive.needs_engine import NeedsEngine


def test_pure_python_zero_qt_and_size_budget():
    path = os.path.join("petcore", "chat", "call_partner_sync.py")
    assert os.path.getsize(path) <= 15 * 1024
    with open(path, "r", encoding="utf-8") as f:
        src = f.read()
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith(("PySide6", "PyQt5", "PyQt6"))
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert not mod.startswith(("PySide6", "PyQt5", "PyQt6"))


def test_greetings_and_turn_hints_by_tier_night_and_mood():
    cold_day = build_partner_call_greeting("cold")
    norm_day = build_partner_call_greeting("normal")
    cling_day = build_partner_call_greeting("clingy")
    assert len({cold_day, norm_day, cling_day}) == 3

    cold_night = build_partner_call_greeting("cold", is_night=True)
    norm_night = build_partner_call_greeting("normal", is_night=True)
    cling_night = build_partner_call_greeting("clingy", is_night=True)
    assert cold_night != cold_day and "夜" in cold_night
    assert norm_night != norm_day
    assert cling_night != cling_day and "夜" in cling_night

    low_mood = build_partner_call_greeting("clingy", recent_mood="疲惫")
    high_mood = build_partner_call_greeting("normal", recent_mood="开心")
    assert low_mood != cling_day and "累" in low_mood
    assert high_mood != norm_day and "心情" in high_mood

    # 未知区间安全回落 normal
    assert build_partner_call_greeting("unknown") == norm_day

    h_cold = build_partner_turn_hint("cold", turns=1)
    h_norm = build_partner_turn_hint("normal", turns=2)
    h_cling = build_partner_turn_hint("clingy", turns=6)
    assert "克制" in h_cold
    assert "自然亲近" in h_norm
    assert "撒娇" in h_cling and "多轮" in h_cling


def test_get_affection_tier_fallback_and_read():
    assert get_affection_tier(None) == "normal"
    assert get_affection_tier(SimpleNamespace()) == "normal"
    win = SimpleNamespace(pet=SimpleNamespace(_care=SimpleNamespace(affection_tier=lambda: "clingy")))
    assert get_affection_tier(win) == "clingy"
    bad = SimpleNamespace(pet=SimpleNamespace(_care=SimpleNamespace(affection_tier=lambda: 1 / 0)))
    assert get_affection_tier(bad) == "normal"


def test_short_call_under_3_turns_updates_needs_only(tmp_path):
    care = CareState(str(tmp_path / "care.json"))
    start_aff = care.affection
    needs = NeedsEngine()
    needs.miss = 0.8
    needs.social = 0.7
    reflect_called = []
    pet = SimpleNamespace(
        _care=care,
        _pro_needs_engine=needs,
        cfg={"features": {"self_reflect": True}},
        _self_worker=None,
        _self_last_ts=0.0,
        _self_start_reflect=lambda: reflect_called.append(1),
    )
    win = SimpleNamespace(pet=pet)

    res = sync_call_hangup_to_partner(
        win, turns=2, duration_sec=35.0, allow_reflect=True,
    )
    assert res["needs_updated"] is True
    assert res["affection_updated"] is False
    assert res["reflect_triggered"] is False
    assert care.affection == start_aff
    assert needs.miss < 0.8
    assert needs.social < 0.7
    assert reflect_called == []


def test_turns_ge_3_boosts_affection_respecting_daily_cap_and_decays_needs(tmp_path):
    care = CareState(str(tmp_path / "care.json"))
    start_aff = care.affection
    needs = NeedsEngine()
    needs.miss = 0.9
    needs.social = 0.8
    pet = SimpleNamespace(_care=care, _pro_needs_engine=needs, cfg={})
    win = SimpleNamespace(pet=pet)

    res = sync_call_hangup_to_partner(win, turns=3, duration_sec=90.0)
    assert res["affection_updated"] is True
    assert res["needs_updated"] is True
    assert care.affection > start_aff
    assert needs.miss == 0.0 and needs.social == 0.0
    assert "proactive_needs" in pet.cfg

    # 达到每日好感上限后，不再突破上限
    care.aff_gain_today = care.AFF_GAIN_CHAT_DAILY_MAX
    capped_aff = care.affection
    res2 = sync_call_hangup_to_partner(win, turns=5, duration_sec=120.0)
    assert res2["affection_updated"] is False
    assert care.affection == capped_aff


def test_turns_ge_4_reflect_gate_and_constitution_untouched(tmp_path):
    from petcore import partner as partner_mod

    const_snapshot = {
        "identity": "我是大肥鱼",
        "personality": "嘴硬心软、真诚陪伴",
        "bottom_lines": list(partner_mod.DEFAULT_BOTTOM_LINES),
    }
    care = CareState(str(tmp_path / "care.json"))
    reflect_called = []

    def _make_win(feat_on=True, worker=None, last_ts=0.0):
        pet = SimpleNamespace(
            _care=care,
            _pro_needs_engine=NeedsEngine(),
            cfg={
                "features": {"self_reflect": feat_on},
                "partner": {
                    "identity": const_snapshot["identity"],
                    "personality": const_snapshot["personality"],
                    "bottom_lines": list(const_snapshot["bottom_lines"]),
                },
            },
            _self_worker=worker,
            _self_last_ts=last_ts,
            _self_start_reflect=lambda: reflect_called.append(1),
        )
        return SimpleNamespace(pet=pet)

    # 1) features.self_reflect=False -> 不触发
    r_off = sync_call_hangup_to_partner(
        _make_win(feat_on=False), turns=4, duration_sec=120.0, allow_reflect=True, now=5000.0,
    )
    assert r_off["reflect_triggered"] is False

    # 2) _self_worker 忙碌 -> 不触发
    r_busy = sync_call_hangup_to_partner(
        _make_win(feat_on=True, worker=object()), turns=4, duration_sec=120.0, allow_reflect=True, now=5000.0,
    )
    assert r_busy["reflect_triggered"] is False

    # 3) 冷却间隔内 -> 不触发
    r_cool = sync_call_hangup_to_partner(
        _make_win(feat_on=True, last_ts=5000.0 - CALL_REFLECT_MIN_GAP + 60),
        turns=4, duration_sec=120.0, allow_reflect=True, now=5000.0,
    )
    assert r_cool["reflect_triggered"] is False

    # 4) 开关开启 + 空闲 + 过冷却 -> 触发一次，且宪法层绝不被触碰
    w_ok = _make_win(feat_on=True, last_ts=0.0)
    r_ok = sync_call_hangup_to_partner(
        w_ok, turns=4, duration_sec=120.0, allow_reflect=True, now=5000.0,
    )
    assert r_ok["reflect_triggered"] is True
    assert reflect_called == [1]
    for k in partner_mod.CONSTITUTION_KEYS:
        assert w_ok.pet.cfg["partner"][k] == const_snapshot[k]


def test_summary_card_posted_without_tts_and_13c_wire():
    notices = []
    tts_called = []
    pet = SimpleNamespace(
        _care=SimpleNamespace(affection_tier=lambda: "normal"),
        _pro_needs_engine=NeedsEngine(),
        cfg={},
        speak_voice=lambda *a, **k: tts_called.append(1),
    )
    win = SimpleNamespace(
        pet=pet,
        _add_notice=lambda txt: notices.append(txt),
    )
    rec = CallSummaryRecorder()
    rec.start_call(ts=1000.0)
    for i in range(4):
        rec.record_turn(f"今天讨论第{i + 1}个项目进展", emotion="happy")
    card = rec.build_summary_card(min_turns=4, ts=1125.0)
    assert card.startswith("📞 通话纪要")

    res = sync_call_hangup_to_partner(win, turns=4, duration_sec=125.0, summary_card=card)
    assert res["summary_posted"] is True
    assert notices == [card]
    assert tts_called == []


def test_graceful_noop_when_missing_components():
    res_none = sync_call_hangup_to_partner(None, turns=5, duration_sec=60.0, summary_card="📞 纪要")
    assert res_none == {
        "affection_updated": False,
        "needs_updated": False,
        "reflect_triggered": False,
        "summary_posted": False,
        "portrait_triggered": False,
    }
    res_empty = sync_call_hangup_to_partner(
        SimpleNamespace(pet=None), turns=5, duration_sec=60.0,
    )
    assert res_empty["affection_updated"] is False
    assert res_empty["needs_updated"] is False
    assert res_empty["reflect_triggered"] is False
    assert res_empty["summary_posted"] is False


def test_helpers_on_call_started_and_hangup_wire(tmp_path):
    from petcore.chat.voice_call_helpers import (
        dispatch_call_utterance,
        init_call_trackers,
        on_call_hangup,
        on_call_started,
    )

    care = CareState(str(tmp_path / "care.json"))
    care.affection = 80  # clingy
    needs = NeedsEngine()
    needs.miss = 0.85
    notices = []
    panel_subs = []
    overlay_subs = []
    sent = []

    pet = SimpleNamespace(_care=care, _pro_needs_engine=needs, cfg={})
    win = SimpleNamespace(
        pet=pet,
        busy=False,
        input=SimpleNamespace(setPlainText=lambda s: None),
        send_message=lambda: sent.append(win._pending_voice_emotion_hint),
        _add_notice=lambda txt: notices.append(txt),
    )
    panel = SimpleNamespace(
        screen_enabled=False,
        set_subtitle=lambda s: panel_subs.append(s),
    )
    overlay = SimpleNamespace(set_subtitle=lambda s: overlay_subs.append(s))

    mood_tracker, summary_rec = init_call_trackers(win)
    greeting = on_call_started(win, panel, overlay, summary_rec)
    assert greeting and overlay_subs[-1] == greeting and panel_subs[-1] == greeting

    for i in range(4):
        dispatch_call_utterance(
            win, panel, None, mood_tracker,
            f"聊聊第{i + 1}件工作安排", "[用户当前语气: 开心]", "[口语短句]",
            lambda *a, **k: None, lambda: "",
        )
    assert len(sent) == 4
    assert "很亲密" in sent[-1]
    assert summary_rec.turn_count == 4

    res = on_call_hangup(win, mood_tracker, summary_rec)
    assert res["affection_updated"] is True
    assert res["needs_updated"] is True
    assert res["summary_posted"] is True
    assert len(notices) == 1 and notices[0].startswith("📞 通话纪要")
