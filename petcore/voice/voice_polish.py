# -*- coding: utf-8 -*-
"""voice_polish.py — 日常对话“去合成味”母带级微润色 + 深夜近讲轻声模式（纯 NumPy/SciPy，无 Qt）。

参数红线（声学工程实测）：
  - 桌面近场早反射：4-10ms 多抽头（干湿 <= 10%，200Hz-6kHz 带通防浑浊）
  - 偶次谐波微温暖：轻度非对称软饱和（驱动 <= 1.5dB，防高频毛刺）
  - 轻动态去齿音：5.5-8.5kHz 零相位减法互补（最大压减 <= 3.5dB，防大舌头）
  - 深夜近讲模式（22:30-07:00，复用 night_mode 统一时段，或低声对话）：+1.5dB @ 150Hz (Q=1.2) + -2.0dB @ 3.5kHz
    + 3:1 柔压（25ms 慢启动保字头气感）+ 整体音量微降 + 建议语速系数 0.95
"""
from __future__ import annotations

import datetime
import io
import math
import wave
from dataclasses import dataclass

import numpy as np

from petcore.voice.night_mode import (
    NIGHT_END_HM,
    NIGHT_START_HM,
    is_night_whisper_time,
)


@dataclass(frozen=True)
class VoicePolishPreset:
    name: str = "day"
    er_wet: float = 0.09          # 近场早反射湿声比（<= 0.12）
    warmth_drive_db: float = 1.2  # 偶次谐波温暖驱动（<= 1.5 dB）
    deess_max_db: float = 3.8     # 5.5-10kHz 动态去齿音/气声噪点上限（<= 4.0 dB）
    chest_warm_db: float = 0.8    # 160Hz (Q=1.1) 胸腔温暖支撑（避开 300Hz 箱音区）
    box_cut_db: float = -1.8      # 300Hz (Q=1.0) 精准脱箱音/消闷
    presence_boost_db: float = 1.5  # 2.8kHz (Q=1.1) 补回贴耳存在感与字头轮廓
    air_boost_db: float = 0.0     # 9.0kHz 默认关闭，避免放大声码器 6-10kHz 气声噪点
    prox_boost_db: float = 0.0    # 深夜近讲低频微提 @ 150Hz
    harsh_cut_db: float = 0.0     # 刺耳区衰减 @ 3.5kHz
    comp_ratio: float = 2.0       # 柔和压比（深夜 3.0）
    comp_attack_ms: float = 25.0  # 慢启动保留字头气感
    target_active_rms: float = 0.14  # 活跃帧目标 RMS (~ -17 dBFS，0=不归一)
    output_gain_db: float = 0.0   # 输出微调（深夜压低防刺耳）
    speed_scale: float = 1.0      # 建议语速缩放（深夜 0.95）


DAY_PRESET = VoicePolishPreset(
    name="day",
    er_wet=0.09,
    warmth_drive_db=1.2,
    deess_max_db=3.8,
    chest_warm_db=0.8,
    box_cut_db=-1.8,
    presence_boost_db=1.5,
    air_boost_db=0.0,
    prox_boost_db=0.0,
    harsh_cut_db=0.0,
    comp_ratio=2.0,
    comp_attack_ms=25.0,
    target_active_rms=0.14,
    output_gain_db=0.0,
    speed_scale=1.0,
)

NIGHT_WHISPER_PRESET = VoicePolishPreset(
    name="night_whisper",
    er_wet=0.07,
    warmth_drive_db=1.4,
    deess_max_db=4.0,
    chest_warm_db=0.6,
    box_cut_db=-1.5,
    presence_boost_db=0.0,
    air_boost_db=0.0,
    prox_boost_db=1.5,
    harsh_cut_db=-2.0,
    comp_ratio=3.0,
    comp_attack_ms=25.0,
    target_active_rms=0.14,
    output_gain_db=-2.5,
    speed_scale=0.95,
)


def select_voice_preset(
    hour: int | None = None,
    user_rms: float | None = None,
    night_start: int | None = None,
    night_end: int | None = None,
    whisper_rms_thr: float = 0.045,
    *,
    minute: int = 0,
    now: datetime.datetime | datetime.time | None = None,
) -> VoicePolishPreset:
    """按当前时段（复用 night_mode 统一 22:30-07:00）或用户说话音量自动选择预设。"""
    start_hm = NIGHT_START_HM if night_start is None else (int(night_start) % 24, 0)
    end_hm = NIGHT_END_HM if night_end is None else (int(night_end) % 24, 0)
    if now is not None:
        check_dt = now
    elif hour is not None:
        check_dt = datetime.time(int(hour) % 24, int(minute) % 60)
    else:
        check_dt = None
    is_night = is_night_whisper_time(check_dt, start_hm=start_hm, end_hm=end_hm)
    is_whisper = user_rms is not None and 0.0 < float(user_rms) <= float(whisper_rms_thr)
    if is_night or is_whisper:
        return NIGHT_WHISPER_PRESET
    return DAY_PRESET


