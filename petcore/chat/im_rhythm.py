# -*- coding: utf-8 -*-
"""im_rhythm.py — 纯 Python 拟人分条拆句调度辅助（方案 B Phase 2，零 Qt 依赖）。

设计要点：
- 遇到代码块、Markdown 表格、长列表、工具结构化报告时自动跳过不拆（强制单气泡）；
- 仅对口语闲聊按句末/情绪自然拆分为 2–3 条短气泡，并给出 0.4–0.8s 的拟人节奏延迟。
"""
from __future__ import annotations

import re

from petcore.dialogue.text_polish import clean_pet_text

_FENCE_RE = re.compile(r"```")
_TABLE_SEP_RE = re.compile(r"(?m)^\s*\|?[\s:-]+\|[\s|:-]+\s*$")
_LIST_LINE_RE = re.compile(r"(?m)^\s*(?:[-*•]|\d+[.)、])\s+\S+")
_HEADING_RE = re.compile(r"(?m)^\s{0,3}#{1,6}\s+\S+")
_KV_LINE_RE = re.compile(r"(?m)^\s*[\u4e00-\u9fffA-Za-z0-9_]{1,10}\s*[：:]\s*\S+")
_SENT_SPLIT_RE = re.compile(r"(?<=[。！？!?~～])\s+|\n+")
_URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>\"'，。！？）)】\]]+", re.IGNORECASE)
_TRANSITION_SPLIT_RE = re.compile(
    r"(?<=[，；、])\s*(?=(?:不过|但是|而且|对了|话说|另外|顺便|顺带|还有|其实|反正|就是|然后|哈哈|呜呜|诶|哎呀))"
)
_PUNCT_ONLY_RE = re.compile(r"^[\s,，。！？!?、；;：:~～…—\-·.]+$")

MIN_SPLIT_CHARS = 22
MAX_BUBBLE_PARTS = 3
DELAY_MIN_SEC = 0.35
DELAY_MAX_SEC = 0.72


def is_structured_or_technical(text: str) -> bool:
    """判断文本是否属于代码块、表格、长列表或结构化报告（应强制单气泡）。"""
    s = (text or "").strip()
    if not s:
        return True
    if _FENCE_RE.search(s):
        return True
    if _TABLE_SEP_RE.search(s):
        return True
    if _HEADING_RE.search(s):
        return True
    if len(_LIST_LINE_RE.findall(s)) >= 3:
        return True
    if len(_KV_LINE_RE.findall(s)) >= 3:
        return True
    return False


def _mask_urls(text: str) -> tuple[str, list[str]]:
    """临时屏蔽 URL，防止其中的 ? / ! / . 被误切碎。"""
    urls: list[str] = []

    def _repl(match: re.Match[str]) -> str:
        urls.append(match.group(0))
        return f"__URLTOKEN{len(urls) - 1}__"

    return _URL_RE.sub(_repl, text), urls


def _unmask_urls(text: str, urls: list[str]) -> str:
    out = text
    for idx, url in enumerate(urls):
        out = out.replace(f"__URLTOKEN{idx}__", url)
    return out


def _sanitize_bubble_part(part: str, urls: list[str]) -> str:
    """用 clean_pet_text 清洗单片，过滤孤立标点与空片段，并无损还原 URL。"""
    cleaned = clean_pet_text(part, max_chars=0)
    cleaned = _unmask_urls(cleaned, urls).strip()
    if not cleaned or _PUNCT_ONLY_RE.match(cleaned):
        return ""
    return cleaned


def _split_long_clause(clause: str) -> list[str]:
    """对无句末标点的长口语句，按语义转折/情绪停顿自然切分。"""
    if len(clause) < 34:
        return [clause]
    pieces = [p.strip() for p in _TRANSITION_SPLIT_RE.split(clause) if p and p.strip()]
    if len(pieces) <= 1:
        return [clause]
    out: list[str] = []
    for piece in pieces:
        if out and len(piece) < 8:
            out[-1] = out[-1] + piece
        else:
            out.append(piece)
    return out


