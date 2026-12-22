# -*- coding: utf-8 -*-
"""smart_turn.py — Pipecat smart-turn-v3 音频原生中文话轮结束检测（纯 numpy + onnxruntime，无 Qt 依赖）。"""
from __future__ import annotations

import math
import os
from functools import lru_cache

import numpy as np

__all__ = [
    "SmartTurnDetector",
    "default_smart_turn_path",
    "extract_whisper_mel",
]

SAMPLE_RATE = 16000
WINDOW_SEC = 8
MAX_SAMPLES = SAMPLE_RATE * WINDOW_SEC  # 128000
N_FFT = 400
HOP_LENGTH = 160
N_MELS = 80
N_FRAMES = 800


def _repo_root() -> str:
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.dirname(os.path.dirname(here))


def default_smart_turn_path() -> str:
    """默认 smart-turn-v3 ONNX 模型路径：<repo>/voice-server/models/asr/smart_turn_v3.onnx。"""
    return os.path.join(_repo_root(), "voice-server", "models", "asr", "smart_turn_v3.onnx")


def _hz_to_mel_slaney(freqs: np.ndarray) -> np.ndarray:
    f_min = 0.0
    f_sp = 200.0 / 3.0
    mels = (freqs - f_min) / f_sp
    min_log_hz = 1000.0
    min_log_mel = (min_log_hz - f_min) / f_sp
    logstep = math.log(6.4) / 27.0
    above = freqs >= min_log_hz
    mels = np.where(above, min_log_mel + np.log(np.maximum(freqs, min_log_hz) / min_log_hz) / logstep, mels)
    return mels


def _mel_to_hz_slaney(mels: np.ndarray) -> np.ndarray:
    f_min = 0.0
    f_sp = 200.0 / 3.0
    freqs = f_min + f_sp * mels
    min_log_hz = 1000.0
    min_log_mel = (min_log_hz - f_min) / f_sp
    logstep = math.log(6.4) / 27.0
    above = mels >= min_log_mel
    freqs = np.where(above, min_log_hz * np.exp(logstep * (mels - min_log_mel)), freqs)
    return freqs


@lru_cache(maxsize=2)
def _whisper_mel_filters(sr: int = SAMPLE_RATE, n_fft: int = N_FFT, n_mels: int = N_MELS) -> np.ndarray:
    """构造与 WhisperFeatureExtractor 一致的 Slaney 80-bin Mel 滤波器组，形状 (80, 201)。"""
    n_freqs = n_fft // 2 + 1
    fft_freqs = np.linspace(0.0, sr / 2.0, n_freqs, dtype=np.float64)
    min_mel = float(_hz_to_mel_slaney(np.array([0.0]))[0])
    max_mel = float(_hz_to_mel_slaney(np.array([sr / 2.0]))[0])
    mel_pts = np.linspace(min_mel, max_mel, n_mels + 2, dtype=np.float64)
    hz_pts = _mel_to_hz_slaney(mel_pts)
    fdiff = np.diff(hz_pts)
    ramps = hz_pts[:, None] - fft_freqs[None, :]
    weights = np.zeros((n_mels, n_freqs), dtype=np.float64)
    for i in range(n_mels):
        lower = -ramps[i] / fdiff[i]
        upper = ramps[i + 2] / fdiff[i + 1]
        weights[i] = np.maximum(0.0, np.minimum(lower, upper))
    enorm = 2.0 / (hz_pts[2 : n_mels + 2] - hz_pts[:n_mels])
    weights *= enorm[:, None]
    return weights.astype(np.float32)


@lru_cache(maxsize=2)
def _periodic_hann(n_fft: int = N_FFT) -> np.ndarray:
    n = np.arange(n_fft, dtype=np.float64)
    return (0.5 - 0.5 * np.cos(2.0 * math.pi * n / float(n_fft))).astype(np.float32)


def _resample_to_16k(arr: np.ndarray, sample_rate: int) -> np.ndarray:
    sr = int(sample_rate or SAMPLE_RATE)
    if sr <= 0 or sr == SAMPLE_RATE or arr.size == 0:
        return arr
    new_len = max(1, int(round(arr.size * float(SAMPLE_RATE) / float(sr))))
    xp = np.linspace(0.0, 1.0, arr.size, dtype=np.float64)
    x = np.linspace(0.0, 1.0, new_len, dtype=np.float64)
    return np.interp(x, xp, arr).astype(np.float32)


