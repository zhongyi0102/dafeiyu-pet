# -*- coding: utf-8 -*-
"""tts_mastering.py — 零延迟人声母带链（真实换气 + 偶次谐波微饱和 + 尾音松弛 + 60Hz HPF + -16 LUFS + Limiter，纯逻辑零 Qt）。"""
from __future__ import annotations

import io
import math
import wave

import numpy as np

from petcore.voice.breath_mixer import inject_real_breaths

DEFAULT_TARGET_LUFS = -16.0
_MIN_GAIN = 0.1
_MAX_GAIN = 8.0
_EVEN_WARMTH_DRIVE = 0.008
_TAIL_RELAX_MS = 90.0
_TAIL_LPF_START_HZ = 12000.0
_TAIL_LPF_END_HZ = 2800.0
_TAIL_LPF_BLOCKS = 16


def _decode_wav_pcm16(wav_bytes: bytes):
    """解析 16-bit PCM WAV 为 (float32_array[ch, n], sample_rate, channels)；非法输入返回 None。"""
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        sr = wf.getframerate()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)
    if sw != 2 or ch not in (1, 2) or sr < 8000 or nframes <= 0 or not raw:
        return None
    usable = len(raw) - (len(raw) % (ch * 2))
    if usable <= 0:
        return None
    pcm = np.frombuffer(raw[:usable], dtype="<i2").astype(np.float32) / 32768.0
    audio = pcm.reshape(-1, 2).T.copy() if ch == 2 else pcm.reshape(1, -1)
    return audio, int(sr), int(ch)


def _encode_wav_pcm16(audio, sr: int, ch: int) -> bytes:
    """将 float32[ch, n] 封装回 16-bit PCM WAV 字节。"""
    clipped = np.clip(audio, -1.0, 1.0)
    pcm_i16 = np.rint(clipped * 32767.0).astype("<i2")
    raw = pcm_i16.T.reshape(-1).tobytes() if ch == 2 else pcm_i16.reshape(-1).tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(ch)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(raw)
    return buf.getvalue()


def _apply_even_harmonic_warmth(audio: np.ndarray, drive: float = _EVEN_WARMTH_DRIVE) -> np.ndarray:
    """极轻偶次谐波非对称软饱和（THD < 1%），破除数码死平滑且不改变原声底色。"""
    if audio.size == 0 or drive <= 0.0:
        return audio
    x2 = audio * audio
    dc = np.mean(x2, axis=1, keepdims=True, dtype=np.float64).astype(np.float32)
    return (audio + np.float32(drive) * (x2 - dc)).astype(np.float32)


def _find_active_end(audio: np.ndarray, sr: int) -> int:
    """定位尾部有效语音结束点，跳过末尾纯静音段。"""
    n = audio.shape[1]
    mono = audio[0] if audio.shape[0] == 1 else np.mean(audio, axis=0)
    hop = max(1, int(round(sr * 0.005)))
    n_frames = n // hop
    if n_frames <= 0:
        return n
    frames = mono[: n_frames * hop].reshape(n_frames, hop)
    rms = np.sqrt(np.mean(frames * frames, axis=1, dtype=np.float64))
    peak = float(np.max(rms)) if rms.size else 0.0
    if peak < 1e-4:
        return 0
    thresh = max(1e-4, peak * 0.02)
    active = np.flatnonzero(rms > thresh)
    if active.size == 0:
        return 0
    if int(active[-1]) == n_frames - 1:
        return n
    return min(n, int((active[-1] + 1) * hop))


