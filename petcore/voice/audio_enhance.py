# -*- coding: utf-8 -*-
"""audio_enhance.py — GTCRN 神经语音降噪前端（sherpa-onnx 内置 OfflineSpeechDenoiser，无 Qt 依赖）。"""
from __future__ import annotations

import math
import os
from threading import Lock

from petcore.voice.voice_input_rules import preprocess_asr_samples

__all__ = [
    "default_gtcrn_path",
    "load_gtcrn_denoiser",
    "denoise_asr_samples",
    "reset_denoiser_cache",
]

_CACHE_LOCK = Lock()
_DENOISER_CACHE: dict[tuple[str, int], object | None] = {}


def _repo_root() -> str:
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.dirname(os.path.dirname(here))


def default_gtcrn_path() -> str:
    """默认 GTCRN 模型路径：<repo>/voice-server/models/asr/gtcrn_simple.onnx。"""
    return os.path.join(_repo_root(), "voice-server", "models", "asr", "gtcrn_simple.onnx")


def reset_denoiser_cache() -> None:
    """清空已缓存的 GTCRN 降噪实例（主要供测试使用）。"""
    with _CACHE_LOCK:
        _DENOISER_CACHE.clear()


def load_gtcrn_denoiser(model_path: str = "", num_threads: int = 2):
    """懒加载并缓存 sherpa-onnx OfflineSpeechDenoiser（GTCRN）；缺失或失败返回 None。"""
    path = model_path or default_gtcrn_path()
    if not path or not os.path.isfile(path):
        return None
    key = (os.path.abspath(path), max(1, int(num_threads or 1)))
    with _CACHE_LOCK:
        if key in _DENOISER_CACHE:
            return _DENOISER_CACHE[key]
    try:
        import sherpa_onnx

        gtcrn_cfg = sherpa_onnx.OfflineSpeechDenoiserGtcrnModelConfig(model=path)
        model_cfg = sherpa_onnx.OfflineSpeechDenoiserModelConfig(
            gtcrn=gtcrn_cfg,
            num_threads=key[1],
            provider="cpu",
        )
        cfg = sherpa_onnx.OfflineSpeechDenoiserConfig(model=model_cfg)
        denoiser = sherpa_onnx.OfflineSpeechDenoiser(cfg)
    except Exception:
        denoiser = None
    with _CACHE_LOCK:
        _DENOISER_CACHE[key] = denoiser
    return denoiser


def _gentle_agc(samples: list[float]) -> list[float]:
    """降噪后轻柔 AGC：放大轻声语音并做软限幅，不放大纯静音。"""
    n = len(samples)
    if n == 0:
        return []
    rms = math.sqrt(sum(v * v for v in samples) / float(n))
    if 0.002 < rms < 0.12:
        gain = min(10.0, 0.12 / rms)
        return [max(-0.92, min(0.92, v * gain)) for v in samples]
    return [max(-0.98, min(0.98, v)) for v in samples]


def denoise_asr_samples(
    samples,
    sample_rate: int = 16000,
    *,
    enabled: bool = True,
    model_path: str = "",
    denoiser=None,
) -> list[float]:
    """对 ASR 音频运行 GTCRN 神经降噪 + 轻柔 AGC；不可用或禁用时回退 80Hz HP + AGC。"""
    xs = [float(v) for v in samples]
    if not xs:
        return []
    sr = int(sample_rate or 16000)
    if sr <= 0:
        sr = 16000
    if not enabled:
        return preprocess_asr_samples(xs, sr)
    dn = denoiser if denoiser is not None else load_gtcrn_denoiser(model_path)
    if dn is None:
        return preprocess_asr_samples(xs, sr)
    try:
        res = dn(xs, sr)
        raw_out = getattr(res, "samples", res)
        out = [float(v) for v in raw_out]
        if not out:
            return preprocess_asr_samples(xs, sr)
    except Exception:
        return preprocess_asr_samples(xs, sr)
    return _gentle_agc(out)
