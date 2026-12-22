# -*- coding: utf-8 -*-
"""Stage 7 单元测试：GTCRN 神经语音降噪 + Pipecat smart-turn-v3 话轮检测 + LocalSpeechRecognizer 联动。"""
from __future__ import annotations

import math
import os
import struct
import time
import wave

import numpy as np
import pytest

from petcore.voice.audio_enhance import (
    default_gtcrn_path,
    denoise_asr_samples,
    load_gtcrn_denoiser,
    reset_denoiser_cache,
)
from petcore.voice.smart_turn import (
    SmartTurnDetector,
    default_smart_turn_path,
    extract_whisper_mel,
)
from petcore.voice.voice_input import LocalSpeechRecognizer, VoiceInputConfig
from petcore.voice.voice_input_rules import preprocess_asr_samples


def _make_frame(amplitude: int, n_samples: int = 512) -> bytes:
    return struct.pack("<%dh" % n_samples, *([amplitude] * n_samples))


def _load_wav_f32(path: str) -> tuple[np.ndarray, int]:
    with wave.open(path, "rb") as wf:
        sr = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0, sr


# ---------------------------------------------------------------------------
# 1. GTCRN 降噪前端
# ---------------------------------------------------------------------------


def test_denoise_empty_and_disabled_fallback():
    assert denoise_asr_samples([], 16000) == []
    sig = [0.02 * math.sin(2 * math.pi * 440 * i / 16000) for i in range(1600)]
    out_disabled = denoise_asr_samples(sig, 16000, enabled=False)
    expected = preprocess_asr_samples(sig, 16000)
    assert len(out_disabled) == len(expected)
    assert max(abs(a - b) for a, b in zip(out_disabled, expected)) < 1e-6


def test_denoise_missing_model_falls_back_gracefully(tmp_path):
    reset_denoiser_cache()
    missing = str(tmp_path / "no_such_gtcrn.onnx")
    assert load_gtcrn_denoiser(missing) is None
    sig = [0.03 * math.sin(2 * math.pi * 300 * i / 16000) for i in range(1600)]
    out = denoise_asr_samples(sig, 16000, model_path=missing)
    expected = preprocess_asr_samples(sig, 16000)
    assert out == expected


def test_denoise_injected_denoiser_applies_gentle_agc():
    called = []

    class _QuietDenoiser:
        def __call__(self, samples, sr):
            called.append((len(samples), sr))
            # 模拟降噪后偏轻的人声（RMS ~ 0.02）
            return [v * 0.5 for v in samples]

    sig = [0.04 * math.sin(2 * math.pi * 440 * i / 16000) for i in range(1600)]
    out = denoise_asr_samples(sig, 16000, denoiser=_QuietDenoiser())
    assert called == [(1600, 16000)]
    rms = math.sqrt(sum(v * v for v in out) / len(out))
    assert 0.10 <= rms <= 0.14
    assert all(-0.92 <= v <= 0.92 for v in out)


def test_denoise_broken_denoiser_falls_back():
    def _boom(_samples, _sr):
        raise RuntimeError("mock onnx failure")

    sig = [0.03 * math.sin(2 * math.pi * 440 * i / 16000) for i in range(1600)]
    out = denoise_asr_samples(sig, 16000, denoiser=_boom)
    assert out == preprocess_asr_samples(sig, 16000)


@pytest.mark.skipif(not os.path.isfile(default_gtcrn_path()), reason="gtcrn_simple.onnx not downloaded")
def test_gtcrn_real_onnx_denoises_speech():
    rng = np.random.default_rng(42)
    t = np.arange(16000, dtype=np.float32) / 16000.0
    noisy = (0.05 * np.sin(2 * np.pi * 440 * t) + 0.01 * rng.standard_normal(16000)).astype(np.float32)
    t0 = time.perf_counter()
    out = denoise_asr_samples(noisy, 16000)
    dt_ms = (time.perf_counter() - t0) * 1000.0
    assert len(out) > 15000
    assert all(math.isfinite(v) for v in out)
    assert dt_ms < 2000.0


# ---------------------------------------------------------------------------
# 2. SmartTurn-v3 特征提取与 ONNX 推理
# ---------------------------------------------------------------------------


def test_extract_whisper_mel_shape_and_dtype():
    short = np.zeros(8000, dtype=np.float32)
    feats_short = extract_whisper_mel(short, sample_rate=16000)
    assert feats_short.shape == (1, 80, 800)
    assert feats_short.dtype == np.float32
    assert np.isfinite(feats_short).all()

    long_audio = np.random.default_rng(7).standard_normal(16000 * 12).astype(np.float32) * 0.1
    feats_long = extract_whisper_mel(long_audio, sample_rate=16000)
    assert feats_long.shape == (1, 80, 800)
    assert np.isfinite(feats_long).all()

    # 不同采样率自动重采样
    sr8k = np.sin(2 * np.pi * 300 * np.arange(8000) / 8000.0).astype(np.float32)
    feats_8k = extract_whisper_mel(sr8k, sample_rate=8000)
    assert feats_8k.shape == (1, 80, 800)


def test_smart_turn_missing_model_fails_open(tmp_path):
    det = SmartTurnDetector(model_path=str(tmp_path / "missing.onnx"))
    assert det.available() is False
    assert det.predict_complete_prob(np.zeros(16000, dtype=np.float32)) == 1.0
    assert det.is_complete(np.zeros(16000, dtype=np.float32)) is True


