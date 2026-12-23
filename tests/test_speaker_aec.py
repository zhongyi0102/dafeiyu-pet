# -*- coding: utf-8 -*-
"""tests/test_speaker_aec.py — 轻量级 PC 扬声器回声消除（SpeakerReferenceAEC）单测。

覆盖：
  1. 无参考音频 / 静音参考时原样透传（零失真，erle_db == 0.0）
  2. 合成声学回声路径（延迟 + 衰减 / 多径）短暂收敛后 ERLE >= 10 dB
  3. 双讲保护（DTD）：近端人声叠加回声时，近端信号高相关保留且回声被抑制
  4. 44100Hz / 32000Hz 参考音频正确重采样至 16000Hz 并能正常消除回声
  5. FIFO 上限 1.5s 防无限增长、reset() 彻底复位、并发线程安全
  6. 512 采样（32ms）单帧 CPU 耗时远低于 5ms
  7. 零 Qt 依赖（AST 检查）
"""
import ast
import math
import os
import sys
import threading
import time

import numpy as np
import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

from petcore.voice.speaker_aec import (  # noqa: E402
    DEFAULT_SAMPLE_RATE,
    SpeakerReferenceAEC,
    resample_float32,
)


def _float_to_pcm16(x: np.ndarray) -> bytes:
    return np.clip(np.rint(x * 32768.0), -32768.0, 32767.0).astype("<i2").tobytes()


def _pcm16_to_float(raw: bytes) -> np.ndarray:
    return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0


def _speech_like_signal(n_samples: int, sr: int = 16000, seed: int = 42) -> np.ndarray:
    """生成带包络调制的类语音宽带测试信号（避免纯白噪与纯单频的极端假设）。"""
    rng = np.random.default_rng(seed)
    noise = rng.standard_normal(n_samples).astype(np.float32)
    # 简易一阶低通让频谱接近语音能量分布
    y = np.zeros_like(noise)
    acc = 0.0
    for i in range(n_samples):
        acc = 0.65 * acc + 0.35 * float(noise[i])
        y[i] = acc
    t = np.arange(n_samples, dtype=np.float32) / float(sr)
    envelope = 0.6 + 0.4 * np.sin(2.0 * math.pi * 3.5 * t)
    sig = y * envelope
    peak = float(np.max(np.abs(sig))) + 1e-8
    return (sig / peak * 0.55).astype(np.float32)


def _apply_acoustic_echo(ref: np.ndarray, delay: int = 48, gain: float = 0.45) -> np.ndarray:
    """模拟扬声器到麦克风的多径衰减回声路径（主径 + 两条反射径）。"""
    ir = np.zeros(delay + 25, dtype=np.float32)
    ir[delay] = gain
    ir[delay + 9] = -0.18 * gain
    ir[delay + 21] = 0.09 * gain
    return np.convolve(ref, ir, mode="full")[: ref.size].astype(np.float32)


class TestPassThrough:
    def test_no_reference_passes_mic_untouched(self):
        aec = SpeakerReferenceAEC()
        t = np.arange(512, dtype=np.float32) / float(DEFAULT_SAMPLE_RATE)
        mic = (0.4 * np.sin(2.0 * math.pi * 440.0 * t)).astype(np.float32)
        mic_pcm = _float_to_pcm16(mic)

        cleaned, erle_db = aec.cancel_echo_pcm16(mic_pcm)
        assert cleaned == mic_pcm
        assert erle_db == 0.0
        assert not aec.double_talk_active

    def test_near_silent_reference_passes_mic_untouched(self):
        aec = SpeakerReferenceAEC()
        silent_ref = _float_to_pcm16(np.zeros(1024, dtype=np.float32))
        aec.feed_reference_pcm16(silent_ref, sample_rate=16000)

        t = np.arange(512, dtype=np.float32) / float(DEFAULT_SAMPLE_RATE)
        mic_pcm = _float_to_pcm16((0.35 * np.sin(2.0 * math.pi * 520.0 * t)).astype(np.float32))

        cleaned, erle_db = aec.cancel_echo_pcm16(mic_pcm)
        assert cleaned == mic_pcm
        assert erle_db == 0.0

    def test_empty_input_safe(self):
        aec = SpeakerReferenceAEC()
        aec.feed_reference_pcm16(b"")
        cleaned, erle_db = aec.cancel_echo_pcm16(b"")
        assert cleaned == b""
        assert erle_db == 0.0


