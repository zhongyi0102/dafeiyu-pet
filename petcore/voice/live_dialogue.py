# -*- coding: utf-8 -*-
"""流式首句即播断句器 + 思考垫词调度器。"""
from __future__ import annotations

import time

# 句末标点
_END = "。！？!?…\n"
# 首句抢跑子句断点（含顿号/冒号）
_FIRST_CLAUSE = "，,、；;：:"
# 后续句逗号级断点
_CLAUSE = "，,；;"
# 可丢弃空白
_TRIM = " \t\r\n\u3000"
# 动作括注：开 -> 闭
_ACTION = {"(": ")", "（": "）", "[": "]", "【": "】"}
# 星号动作（*微笑*）
_STAR = "*"
# 代码围栏
_FENCE = "```"
# 不计入可读字数的标点
_PUNCT = "，,。、；;：:…"


def _remove_actions(text: str) -> str:
    """去掉括注动作（如（眨眨眼）、*微笑*）。"""
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        closer = _ACTION.get(ch)
        if closer is not None:
            end = text.find(closer, i + 1)
            i = n if end == -1 else end + 1
            continue
        if ch == _STAR:
            end = text.find(_STAR, i + 1)
            if end != -1 and text[i + 1:end].strip():
                i = end + 1
                continue
        out.append(ch)
        i += 1
    return "".join(out)


class StreamingSentenceSplitter:
    """把流式 LLM token 切成可立即送 TTS 的句子。"""

    def __init__(
        self,
        first_min_chars: int | None = None,
        normal_min_chars: int = 8,
        max_chars: int = 45,
        *,
        first_max_chars: int | None = None,
        normal_clause_min_chars: int | None = None,
        first_aggressive: bool = True,
    ) -> None:
        explicit_first_min = first_min_chars is not None
        f_min = 6 if first_min_chars is None else int(first_min_chars)
        n_min = int(normal_min_chars)
        m_max = int(max_chars)
        if f_min < 1 or n_min < 1 or m_max < 1:
            raise ValueError("阈值必须为正整数")
        self.first_min_chars = f_min
        self.normal_min_chars = n_min
        self.max_chars = m_max
        self.first_aggressive = bool(first_aggressive)
        self._first_end_min = min(4, self.first_min_chars)
        if first_max_chars is not None:
            if int(first_max_chars) < 1:
                raise ValueError("阈值必须为正整数")
            self.first_max_chars = int(first_max_chars)
        else:
            # 生产默认（未显式传 first_min_chars）启用首句 14 字无标点抢跑
            self.first_max_chars = self.max_chars if explicit_first_min else 14
        # 后续句默认保持句末切分保证自然韵律（仅在显式指定 normal_clause_min_chars 时启用逗号切分）
        self.normal_clause_min_chars = (
            max(1, int(normal_clause_min_chars)) if normal_clause_min_chars is not None else None
        )
        self._buf = ""
        self._emitted = 0
        self._in_code = False
        self._hold = ""  # 尾部可能被拆开的围栏

    def reset(self) -> None:
        """清空缓冲，开始新一轮。"""
        self._buf = ""
        self._emitted = 0
        self._in_code = False
        self._hold = ""

    def feed(self, chunk: str) -> list[str]:
        """喂入一段 token，返回此刻即可播放的句子。"""
        if not chunk:
            return []
        self._ingest(chunk)
        return self._drain(final=False)

    def flush(self) -> list[str]:
        """流结束，吐出剩余文本。"""
        out = self._drain(final=True)
        self._in_code = False
        self._hold = ""
        return out

    # ------------------------------------------------------------- 入缓冲
    def _ingest(self, chunk: str) -> None:
        """剥离代码块内容，把普通文本追加到缓冲区。"""
        text = self._hold + chunk
        self._hold = ""
        i = 0
        n = len(text)
        while i < n:
            if self._in_code:
                idx = text.find(_FENCE, i)
                if idx == -1:
                    tail_len = len(text) - i
                    keep = min(tail_len, len(_FENCE) - 1)
                    self._hold = text[-keep:] if keep else ""
                    # 若尾部与围栏前缀相符则保留，否则直接丢弃
                    if keep and not _FENCE.startswith(self._hold):
                        self._hold = ""
                    break
                self._in_code = False
                i = idx + len(_FENCE)
            else:
                idx = text.find(_FENCE, i)
                if idx == -1:
                    tail_len = len(text) - i
                    keep = min(tail_len, len(_FENCE) - 1)
                    tail = text[-keep:] if keep else ""
                    if keep and _FENCE.startswith(tail):
                        self._buf += text[i:n - keep]
                        self._hold = tail
                    else:
                        self._buf += text[i:]
                    break
                self._buf += text[i:idx]
                self._in_code = True
                i = idx + len(_FENCE)
            if i < n and text[i] == "\n":
                i += 1

    # ------------------------------------------------------------- 断句
    def _drain(self, *, final: bool) -> list[str]:
        out: list[str] = []
        while True:
            state = self._strip_leading()
            if state == "wait":
                if final:
                    self._buf = ""  # 未闭合动作：整段丢弃
                break
            if not self._buf:
                break
            cut = self._find_cut(final=final)
            if cut is None:
                break
            sentence = self._clean(self._buf[:cut])
            self._buf = self._buf[cut:]
            if sentence:
                out.append(sentence)
                self._emitted += 1
        if final:
            rest = self._clean(self._buf)
            self._buf = ""
            if rest:
                out.append(rest)
                self._emitted += 1
        return out

    def _strip_leading(self) -> str:
        """剥掉句首空白与已闭合括注动作；未闭合返回 "wait"。"""
        while True:
            buf = self._buf.lstrip(_TRIM)
            if not buf:
                self._buf = ""
                return "ok"
            opener = buf[0]
            if opener == _STAR:
                end = buf.find(_STAR, 1)
                if end == -1:
                    self._buf = buf
                    return "wait"
                self._buf = buf[end + 1:]
                continue
            closer = _ACTION.get(opener)
            if closer is None:
                self._buf = buf.lstrip(_PUNCT)
                return "ok"
            end = buf.find(closer, 1)
            if end == -1:
                self._buf = buf
                return "wait"
            self._buf = buf[end + 1:]
            if not self._buf:
                return "ok"

    def _find_cut(self, *, final: bool) -> int | None:
        """返回从缓冲头部切出第一句的下标；None 表示继续等。"""
        buf = self._buf
        is_first = self._emitted == 0
        end_min = self._first_end_min if is_first else self.normal_min_chars
        if is_first:
            clause_min = self.first_min_chars if self.first_aggressive else None
            clause_chars = _FIRST_CLAUSE if self.first_aggressive else ""
        else:
            clause_min = self.normal_clause_min_chars
            clause_chars = _CLAUSE if clause_min is not None else ""
        hard_limit = self.first_max_chars if is_first else self.max_chars

        depth = 0
        clause_cut: int | None = None
        for i, ch in enumerate(buf):
            if ch in _ACTION:
                depth += 1
                continue
            if depth and ch in _ACTION.values():
                depth -= 1
                continue
            if depth:
                continue
            if ch in _END and self._readable(buf[:i]) >= end_min:
                return i + 1
            if (
                clause_min is not None
                and ch in clause_chars
                and self._readable(buf[:i]) >= clause_min
                and clause_cut is None
            ):
                clause_cut = i + 1

        if depth > 0:
            return None  # 动作未闭合，等后续 token
        if clause_cut is not None:
            return clause_cut
        if self._readable(buf) >= hard_limit:
            return self._hard_cut(buf, limit=hard_limit)
        if final:
            return len(buf)
        return None

    def _hard_cut(self, buf: str, limit: int | None = None) -> int:
        """超长强制切分：在可读数达到上限且不在括注内处切。"""
        cap = self.max_chars if limit is None else int(limit)
        depth = 0
        readable = 0
        last_space = None
        for i, ch in enumerate(buf):
            if ch in _ACTION:
                depth += 1
                continue
            if depth:
                if ch in _ACTION.values():
                    depth -= 1
                continue
            if ch in _TRIM:
                last_space = i + 1
            elif ch.isalnum():
                readable += 1
            if readable >= cap:
                return last_space if last_space else i + 1
        return len(buf)

    @staticmethod
    def _readable(text: str) -> int:
        """统计可读字数（汉字/字母/数字，不含空白、标点、括注动作）。"""
        count = 0
        depth = 0
        for ch in text:
            if ch in _ACTION:
                depth += 1
                continue
            if depth:
                if ch in _ACTION.values():
                    depth -= 1
                continue
            if not ch.isalnum():
                continue
            count += 1
        return count

    def _clean(self, text: str) -> str:
        """整理输出句：去括注动作、去纯标点。"""
        text = _remove_actions(text).strip(_TRIM)
        if not text:
            return ""
        if all(ch in _END or ch in _PUNCT or ch.isspace() for ch in text):
            return ""
        return text


