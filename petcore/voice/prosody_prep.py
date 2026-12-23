# -*- coding: utf-8 -*-
"""prosody_prep.py — Fish Audio 专用语义韵律预处理器（纯逻辑零 Qt）。

仅作用于送进 Fish Audio 的待合成文本，绝不修改聊天框展示给用户的原文。
"""
from __future__ import annotations

import re

_PAUSE_TAG_RE = re.compile(r"\[(?:short\s+|long\s+)?pause\]|\[break\]", re.IGNORECASE)
_FISH_TAG_RE = re.compile(r"\[[a-zA-Z][a-zA-Z0-9 _-]{0,28}\]|</?whisper>")
_MD_LINK_RE = re.compile(r"\[([^\]\n]+)\]\((?:https?://|mailto:|/)[^)\n]*\)")
_MD_CODE_FENCE_RE = re.compile(r"```[a-zA-Z0-9_-]*\n?|```")
_MD_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_MD_BOLD_ITALIC_RE = re.compile(r"(\*{1,3}|_{1,3}|~~)(?=\S)(.+?)(?<=\S)\1")
_MD_HEADING_RE = re.compile(r"(?m)^\s*#{1,6}\s+")
_MD_QUOTE_RE = re.compile(r"(?m)^\s*>\s*")
_MD_BULLET_RE = re.compile(r"(?m)^\s*[-*+•]\s+")
_EFF_CHAR_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")

# 情感/语义转折词：在其前克制插入 [pause]，唤醒抑扬顿挫与停连呼吸感
_TURN_MARKERS = (
    "蓦然回首",
    "却原来",
    "说到底",
    "没想到",
    "但愿",
    "却在",
    "可是",
    "不过",
    "然而",
    "然后",
    "只是",
    "其实",
    "原来",
    "仿佛",
    "忽而",
    "忽然",
    "终究",
    "偏偏",
    "奈何",
    "岂料",
    "谁知",
)
_TURN_PAT = "|".join(sorted(_TURN_MARKERS, key=len, reverse=True))
_TURN_AFTER_PUNCT_RE = re.compile(
    rf"([，；。！？、…—,\n]+)\s*(?=(?:{_TURN_PAT}))"
)
_CLAUSE_SPLIT_RE = re.compile(r"([^，。！？；\n]+[，。！？；\n]*)")
_MAJOR_PUNCT_END_RE = re.compile(r"[。！？；\n]$")
_COMMA_END_RE = re.compile(r"[，、,]$")
_MIN_EFFECTIVE_LEN = 14


def _strip_markdown(text: str) -> str:
    """剥离不该被念出的 Markdown 残余符号，同时完整保留 Fish Audio 行内标签与标点。"""
    s = str(text or "")
    if not s:
        return ""
    s = _MD_LINK_RE.sub(r"\1", s)
    s = _MD_CODE_FENCE_RE.sub(" ", s)
    s = _MD_INLINE_CODE_RE.sub(r"\1", s)
    s = _MD_BOLD_ITALIC_RE.sub(r"\2", s)
    s = _MD_HEADING_RE.sub("", s)
    s = _MD_QUOTE_RE.sub("", s)
    s = _MD_BULLET_RE.sub("", s)
    s = re.sub(r"[ \t]{2,}", " ", s)
    s = re.sub(r"\n{2,}", "\n", s)
    return s.strip()


def _effective_len(text: str) -> int:
    """统计去除 Fish 标签与标点后的有效字数。"""
    plain = _FISH_TAG_RE.sub("", text)
    return len(_EFF_CHAR_RE.findall(plain))


def _is_poetry_like(clauses: list[str]) -> bool:
    """判断是否为古诗词/对仗句（至少连续两句为 4~7 字对称短句）。"""
    lens = [_effective_len(c) for c in clauses if _effective_len(c) > 0]
    if len(lens) < 2:
        return False
    sym_pairs = sum(
        1 for a, b in zip(lens, lens[1:]) if 4 <= a <= 7 and a == b
    )
    return sym_pairs >= 1


def _insert_pauses(text: str, *, max_pauses: int) -> str:
    """在长意群转折处与诗词/抒情长分句间克制插入 [pause]（不堆叠、不碎裂）。"""
    clauses = [c for c in _CLAUSE_SPLIT_RE.findall(text) if c]
    if len(clauses) <= 1:
        return text

    poetry = _is_poetry_like(clauses)
    total_eff = sum(_effective_len(c) for c in clauses)
    out: list[str] = []
    inserted = 0
    chars_since_pause = 0
    chars_seen = 0
    min_gap = 7 if poetry else 10

    for idx, clause in enumerate(clauses):
        eff = _effective_len(clause)
        chars_seen += eff
        remaining = total_eff - chars_seen
        chars_since_pause += eff
        out.append(clause)

        if inserted >= max_pauses or idx >= len(clauses) - 1 or remaining < 4:
            continue

        nxt = clauses[idx + 1].lstrip()
        nxt_is_turn = any(nxt.startswith(m) for m in _TURN_MARKERS)

        if nxt_is_turn and chars_since_pause >= 4:
            out.append(" [pause] ")
            inserted += 1
            chars_since_pause = 0
            continue

        if _MAJOR_PUNCT_END_RE.search(clause):
            need = 8 if poetry else 14
            if chars_since_pause >= need:
                out.append(" [pause] ")
                inserted += 1
                chars_since_pause = 0
                continue

        if _COMMA_END_RE.search(clause) and chars_since_pause >= max(min_gap, 16):
            out.append(" [pause] ")
            inserted += 1
            chars_since_pause = 0

    result = "".join(out)
    return re.sub(r"[ \t]{2,}", " ", result).strip()


def prepare_fish_prosody(
    text: str,
    *,
    emotion: str = "",
    enabled: bool = True,
    streaming: bool = False,
) -> str:
    """为 Fish Audio 待合成文本做克制的语义韵律预处理。

    规则：
      - 剥离不该被念出的 Markdown 残余符号，保留标点语义；
      - `streaming=True` 时仅做极轻量清洗，不插停顿标签避免流式延迟；
      - 已有 `[pause]` 等显式停顿标签或有效字数 `< 14` 时保持克制不乱插；
      - 在转折词前或诗词/长分句间克制插入 `[pause]`（每段不超过 3~4 处）。
    """
    del emotion
    raw = str(text or "").strip()
    if not raw or not enabled:
        return raw

    cleaned = _strip_markdown(raw)
    if not cleaned:
        return ""
    if streaming:
        return cleaned
    if _PAUSE_TAG_RE.search(cleaned):
        return cleaned

    eff_len = _effective_len(cleaned)
    if eff_len < _MIN_EFFECTIVE_LEN:
        return cleaned

    max_pauses = 3 if eff_len < 60 else 4
    # 优先尝试按分句结构（含转折词、诗词对仗、长分句）插入克制停顿
    prepared = _insert_pauses(cleaned, max_pauses=max_pauses)
    if prepared != cleaned:
        return prepared

    # 兜底：若文本中存在标点后紧接转折词但未拆分成功，轻量插一次
    if _TURN_AFTER_PUNCT_RE.search(cleaned):
        return _TURN_AFTER_PUNCT_RE.sub(r"\1 [pause] ", cleaned, count=1).strip()
    return cleaned


__all__ = ["prepare_fish_prosody"]
