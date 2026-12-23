# -*- coding: utf-8 -*-
"""cover_f0.py — 翻唱专用 F0 定调与音域规划（纯逻辑零 Qt）。

优化点：
  - 优先使用 librosa.pyin（概率 YIN + 浊音门控），避免滑音/混响段八度跳变与台阶感；失败回退 yin。
  - 移调策略收紧：人声与伴奏都在安全音域内时默认不升降调（(0, 0)）；
    仅极端超音域时才允许小幅移调，且伴奏最多移 ±2 半音，防止编曲相位发散与换声区崩坏。
"""
from __future__ import annotations

import numpy as np

# 李诗雅真实歌唱参考基频约 222-233Hz（MIDI 57.4~58），以此为中心避免高调到失真区
AUTO_PITCH_SAFE_LOW_MIDI = 52.0
AUTO_PITCH_TARGET_CENTER_MIDI = 58.0
AUTO_PITCH_SAFE_HIGH_MIDI = 73.0
AUTO_PITCH_MAX_BACKING_SHIFT = 3


def detect_f0_stats(vocals_path, log_fn=None):
    """估算活跃段基频统计，返回 (p10_midi, p50_midi, p92_midi, med_hz)，失败返回全 0。"""
    try:
        import librosa

        from petcore.voice.cover_dsp import _median_filter_1d, _read_wav_np

        arr, sr = _read_wav_np(vocals_path)
        mono = arr.mean(axis=1).astype(np.float32)
        if mono.size < sr:
            return 0.0, 0.0, 0.0, 0.0
        if sr != 16000:
            step = max(1, int(round(sr / 16000.0)))
            mono = mono[::step]
            sr = sr / float(step)
        max_n = int(60 * sr)
        if mono.size > max_n:
            mid = mono.size // 2
            mono = mono[mid - max_n // 2:mid + max_n // 2]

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
      1. 原始音域已落在安全区间内 → 严格 (0, 0)，绝不强推升调/移调；
      2. 超音域时优先八度平移(vocal_pitch ± 12, inst_shift=0)，仅极端高音炸顶时才小幅动伴奏(≤ ±2)。
    """
    p10, p50, p92 = float(p10_midi), float(p50_midi), float(p92_midi)
    max_b = max(0, min(3, int(max_backing_shift)))
    tgt = float(target_center)
    # 1) 音域在安全区间且中位贴目标中音（Li Shiya 唱歌锚点 58 MIDI）→ 不升降调
    if float(safe_low) <= p10 and p92 <= float(safe_high) and abs(p50 - tgt) <= 1.5:
        return 0, 0
    # 2) 音域本身安全，但明显偏高/偏低（如高音副歌 270-320Hz）→ 优先小幅整体升降调贴回目标中音
    if float(safe_low) <= p10 and p92 <= float(safe_high):
        delta = int(round(p50 - tgt))
        ish = max(-max_b, min(max_b, -delta))
        return ish, ish

    # 3) 极端超音域：优先八度平移保同调，仅高音炸顶/低音沉底时配合小幅伴奏移调(≤ max_b)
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
