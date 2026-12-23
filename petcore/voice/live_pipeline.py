# -*- coding: utf-8 -*-
"""live_pipeline.py — Fish 流式直通播放与生产/消费双阶段预取流水线（纯 Python，零 Qt）。"""
from __future__ import annotations

import os
import queue
import threading
from typing import Callable, Optional

from petcore.timeouts import PORT_CHECK, PROC_SHORT
from petcore.voice.barge_in import DEFAULT_FADE_MS


def stream_fish_to_player(
    cfg: dict, text: str, player,
    should_stop: Optional[Callable[[], bool]] = None, *,
    sample_rate: int = 44100, prebuffer_ms: float = 150.0, fish_stream_fn=None,
    emotion: str = "", instruct: str = "", speed: Optional[float] = None,
    volume: Optional[int] = None,
) -> tuple[Optional[bytes], str, bool]:
    """Fish PCM 直通 LiveAudioPlayer：经 StreamingAudioAssembler 平滑与深夜音量对齐后首包即播。"""
    if os.environ.get("DFY_TEST_MODE") == "1" or player is None:
        return None, "", False
    stop_cb = should_stop if callable(should_stop) else (lambda: False)
    if stop_cb():
        return None, "stale", False
    if fish_stream_fn is None:
        from petcore.voice.fish_ws_client import fish_dual_track_stream
        fish_stream_fn = fish_dual_track_stream
    from petcore.voice.audio_bus import apply_fade_pcm16
    from petcore.voice.night_mode import effective_voice_volume

    sr = max(8000, int(sample_rate or 44100))
    eff_vol = effective_voice_volume(cfg.get("volume", 80) if volume is None else volume, cfg)
    pcm_q: queue.Queue[Optional[bytes]] = queue.Queue()
    play_done, played, first_chunk = threading.Event(), [False], [True]

    def _on_chunk(raw_pcm: bytes) -> None:
        if not raw_pcm:
            return
        cooked = raw_pcm
        if first_chunk[0]:
            first_chunk[0] = False
            cooked = apply_fade_pcm16(raw_pcm, sr, 1, fade_in_ms=15.0)
        if cooked:
            pcm_q.put(cooked)

    def _iter():
        while not stop_cb():
            try:
                c = pcm_q.get(timeout=PORT_CHECK * 0.05)
            except queue.Empty:
                continue
            if c is None:
                return
            yield c

    def _play():
        try:
            if player.is_playing():
                player.stop(fade_ms=25.0)
            played[0] = bool(player.play_pcm_stream(
                _iter(), sample_rate=sr, volume=eff_vol, prebuffer_ms=prebuffer_ms))
        except Exception:
            played[0] = False
        finally:
            play_done.set()

    threading.Thread(target=_play, name="dfy-fish-pcm-play", daemon=True).start()
    try:
        try:
            wav, err = fish_stream_fn(
                cfg, text, emotion=emotion, instruct=instruct, speed=speed,
                sample_rate=sr, on_pcm_chunk=_on_chunk,
                should_stop=lambda: bool(stop_cb() or play_done.is_set()),
            )
        except TypeError:
            wav, err = fish_stream_fn(
                cfg, text, sample_rate=sr, on_pcm_chunk=_on_chunk,
                should_stop=lambda: bool(stop_cb() or play_done.is_set()),
            )
    except Exception as ex:
        wav, err = None, "Fish Audio 流式异常: %s" % ex
    finally:
        pcm_q.put(None)
    while not play_done.wait(timeout=PORT_CHECK * 0.05):
        if stop_cb():
            try:
                player.stop(fade_ms=DEFAULT_FADE_MS)
            except Exception:
                pass
            play_done.wait(timeout=PORT_CHECK)
            break
    if stop_cb():
        return None, "stale", False
    return (bytes(wav), "", bool(played[0])) if (wav and not err) else (None, str(err or "empty"), False)


