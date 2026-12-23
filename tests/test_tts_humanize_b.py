# -*- coding: utf-8 -*-
"""test_tts_humanize_b.py — Fish Audio 方案 B（韵律预处理 + 真实换气库 + 尾音松弛与微饱和）隔离单测。"""
from __future__ import annotations

import io
import os
import random
import re
import shutil
import tempfile
import time
import wave

import numpy as np
import pyloudnorm as pyln

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTDIR = os.path.join(tempfile.gettempdir(), "dfy-tts-humanize-b")
shutil.rmtree(TESTDIR, ignore_errors=True)
os.makedirs(TESTDIR, exist_ok=True)
os.environ["DFY_APP_DIR"] = TESTDIR
os.environ["DFY_BUNDLE_DIR"] = BASE
os.environ["DFY_TEST_MODE"] = "1"

import petcore.consts as _consts  # noqa: E402

_consts.APP_DIR = TESTDIR
assert _consts.APP_DIR == TESTDIR, "测试隔离失败"

from petcore.voice import tts  # noqa: E402
from petcore.voice.breath_mixer import clear_breath_cache, inject_real_breaths  # noqa: E402
from petcore.voice.fish_tts import _build_fish_request, pcm_to_wav  # noqa: E402
from petcore.voice.prosody_prep import prepare_fish_prosody  # noqa: E402
from petcore.voice.tts_mastering import (  # noqa: E402
    _apply_even_harmonic_warmth,
    master_tts_wav,
)


def _write_wav(path: str, samples: np.ndarray, sr: int = 48000) -> None:
    pcm = np.rint(np.clip(samples, -1.0, 1.0) * 32767.0).astype("<i2")
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def _decode_mono(wav_bytes: bytes) -> tuple[np.ndarray, int]:
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        sr = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    arr = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    return arr, sr


def _make_tone(dur_sec: float, sr: int, freq: float, amp: float = 0.25) -> np.ndarray:
    t = np.linspace(0.0, dur_sec, int(round(sr * dur_sec)), endpoint=False, dtype=np.float64)
    return (amp * np.sin(2.0 * np.pi * freq * t)).astype(np.float32)


def _make_speech_with_pauses(sr: int = 44100, pause_sec: float = 0.55, n_pauses: int = 2) -> np.ndarray:
    """构造含多段句间静音的模拟语音波形（总长 > 1.5s）。"""
    parts: list[np.ndarray] = []
    for i in range(n_pauses + 1):
        t = np.linspace(0.0, 0.55, int(round(sr * 0.55)), endpoint=False, dtype=np.float64)
        seg = 0.20 * (
            0.6 * np.sin(2.0 * np.pi * 240.0 * t)
            + 0.3 * np.sin(2.0 * np.pi * 520.0 * t)
            + 0.1 * np.sin(2.0 * np.pi * 1400.0 * t)
        )
        parts.append(seg.astype(np.float32))
        if i < n_pauses:
            parts.append(np.zeros(int(round(sr * pause_sec)), dtype=np.float32))
    return np.concatenate(parts).reshape(1, -1)


# ---------------------------------------------------------------------------
# 1. prepare_fish_prosody：诗词/长句克制插 [pause]、短句不动、已有标签不重复
# ---------------------------------------------------------------------------


def test_prosody_prep_poetry_and_long_sentences():
    poem = "众里寻他千百度，蓦然回首，那人却在灯火阑珊处。"
    out = prepare_fish_prosody(poem)
    pauses = re.findall(r"\[pause\]", out)
    assert 1 <= len(pauses) <= 3
    assert "[pause] 蓦然回首" in out

    couplet = "床前明月光，疑是地上霜。举头望明月，低头思故乡。"
    out_c = prepare_fish_prosody(couplet)
    assert 1 <= len(re.findall(r"\[pause\]", out_c)) <= 3

    long_chat = (
        "我今天本来想早点睡的，可是突然想到还有一件事没做完，"
        "然后就一直忙到了现在，不过总算是把所有细节都搞定了。"
    )
    out_l = prepare_fish_prosody(long_chat)
    assert 1 <= len(re.findall(r"\[pause\]", out_l)) <= 4


