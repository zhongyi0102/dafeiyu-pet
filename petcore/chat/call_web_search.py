# -*- coding: utf-8 -*-
"""call_web_search.py — 语音通话实时联网速查助手（纯 Python，零 Qt 依赖）。

职责：
  1. extract_search_query: 从自然中/英文口语中识别联网搜索意图并提取干净查询词；
  2. parse_ddg_html_results: 纯标准库解析 DuckDuckGo HTML Lite 搜索结果；
  3. quick_web_search_context: 在语音通话链路中执行轻量速查并格式化为短上下文，
     任何超时/网络异常均静默降级为 ""，绝不阻塞语音通话。
"""

from __future__ import annotations

import html as _html
import os
import re
from typing import Callable

import requests

from petcore.timeouts import WEATHER_BLOCKING

DDG_HTML_URL = "https://html.duckduckgo.com/html/"
SEARCH_TIMEOUT = WEATHER_BLOCKING
MAX_FIELD_CHARS = 120
MAX_CONTEXT_CHARS = 450
MAX_QUERY_CHARS = 120

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

# 中文显式搜索触发前缀（如「帮我搜一下 xxx」「查一下 xxx」「搜索一下 xxx」）
_ZH_PREFIX_RE = re.compile(
    r"^\s*"
    r"(?:请|麻烦|能不能|可以|你|你能|请你|帮我|帮忙|替我|给我|去|顺便|赶紧|快)*"
    r"(?:帮我|帮忙|替我|给我|去|上网|联网|在网上|网上)*"
    r"(?:(?:联网|上网|在网上|网上)\s*)?"
    r"(?:搜索一下|搜索下|搜索|搜一搜|搜一下|搜下|查一查|查一下|查下|查查|查询一下|查询|百度一下|百度|谷歌一下|谷歌|google一下)"
    r"\s*(.+)$",
    re.IGNORECASE,
)

# 中文短动词形式（需带「帮我/替我/给我/去/上网/联网」前缀，且排除「查看/查收/检查」等非搜索语义）
_ZH_SHORT_VERB_RE = re.compile(
    r"^\s*"
    r"(?:请|麻烦|能不能|可以|你|你能|请你)*"
    r"(?:帮我|帮忙|替我|给我|去|上网|联网)"
    r"\s*(?:搜|查(?!看|收|找文件|屏幕))"
    r"\s*(.+)$",
)

# 中文倒装形式（如「把 Python 3.13 新特性 搜一下」）
_ZH_BA_RE = re.compile(
    r"^\s*(?:请|麻烦|帮我|帮忙|替我|给我|你)*把\s*(.+?)\s*"
    r"(?:搜索一下|搜索下|搜一搜|搜一下|搜下|查一查|查一下|查下|百度一下|谷歌一下)"
    r"[吧啊呀呢哦哈嘛呗？?！!。.,，\s]*$"
)

# 英文自然语音搜索触发前缀（如 "search for ...", "please google ...", "look up ..."）
_EN_PREFIX_RE = re.compile(
    r"^\s*"
    r"(?:please\s+|can\s+you\s+|could\s+you\s+|would\s+you\s+|help\s+me\s+|go\s+)*"
    r"(?:web\s+search(?:\s+for)?|search(?:\s+the\s+web)?(?:\s+for)?|google(?:\s+for)?|look\s+up)"
    r"(?!\s+(?:for|about)\s*$)"
    r"\s+(.+)$",
    re.IGNORECASE,
)

_LEADING_NOISE_RE = re.compile(
    r"^(?:一下|一搜|一查|下|看看|看|关于|有关|这个|那个|：|:|，|,|\s)+"
)
_TRAILING_NOISE_RE = re.compile(
    r"(?:\s*(?:吧|啊|呀|呢|哦|哈|嘛|呗|好吗|好不好|行吗|可以吗|谢谢|thanks|thank\s+you|please)"
    r"|[？?！!。.,，、；;:：\s])+$",
    re.IGNORECASE,
)

