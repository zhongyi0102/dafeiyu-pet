# -*- coding: utf-8 -*-
"""fast_splitter.py — 语音通话首句 0.5s 极速切分的纯逻辑分句器。

从 ``petcore.chat.call_diary`` 迁出到 voice 底层，避免 voice 反向依赖 chat。
接口与历史 ``FastFirstSentenceSplitter`` 完全一致，另提供 ``reset()``。
纯 Python，不导入任何 Qt 或上层 UI 模块。
"""
from __future__ import annotations

import re

_FIRST_PUNCT_RE = re.compile(r"[，,、。！？!?；;…~～\n]")
_STRONG_PUNCT_RE = re.compile(r"[。！？!?；;\n]")
_NON_CONTENT_RE = re.compile(r"[\s，,、。！？!?；;…~～\"'“”‘’()（）\[\]【】]+")


def _effective_len(text: str) -> int:
    return len(_NON_CONTENT_RE.sub("", text))


class FastFirstSentenceSplitter:
    """Split streaming call text quickly for the first TTS chunk, then cleanly by sentence."""

    FIRST_MIN_CHARS = 4
    FIRST_MAX_NO_PUNCT = 14
    NEXT_MIN_CHARS = 8

    def __init__(self) -> None:
        self._buf = ""
        self._emitted_first = False

    def reset(self) -> None:
        """清空缓冲并恢复首句抢跑状态，开始新一轮。"""
        self._buf = ""
        self._emitted_first = False

    def feed(self, chunk: str) -> list[str]:
        if not chunk:
            return []
        self._buf += chunk
        emitted: list[str] = []

        while self._buf:
            if not self._emitted_first:
                cut = self._find_first_cut(self._buf)
                if cut is None:
                    break
                segment = self._buf[:cut].strip()
                self._buf = self._buf[cut:]
                if segment:
                    emitted.append(segment)
                    self._emitted_first = True
                continue

            cut = self._find_strong_cut(self._buf)
            if cut is None:
                break
            segment = self._buf[:cut].strip()
            self._buf = self._buf[cut:]
            if segment:
                emitted.append(segment)

        return emitted

    def flush(self) -> list[str]:
        rest = self._buf.strip()
        self._buf = ""
        if not rest:
            return []
        self._emitted_first = True
        return [rest]

    def _find_first_cut(self, text: str) -> int | None:
        for match in _FIRST_PUNCT_RE.finditer(text):
            end = match.end()
            if _effective_len(text[:end]) >= self.FIRST_MIN_CHARS:
                return end
        if _effective_len(text) >= self.FIRST_MAX_NO_PUNCT:
            eff = 0
            for idx, ch in enumerate(text):
                if not _NON_CONTENT_RE.fullmatch(ch):
                    eff += 1
                if eff >= self.FIRST_MAX_NO_PUNCT:
                    return idx + 1
        return None

    def _find_strong_cut(self, text: str) -> int | None:
        for match in _STRONG_PUNCT_RE.finditer(text):
            end = match.end()
            if _effective_len(text[:end]) >= self.NEXT_MIN_CHARS:
                return end
        return None


__all__ = ["FastFirstSentenceSplitter"]
