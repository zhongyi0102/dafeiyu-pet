# -*- coding: utf-8 -*-
"""Wave 2 成长模块单元测试：碎片想法捕手 + 愿望开发卡 + 月度关系报告。"""
from __future__ import annotations

import json
import os
from datetime import datetime

import pytest

from petcore.memory.dev_card_export import (
    build_monthly_relationship_report,
    export_approved_dev_cards,
    export_wishlist_item_to_card,
)
from petcore.memory.feature_wishlist import FeatureWishlist
from petcore.memory.idea_catcher import IdeaCatcher, detect_idea_capture


def test_detect_idea_capture_buy() -> None:
    res1 = detect_idea_capture("我想买一个静音机械键盘啊")
    assert res1 is not None
    assert res1[0] == "buy"
    assert "静音机械键盘" in res1[1]

    res2 = detect_idea_capture("周末要囤货猫砂和罐头")
    assert res2 == ("buy", "猫砂和罐头")

    res3 = detect_idea_capture("把降噪耳机加购物车吧")
    assert res3 == ("buy", "降噪耳机")


def test_detect_idea_capture_idea() -> None:
    res1 = detect_idea_capture("有个灵感：给桌宠加个番茄钟专注模式")
    assert res1 == ("idea", "给桌宠加个番茄钟专注模式")

    res2 = detect_idea_capture("突然想到可以用快捷键唤醒搜索")
    assert res2 == ("idea", "可以用快捷键唤醒搜索")

    res3 = detect_idea_capture("想到一个点子，自动整理桌面截图")
    assert res3 == ("idea", "自动整理桌面截图")


def test_detect_idea_capture_memo() -> None:
    res1 = detect_idea_capture("记一下明天下午三点开会")
    assert res1 == ("memo", "明天下午三点开会")

    res2 = detect_idea_capture("帮我记个物业报修电话")
    assert res2 == ("memo", "物业报修电话")

    res3 = detect_idea_capture("别忘了周五交水电费哦")
    assert res3 == ("memo", "周五交水电费")


def test_detect_idea_capture_ignores_normal_chat() -> None:
    assert detect_idea_capture("今天天气真不错，阳光很好") is None
    assert detect_idea_capture("") is None
    assert detect_idea_capture("嗯嗯好的") is None


def test_idea_catcher_dedup_and_persistence(tmp_path) -> None:
    catcher = IdeaCatcher(str(tmp_path))
    first = catcher.add_idea("买咖啡豆", category="buy", now=1000.0)
    second = catcher.add_idea("买 咖啡豆！", category="buy", now=1020.0)

    assert first["id"] == second["id"]
    assert second["count"] == 2
    assert second["updated_at"] == 1020.0

    reloaded = IdeaCatcher(str(tmp_path))
    items = reloaded.list_open()
    assert len(items) == 1
    assert items[0]["count"] == 2


def test_idea_catcher_redacts_sensitive_info_before_save(tmp_path) -> None:
    catcher = IdeaCatcher(str(tmp_path))
    item = catcher.add_idea(
        "联系 13812345678 或 alice@example.com，key 是 sk-secret12345678",
        category="memo",
        now=2000.0,
    )
    assert "13812345678" not in item["content"]
    assert "alice@example.com" not in item["content"]
    assert "sk-secret12345678" not in item["content"]
    assert "***" in item["content"]

    raw_disk = (tmp_path / "ideas_inbox.json").read_text(encoding="utf-8")
    assert "13812345678" not in raw_disk
    assert "alice@example.com" not in raw_disk
    assert "sk-secret12345678" not in raw_disk


def test_idea_catcher_mark_done_and_filter(tmp_path) -> None:
    catcher = IdeaCatcher(str(tmp_path))
    a = catcher.add_idea("无线鼠标", category="buy", now=100.0)
    b = catcher.add_idea("做周报模板", category="idea", now=200.0)

    assert len(catcher.list_open(category="buy")) == 1
    assert catcher.list_open(category="idea")[0]["id"] == b["id"]
    assert catcher.mark_done(a["id"]) is True
    assert catcher.mark_done("idea_nonexistent") is False
    assert [it["id"] for it in catcher.list_open()] == [b["id"]]


def test_idea_catcher_evening_digest(tmp_path) -> None:
    catcher = IdeaCatcher(str(tmp_path))
    assert catcher.format_evening_digest() == ""

    catcher.add_idea("猫粮", category="buy", now=100.0)
    catcher.add_idea("猫粮", category="buy", now=110.0)
    catcher.add_idea("快捷键截屏", category="idea", now=120.0)
    catcher.add_idea("取快递", category="memo", now=130.0)

    digest = catcher.format_evening_digest(limit=10)
    assert "【今日碎片清单】" in digest
    assert "想买 / 囤货" in digest
    assert "猫粮（提过 2 次）" in digest
    assert "灵感 / 点子" in digest
    assert "备忘 / 别忘了" in digest


def test_export_wishlist_item_to_card() -> None:
    card = export_wishlist_item_to_card(
        {
            "id": "wish_abc123",
            "title": "番茄钟专注模式",
            "priority": "P1",
            "category": "productivity",
            "status": "approved",
            "votes": 4,
            "reason": "用户连续多天需要定时专注",
            "evidence": ["希望有个番茄钟，联系 13900001111"],
        }
    )
    assert "# 开发任务卡：番茄钟专注模式" in card
    assert "`P1`" in card
    assert "用户连续多天需要定时专注" in card
    assert "13900001111" not in card
    assert "不改 UI" in card
    assert "测试隔离" in card
    assert "前缀缓存稳定" in card
    assert "建议验收标准" in card


