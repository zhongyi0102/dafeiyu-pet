# -*- coding: utf-8 -*-
"""rag_crag_router.py — Corrective RAG（CRAG）四步自评估纠错全网深检路由（零 Qt）。

四步链路：
  1. 先查本地 FTS5 知识库/典籍库与可选本地记忆回调；
  2. 轻量确定性置信度打分（high / ambiguous / low）；
  3. 若为 ambiguous / low：自动改写查询词（去口语噪声、拆实体关键词）并触发全网检索；
  4. 对高相关网页 URL 支持 Jina Reader (`https://r.jina.ai/<url>`) 或轻量 HTML 正文清洗，
     带 `timeouts.WEB_READER` 硬超时 + 字节上限 + CircuitBreaker 熔断降级，输出 ≤1500 字干净带出处摘要。
"""
from __future__ import annotations

import html
import re
from typing import Any, Callable, Dict, List, Sequence

import requests

from petcore.dialogue.circuit_breaker import CircuitBreaker, get_default_breaker
from petcore.dialogue.rag_classics_fts import search_knowledge_base
from petcore.dialogue.web_tools import fetch_web_search
from petcore.timeouts import WEB_READER

_REALTIME_HINTS = (
    "今天", "最新", "刚刚", "现在", "今年", "本月", "热搜", "股价", "汇率",
    "发布会", "新闻", "比分", "实时", "2025", "2026", "2027",
)
_NOISE_PREFIX_RE = re.compile(
    r"^(?:请问|麻烦|帮我|给我|能不能|可以帮我|我想知道|想问一下|查一下|搜一下|搜索一下|查查|搜搜|到底)+"
)
_NOISE_TAIL_RE = re.compile(r"(?:怎么样|好不好|是什么情况|怎么回事|啊|呀|呢|吧|吗|哦|嘛|？|\?)+$")
_SCRIPT_STYLE_RE = re.compile(r"(?is)<(script|style|noscript|svg|header|footer|nav)\b[^>]*>.*?</\1>")
_TAG_RE = re.compile(r"(?s)<[^>]+>")
_MULTI_SPACE_RE = re.compile(r"[ \t\r\f\v]+")
_MULTI_NL_RE = re.compile(r"\n{3,}")
_SPLIT_TOKEN_RE = re.compile(r"[\s,，。！？、；：:;/|]+")


