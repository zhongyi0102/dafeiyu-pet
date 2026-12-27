# -*- coding: utf-8 -*-
"""test_proactive_capabilities.py — 阶段 2：主动能力总线 + 分级授权 + 反馈自适应测试。"""

from __future__ import annotations

import ast
import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("DFY_TEST_MODE", "1")

from petcore.proactive.adaptive_pacer import (
    DEFAULT_MULTIPLIER,
    MAX_MULTIPLIER,
    MIN_MULTIPLIER,
    AdaptivePacer,
)
from petcore.proactive.capability_router import (
    CapabilityRouter,
    CapabilitySpec,
    register_default_specs,
)

BASE = Path(__file__).resolve().parent.parent


def _new_pacer(tmp_path, name="pacer.json"):
    path = tmp_path / name
    assert str(path).startswith(str(tmp_path))
    return AdaptivePacer(str(path)), path


def test_adaptive_pacer_feedback_factors(tmp_path):
    pacer, _ = _new_pacer(tmp_path)
    assert pacer.cooldown_multiplier == DEFAULT_MULTIPLIER == 1.0
    assert pacer.consecutive_ignored == 0

    assert pacer.record_engaged() == pytest.approx(0.9)
    assert pacer.record_accepted() == pytest.approx(0.81)
    assert pacer.consecutive_ignored == 0

    assert pacer.record_ignored() == pytest.approx(0.81 * 1.35)
    assert pacer.consecutive_ignored == 1
    assert pacer.record_rejected() == pytest.approx(round(0.81 * 1.35 * 1.35, 4))
    assert pacer.consecutive_ignored == 2

    pacer.record_accepted()
    assert pacer.consecutive_ignored == 0


def test_adaptive_pacer_multiplier_bounds_locked(tmp_path):
    pacer, _ = _new_pacer(tmp_path)
    for _ in range(50):
        pacer.record_engaged()
        assert MIN_MULTIPLIER <= pacer.cooldown_multiplier <= MAX_MULTIPLIER
    assert pacer.cooldown_multiplier == MIN_MULTIPLIER

    for _ in range(50):
        pacer.record_rejected()
        assert MIN_MULTIPLIER <= pacer.cooldown_multiplier <= MAX_MULTIPLIER
    assert pacer.cooldown_multiplier == MAX_MULTIPLIER
    assert pacer.consecutive_ignored == 50


def test_effective_cooldown_hard_floor_and_scaling(tmp_path):
    pacer, _ = _new_pacer(tmp_path)
    assert pacer.effective_cooldown(5.0) == 60.0
    assert pacer.effective_cooldown(0.0) == 60.0
    assert pacer.effective_cooldown(-10.0) == 60.0
    assert pacer.effective_cooldown(5.0, min_hard_sec=120.0) == 120.0

    for _ in range(4):
        pacer.record_ignored()
    assert pacer.cooldown_multiplier == MAX_MULTIPLIER
    assert pacer.effective_cooldown(100.0) == pytest.approx(300.0)
    assert pacer.effective_cooldown(10.0, min_hard_sec=90.0) == pytest.approx(90.0)

    for _ in range(30):
        pacer.record_engaged()
    assert pacer.cooldown_multiplier == MIN_MULTIPLIER
    assert pacer.effective_cooldown(300.0) == pytest.approx(180.0)
    assert pacer.effective_cooldown(10.0) >= 60.0
    assert pacer.effective_cooldown(100.0, min_hard_sec=60.0) == 60.0


