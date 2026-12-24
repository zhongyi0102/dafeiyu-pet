# -*- coding: utf-8 -*-
"""petcore/memory/feature_wishlist.py 单元测试（tmp_path 完全隔离）。"""
from __future__ import annotations

import json
import os

import pytest

from petcore.memory.feature_wishlist import FeatureWishlist, analyze_daily_signals


def test_add_new_item_defaults(tmp_path):
    wl = FeatureWishlist(str(tmp_path))
    item = wl.add_or_bump(
        "支持番茄钟计时",
        "用户需要专注计时提醒",
        category="capability",
        evidence="聊天提及番茄钟",
        now=1000.0,
    )
    assert item["id"].startswith("wish_")
    assert item["title"] == "支持番茄钟计时"
    assert item["status"] == "proposed"
    assert item["votes"] == 1
    assert item["priority"] == "P2"
    assert item["evidence"] == ["聊天提及番茄钟"]
    assert item["first_seen"] == 1000.0
    assert item["last_seen"] == 1000.0
    assert os.path.exists(os.path.join(str(tmp_path), "feature_wishlist.json"))


def test_dedup_bump_priority_p1_and_evidence_cap(tmp_path):
    wl = FeatureWishlist(str(tmp_path))
    first = wl.add_or_bump("支持 番茄钟！", "专注提醒", evidence="证据1", now=100.0)
    second = wl.add_or_bump("支持番茄钟", "专注提醒", evidence="证据2", now=200.0)
    third = wl.add_or_bump("支持-番茄钟", "专注提醒", evidence="证据3", now=300.0)
    fourth = wl.add_or_bump("支持番茄钟。", "专注提醒", evidence="证据4", now=400.0)

    assert first["id"] == second["id"] == third["id"] == fourth["id"]
    assert second["votes"] == 2 and second["priority"] == "P2"
    assert third["votes"] == 3 and third["priority"] == "P1"
    assert fourth["votes"] == 4 and fourth["priority"] == "P1"
    assert fourth["first_seen"] == 100.0
    assert fourth["last_seen"] == 400.0
    assert fourth["evidence"] == ["证据2", "证据3", "证据4"]


def test_set_status_and_list_sorting(tmp_path):
    wl = FeatureWishlist(str(tmp_path))
    a = wl.add_or_bump("愿望A", "原因A", now=10.0)
    b = wl.add_or_bump("愿望B", "原因B", now=20.0)
    wl.add_or_bump("愿望B", "原因B", now=21.0)
    wl.add_or_bump("愿望B", "原因B", now=22.0)  # votes=3 -> P1
    c = wl.add_or_bump("愿望C", "原因C", now=30.0)
    wl.add_or_bump("愿望C", "原因C", now=31.0)  # votes=2 -> P2

    items = wl.list_items(status="proposed", limit=10)
    assert [it["id"] for it in items] == [b["id"], c["id"], a["id"]]

    assert wl.set_status(a["id"], "approved") is True
    assert wl.set_status(c["id"], "dismissed") is True
    assert wl.set_status(b["id"], "implemented") is True
    assert wl.set_status(a["id"], "unknown_status") is False
    assert wl.set_status("wish_not_exist", "approved") is False

    assert wl.list_items(status="proposed") == []
    assert [it["id"] for it in wl.list_items(status="approved")] == [a["id"]]
    assert [it["id"] for it in wl.list_items(status="dismissed")] == [c["id"]]
    assert [it["id"] for it in wl.list_items(status="implemented")] == [b["id"]]
    assert len(wl.list_items(status=None, limit=10)) == 3


def test_privacy_redaction_on_wishlist_and_disk(tmp_path):
    wl = FeatureWishlist(str(tmp_path))
    item = wl.add_or_bump(
        "排查 sk-proj-SecretKey123456789 鉴权",
        "联系 13812345678 或 user.name@example.com 反馈",
        evidence="日志含 sk-abcdef12345678 和 test_01@corp.cn 与 13900001111",
        now=500.0,
    )
    raw_disk = open(wl.file_path, "r", encoding="utf-8").read()
    for secret in (
        "sk-proj-SecretKey123456789",
        "sk-abcdef12345678",
        "13812345678",
        "13900001111",
        "user.name@example.com",
        "test_01@corp.cn",
    ):
        assert secret not in item["title"]
        assert secret not in item["reason"]
        assert secret not in " ".join(item["evidence"])
        assert secret not in raw_disk
    assert "***" in item["title"]
    assert "***" in item["reason"]


