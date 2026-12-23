# -*- coding: utf-8 -*-
"""cover_f0.py — 翻唱专用 F0 定调与音域规划（纯逻辑零 Qt）。

优化点：
  - 优先使用本地 RMVPE（抗伴奏残留/混响的歌唱基频提取，`rvc-src/assets/rmvpe/rmvpe.pt`）；
    缺模型或失败时回退 librosa.pyin（浊音门控）→ yin。
  - 定调以李诗雅真实歌唱锚点（MIDI 58 / ~233Hz，参考 222~238Hz）为中心：
    安全区间内贴近锚点不升降调；明显偏高副歌小幅降调（≤3 半音）贴回本声。
"""
from __future__ import annotations

import os
import sys

import numpy as np

# 李诗雅真实歌唱参考基频约 222-233Hz（MIDI 57.4~58），以此为中心避免高调到失真区
AUTO_PITCH_SAFE_LOW_MIDI = 52.0
AUTO_PITCH_TARGET_CENTER_MIDI = 58.0
AUTO_PITCH_SAFE_HIGH_MIDI = 73.0
AUTO_PITCH_MAX_BACKING_SHIFT = 3

_RMVPE_MODEL_CACHE = {}


def _rmvpe_model_path():
    """定位本地 RMVPE 权重（优先环境变量，其次仓库内 rvc-src 自带权重）。"""
    env_p = (os.environ.get("DFY_RMVPE_MODEL") or os.environ.get("RVC_RMVPE_MODEL") or "").strip()
    if env_p and os.path.isfile(env_p):
        return env_p
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    cand = os.path.join(root, "voice-server", "src", "rvc-src", "assets", "rmvpe", "rmvpe.pt")
    return cand if os.path.isfile(cand) else ""


def _load_rmvpe(model_path):
    """懒加载并缓存 CPU RMVPE 实例；失败返回 None。"""
    if model_path in _RMVPE_MODEL_CACHE:
        return _RMVPE_MODEL_CACHE[model_path]
    rvc_src = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(model_path))))
    added = False
    if rvc_src and rvc_src not in sys.path:
        sys.path.insert(0, rvc_src)
        added = True
    try:
        from infer.rmvpe import RMVPE
    finally:
        if added and rvc_src in sys.path:
            sys.path.remove(rvc_src)
    model = RMVPE(model_path, is_half=False, device="cpu")
    _RMVPE_MODEL_CACHE[model_path] = model
    return model