def _biquad_peaking(sr: int, freq: float, q: float, gain_db: float):
    a_amp = 10.0 ** (gain_db / 40.0)
    w0 = 2.0 * math.pi * freq / float(sr)
    alpha = math.sin(w0) / (2.0 * q)
    cos_w0 = math.cos(w0)
    b0 = 1.0 + alpha * a_amp
    b1 = -2.0 * cos_w0
    b2 = 1.0 - alpha * a_amp
    a0 = 1.0 + alpha / a_amp
    a1 = -2.0 * cos_w0
    a2 = 1.0 - alpha / a_amp
    return np.array([b0 / a0, b1 / a0, b2 / a0], dtype=np.float64), np.array(
        [1.0, a1 / a0, a2 / a0], dtype=np.float64
    )


def _apply_even_warmth(x: np.ndarray, drive_db: float) -> np.ndarray:
    """极轻偶次谐波温暖饱和（驱动 <= 1.5dB，直流去偏置）。"""
    if drive_db <= 0.05 or x.size == 0:
        return x
    drive = float(10.0 ** (min(1.5, drive_db) / 20.0))
    # 轻微非对称二次谐波项 + 透明 tanh 软化，去除干声电子毛刺
    scaled = x * drive
    sat = np.tanh(scaled + 0.06 * (scaled ** 2)) - 0.06 * np.mean(scaled ** 2)
    return (sat / drive).astype(np.float32)


def _apply_nearfield_early_reflections(x: np.ndarray, sr: int, wet: float) -> np.ndarray:
    """4-10ms 桌面近场早反射（200Hz-6kHz 带通防浑浊，耗时 <1ms）。"""
    wet = max(0.0, min(0.12, float(wet)))
    if wet <= 1e-4 or x.size < 64 or sr < 8000:
        return x
    from scipy import signal

    # 4 个自然桌面/近墙早反射抽头（ms, 增益）
    taps = ((4.2, 0.45), (6.1, -0.32), (8.3, 0.24), (9.8, -0.18))
    ref = np.zeros_like(x, dtype=np.float32)
    for ms, g in taps:
        d = int(round(sr * ms / 1000.0))
        if 0 < d < x.size:
            ref[d:] += x[:-d] * float(g)
    nyq = sr * 0.45
    sos_bp = signal.butter(2, [200.0, min(6000.0, nyq)], btype="bandpass", fs=sr, output="sos")
    ref = signal.sosfilt(sos_bp, ref).astype(np.float32)
    return (x + wet * ref).astype(np.float32)


def _apply_gentle_deess(x: np.ndarray, sr: int, max_cut_db: float) -> np.ndarray:
    """5.5-10.0kHz 零相位减法互补动态去齿音与声码器高频气声噪点（上限 <= 4.0dB）。"""
    if max_cut_db <= 0.1 or x.size < 64 or sr < 16000:
        return x
    from scipy import signal

    lo = 5500.0
    hi = min(10000.0, sr * 0.45)
    if hi <= lo + 200.0:
        return x
    sos_bp = signal.butter(2, [lo, hi], btype="bandpass", fs=sr, output="sos")
    band = signal.sosfiltfilt(sos_bp, x).astype(np.float32)
    rest = (x - band).astype(np.float32)

    win = min(x.size, max(1, int(sr * 0.010)))
    env = np.sqrt(np.convolve(band ** 2, np.ones(win, dtype=np.float32) / win, mode="same") + 1e-12)
    rms_all = float(np.sqrt(np.mean(x ** 2))) + 1e-6
    thr = max(0.010, rms_all * 0.34)
    min_gain = float(10.0 ** (-min(4.0, max_cut_db) / 20.0))
    over = np.maximum(env / thr, 1.0)
    gain = np.maximum(min_gain, np.power(over, (1.0 / 3.2) - 1.0)).astype(np.float32)
    return (rest + band * gain).astype(np.float32)


def _apply_gentle_compressor(x: np.ndarray, sr: int, ratio: float, attack_ms: float) -> np.ndarray:
    """慢启动柔和压缩（默认 25ms 保留字头气感）。"""
    if ratio <= 1.05 or x.size < 32:
        return x
    win = min(x.size, max(1, int(sr * max(5.0, attack_ms) / 1000.0)))
    env = np.sqrt(np.convolve(x ** 2, np.ones(win, dtype=np.float32) / win, mode="same") + 1e-12)
    rms = float(np.sqrt(np.mean(x ** 2))) + 1e-6
    thr = max(0.06, rms * 1.45)
    over = np.maximum(env / thr, 1.0)
    gain = np.power(over, (1.0 / float(ratio)) - 1.0).astype(np.float32)
    return (x * gain).astype(np.float32)