class TestEchoCancellation:
    def test_synthetic_echo_achieves_at_least_10db_erle(self):
        aec = SpeakerReferenceAEC(sample_rate=16000, filter_len=256, step_size=0.35)
        n_total = 16000  # 1.0s
        frame_len = 512
        ref = _speech_like_signal(n_total, sr=16000, seed=7)
        mic = _apply_acoustic_echo(ref, delay=64, gain=0.45)

        erle_history = []
        for pos in range(0, n_total - frame_len + 1, frame_len):
            ref_chunk = _float_to_pcm16(ref[pos : pos + frame_len])
            mic_chunk = _float_to_pcm16(mic[pos : pos + frame_len])
            aec.feed_reference_pcm16(ref_chunk, sample_rate=16000)
            _, erle_db = aec.cancel_echo_pcm16(mic_chunk)
            erle_history.append(erle_db)

        # 后半段（收敛后）平均 ERLE 应显著 >= 10 dB
        tail_mean_erle = float(np.mean(erle_history[len(erle_history) // 2 :]))
        assert tail_mean_erle >= 10.0, f"expected >= 10 dB ERLE, got {tail_mean_erle:.2f} dB"

    def test_double_talk_preserves_near_end_speech(self):
        # 向量化 NLMS 后端精确零相位双讲保护验证
        aec = SpeakerReferenceAEC(
            sample_rate=16000, filter_len=256, step_size=0.35, backend="nlms",
        )
        sr = 16000
        frame_len = 512
        # 前 0.8s 纯回声收敛，后 0.6s 近端人声（多谐波语音模型）叠加回声
        n_adapt = int(0.8 * sr)
        n_dt = int(0.6 * sr)
        n_total = n_adapt + n_dt

        ref = _speech_like_signal(n_total, sr=sr, seed=19)
        echo = _apply_acoustic_echo(ref, delay=40, gain=0.6)

        t_dt = np.arange(n_dt, dtype=np.float32) / float(sr)
        near_speech = (
            0.09 * np.sin(2.0 * math.pi * 260.0 * t_dt)
            + 0.06 * np.sin(2.0 * math.pi * 520.0 * t_dt + 0.5)
            + 0.04 * np.sin(2.0 * math.pi * 780.0 * t_dt + 1.1)
        ).astype(np.float32)
        near_full = np.zeros(n_total, dtype=np.float32)
        near_full[n_adapt:] = near_speech
        mic = echo + near_full

        cleaned_frames = []
        dtd_triggered = False
        for pos in range(0, n_total - frame_len + 1, frame_len):
            aec.feed_reference_pcm16(_float_to_pcm16(ref[pos : pos + frame_len]), sample_rate=sr)
            out_pcm, _ = aec.cancel_echo_pcm16(_float_to_pcm16(mic[pos : pos + frame_len]))
            cleaned_frames.append(_pcm16_to_float(out_pcm))
            if pos >= n_adapt and aec.double_talk_active:
                dtd_triggered = True

        cleaned = np.concatenate(cleaned_frames)
        # 截取双讲区间比较与真实近端信号的相关系数与回声残留能量
        end_idx = cleaned.size
        dt_out = cleaned[n_adapt:end_idx]
        dt_near = near_full[n_adapt:end_idx]
        dt_mic = mic[n_adapt:end_idx]

        corr_after = float(np.corrcoef(dt_out, dt_near)[0, 1])
        corr_before = float(np.corrcoef(dt_mic, dt_near)[0, 1])
        err_before = float(np.mean((dt_mic - dt_near) ** 2))
        err_after = float(np.mean((dt_out - dt_near) ** 2))
        echo_suppression_db = 10.0 * math.log10((err_before + 1e-12) / (err_after + 1e-12))

        assert dtd_triggered, "DTD should trigger during double-talk"
        assert corr_after > 0.95, f"near-end correlation too low: {corr_after:.3f}"
        assert corr_after > corr_before + 0.05, (
            f"AEC should improve near-end clarity: before={corr_before:.3f}, after={corr_after:.3f}"
        )
        assert echo_suppression_db >= 10.0, (
            f"echo suppression during double-talk too low: {echo_suppression_db:.2f} dB"
        )


class TestResamplingAndState:
    @pytest.mark.parametrize("src_sr", [44100, 32000])
    def test_resample_44100_and_32000_to_16000(self, src_sr: int):
        duration_s = 0.5
        n_src = int(round(src_sr * duration_s))
        t_src = np.arange(n_src, dtype=np.float32) / float(src_sr)
        sig_src = (0.5 * np.sin(2.0 * math.pi * 440.0 * t_src)).astype(np.float32)

        out = resample_float32(sig_src, src_sr, 16000)
        expected_len = int(round(16000 * duration_s))
        assert abs(out.size - expected_len) <= 1

        t_dst = np.arange(out.size, dtype=np.float32) / 16000.0
        ref_16k = (0.5 * np.sin(2.0 * math.pi * 440.0 * t_dst)).astype(np.float32)
        corr = float(np.corrcoef(out, ref_16k)[0, 1])
        assert corr > 0.995, f"resampled {src_sr}->16000 sine corr={corr:.4f}"

    @pytest.mark.parametrize("src_sr", [44100, 32000])
    def test_feed_high_sr_reference_cancels_16k_echo(self, src_sr: int):
        aec = SpeakerReferenceAEC(sample_rate=16000, filter_len=256, step_size=0.35)
        duration_s = 1.0
        n_src = int(round(src_sr * duration_s))
        ref_hi = _speech_like_signal(n_src, sr=src_sr, seed=101)
        ref_16k = resample_float32(ref_hi, src_sr, 16000)
        mic_16k = _apply_acoustic_echo(ref_16k, delay=32, gain=0.45)

        aec.feed_reference_pcm16(_float_to_pcm16(ref_hi), sample_rate=src_sr)
        assert aec.buffered_reference_samples == ref_16k.size

        frame_len = 512
        erles = []
        for pos in range(0, ref_16k.size - frame_len + 1, frame_len):
            _, erle_db = aec.cancel_echo_pcm16(_float_to_pcm16(mic_16k[pos : pos + frame_len]))
            erles.append(erle_db)

        assert float(np.mean(erles[len(erles) // 2 :])) >= 10.0

    def test_fifo_capped_at_1_5_seconds(self):
        aec = SpeakerReferenceAEC(sample_rate=16000, max_ref_seconds=1.5)
        # 写入 2.5s 数据，FIFO 必须被截断在 1.5s (24000 采样)
        chunk = _float_to_pcm16(np.full(16000, 0.2, dtype=np.float32))
        aec.feed_reference_pcm16(chunk, sample_rate=16000)
        aec.feed_reference_pcm16(chunk, sample_rate=16000)
        aec.feed_reference_pcm16(chunk[:16000], sample_rate=16000)
        assert aec.buffered_reference_samples == 24000

    def test_reset_clears_buffer_and_returns_to_passthrough(self):
        aec = SpeakerReferenceAEC()
        ref = _speech_like_signal(2048, sr=16000, seed=5)
        aec.feed_reference_pcm16(_float_to_pcm16(ref), sample_rate=16000)
        aec.cancel_echo_pcm16(_float_to_pcm16(ref[:512]))
        assert aec.buffered_reference_samples > 0

        aec.reset()
        assert aec.buffered_reference_samples == 0
        mic_pcm = _float_to_pcm16(ref[:512])
        cleaned, erle_db = aec.cancel_echo_pcm16(mic_pcm)
        assert cleaned == mic_pcm
        assert erle_db == 0.0

    def test_thread_safety_concurrent_feed_and_cancel(self):
        aec = SpeakerReferenceAEC()
        ref_pcm = _float_to_pcm16(_speech_like_signal(512, sr=16000, seed=3))
        errors: list[Exception] = []

        def producer():
            try:
                for _ in range(40):
                    aec.feed_reference_pcm16(ref_pcm, sample_rate=16000)
            except Exception as exc:
                errors.append(exc)

        def consumer():
            try:
                for _ in range(40):
                    cleaned, erle = aec.cancel_echo_pcm16(ref_pcm)
                    assert len(cleaned) == len(ref_pcm)
                    assert erle >= 0.0
            except Exception as exc:
                errors.append(exc)

        t1 = threading.Thread(target=producer)
        t2 = threading.Thread(target=consumer)
        t1.start()
        t2.start()
        t1.join(timeout=5.0)
        t2.join(timeout=5.0)
        assert not errors


class TestPerformanceAndArchitecture:
    def test_512_sample_frame_under_5ms(self):
        aec = SpeakerReferenceAEC(sample_rate=16000, filter_len=256)
        ref = _speech_like_signal(512 * 30, sr=16000, seed=11)
        mic = _apply_acoustic_echo(ref, delay=32, gain=0.4)
        frames = [
            (_float_to_pcm16(ref[i : i + 512]), _float_to_pcm16(mic[i : i + 512]))
            for i in range(0, 512 * 30, 512)
        ]

        # 预热 5 帧
        for r_pcm, m_pcm in frames[:5]:
            aec.feed_reference_pcm16(r_pcm, sample_rate=16000)
            aec.cancel_echo_pcm16(m_pcm)

        t0 = time.perf_counter()
        for r_pcm, m_pcm in frames[5:]:
            aec.feed_reference_pcm16(r_pcm, sample_rate=16000)
            aec.cancel_echo_pcm16(m_pcm)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0 / 25.0
        assert elapsed_ms < 5.0, f"512-sample frame took {elapsed_ms:.2f}ms (budget < 5ms)"

    def test_zero_qt_imports(self):
        src_path = os.path.join(BASE, "petcore", "voice", "speaker_aec.py")
        with open(src_path, "r", encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        qt_prefixes = ("PySide6", "PyQt5", "PyQt6")
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith(qt_prefixes), f"Qt import found: {alias.name}"
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                assert not mod.startswith(qt_prefixes), f"Qt import found: {mod}"
        assert os.path.getsize(src_path) <= 15 * 1024


class TestWebRtcAndNlmsBackends:
    def test_auto_prefers_webrtc_and_falls_back_to_nlms_on_missing_dep(self, monkeypatch):
        aec_auto = SpeakerReferenceAEC(sample_rate=16000)
        assert aec_auto.backend_name == "webrtc"

        aec_nlms = SpeakerReferenceAEC(sample_rate=16000, backend="nlms")
        assert aec_nlms.backend_name == "nlms"

        # 模拟 pywebrtc_audio 缺失时自动无感降级到向量化 NLMS
        import petcore.voice.speaker_aec as sa_mod

        def _boom(*_a, **_k):
            raise ImportError("no pywebrtc_audio")

        monkeypatch.setattr(sa_mod, "WebRtcAecBackend", _boom)
        aec_fb = SpeakerReferenceAEC(sample_rate=16000, backend="auto")
        assert aec_fb.backend_name == "nlms"

    def test_nlms_vectorized_echo_cancels_at_least_10db_erle(self):
        aec = SpeakerReferenceAEC(sample_rate=16000, filter_len=256, step_size=0.35, backend="nlms")
        n_total = 16000
        frame_len = 512
        ref = _speech_like_signal(n_total, sr=16000, seed=7)
        mic = _apply_acoustic_echo(ref, delay=64, gain=0.45)

        erles = []
        for pos in range(0, n_total - frame_len + 1, frame_len):
            aec.feed_reference_pcm16(_float_to_pcm16(ref[pos : pos + frame_len]), sample_rate=16000)
            _, erle_db = aec.cancel_echo_pcm16(_float_to_pcm16(mic[pos : pos + frame_len]))
            erles.append(erle_db)
        assert float(np.mean(erles[len(erles) // 2 :])) >= 10.0

    def test_webrtc_double_talk_preserves_near_end_energy_and_suppresses_echo(self):
        aec = SpeakerReferenceAEC(sample_rate=16000, backend="webrtc")
        assert aec.backend_name == "webrtc"
        sr = 16000
        frame_len = 512
        n_adapt = int(0.6 * sr)
        n_dt = int(0.6 * sr)
        n_total = n_adapt + n_dt

        ref = _speech_like_signal(n_total, sr=sr, seed=29)
        echo = _apply_acoustic_echo(ref, delay=40, gain=0.55)
        t_dt = np.arange(n_dt, dtype=np.float32) / float(sr)
        near = (0.14 * np.sin(2.0 * math.pi * 300.0 * t_dt)).astype(np.float32)
        mic = echo.copy()
        mic[n_adapt:] += near

        cleaned_frames = []
        for pos in range(0, n_total - frame_len + 1, frame_len):
            aec.feed_reference_pcm16(_float_to_pcm16(ref[pos : pos + frame_len]), sample_rate=sr)
            out_pcm, _ = aec.cancel_echo_pcm16(_float_to_pcm16(mic[pos : pos + frame_len]))
            cleaned_frames.append(_pcm16_to_float(out_pcm))
        cleaned = np.concatenate(cleaned_frames)
        # 纯回声段显著抑制，双讲段保留近端人声能量
        echo_only_rms = float(np.sqrt(np.mean(cleaned[n_adapt // 2 : n_adapt] ** 2)))
        dt_rms = float(np.sqrt(np.mean(cleaned[n_adapt:] ** 2)))
        assert dt_rms > echo_only_rms * 2.5
