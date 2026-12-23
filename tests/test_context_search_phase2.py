# -*- coding: utf-8 -*-
"""test_context_search_phase2.py — Phase 2 话题脉络锚点 + Style Bank + 统一运行时钩子隔离单测。"""
from __future__ import annotations

import json
import time

from petcore.dialogue.context_builder import assemble_messages, build_static_system
from petcore.dialogue.runtime_hooks import (
    build_turn_runtime_context,
    flush_runtime_hooks,
    on_turn_completed_async,
    reset_runtime_hooks,
)
from petcore.dialogue.style_bank import (
    STYLE_SEED_SAMPLES,
    export_orpo_jsonl,
    record_preference_pair,
    retrieve_style_examples,
)
from petcore.dialogue.topic_spine import TopicSpineTracker


def test_topic_spine_preserves_topic_and_entities_across_15_turns():
    tracker = TopicSpineTracker()
    sid = "sess-long-15"

    # 第 1 轮确立主话题、核心实体与未完事项
    tracker.update_from_turn(
        sid,
        "我在重庆准备周末去听《稻香》，回头提醒我带相机",
        "好呀，重庆周末挺舒服的，《稻香》现场肯定很棒！",
    )
    followups = [
        "嗯嗯", "真的吗", "继续", "然后呢", "哈哈", "确实", "好的",
        "还有呢", "再说说", "笑死", "对呀", "收到", "行吧", "嗯",
    ]
    for idx, msg in enumerate(followups, 2):
        tracker.update_from_turn(sid, msg, f"第{idx}轮自然回应")

    st = tracker.get_state(sid)
    assert st.turn_count == 15
    assert "重庆" in st.active_topic or "稻香" in st.active_topic
    assert "重庆" in st.recent_entities
    assert "稻香" in st.recent_entities
    assert len(st.recent_entities) <= 6
    assert len(st.open_loops) >= 1 and len(st.open_loops) <= 3

    hint = tracker.format_spine_hint(sid)
    assert "【话题脉络】" in hint
    assert "重庆" in hint
    assert len(hint) <= 160


def test_style_bank_fast_retrieval_and_orpo_jsonl_export(tmp_path):
    assert len(STYLE_SEED_SAMPLES) >= 12
    db = str(tmp_path / "style.sqlite3")

    # 首次建库预热后测稳定检索延迟 <15ms
    warm = retrieve_style_examples("今天重庆天气怎么样", esm_mood="steady", top_k=2, db_path=db)
    assert len(warm["samples"]) == 2

    res = retrieve_style_examples("帮我查一下重庆明天天气", esm_mood="steady", top_k=2, db_path=db)
    assert res["elapsed_ms"] < 15.0
    assert len(res["samples"]) == 2
    assert res["samples"][0]["intent"] == "weather"
    assert "大肥鱼口吻参考" in res["formatted"]

    # 沉淀新的偏好对并一键导出 ORPO/DPO JSONL
    row_id = record_preference_pair(
        user_msg="我刚搬到重庆，有点人生地不熟",
        chosen_reply="别慌，重庆人可热情啦！先去楼下整碗小面暖暖胃，有啥需要随时喊我。",
        rejected_reply="您好！作为人工智能，我理解您刚搬到一个新城市的感受，祝您生活愉快。",
        esm_mood="warm",
        intent="comfort",
        db_path=db,
    )
    assert row_id > 0

    out_jsonl = str(tmp_path / "orpo_dataset.jsonl")
    exp = export_orpo_jsonl(out_jsonl, db_path=db)
    assert exp["status"] == "ok"
    assert exp["count"] >= len(STYLE_SEED_SAMPLES) + 1

    with open(out_jsonl, "r", encoding="utf-8") as f:
        lines = [json.loads(line) for line in f if line.strip()]
    assert any("小面暖暖胃" in row["chosen"] and "作为人工智能" in row["rejected"] for row in lines)
    assert all({"prompt", "chosen", "rejected"} <= set(row.keys()) for row in lines)


def test_runtime_hooks_end_to_end_closed_loop_and_stable_prefix(tmp_path, monkeypatch):
    app_dir = str(tmp_path / "app")
    sid = "sess-e2e"
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    monkeypatch.setenv("DFY_APP_DIR", app_dir)
    monkeypatch.setenv("DFY_RUNTIME_HOOKS", "1")
    monkeypatch.setenv("BITEMPORAL_MEMORY", "1")
    reset_runtime_hooks(app_dir)

    try:
        static_sys = build_static_system("你是大肥鱼桌宠，说话自然亲切。")

        # 第 1 轮：用户告知搬到重庆，异步入队抽取并更新 ESM + 话题脉络
        t0 = time.monotonic()
        on_turn_completed_async(
            app_dir,
            sid,
            "我搬到重庆了，回头帮我查查《将进酒》原文",
            "哇搬去重庆啦！火锅管够，等你随时喊我查《将进酒》～",
            user_sentiment=0.7,
        )
        assert (time.monotonic() - t0) < 0.2

        # 等待防抖或主动刷出确认落盘
        flushed = flush_runtime_hooks(app_dir)
        assert flushed >= 1

        # 第 2 轮：汇总 <runtime_context>，验证四维信息全齐且静态 system 字节不变
        ctx1 = build_turn_runtime_context(app_dir, sid, "明天出门需要带伞吗？", mode="text")
        assert "重庆" in ctx1["facts_text"]
        assert "[ESM:" in ctx1["esm_tag"]
        assert "【话题脉络】" in ctx1["topic_spine"]
        assert "大肥鱼口吻参考" in ctx1["style_hint"]
        assert "<runtime_context>" in ctx1["runtime_context"]
        assert "重庆" in ctx1["runtime_context"]

        msgs_turn1 = assemble_messages(
            static_system=static_sys,
            history=[{"role": "user", "content": "我搬到重庆了"}],
            runtime_context=ctx1["runtime_context"],
        )
        ctx2 = build_turn_runtime_context(app_dir, sid, "那帮我查一下将进酒是谁写的", mode="text")
        msgs_turn2 = assemble_messages(
            static_system=static_sys,
            history=[
                {"role": "user", "content": "我搬到重庆了"},
                {"role": "assistant", "content": "哇搬去重庆啦！"},
            ],
            runtime_context=ctx2["runtime_context"],
        )
        # 静态 system 跨轮字节级 100% 一致（Prefix Cache 稳定，绝不混入动态事实/情绪/样本）
        assert msgs_turn1[0]["content"] == msgs_turn2[0]["content"] == static_sys
        for dynamic_token in ("重庆", "[ESM:", "【话题脉络】", "大肥鱼口吻参考"):
            assert dynamic_token not in msgs_turn2[0]["content"]
        assert "重庆" in msgs_turn2[-1]["content"]

        # 环境变量开关可一键关闭
        monkeypatch.setenv("DFY_RUNTIME_HOOKS", "0")
        disabled = build_turn_runtime_context(app_dir, sid, "测试关闭")
        assert disabled["runtime_context"] == ""
    finally:
        reset_runtime_hooks(app_dir)