def test_prosody_prep_short_existing_tags_and_markdown():
    # 超短句（<14字）不乱插 [pause]
    short = "你好呀，今天开心吗？"
    assert prepare_fish_prosody(short) == short
    assert "[pause]" not in prepare_fish_prosody(short)

    # 已有 [pause] 标签绝不重复插
    already = "众里寻他千百度，[pause] 蓦然回首，那人却在灯火阑珊处。"
    assert prepare_fish_prosody(already) == already

    # 剥离 Markdown 残余符号，保留标点与语义
    md = "**太好了！**`代码`已经跑通了，[点这里](https://example.com)看看"
    cleaned = prepare_fish_prosody(md)
    assert "**" not in cleaned and "`" not in cleaned and "https://" not in cleaned
    assert "太好了！代码已经跑通了，点这里看看" in cleaned

    # 流式模式极轻量：不插 [pause]
    poem = "众里寻他千百度，蓦然回首，那人却在灯火阑珊处。"
    assert "[pause]" not in prepare_fish_prosody(poem, streaming=True)


def test_build_fish_request_respects_prosody_toggle():
    poem = "众里寻他千百度，蓦然回首，那人却在灯火阑珊处。"
    req_on, err1 = _build_fish_request({"fish_api_key": "sk-t"}, poem, latency="normal")
    assert err1 == "" and req_on is not None
    assert "[pause]" in req_on["payload"]["text"]

    req_off, err2 = _build_fish_request(
        {"fish_api_key": "sk-t", "fish_prosody_prep": False}, poem, latency="normal",
    )
    assert err2 == "" and req_off is not None
    assert "[pause]" not in req_off["payload"]["text"]

    req_stream, err3 = _build_fish_request({"fish_api_key": "sk-t"}, poem, latency="balanced")
    assert err3 == "" and req_stream is not None
    assert "[pause]" not in req_stream["payload"]["text"]


# ---------------------------------------------------------------------------
# 2. inject_real_breaths：仅 >=400ms 句间停顿触发、连续不重复、电平 -18~-24dB、安全 no-op
# ---------------------------------------------------------------------------


