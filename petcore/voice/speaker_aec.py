# -*- coding: utf-8 -*-
"""speaker_aec.py — 轻量级 PC 扬声器声学回声消除（NLMS + Double-Talk Detector）。

纯 Python + numpy / 标准库，**禁止导入 PySide6/Qt**（可在任意音频线程/无 GUI 环境运行）。

核心流程：
  1. ``feed_reference_pcm16(pcm, sample_rate)``：把远端 TTS/扬声器播放的 16-bit LE
     单声道 PCM 重采样到 16kHz float32 并写入线程安全 FIFO（上限 1.5s，防内存增长）。
  2. ``cancel_echo_pcm16(mic_pcm)``：
     - 无活跃参考音频（或参考能量近似静音）时，零延迟/零失真原样透传并返回 ``erle_db=0.0``；
     - 参考活跃时，用子块 Geigel + 能量/相关性双讲检测（DTD）保护近端人声，
       非双讲段执行精确逐采样 Normalized LMS（NLMS）自适应估计并减去回声；
     - 返回 ``(cleaned_s16le_bytes, erle_db)``。
  3. ``reset()``：清空滤波器权重、参考延迟线与 FIFO 状态。
"""
from collections import deque
import math
import threading

import numpy as np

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
    scaled = np.rint(samples * 32768.0)
    return np.clip(scaled, -32768.0, 32767.0).astype("<i2").tobytes()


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


def _sliding_window_energies(ref_window: np.ndarray, filter_len: int) -> np.ndarray:
    """用 float64 前缀和 O(N) 计算每个长度 L 滑窗的能量 ||x_i||^2。"""
    sq = ref_window.astype(np.float64)
    sq *= sq
    cs = np.empty(sq.size + 1, dtype=np.float64)
    cs[0] = 0.0
    np.cumsum(sq, out=cs[1:])
    energies = cs[filter_len:] - cs[:-filter_len]
    return np.maximum(energies, 0.0)