def test_pacer_persistence_and_restore(tmp_path):
    pacer, path = _new_pacer(tmp_path)
    pacer.record_ignored()
    pacer.record_rejected()
    snap = pacer.snapshot()
    assert snap["cooldown_multiplier"] == pacer.cooldown_multiplier
    assert snap["consecutive_ignored"] == 2
    assert path.exists()
    assert not (tmp_path / "pacer.json.tmp").exists()

    reloaded = AdaptivePacer(str(path))
    assert reloaded.cooldown_multiplier == pacer.cooldown_multiplier
    assert reloaded.snapshot()["consecutive_ignored"] == 2
    assert reloaded.snapshot()["ignored_count"] == 1
    assert reloaded.snapshot()["rejected_count"] == 1

    reloaded.record_engaged()
    assert reloaded.cooldown_multiplier != pacer.cooldown_multiplier
    assert reloaded.restore(snap) is True
    assert reloaded.cooldown_multiplier == snap["cooldown_multiplier"]
    assert reloaded.snapshot()["consecutive_ignored"] == 2

    reloaded.record_ignored()
    before = reloaded.snapshot()["cooldown_multiplier"]
    assert reloaded.restore() is True
    assert reloaded.snapshot()["cooldown_multiplier"] == before

    summary = reloaded.summary()
    assert summary["cooldown_multiplier"] == before
    assert "engaged_count" in summary


