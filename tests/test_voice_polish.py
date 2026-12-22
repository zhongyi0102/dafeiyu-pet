# -*- coding: utf-8 -*-
"""test_voice_polish.py — 日常对话去合成味母带微润色 + 深夜近讲模式单测。"""
import io
import math
import os
import time
import wave

import numpy as np
import pytest

from petcore.voice.voice_polish import (
    DAY_PRESET,
    NIGHT_WHISPER_PRESET,
    polish_dialogue_pcm,
    polish_dialogue_wav_bytes,
    select_voice_preset,
)


def _tone_wav(freq=440.0, sec=1.0, sr=32000, amp=0.25):
    t = np.arange(int(sr * sec), dtype=np.float32) / sr
    sig = amp * np.sin(2 * math.pi * freq * t) + 0.08 * np.sin(2 * math.pi * 6800.0 * t)
    pcm = np.clip(sig * 32767.0, -32768, 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return buf.getvalue(), sig


def test_时段与低声自动切换深夜近讲预设():
    assert select_voice_preset(hour=14) == DAY_PRESET
    assert select_voice_preset(hour=23) == NIGHT_WHISPER_PRESET
    assert select_voice_preset(hour=3) == NIGHT_WHISPER_PRESET
    assert select_voice_preset(hour=14, user_rms=0.02) == NIGHT_WHISPER_PRESET
    assert NIGHT_WHISPER_PRESET.speed_scale < 1.0
    assert NIGHT_WHISPER_PRESET.prox_boost_db > 0.0
    assert NIGHT_WHISPER_PRESET.harsh_cut_db < 0.0


def test_参数红线守卫():
    for p in (DAY_PRESET, NIGHT_WHISPER_PRESET):
        assert 0.0 <= p.er_wet <= 0.12
        assert 0.0 <= p.warmth_drive_db <= 1.5
        assert 0.0 <= p.deess_max_db <= 4.0
        assert p.air_boost_db == 0.0  # 不放大 6-10kHz 声码器气声噪点


def test_日常微润色不削波且低耗时():
    pytest.importorskip("scipy")
    _, sig = _tone_wav(sec=1.0, sr=32000)
    # 先热身消除 scipy 首次导入耗时，再测纯 DSP 延迟
    polish_dialogue_pcm(sig[:512], sr=32000, preset=DAY_PRESET)
    t0 = time.perf_counter()
    out_day = polish_dialogue_pcm(sig, sr=32000, preset=DAY_PRESET)
    dt_ms = (time.perf_counter() - t0) * 1000.0
    assert out_day.shape == sig.shape
    assert float(np.max(np.abs(out_day))) <= 0.925
    assert dt_ms < 100.0  # 纯 CPU DSP 极快

    out_night = polish_dialogue_pcm(sig, sr=32000, preset=NIGHT_WHISPER_PRESET)
    # 深夜模式整体能量更柔和
    assert float(np.sqrt(np.mean(out_night ** 2))) < float(np.sqrt(np.mean(out_day ** 2)))


def test_wav字节润色与脏输入兜底():
    pytest.importorskip("scipy")
    raw_wav, _ = _tone_wav(sec=0.5, sr=32000)
    polished = polish_dialogue_wav_bytes(raw_wav, preset=DAY_PRESET)
    assert polished[:4] == b"RIFF"
    assert len(polished) == len(raw_wav)
    # 非法字节原样返回不抛异常
    assert polish_dialogue_wav_bytes(b"not-a-wav") == b"not-a-wav"
    assert polish_dialogue_wav_bytes(b"") == b""


def test_脱箱音与存在感频谱改善():
    pytest.importorskip("scipy")
    sr = 32000
    t = np.arange(sr, dtype=np.float32) / sr
    # 模拟偏闷信号：强 300Hz 箱音 + 弱 2.8kHz 存在感，整体偏轻 (-21 dBFS)
    sig = (0.11 * np.sin(2 * math.pi * 300.0 * t) + 0.02 * np.sin(2 * math.pi * 2800.0 * t)).astype(np.float32)
    out = polish_dialogue_pcm(sig, sr=sr, preset=DAY_PRESET)

    def _ratio(x):
        sp = np.abs(np.fft.rfft(x)) ** 2
        fr = np.fft.rfftfreq(x.size, 1.0 / sr)
        lo = float(np.sum(sp[(fr >= 200) & (fr <= 500)])) + 1e-12
        pr = float(np.sum(sp[(fr >= 2000) & (fr <= 4000)]))
        return pr / lo

    assert _ratio(out) > _ratio(sig) * 1.8, "脱箱音 + 存在感提升未生效"
    # 活跃响度从 -21dBFS 拉齐到 ~-17dBFS (0.14)
    assert 0.11 <= float(np.sqrt(np.mean(out ** 2))) <= 0.18


def test_无Qt依赖且体积受控():
    path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "petcore", "voice", "voice_polish.py",
    )
    src = open(path, encoding="utf-8").read()
    assert "PySide6" not in src and "PyQt" not in src
    assert len(src.encode("utf-8")) <= 15 * 1024
