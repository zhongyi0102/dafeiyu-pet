# -*- coding: utf-8 -*-
"""live_voice_bridge.py — 聊天语音主链路的纯逻辑桥接层。

串联任务 1 + 语音 C 的四个核心模块成一轮 live 会话：
    MicroReactionPool        → 1.2s 思考垫词（think 原声微反应）
    ThinkingFillerController → 思考超时判定 / 首句取消 / 冷却
    StreamingSentenceSplitter→ 流式文本即时断句（首句抢跑）
    StreamingAudioAssembler  → 跨句活跃 RMS 归一 + 150ms 气口衔接
    VoicePlaybackQueue       → 播放队列 / 80ms 淡出打断 / 过期轮次丢弃

约束：
  - 纯 Python，**禁止导入 PySide6 / Qt**，可在任意线程调用；
  - 所有时间常量与超时来源均来自 ``petcore.timeouts``，不写裸 timeout 字面量；
  - 过期轮次（打断 / 新一轮启动后）的合成结果一律丢弃，杜绝幽灵续播。

关键口径：
  - ``turn_id`` 与 ``VoicePlaybackQueue.generation`` 一一对应且单调递增：
    ``VoicePlaybackQueue`` 仍是 generation 的唯一分配者；本类在每次 begin_turn /
    barge_in 时推进一步 generation，并把该值当作本轮 turn_id 返回，
    所以 ``is_stale(turn_id)`` 只需比对 generation。
  - 垫词触发后把「待填气口」直接置到 assembler：其下一次 push_chunk（正文）
    会自动插入 150ms 辅助气口缓冲并做 Overlap-Add 衔接。
"""
from __future__ import annotations

import threading
import time
from typing import Callable, Optional

from petcore.timeouts import PORT_CHECK
from petcore.voice.barge_in import DEFAULT_FADE_MS, VoicePlaybackQueue
from petcore.voice.fast_splitter import FastFirstSentenceSplitter
from petcore.voice.live_dialogue import (
    StreamingSentenceSplitter,
    ThinkingFillerController,
)
from petcore.voice.micro_reactions import MicroReactionPool
from petcore.voice.speech_chunker import IncrementalSpeechChunker
from petcore.voice.stream_audio import StreamingAudioAssembler

# 垫词轮询粒度（秒）：取 timeouts.PORT_CHECK(1.0s) 的 5%，打断/关闭最迟约 50ms 内退出
_THINKER_POLL_SEC = PORT_CHECK * 0.05