def test_export_approved_dev_cards(tmp_path) -> None:
    data_dir = tmp_path / "mem"
    out_dir = tmp_path / "cards"
    assert export_approved_dev_cards(str(data_dir), str(out_dir)) == []

    wl = FeatureWishlist(str(data_dir))
    item1 = wl.add_or_bump("自定义快捷键", "提升操作效率", evidence="想要快捷键")
    item2 = wl.add_or_bump("深色护眼主题", "夜间不刺眼")
    wl.set_status(item1["id"], "approved")

    paths = export_approved_dev_cards(str(data_dir), str(out_dir))
    assert len(paths) == 1
    assert os.path.basename(paths[0]) == f"dev_card_{item1['id']}.md"
    content = open(paths[0], "r", encoding="utf-8").read()
    assert "自定义快捷键" in content
    assert item2["title"] not in content


def test_monthly_relationship_report_empty_and_corrupt(tmp_path) -> None:
    chat_dir = tmp_path / "data" / "chat"
    chat_dir.mkdir(parents=True)
    (chat_dir / "chats.json").write_text("{broken json", encoding="utf-8")

    result = build_monthly_relationship_report(str(tmp_path), month_str="2026-12")
    assert result["month"] == "2026-12"
    assert os.path.exists(result["path"])
    assert result["path"].endswith(os.path.join("growth", "monthly_2026-12.md"))
    stats = result["stats"]
    assert stats["message_count"] == 0
    assert stats["song_request_count"] == 0
    assert stats["active_habits_count"] == 0
    assert stats["wishlist_total"] == 0
    assert stats["ideas_total"] == 0


def test_monthly_relationship_report_full_data(tmp_path) -> None:
    chat_dir = tmp_path / "data" / "chat"
    mem_dir = tmp_path / "data" / "memory"
    chat_dir.mkdir(parents=True)
    mem_dir.mkdir(parents=True)

    dec_ts = datetime(2026, 12, 15, 20, 0, 0).timestamp()
    nov_ts = datetime(2026, 11, 10, 12, 0, 0).timestamp()

    chats_payload = {
        "sessions": [
            {
                "id": "main",
                "title": "日常聊天",
                "updated": "2026-12-15 20:05:00",
                "messages": [
                    {"role": "user", "content": "帮我唱一首晴天，咖啡好喝", "ts": dec_ts},
                    {"role": "assistant", "content": "🎵 晴天翻唱来啦", "ts": dec_ts + 10},
                    {"role": "user", "content": "明天继续喝咖啡写代码", "ts": dec_ts + 20},
                    {"role": "user", "content": "上个月的旧消息", "ts": nov_ts},
                ],
            },
            {
                "id": "growth_journal",
                "title": "大肥鱼成长日志",
                "messages": [
                    {"role": "assistant", "content": "系统日报", "ts": dec_ts},
                ],
            },
        ]
    }
    (chat_dir / "chats.json").write_text(
        json.dumps(chats_payload, ensure_ascii=False), encoding="utf-8"
    )

    habits_payload = {
        "version": 1,
        "habits": [
            {"id": "h1", "rule": "晚上十点后不主动弹窗", "status": "active"},
            {"id": "h2", "rule": "回复尽量简短", "status": "trial"},
            {"id": "h3", "rule": "旧习惯", "status": "expired"},
        ],
    }
    (mem_dir / "habits_ledger.json").write_text(
        json.dumps(habits_payload, ensure_ascii=False), encoding="utf-8"
    )

    wl = FeatureWishlist(str(mem_dir))
    w1 = wl.add_or_bump("离线语音缓存", "断网也能听")
    w2 = wl.add_or_bump("自动番茄钟", "专注提醒")
    wl.set_status(w1["id"], "approved")
    wl.set_status(w2["id"], "implemented")

    catcher = IdeaCatcher(str(mem_dir))
    i1 = catcher.add_idea("买降噪耳塞", category="buy", now=dec_ts)
    catcher.add_idea("做月度回顾", category="idea", now=dec_ts + 1)
    catcher.mark_done(i1["id"])

    result = build_monthly_relationship_report(str(tmp_path), month_str="2026-12")
    stats = result["stats"]
    assert stats["message_count"] == 3
    assert stats["user_message_count"] == 2
    assert stats["assistant_message_count"] == 1
    assert stats["song_request_count"] == 2
    assert stats["active_habits_count"] == 2
    assert stats["wishlist_total"] == 2
    assert stats["wishlist_approved"] == 1
    assert stats["wishlist_implemented"] == 1
    assert stats["ideas_total"] == 2
    assert stats["ideas_open"] == 1
    assert stats["ideas_done"] == 1
    assert "大肥鱼月度关系报告（2026-12）" in result["markdown"]
    assert "晚上十点后不主动弹窗" in result["markdown"]
    assert os.path.exists(result["path"])


def test_idea_catcher_empty_content_raises(tmp_path) -> None:
    catcher = IdeaCatcher(str(tmp_path))
    with pytest.raises(ValueError):
        catcher.add_idea("   ")
