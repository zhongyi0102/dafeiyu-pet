# -*- coding: utf-8 -*-
"""stream_gate.py — 流式 TTS 与工具阶段门控（零 Qt）。

核心职责：
  1. 严格区分 ToolCallPart 与最终 TextPart：
     - 模型输出阶段先写入预缓冲或待确认状态；一旦检测到 ToolCallPart，
       立即清空预缓冲并锁死 TTS，杜绝“我来帮你查一下”类半截话误播或泄露。
  2. 语音态微反应垫音：
     - 当 mode="voice" 且工具执行耗时 > filler_delay_ms（默认 250ms）时，
       自动回调触发 MicroReactionPool 原声垫音（每轮最多 1 次）。
  3. 仅确认进入最终回复才放行流式文本给 UI 与 TTS。
"""
from __future__ import annotations

import threading
from typing import Callable, List


class StreamTTSGate:
    """工具阶段与最终文本回复的流式门控器。"""

    def __init__(
        self,
        *,
        mode: str = "text",
        on_chunk: Callable[[str], None] | None = None,
        on_micro_reaction: Callable[[str], None] | None = None,
        filler_delay_ms: float = 250.0,
    ) -> None:
        self.mode = "voice" if mode == "voice" else "text"
        self._on_chunk = on_chunk
        self._on_micro_reaction = on_micro_reaction
        self._filler_delay_sec = max(0.01, float(filler_delay_ms) / 1000.0)

        self._lock = threading.Lock()
        self._prebuffer: List[str] = []
        self._in_tool_phase: bool = False
        self._confirmed_final: bool = False
        self._filler_fired: bool = False
        self._filler_timer: threading.Timer | None = None
        self.emitted_chunks: List[str] = []
        self.dropped_prebuffer_count: int = 0
        self.filler_trigger_count: int = 0

    def begin_model_step(self) -> None:
        """进入新的模型推理步：重置预缓冲，等待确认是文本回复还是工具调用。"""
        with self._lock:
            self._prebuffer.clear()
            self._in_tool_phase = False
            self._confirmed_final = False

    def feed_text_delta(self, delta: str) -> None:
        """接收模型文本增量：若已确认最终回复直接放行，否则暂存预缓冲等待确认。"""
        if not delta:
            return
        emit_now = False
        with self._lock:
            if self._in_tool_phase:
                return
            if self._confirmed_final:
                emit_now = True
                self.emitted_chunks.append(delta)
            else:
                self._prebuffer.append(delta)
        if emit_now and self._on_chunk is not None:
            self._on_chunk(delta)

    def on_tool_call_detected(self, tool_name: str = "") -> None:
        """检测到 ToolCallPart：立即丢弃预缓冲并锁定 TTS 通道。"""
        with self._lock:
            if self._prebuffer:
                self.dropped_prebuffer_count += len(self._prebuffer)
                self._prebuffer.clear()
            self._in_tool_phase = True
            self._confirmed_final = False

    def on_tool_exec_start(self, tool_name: str = "") -> None:
        """进入工具执行节点：语音模式下超过 250ms 自动触发一次微反应垫音。"""
        with self._lock:
            self._in_tool_phase = True
            self._cancel_timer_locked()
            if self.mode == "voice" and not self._filler_fired and self._on_micro_reaction is not None:
                timer = threading.Timer(self._filler_delay_sec, self._fire_filler)
                timer.daemon = True
                self._filler_timer = timer
                timer.start()

    def _fire_filler(self) -> None:
        cb = None
        with self._lock:
            if not self._in_tool_phase or self._filler_fired:
                return
            self._filler_fired = True
            self.filler_trigger_count += 1
            cb = self._on_micro_reaction
        if cb is not None:
            try:
                cb("think")
            except Exception:
                pass

    def on_tool_exec_end(self) -> None:
        """工具执行结束：取消未触发的垫音定时器并解除工具锁定。"""
        with self._lock:
            self._cancel_timer_locked()
            self._in_tool_phase = False

    def commit_final_text(self) -> str:
        """确认当前推理步无工具调用，属于最终回复：一次性刷出预缓冲并开放流式直通。"""
        to_emit: List[str] = []
        with self._lock:
            if self._in_tool_phase:
                return ""
            self._confirmed_final = True
            if self._prebuffer:
                to_emit = list(self._prebuffer)
                self._prebuffer.clear()
                self.emitted_chunks.extend(to_emit)
        if to_emit and self._on_chunk is not None:
            for d in to_emit:
                self._on_chunk(d)
        return "".join(to_emit)

    def close(self) -> None:
        with self._lock:
            self._cancel_timer_locked()

    def _cancel_timer_locked(self) -> None:
        if self._filler_timer is not None:
            try:
                self._filler_timer.cancel()
            except Exception:
                pass
            self._filler_timer = None
