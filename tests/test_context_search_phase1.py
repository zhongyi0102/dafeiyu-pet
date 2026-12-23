# -*- coding: utf-8 -*-
"""test_context_search_phase1.py — Phase 1 本地 FTS5 古文/知识库 + Agentic CRAG 隔离单测。"""
from __future__ import annotations

import os
import time

from petcore.dialogue.circuit_breaker import CircuitBreaker
from petcore.dialogue.rag_classics_fts import (
    CLASSIC_SEED_DOCS,
    search_knowledge_base,
    sync_knowledge_dir,
    verify_classic_quote,
)
from petcore.dialogue.rag_crag_router import (
    fetch_page_markdown,
    rewrite_search_queries,
    run_crag_search,
    score_retrieval_confidence,
)
from petcore.dialogue.runner import build_unified_agent
from petcore.dialogue.schema_sort import prefix_fingerprint
from petcore.dialogue.tools_registry import TOOL_NAMES, get_sorted_tool_schemas


class _Resp:
    def __init__(self, text: str = "", status: int = 200):
        self.text = text
        self.content = text.encode("utf-8")
        self.encoding = "utf-8"
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def test_classics_seed_count_and_exact_quote_verification(tmp_path):
    assert len(CLASSIC_SEED_DOCS) >= 40
    db = str(tmp_path / "kb.sqlite3")

    res = verify_classic_quote("天生我材必有用，千金散尽还复来是谁写的？", db_path=db)
    assert res["verified"] is True
    assert res["exact_match"] is True
    assert res["matches"][0]["title"] == "将进酒"
    assert res["matches"][0]["author"] == "李白"
    assert res["matches"][0]["dynasty"] == "唐"

    res2 = verify_classic_quote("落霞与孤鹜齐飞，秋水共长天一色", db_path=db)
    assert res2["verified"] is True
    assert res2["matches"][0]["author"] == "王勃"
    assert "滕王阁序" in res2["matches"][0]["title"]


def test_fake_quote_rejected_strictly(tmp_path):
    db = str(tmp_path / "kb.sqlite3")
    res = verify_classic_quote("大肥鱼跃龙门上九霄，星河倒挂满天烧", db_path=db)
    assert res["verified"] is False
    assert res["exact_match"] is False
    assert res["matches"] == []
    assert "勿编造" in res["hint"] or "未在" in res["hint"]


def test_user_markdown_kb_incremental_sync_and_search(tmp_path):
    db = str(tmp_path / "kb.sqlite3")
    kb_dir = tmp_path / "user_notes"
    kb_dir.mkdir()
    doc = kb_dir / "chongqing_food.md"
    doc.write_text("# 重庆美食指南\n洪崖洞附近的九宫格老火锅非常地道，微辣也很香。\n", encoding="utf-8")

    sync1 = sync_knowledge_dir(str(kb_dir), db_path=db)
    assert sync1["status"] == "ok"
    assert sync1["scanned"] == 1
    assert sync1["updated"] == 1
    assert sync1["chunks"] >= 1

    # 未修改文件再次同步应跳过
    sync2 = sync_knowledge_dir(str(kb_dir), db_path=db)
    assert sync2["updated"] == 0

    hit = search_knowledge_base("九宫格老火锅", db_path=db)
    assert hit["status"] == "ok"
    assert hit["matches"]
    assert hit["matches"][0]["kind"] == "user_kb"
    assert "chongqing_food" in hit["matches"][0]["title"]

    # 更新 mtime 后增量重索引
    time.sleep(0.02)
    doc.write_text("# 重庆美食指南\n解放碑酸辣粉和冰汤圆绝配。\n", encoding="utf-8")
    os.utime(doc, (time.time() + 2, time.time() + 2))
    sync3 = sync_knowledge_dir(str(kb_dir), db_path=db)
    assert sync3["updated"] == 1
    hit2 = search_knowledge_base("酸辣粉和冰汤圆", db_path=db)
    assert hit2["matches"]
    assert "酸辣粉" in hit2["matches"][0]["excerpt"]

    # 删除文件后同步清理
    doc.unlink()
    sync4 = sync_knowledge_dir(str(kb_dir), db_path=db)
    assert sync4["removed"] == 1