def _dynamic_lpf_1d(seg: np.ndarray, sr: int, start_hz: float, end_hz: float) -> np.ndarray:
    """一阶 IIR 动态低通：截止频率随进度从 start_hz 平滑降至 end_hz（无缝跨块状态传递）。"""
    n = seg.size
    if n <= 2:
        return seg
    fc_hi = min(float(start_hz), 0.45 * sr)
    fc_lo = min(float(end_hz), fc_hi)
    try:
        from scipy.signal import lfilter
    except Exception:
        lfilter = None

    if lfilter is not None:
        out = np.empty(n, dtype=np.float32)
        blocks = max(1, min(_TAIL_LPF_BLOCKS, n // 16))
        edges = np.linspace(0, n, blocks + 1, dtype=np.int64)
        y_prev = float(seg[0])
        for i in range(blocks):
            s0, s1 = int(edges[i]), int(edges[i + 1])
            if s1 <= s0:
                continue
            frac = (i + 0.5) / float(blocks)
            fc = fc_hi * ((fc_lo / fc_hi) ** frac)
            alpha = 1.0 - math.exp(-2.0 * math.pi * fc / float(sr))
            b = np.array([alpha], dtype=np.float64)
            a = np.array([1.0, -(1.0 - alpha)], dtype=np.float64)
            zi = np.array([(1.0 - alpha) * y_prev], dtype=np.float64)
            y_blk, _ = lfilter(b, a, seg[s0:s1].astype(np.float64), zi=zi)
            out[s0:s1] = y_blk.astype(np.float32)
            y_prev = float(y_blk[-1])
        return out

    # 纯 Python 回退（无 scipy 环境）
    out = np.empty(n, dtype=np.float32)
    y = float(seg[0])
    inv_n = 1.0 / max(1, n - 1)
    two_pi_over_sr = 2.0 * math.pi / float(sr)
    for i in range(n):
        fc = fc_hi * ((fc_lo / fc_hi) ** (i * inv_n))
        alpha = 1.0 - math.exp(-two_pi_over_sr * fc)
        y += alpha * (float(seg[i]) - y)
        out[i] = y
    return out


def _apply_tail_relaxation(audio: np.ndarray, sr: int, tail_ms: float = _TAIL_RELAX_MS) -> np.ndarray:
    """句尾声带松弛自然衰减：最后 90ms 同步做非对称指数淡出 + 动态低通压暗 >4kHz 高频。"""
    n = audio.shape[1]
    if n < 64 or sr < 8000 or tail_ms <= 0.0:
        return audio
    end_idx = _find_active_end(audio, sr)
    tail_n = min(int(round(sr * (tail_ms / 1000.0))), end_idx)
    if tail_n < 16 or end_idx <= tail_n:
        return audio

    start_idx = end_idx - tail_n
    out = audio.copy()
    u = np.linspace(0.0, 1.0, tail_n, dtype=np.float32)
    fade = ((1.0 - np.power(u, 1.6)) * np.exp(-1.5 * u)).astype(np.float32)
    fade[-1] = 0.0

    for ch_i in range(out.shape[0]):
        seg = out[ch_i, start_idx:end_idx]
        filtered = _dynamic_lpf_1d(seg, sr, _TAIL_LPF_START_HZ, _TAIL_LPF_END_HZ)
        out[ch_i, start_idx:end_idx] = filtered * fade
    return out


def _normalize_lufs(audio, sr: int, target_lufs: float):
    """使用 pyloudnorm 将人声响度统一至 target_lufs；缺库或过短/静音时原样返回。"""
    try:
        import pyloudnorm as pyln
    except Exception:
        return audio
    n = audio.shape[1]
    dur = n / float(sr)
    if dur < 0.12:
        return audio
    try:
        block = 0.400 if dur >= 0.42 else max(0.100, round(dur * 0.8, 3))
        meter = pyln.Meter(sr, block_size=block)
        data = audio[0].astype(np.float64) if audio.shape[0] == 1 else audio.T.astype(np.float64)
        loud = float(meter.integrated_loudness(data))
        if not math.isfinite(loud) or loud <= -70.0:
            return audio
        gain = max(_MIN_GAIN, min(_MAX_GAIN, float(10.0 ** ((float(target_lufs) - loud) / 20.0))))
        return (audio * gain).astype(np.float32)
    except Exception:
        return audio


def master_tts_wav(
    wav_bytes: bytes,
    *,
    enabled: bool = True,
    target_lufs: float = DEFAULT_TARGET_LUFS,
    enable_breath: bool = True,
    breath_dir: str = "",
) -> bytes:
    """零延迟人性化人声母带链（零染色）：真实换气 + 偶次微饱和 + 60Hz HPF + 尾音松弛 + -16 LUFS + -1dB 限幅。"""
    if not enabled or not isinstance(wav_bytes, (bytes, bytearray)) or len(wav_bytes) < 44:
        return wav_bytes
    if bytes(wav_bytes[:4]) != b"RIFF":
        return wav_bytes
    try:
        from pedalboard import HighpassFilter, Limiter, Pedalboard
    except Exception:
        return wav_bytes

    try:
        decoded = _decode_wav_pcm16(bytes(wav_bytes))
        if decoded is None:
            return wav_bytes
        audio, sr, ch = decoded
        # 1. 句间真实换气混音（无样本或短音频自动安全 no-op）
        proc = inject_real_breaths(
            audio, sr, breath_dir=breath_dir, enabled=bool(enable_breath),
        )
        # 2. 极轻偶次谐波微饱和（THD < 1%）
        proc = _apply_even_harmonic_warmth(proc)
        # 3. 音色零染色 60Hz HPF（兼去微饱和残余直流）+ -1dB 防削波
        board = Pedalboard([
            HighpassFilter(cutoff_frequency_hz=60.0),
            Limiter(threshold_db=-1.0),
        ])
        proc = board(proc, float(sr))
        # 4. 句尾 90ms 声带松弛自然衰减（非对称指数淡出 + 动态低通压暗 >4kHz）
        proc = _apply_tail_relaxation(proc, sr, tail_ms=_TAIL_RELAX_MS)
        # 5. -16 LUFS 响度统一 + -1dBFS 绝对防削波封顶
        proc = _normalize_lufs(proc, sr, float(target_lufs))
        ceil = float(10.0 ** (-1.0 / 20.0))
        peak = float(np.max(np.abs(proc))) if proc.size else 0.0
        if peak > ceil:
            proc = (proc * (ceil / peak)).astype(np.float32)
        return _encode_wav_pcm16(proc, sr, ch)
    except Exception:
        return wav_bytes


__all__ = ["DEFAULT_TARGET_LUFS", "master_tts_wav"]
