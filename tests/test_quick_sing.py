# -*- coding: utf-8 -*-
"""test_quick_sing.py — 20 秒高潮片段快唱核心模块单测。"""
import math
import os
import wave

import numpy as np

from petcore.voice.quick_sing import (
    extract_highlight_wav,
    find_highlight_window,
    is_quick_sing_request,
)


def _make_song_wav(path, sr=16000):
    """构造 60 秒测试曲：0-20s 安静主歌，25-45s 高能副歌，45-60s 安静尾奏。"""
    n = sr * 60
    t = np.arange(n, dtype=np.float32) / sr
    env = np.full(n, 0.08, dtype=np.float32)
    env[sr * 25:sr * 45] = 0.55  # 高能副歌区
    sig = env * np.sin(2 * math.pi * 440.0 * t)
    st = np.stack([sig, sig * 0.9], axis=1)
    pcm = np.clip(st * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def test_能量峰值准确锁定副歌高潮窗():
    sr = 16000
    n = sr * 60
    env = np.full(n, 0.05, dtype=np.float32)
    env[sr * 26:sr * 46] = 0.60
    s, e = find_highlight_window(env, sr, clip_sec=20.0, pad_sec=1.5)
    assert 22.0 <= s <= 26.5, f"起点偏离副歌: {s}"
    assert 45.0 <= e <= 49.0, f"终点偏离副歌: {e}"
    assert 20.0 <= (e - s) <= 23.5


def test_短音频直接返回全段():
    sr = 16000
    sig = np.ones(sr * 10, dtype=np.float32) * 0.2
    assert find_highlight_window(sig, sr, clip_sec=20.0, pad_sec=1.5) == (0.0, 10.0)


def test_截取高潮WAV带首尾淡入淡出(tmp_path):
    src = tmp_path / "song60s.wav"
    out = tmp_path / "clip20s.wav"
    _make_song_wav(src)
    s, e, err = extract_highlight_wav(str(src), str(out), clip_sec=20.0, pad_sec=1.5, fade_sec=0.5)
    assert err == ""
    assert out.exists() and out.stat().st_size > 10000
    with wave.open(str(out), "rb") as w:
        assert w.getnchannels() == 2
        dur = w.getnframes() / float(w.getframerate())
        assert 20.0 <= dur <= 23.5
        raw = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).reshape(-1, 2)
        # 首尾淡入淡出归零
        assert abs(int(raw[0, 0])) <= 2
        assert abs(int(raw[-1, 0])) <= 2


def test_快唱意图识别():
    assert is_quick_sing_request("快唱一首勇气") is True
    assert is_quick_sing_request("唱一段副歌听听") is True
    assert is_quick_sing_request("哼几句周杰伦") is True
    assert is_quick_sing_request("帮我翻唱整首晴天") is False


def test_无Qt依赖且体积受控():
    path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "petcore", "voice", "quick_sing.py",
    )
    src = open(path, encoding="utf-8").read()
    assert "PySide6" not in src and "PyQt" not in src
    assert len(src.encode("utf-8")) <= 15 * 1024