def _active_rms_1d(x: np.ndarray, sr: int) -> float:
    """活跃帧门控 RMS（剔除停顿静音，避免虚抬）。"""
    win = min(x.size, max(1, int(sr * 0.025)))
    env = np.sqrt(np.convolve(x ** 2, np.ones(win, dtype=np.float32) / win, mode="same") + 1e-12)
    thr = max(0.008, float(np.percentile(env, 85)) * 0.15)
    mask = env > thr
    if np.any(mask):
        return float(np.sqrt(np.mean(env[mask] ** 2)))
    return float(np.sqrt(np.mean(x ** 2)))


def polish_dialogue_pcm(
    samples: np.ndarray,
    sr: int = 32000,
    preset: VoicePolishPreset | None = None,
) -> np.ndarray:
    """对单声道 float32 对话干声做母带级脱箱音与去合成味微润色，返回 float32。"""
    p = preset or DAY_PRESET
    x = np.asarray(samples, dtype=np.float32).reshape(-1)
    if x.size < 32 or sr < 4000:
        return x.copy()

    from scipy import signal

    # 1) 胸腔温暖支撑 + 精准脱箱音 + 存在感 + 空气感 + 深夜近讲 EQ
    if abs(p.chest_warm_db) > 0.05 and sr >= 8000:
        b, a = _biquad_peaking(sr, 160.0, 1.1, p.chest_warm_db)
        x = signal.lfilter(b, a, x).astype(np.float32)
    if abs(p.box_cut_db) > 0.05 and sr >= 8000:
        b, a = _biquad_peaking(sr, 300.0, 1.0, p.box_cut_db)
        x = signal.lfilter(b, a, x).astype(np.float32)
    if abs(p.presence_boost_db) > 0.05 and sr >= 12000:
        b, a = _biquad_peaking(sr, 2800.0, 1.1, p.presence_boost_db)
        x = signal.lfilter(b, a, x).astype(np.float32)
    if abs(p.air_boost_db) > 0.05 and sr >= 22050:
        b, a = _biquad_peaking(sr, 9000.0, 0.8, p.air_boost_db)
        x = signal.lfilter(b, a, x).astype(np.float32)
    if abs(p.prox_boost_db) > 0.05 and sr >= 8000:
        b, a = _biquad_peaking(sr, 150.0, 1.2, p.prox_boost_db)
        x = signal.lfilter(b, a, x).astype(np.float32)
    if abs(p.harsh_cut_db) > 0.05 and sr >= 12000:
        b, a = _biquad_peaking(sr, 3500.0, 1.3, p.harsh_cut_db)
        x = signal.lfilter(b, a, x).astype(np.float32)

    # 2) 动态去齿音 -> 慢启动柔压 -> 偶次温暖 -> 近场早反射
    x = _apply_gentle_deess(x, sr, p.deess_max_db)
    x = _apply_gentle_compressor(x, sr, p.comp_ratio, p.comp_attack_ms)
    x = _apply_even_warmth(x, p.warmth_drive_db)
    x = _apply_nearfield_early_reflections(x, sr, p.er_wet)

    # 3) 活跃帧响度拉齐至 target_active_rms (~ -17 dBFS) + 输出微调 + 防削波
    if p.target_active_rms > 1e-4:
        cur = _active_rms_1d(x, sr)
        if cur > 1e-5:
            gain = max(0.35, min(2.8, float(p.target_active_rms) / cur))
            x = (x * gain).astype(np.float32)
    if abs(p.output_gain_db) > 0.05:
        x = (x * float(10.0 ** (p.output_gain_db / 20.0))).astype(np.float32)
    peak = float(np.max(np.abs(x))) if x.size else 0.0
    if peak > 0.92:
        x = (x * (0.92 / peak)).astype(np.float32)
    return x


def polish_dialogue_wav_bytes(
    wav_bytes: bytes,
    preset: VoicePolishPreset | None = None,
) -> bytes:
    """对 16-bit WAV 字节做去合成味微润色；异常/非 WAV 原样返回。"""
    if not wav_bytes or len(wav_bytes) < 44:
        return wav_bytes
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as r:
            ch = r.getnchannels()
            sw = r.getsampwidth()
            sr = r.getframerate()
            raw = r.readframes(r.getnframes())
        if sw != 2 or not raw:
            return wav_bytes
        arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if ch > 1:
            arr = arr.reshape(-1, ch)
            cols = [polish_dialogue_pcm(arr[:, c], sr, preset=preset) for c in range(ch)]
            out = np.stack(cols, axis=1)
        else:
            out = polish_dialogue_pcm(arr, sr, preset=preset)
        pcm = np.clip(out * 32767.0, -32768, 32767).astype(np.int16)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(ch)
            w.setsampwidth(2)
            w.setframerate(sr)
            w.writeframes(pcm.tobytes())
        return buf.getvalue()
    except Exception:
        return wav_bytes
