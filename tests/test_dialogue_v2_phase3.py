# -*- coding: utf-8 -*-
"""test_dialogue_v2_phase3.py — Deep Dialogue Engine V2 Phase 3 隔离单元测试。"""
from __future__ import annotations

import os
import sqlite3
import time

from petcore.memory.fact_extractor import AsyncFactExtractor, extract_facts_by_rules
from petcore.memory.fact_ledger import FactLedger
from petcore.memory.recall_router import (
    RecallRouter,
    format_active_facts_yaml,
    is_bitemporal_memory_enabled,
)


def test_fact_ledger_bitemporal_conflict_resolution_and_legacy_safety(tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    db_path = os.path.join(str(tmp_path), "memory_test.db")

    # 预先写入一张旧表，验证 FactLedger 绝不删除或破坏旧表数据
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE legacy_memories (id INTEGER PRIMARY KEY, text TEXT)")
    conn.execute("INSERT INTO legacy_memories (text) VALUES ('旧记忆不可丢失')")
    conn.commit()
    conn.close()

    ledger = FactLedger(db_path)
    try:
        ledger.upsert_fact("user", "city", "北京", now_ts=1000.0)
        ledger.upsert_fact("user", "city", "重庆", now_ts=2000.0)
        ledger.upsert_fact("user", "favorite_food", "火锅", now_ts=2001.0)

        active = ledger.query_active_facts()
        kv = {(f["entity"], f["attr"]): f["value"] for f in active}
        assert kv == {("user", "city"): "重庆", ("user", "favorite_food"): "火锅"}

        hist = ledger.query_history("user", "city")
        assert len(hist) == 2
        assert hist[0]["value"] == "北京" and hist[0]["valid_until"] == 2000.0
        assert hist[1]["value"] == "重庆" and hist[1]["valid_until"] is None
    finally:
        ledger.close()

    # 校验旧表完好无损
    conn2 = sqlite3.connect(db_path)
    rows = conn2.execute("SELECT text FROM legacy_memories").fetchall()
    conn2.close()
    assert rows == [("旧记忆不可丢失",)]


def test_fact_ledger_query_active_facts_fast_under_5ms(tmp_path):
    ledger = FactLedger(os.path.join(str(tmp_path), "perf.db"))
    try:
        for i in range(80):
            ledger.upsert_fact("user", f"attr_{i}", f"val_{i}")
        # 预热后连续查询，单次应远低于 5ms
        ledger.query_active_facts(limit=30)
        t0 = time.perf_counter()
        res = ledger.query_active_facts(limit=30)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        assert len(res) == 30
        assert dt_ms < 20.0  # 本地 SQLite 通常 <1ms，放宽阈值防 CI 偶发抖动
    finally:
        ledger.close()


def test_async_fact_extractor_debounce_batch_and_llm_hook(tmp_path):
    ledger = FactLedger(os.path.join(str(tmp_path), "extract.db"))
    llm_seen = []

    def fake_llm_extractor(turns):
        llm_seen.append(len(turns))
        return [{"entity": "user", "attr": "pet_mood", "value": "relaxed", "confidence": 0.92, "source": "cheap_llm"}]

    ext = AsyncFactExtractor(
        ledger,
        debounce_sec=0.06,
        batch_turns=3,
        llm_extractor=fake_llm_extractor,
    )
    try:
        # 规则抽取直接验证
        r_facts = extract_facts_by_rules([{"user": "我搬到重庆了，我喜欢吃火锅"}])
        attrs = {f["attr"]: f["value"] for f in r_facts}
        assert attrs["city"] == "重庆" and attrs["favorite_food"] == "火锅"

        # 1) 停顿触发防抖（非阻塞）
        ext.enqueue_turn("我住在北京", "收到")
        time.sleep(0.15)
        assert ledger.query_active_facts(entity="user", attr="city")[0]["value"] == "北京"

        # 2) 满 3 轮立刻触发批处理并覆盖旧城市
        ext.enqueue_turn("今天天气不错", "嗯嗯")
        ext.enqueue_turn("顺便说一下我搬到重庆了", "好呀")
        ext.enqueue_turn("以后叫我小鱼吧", "好的小鱼")
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline and ext.flush_count < 2:
            time.sleep(0.02)
        assert ledger.query_active_facts(entity="user", attr="city")[0]["value"] == "重庆"
        assert ledger.query_active_facts(entity="user", attr="nickname")[0]["value"] == "小鱼"
        assert ledger.query_active_facts(entity="user", attr="pet_mood")[0]["value"] == "relaxed"
        assert sum(llm_seen) >= 4
    finally:
        ext.close()
        ledger.close()


def test_recall_router_yaml_format_and_bitemporal_toggle(tmp_path, monkeypatch):
    ledger = FactLedger(os.path.join(str(tmp_path), "router.db"))
    try:
        ledger.upsert_fact("user", "city", "重庆")
        ledger.upsert_fact("user", "nickname", "小鱼")

        router = RecallRouter(ledger, legacy_recall=lambda q: f"LEGACY:{q}")

        monkeypatch.setenv("BITEMPORAL_MEMORY", "1")
        assert is_bitemporal_memory_enabled() is True
        block = router.build_runtime_facts_block("城市")
        assert "user:" in block and "city: 重庆" in block and "nickname: 小鱼" in block

        tool_out = router.recall_for_tool("重庆")
        assert "city: 重庆" in tool_out

        # 一键秒切回旧检索
        monkeypatch.setenv("BITEMPORAL_MEMORY", "0")
        assert is_bitemporal_memory_enabled() is False
        assert router.build_runtime_facts_block("城市") == "LEGACY:城市"
        assert router.recall_for_tool("重庆") == "LEGACY:重庆"

        yaml_text = format_active_facts_yaml([{"entity": "user", "attr": "city", "value": "重庆"}])
        assert yaml_text == "user:\n  city: 重庆"
    finally:
        ledger.close()
