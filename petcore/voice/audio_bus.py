# -*- coding: utf-8 -*-
"""audio_bus.py — 统一常驻内存 PCM 输出总线 + 打断前滚缓冲 + 尾音回声保护（纯 Python，零 Qt）。"""
from __future__ import annotations

import io
import math
import os
import queue
import threading
import time
import wave
from typing import Callable, Iterable

import numpy as np

from petcore.voice.night_mode import effective_voice_volume

DEFAULT_FADE_MS: float = 20.0
DEFAULT_TARGET_RMS_DBFS: float = -18.0
DEFAULT_TARGET_RMS: float = float(10.0 ** (DEFAULT_TARGET_RMS_DBFS / 20.0))
_MAX_GAIN: float = 3.0
_MIN_GAIN: float = 0.35
_SOFT_LIMIT_CEILING: float = 0.92
_CLOSE_JOIN_SEC: float = 1.0


def _is_test_mode() -> bool:
    return os.environ.get("DFY_TEST_MODE") == "1"


def cosine_fade_in(samples: np.ndarray, fade_samples: int) -> np.ndarray:
    arr = np.asarray(samples, dtype=np.float32).copy()
    n = min(int(fade_samples), arr.shape[0])
    if n <= 1:
        return arr
    ramp = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, n, dtype=np.float32)))
    if arr.ndim == 2:
        arr[:n, :] *= ramp[:, None]
    else:
        arr[:n] *= ramp
    return arr


def cosine_fade_out(samples: np.ndarray, fade_samples: int) -> np.ndarray:
    arr = np.asarray(samples, dtype=np.float32).copy()
    n = min(int(fade_samples), arr.shape[0])
    if n <= 1:
        return arr
    ramp = 0.5 * (1.0 + np.cos(np.linspace(0.0, math.pi, n, dtype=np.float32)))
    if arr.ndim == 2:
        arr[-n:, :] *= ramp[:, None]
    else:
        arr[-n:] *= ramp
    return arr