_RESULT_BLOCK_RE = re.compile(
    r'<div\b[^>]*class="[^"]*\bresult\b[^"]*"[^>]*>(.*?)(?=<div\b[^>]*class="[^"]*\bresult\b[^"]*"|\Z)',
    re.IGNORECASE | re.DOTALL,
)
_TITLE_RE = re.compile(
    r'<a\b[^>]*class="[^"]*\bresult__a\b[^"]*"[^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
_SNIPPET_RE = re.compile(
    r'<(?:a|div|span)\b[^>]*class="[^"]*\bresult__snippet\b[^"]*"[^>]*>(.*?)</(?:a|div|span)>',
    re.IGNORECASE | re.DOTALL,
)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def _clip(text: str, limit: int) -> str:
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _clean_html_text(raw: str, limit: int = MAX_FIELD_CHARS) -> str:
    if not raw:
        return ""
    stripped = _TAG_RE.sub("", raw)
    unescaped = _html.unescape(stripped)
    collapsed = _WS_RE.sub(" ", unescaped).strip()
    return _clip(collapsed, limit)


def _clean_query(raw: str) -> str:
    q = _LEADING_NOISE_RE.sub("", raw.strip())
    q = _TRAILING_NOISE_RE.sub("", q).strip()
    q = _WS_RE.sub(" ", q).strip(" \t\r\n\"'“”‘’「」")
    if len(q) < 2:
        return ""
    return _clip(q, MAX_QUERY_CHARS)


def extract_search_query(text: str) -> str:
    """从自然语音文本中提取联网查询词；无明确搜索意图时返回空字符串。"""
    if not isinstance(text, str):
        return ""
    cleaned = _WS_RE.sub(" ", text).strip()
    if not cleaned:
        return ""

    for pattern in (_ZH_PREFIX_RE, _ZH_SHORT_VERB_RE, _ZH_BA_RE, _EN_PREFIX_RE):
        match = pattern.match(cleaned)
        if match:
            return _clean_query(match.group(1))
    return ""


def parse_ddg_html_results(html: str, max_items: int = 3) -> list[dict]:
    """纯标准库解析 DuckDuckGo HTML Lite 结果，返回 [{"title": ..., "snippet": ...}]。"""
    if not isinstance(html, str) or not html or max_items <= 0:
        return []

    results: list[dict] = []
    blocks = list(_RESULT_BLOCK_RE.finditer(html))
    if blocks:
        for block_match in blocks:
            full_open = block_match.group(0)
            if "result--ad" in full_open[:160]:
                continue
            body = block_match.group(1)
            t_match = _TITLE_RE.search(body)
            if not t_match:
                continue
            title = _clean_html_text(t_match.group(1), MAX_FIELD_CHARS)
            if not title:
                continue
            s_match = _SNIPPET_RE.search(body)
            snippet = _clean_html_text(s_match.group(1), MAX_FIELD_CHARS) if s_match else ""
            results.append({"title": title, "snippet": snippet})
            if len(results) >= max_items:
                break
        return results

    titles = _TITLE_RE.findall(html)
    snippets = _SNIPPET_RE.findall(html)
    for idx, raw_title in enumerate(titles):
        title = _clean_html_text(raw_title, MAX_FIELD_CHARS)
        if not title:
            continue
        raw_snippet = snippets[idx] if idx < len(snippets) else ""
        snippet = _clean_html_text(raw_snippet, MAX_FIELD_CHARS)
        results.append({"title": title, "snippet": snippet})
        if len(results) >= max_items:
            break
    return results


def _format_results(query: str, items: list[dict]) -> str:
    lines = [f"[实时联网速查：「{query}」]"]
    for idx, item in enumerate(items, start=1):
        title = str(item.get("title") or "").strip()
        snippet = str(item.get("snippet") or "").strip()
        if not title and not snippet:
            continue
        if title and snippet:
            lines.append(f"{idx}. {title}：{snippet}")
        else:
            lines.append(f"{idx}. {title or snippet}")
    if len(lines) == 1:
        return ""
    return _clip("\n".join(lines), MAX_CONTEXT_CHARS)


def quick_web_search_context(
    text: str,
    *,
    max_items: int = 3,
    http_get: Callable | None = None,
) -> str:
    """识别语音中的搜索请求并执行速查，返回简洁上下文块；失败或无意图返回 ""。"""
    query = extract_search_query(text)
    if not query or max_items <= 0:
        return ""
    if http_get is None and os.environ.get("DFY_TEST_MODE") == "1":
        return ""

    getter = http_get if http_get is not None else requests.get
    try:
        resp = getter(
            DDG_HTML_URL,
            params={"q": query},
            headers={"User-Agent": _USER_AGENT},
            timeout=SEARCH_TIMEOUT,
        )
        status = getattr(resp, "status_code", 200)
        if status != 200:
            return ""
        body = resp.text if hasattr(resp, "text") else (resp if isinstance(resp, str) else "")
        items = parse_ddg_html_results(body, max_items=max_items)
    except Exception:
        return ""

    if not items:
        return ""
    return _format_results(query, items)