def test_persistence_reload_and_corrupted_file_recovery(tmp_path):
    wl1 = FeatureWishlist(str(tmp_path))
    created = wl1.add_or_bump("离线语音缓存", "减少重复合成", evidence="语音延迟", now=123.0)
    wl1.set_status(created["id"], "approved")

    wl2 = FeatureWishlist(str(tmp_path))
    loaded = wl2.list_items(status="approved")
    assert len(loaded) == 1
    assert loaded[0]["id"] == created["id"]
    assert loaded[0]["title"] == "离线语音缓存"

    with open(wl1.file_path, "w", encoding="utf-8") as fh:
        fh.write("{corrupted json")
    wl3 = FeatureWishlist(str(tmp_path))
    assert wl3.list_items(status=None) == []


def test_empty_title_rejected(tmp_path):
    wl = FeatureWishlist(str(tmp_path))
    with pytest.raises(ValueError):
        wl.add_or_bump("   ", "空标题测试")


def test_analyze_daily_signals_failures_stability_proposal():
    result = analyze_daily_signals(
        failures=[
            {"module": "tts_engine", "error": "连接失败 sk-secret987654321"},
            {"engine": "TTS_Engine", "message": "服务无响应 13800138000"},
            {"module": "ocr_worker", "error": "偶发一次"},
        ],
        ignored_topics=[],
        chat_requests=[],
        now=2000.0,
    )
    assert result["analyzed_at"] == 2000.0
    assert result["habit_candidates"] == []
    proposals = result["wishlist_proposals"]
    assert len(proposals) == 1
    assert proposals[0]["category"] == "stability"
    assert proposals[0]["count"] == 2
    assert "tts_engine" in proposals[0]["title"].lower()
    assert "sk-secret987654321" not in proposals[0]["evidence"]
    assert "13800138000" not in proposals[0]["evidence"]


def test_analyze_daily_signals_consecutive_ignored_topics():
    result = analyze_daily_signals(
        failures=[],
        ignored_topics=["喝水提醒", "喝水提醒", "天气播报", "拉伸提醒", "天气播报"],
        chat_requests=[],
        now=2100.0,
    )
    habits = result["habit_candidates"]
    assert len(habits) == 1
    assert habits[0]["topic"] == "喝水提醒"
    assert habits[0]["streak"] == 2
    assert habits[0]["confident"] is False
    assert habits[0]["needs_confirmation"] is True


def test_analyze_daily_signals_repeated_chat_requests_and_no_side_effects():
    failures_in = [{"module": "vision", "error": "err1"}]
    ignored_in = ["午休提醒"]
    chats_in = [
        "要是你能自动整理桌面截图就好了",
        "能不能加个自动整理桌面截图呀",
        "怎么没有导出周报功能呢",
    ]
    snapshot = json.dumps([failures_in, ignored_in, chats_in], ensure_ascii=False)

    result = analyze_daily_signals(
        failures=failures_in,
        ignored_topics=ignored_in,
        chat_requests=chats_in,
        now=2200.0,
    )
    assert json.dumps([failures_in, ignored_in, chats_in], ensure_ascii=False) == snapshot
    proposals = result["wishlist_proposals"]
    assert len(proposals) == 1
    assert proposals[0]["category"] == "capability"
    assert proposals[0]["count"] == 2
    assert "自动整理桌面截图" in proposals[0]["title"]


def test_analyze_daily_signals_dedup_leading_verb_variants():
    result = analyze_daily_signals(
        failures=[],
        ignored_topics=[],
        chat_requests=["要是你能加个番茄钟就好了", "能不能加个番茄钟"],
        now=2300.0,
    )
    proposals = result["wishlist_proposals"]
    assert len(proposals) == 1
    assert proposals[0]["count"] == 2
    assert proposals[0]["title"] == "支持番茄钟"