def _read_mono_16k(vocals_path):
    """读取 WAV 并转单声道 16kHz，中心截取最多 45 秒控制耗时；失败返回空数组。"""
    from petcore.voice.cover_dsp import _read_wav_np

    arr, sr = _read_wav_np(vocals_path)
    mono = arr.mean(axis=1).astype(np.float32)
    if mono.size < 1000:
        return np.zeros(0, dtype=np.float32)
    if sr != 16000 and mono.size > 64:
        try:
            from scipy.signal import resample_poly
            from math import gcd
            g = max(1, gcd(16000, int(sr)))
            mono = resample_poly(mono, 16000 // g, int(sr) // g).astype(np.float32)
        except Exception:
            import librosa
            mono = librosa.resample(mono, orig_sr=float(sr), target_sr=16000.0).astype(np.float32)
    max_n = 16000 * 45
    if mono.size > max_n:
        mid = mono.size // 2
        mono = mono[mid - max_n // 2:mid + max_n // 2]
    return mono


def _detect_f0_stats_rmvpe(vocals_path):
    """RMVPE 提取 F0；返回 (p10_midi, p50_midi, p92_midi, med_hz)，不可用返回 None。"""
    model_path = _rmvpe_model_path()
    if not model_path:
        return None
    mono = _read_mono_16k(vocals_path)
    if mono.size < 16000:
        return None
    import torch

    from petcore.voice.cover_dsp import _median_filter_1d

    model = _load_rmvpe(model_path)
    f0 = model.infer_from_audio(torch.from_numpy(mono).float().unsqueeze(0), thred=0.03)
    f0 = np.asarray(f0, dtype=np.float32)
    if f0.size < 10:
        return None
    # 帧能量门控（RMVPE 帧移 160，即 10ms）
    n_frames = f0.size
    usable = (mono.size // 160) * 160
    rms = np.sqrt(np.mean(mono[:usable].reshape(-1, 160) ** 2, axis=1) + 1e-12)
    n = min(n_frames, rms.size)
    f0, rms = f0[:n], rms[:n]
    rms_thr = max(0.015, float(np.percentile(rms, 60)) * 0.5)
    active = (rms > rms_thr) & (f0 >= 70.0) & (f0 <= 1100.0)
    if int(np.sum(active)) < 10:
        return None
    f0_clean = _median_filter_1d(f0[active].astype(np.float32), size=5)
    f0_clean = np.clip(f0_clean, 70.0, 1100.0)
    midi = 69.0 + 12.0 * np.log2(f0_clean / 440.0)
    return (
        float(np.percentile(midi, 10)),
        float(np.percentile(midi, 50)),
        float(np.percentile(midi, 92)),
        float(np.median(f0_clean)),
    )


def _detect_f0_stats_librosa(vocals_path):
    """librosa.pyin（优先）→ yin 兜底；失败返回全 0。"""
    import librosa

    from petcore.voice.cover_dsp import _median_filter_1d

    mono = _read_mono_16k(vocals_path)
    if mono.size < 16000:
        return 0.0, 0.0, 0.0, 0.0
    sr = 16000
    voiced_flag = None
    f0 = None
    try:
        f0, voiced_flag, _vprob = librosa.pyin(
            mono, fmin=65.0, fmax=1050.0, sr=sr,
            frame_length=2048, hop_length=512,
        )
        f0 = np.asarray(f0, dtype=np.float32)
        voiced_flag = np.asarray(voiced_flag, dtype=bool)
    except Exception:
        f0 = None
    if f0 is None or not np.any(np.isfinite(f0)):
        f0 = librosa.yin(
            mono, fmin=70.0, fmax=820.0, sr=sr,
            frame_length=2048, hop_length=512,
        )
        voiced_flag = None
    rms = librosa.feature.rms(y=mono, frame_length=2048, hop_length=512)[0]
    n = min(len(f0), len(rms))
    f0, rms = f0[:n], rms[:n]
    if voiced_flag is not None:
        voiced_flag = voiced_flag[:n]
    rms_thr = max(0.015, float(np.percentile(rms, 60)) * 0.5)
    finite = np.isfinite(f0)
    active = (rms > rms_thr) & finite & (f0 >= 70.0) & (f0 <= 1040.0)
    if voiced_flag is not None:
        active = active & voiced_flag
    if int(np.sum(active)) < 10:
        return 0.0, 0.0, 0.0, 0.0
    f0_clean = _median_filter_1d(f0[active].astype(np.float32), size=5)
    f0_clean = np.clip(f0_clean, 70.0, 1040.0)
    midi = 69.0 + 12.0 * np.log2(f0_clean / 440.0)
    return (
        float(np.percentile(midi, 10)),
        float(np.percentile(midi, 50)),
        float(np.percentile(midi, 92)),
        float(np.median(f0_clean)),
    )


def detect_f0_stats(vocals_path, log_fn=None):
    """估算活跃段基频统计，返回 (p10_midi, p50_midi, p92_midi, med_hz)，失败返回全 0。"""
    try:
        res = _detect_f0_stats_rmvpe(vocals_path)
        if res is not None and res[3] > 0.0:
            return res
    except Exception as ex:
        if log_fn:
            log_fn("[翻唱] RMVPE 检频跳过，回退 librosa: %s" % ex)
    try:
        return _detect_f0_stats_librosa(vocals_path)
    except Exception as ex:
        if log_fn:
            log_fn("[翻唱] 自动音高检测跳过（默认 pitch=0）: %s" % ex)
        return 0.0, 0.0, 0.0, 0.0


def choose_midi_pitch_plan(
    p10_midi, p50_midi, p92_midi,
    safe_low=AUTO_PITCH_SAFE_LOW_MIDI,
    target_center=AUTO_PITCH_TARGET_CENTER_MIDI,
    safe_high=AUTO_PITCH_SAFE_HIGH_MIDI,
    max_backing_shift=AUTO_PITCH_MAX_BACKING_SHIFT,
):
    """MIDI 空间 P10/P50/P92 代价函数，返回最优 (vocal_pitch, inst_shift)。

    原则：
      1. 原始音域安全且中位贴近李诗雅歌唱锚点（58 MIDI）→ (0, 0)；
      2. 安全但明显偏高/偏低 → 小幅整体平移贴回锚点（≤ ±3 半音）；
      3. 超音域 → 优先八度平移保同调，仅炸顶/沉底时小幅微调伴奏。
    """
    p10, p50, p92 = float(p10_midi), float(p50_midi), float(p92_midi)
    max_b = max(0, min(3, int(max_backing_shift)))
    tgt = float(target_center)
    if float(safe_low) <= p10 and p92 <= float(safe_high) and abs(p50 - tgt) <= 1.5:
        return 0, 0
    if float(safe_low) <= p10 and p92 <= float(safe_high):
        delta = int(round(p50 - tgt))
        ish = max(-max_b, min(max_b, -delta))
        return ish, ish
    best, best_cost = (0, 0), float("inf")
    for oct_shift in (0, 12, -12):
        inst_pen = 1.5 if oct_shift else 0.25
        for inst_shift in range(-max_b, max_b + 1):
            vp = oct_shift + inst_shift
            over_hi = max(0.0, p92 + vp - float(safe_high))
            under_lo = max(0.0, float(safe_low) - (p10 + vp))
            cost = (
                14.0 * over_hi + 3.0 * over_hi ** 2
                + 8.0 * under_lo + 2.0 * under_lo ** 2
                + 0.35 * abs(p50 + vp - tgt)
                + inst_pen * abs(inst_shift)
                + 0.25 * abs(oct_shift)
                + 6.0 * max(0, abs(vp) - 12)
            )
            if cost < best_cost - 1e-9:
                best_cost, best = cost, (vp, inst_shift)
    return best
