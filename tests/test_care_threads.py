# -*- coding: utf-8 -*-
"""tests/test_care_threads.py — 惦记清单（petcore.memory.care_threads）单元测试。"""

from __future__ import annotations

import os

os.environ["DFY_TEST_MODE"] = "1"

from petcore.memory import care_threads as ct

BASE_TS = 1_770_000_000.0
HOUR = 3600.0


def test_extract_categories_and_schema():
    cases = [
        ("这几天有点感冒发烧", "health"),
        ("明早有个重要面试", "work"),
        ("今晚要赶完方案", "work"),
        ("在等体检结果", "event"),
        ("跟朋友吵架了好难受", "mood"),
    ]
    for text, expected_cat in cases:
        cands = ct.extract_thread_candidates(text, now=BASE_TS)
        assert len(cands) == 1, f"expected 1 candidate for {text!r}, got {cands}"
        c = cands[0]
        assert c["category"] == expected_cat
        assert c["status"] == "open"
        assert c["id"]
        assert 0 < len(c["topic"]) <= 60
        assert c["created_ts"] == BASE_TS
        assert c["due_after_ts"] > BASE_TS
        assert c["expires_ts"] >= BASE_TS + 48 * HOUR
        assert c["asked_ts"] == 0.0


def test_extract_ignores_trivial_small_talk():
    for text in ("", "   ", "今天天气不错", "好的", "嗯嗯收到", "早上好呀", "吃午饭了吗"):
        assert ct.extract_thread_candidates(text, now=BASE_TS) == []


def test_extract_multiple_categories_in_one_utterance():
    cands = ct.extract_thread_candidates("今天有点感冒，而且明早还有个重要面试", now=BASE_TS)
    cats = {c["category"] for c in cands}
    assert cats == {"health", "work"}


def test_record_deduplicates_repeated_mentions(tmp_path):
    first = ct.record_utterance_threads(tmp_path, "这几天有点感冒发烧", now=BASE_TS)
    assert len(first) == 1

    # 相似或同关键词复述不重复入库
    dup1 = ct.record_utterance_threads(tmp_path, "还是有点感冒发烧不太舒服", now=BASE_TS + 1800)
    assert dup1 == []

    # 标记为 asked 后同样不再重复创建
    assert ct.mark_thread_asked(tmp_path, first[0]["id"], now=BASE_TS + 5 * HOUR) is True
    dup2 = ct.record_utterance_threads(tmp_path, "感冒还没好透", now=BASE_TS + 6 * HOUR)
    assert dup2 == []

    stored = ct.load_threads(tmp_path)
    assert len(stored) == 1


def test_record_caps_active_threads_at_12(tmp_path):
    utterances = [
        "今天有点感冒",
        "昨晚失眠了",
        "突然牙疼",
        "下午要面试",
        "明早要开会",
        "周三要答辩",
        "周五有考试",
        "今晚要上线",
        "在等体检结果",
        "下周要出差",
        "周末要搬家",
        "最近在装修",
        "刚去相亲回来",
        "最近好焦虑",
        "和同事吵架了",
    ]
    for i, text in enumerate(utterances):
        ct.record_utterance_threads(tmp_path, text, now=BASE_TS + i * 60)

    active = [t for t in ct.load_threads(tmp_path) if t["status"] in ("open", "asked")]
    assert len(active) <= ct.MAX_ACTIVE_THREADS == 12


def test_due_window_priority_and_auto_expire(tmp_path):
    ct.record_utterance_threads(tmp_path, "最近好焦虑", now=BASE_TS)
    ct.record_utterance_threads(tmp_path, "明早有个重要面试", now=BASE_TS + 10)
    ct.record_utterance_threads(tmp_path, "这几天有点感冒发烧", now=BASE_TS + 20)

    # 刚提到时未到 due_after_ts
    assert ct.pick_due_thread(tmp_path, now=BASE_TS + 1 * HOUR) is None

    # 4h 后 health 与 mood 都到期，但 health 优先级高于 mood
    picked = ct.pick_due_thread(tmp_path, now=BASE_TS + 4.5 * HOUR)
    assert picked is not None
    assert picked["category"] == "health"

    # 标记 asked 后不会再次被选中，轮到 mood（work 8h 才到期）
    assert ct.mark_thread_asked(tmp_path, picked["id"], now=BASE_TS + 4.5 * HOUR) is True
    picked2 = ct.pick_due_thread(tmp_path, now=BASE_TS + 5 * HOUR)
    assert picked2 is not None
    assert picked2["category"] == "mood"

    # 8h 后 work 到期，work 优先级高于 mood
    picked3 = ct.pick_due_thread(tmp_path, now=BASE_TS + 9 * HOUR)
    assert picked3 is not None
    assert picked3["category"] == "work"

    # 超过 72h 后全部自动过期，不再返回
    assert ct.pick_due_thread(tmp_path, now=BASE_TS + 80 * HOUR) is None
    statuses = {t["category"]: t["status"] for t in ct.load_threads(tmp_path)}
    assert statuses["health"] == "asked"
    assert statuses["work"] == "expired"
    assert statuses["mood"] == "expired"


def test_resolve_thread_closes_and_prevents_picking(tmp_path):
    added = ct.record_utterance_threads(tmp_path, "在等体检结果", now=BASE_TS)
    assert len(added) == 1
    tid = added[0]["id"]

    assert ct.resolve_thread(tmp_path, tid) is True
    assert ct.resolve_thread(tmp_path, "nonexistent-id") is False
    assert ct.mark_thread_asked(tmp_path, "nonexistent-id") is False

    assert ct.pick_due_thread(tmp_path, now=BASE_TS + 10 * HOUR) is None
    stored = ct.load_threads(tmp_path)
    assert stored[0]["status"] == "resolved"


def test_build_followup_hint_and_paths(tmp_path):
    assert ct.build_followup_hint(None) == ""
    assert ct.build_followup_hint({}) == ""
    assert ct.build_followup_hint({"topic": "   "}) == ""

    hint = ct.build_followup_hint({"topic": "明早有个重要面试"})
    assert "明早有个重要面试" in hint
    assert hint.startswith("[你一直惦记着Ta之前提到过：「")
    assert "\n" not in hint

    expected = os.path.join(str(tmp_path), "data", "memory", "care_threads.json")
    assert os.path.abspath(ct.threads_path(tmp_path)) == os.path.abspath(expected)


def test_topic_truncated_to_60_chars():
    long_text = "明早有个超级无敌重要而且准备了很久很久很久很久很久很久很久很久很久很久很久很久很久很久很久的面试"
    cands = ct.extract_thread_candidates(long_text, now=BASE_TS)
    assert len(cands) == 1
    assert len(cands[0]["topic"]) <= 60