class ThinkingFillerController:
    """思考超过 delay_sec 时触发一次垫词，带冷却与打断取消。"""

    def __init__(
        self,
        delay_sec: float = 1.2,
        cooldown_sec: float = 6.0,
        clock=time.monotonic,
    ) -> None:
        self.delay_sec = float(delay_sec)
        self.cooldown_sec = float(cooldown_sec)
        self._clock = clock
        self._turn_id: object | None = None
        self._started_at: float | None = None
        self._first_sentence = False
        self._cancelled = False
        self._fired = False
        self._last_fired_at: float | None = None

    def start_turn(self, turn_id: object) -> None:
        """开始新一轮思考计时。"""
        self._turn_id = turn_id
        self._started_at = self._clock()
        self._first_sentence = False
        self._cancelled = False
        self._fired = False

    def mark_first_sentence(self, turn_id: object) -> None:
        """首句已到达：本轮不再播垫词。"""
        if turn_id == self._turn_id:
            self._first_sentence = True

    def cancel(self, turn_id: object | None = None) -> None:
        """用户打断或本轮结束；turn_id 为 None 时取消当前轮。"""
        if turn_id is None or turn_id == self._turn_id:
            self._cancelled = True

    def should_trigger_filler(self, turn_id: object) -> bool:
        """是否该触发垫词（触发即锁定本轮已触发并进入冷却）。"""
        if turn_id != self._turn_id or self._started_at is None:
            return False
        if self._first_sentence or self._cancelled or self._fired:
            return False
        now = self._clock()
        # 1e-9 容差：避免 1.2 + 0.0 之类的浮点累加误差导致刚好到点不触发
        eps = 1e-9
        if now - self._started_at + eps < self.delay_sec:
            return False
        if self._last_fired_at is not None:
            if now < self._last_fired_at:
                return False
            if now - self._last_fired_at + eps < self.cooldown_sec:
                return False
        self._fired = True
        self._last_fired_at = now
        return True