class SpeakerReferenceAEC:
    """基于 NLMS + Double-Talk Detector 的轻量级扬声器回声消除器。

    工作格式固定为 16kHz 单声道 s16le（``sample_rate`` 可配置，默认 16000）。
    ``weights`` 按时间正序存储（``weights[-1]`` 对应 0 延迟，``weights[-1-k]`` 对应 k 采样延迟），
    以便与 ``sliding_window_view`` 的 C 连续切片直接做 ``np.dot``，避免每步反向拷贝。
    """

    def __init__(
        self,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        filter_len: int = DEFAULT_FILTER_LEN,
        step_size: float = DEFAULT_STEP_SIZE,
        eps: float = DEFAULT_EPS,
        max_ref_seconds: float = DEFAULT_MAX_REF_SECONDS,
        ref_rms_threshold: float = DEFAULT_REF_RMS_THRESHOLD,
        geigel_threshold: float = DEFAULT_GEIGEL_THRESHOLD,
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
        self._weights = np.zeros(self._filter_len, dtype=np.float32)
        self._ref_history = np.zeros(max(0, self._filter_len - 1), dtype=np.float32)
        self._ref_fifo: deque[np.ndarray] = deque()
        self._ref_fifo_len = 0

        self._erle_smooth = 1.0
        self._converged = False
        self._dtd_hangover = 0
        self._double_talk_active = False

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
            return self._double_talk_active

    def reset(self) -> None:
        """清空滤波器权重、参考缓冲与双讲检测状态。"""
        with self._lock:
            self._weights.fill(0.0)
            self._ref_history.fill(0.0)
            self._ref_fifo.clear()
            self._ref_fifo_len = 0
            self._erle_smooth = 1.0
            self._converged = False
            self._dtd_hangover = 0
            self._double_talk_active = False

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
        """保持参考 FIFO 总长度不超过 max_ref_samples（丢弃最旧样本）。"""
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
        """从 FIFO 取出 n_samples 个参考样本，不足部分补零。返回 (frame, had_fifo_data)。"""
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

    def _detect_double_talk_locked(
        self,
        d_blk: np.ndarray,
        y_blk: np.ndarray,
        e_blk: np.ndarray,
        x_span: np.ndarray,
    ) -> bool:
        """Geigel + 归一化互相关/能量比双讲检测，带 hangover 防止词间抖动。"""
        n_blk = int(d_blk.size)
        d_peak = float(np.max(np.abs(d_blk)))
        x_peak = float(np.max(np.abs(x_span)))
        geigel_hit = d_peak > self._geigel_threshold * (x_peak + 1e-4)

        energy_hit = False
        if self._converged:
            d_en = float(np.dot(d_blk, d_blk))
            y_en = float(np.dot(y_blk, y_blk))
            e_en = float(np.dot(e_blk, e_blk))
            if d_en > 1e-7 and y_en > 1e-8:
                corr = float(np.dot(d_blk, y_blk)) / (math.sqrt(d_en * y_en) + self._eps)
                if corr < 0.78 or e_en > 0.35 * d_en:
                    energy_hit = True
            elif d_en > 1e-6 and y_en <= 1e-8:
                energy_hit = True

        if geigel_hit or energy_hit:
            self._dtd_hangover = DEFAULT_DTD_HANGOVER_SAMPLES
            self._double_talk_active = True
            return True

        if self._dtd_hangover > 0:
            self._dtd_hangover = max(0, self._dtd_hangover - n_blk)
            self._double_talk_active = True
            return True

        self._double_talk_active = False
        return False

    def _adapt_subblock_locked(
        self,
        X_blk: np.ndarray,
        d_blk: np.ndarray,
        inv_scales: np.ndarray,
    ) -> np.ndarray:
        """在单个子块上执行逐采样 NLMS 并返回残差。"""
        n_blk = int(d_blk.size)
        w = self._weights
        out = np.empty(n_blk, dtype=np.float32)
        d_list = d_blk.tolist()
        s_list = inv_scales.tolist()
        for i in range(n_blk):
            xi = X_blk[i]
            ei = d_list[i] - float(np.dot(w, xi))
            out[i] = ei
            w += (ei * s_list[i]) * xi
        return out

    def _update_erle_tracker_locked(self, d_blk: np.ndarray, e_blk: np.ndarray) -> None:
        """平滑跟踪回声抑制比，用于在收敛后启用能量/相关性 DTD。"""
        d_en = float(np.dot(d_blk, d_blk))
        if d_en < 1e-7:
            return
        e_en = float(np.dot(e_blk, e_blk))
        inst_erle = (d_en + self._eps) / (e_en + self._eps)
        self._erle_smooth = 0.85 * self._erle_smooth + 0.15 * min(inst_erle, 100.0)
        if self._erle_smooth >= 4.0:
            self._converged = True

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
                hist_en = float(np.dot(self._ref_history, self._ref_history))
                if hist_en <= (self._ref_rms_threshold ** 2) * max(1, self._ref_history.size):
                    self._double_talk_active = False
                    return raw, 0.0

            L = self._filter_len
            ref_window = (
                np.concatenate((self._ref_history, ref_frame))
                if L > 1
                else ref_frame
            )
            if L > 1:
                self._ref_history = ref_window[-(L - 1) :].copy()

            ref_rms = math.sqrt(float(np.dot(ref_window, ref_window)) / float(ref_window.size))
            if ref_rms < self._ref_rms_threshold:
                self._double_talk_active = False
                return raw, 0.0

            d = _pcm16_to_float32(raw)
            X = np.lib.stride_tricks.sliding_window_view(ref_window, L)
            energies = _sliding_window_energies(ref_window, L)
            inv_scales = (self._step_size / (energies + self._eps)).astype(np.float32)

            out = np.empty(n_samples, dtype=np.float32)
            w = self._weights
            for start in range(0, n_samples, DEFAULT_SUBBLOCK_SIZE):
                end = min(start + DEFAULT_SUBBLOCK_SIZE, n_samples)
                X_blk = X[start:end]
                d_blk = d[start:end]
                y_blk = X_blk @ w
                e_blk = d_blk - y_blk

                if self._detect_double_talk_locked(
                    d_blk, y_blk, e_blk, ref_window[start : end + L - 1]
                ):
                    out[start:end] = e_blk
                else:
                    adapted_e = self._adapt_subblock_locked(
                        X_blk, d_blk, inv_scales[start:end]
                    )
                    out[start:end] = adapted_e
                    self._update_erle_tracker_locked(d_blk, adapted_e)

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
