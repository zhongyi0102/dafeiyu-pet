# -*- coding: utf-8 -*-
"""tests/test_self_checkup.py — 大肥鱼自我体检器与 DreamConsolidationEngine 隔离接线测试。"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from petcore.memory.dream_engine import DreamConsolidationEngine
from petcore.memory.feature_wishlist import FeatureWishlist
from petcore.memory.growth_journal import GROWTH_SESSION_ID
from petcore.memory.self_checkup import (
    apply_checkup_selections_and_export,
    parse_selection_reply,
    run_self_checkup,
    scan_checked_archive_options,
)


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    monkeypatch.setenv("DFY_TEST_MODE", "1")


def _seed_app_state(app_dir: Path) -> None:
    chat_dir = app_dir / "data" / "chat"
    mem_dir = app_dir / "data" / "memory"
    chat_dir.mkdir(parents=True, exist_ok=True)
    mem_dir.mkdir(parents=True, exist_ok=True)

    chats = {
        "current": "user_main_session",
        "updated": "2026-12-24 10:00:00",
        "sessions": [
            {
                "id": "user_main_session",
                "title": "日常聊天",
                "messages": [
                    {"role": "user", "content": "嗯", "ts": 1_766_548_800.0},
                    {"role": "user", "content": "好吧", "ts": 1_766_548_900.0},
                    {"role": "user", "content": "哦", "ts": 1_766_549_000.0},
                ],
            },
            {
                "id": GROWTH_SESSION_ID,
                "title": "大肥鱼成长日志",
                "messages": [
                    {
                        "role": "assistant",
                        "content": "模块：vision_engine 异常 sk-secret1234567890",
                        "ts": 1_766_549_100.0,
                        "meta": {"kind": "fault"},
                    },
                    {
                        "role": "assistant",
                        "content": "模块：vision_engine 超时",
                        "ts": 1_766_549_200.0,
                        "meta": {"kind": "fault"},
                    },
                ],
            },
        ],
    }
    (chat_dir / "chats.json").write_text(json.dumps(chats, ensure_ascii=False), encoding="utf-8")

    pacer = {
        "version": 1,
        "engaged_count": 1,
        "accepted_count": 0,
        "ignored_count": 4,
        "rejected_count": 1,
    }
    (mem_dir / "adaptive_pacer.json").write_text(json.dumps(pacer, ensure_ascii=False), encoding="utf-8")


def test_run_self_checkup_metrics_journal_archive_and_redaction(tmp_path: Path) -> None:
    _seed_app_state(tmp_path)

    res = run_self_checkup(
        str(tmp_path),
        signals={
            "blank_scenarios": ["late_night", "api_key=sk-1234567890abcdef"],
        },
        date_str="2026-12-24",
        now=1_766_550_000.0,
    )

    metrics = res["metrics"]
    assert metrics["awkward_rate"] > 0.5
    assert metrics["failure_count"] == 2
    assert metrics["engine_failure_rate"] > 0.0
    assert "late_night" in metrics["blank_scenarios"]

    suggestions = res["suggestions"]
    assert 1 <= len(suggestions) <= 5
    for idx, sug in enumerate(suggestions, start=1):
        assert sug["option_id"] == str(idx)
        assert sug["wishlist_id"]
        assert "sk-1234567890abcdef" not in sug["title"]
        assert "sk-1234567890abcdef" not in sug["evidence"]

    # 归档文件与状态文件存在且脱敏
    archive_path = Path(res["archive_path"])
    state_path = Path(res["state_path"])
    assert archive_path.is_file()
    assert archive_path.name == "checkup_2026-12-24.md"
    assert archive_path.parent.name == "growth_journal"
    assert state_path.is_file()
    archive_text = archive_path.read_text(encoding="utf-8")
    assert "- [ ] [1]" in archive_text
    assert "sk-1234567890abcdef" not in archive_text

    # 推送到成长日志且绝不修改 current 会话
    chats_after = json.loads((tmp_path / "data" / "chat" / "chats.json").read_text(encoding="utf-8"))
    assert chats_after["current"] == "user_main_session"
    journal_sess = next(s for s in chats_after["sessions"] if s["id"] == GROWTH_SESSION_ID)
    assert any(m.get("meta", {}).get("kind") == "self_checkup" for m in journal_sess["messages"])


def test_parse_reply_and_apply_selections_export_dev_cards(tmp_path: Path) -> None:
    _seed_app_state(tmp_path)
    checkup = run_self_checkup(str(tmp_path), date_str="2026-12-24", now=1_766_550_000.0)
    assert len(checkup["suggestions"]) >= 2

    # 回复文本解析覆盖多种写法
    assert parse_selection_reply("选 1,3") == ["1", "3"]
    assert parse_selection_reply("选1、2") == ["1", "2"]
    assert parse_selection_reply("我觉得 [2] 和 [1] 很需要") == ["2", "1"]

    # 同时在归档 Markdown 中勾选第 2 项
    archive_path = Path(checkup["archive_path"])
    md_text = archive_path.read_text(encoding="utf-8")
    archive_path.write_text(md_text.replace("- [ ] [2]", "- [x] [2]", 1), encoding="utf-8")
    assert scan_checked_archive_options(str(archive_path.parent)) == ["2"]

    # 合并回复（选 1）与归档勾选（2），批准并导出开发任务卡
    out_dir = tmp_path / "exported_cards"
    export_res = apply_checkup_selections_and_export(
        str(tmp_path),
        reply_text="选 1",
        scan_archives=True,
        out_dir=str(out_dir),
    )
    assert export_res["selected_option_ids"] == ["1", "2"]
    assert len(export_res["approved_wishlist_ids"]) == 2
    assert len(export_res["exported_cards"]) == 2
    for card_path in export_res["exported_cards"]:
        assert os.path.isfile(card_path)
        assert "开发任务卡" in Path(card_path).read_text(encoding="utf-8")

    # Wishlist 状态已更新为 approved
    wl = FeatureWishlist(str(tmp_path / "data" / "memory"))
    approved = wl.list_items(status="approved", limit=10)
    assert len(approved) == 2


def test_dream_engine_growth_review_hook_calls_and_isolates_self_checkup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = DreamConsolidationEngine(str(tmp_path))

    # 1. 开关关闭时跳过
    monkeypatch.setenv("DFY_GROWTH_REVIEW_HOOK", "0")
    skipped = engine._run_growth_review_safe(["嗯", "好吧"], date_str="2026-12-24", now_ts=1_766_550_000.0)
    assert skipped == {}

    # 2. 开关开启时触发自我体检并写入归档
    monkeypatch.setenv("DFY_GROWTH_REVIEW_HOOK", "1")
    res = engine._run_growth_review_safe(
        [{"text": "嗯"}, {"text": "好吧"}],
        date_str="2026-12-24",
        now_ts=1_766_550_000.0,
    )
    assert res.get("self_checkup_suggestions", 0) >= 1
    assert (tmp_path / "data" / "memory" / "growth_journal" / "checkup_2026-12-24.md").is_file()

    # 3. 自我体检抛异常时被隔离，不阻断主整合返回
    import petcore.memory.self_checkup as sc_mod

    def _boom(*args: object, **kwargs: object) -> dict[str, object]:
        raise RuntimeError("checkup boom")

    monkeypatch.setattr(sc_mod, "run_self_checkup", _boom)
    isolated = engine._run_growth_review_safe(["普通消息"], date_str="2026-12-25", now_ts=1_766_636_400.0)
    assert "error" not in isolated
    assert isolated.get("self_checkup_suggestions") == 0
