# -*- coding: utf-8 -*-
"""tests/test_persona_evolution.py — 自主丰富人设引擎与梦境整合接入测试（严格隔离）。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from petcore.memory.dream_engine import DreamConsolidationEngine
from petcore.memory.growth_journal import GROWTH_SESSION_ID
from petcore.memory.persona_evolution import (
    MAX_ACTIVE_TRAITS,
    PersonaEvolutionStore,
    evolve_persona_from_episodes,
    format_evolution_journal_notice,
    parse_revoke_persona_command,
)


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    monkeypatch.setenv("DFY_TEST_MODE", "1")


def test_store_add_dedup_redact_cliche_guard_and_revoke(tmp_path: Path) -> None:
    store = PersonaEvolutionStore(str(tmp_path))

    # 敏感信息自动脱敏
    t1 = store.add_trait(
        "聊起咖啡就想多问两句，联系 sk-proj-abc123456",
        category="habit",
        evidence="邮箱 demo@example.com 提及",
        now=1_700_000_000.0,
    )
    assert t1["status"] == "active"
    assert "sk-proj-abc123456" not in t1["trait"]
    assert "demo@example.com" not in t1["evidence"]
    assert (tmp_path / "data" / "memory" / "persona_evolution.json").is_file()

    # 归一化去重累加 mentions，不重复创建
    t1_dup = store.add_trait(
        "聊起咖啡就想多问两句，联系 ***！",
        category="habit",
        now=1_700_000_100.0,
    )
    assert t1_dup["id"] == t1["id"]
    assert t1_dup["mentions"] == 2
    assert len(store.list_active()) == 1

    # 拒绝空文本与 AI 套话
    with pytest.raises(ValueError):
        store.add_trait("   ")
    with pytest.raises(ValueError):
        store.add_trait("圣诞节氛围拉满，祝你顺顺利利")

    t2 = store.add_trait("雨天爱窝在窗边听雨声", category="preference", now=1_700_000_200.0)
    active = store.list_active()
    assert [x["id"] for x in active] == [t2["id"], t1["id"]]

    # 运行时上下文包含活性特质
    ctx = store.format_runtime_context(limit=6)
    assert "大肥鱼近期长出的小习惯与偏爱" in ctx
    assert "雨天爱窝在窗边听雨声" in ctx

    # 按 1-based 序号撤回最新一条 (t2)
    revoked = store.revoke_by_ref("1")
    assert revoked is not None and revoked["id"] == t2["id"]
    assert revoked["status"] == "revoked"
    assert [x["id"] for x in store.list_active()] == [t1["id"]]

    # 按 id 撤回 t1
    revoked2 = store.revoke_by_ref(t1["id"])
    assert revoked2 is not None and revoked2["status"] == "revoked"
    assert store.list_active() == []
    assert store.format_runtime_context() == ""


def test_store_enforces_max_active_limit_and_corrupt_recovery(tmp_path: Path) -> None:
    store = PersonaEvolutionStore(str(tmp_path))
    for i in range(MAX_ACTIVE_TRAITS + 4):
        store.add_trait(f"独特的小习惯第{i:02d}号", category="habit", now=1_700_000_000.0 + i * 10)
    active = store.list_active(limit=50)
    assert len(active) == MAX_ACTIVE_TRAITS
    traits_text = {x["trait"] for x in active}
    assert "独特的小习惯第00号" not in traits_text
    assert f"独特的小习惯第{MAX_ACTIVE_TRAITS + 3:02d}号" in traits_text

    # 损坏 JSON 容错
    Path(store.path).write_text("{broken json", encoding="utf-8")
    assert store.list_active() == []


def test_evolve_from_episodes_respects_revoked_and_cap(tmp_path: Path) -> None:
    episodes = [
        {"text": "深夜一起听歌，放了好几首抒情歌单"},
        {"text": "半夜戴耳机单曲循环，歌单真好听"},
        {"text": "外面下雨降温了，冷风吹得窗响"},
        {"text": "小雨一直下，泡杯奶茶暖暖手"},
        {"text": "又点了一杯奶茶配甜品"},
    ]
    new_traits = evolve_persona_from_episodes(str(tmp_path), episodes, now=1_700_000_500.0)
    assert 1 <= len(new_traits) <= 2
    assert any("深夜听歌" in t["trait"] for t in new_traits)

    # 撤回后再次演化不应复活同一条
    store = PersonaEvolutionStore(str(tmp_path))
    first_id = new_traits[0]["id"]
    first_text = new_traits[0]["trait"]
    assert store.revoke_by_ref(first_id) is not None

    again = evolve_persona_from_episodes(str(tmp_path), episodes, now=1_700_001_000.0)
    assert all(t["trait"] != first_text for t in again)


def test_parse_revoke_command_and_format_notice() -> None:
    assert parse_revoke_persona_command("撤回人设 1") == ["1"]
    assert parse_revoke_persona_command("删人设 2") == ["2"]
    assert parse_revoke_persona_command("撤回人设 1,3") == ["1", "3"]
    assert parse_revoke_persona_command("撤回人设 #2，pe_1234abcd 2") == ["2", "pe_1234abcd"]
    assert parse_revoke_persona_command("今天天气不错") == []

    notice = format_evolution_journal_notice(
        [{"id": "pe_1111aaaa", "category": "memory_echo", "trait": "最近老一起深夜听歌"}],
        date_str="2026-12-25",
    )
    assert "人设成长报备（2026-12-25）" in notice
    assert "1. [共同记忆]" in notice
    assert "撤回人设 序号" in notice
    assert format_evolution_journal_notice([]) == ""


def test_dream_engine_runs_persona_evolution_and_preserves_current_session(
    tmp_path: Path,
) -> None:
    chats_path = tmp_path / "data" / "chat" / "chats.json"
    chats_path.parent.mkdir(parents=True, exist_ok=True)
    chats_path.write_text(
        json.dumps(
            {
                "current": "user_main_chat",
                "updated": "2026-12-25 00:00:00",
                "sessions": [{"id": "user_main_chat", "title": "主会话", "messages": []}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    engine = DreamConsolidationEngine(str(tmp_path))
    res = engine.run_cycle(
        episodes=[
            "深夜一起听歌，循环了好几首抒情歌单",
            "熬夜写代码改bug，又加班到凌晨",
            "半夜还在赶工写代码",
        ],
        date_str="2026-12-25",
        now_ts=1_700_000_000.0,
    )
    assert res["growth"]["persona_evolution"] >= 1

    saved_chats = json.loads(chats_path.read_text(encoding="utf-8"))
    assert saved_chats["current"] == "user_main_chat"
    growth_sess = next(s for s in saved_chats["sessions"] if s["id"] == GROWTH_SESSION_ID)
    evo_msgs = [m for m in growth_sess["messages"] if (m.get("meta") or {}).get("kind") == "persona_evolution"]
    assert len(evo_msgs) == 1
    assert "撤回人设 序号" in evo_msgs[0]["content"]
