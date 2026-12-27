# -*- coding: utf-8 -*-
"""speech_chunker.py — 语音朗读文本清洗与增量分句（纯逻辑，不依赖 Qt / chat）。"""
from __future__ import annotations

import re

_FENCED_CODE_RE = re.compile(r"```.*?(?:```|$)", re.S)
_INLINE_CODE_RE = re.compile(r"`[^`\n]*`")
_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_URL_RE = re.compile(r"https?://[^\s<>()\]\u3000]+")
_TABLE_SEP_RE = re.compile(r"^\s*\|?[\s:|-]+\|?\s*$")
_SQUARE_TAG_RE = re.compile(r"【([^】\n]{1,12})】")
_PAREN_TAG_RE = re.compile(r"[（(]([^（）()\n]{1,12})[）)]")
_SENT_PUNCT = "。！？!?，,；;：:…\n"

_STRONG_BOUND = "。！？!?…\n"
_SOFT_BOUND = "，、；,;"


def _is_action_label(label: str) -> bool:
    s = (label or "").strip()
    if not s:
        return False
    return not any(ch in _SENT_PUNCT for ch in s)


def _drop_tag(match: re.Match) -> str:
    return " " if _is_action_label(match.group(1)) else match.group(0)


def speakable_text(text: str) -> str:
    """清洗不可朗读内容：代码块、表格、URL、Markdown 语法与舞台动作标签。"""
    s = text if isinstance(text, str) else str(text or "")
    if not s:
        return ""
    s = _FENCED_CODE_RE.sub(" ", s)
    s = _INLINE_CODE_RE.sub(" ", s)
    lines = []
    for line in s.splitlines():
        stripped = line.strip()
        if stripped.startswith("|"):
            continue
        if stripped and "|" in stripped and _TABLE_SEP_RE.match(stripped):
            continue
        lines.append(line)
    s = "\n".join(lines)
    s = _IMAGE_RE.sub(r"\1", s)
    s = _LINK_RE.sub(r"\1", s)
    s = _URL_RE.sub(" ", s)
    s = _SQUARE_TAG_RE.sub(_drop_tag, s)
    s = _PAREN_TAG_RE.sub(_drop_tag, s)
    return re.sub(r"\s+", " ", s).strip()


class IncrementalSpeechChunker:
    """增量语音分句器：首片抢跑，后续按目标长度在句界切分。"""

    STRONG = _STRONG_BOUND
    SOFT = _SOFT_BOUND

    def __init__(self, first_min_chars: int = 8, target_chars: int = 100,
                 max_chars: int = 280) -> None:
        self.first_min_chars = max(1, int(first_min_chars))
        self.target_chars = max(self.first_min_chars, int(target_chars))
        self.max_chars = max(self.target_chars, int(max_chars))
        self._buf = ""
        self._started = False

    def feed(self, delta: str) -> list[str]:
        self._buf += delta if isinstance(delta, str) else str(delta or "")
        out: list[str] = []
        while True:
            cut = self._next_cut()
            if cut is None:
                break
            chunk = speakable_text(self._buf[:cut])
            self._buf = self._buf[cut:]
            self._started = True
            if chunk:
                out.append(chunk)
        return out

    def flush(self) -> list[str]:
        out: list[str] = []
        if self._buf:
            chunk = speakable_text(self._buf)
            if chunk:
                out.append(chunk)
        self._buf = ""
        return out

    def reset(self) -> None:
        self._buf = ""
        self._started = False

    def _first_cut(self, raw: str) -> int | None:
        for i, ch in enumerate(raw):
            if ch in self.STRONG or ch in self.SOFT:
                if len(speakable_text(raw[: i + 1])) >= self.first_min_chars:
                    return i + 1
        if len(speakable_text(raw)) >= self.max_chars:
            return self._hard_cut(raw, self.max_chars)
        return None

    def _next_cut(self) -> int | None:
        raw = self._buf
        clean = speakable_text(raw)
        if not clean:
            return None
        if not self._started:
            return self._first_cut(raw)
        if len(clean) < self.target_chars:
            return None
        for i, ch in enumerate(raw):
            if ch in self.STRONG:
                n = len(speakable_text(raw[: i + 1]))
                if n >= self.target_chars:
                    if n <= self.max_chars:
                        return i + 1
                    break
        if len(clean) >= self.max_chars:
            return self._hard_cut(raw, self.max_chars)
        return None

    @classmethod
    def _hard_cut(cls, raw: str, limit: int) -> int:
        best = None
        cut = 1
        for i in range(1, len(raw) + 1):
            n = len(speakable_text(raw[:i]))
            if n > limit:
                break
            cut = i
            if raw[i - 1] in cls.STRONG or raw[i - 1] in cls.SOFT or raw[i - 1].isspace():
                best = i
        return best if best is not None else cut