def test_pacer_corrupt_or_out_of_range_state(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{not json", encoding="utf-8")
    pacer = AdaptivePacer(str(path))
    assert pacer.cooldown_multiplier == 1.0
    assert pacer.consecutive_ignored == 0

    path.write_text(
        json.dumps({"cooldown_multiplier": 99.0, "consecutive_ignored": 3}),
        encoding="utf-8",
    )
    pacer2 = AdaptivePacer(str(path))
    assert pacer2.cooldown_multiplier == MAX_MULTIPLIER
    assert pacer2.consecutive_ignored == 3

    path.write_text(json.dumps({"cooldown_multiplier": -1.0}), encoding="utf-8")
    assert AdaptivePacer(str(path)).cooldown_multiplier == MIN_MULTIPLIER

    path.write_text(json.dumps({"cooldown_multiplier": "abc"}), encoding="utf-8")
    assert AdaptivePacer(str(path)).cooldown_multiplier == 1.0

    assert pacer.restore({"cooldown_multiplier": 2.5}) is True
    assert pacer.cooldown_multiplier == 2.5
    assert pacer.restore("bad") is False


def test_tier1_direct_execution(tmp_path):
    router = CapabilityRouter(pacer=AdaptivePacer(str(tmp_path / "pacer.json")))
    seen = []

    def handler(params):
        seen.append(dict(params))
        return {"weather": "晴", "city": params["city"]}

    assert router.register(CapabilitySpec("get_weather", 1, "查天气", handler))
    decision = router.request_invoke("get_weather", {"city": "北京"}, now=1000.0)
    assert decision.status == "executed"
    assert decision.tier == 1
    assert decision.result == {"weather": "晴", "city": "北京"}
    assert decision.pending_id is None
    assert decision.ok is True
    assert seen == [{"city": "北京"}]


def test_tier2_requires_confirm_then_executes(tmp_path):
    pacer = AdaptivePacer(str(tmp_path / "pacer.json"))
    router = CapabilityRouter(pacer=pacer)
    calls = []
    router.register(
        CapabilitySpec(
            "look_screen", 2, "看一下你现在的屏幕内容", lambda p: calls.append(p) or "已看屏"
        )
    )

    pending = router.request_invoke("look_screen", {"reason": "看看"}, now=2000.0)
    assert pending.status == "needs_confirm"
    assert pending.tier == 2
    assert pending.pending_id
    assert "吗" in pending.confirm_prompt
    assert "屏幕" in pending.confirm_prompt
    assert calls == []
    assert pacer.cooldown_multiplier == 1.0

    done = router.confirm_pending(pending.pending_id, True, now=2001.0)
    assert done.status == "executed"
    assert done.result == "已看屏"
    assert done.pending_id == pending.pending_id
    assert calls == [{"reason": "看看"}]
    assert pacer.cooldown_multiplier == pytest.approx(0.9)

    again = router.confirm_pending(pending.pending_id, True, now=2002.0)
    assert again.status == "error"
    assert calls == [{"reason": "看看"}]


def test_tier2_rejected_does_not_execute_and_feeds_pacer(tmp_path):
    pacer = AdaptivePacer(str(tmp_path / "pacer.json"))
    router = CapabilityRouter(pacer=pacer)
    calls = []
    router.register(
        CapabilitySpec("new_cover_song", 2, "生成一首新的翻唱歌曲", lambda p: calls.append(p) or "ok")
    )

    pending = router.request_invoke("new_cover_song", now=3000.0)
    assert pending.status == "needs_confirm"
    assert calls == []

    rejected = router.confirm_pending(pending.pending_id, False, now=3001.0)
    assert rejected.status == "rejected"
    assert rejected.name == "new_cover_song"
    assert calls == []
    assert pacer.cooldown_multiplier == pytest.approx(1.35)
    assert pacer.consecutive_ignored == 1
    assert router.confirm_pending(pending.pending_id, True, now=3002.0).status == "error"


@pytest.mark.parametrize("guard_key", ["quiet", "fullscreen", "privacy_blocked", "boot_guard"])
def test_hard_guards_block_all_capabilities(tmp_path, guard_key):
    router = CapabilityRouter(pacer=AdaptivePacer(str(tmp_path / "pacer.json")))
    calls = []
    router.register(CapabilitySpec("query_todos", 1, "查待办", lambda p: calls.append(p) or "ok"))
    router.register(CapabilitySpec("create_todo", 2, "建待办", lambda p: calls.append(p) or "ok"))

    for name in ("query_todos", "create_todo"):
        decision = router.request_invoke(
            name, {"title": "x"}, context={guard_key: True}, now=4000.0
        )
        assert decision.status == "blocked_guard"
        assert guard_key in decision.reason
        assert decision.pending_id is None
    assert calls == []

    allowed = router.request_invoke("query_todos", context={guard_key: False}, now=4000.0)
    assert allowed.status == "executed"


def test_daily_limit_and_next_day_reset(tmp_path):
    router = CapabilityRouter(pacer=AdaptivePacer(str(tmp_path / "pacer.json")))
    calls = []
    router.register(
        CapabilitySpec(
            "query_todos",
            1,
            "查待办",
            lambda p: calls.append(1) or "ok",
            daily_limit=2,
            cooldown_sec=0.0,
        )
    )
    day1 = 1_700_000_000.0

    assert router.request_invoke("query_todos", now=day1).status == "executed"
    assert router.request_invoke("query_todos", now=day1 + 1).status == "executed"
    blocked = router.request_invoke("query_todos", now=day1 + 2)
    assert blocked.status == "daily_limit"
    assert blocked.daily_used == 2
    assert blocked.daily_limit == 2
    assert len(calls) == 2

    assert router.request_invoke("query_todos", now=day1 + 86400.0).status == "executed"
    assert len(calls) == 3


def test_cooldown_scales_with_adaptive_multiplier(tmp_path):
    pacer = AdaptivePacer(str(tmp_path / "pacer.json"))
    router = CapabilityRouter(pacer=pacer)
    calls = []
    router.register(
        CapabilitySpec(
            "recall_memory", 1, "回忆", lambda p: calls.append(1) or "ok", cooldown_sec=100.0
        )
    )

    pacer.record_ignored()
    pacer.record_ignored()
    assert pacer.cooldown_multiplier == pytest.approx(1.8225)
    effective = pacer.effective_cooldown(100.0)
    assert effective == pytest.approx(182.25)

    t0 = 10_000.0
    assert router.request_invoke("recall_memory", now=t0).status == "executed"
    early = router.request_invoke("recall_memory", now=t0 + 100.0)
    assert early.status == "cooldown"
    assert early.retry_after == pytest.approx(effective - 100.0)
    assert router.request_invoke("recall_memory", now=t0 + effective - 0.1).status == "cooldown"
    assert router.request_invoke("recall_memory", now=t0 + effective).status == "executed"
    assert len(calls) == 2


def test_router_cooldown_never_below_hard_floor(tmp_path):
    pacer = AdaptivePacer(str(tmp_path / "pacer.json"))
    router = CapabilityRouter(pacer=pacer)
    router.register(
        CapabilitySpec("care_bubble", 1, "关心", lambda p: "ok", cooldown_sec=60.0)
    )
    for _ in range(10):
        pacer.record_engaged()
    assert pacer.cooldown_multiplier == MIN_MULTIPLIER

    t0 = 5000.0
    assert router.request_invoke("care_bubble", now=t0).status == "executed"
    assert router.request_invoke("care_bubble", now=t0 + 59.0).status == "cooldown"
    assert router.request_invoke("care_bubble", now=t0 + 60.0).status == "executed"


def test_handler_exception_isolated(tmp_path):
    pacer = AdaptivePacer(str(tmp_path / "pacer.json"))
    router = CapabilityRouter(pacer=pacer)

    def boom(params):
        raise RuntimeError("boom")

    router.register(CapabilitySpec("bad_direct", 1, "会炸的只读能力", boom))
    decision = router.request_invoke("bad_direct", now=6000.0)
    assert decision.status == "error"
    assert decision.reason == "handler_exception"
    assert "RuntimeError" in decision.error
    assert decision.ok is False
    assert router.request_invoke("bad_direct", now=6001.0).status == "error"

    router.register(CapabilitySpec("bad_heavy", 2, "会炸的重能力", boom))
    pending = router.request_invoke("bad_heavy", now=6002.0)
    assert pending.status == "needs_confirm"
    failed = router.confirm_pending(pending.pending_id, True, now=6003.0)
    assert failed.status == "error"
    assert "RuntimeError" in failed.error
    assert pacer.cooldown_multiplier == pytest.approx(0.9)

    router.register(CapabilitySpec("fine", 1, "正常能力", lambda p: "ok"))
    assert router.request_invoke("fine", now=6004.0).status == "executed"


def test_register_default_specs_and_replaceable_handler(tmp_path):
    router = CapabilityRouter(pacer=AdaptivePacer(str(tmp_path / "pacer.json")))
    register_default_specs(router)

    tier1_names = {
        "get_weather", "query_todos", "recall_memory",
        "web_search", "play_cached_song", "care_bubble",
    }
    tier2_names = {"look_screen", "new_cover_song", "voice_call_invite", "create_todo"}
    for name in tier1_names:
        spec = router.get(name)
        assert spec is not None and spec.tier == 1
        assert callable(spec.handler)
    for name in tier2_names:
        spec = router.get(name)
        assert spec is not None and spec.tier == 2
        assert callable(spec.handler)

    stub = router.request_invoke("get_weather", {"city": "上海"}, now=7000.0)
    assert stub.status == "executed"
    assert stub.result["capability"] == "get_weather"

    seen = []
    assert router.set_handler("query_todos", lambda p: seen.append(p) or ["写代码"])
    done = router.request_invoke("query_todos", {"limit": 5}, now=7000.0)
    assert done.status == "executed"
    assert done.result == ["写代码"]
    assert seen == [{"limit": 5}]

    router2 = CapabilityRouter(pacer=AdaptivePacer(str(tmp_path / "p2.json")))
    register_default_specs(router2, handlers={"recall_memory": lambda p: "记忆"})
    assert router2.request_invoke("recall_memory", now=7000.0).result == "记忆"


def test_unknown_capability_and_pending_return_error(tmp_path):
    router = CapabilityRouter(pacer=AdaptivePacer(str(tmp_path / "pacer.json")))
    unknown = router.request_invoke("not_exists", now=8000.0)
    assert unknown.status == "error"
    assert unknown.reason == "unknown_capability"

    missing = router.confirm_pending("missing-id", True, now=8001.0)
    assert missing.status == "error"
    assert missing.reason == "unknown_pending"

    blocked_unknown = router.request_invoke("not_exists", context={"quiet": True}, now=8002.0)
    assert blocked_unknown.status == "blocked_guard"


def test_tier2_confirm_checks_daily_limit(tmp_path):
    router = CapabilityRouter(pacer=AdaptivePacer(str(tmp_path / "p.json")))
    calls = []
    router.register(
        CapabilitySpec(
            "create_todo",
            2,
            "建待办",
            lambda p: calls.append(p) or "ok",
            daily_limit=1,
            cooldown_sec=0.0,
        )
    )
    p1 = router.request_invoke("create_todo", {"t": 1}, now=9000.0)
    p2 = router.request_invoke("create_todo", {"t": 2}, now=9001.0)
    assert p1.status == p2.status == "needs_confirm"
    assert router.confirm_pending(p1.pending_id, True, now=9002.0).status == "executed"
    second = router.confirm_pending(p2.pending_id, True, now=9003.0)
    assert second.status == "daily_limit"
    assert len(calls) == 1


def test_router_state_persists_daily_count_and_cooldown_across_restart(tmp_path):
    state_path = tmp_path / "router_state.json"
    pacer_path = tmp_path / "pacer.json"
    router = CapabilityRouter(pacer=AdaptivePacer(str(pacer_path)), state_path=str(state_path))
    calls = []
    router.register(
        CapabilitySpec(
            "query_todos",
            1,
            "查待办",
            lambda p: calls.append(1) or "ok",
            daily_limit=2,
            cooldown_sec=3600.0,
        )
    )
    t0 = 1_700_000_000.0
    assert router.request_invoke("query_todos", now=t0).status == "executed"
    assert state_path.exists()
    assert not (tmp_path / "router_state.json.tmp").exists()

    restarted = CapabilityRouter(
        pacer=AdaptivePacer(str(pacer_path)),
        state_path=str(state_path),
    )
    restarted.register(
        CapabilitySpec(
            "query_todos",
            1,
            "查待办",
            lambda p: calls.append(2) or "ok",
            daily_limit=2,
            cooldown_sec=3600.0,
        )
    )
    blocked = restarted.request_invoke("query_todos", now=t0 + 10.0)
    assert blocked.status == "cooldown"
    assert restarted.request_invoke("query_todos", now=t0 + 3600.0).status == "executed"
    limited = restarted.request_invoke("query_todos", now=t0 + 7200.0)
    assert limited.status == "daily_limit"
    assert limited.daily_used == 2
    assert len(calls) == 2

    # 损坏状态文件安全回落，不抛异常
    bad_path = tmp_path / "bad_router_state.json"
    bad_path.write_text("{broken json", encoding="utf-8")
    safe = CapabilityRouter(
        pacer=AdaptivePacer(str(tmp_path / "pacer2.json")),
        state_path=str(bad_path),
    )
    safe.register(CapabilitySpec("query_todos", 1, "查待办", lambda p: "ok", cooldown_sec=0.0))
    assert safe.request_invoke("query_todos", now=t0).status == "executed"


def test_router_accepts_state_path_and_modules_have_no_qt(tmp_path):
    state_path = tmp_path / "router_pacer.json"
    router = CapabilityRouter(str(state_path))
    assert isinstance(router.pacer, AdaptivePacer)
    assert router.pacer.state_path == str(state_path)
    router.register(CapabilitySpec("query_todos", 1, "查待办", lambda p: "ok", cooldown_sec=0.0))
    assert router.request_invoke("query_todos", now=9500.0).status == "executed"
    router.pacer.record_engaged()
    assert state_path.exists()

    qt_prefixes = ("PySide6", "PyQt5", "PyQt6", "qtpy")
    for rel in ("petcore/proactive/adaptive_pacer.py", "petcore/proactive/capability_router.py"):
        tree = ast.parse((BASE / rel).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith(qt_prefixes)
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                assert not mod.startswith(qt_prefixes)