def score_retrieval_confidence(
    query: str,
    local_hits: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """对本地检索结果做轻量确定性置信度评估：high / ambiguous / low。"""
    q = (query or "").strip()
    if any(k in q for k in _REALTIME_HINTS):
        return {"level": "low", "score": 0.15, "reason": "realtime_query_requires_web"}
    if not local_hits:
        return {"level": "low", "score": 0.0, "reason": "no_local_hits"}

    top = local_hits[0]
    top_score = float(top.get("score") or 0.0)
    exact = bool(top.get("exact_match", False))
    if exact or top_score >= 0.80:
        return {"level": "high", "score": round(top_score, 3), "reason": "strong_local_match"}
    if top_score >= 0.45:
        return {"level": "ambiguous", "score": round(top_score, 3), "reason": "partial_local_match"}
    return {"level": "low", "score": round(top_score, 3), "reason": "weak_local_match"}


def rewrite_search_queries(query: str) -> List[str]:
    """去口语噪声、拆实体关键词，生成主查询 + 备用查询（最多 2 条）。"""
    raw = (query or "").strip()
    if not raw:
        return []
    cleaned = _NOISE_PREFIX_RE.sub("", raw).strip()
    cleaned = _NOISE_TAIL_RE.sub("", cleaned).strip()
    primary = cleaned or raw

    queries: List[str] = [primary]
    # 拆实体/关键词构造精简备用查询
    parts = [p.strip() for p in _SPLIT_TOKEN_RE.split(primary) if len(p.strip()) >= 2]
    if len(parts) >= 2:
        compact = " ".join(parts[:4])
        if compact != primary and compact not in queries:
            queries.append(compact)
    elif len(primary) > 16:
        short_q = primary[:16].strip()
        if short_q and short_q not in queries:
            queries.append(short_q)
    return queries[:2]


def _clean_html_to_text(raw_html: str) -> str:
    text = _SCRIPT_STYLE_RE.sub(" ", raw_html or "")
    text = re.sub(r"(?i)</?(p|div|br|li|h[1-6]|tr)\b[^>]*>", "\n", text)
    text = _TAG_RE.sub(" ", text)
    text = html.unescape(text)
    lines = [_MULTI_SPACE_RE.sub(" ", ln).strip() for ln in text.splitlines()]
    non_empty = [ln for ln in lines if ln]
    return _MULTI_NL_RE.sub("\n\n", "\n".join(non_empty)).strip()


def _truncate_text(text: str, max_chars: int) -> str:
    s = (text or "").strip()
    if len(s) <= max_chars:
        return s
    return s[: max(1, max_chars - 1)].rstrip() + "…"


def _read_bounded_body(resp: Any, max_bytes: int) -> str:
    """安全截断响应体，防止超大页面占满内存。"""
    content = getattr(resp, "content", None)
    if isinstance(content, (bytes, bytearray)):
        raw = bytes(content[:max_bytes])
        enc = getattr(resp, "encoding", None) or "utf-8"
        try:
            return raw.decode(enc, errors="ignore")
        except LookupError:
            return raw.decode("utf-8", errors="ignore")
    text = str(getattr(resp, "text", "") or "")
    return text[:max_bytes]


def fetch_page_markdown(
    url: str,
    *,
    timeout: float | None = None,
    max_bytes: int = 65536,
    max_chars: int = 1500,
    breaker: CircuitBreaker | None = None,
    http_get: Callable[..., Any] | None = None,
) -> Dict[str, Any]:
    """拉取网页干净正文：优先 Jina Reader，失败/熔断自动降级直连 HTML 清洗。"""
    target = (url or "").strip()
    if not target.startswith(("http://", "https://")):
        return {"status": "invalid_input", "source": "none", "url": target, "content": ""}

    br = breaker or get_default_breaker()
    getter = http_get or requests.get
    t_sec = WEB_READER if timeout is None else float(timeout)
    byte_cap = max(2048, int(max_bytes))
    char_cap = max(200, min(1500, int(max_chars)))

    # 1) 优先 Jina Reader
    if not br.is_open("jina_reader"):
        try:
            jina_url = f"https://r.jina.ai/{target}"
            r = getter(
                jina_url,
                timeout=t_sec,
                headers={"Accept": "text/plain", "User-Agent": "Mozilla/5.0"},
            )
            r.raise_for_status()
            body = _read_bounded_body(r, byte_cap).strip()
            if body:
                br.record_success("jina_reader")
                return {
                    "status": "ok",
                    "source": "jina_reader",
                    "url": target,
                    "content": _truncate_text(body, char_cap),
                }
        except Exception:
            br.record_failure("jina_reader")

    # 2) 降级直连 HTML 正文清洗
    if not br.is_open("html_reader"):
        try:
            r = getter(target, timeout=t_sec, headers={"User-Agent": "Mozilla/5.0"})
            r.raise_for_status()
            raw = _read_bounded_body(r, byte_cap)
            cleaned = _clean_html_to_text(raw)
            if cleaned:
                br.record_success("html_reader")
                return {
                    "status": "ok",
                    "source": "html_fallback",
                    "url": target,
                    "content": _truncate_text(cleaned, char_cap),
                }
        except Exception:
            br.record_failure("html_reader")

    payload = br.unavailable_payload("jina_reader", reason="reader_sources_failed")
    payload.update({"url": target, "content": ""})
    return payload


def _compose_crag_summary(
    *,
    local_hits: Sequence[Dict[str, Any]],
    memory_text: str,
    web_results: Sequence[Dict[str, Any]],
    page_excerpt: Dict[str, Any] | None,
    max_chars: int = 1500,
) -> str:
    sections: List[str] = []
    if local_hits:
        lines = ["【本地知识库命中】"]
        for i, h in enumerate(local_hits[:3], 1):
            src = f"{h['author']}《{h['title']}》" if h.get("author") else str(h.get("title") or h.get("source") or "本地文档")
            lines.append(f"{i}. [{src}] {h.get('excerpt', '')}")
        sections.append("\n".join(lines))
    if memory_text and memory_text.strip():
        sections.append("【相关本地记忆】\n" + _truncate_text(memory_text.strip(), 260))
    if web_results:
        lines = ["【全网检索摘要】"]
        for i, w in enumerate(web_results[:4], 1):
            url_part = f" ({w['url']})" if w.get("url") else ""
            lines.append(f"{i}. {w.get('title', '')}: {w.get('snippet', '')}{url_part}")
        sections.append("\n".join(lines))
    if page_excerpt and page_excerpt.get("status") == "ok" and page_excerpt.get("content"):
        src_label = page_excerpt.get("source", "web")
        url_str = page_excerpt.get("url", "")
        sections.append(
            f"【正文精读（{src_label} | {url_str}）】\n"
            + _truncate_text(str(page_excerpt["content"]), 700)
        )
    return _truncate_text("\n\n".join(sections), max(200, min(1500, int(max_chars))))


def _fetch_web_candidates(
    queries: Sequence[str],
    *,
    top_k: int,
    search_fetcher: Callable[..., Dict[str, Any]] | None,
    breaker: CircuitBreaker,
) -> tuple[List[Dict[str, Any]], str]:
    web_results: List[Dict[str, Any]] = []
    seen_urls = set()
    web_status = "ok"
    for rq in queries:
        res = search_fetcher(rq) if search_fetcher is not None else fetch_web_search(rq, max_results=top_k, breaker=breaker)
        if res.get("status") == "network_unavailable":
            web_status = "network_unavailable"
            continue
        for item in res.get("results") or []:
            u = str(item.get("url") or "").strip()
            key = u or str(item.get("title") or "")
            if key and key not in seen_urls:
                seen_urls.add(key)
                web_results.append(item)
        if len(web_results) >= top_k:
            break
    return web_results[:top_k], web_status


def run_crag_search(
    query: str,
    *,
    db_path: str = "",
    memory_provider: Callable[[str], str] | None = None,
    search_fetcher: Callable[..., Dict[str, Any]] | None = None,
    page_fetcher: Callable[..., Dict[str, Any]] | None = None,
    breaker: CircuitBreaker | None = None,
    top_k: int = 4,
    fetch_top_page: bool = True,
    max_summary_chars: int = 1500,
) -> Dict[str, Any]:
    """执行 CRAG 四步自评估纠错检索，输出 ≤1500 字干净带出处摘要。"""
    q = (query or "").strip()
    if not q:
        return {
            "status": "invalid_input",
            "source": "none",
            "confidence": {"level": "low", "score": 0.0, "reason": "empty_query"},
            "rewritten_queries": [],
            "local_hits": [],
            "web_results": [],
            "page_excerpt": None,
            "summary": "",
        }

    # Step 1 & 2: 本地 FTS5 知识库 + 可选本地记忆 + 置信度打分
    local_hits = list(search_knowledge_base(q, db_path=db_path, top_k=top_k).get("matches") or [])
    memory_text = ""
    if memory_provider is not None:
        try:
            memory_text = str(memory_provider(q) or "").strip()
        except Exception:
            memory_text = ""

    conf = score_retrieval_confidence(q, local_hits)
    if conf["level"] == "high":
        summary = _compose_crag_summary(
            local_hits=local_hits, memory_text=memory_text,
            web_results=[], page_excerpt=None, max_chars=max_summary_chars,
        )
        return {
            "status": "ok", "source": "local_fts5", "confidence": conf,
            "rewritten_queries": [], "local_hits": local_hits,
            "web_results": [], "page_excerpt": None, "summary": summary,
        }

    # Step 3 & 4: 改写查询全网检索 + Top URL 正文精读
    br = breaker or get_default_breaker()
    rewritten = rewrite_search_queries(q)
    web_results, web_status = _fetch_web_candidates(
        rewritten, top_k=top_k, search_fetcher=search_fetcher, breaker=br,
    )
    page_excerpt: Dict[str, Any] | None = None
    if fetch_top_page and web_results:
        top_url = next(
            (str(it.get("url") or "").strip() for it in web_results if str(it.get("url") or "").startswith(("http://", "https://"))),
            "",
        )
        if top_url:
            page_excerpt = page_fetcher(top_url) if page_fetcher is not None else fetch_page_markdown(top_url, breaker=br)

    summary = _compose_crag_summary(
        local_hits=local_hits, memory_text=memory_text,
        web_results=web_results, page_excerpt=page_excerpt, max_chars=max_summary_chars,
    )
    final_status = "ok" if (web_results or local_hits) else web_status
    final_source = "crag_hybrid" if (local_hits and web_results) else ("crag_web" if web_results else "local_fallback")
    return {
        "status": final_status, "source": final_source, "confidence": conf,
        "rewritten_queries": rewritten, "local_hits": local_hits,
        "web_results": web_results, "page_excerpt": page_excerpt, "summary": summary,
    }