class LiveVoiceSession:
    """聊天语音主链路的纯逻辑状态机（可跨线程调用）。"""

    def __init__(
        self,
        pool: Optional[MicroReactionPool] = None,
        play_fn: Optional[Callable[[object], None]] = None,
        stop_fn: Optional[Callable[[float], None]] = None,
        fade_ms: float = DEFAULT_FADE_MS,
        think_delay_sec: float = 1.2,
        pause_ms: float = 150.0,
        clock=None,
        fast_first_sentence: bool = True,
        fast_first_chunk: bool = True,
        splitter: Optional[object] = None,
    ) -> None:
        self.fade_ms = float(fade_ms if fade_ms is not None else DEFAULT_FADE_MS)
        self.think_delay_sec = float(think_delay_sec)
        self.pause_ms = float(pause_ms)
        self.fast_first_sentence = bool(fast_first_sentence)
        self._pool = pool
        self._lock = threading.RLock()
        self._closed = False
        self._turn_id = 0
        self._voice_enabled = False
        self._first_sentence = False
        self._filler_played = False
        self._thinker_stop = threading.Event()
        self.fast_first_chunk = bool(fast_first_chunk)
        self._splitter = self._build_splitter(
            splitter, self.fast_first_sentence, self.fast_first_chunk)
        self._assembler = StreamingAudioAssembler(pause_ms=self.pause_ms)
        self._thinker = ThinkingFillerController(
            delay_sec=self.think_delay_sec, clock=clock or time.monotonic)
        self._queue = VoicePlaybackQueue(
            play_fn if callable(play_fn) else self._noop,
            stop_fn=stop_fn if callable(stop_fn) else None,
            fade_ms=self.fade_ms,
        )

    # ------------------------------------------------------------------ 基础
    @staticmethod
    def _build_splitter(splitter, fast_first_sentence: bool,
                        fast_first_chunk: bool):
        """显式注入优先；默认启用 ≥8 字首片抢跑分句器，关闭时回退旧分句器。"""
        if splitter is not None:
            return splitter
        if not fast_first_sentence:
            return StreamingSentenceSplitter()
        if fast_first_chunk:
            return IncrementalSpeechChunker(
                first_min_chars=8, target_chars=40, max_chars=280)
        return FastFirstSentenceSplitter()

    @staticmethod
    def _noop(_item) -> None:
        return None

    def _generation(self) -> int:
        return int(self._queue.current_generation())

    def _is_stale(self, turn_id) -> bool:
        """过期判定：turn_id 与播放队列 generation 不一致即过期。"""
        return int(turn_id) != self._generation()

    def _stop_thinker(self) -> None:
        self._thinker_stop.set()

    # ------------------------------------------------------------------ 轮次
    def begin_turn(self, voice_enabled: bool, *, enable_think_filler: bool = True) -> int:
        """开始新一轮：先 80ms 淡出打断上一轮，返回递增 turn_id。

        voice_enabled=True 且 enable_think_filler=True 时才启动 1.2s 思考垫词定时器；
        普通聊天模式关闭垫词，避免回答前莫名其妙先说一句过渡话。
        """
        with self._lock:
            # 先打断上一轮：generation++ / 清队列 / 80ms 淡出
            gen = int(self._queue.barge_in(fade_ms=self.fade_ms))
            self._turn_id = gen          # turn_id == VoicePlaybackQueue.generation
            if self._closed:
                return gen
            self._voice_enabled = bool(voice_enabled)
            self._first_sentence = False
            self._filler_played = False
            self._splitter.reset()
            self._assembler.reset()
            self._stop_thinker()
            ev = threading.Event()
            self._thinker_stop = ev
            self._thinker.start_turn(gen)
        if self._voice_enabled and enable_think_filler:
            threading.Thread(
                target=self._thinker_run, args=(gen, ev),
                name="dfy-voice-thinker", daemon=True).start()
        return gen

    def _thinker_run(self, turn_id: int, stop_ev: threading.Event) -> None:
        """等 1.2s：首句未到且仍属本轮 → 播 1 条 think 微反应并标记待填气口。"""
        while not stop_ev.is_set() and not self._closed:
            with self._lock:
                if stop_ev.is_set() or self._closed or self._is_stale(turn_id):
                    return
                if self._first_sentence or self._filler_played:
                    return
                if self._thinker.should_trigger_filler(turn_id):
                    self._filler_played = True
                    item = self._pick_think_locked()
                    # 标记「垫词后待填气口」：assembler 下一句正文自动插 150ms
                    self._assembler._awaiting_pause = True
                    if item and item.get("wav_bytes"):
                        try:
                            self._queue.enqueue_if_current(
                                bytes(item["wav_bytes"]),
                                turn_id=self._generation(), faded=True)
                        except Exception:
                            pass
                    return
            stop_ev.wait(_THINKER_POLL_SEC)
        return

    def _pick_think_locked(self) -> Optional[dict]:
        pool = self._pool
        if pool is None:
            return None
        try:
            return pool.pick(category="think", avoid_recent=3)
        except Exception:
            return None

    # ------------------------------------------------------------------ 流式
    def on_stream_chunk(self, turn_id, chunk) -> list:
        """喂入分句器；首句到达立即取消垫词，返回就绪句子列表。"""
        with self._lock:
            if self._closed or self._is_stale(turn_id):
                return []
            texts = self._splitter.feed(chunk or "")
            if texts and not self._first_sentence:
                self._first_sentence = True
                self._thinker.mark_first_sentence(turn_id)
                self._stop_thinker()
            return list(texts)

    # ------------------------------------------------------------------ 合成结果
    def submit_synthesized_wav(
        self, turn_id, wav_bytes: bytes, is_reaction: bool = False) -> bool:
        """校验 generation/turn_id，过期直接丢弃（防幽灵续播），
        经 StreamingAudioAssembler 跨句响度归一与 150ms 气口衔接后入播放队列。
        """
        with self._lock:
            if self._closed or self._is_stale(turn_id):
                return False
            if not wav_bytes:
                return False
            gen = self._generation()
            try:
                assembled = self._assembler.push_chunk(
                    bytes(wav_bytes), is_reaction=bool(is_reaction))
            except Exception:
                return False
            if not assembled:
                return False
            return bool(self._queue.enqueue_if_current(
                bytes(assembled), turn_id=gen, faded=False))

    def finish_turn(self, turn_id) -> list:
        """本轮结束：flush 剩余句并取消垫词定时器。"""
        with self._lock:
            self._thinker.cancel(turn_id)
            self._stop_thinker()
            if self._closed or self._is_stale(turn_id):
                return []
            return list(self._splitter.flush())

    # ------------------------------------------------------------------ 打断
    def barge_in(self, fade_ms: float = DEFAULT_FADE_MS) -> int:
        """取消垫词、递增 generation、按 fade_ms 淡出打断并清空播放队列。"""
        with self._lock:
            self._thinker.cancel()
            self._stop_thinker()
            gen = int(self._queue.barge_in(fade_ms=float(fade_ms)))
            self._turn_id = gen
            self._first_sentence = False
            self._splitter.reset()
            return gen

    def close(self) -> None:
        """关闭会话：停垫词定时器并释放播放队列。"""
        with self._lock:
            self._closed = True
            self._thinker.cancel()
            self._stop_thinker()
        try:
            self._queue.close()
        except Exception:
            pass

    # ------------------------------------------------------------------ 查询
    @property
    def active_turn(self) -> int:
        return int(self._turn_id)

    @property
    def pending_breath(self) -> bool:
        return bool(self._assembler.pending_breath)

    @property
    def generation(self) -> int:
        return self._generation()

    @property
    def pending_count(self) -> int:
        return int(self._queue.pending_count())

    def is_stale(self, turn_id) -> bool:
        return self._is_stale(turn_id)


# 兼容别名：部分调用方以 LiveVoiceBridge 称呼本状态机
LiveVoiceBridge = LiveVoiceSession

__all__ = ["LiveVoiceSession", "LiveVoiceBridge"]