def _split_sentences(text: str) -> list[str]:
    """按句末标点、语义转折或换行切分口语句子，保留标点且不拆碎 URL。"""
    s = (text or "").strip()
    if not s:
        return []
    masked, urls = _mask_urls(s)
    raw_chunks: list[str] = []
    for para in re.split(r"\n+", masked):
        para = para.strip()
        if not para:
            continue
        # 在句末标点后切分（保留连续标点如「！！」「？！」在一起）
        parts = re.findall(r"[^。！？!?~～]+[。！？!?~～]*", para)
        for p in parts:
            p = p.strip()
            if not p or _PUNCT_ONLY_RE.match(p):
                continue
            for sub in _split_long_clause(p):
                clean_sub = _sanitize_bubble_part(sub, urls)
                if clean_sub:
                    raw_chunks.append(clean_sub)
    return raw_chunks


def _merge_to_target_parts(sentences: list[str], max_parts: int) -> list[str]:
    """把碎句自然合并为 2..max_parts 条均衡短气泡。"""
    if len(sentences) <= 1:
        return sentences
    # 合并过短碎句（< 6 字）到相邻句
    merged: list[str] = []
    for s in sentences:
        if merged and len(s) < 6 and len(merged[-1]) + len(s) <= 42:
            merged[-1] = merged[-1] + s
        else:
            merged.append(s)
    if len(merged) <= max_parts:
        return merged
    # 超过 max_parts 时按字符总量均分为 max_parts 段
    total = sum(len(x) for x in merged)
    bucket_cap = max(12, total // max_parts)
    out: list[str] = []
    buf = ""
    for item in merged:
        if buf and len(out) < max_parts - 1 and (len(buf) + len(item) > bucket_cap):
            out.append(buf)
            buf = item
        else:
            buf = (buf + " " + item).strip() if (buf and buf[-1].isascii() and item[0].isascii()) else (buf + item)
    if buf:
        out.append(buf)
    return out[:max_parts]


def should_split_im_bubbles(text: str) -> bool:
    """是否适合按 IM 伴侣节奏拆分为多条短气泡。"""
    s = (text or "").strip()
    if len(s) < MIN_SPLIT_CHARS:
        return False
    if is_structured_or_technical(s):
        return False
    sents = _split_sentences(s)
    parts = _merge_to_target_parts(sents, MAX_BUBBLE_PARTS)
    return len(parts) >= 2


def _calc_delay(part_text: str) -> float:
    """按句长计算 0.4–0.8s 拟人节奏延迟。"""
    n = len((part_text or "").strip())
    ratio = min(1.0, max(0.0, (n - 8) / 36.0))
    return round(DELAY_MIN_SEC + ratio * (DELAY_MAX_SEC - DELAY_MIN_SEC), 2)


def split_im_bubbles(text: str, max_parts: int = MAX_BUBBLE_PARTS) -> list[tuple[str, float]]:
    """把回复拆分为 [(气泡文本, 延迟秒), ...]。

    - 结构化/技术内容或短句强制返回单条 `[(text.strip(), 0.0)]`；
    - 口语闲聊拆分为 2–3 条，首条延迟 0.0s，后续每条延迟 0.4–0.8s。
    """
    s = (text or "").strip()
    if not s:
        return []
    cap = max(2, min(MAX_BUBBLE_PARTS, int(max_parts)))
    if not should_split_im_bubbles(s):
        return [(s, 0.0)]
    sents = _split_sentences(s)
    parts = _merge_to_target_parts(sents, cap)
    if len(parts) <= 1:
        return [(s, 0.0)]
    result: list[tuple[str, float]] = [(parts[0], 0.0)]
    for p in parts[1:]:
        result.append((p, _calc_delay(p)))
    return result
