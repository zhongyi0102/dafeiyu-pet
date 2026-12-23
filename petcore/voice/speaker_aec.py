# -*- coding: utf-8 -*-
"""speaker_aec.py — PC 扬声器声学回声消除门面（WebRTC 原生 AEC 优先 + 向量化 NLMS 降级）。

纯 Python + numpy / 标准库（可选 pywebrtc-audio），**禁止导入 PySide6/Qt**。
"""
from __future__ import annotations

from collections import deque
import math
import threading

import numpy as np

from petcore.voice.aec_backends import (
    NumpyVecNlmsBackend,
    WEBRTC_FRAME_SAMPLES,
    WebRtcAecBackend,
)

DEFAULT_SAMPLE_RATE = 16000
DEFAULT_FILTER_LEN = 256
DEFAULT_STEP_SIZE = 0.35
DEFAULT_EPS = 1e-6
DEFAULT_MAX_REF_SECONDS = 1.5
DEFAULT_REF_RMS_THRESHOLD = 1e-4
DEFAULT_SUBBLOCK_SIZE = 64
DEFAULT_GEIGEL_THRESHOLD = 0.85
DEFAULT_DTD_HANGOVER_SAMPLES = 1024


def _pcm16_to_float32(raw: bytes) -> np.ndarray:
    """将 s16le 字节串转为 [-1.0, 1.0) float32 数组。"""
    n_bytes = len(raw) - (len(raw) % 2)
    if n_bytes <= 0:
        return np.empty(0, dtype=np.float32)
    return np.frombuffer(raw, dtype="<i2", count=n_bytes // 2).astype(np.float32) * (1.0 / 32768.0)


def _float32_to_pcm16(samples: np.ndarray) -> bytes:
    """将 float32 数组限幅并量化为 s16le 字节串。"""
    if samples.size == 0:
        return b""
    return np.clip(np.rint(samples * 32768.0), -32768.0, 32767.0).astype("<i2").tobytes()


def resample_float32(samples: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    """纯 numpy 线性插值重采样（float32 1D）。"""
    n_in = int(samples.size)
    if n_in == 0 or src_rate == dst_rate or src_rate <= 0 or dst_rate <= 0:
        return samples.astype(np.float32, copy=False)
    out_len = max(1, int(round(n_in * float(dst_rate) / float(src_rate))))
    if n_in == 1:
        return np.full(out_len, float(samples[0]), dtype=np.float32)
    step = float(src_rate) / float(dst_rate)
    idx_new = np.clip(np.arange(out_len, dtype=np.float64) * step, 0.0, float(n_in - 1))
    idx_old = np.arange(n_in, dtype=np.float64)
    return np.interp(idx_new, idx_old, samples).astype(np.float32)


class SpeakerReferenceAEC:
    """扬声器参考回声消除器：默认优先 WebRTC AEC3，缺依赖或异常时自动无感降级向量化 NLMS。"""

    def __init__(
        self,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        filter_len: int = DEFAULT_FILTER_LEN,
        step_size: float = DEFAULT_STEP_SIZE,
        eps: float = DEFAULT_EPS,
        max_ref_seconds: float = DEFAULT_MAX_REF_SECONDS,
        ref_rms_threshold: float = DEFAULT_REF_RMS_THRESHOLD,
        geigel_threshold: float = DEFAULT_GEIGEL_THRESHOLD,
        *,
        backend: str = "auto",
    ) -> None:
        if sample_rate <= 0:
            raise ValueError("sample_rate must be positive")
        if filter_len <= 0:
            raise ValueError("filter_len must be positive")
        if not (0.0 < step_size < 2.0):
            raise ValueError("step_size must be in (0, 2)")

        self._sample_rate = int(sample_rate)
        self._filter_len = int(filter_len)
        self._step_size = float(step_size)
        self._eps = float(max(eps, 1e-12))
        self._max_ref_samples = max(
            self._filter_len,
            int(round(self._sample_rate * float(max_ref_seconds))),
        )
        self._ref_rms_threshold = float(max(ref_rms_threshold, 0.0))
        self._geigel_threshold = float(max(geigel_threshold, 0.1))

        self._lock = threading.Lock()
        self._ref_fifo: deque[np.ndarray] = deque()
        self._ref_fifo_len = 0
        self._recent_ref_tail = np.zeros(max(1, self._filter_len - 1), dtype=np.float32)
        self._backend = self._init_backend(backend)

    def _init_backend(self, backend: str):
        mode = str(backend or "auto").strip().lower()
        if mode not in ("auto", "webrtc", "nlms"):
            raise ValueError("backend must be 'auto', 'webrtc', or 'nlms'")
        if mode in ("auto", "webrtc") and self._sample_rate == 16000:
            try:
                return WebRtcAecBackend(sample_rate=self._sample_rate)
            except Exception:
                pass
        return NumpyVecNlmsBackend(
            filter_len=self._filter_len,
            step_size=self._step_size,
            eps=self._eps,
            geigel_threshold=self._geigel_threshold,
        )

    @property
    def backend_name(self) -> str:
        return str(getattr(self._backend, "name", "nlms"))

    @property
    def sample_rate(self) -> int:
        return self._sample_rate

    @property
    def filter_len(self) -> int:
        return self._filter_len

    @property
    def step_size(self) -> float:
        return self._step_size

    @property
    def eps(self) -> float:
        return self._eps

    @property
    def buffered_reference_samples(self) -> int:
        with self._lock:
            return self._ref_fifo_len

    @property
    def double_talk_active(self) -> bool:
        with self._lock:
            return bool(self._backend.double_talk_active)

    def reset(self) -> None:
        """清空滤波器状态与参考 FIFO。"""
        with self._lock:
            self._ref_fifo.clear()
            self._ref_fifo_len = 0
            self._recent_ref_tail.fill(0.0)
            self._backend.reset()

    def feed_reference_pcm16(self, pcm: bytes, sample_rate: int = DEFAULT_SAMPLE_RATE) -> None:
        """将扬声器参考音频（s16le 单声道）重采样到目标采样率并写入 FIFO。"""
        if not pcm:
            return
        raw = bytes(pcm)
        if len(raw) < 2:
            return
        samples = _pcm16_to_float32(raw)
        if samples.size == 0:
            return
        src_sr = int(sample_rate) if sample_rate and int(sample_rate) > 0 else self._sample_rate
        if src_sr != self._sample_rate:
            samples = resample_float32(samples, src_sr, self._sample_rate)
        if samples.size == 0:
            return
        with self._lock:
            self._ref_fifo.append(samples)
            self._ref_fifo_len += int(samples.size)
            self._trim_fifo_locked()

    def _trim_fifo_locked(self) -> None:
        excess = self._ref_fifo_len - self._max_ref_samples
        while excess > 0 and self._ref_fifo:
            head = self._ref_fifo[0]
            if head.size <= excess:
                self._ref_fifo.popleft()
                self._ref_fifo_len -= int(head.size)
                excess -= int(head.size)
            else:
                self._ref_fifo[0] = head[excess:]
                self._ref_fifo_len -= excess
                excess = 0

    def _pop_reference_locked(self, n_samples: int) -> tuple[np.ndarray, bool]:
        if self._ref_fifo_len <= 0:
            return np.zeros(n_samples, dtype=np.float32), False
        out = np.zeros(n_samples, dtype=np.float32)
        filled = 0
        while filled < n_samples and self._ref_fifo:
            head = self._ref_fifo[0]
            need = n_samples - filled
            if head.size <= need:
                out[filled : filled + head.size] = head
                filled += int(head.size)
                self._ref_fifo.popleft()
                self._ref_fifo_len -= int(head.size)
            else:
                out[filled : filled + need] = head[:need]
                self._ref_fifo[0] = head[need:]
                self._ref_fifo_len -= need
                filled += need
        return out, True

    def cancel_echo_pcm16(self, mic_pcm: bytes) -> tuple[bytes, float]:
        """对麦克风 s16le 音频执行回声消除，返回 ``(cleaned_pcm16, erle_db)``。"""
        if not mic_pcm:
            return b"", 0.0
        raw = bytes(mic_pcm)
        if len(raw) < 2:
            return raw, 0.0
        n_samples = len(raw) // 2

        with self._lock:
            ref_frame, had_fifo = self._pop_reference_locked(n_samples)
            if not had_fifo:
                hist_en = float(np.dot(self._recent_ref_tail, self._recent_ref_tail))
                if hist_en <= (self._ref_rms_threshold ** 2) * max(1, self._recent_ref_tail.size):
                    return raw, 0.0

            ref_span = np.concatenate((self._recent_ref_tail, ref_frame))
            self._recent_ref_tail = ref_span[-self._recent_ref_tail.size :].copy()
            ref_rms = math.sqrt(float(np.dot(ref_span, ref_span)) / float(ref_span.size))
            if ref_rms < self._ref_rms_threshold:
                return raw, 0.0

            d = _pcm16_to_float32(raw)
            out = self._backend.process_frame(d, ref_frame)

            d_en = float(np.dot(d, d))
            e_en = float(np.dot(out, out))
            if d_en < 1e-10:
                erle_db = 0.0
            else:
                raw_db = 10.0 * math.log10((d_en + self._eps) / (e_en + self._eps))
                erle_db = max(0.0, min(60.0, raw_db))

        cleaned = _float32_to_pcm16(out)
        if len(raw) % 2:
            cleaned += raw[-1:]
        return cleaned, float(erle_db)


__all__ = [
    "DEFAULT_DTD_HANGOVER_SAMPLES",
    "DEFAULT_EPS",
    "DEFAULT_FILTER_LEN",
    "DEFAULT_GEIGEL_THRESHOLD",
    "DEFAULT_MAX_REF_SECONDS",
    "DEFAULT_REF_RMS_THRESHOLD",
    "DEFAULT_SAMPLE_RATE",
    "DEFAULT_STEP_SIZE",
    "DEFAULT_SUBBLOCK_SIZE",
    "NumpyVecNlmsBackend",
    "SpeakerReferenceAEC",
    "WEBRTC_FRAME_SAMPLES",
    "WebRtcAecBackend",
    "resample_float32",
]