def test_breath_mixer_pause_threshold_level_and_non_repeat():
    clear_breath_cache()
    bdir = os.path.join(TESTDIR, "breaths_synth")
    shutil.rmtree(bdir, ignore_errors=True)
    os.makedirs(bdir, exist_ok=True)
    # 两条频率截然不同的合成换气样本（500Hz vs 1900Hz），用于验证连续不重复
    _write_wav(os.path.join(bdir, "b1.wav"), _make_tone(0.18, 48000, 500.0, amp=0.3), sr=48000)
    _write_wav(os.path.join(bdir, "b2.wav"), _make_tone(0.18, 48000, 1900.0, amp=0.3), sr=48000)

    sr = 44100
    # (a) 短停顿（220ms < 400ms）不触发
    short_pause_audio = _make_speech_with_pauses(sr=sr, pause_sec=0.22, n_pauses=2)
    out_short = inject_real_breaths(
        short_pause_audio, sr, breath_dir=bdir, enabled=True, prob=1.0, min_pause_ms=400.0,
    )
    assert np.allclose(out_short, short_pause_audio)

    # (b) 3 个 >=400ms 句间停顿：全部触发、连续绝不重复同一条、电平低于主声 -18~-24 dB
    audio = _make_speech_with_pauses(sr=sr, pause_sec=0.55, n_pauses=3)
    speech_rms = float(np.sqrt(np.mean(audio[0, : int(sr * 0.50)] ** 2)))
    out = inject_real_breaths(
        audio, sr, breath_dir=bdir, enabled=True, prob=1.0,
        min_pause_ms=400.0, rel_db=-20.0, rng=random.Random(42),
    )

    seg_len = int(round(sr * 0.55))
    dom_freqs: list[float] = []
    for idx in range(3):
        p_start = seg_len * (2 * idx + 1)
        p_end = p_start + seg_len
        diff = out[0, p_start:p_end] - audio[0, p_start:p_end]
        nz = np.flatnonzero(np.abs(diff) > 1e-6)
        assert nz.size > 100, f"第 {idx} 个停顿未混入换气"
        # 混入位于静音段尾部（下一句开口前约 70ms）
        tail_gap_ms = (diff.size - nz[-1]) * 1000.0 / sr
        assert 40.0 <= tail_gap_ms <= 110.0, f"换气位置偏离下一句开口前 70ms: {tail_gap_ms:.1f}ms"
        # 电平校验：相对主声 -18 ~ -24 dB
        b_slice = diff[nz[0] : nz[-1] + 1]
        b_rms = float(np.sqrt(np.mean(b_slice ** 2)))
        rel = 20.0 * np.log10(b_rms / speech_rms)
        assert -24.0 <= rel <= -18.0, f"换气相对电平超界: {rel:.2f} dB"
        # 主频区分 b1(500Hz) 与 b2(1900Hz)
        spec = np.abs(np.fft.rfft(b_slice))
        freqs = np.fft.rfftfreq(b_slice.size, d=1.0 / sr)
        dom_freqs.append(float(freqs[int(np.argmax(spec))]))

    for a, b in zip(dom_freqs, dom_freqs[1:]):
        assert abs(a - b) > 500.0, f"连续两次抽到同一条换气样本: {dom_freqs}"


def test_breath_mixer_missing_dir_and_short_audio_noop():
    sr = 44100
    audio = _make_speech_with_pauses(sr=sr, pause_sec=0.55, n_pauses=2)
    missing = os.path.join(TESTDIR, "nonexistent_breath_dir_xyz")
    out_missing = inject_real_breaths(audio, sr, breath_dir=missing, enabled=True, prob=1.0)
    assert np.array_equal(out_missing, audio)

    # 短音频 (<1.5s) 安全原样返回
    short = _make_tone(0.8, sr, 240.0).reshape(1, -1)
    out_short = inject_real_breaths(short, sr, enabled=True, prob=1.0)
    assert np.array_equal(out_short, short)


# ---------------------------------------------------------------------------
# 3. master_tts_wav：尾音松弛、偶次微饱和无削波且低 THD、耗时 <100ms、-16 LUFS
# ---------------------------------------------------------------------------


def test_even_harmonic_warmth_low_thd_and_zero_dc():
    sr = 44100
    t = np.linspace(0.0, 1.0, sr, endpoint=False, dtype=np.float64)
    sig = (0.5 * np.sin(2.0 * np.pi * 400.0 * t)).astype(np.float32).reshape(1, -1)
    warm = _apply_even_harmonic_warmth(sig)
    # 均值近零（无直流漂移）
    assert abs(float(np.mean(warm))) < 1e-5
    # 测量 THD < 1%
    spec = np.abs(np.fft.rfft(warm[0].astype(np.float64)))
    freqs = np.fft.rfftfreq(sr, d=1.0 / sr)
    f1 = spec[int(np.argmin(np.abs(freqs - 400.0)))]
    f2 = spec[int(np.argmin(np.abs(freqs - 800.0)))]
    thd = f2 / max(f1, 1e-12)
    assert 0.0005 < thd < 0.01, f"偶次谐波 THD 超出预期 (<1%): {thd * 100:.3f}%"