class LiveTurnSynthWorker:
    """生产/消费双阶段预取流水线：播放第 N 句时后台并发预取第 N+1 句，消除句间死等。"""

    def __init__(
        self, turn_id: int, live_bridge,
        synth_fn: Callable[[str], tuple[Optional[bytes], str]],
        stream_synth_fn: Optional[Callable[[str, Callable[[], bool]], tuple[Optional[bytes], str, bool]]] = None,
        *, prefetch_size: int = 2, stream_first_only: bool = False,
    ) -> None:
        self.turn_id = int(turn_id)
        self._lb = live_bridge
        self._synth_fn = synth_fn
        self._stream_synth_fn = stream_synth_fn
        self._stream_first_only = bool(stream_first_only)
        self._first_done_ev = threading.Event()
        self._q: queue.Queue = queue.Queue()
        self._ready_q: queue.Queue = queue.Queue(maxsize=max(1, int(prefetch_size)))
        self._lock = threading.Lock()
        self._wavs: list[bytes] = []
        self._enqueued = 0
        self._failed = False
        self._started = False
        self._finished = False
        self._done_ev = threading.Event()

    def _ensure_started_locked(self) -> None:
        if self._started:
            return
        self._started = True
        if callable(self._stream_synth_fn) and not self._stream_first_only:
            threading.Thread(target=self._run_stream_mode, name="dfy-live-synth", daemon=True).start()
        else:
            if not callable(self._stream_synth_fn):
                self._first_done_ev.set()
            threading.Thread(target=self._run_producer, name="dfy-live-prefetch", daemon=True).start()
            threading.Thread(target=self._run_consumer, name="dfy-live-play", daemon=True).start()

    def enqueue(self, sentences: list[str]) -> int:
        added = 0
        with self._lock:
            if self._finished:
                return 0
            for s in sentences or []:
                txt = (s or "").strip()
                if not txt:
                    continue
                self._enqueued += 1
                self._q.put(txt)
                added += 1
            if added > 0:
                self._ensure_started_locked()
        return added

    def finish(self, tail_sentences: Optional[list[str]] = None) -> None:
        with self._lock:
            if self._finished:
                return
            for s in tail_sentences or []:
                txt = (s or "").strip()
                if not txt:
                    continue
                self._enqueued += 1
                self._q.put(txt)
            self._finished = True
            if self._enqueued == 0 and not self._started:
                self._done_ev.set()
                return
            self._ensure_started_locked()
            self._q.put(None)

    def _mark_failed(self) -> None:
        with self._lock:
            self._failed = True

    def _put_ready(self, item) -> bool:
        while not self._lb.is_stale(self.turn_id):
            try:
                self._ready_q.put(item, timeout=PORT_CHECK * 0.05)
                return True
            except queue.Full:
                continue
        return False

    def _stream_first_sentence(self, item: str) -> None:
        """首句走流式直通播放，播放期间后台预取线程已同步合成第 2 句。"""
        try:
            if self._lb.is_stale(self.turn_id):
                self._mark_failed()
                return
            wav, err, played = None, "", False
            try:
                res = self._stream_synth_fn(item, lambda: bool(self._lb.is_stale(self.turn_id)))
                if isinstance(res, tuple) and len(res) >= 3:
                    wav, err = res[0], str(res[1] or "")
                    played = bool(res[2]) and not err and bool(wav)
            except Exception:
                wav, err, played = None, "stream_synth_error", False
            if self._lb.is_stale(self.turn_id):
                self._mark_failed()
                return
            if not played and (err or not wav):
                try:
                    wav, err = self._synth_fn(item)
                except Exception:
                    wav, err = None, "synth_error"
            if self._lb.is_stale(self.turn_id) or err or not wav:
                self._mark_failed()
                return
            wb = bytes(wav)
            with self._lock:
                self._wavs.insert(0, wb)
            if not played:
                try:
                    self._lb.submit_synthesized_wav(self.turn_id, wb)
                except Exception:
                    pass
        finally:
            self._first_done_ev.set()

    def _run_producer(self) -> None:
        """后台预取线程：首句流式直通的同时并发预取后续句子，填入有界预取队列。"""
        first_dispatched = False
        try:
            while True:
                item = self._q.get()
                if item is None:
                    break
                if self._lb.is_stale(self.turn_id):
                    self._mark_failed()
                    break
                if not first_dispatched and self._stream_first_only and callable(self._stream_synth_fn):
                    first_dispatched = True
                    threading.Thread(
                        target=self._stream_first_sentence, args=(item,),
                        name="dfy-live-first", daemon=True,
                    ).start()
                    continue
                try:
                    wav, err = self._synth_fn(item)
                except Exception:
                    wav, err = None, "synth_error"
                if self._lb.is_stale(self.turn_id):
                    self._mark_failed()
                    break
                if err or not wav:
                    self._mark_failed()
                    continue
                if not self._put_ready(bytes(wav)):
                    self._mark_failed()
                    break
        finally:
            if not first_dispatched:
                self._first_done_ev.set()
            try:
                self._ready_q.put(None, timeout=PORT_CHECK)
            except queue.Full:
                pass

    def _run_consumer(self) -> None:
        """播放消费线程：等首句流式结束后，从预取队列零等待取出后续已合成 WAV 送入 live_bridge。"""
        try:
            self._first_done_ev.wait()
            while True:
                wav_bytes = self._ready_q.get()
                if wav_bytes is None:
                    return
                if self._lb.is_stale(self.turn_id):
                    return self._mark_failed()
                with self._lock:
                    self._wavs.append(wav_bytes)
                try:
                    self._lb.submit_synthesized_wav(self.turn_id, wav_bytes)
                except Exception:
                    pass
        finally:
            self._done_ev.set()

    def _run_stream_mode(self) -> None:
        try:
            while True:
                item = self._q.get()
                if item is None:
                    return
                if self._lb.is_stale(self.turn_id):
                    return self._mark_failed()
                wav, err, already_played = None, "", False
                try:
                    res = self._stream_synth_fn(item, lambda: bool(self._lb.is_stale(self.turn_id)))
                    if isinstance(res, tuple) and len(res) >= 3:
                        wav, err = res[0], str(res[1] or "")
                        already_played = bool(res[2]) and not err and bool(wav)
                except Exception:
                    wav, err, already_played = None, "stream_synth_error", False
                if self._lb.is_stale(self.turn_id):
                    return self._mark_failed()
                if not already_played and (err or not wav):
                    try:
                        wav, err = self._synth_fn(item)
                    except Exception:
                        wav, err = None, "synth_error"
                if self._lb.is_stale(self.turn_id):
                    return self._mark_failed()
                if err or not wav:
                    self._mark_failed()
                    continue
                wav_bytes = bytes(wav)
                with self._lock:
                    self._wavs.append(wav_bytes)
                if not already_played:
                    try:
                        self._lb.submit_synthesized_wav(self.turn_id, wav_bytes)
                    except Exception:
                        pass
        finally:
            self._done_ev.set()

    def wait_and_collect(self, timeout: float = PROC_SHORT) -> tuple[bytes, bool]:
        """等待本轮全部分句合成完毕，返回 (拼接后完整 WAV, 是否完整无错且未过期)。"""
        from petcore.voice.live_playback import concat_wav_chunks

        if not self._done_ev.wait(timeout=timeout):
            return b"", False
        with self._lock:
            ok = (
                not self._failed
                and self._enqueued > 0
                and len(self._wavs) == self._enqueued
                and not self._lb.is_stale(self.turn_id)
            )
            chunks = list(self._wavs) if ok else []
        if not ok:
            return b"", False
        return concat_wav_chunks(chunks), True


__all__ = ["LiveTurnSynthWorker", "stream_fish_to_player"]
