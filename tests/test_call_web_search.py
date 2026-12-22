# -*- coding: utf-8 -*-
"""test_call_web_search.py — 语音通话实时联网速查助手单元测试。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from petcore.chat.call_web_search import (
    DDG_HTML_URL,
    MAX_CONTEXT_CHARS,
    MAX_FIELD_CHARS,
    SEARCH_TIMEOUT,
    extract_search_query,
    parse_ddg_html_results,
    quick_web_search_context,
)
from petcore.timeouts import WEATHER_BLOCKING


# ---- 1. extract_search_query 正例与反例 ----


@pytest.mark.parametrize(
    ("utterance", "expected"),
    [
        ("帮我搜一下 Python 3.13 新特性", "Python 3.13 新特性"),
        ("查一下今天金价", "今天金价"),
        ("搜一下 fastapi 报错 422", "fastapi 报错 422"),
        ("搜索一下重庆周末活动", "重庆周末活动"),
        ("请帮我查一查明天重庆天气吧！", "明天重庆天气"),
        ("上网查一下 PySide6 QAudioSink 用法呢", "PySide6 QAudioSink 用法"),
        ("帮我查今天金价是多少呀", "今天金价是多少"),
        ("把 Rust borrow checker 规则搜一下", "Rust borrow checker 规则"),
        ("search for Python 3.13 features", "Python 3.13 features"),
        ("Please google FastAPI 422 error?", "FastAPI 422 error"),
        ("Can you look up gold price today please", "gold price today"),
    ],
)
def test_extract_search_query_positive(utterance, expected):
    assert extract_search_query(utterance) == expected


@pytest.mark.parametrize(
    "utterance",
    [
        "今天天气怎么样",
        "晚上吃什么好呢",
        "帮我设一个明天八点的提醒",
        "我在检查这段代码哪里报错",
        "帮我查看一下屏幕上的报错",
        "帮我查收一下刚才的邮件",
        "刚才那个图表再讲一下",
        "查一下",
        "搜一下吧",
        "search for ",
        "How are you doing today?",
        "",
        "   ",
        None,
    ],
)
def test_extract_search_query_negative(utterance):
    assert extract_search_query(utterance) == ""


# ---- 2. parse_ddg_html_results 解析、去标签、实体反转义与截断 ----


SAMPLE_DDG_HTML = """
<div class="results">
  <div class="result results_links results_links_deep result--ad">
    <a class="result__a" href="https://duckduckgo.com/y.js">Sponsored Ad</a>
    <a class="result__snippet" href="#">Buy now</a>
  </div>
  <div class="result results_links results_links_deep web-result">
    <h2 class="result__title">
      <a rel="nofollow" class="result__a" href="https://docs.python.org/3.13/">
        What&#x27;s New In <b>Python 3.13</b> &amp; More
      </a>
    </h2>
    <a class="result__snippet" href="https://docs.python.org/3.13/">
      Free-threaded <b>CPython</b>, experimental JIT &amp; improved REPL.
    </a>
  </div>
  <div class="result results_links results_links_deep web-result">
    <h2 class="result__title">
      <a class="result__a" href="https://example.com/2">Second Result</a>
    </h2>
    <div class="result__snippet">Snippet with   extra\n\tspaces &lt;ok&gt;.</div>
  </div>
  <div class="result results_links results_links_deep web-result">
    <h2 class="result__title">
      <a class="result__a" href="https://example.com/3">Third Result</a>
    </h2>
    <a class="result__snippet" href="https://example.com/3">Third snippet</a>
  </div>
  <div class="result results_links results_links_deep web-result">
    <h2 class="result__title">
      <a class="result__a" href="https://example.com/4">Fourth Result</a>
    </h2>
    <a class="result__snippet" href="https://example.com/4">Fourth snippet</a>
  </div>
