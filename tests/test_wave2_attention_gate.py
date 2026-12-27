# -*- coding: utf-8 -*-
"""Wave 2A 注意力门禁测试：一键安静 / 预算 / 持久化 / 零 Qt 红线。"""
from __future__ import annotations

import ast
import json
from datetime import datetime, time as dtime
from pathlib import Path

import pytest

from petcore.proactive.attention_gate import (
    URGENT_SOURCES,
    AttentionDecision,
    AttentionGate,
)


def _cfg(min_gap=300.0, max_per_hour=4, fullscreen=True):
    return lambda: {
        "attention_gate": {
            "min_gap_sec": min_gap,
            "max_per_hour": max_per_hour,
            "fullscreen_auto_quiet": fullscreen,
        }
    }


def _gate(
    tmp_path,
    *,
    clock=None,
    dnd=False,
    fullscreen=False,
    min_gap=300.0,
    max_per_hour=4,
    fullscreen_auto_quiet=True,
):
    path = str(tmp_path / "attention_gate.json")
    return AttentionGate(
        path,
        cfg_getter=_cfg(
            min_gap=min_gap,
            max_per_hour=max_per_hour,
            fullscreen=fullscreen_auto_quiet,
        ),
        is_dnd_fn=lambda: dnd,
        is_fullscreen_fn=lambda: fullscreen,
        clock=clock or (lambda: 1_000_000.0),
    )


def test_decision_defaults_and_urgent_sources() -> None:
    d = AttentionDecision(True)
    assert d.allowed is True and d.reason == "" and d.quiet_until == 0.0
    assert {"urgent_todo", "todo_urgent", "alarm"} <= set(URGENT_SOURCES)


def test_quiet_one_hour_blocks_and_labels(tmp_path) -> None:
    now = datetime(2026, 1, 1, 19, 30).timestamp()
    gate = _gate(tmp_path, clock=lambda: now)
    until = gate.set_quiet_for(1.0)
    assert until == pytest.approx(now + 3600.0)
    assert gate.is_quiet() is True
    decision = gate.allow("care", now=now + 10)
    assert decision == AttentionDecision(False, "manual_quiet", until)
    assert gate.quiet_label() == "安静中（至 20:30）"
    assert gate.is_quiet(now=until + 1) is False
    assert gate.quiet_label(now=until + 1) == ""


def test_quiet_until_tomorrow_cross_day_and_same_day(tmp_path) -> None:
    late = datetime(2026, 1, 1, 22, 15).timestamp()
    gate = _gate(tmp_path, clock=lambda: late)
    until = gate.set_quiet_until_tomorrow(8)
    expected = datetime.combine(
        datetime(2026, 1, 2).date(), dtime(8, 0)
    ).timestamp()
    assert until == pytest.approx(expected)
    assert "明日 08:00" in gate.quiet_label()
    assert gate.is_quiet() is True

    early = datetime(2026, 1, 1, 6, 0).timestamp()
    gate2 = _gate(tmp_path / "sub", clock=lambda: early)
    until2 = gate2.set_quiet_until_tomorrow(8)
    expected2 = datetime.combine(
        datetime(2026, 1, 1).date(), dtime(8, 0)
    ).timestamp()
    assert until2 == pytest.approx(expected2)
    assert gate2.quiet_label() == "安静中（至 08:00）"


def test_clear_quiet_restores_proactive(tmp_path) -> None:
    gate = _gate(tmp_path, clock=lambda: 5000.0)
    gate.set_quiet_for(2.0)
    assert gate.allow("care", now=5100.0).allowed is False
    gate.clear_quiet()
    assert gate.is_quiet(now=5100.0) is False
    assert gate.allow("care", now=5100.0) == AttentionDecision(True, "ok")


def test_urgent_sources_exempt_from_every_gate(tmp_path) -> None:
    gate = _gate(tmp_path, dnd=True, fullscreen=True)
    gate.set_quiet_for(3.0, now=1000.0)
    for source in ("urgent_todo", "todo_urgent", "alarm"):
        assert gate.allow(source, now=1000.0) == AttentionDecision(True, "urgent")
    assert gate.allow("care", now=1000.0, urgent=True) == AttentionDecision(
        True, "urgent"
    )


def test_dnd_and_fullscreen_focus_blocks(tmp_path) -> None:
    dnd_gate = _gate(tmp_path / "dnd", dnd=True)
    assert dnd_gate.allow("care", now=1000.0) == AttentionDecision(False, "dnd")

    fs_gate = _gate(tmp_path / "fs", fullscreen=True)
    assert fs_gate.allow("care", now=1000.0) == AttentionDecision(
        False, "fullscreen_focus"
    )

    fs_off = _gate(tmp_path / "fs_off", fullscreen=True, fullscreen_auto_quiet=False)
    assert fs_off.allow("care", now=1000.0).allowed is True


