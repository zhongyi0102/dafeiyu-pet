# -*- coding: utf-8 -*-
"""tts_mastering.py — 零延迟人声母带链（pedalboard C++ + pyloudnorm -16 LUFS + Limiter，纯逻辑零 Qt）。"""
from __future__ import annotations

import io
import math
import wave

DEFAULT_TARGET_LUFS = -16.0
_MIN_GAIN = 0.1
_MAX_GAIN = 8.0


def _decode_wav_pcm16(wav_bytes: bytes):
    """解析 16-bit PCM WAV 为 (float32_array[ch, n], sample_rate, channels)；非法输入返回 None。"""
    import numpy as np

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
    import numpy as np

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


def _normalize_lufs(audio, sr: int, target_lufs: float):
    """使用 pyloudnorm 将人声响度统一至 target_lufs；缺库或过短/静音时原样返回。"""
    import numpy as np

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
) -> bytes:
    """零延迟 TTS 人声母带链：HPF 80Hz + 胸腔 + 去齿音 + 压缩 + 1.5% 贴耳混响 + -16 LUFS + 限幅。"""
    if not enabled or not isinstance(wav_bytes, (bytes, bytearray)) or len(wav_bytes) < 44:
        return wav_bytes
    if bytes(wav_bytes[:4]) != b"RIFF":
        return wav_bytes
    try:
        from pedalboard import (
            Compressor,
            HighpassFilter,
            Limiter,
            PeakFilter,
            Pedalboard,
            Reverb,
        )
    except Exception:
        return wav_bytes

    try:
        decoded = _decode_wav_pcm16(bytes(wav_bytes))
        if decoded is None:
            return wav_bytes
        audio, sr, ch = decoded
        board = Pedalboard([
            HighpassFilter(cutoff_frequency_hz=80.0),
            PeakFilter(cutoff_frequency_hz=240.0, gain_db=1.5, q=1.0),
            PeakFilter(cutoff_frequency_hz=6800.0, gain_db=-2.2, q=2.2),
            Compressor(threshold_db=-18.0, ratio=2.2, attack_ms=10.0, release_ms=90.0),
            Reverb(room_size=0.05, damping=0.6, wet_level=0.015, dry_level=0.985),
            Limiter(threshold_db=-1.0),
        ])
        proc = board(audio, float(sr))
        proc = _normalize_lufs(proc, sr, float(target_lufs))
        import numpy as np

        ceil = float(10.0 ** (-1.0 / 20.0))
        peak = float(np.max(np.abs(proc))) if proc.size else 0.0
        if peak > ceil:
            proc = (proc * (ceil / peak)).astype(np.float32)
        return _encode_wav_pcm16(proc, sr, ch)
    except Exception:
        return wav_bytes


__all__ = ["DEFAULT_TARGET_LUFS", "master_tts_wav"]