@pytest.mark.skipif(not os.path.isfile(default_smart_turn_path()), reason="smart_turn_v3.onnx not downloaded")
def test_smart_turn_real_onnx_probability_and_latency():
    det = SmartTurnDetector()
    assert det.available() is True
    zh_wav = os.path.join(os.path.dirname(default_smart_turn_path()), "sense-voice-int8", "test_wavs", "zh.wav")
    if os.path.isfile(zh_wav):
        arr, sr = _load_wav_f32(zh_wav)
    else:
        arr = np.random.default_rng(1).standard_normal(32000).astype(np.float32) * 0.05
        sr = 16000

    # 预热一次
    p_warm = det.predict_complete_prob(arr, sample_rate=sr)
    assert 0.0 <= p_warm <= 1.0

    t0 = time.perf_counter()
    p_full = det.predict_complete_prob(arr, sample_rate=sr)
    dt_ms = (time.perf_counter() - t0) * 1000.0
    assert 0.0 <= p_full <= 1.0
    assert dt_ms < 250.0  # CI/CPU 裕量；实测 ~45-60ms

    if os.path.isfile(zh_wav):
        p_cut = det.predict_complete_prob(arr[: len(arr) // 2], sample_rate=sr)
        assert p_full > 0.5
        assert p_cut < p_full


# ---------------------------------------------------------------------------
# 3. LocalSpeechRecognizer + SmartTurnDetector 联动
# ---------------------------------------------------------------------------


class _StubVad:
    def is_speech(self, samples, sample_rate=16000):
        del sample_rate
        return 1.0 if max(abs(x) for x in samples) > 0.1 else 0.0


class _StubAsr:
    def __init__(self, text="测试句子"):
        self.text = text
        self.calls = 0

    def recognize(self, samples, sample_rate=16000):
        del samples, sample_rate
        self.calls += 1
        return self.text


class _StubTurn:
    def __init__(self, prob: float):
        self.prob = prob
        self.calls = 0

    def predict_complete_prob(self, samples, sample_rate=16000):
        del samples, sample_rate
        self.calls += 1
        return self.prob


def test_recognizer_holds_mid_thought_pause_and_hard_finalizes_at_max_hold():
    # min_speech=0.10s (~4 frames), min_silence=0.20s (~7 frames), max_hold=0.60s (~19 frames)
    cfg = VoiceInputConfig(
        sample_rate=16000,
        min_speech_sec=0.10,
        min_silence_sec=0.20,
        turn_hold_max_sec=0.60,
        turn_complete_threshold=0.50,
    )
    turn = _StubTurn(prob=0.20)
    asr = _StubAsr("我想说的是")
    rec = LocalSpeechRecognizer(cfg, vad_engine=_StubVad(), asr_engine=asr, turn_detector=turn)

    speech_frame = _make_frame(8000)
    silent_frame = _make_frame(0)

    # 喂入 5 帧语音进入 speech 态
    assert rec.feed_pcm16(speech_frame * 5) == []
    # 喂入 8 帧静音（超过 min_silence=7 帧，但未到 max_hold=19 帧）-> 应暂缓收句
    assert rec.feed_pcm16(silent_frame * 8) == []
    assert turn.calls == 1
    assert asr.calls == 0

    # 继续静音到第 18 帧：仍不收句，且不重复调 SmartTurn
    assert rec.feed_pcm16(silent_frame * 10) == []
    assert turn.calls == 1
    assert asr.calls == 0

    # 第 19 帧到达 max_hold -> 强制收句
    evs = rec.feed_pcm16(silent_frame)
    assert len(evs) == 1
    assert evs[0]["text"] == "我想说的是"
    assert asr.calls == 1


def test_recognizer_finalizes_promptly_when_turn_complete():
    cfg = VoiceInputConfig(
        sample_rate=16000,
        min_speech_sec=0.10,
        min_silence_sec=0.20,
        turn_hold_max_sec=1.00,
        turn_complete_threshold=0.50,
    )
    turn = _StubTurn(prob=0.85)
    asr = _StubAsr("今天天气不错")
    rec = LocalSpeechRecognizer(cfg, vad_engine=_StubVad(), asr_engine=asr, turn_detector=turn)

    speech_frame = _make_frame(8000)
    silent_frame = _make_frame(0)

    assert rec.feed_pcm16(speech_frame * 5) == []
    evs = rec.feed_pcm16(silent_frame * 7)
    assert len(evs) == 1
    assert evs[0]["text"] == "今天天气不错"
    assert turn.calls == 1


def test_recognizer_resumes_same_utterance_if_user_speaks_during_hold():
    cfg = VoiceInputConfig(
        sample_rate=16000,
        min_speech_sec=0.10,
        min_silence_sec=0.20,
        turn_hold_max_sec=0.80,
        turn_complete_threshold=0.50,
    )
    turn = _StubTurn(prob=0.15)
    asr = _StubAsr("前半句后半句")
    rec = LocalSpeechRecognizer(cfg, vad_engine=_StubVad(), asr_engine=asr, turn_detector=turn)

    speech_frame = _make_frame(8000)
    silent_frame = _make_frame(0)

    assert rec.feed_pcm16(speech_frame * 5) == []
    assert rec.feed_pcm16(silent_frame * 8) == []  # 触发 hold
    assert turn.calls == 1
    # 用户继续说话 -> 重置 _turn_checked，不提前切句
    assert rec.feed_pcm16(speech_frame * 4) == []
    assert asr.calls == 0
    # 现在模型判定说完
    turn.prob = 0.90
    evs = rec.feed_pcm16(silent_frame * 7)
    assert len(evs) == 1
    assert evs[0]["text"] == "前半句后半句"
    assert turn.calls == 2