</div>
"""


def test_parse_ddg_html_results_standard_blocks():
    items = parse_ddg_html_results(SAMPLE_DDG_HTML, max_items=3)
    assert len(items) == 3
    assert items[0] == {
        "title": "What's New In Python 3.13 & More",
        "snippet": "Free-threaded CPython, experimental JIT & improved REPL.",
    }
    assert items[1] == {
        "title": "Second Result",
        "snippet": "Snippet with extra spaces <ok>.",
    }
    assert items[2]["title"] == "Third Result"


def test_parse_ddg_html_results_fallback_and_field_cap():
    long_title = "T" * 200
    long_snippet = "S" * 220
    minimal_html = (
        f'<a class="result__a">{long_title}</a>'
        f'<a class="result__snippet">{long_snippet}</a>'
    )
    items = parse_ddg_html_results(minimal_html, max_items=2)
    assert len(items) == 1
    assert len(items[0]["title"]) <= MAX_FIELD_CHARS
    assert len(items[0]["snippet"]) <= MAX_FIELD_CHARS
    assert items[0]["title"].endswith("…")
    assert items[0]["snippet"].endswith("…")


def test_parse_ddg_html_results_empty_and_invalid():
    assert parse_ddg_html_results("", max_items=3) == []
    assert parse_ddg_html_results(SAMPLE_DDG_HTML, max_items=0) == []
    assert parse_ddg_html_results("<html><body>No results</body></html>") == []


# ---- 3. quick_web_search_context 完整流程、安全隔离、降级与截断 ----


def test_quick_web_search_context_with_mock_http_get():
    calls = []

    def fake_get(url, *, params=None, headers=None, timeout=None):
        calls.append((url, params, headers, timeout))
        return SimpleNamespace(status_code=200, text=SAMPLE_DDG_HTML)

    ctx = quick_web_search_context("帮我搜一下 Python 3.13 新特性", http_get=fake_get)
    assert len(calls) == 1
    url, params, headers, timeout = calls[0]
    assert url == DDG_HTML_URL
    assert params == {"q": "Python 3.13 新特性"}
    assert "User-Agent" in headers
    assert timeout == SEARCH_TIMEOUT == WEATHER_BLOCKING
    assert ctx.startswith("[实时联网速查：「Python 3.13 新特性」]\n")
    assert "1. What's New In Python 3.13 & More：Free-threaded CPython" in ctx
    assert "2. Second Result：Snippet with extra spaces <ok>." in ctx
    assert len(ctx) <= MAX_CONTEXT_CHARS


def test_quick_web_search_context_respects_dfy_test_mode(monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    called = False

    def boom(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("real requests.get must not be called in DFY_TEST_MODE=1")

    monkeypatch.setattr("petcore.chat.call_web_search.requests.get", boom)
    assert quick_web_search_context("查一下今天金价") == ""
    assert called is False


def test_quick_web_search_context_non_search_intent_skips_http():
    called = False

    def fake_get(*args, **kwargs):
        nonlocal called
        called = True
        return SimpleNamespace(status_code=200, text=SAMPLE_DDG_HTML)

    assert quick_web_search_context("晚上吃什么好呢", http_get=fake_get) == ""
    assert called is False


def test_quick_web_search_context_error_and_bad_status_fallback():
    def raise_timeout(*args, **kwargs):
        raise TimeoutError("network timeout")

    def bad_status(*args, **kwargs):
        return SimpleNamespace(status_code=503, text=SAMPLE_DDG_HTML)

    assert quick_web_search_context("查一下今天金价", http_get=raise_timeout) == ""
    assert quick_web_search_context("查一下今天金价", http_get=bad_status) == ""


def test_quick_web_search_context_caps_total_length():
    blocks = []
    for i in range(5):
        blocks.append(
            f'<div class="result">'
            f'<a class="result__a">标题{i} {"甲" * 110}</a>'
            f'<a class="result__snippet">摘要{i} {"乙" * 110}</a>'
            f"</div>"
        )
    huge_html = "".join(blocks)

    def fake_get(*args, **kwargs):
        return SimpleNamespace(status_code=200, text=huge_html)

    ctx = quick_web_search_context("搜一下 fastapi 报错 422", max_items=5, http_get=fake_get)
    assert ctx.startswith("[实时联网速查：「fastapi 报错 422」]\n")
    assert len(ctx) <= MAX_CONTEXT_CHARS
    assert ctx.endswith("…")