def extract_whisper_mel(samples, sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    """将 16kHz 音频转为 smart-turn-v3 所需的 Whisper 80-bin log-mel 特征 (1, 80, 800)。"""
    arr = np.asarray(samples, dtype=np.float32).reshape(-1)
    if sample_rate != SAMPLE_RATE and arr.size > 0:
        arr = _resample_to_16k(arr, sample_rate)
    if arr.size > MAX_SAMPLES:
        arr = arr[-MAX_SAMPLES:]
    elif arr.size < MAX_SAMPLES:
        pad = MAX_SAMPLES - arr.size
        arr = np.pad(arr, (pad, 0), mode="constant", constant_values=0.0)
    var = float(np.var(arr))
    if var > 1e-12:
        arr = (arr - float(np.mean(arr))) / math.sqrt(var + 1e-7)
    padded = np.pad(arr, (N_FFT // 2, N_FFT // 2), mode="reflect")
    frames = np.lib.stride_tricks.sliding_window_view(padded, N_FFT)[::HOP_LENGTH][:N_FRAMES]
    windowed = frames * _periodic_hann(N_FFT)
    power = np.abs(np.fft.rfft(windowed, axis=-1)) ** 2
    mel = _whisper_mel_filters(SAMPLE_RATE, N_FFT, N_MELS) @ power.T
    log_mel = np.log10(np.maximum(mel, 1e-10))
    log_mel = np.maximum(log_mel, float(log_mel.max()) - 8.0)
    log_mel = (log_mel + 4.0) / 4.0
    return log_mel[np.newaxis, :, :].astype(np.float32)


class SmartTurnDetector:
    """Pipecat smart-turn-v3 ONNX 话轮结束概率检测器（CPU < 80ms）。"""

    def __init__(
        self,
        model_path: str = "",
        *,
        threshold: float = 0.50,
        num_threads: int = 1,
        session=None,
    ) -> None:
        self.model_path = model_path or default_smart_turn_path()
        self.threshold = float(threshold)
        self.num_threads = max(1, int(num_threads or 1))
        self._session = session
        self._input_name = "input_features"
        self._load_attempted = session is not None
        if session is not None:
            try:
                inputs = session.get_inputs()
                if inputs:
                    self._input_name = inputs[0].name
            except Exception:
                self._input_name = "input_features"

    def _ensure_session(self):
        if self._load_attempted:
            return self._session
        self._load_attempted = True
        if not self.model_path or not os.path.isfile(self.model_path):
            return None
        try:
            import onnxruntime as ort

            so = ort.SessionOptions()
            so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
            so.inter_op_num_threads = 1
            so.intra_op_num_threads = self.num_threads
            so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            sess = ort.InferenceSession(
                self.model_path,
                sess_options=so,
                providers=["CPUExecutionProvider"],
            )
            inputs = sess.get_inputs()
            if inputs:
                self._input_name = inputs[0].name
            self._session = sess
        except Exception:
            self._session = None
        return self._session

    def available(self) -> bool:
        return self._ensure_session() is not None

    def predict_complete_prob(self, samples_f32, sample_rate: int = SAMPLE_RATE) -> float:
        """预测当前语音段已说完的概率（0.0..1.0）；模型不可用时安全回退 1.0。"""
        sess = self._ensure_session()
        if sess is None:
            return 1.0
        try:
            feats = extract_whisper_mel(samples_f32, sample_rate=sample_rate)
            outputs = sess.run(None, {self._input_name: feats})
            prob = float(np.asarray(outputs[0]).reshape(-1)[0])
            if math.isnan(prob) or math.isinf(prob):
                return 1.0
            return max(0.0, min(1.0, prob))
        except Exception:
            return 1.0

    def is_complete(self, samples_f32, sample_rate: int = SAMPLE_RATE) -> bool:
        return self.predict_complete_prob(samples_f32, sample_rate=sample_rate) >= self.threshold


def should_hold_turn(turn_detector, samples, sample_rate: int, threshold: float) -> bool:
    """调用注入或默认的 turn_detector，判定是否未说完（需暂缓收句）；异常时安全返回 False。"""
    if not turn_detector:
        return False
    try:
        fn = getattr(turn_detector, "predict_complete_prob", None)
        prob = fn(samples, sample_rate=int(sample_rate)) if callable(fn) else turn_detector(samples)
        p = float(prob)
        if math.isnan(p) or math.isinf(p):
            return False
        return max(0.0, min(1.0, p)) < max(0.0, min(1.0, float(threshold)))
    except Exception:
        return False
