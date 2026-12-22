# -*- coding: utf-8 -*-
"""Tests for petcore.chat.call_memory_recall (Stage 15C)."""
from __future__ import annotations

import json
import os
import time

os.environ["DFY_TEST_MODE"] = "1"

from petcore.chat.call_memory_recall import (
    build_live_recall_hint,
    recall_memories_for_utterance,
)


def _write_memory_json(app_dir, memories):
    mem_dir = app_dir / "data" / "memory"
    mem_dir.mkdir(parents=True, exist_ok=True)
    payload = {"memories": memories, "next_id": len(memories) + 1}
    (mem_dir / "memory.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )


def _write_diary(app_dir, day, content):
    diary_dir = app_dir / "memory" / "diary"
    diary_dir.mkdir(parents=True, exist_ok=True)
    (diary_dir / f"{day}.md").write_text(content, encoding="utf-8")


def _write_digest(app_dir, data):
    mem_dir = app_dir / "data" / "memory"
    mem_dir.mkdir(parents=True, exist_ok=True)
    (mem_dir / "memory_digest.json").write_text(
        json.dumps(data, ensure_ascii=False), encoding="utf-8"
    )


def test_matches_chinese_and_mixed_language_across_sources(tmp_path):
    now_ts = time.mktime((2026, 12, 22, 12, 0, 0, 0, 0, -1))
    _write_memory_json(tmp_path, [
        {
            "id": 1,
            "text": "用户养了一只橘猫叫团子，很爱吃冻干",
            "time": "2026-12-20 10:00:00",
            "last_access": "2026-12-20 10:00:00",
            "source": "manual",
            "pinned": True,
        },
        {
            "id": 2,
            "text": "用户最近在用 PySide6 和 Python 写桌宠项目",
            "time": "2026-12-21 15:00:00",
            "last_access": "2026-12-21 15:00:00",
            "source": "auto",
        },
        {
            "id": 3,
            "text": "旧的已被取代的猫记录",
            "time": "2026-12-10 10:00:00",
            "superseded_by": 1,
        },
    ])
    _write_diary(
        tmp_path,
        "2026-12-21",
        "# 2026-12-21\n\n## 今天的片段\n- 18:30 给团子买了新的猫砂盆和逗猫棒\n",
    )
    _write_digest(tmp_path, {
        "day": {},
        "week": {
            "2026-W51": {
                "text": "周末去郊外露营看星星\n平时喝无糖燕麦拿铁",
                "days": ["2026-12-20"],
            }
        },
        "month": {},
    })

    cat_hits = recall_memories_for_utterance(
        str(tmp_path), "团子今天又想吃冻干了，猫砂盆也要换", now=now_ts
    )
    assert len(cat_hits) >= 2
    sources = {h["source"] for h in cat_hits}
    assert "memory" in sources
    assert "diary" in sources
    assert all("取代" not in h["text"] for h in cat_hits)

    tech_hits = recall_memories_for_utterance(
        str(tmp_path), "PySide6 的 Python 桌宠代码报错了", now=now_ts
    )
    assert tech_hits
    assert tech_hits[0]["source"] == "memory"
    assert "PySide6" in tech_hits[0]["text"]

    coffee_hits = recall_memories_for_utterance(
        str(tmp_path), "下午想喝一杯无糖燕麦拿铁", now=now_ts
    )
    assert coffee_hits
    assert coffee_hits[0]["source"] == "digest"
    assert "燕麦拿铁" in coffee_hits[0]["text"]


def test_ranks_higher_overlap_first_and_deduplicates(tmp_path):
    now_ts = time.mktime((2026, 12, 22, 12, 0, 0, 0, 0, -1))
    _write_memory_json(tmp_path, [
        {
            "id": 1,
            "text": "用户周末打算去成都看大熊猫和吃川菜火锅",
            "time": "2026-12-18 12:00:00",
            "last_access": "2026-12-18 12:00:00",
        },
        {
            "id": 2,
            "text": "用户平时比较喜欢吃川菜火锅",
            "time": "2026-12-18 12:00:00",
            "last_access": "2026-12-18 12:00:00",
        },
        {
            "id": 3,
            "text": "用户买了一台新笔记本电脑",
            "time": "2026-12-22 10:00:00",
            "last_access": "2026-12-22 10:00:00",
            "pinned": True,
        },
    ])
    # Exact/near duplicate in diary should be deduplicated
    _write_diary(
        tmp_path,
        "2026-12-18",
        "# 2026-12-18\n\n## 今天的片段\n- 12:00 用户周末打算去成都看大熊猫和吃川菜火锅\n",
    )

    hits = recall_memories_for_utterance(
        str(tmp_path), "周末去成都看大熊猫吃川菜火锅好开心", now=now_ts
    )
    assert len(hits) == 2
    assert "成都看大熊猫" in hits[0]["text"]
    assert hits[0]["score"] > hits[1]["score"]
    assert all("笔记本电脑" not in h["text"] for h in hits)


def test_returns_empty_for_short_or_irrelevant_utterances(tmp_path):
    _write_memory_json(tmp_path, [
        {"id": 1, "text": "用户喜欢打羽毛球和游泳", "time": "2026-12-21 10:00:00"},
        {"id": 2, "text": "用户住在上海徐汇区", "time": "2026-12-21 10:00:00"},
    ])

    for text in ("", "   ", "嗯", "嗯嗯", "好的", "哈哈哈", "ok", "是的"):
        assert recall_memories_for_utterance(str(tmp_path), text) == []
        assert build_live_recall_hint(str(tmp_path), text) == ""

    assert recall_memories_for_utterance(str(tmp_path), "火星探测器着陆了") == []
    assert build_live_recall_hint(str(tmp_path), "火星探测器着陆了") == ""


def test_respects_limit_and_max_chars(tmp_path):
    _write_memory_json(tmp_path, [
        {"id": 1, "text": "用户非常喜欢在周末听周杰伦的晴天和稻香演唱会现场版", "time": "2026-12-20 10:00:00"},
        {"id": 2, "text": "用户收藏了周杰伦全套黑胶唱片和演唱会纪念册", "time": "2026-12-19 10:00:00"},
        {"id": 3, "text": "用户去年去看了周杰伦上海演唱会内场前排", "time": "2026-12-18 10:00:00"},
        {"id": 4, "text": "用户手机铃声也是周杰伦的演唱会伴奏", "time": "2026-12-17 10:00:00"},
    ])

    hits = recall_memories_for_utterance(
        str(tmp_path), "周杰伦演唱会真的太好听了", limit=2
    )
    assert len(hits) == 2

    hint_full = build_live_recall_hint(
        str(tmp_path), "周杰伦演唱会真的太好听了", limit=3, max_chars=220
    )
    assert hint_full.startswith("[脑海里自然想起的相关往事：")
    assert "\n" not in hint_full
    assert len(hint_full) <= 220

    hint_tight = build_live_recall_hint(
        str(tmp_path), "周杰伦演唱会真的太好听了", limit=3, max_chars=70
    )
    assert hint_tight
    assert len(hint_tight) <= 70


def test_handles_missing_empty_and_corrupt_files(tmp_path):
    missing = tmp_path / "does_not_exist"
    assert recall_memories_for_utterance(str(missing), "去吃火锅") == []
    assert build_live_recall_hint(str(missing), "去吃火锅") == ""

    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    assert recall_memories_for_utterance(str(empty_dir), "去吃火锅") == []

    corrupt_dir = tmp_path / "corrupt"
    mem_dir = corrupt_dir / "data" / "memory"
    mem_dir.mkdir(parents=True)
    (mem_dir / "memory.json").write_text("{not valid json", encoding="utf-8")
    (mem_dir / "memory_digest.json").write_text("[]", encoding="utf-8")
    diary_dir = corrupt_dir / "memory" / "diary"
    diary_dir.mkdir(parents=True)
    (diary_dir / "2026-12-21.md").write_bytes(b"\xff\xfe\x00invalid")

    assert recall_memories_for_utterance(str(corrupt_dir), "去吃火锅") == []
    assert build_live_recall_hint(str(corrupt_dir), "去吃火锅") == ""


def test_speed_under_50ms_on_200_memories(tmp_path):
    memories = [
        {
            "id": i,
            "text": f"第{i}条日常记录：用户参加了活动{i}并学习了主题{i % 17}的笔记",
            "time": "2026-12-15 09:00:00",
            "last_access": "2026-12-15 09:00:00",
        }
        for i in range(1, 200)
    ]
    memories.append({
        "id": 200,
        "text": "用户最喜欢去京都岚山看红叶和坐小火车",
        "time": "2026-12-21 18:00:00",
        "last_access": "2026-12-21 18:00:00",
        "pinned": True,
    })
    _write_memory_json(tmp_path, memories)

    t0 = time.perf_counter()
    hits = recall_memories_for_utterance(
        str(tmp_path), "秋天好想去京都岚山看红叶坐小火车"
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert hits
    assert "京都岚山" in hits[0]["text"]
    assert elapsed_ms < 50.0, f"recall took {elapsed_ms:.2f}ms (>= 50ms)"