def test_crag_high_confidence_stays_local_without_web_call(tmp_path):
    db = str(tmp_path / "kb.sqlite3")
    web_called = [0]

    def fake_search(q):
        web_called[0] += 1
        return {"status": "ok", "results": []}

    res = run_crag_search(
        "明月几时有把酒问青天",
        db_path=db,
        search_fetcher=fake_search,
    )
    assert res["status"] == "ok"
    assert res["source"] == "local_fts5"
    assert res["confidence"]["level"] == "high"
    assert web_called[0] == 0
    assert "水调歌头" in res["summary"]


def test_crag_low_confidence_rewrites_query_and_fetches_jina_with_fallback(tmp_path):
    db = str(tmp_path / "kb.sqlite3")
    rewritten = rewrite_search_queries("请问帮我查一下 Python 3.13 自由线程特性怎么样啊？")
    assert rewritten
    assert not rewritten[0].startswith("请问")
    assert "Python 3.13" in rewritten[0]

    conf = score_retrieval_confidence("今天重庆最新热搜新闻", [{"score": 0.95, "exact_match": True}])
    assert conf["level"] == "low"

    seen_queries = []

    def fake_search(q):
        seen_queries.append(q)
        return {
            "status": "ok",
            "source": "bing_rss",
            "results": [
                {
                    "title": "Python 3.13 Free-Threaded",
                    "snippet": "Experimental GIL-free build.",
                    "url": "https://example.com/py313",
                }
            ],
        }

    # 1) Jina Reader 正常路径
    br = CircuitBreaker(failure_threshold=2, cooldown_sec=60.0)
    calls = []

    def fake_get_jina(url, timeout=None, headers=None):
        calls.append(url)
        assert url.startswith("https://r.jina.ai/")
        return _Resp("# Python 3.13\nPEP 703 introduces free-threaded mode without GIL.")

    res = run_crag_search(
        "帮我查一下 Python 3.13 PEP 703 是什么呀？",
        db_path=db,
        search_fetcher=fake_search,
        page_fetcher=lambda u: fetch_page_markdown(u, breaker=br, http_get=fake_get_jina),
    )
    assert res["status"] == "ok"
    assert res["source"] == "crag_web"
    assert seen_queries
    assert res["page_excerpt"]["source"] == "jina_reader"
    assert "PEP 703" in res["summary"]
    assert len(res["summary"]) <= 1500

    # 2) Jina 连续失败触发熔断并降级 HTML 正文清洗
    br2 = CircuitBreaker(failure_threshold=1, cooldown_sec=60.0)

    def fake_get_fallback(url, timeout=None, headers=None):
        if url.startswith("https://r.jina.ai/"):
            raise TimeoutError("jina timeout")
        return _Resp("<html><script>evil()</script><body><h1>标题</h1><p>干净正文内容</p></body></html>")

    page = fetch_page_markdown("https://example.com/doc", breaker=br2, http_get=fake_get_fallback)
    assert page["status"] == "ok"
    assert page["source"] == "html_fallback"
    assert "干净正文内容" in page["content"]
    assert "evil()" not in page["content"]
    assert br2.is_open("jina_reader") is True

    # 3) 双源均失败 -> 熔断降级返回 network_unavailable
    br3 = CircuitBreaker(failure_threshold=1, cooldown_sec=60.0)

    def always_fail(url, timeout=None, headers=None):
        raise ConnectionError("offline")

    fail_page = fetch_page_markdown("https://example.com/down", breaker=br3, http_get=always_fail)
    assert fail_page["status"] == "network_unavailable"


def test_tools_registry_includes_new_rag_tools_in_stable_sorted_order():
    for name in ("verify_classic_quote", "search_knowledge_base", "deep_web_search"):
        assert name in TOOL_NAMES
    assert list(TOOL_NAMES) == sorted(TOOL_NAMES)

    schemas = get_sorted_tool_schemas()
    assert [s["name"] for s in schemas] == list(TOOL_NAMES)
    fp1 = prefix_fingerprint("STATIC_SYS", schemas)
    fp2 = prefix_fingerprint("STATIC_SYS", list(reversed(schemas)))
    assert fp1 == fp2

    from pydantic_ai.models.function import FunctionModel
    from pydantic_ai.messages import ModelResponse, TextPart

    m = FunctionModel(lambda msgs, info: ModelResponse(parts=[TextPart(content="ok")]))
    ag = build_unified_agent(m, "STATIC_SYS")
    assert list(ag._function_toolset.tools.keys()) == list(TOOL_NAMES)
