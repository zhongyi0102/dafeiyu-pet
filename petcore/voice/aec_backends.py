# -*- coding: utf-8 -*-
"""aec_backends.py — WebRTC 原生 AEC 后端与块级向量化 NumPy NLMS 降级后端（纯 Python，零 Qt）。"""
from __future__ import annotations

import math

import numpy as np

WEBRTC_FRAME_SAMPLES = 160  # 10ms @ 16kHz
_NLMS_DTD_BLOCK = 64
_NLMS_VEC_BLOCK = 8
_DTD_HANGOVER_SAMPLES = 1024


def _sliding_window_energies(ref_window: np.ndarray, filter_len: int) -> np.ndarray:
    """用 float64 前缀和 O(N) 计算每个长度 L 滑窗的能量 ||x_i||^2。"""
    sq = ref_window.astype(np.float64)
    sq *= sq
    cs = np.empty(sq.size + 1, dtype=np.float64)
    cs[0] = 0.0
    np.cumsum(sq, out=cs[1:])
    return np.maximum(cs[filter_len:] - cs[:-filter_len], 0.0)


class WebRtcAecBackend:
    """基于 pywebrtc-audio 的工业级 WebRTC AEC3 后端（固定 10ms / 160 采样 @ 16kHz 分帧）。"""

    name = "webrtc"

    def __init__(self, sample_rate: int = 16000, *, stream_delay_ms: int = 0) -> None:
        if int(sample_rate) != 16000:
            raise ValueError("WebRtcAecBackend requires 16000Hz sample_rate")
        import pywebrtc_audio

        self._sample_rate = 16000
        self._frame_len = WEBRTC_FRAME_SAMPLES
        self._ec = pywebrtc_audio.EchoCanceller(sample_rate=16000)
        if stream_delay_ms > 0 and hasattr(self._ec, "stream_delay_ms"):
            try:
                self._ec.stream_delay_ms = int(stream_delay_ms)
            except Exception:
                pass
        self._mic_carry = np.empty(0, dtype=np.int16)
        self._ref_carry = np.empty(0, dtype=np.int16)
        self._out_buf = np.empty(0, dtype=np.int16)
        self._double_talk_active = False

    @property
    def double_talk_active(self) -> bool:
        return self._double_talk_active

    def reset(self) -> None:
        try:
            self._ec.reset()
        except Exception:
            pass
        self._mic_carry = np.empty(0, dtype=np.int16)
        self._ref_carry = np.empty(0, dtype=np.int16)
        self._out_buf = np.empty(0, dtype=np.int16)
        self._double_talk_active = False

    def process_frame(self, mic_f32: np.ndarray, ref_f32: np.ndarray) -> np.ndarray:
        """按 160 采样（10ms）分帧送入 WebRTC AEC3，返回与 mic_f32 等长的 float32 干净信号。"""
        n = int(mic_f32.size)
        if n <= 0:
            return np.empty(0, dtype=np.float32)

        mic_i16 = np.clip(np.rint(mic_f32 * 32768.0), -32768.0, 32767.0).astype(np.int16)
        ref_i16 = np.clip(np.rint(ref_f32 * 32768.0), -32768.0, 32767.0).astype(np.int16)

        mic_all = np.concatenate((self._mic_carry, mic_i16)) if self._mic_carry.size else mic_i16
        ref_all = np.concatenate((self._ref_carry, ref_i16)) if self._ref_carry.size else ref_i16

        usable = min(mic_all.size, ref_all.size)
        n_blocks = usable // self._frame_len
        if n_blocks > 0:
            outs = []
            for i in range(n_blocks):
                s = i * self._frame_len
                e = s + self._frame_len
                m_blk = np.ascontiguousarray(mic_all[s:e], dtype=np.int16)
                r_blk = np.ascontiguousarray(ref_all[s:e], dtype=np.int16)
                try:
                    cleaned = self._ec.process(m_blk, r_blk)
                    outs.append(np.asarray(cleaned, dtype=np.int16).reshape(-1))
                except Exception:
                    outs.append(m_blk)
            produced = np.concatenate(outs)
            self._out_buf = np.concatenate((self._out_buf, produced)) if self._out_buf.size else produced
            consumed = n_blocks * self._frame_len
            self._mic_carry = mic_all[consumed:].copy()
            self._ref_carry = ref_all[consumed:].copy()
        else:
            self._mic_carry = mic_all.copy()
            self._ref_carry = ref_all.copy()

        if self._out_buf.size >= n:
            out_i16 = self._out_buf[:n]
            self._out_buf = self._out_buf[n:].copy()
        else:
            pad = n - self._out_buf.size
            out_i16 = np.concatenate((mic_i16[:pad], self._out_buf))
            self._out_buf = np.empty(0, dtype=np.int16)

        out_f32 = out_i16.astype(np.float32) * (1.0 / 32768.0)
        d_en = float(np.dot(mic_f32, mic_f32))
        e_en = float(np.dot(out_f32, out_f32))
        self._double_talk_active = bool(d_en > 1e-6 and e_en > 0.25 * d_en)
        return out_f32