def test_global_cooldown_across_sources(tmp_path) -> None:
    gate = _gate(tmp_path)
    gate.record_fire("care", now=2000.0)
    blocked = gate.allow("living_rhythm", now=2299.0)
    assert blocked == AttentionDecision(False, "global_cooldown")
    assert gate.allow("living_rhythm", now=2300.0) == AttentionDecision(True, "ok")


def test_hourly_budget_four_per_hour(tmp_path) -> None:
    gate = _gate(tmp_path, min_gap=60.0, max_per_hour=4)
    for i in range(4):
        ts = 10_000.0 + i * 100.0
        assert gate.allow("care", now=ts).allowed is True
        gate.record_fire("care", now=ts)
    # 距最后一次已过冷却，但 1 小时内已满 4 次
    blocked = gate.allow("other", now=10_400.0)
    assert blocked == AttentionDecision(False, "hourly_budget")
    # 超过窗口后恢复
    assert gate.allow("other", now=10_000.0 + 3601.0).allowed is True


def test_json_persistence_across_restart(tmp_path) -> None:
    path = tmp_path / "gate.json"
    gate1 = AttentionGate(
        str(path), cfg_getter=_cfg(), is_dnd_fn=lambda: False,
        is_fullscreen_fn=lambda: False, clock=lambda: 3000.0,
    )
    until = gate1.set_quiet_for(1.0, now=3000.0)
    gate1.record_fire("care", now=2000.0)
    assert path.exists()
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["quiet_until"] == pytest.approx(until)
    assert raw["recent_fires"] == [pytest.approx(2000.0)]

    gate2 = AttentionGate(
        str(path), cfg_getter=_cfg(), is_dnd_fn=lambda: False,
        is_fullscreen_fn=lambda: False, clock=lambda: 3100.0,
    )
    assert gate2.is_quiet(now=3100.0) is True
    assert gate2.allow("care", now=3100.0).reason == "manual_quiet"
    snap = gate2.snapshot(now=3100.0)
    assert snap["fires_last_hour"] == 1
    assert snap["last_fire"] == pytest.approx(2000.0)
    assert snap["is_quiet"] is True
    assert snap["min_gap_sec"] == 300.0
    assert snap["max_per_hour"] == 4
    assert snap["fullscreen_auto_quiet"] is True


def test_corrupt_file_backup_and_safe_fallback(tmp_path) -> None:
    path = tmp_path / "gate.json"
    path.write_text("{not valid json", encoding="utf-8")
    gate = AttentionGate(str(path), cfg_getter=_cfg(), clock=lambda: 1000.0)
    backups = list(tmp_path.glob("gate.json.corrupt.*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "{not valid json"
    assert gate.is_quiet(now=1000.0) is False
    assert gate.allow("care", now=1000.0) == AttentionDecision(True, "ok")
    # 回退后仍可正常写入新状态
    gate.set_quiet_for(0.5, now=1000.0)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["quiet_until"] == pytest.approx(2800.0)


def test_memory_only_mode_without_state_path() -> None:
    gate = AttentionGate("", cfg_getter=_cfg(), clock=lambda: 100.0)
    gate.set_quiet_for(1.0)
    gate.record_fire("care", now=50.0)
    assert gate.is_quiet() is True
    assert gate.snapshot()["fires_last_hour"] == 1


def test_no_qt_dependency_and_size_limits() -> None:
    module_path = (
        Path(__file__).resolve().parent.parent
        / "petcore" / "proactive" / "attention_gate.py"
    )
    source = module_path.read_text(encoding="utf-8")
    assert module_path.stat().st_size <= 25 * 1024

    tree = ast.parse(source)
    forbidden = ("PySide6", "PyQt5", "PyQt6", "QtCore", "QtWidgets", "shiboken")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith(forbidden), alias.name
        elif isinstance(node, ast.ImportFrom):
            assert not (node.module or "").startswith(forbidden), node.module
    assert "PySide6" not in source

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            span = node.end_lineno - node.lineno + 1
            assert span <= 100, (node.name, span)


def test_default_config_has_attention_gate() -> None:
    from petcore.config.defaults import default_config

    cfg = default_config()
    assert cfg["attention_gate"] == {
        "min_gap_sec": 300,
        "max_per_hour": 4,
        "fullscreen_auto_quiet": True,
    }