def apply_fade_pcm16(
    pcm16: bytes, sample_rate: int, channels: int = 1, *, fade_in_ms: float = 0.0, fade_out_ms: float = 0.0,
) -> bytes:
    if not pcm16:
        return b""
    ch = max(1, int(channels or 1))
    usable = len(pcm16) - (len(pcm16) % (ch * 2))
    if usable <= 0:
        return b""
    arr = np.frombuffer(pcm16[:usable], dtype="<i2").astype(np.float32) / 32768.0
    if ch > 1:
        arr = arr.reshape(-1, ch)
    if fade_in_ms > 0.0:
        arr = cosine_fade_in(arr, int(round(sample_rate * fade_in_ms / 1000.0)))
    if fade_out_ms > 0.0:
        arr = cosine_fade_out(arr, int(round(sample_rate * fade_out_ms / 1000.0)))
    return np.round(np.clip(arr, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()


def _active_rms_float32(samples: np.ndarray, sample_rate: int) -> float:
    if samples.size == 0:
        return 0.0
    mono = np.mean(samples, axis=1) if samples.ndim == 2 else samples.reshape(-1)
    win = min(mono.size, max(1, int(sample_rate * 0.020)))
    sq = mono * mono
    if win > 1:
        env = np.sqrt(np.convolve(sq, np.ones(win, dtype=np.float32) / float(win), mode="same") + 1e-12)
    else:
        env = np.sqrt(sq + 1e-12)
    thr = max(0.008, float(np.percentile(env, 85)) * 0.15)
    mask = env > thr
    return float(np.sqrt(np.mean(env[mask] ** 2))) if np.any(mask) else float(np.sqrt(np.mean(sq)))


def soft_limit_tanh(samples: np.ndarray, ceiling: float = _SOFT_LIMIT_CEILING) -> np.ndarray:
    arr = np.asarray(samples, dtype=np.float32)
    if arr.size == 0:
        return arr
    ceil = max(0.5, min(0.99, float(ceiling)))
    return (np.tanh(arr / ceil) * ceil).astype(np.float32)


def normalize_master_float32(
    samples: np.ndarray, sample_rate: int, *, target_rms: float = DEFAULT_TARGET_RMS, volume_scale: float = 1.0,
) -> np.ndarray:
    arr = np.asarray(samples, dtype=np.float32)
    if arr.size == 0:
        return arr
    vol = max(0.0, min(1.5, float(volume_scale)))
    if vol <= 1e-5:
        return np.zeros_like(arr, dtype=np.float32)
    gain = 1.0
    if target_rms > 1e-4:
        cur = _active_rms_float32(arr, sample_rate)
        if cur > 1e-5:
            gain = max(_MIN_GAIN, min(_MAX_GAIN, float(target_rms) / cur))
    return soft_limit_tanh(arr * float(gain * vol))


def normalize_master_pcm16(
    pcm16: bytes, sample_rate: int, channels: int = 1, *,
    target_rms: float = DEFAULT_TARGET_RMS, volume_scale: float = 1.0,
    fade_in_ms: float = DEFAULT_FADE_MS, fade_out_ms: float = DEFAULT_FADE_MS,
) -> bytes:
    if not pcm16:
        return b""
    ch = max(1, int(channels or 1))
    usable = len(pcm16) - (len(pcm16) % (ch * 2))
    if usable <= 0:
        return b""
    arr = np.frombuffer(pcm16[:usable], dtype="<i2").astype(np.float32) / 32768.0
    if ch > 1:
        arr = arr.reshape(-1, ch)
    arr = normalize_master_float32(arr, sample_rate, target_rms=target_rms, volume_scale=volume_scale)
    if fade_in_ms > 0.0:
        arr = cosine_fade_in(arr, int(round(sample_rate * fade_in_ms / 1000.0)))
    if fade_out_ms > 0.0:
        arr = cosine_fade_out(arr, int(round(sample_rate * fade_out_ms / 1000.0)))
    return np.round(np.clip(arr, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()


def decode_wav_pcm16(wav_bytes: bytes) -> tuple[bytes, int, int] | None:
    if not wav_bytes or len(wav_bytes) < 44:
        return None
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            ch, sw, sr = int(wf.getnchannels() or 1), int(wf.getsampwidth() or 2), int(wf.getframerate() or 0)
            raw = wf.readframes(wf.getnframes())
        return (raw, sr, ch) if (sr > 0 and sw == 2 and raw) else None
    except Exception:
        return None


class BargeInPrerollBuffer:
    """线程安全的 AEC 后置 clean_pcm 环形缓冲（默认 400ms 容量，打断回吐最后 320ms）。"""

    def __init__(
        self, *, sample_rate: int = 16000, channels: int = 1, sample_width: int = 2,
        capacity_ms: float = 400.0, preroll_ms: float = 320.0,
    ) -> None:
        self._sr = max(8000, int(sample_rate))
        self._ch = max(1, int(channels))
        self._sw = max(1, int(sample_width))
        self._frame_bytes = self._ch * self._sw
        self._capacity_ms = max(20.0, float(capacity_ms))
        self._preroll_ms = max(10.0, min(self._capacity_ms, float(preroll_ms)))
        self._capacity_bytes = self._ms_to_bytes(self._capacity_ms)
        self._buf = bytearray()
        self._lock = threading.Lock()

    def _ms_to_bytes(self, ms: float) -> int:
        frames = int(round(self._sr * max(0.0, float(ms)) / 1000.0))
        return max(self._frame_bytes, frames * self._frame_bytes)

    @property
    def sample_rate(self) -> int:
        return self._sr

    @property
    def capacity_ms(self) -> float:
        return self._capacity_ms

    @property
    def preroll_ms(self) -> float:
        return self._preroll_ms

    def push(self, clean_pcm: bytes) -> None:
        if not clean_pcm:
            return
        usable = len(clean_pcm) - (len(clean_pcm) % self._frame_bytes)
        if usable <= 0:
            return
        with self._lock:
            self._buf.extend(clean_pcm[:usable])
            overflow = len(self._buf) - self._capacity_bytes
            if overflow > 0:
                overflow -= overflow % self._frame_bytes
                del self._buf[:overflow]

    def peek_preroll(self, ms: float | None = None) -> bytes:
        want = self._ms_to_bytes(self._preroll_ms if ms is None else ms)
        with self._lock:
            if not self._buf:
                return b""
            return bytes(self._buf[-want:]) if len(self._buf) > want else bytes(self._buf)

    def pop_preroll(self, ms: float | None = None) -> bytes:
        want = self._ms_to_bytes(self._preroll_ms if ms is None else ms)
        with self._lock:
            if not self._buf:
                return b""
            out = bytes(self._buf[-want:]) if len(self._buf) > want else bytes(self._buf)
            self._buf.clear()
            return out

    def clear(self) -> None:
        with self._lock:
            self._buf.clear()

    def buffered_bytes(self) -> int:
        with self._lock:
            return len(self._buf)

    def buffered_ms(self) -> float:
        with self._lock:
            frames = len(self._buf) / float(self._frame_bytes)
        return (frames / float(self._sr)) * 1000.0


class TailEchoGuard:
    """TTS 结束 200ms 内返回 +0.15 VAD 阈值抬升，抑制尾音回声误触发。"""

    def __init__(
        self, *, guard_ms: float = 200.0, vad_boost: float = 0.15,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._guard_sec = max(0.0, float(guard_ms) / 1000.0)
        self._vad_boost = max(0.0, float(vad_boost))
        self._clock = clock or time.monotonic
        self._tts_active = False
        self._tts_end_ts: float | None = None
        self._lock = threading.Lock()

    @property
    def guard_ms(self) -> float:
        return self._guard_sec * 1000.0

    @property
    def vad_boost(self) -> float:
        return self._vad_boost

    def mark_tts_start(self, now: float | None = None) -> None:
        del now
        with self._lock:
            self._tts_active = True
            self._tts_end_ts = None

    def mark_tts_end(self, now: float | None = None) -> None:
        ts = self._clock() if now is None else float(now)
        with self._lock:
            self._tts_active = False
            self._tts_end_ts = ts

    def reset(self) -> None:
        with self._lock:
            self._tts_active = False
            self._tts_end_ts = None

    def is_active(self, now: float | None = None) -> bool:
        ts = self._clock() if now is None else float(now)
        with self._lock:
            if self._tts_active or self._tts_end_ts is None:
                return False
            elapsed = ts - self._tts_end_ts
            return 0.0 <= elapsed < self._guard_sec

    def vad_threshold_boost(self, now: float | None = None) -> float:
        return self._vad_boost if self.is_active(now=now) else 0.0

    def effective_threshold(self, base_threshold: float, now: float | None = None) -> float:
        return max(0.0, min(0.99, float(base_threshold) + self.vad_threshold_boost(now=now)))


class _PlayJob:
    __slots__ = (
        "job_id", "pcm_iter", "sample_rate", "channels", "volume", "cfg",
        "total_bytes", "normalize", "fade_ms", "done_ev", "ok",
    )

    def __init__(
        self, job_id: int, pcm_iter: Iterable[bytes], sample_rate: int, channels: int,
        volume: int, cfg: dict | None, total_bytes: int = 0,
        normalize: bool = True, fade_ms: float = DEFAULT_FADE_MS,
    ) -> None:
        self.job_id = job_id
        self.pcm_iter = pcm_iter
        self.sample_rate = max(8000, int(sample_rate))
        self.channels = max(1, int(channels))
        self.volume = int(volume)
        self.cfg = cfg
        self.total_bytes = max(0, int(total_bytes))
        self.normalize = bool(normalize)
        self.fade_ms = max(0.0, float(fade_ms))
        self.done_ev = threading.Event()
        self.ok = False


class UnifiedAudioBus:
    """统一常驻内存 PCM 输出总线（单一后台线程维护 RawOutputStream，防反复开关爆音）。"""

    def __init__(
        self, *, cfg_getter: Callable[[], dict] | None = None, sd_module=None,
        idle_close_sec: float = 2.0, block_ms: float = 20.0,
        fade_ms: float = DEFAULT_FADE_MS, target_rms: float = DEFAULT_TARGET_RMS,
    ) -> None:
        self._cfg_getter = cfg_getter
        self._sd_module = sd_module
        self._idle_close_sec = max(0.05, float(idle_close_sec))
        self._block_ms = max(10.0, float(block_ms))
        self._fade_ms = max(0.0, float(fade_ms))
        self._target_rms = float(target_rms)
        self._lock = threading.Lock()
        self._queue: queue.Queue[_PlayJob | None] = queue.Queue()
        self._worker: threading.Thread | None = None
        self._job_seq = 0
        self._active_job_id = 0
        self._stop_req_id = 0
        self._stop_fade_ms = self._fade_ms
        self._playing = False
        self._paused = False
        self._pause_ev = threading.Event()
        self._pause_ev.set()
        self._played_bytes = 0
        self._total_bytes = 0
        self._pcm_observer: Callable[[bytes, int], None] | None = None
        self._stream = None
        self._stream_fmt: tuple[int, int] | None = None
        self._tail_guard = TailEchoGuard()

    @property
    def tail_guard(self) -> TailEchoGuard:
        return self._tail_guard

    def set_pcm_observer(self, callback: Callable[[bytes, int], None] | None) -> None:
        with self._lock:
            self._pcm_observer = callback if callable(callback) else None

    def _notify_observer(self, pcm16: bytes, sample_rate: int) -> None:
        obs = self._pcm_observer
        if obs is not None and pcm16:
            try:
                obs(pcm16, sample_rate)
            except Exception:
                pass

    def _get_sd(self):
        if self._sd_module is not None:
            return self._sd_module
        try:
            import sounddevice as sd
            self._sd_module = sd
            return sd
        except Exception:
            return None

    def _resolve_volume_scale(self, volume: int | None, cfg: dict | None) -> float:
        c = cfg
        if c is None and callable(self._cfg_getter):
            try:
                c = self._cfg_getter()
            except Exception:
                c = None
        raw = volume if volume is not None else (c.get("volume", 80) if isinstance(c, dict) else 80)
        return max(0.0, min(1.0, effective_voice_volume(raw, c) / 100.0))

    def _ensure_worker(self) -> None:
        with self._lock:
            if self._worker is not None and self._worker.is_alive():
                return
            self._worker = threading.Thread(target=self._worker_loop, daemon=True, name="dfy-audio-bus")
            self._worker.start()

    def _close_stream(self) -> None:
        st, self._stream, self._stream_fmt = self._stream, None, None
        if st is None:
            return
        for m in ("stop", "close"):
            fn = getattr(st, m, None)
            if callable(fn):
                try:
                    fn()
                except Exception:
                    pass

    def _ensure_stream(self, sample_rate: int, channels: int):
        fmt = (sample_rate, channels)
        if self._stream is not None and self._stream_fmt == fmt:
            return self._stream
        self._close_stream()
        sd = self._get_sd()
        if sd is None:
            return None
        blocksize = max(128, int(round(sample_rate * self._block_ms / 1000.0)))
        try:
            st = sd.RawOutputStream(samplerate=sample_rate, channels=channels, dtype="int16", blocksize=blocksize)
            for m in ("start", "__enter__"):
                fn = getattr(st, m, None)
                if callable(fn):
                    fn()
                    break
            self._stream, self._stream_fmt = st, fmt
            return st
        except Exception:
            self._stream = self._stream_fmt = None
            return None

    def _worker_loop(self) -> None:
        while True:
            try:
                job = self._queue.get(timeout=self._idle_close_sec)
            except queue.Empty:
                self._close_stream()
                continue
            if job is None:
                self._close_stream()
                return
            try:
                self._run_job(job)
            finally:
                job.done_ev.set()

    def _is_job_cancelled(self, job_id: int) -> bool:
        with self._lock:
            return self._stop_req_id >= job_id

    def _run_job(self, job: _PlayJob) -> None:
        if self._is_job_cancelled(job.job_id):
            return
        st = self._ensure_stream(job.sample_rate, job.channels)
        if st is None:
            return
        vol_scale = self._resolve_volume_scale(job.volume, job.cfg)
        frame_bytes = job.channels * 2
        block_bytes = max(128, int(round(job.sample_rate * self._block_ms / 1000.0))) * frame_bytes
        with self._lock:
            self._active_job_id, self._playing = job.job_id, True
            self._played_bytes, self._total_bytes = 0, job.total_bytes
        self._tail_guard.mark_tts_start()

        wrote_any, first_block, pending, carry = False, True, bytearray(), b""
        try:
            for chunk in job.pcm_iter:
                if self._is_job_cancelled(job.job_id):
                    break
                if not chunk:
                    continue
                data = carry + bytes(chunk)
                rem = len(data) % frame_bytes
                carry, data = (data[-rem:], data[:-rem]) if rem else (b"", data)
                if not data:
                    continue
                pending.extend(data)
                while len(pending) >= block_bytes:
                    self._pause_ev.wait()
                    if self._is_job_cancelled(job.job_id):
                        break
                    blk = self._prepare_block(
                        bytes(pending[:block_bytes]), job.sample_rate, job.channels, vol_scale,
                        normalize=job.normalize, fade_in_ms=job.fade_ms if first_block else 0.0, fade_out_ms=0.0,
                    )
                    del pending[:block_bytes]
                    first_block = False
                    st.write(blk)
                    self._notify_observer(blk, job.sample_rate)
                    wrote_any = True
                    with self._lock:
                        self._played_bytes += len(blk)
            if pending and not self._is_job_cancelled(job.job_id):
                self._pause_ev.wait()
                blk = self._prepare_block(
                    bytes(pending), job.sample_rate, job.channels, vol_scale,
                    normalize=job.normalize, fade_in_ms=job.fade_ms if first_block else 0.0, fade_out_ms=job.fade_ms,
                )
                st.write(blk)
                self._notify_observer(blk, job.sample_rate)
                wrote_any = True
                with self._lock:
                    self._played_bytes += len(blk)
            elif wrote_any and self._is_job_cancelled(job.job_id):
                fade_frames = max(64, int(round(job.sample_rate * max(5.0, self._stop_fade_ms) / 1000.0)))
                st.write(b"\x00" * (fade_frames * frame_bytes))
            job.ok = wrote_any
        except Exception:
            self._close_stream()
            job.ok = False
        finally:
            with self._lock:
                if self._active_job_id == job.job_id:
                    self._playing = False
            self._tail_guard.mark_tts_end()

    def _prepare_block(
        self, pcm16: bytes, sample_rate: int, channels: int, vol_scale: float, *,
        normalize: bool, fade_in_ms: float, fade_out_ms: float,
    ) -> bytes:
        if normalize:
            return normalize_master_pcm16(
                pcm16, sample_rate, channels, target_rms=self._target_rms,
                volume_scale=vol_scale, fade_in_ms=fade_in_ms, fade_out_ms=fade_out_ms,
            )
        arr = np.frombuffer(pcm16, dtype="<i2").astype(np.float32) / 32768.0
        if channels > 1:
            arr = arr.reshape(-1, channels)
        arr = soft_limit_tanh(arr * float(vol_scale))
        if fade_in_ms > 0.0:
            arr = cosine_fade_in(arr, int(round(sample_rate * fade_in_ms / 1000.0)))
        if fade_out_ms > 0.0:
            arr = cosine_fade_out(arr, int(round(sample_rate * fade_out_ms / 1000.0)))
        return np.round(np.clip(arr, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()

    def _enqueue_job(self, job: _PlayJob, *, interrupt: bool = True, block: bool = False) -> bool:
        if _is_test_mode():
            return False
        if interrupt:
            self.stop(fade_ms=self._fade_ms)
        with self._lock:
            self._job_seq += 1
            job.job_id = self._job_seq
        self._ensure_worker()
        self._queue.put(job)
        if block:
            job.done_ev.wait()
            return bool(job.ok)
        return True

    def play_pcm(
        self, pcm16: bytes, sample_rate: int, *, channels: int = 1, volume: int | None = None,
        cfg: dict | None = None, normalize: bool = True, interrupt: bool = True, block: bool = False,
    ) -> bool:
        if not pcm16 or _is_test_mode():
            return False
        vol_scale = self._resolve_volume_scale(volume, cfg)
        prepared = normalize_master_pcm16(
            pcm16, sample_rate, channels, target_rms=self._target_rms if normalize else 0.0,
            volume_scale=vol_scale, fade_in_ms=self._fade_ms, fade_out_ms=self._fade_ms,
        )
        if not prepared:
            return False
        job = _PlayJob(
            0, (prepared,), sample_rate, channels, 100, {"night_whisper_auto": False},
            total_bytes=len(prepared), normalize=False, fade_ms=0.0,
        )
        return self._enqueue_job(job, interrupt=interrupt, block=block)

    def play_wav_bytes(
        self, wav_bytes: bytes, *, volume: int | None = None, cfg: dict | None = None,
        normalize: bool = True, interrupt: bool = True, block: bool = False,
    ) -> bool:
        decoded = decode_wav_pcm16(wav_bytes)
        if decoded is None:
            return False
        pcm, sr, ch = decoded
        return self.play_pcm(
            pcm, sr, channels=ch, volume=volume, cfg=cfg,
            normalize=normalize, interrupt=interrupt, block=block,
        )

    def play_pcm_stream(
        self, pcm_iter: Iterable[bytes], sample_rate: int, *, channels: int = 1,
        volume: int | None = None, cfg: dict | None = None, normalize: bool = False,
        interrupt: bool = True, block: bool = True,
    ) -> bool:
        if _is_test_mode():
            return False
        job = _PlayJob(
            0, pcm_iter, sample_rate, channels, 80 if volume is None else int(volume),
            cfg, total_bytes=0, normalize=normalize, fade_ms=self._fade_ms,
        )
        return self._enqueue_job(job, interrupt=interrupt, block=block)

    def stop(self, fade_ms: float | None = None) -> bool:
        with self._lock:
            was = self._playing
            self._stop_req_id = max(self._stop_req_id, self._job_seq)
            self._stop_fade_ms = self._fade_ms if fade_ms is None else max(0.0, float(fade_ms))
            self._paused = False
        self._pause_ev.set()
        while True:
            try:
                old = self._queue.get_nowait()
                if old is not None:
                    old.done_ev.set()
            except queue.Empty:
                break
        return was

    def pause(self) -> bool:
        with self._lock:
            if not self._playing or self._paused:
                return False
            self._paused = True
            self._pause_ev.clear()
            return True

    def resume(self) -> bool:
        with self._lock:
            if not self._paused:
                return False
            self._paused = False
            self._pause_ev.set()
            return True

    def is_playing(self) -> bool:
        with self._lock:
            return bool(self._playing and not self._paused)

    def is_paused(self) -> bool:
        with self._lock:
            return bool(self._paused)

    def state(self) -> str:
        with self._lock:
            return "paused" if self._paused else ("playing" if self._playing else "stopped")

    def played_ratio(self) -> float:
        with self._lock:
            return 0.0 if self._total_bytes <= 0 else max(0.0, min(1.0, self._played_bytes / float(self._total_bytes)))

    def close(self) -> None:
        self.stop(fade_ms=0.0)
        with self._lock:
            worker, self._worker = self._worker, None
        if worker is not None and worker.is_alive():
            self._queue.put(None)
            worker.join(timeout=_CLOSE_JOIN_SEC)
        self._close_stream()


_BUS_LOCK = threading.Lock()
_DEFAULT_BUS: UnifiedAudioBus | None = None


def get_audio_bus() -> UnifiedAudioBus:
    global _DEFAULT_BUS
    with _BUS_LOCK:
        if _DEFAULT_BUS is None:
            _DEFAULT_BUS = UnifiedAudioBus()
        return _DEFAULT_BUS


__all__ = [
    "BargeInPrerollBuffer", "DEFAULT_FADE_MS", "DEFAULT_TARGET_RMS", "DEFAULT_TARGET_RMS_DBFS",
    "TailEchoGuard", "UnifiedAudioBus", "apply_fade_pcm16", "cosine_fade_in", "cosine_fade_out",
    "decode_wav_pcm16", "get_audio_bus", "normalize_master_float32", "normalize_master_pcm16",
    "soft_limit_tanh",
]