class NumpyVecNlmsBackend:
    """块级向量化 NumPy NLMS + Geigel/相关性双讲检测降级后端（无逐采样 Python 循环）。"""

    name = "nlms"

    def __init__(
        self,
        *,
        filter_len: int = 256,
        step_size: float = 0.35,
        eps: float = 1e-6,
        geigel_threshold: float = 0.85,
    ) -> None:
        self._filter_len = int(filter_len)
        self._step_size = float(step_size)
        self._eps = float(max(eps, 1e-12))
        self._geigel_threshold = float(max(geigel_threshold, 0.1))
        self._weights = np.zeros(self._filter_len, dtype=np.float32)
        self._ref_history = np.zeros(max(0, self._filter_len - 1), dtype=np.float32)
        self._erle_smooth = 1.0
        self._converged = False
        self._dtd_hangover = 0
        self._double_talk_active = False

    @property
    def double_talk_active(self) -> bool:
        return self._double_talk_active

    @property
    def ref_history(self) -> np.ndarray:
        return self._ref_history

    def reset(self) -> None:
        self._weights.fill(0.0)
        self._ref_history.fill(0.0)
        self._erle_smooth = 1.0
        self._converged = False
        self._dtd_hangover = 0
        self._double_talk_active = False

    def _detect_double_talk(
        self, d_blk: np.ndarray, y_blk: np.ndarray, e_blk: np.ndarray, x_span: np.ndarray,
    ) -> bool:
        n_blk = int(d_blk.size)
        geigel_hit = float(np.max(np.abs(d_blk))) > self._geigel_threshold * (float(np.max(np.abs(x_span))) + 1e-4)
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
            self._dtd_hangover = _DTD_HANGOVER_SAMPLES
            self._double_talk_active = True
            return True
        if self._dtd_hangover > 0:
            self._dtd_hangover = max(0, self._dtd_hangover - n_blk)
            self._double_talk_active = True
            return True
        self._double_talk_active = False
        return False

    def _adapt_vectorized_block(
        self, X_blk: np.ndarray, d_blk: np.ndarray, inv_scales: np.ndarray,
    ) -> np.ndarray:
        """块级向量化 NLMS：以小块矩阵乘替代逐采样 Python for 循环，大幅降低 CPU 占用。"""
        n_blk = int(d_blk.size)
        w = self._weights
        out = np.empty(n_blk, dtype=np.float32)
        for s in range(0, n_blk, _NLMS_VEC_BLOCK):
            e = min(s + _NLMS_VEC_BLOCK, n_blk)
            Xb = X_blk[s:e]
            eb = d_blk[s:e] - (Xb @ w)
            out[s:e] = eb
            # 块级归一化梯度更新（按块长缩放保证收敛稳定性）
            step_vec = (eb * inv_scales[s:e]) / float(e - s)
            w += Xb.T @ step_vec
        return out

    def _update_erle_tracker(self, d_blk: np.ndarray, e_blk: np.ndarray) -> None:
        d_en = float(np.dot(d_blk, d_blk))
        if d_en < 1e-7:
            return
        e_en = float(np.dot(e_blk, e_blk))
        inst_erle = (d_en + self._eps) / (e_en + self._eps)
        self._erle_smooth = 0.85 * self._erle_smooth + 0.15 * min(inst_erle, 100.0)
        if self._erle_smooth >= 4.0:
            self._converged = True

    def process_frame(self, mic_f32: np.ndarray, ref_f32: np.ndarray) -> np.ndarray:
        L = self._filter_len
        n_samples = int(mic_f32.size)
        if n_samples <= 0:
            return np.empty(0, dtype=np.float32)
        if ref_f32.size < n_samples:
            ref_aligned = np.zeros(n_samples, dtype=np.float32)
            if ref_f32.size > 0:
                ref_aligned[: ref_f32.size] = ref_f32
        elif ref_f32.size > n_samples:
            ref_aligned = ref_f32[:n_samples]
        else:
            ref_aligned = ref_f32
        ref_window = np.concatenate((self._ref_history, ref_aligned)) if L > 1 else ref_aligned
        if L > 1:
            self._ref_history = ref_window[-(L - 1) :].copy()

        X = np.lib.stride_tricks.sliding_window_view(ref_window, L)
        energies = _sliding_window_energies(ref_window, L)
        # 块更新有效步长增益补偿，保持与逐采样 NLMS 同等收敛速度
        eff_mu = min(1.85, self._step_size * 4.0)
        inv_scales = (eff_mu / (energies + self._eps)).astype(np.float32)

        out = np.empty(n_samples, dtype=np.float32)
        w = self._weights
        for start in range(0, n_samples, _NLMS_DTD_BLOCK):
            end = min(start + _NLMS_DTD_BLOCK, n_samples)
            X_blk = X[start:end]
            d_blk = mic_f32[start:end]
            y_blk = X_blk @ w
            e_blk = d_blk - y_blk
            if self._detect_double_talk(d_blk, y_blk, e_blk, ref_window[start : end + L - 1]):
                out[start:end] = e_blk
            else:
                adapted = self._adapt_vectorized_block(X_blk, d_blk, inv_scales[start:end])
                out[start:end] = adapted
                self._update_erle_tracker(d_blk, adapted)
        return out


__all__ = ["NumpyVecNlmsBackend", "WEBRTC_FRAME_SAMPLES", "WebRtcAecBackend"]