def test_master_tts_wav_tail_relaxation_lufs_and_latency():
    sr = 44100
    dur = 1.5
    t = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float64)
    # 含 240Hz 基频 + 6500Hz 高频成分，用于验证最后 90ms 淡出与高频压暗
    sig = 0.08 * (
        0.65 * np.sin(2.0 * np.pi * 240.0 * t)
        + 0.35 * np.sin(2.0 * np.pi * 6500.0 * t)
    )
    pcm = np.rint(np.clip(sig, -1.0, 1.0) * 32767.0).astype("<i2")
    raw_wav = pcm_to_wav(pcm.tobytes(), sample_rate=sr, channels=1, sample_width=2)

    # 预热一次
    _ = master_tts_wav(raw_wav, enabled=True, target_lufs=-16.0, enable_breath=True)

    t0 = time.perf_counter()
    out_wav = master_tts_wav(raw_wav, enabled=True, target_lufs=-16.0, enable_breath=True)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 100.0, f"母带链耗时过长: {elapsed_ms:.1f}ms"

    samples, out_sr = _decode_mono(out_wav)
    assert out_sr == sr
    # 无削波（< -1 dBFS ≈ 0.892，留 16-bit 量化余量 <= 0.90）
    peak = float(np.max(np.abs(samples)))
    assert peak <= 0.90, f"峰值超出 -1 dBFS: {peak:.4f}"
    # 响度接近 -16 LUFS
    loud = float(pyln.Meter(sr).integrated_loudness(samples))
    assert -18.0 <= loud <= -14.0, f"响度偏离 -16 LUFS: {loud:.2f}"

    # 尾音松弛校验：最后 20ms 能量显著低于中段，且末尾高频相对基频被明显压暗
    mid = samples[int(sr * 0.6) : int(sr * 0.7)]
    tail_end = samples[-int(sr * 0.02) :]
    assert float(np.sqrt(np.mean(tail_end ** 2))) < float(np.sqrt(np.mean(mid ** 2))) * 0.35

    tail_zone = samples[-int(sr * 0.06) : -int(sr * 0.01)]
    mid_spec = np.abs(np.fft.rfft(mid))
    mid_f = np.fft.rfftfreq(mid.size, d=1.0 / sr)
    tail_spec = np.abs(np.fft.rfft(tail_zone))
    tail_f = np.fft.rfftfreq(tail_zone.size, d=1.0 / sr)
    mid_ratio = mid_spec[np.argmin(np.abs(mid_f - 6500.0))] / max(mid_spec[np.argmin(np.abs(mid_f - 240.0))], 1e-9)
    tail_ratio = tail_spec[np.argmin(np.abs(tail_f - 6500.0))] / max(tail_spec[np.argmin(np.abs(tail_f - 240.0))], 1e-9)
    assert tail_ratio < mid_ratio * 0.75, f"尾音高频未明显压暗: mid={mid_ratio:.3f}, tail={tail_ratio:.3f}"


def test_synthesize_passes_tts_real_breath_flag(monkeypatch):
    seen: list[bool] = []
    pcm = np.rint(_make_tone(0.4, 44100, 300.0, amp=0.1) * 32767.0).astype("<i2")
    raw_wav = pcm_to_wav(pcm.tobytes(), sample_rate=44100)

    monkeypatch.setattr("petcore.voice.fish_tts.fish_tts", lambda *a, **k: (raw_wav, ""))

    def fake_master(wav_bytes, *, enabled=True, target_lufs=-16.0, enable_breath=True, breath_dir=""):
        del enabled, target_lufs, breath_dir
        seen.append(bool(enable_breath))
        return wav_bytes

    monkeypatch.setattr("petcore.voice.tts_mastering.master_tts_wav", fake_master)

    w1, e1 = tts.synthesize({"engine": "fish", "tts_mastering": True, "tts_real_breath": True}, "你好")
    w2, e2 = tts.synthesize({"engine": "fish", "tts_mastering": True, "tts_real_breath": False}, "你好")
    assert e1 == "" and e2 == "" and w1 == raw_wav and w2 == raw_wav
    assert seen == [True, False]
