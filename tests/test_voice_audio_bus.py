# -*- coding: utf-8 -*-
"""test_voice_audio_bus.py — Phase 1 单测：统一音频总线、打断前滚缓冲、尾音保护、VoicePlayer、深夜时段、Fish 头解析与边下边播。"""
from __future__ import annotations

import datetime
import io
import math
import os
import struct
import types
import wave

import numpy as np

from petcore.voice.audio_bus import (
    DEFAULT_TARGET_RMS,
    BargeInPrerollBuffer,
    TailEchoGuard,
    UnifiedAudioBus,
    apply_fade_pcm16,
    normalize_master_pcm16,
)
from petcore.voice.coordinator import VoiceCoordinator
from petcore.voice.fish_tts import _get_fish_session, fish_tts_stream, pcm_to_wav
from petcore.voice.tts import VoicePlayer
from petcore.voice.voice_polish import DAY_PRESET, NIGHT_WHISPER_PRESET, select_voice_preset


def _sine_pcm16(n_samples: int, sr: int = 16000, freq: float = 440.0, amp: float = 0.2) -> bytes:
    t = np.arange(n_samples, dtype=np.float32) / float(sr)
    sig = amp * np.sin(2.0 * math.pi * freq * t)
    return np.round(np.clip(sig, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()


def _make_wav(pcm16: bytes, sr: int = 16000, ch: int = 1, sw: int = 2) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(ch)
        wf.setsampwidth(sw)
        wf.setframerate(sr)
        wf.writeframes(pcm16)
    return buf.getvalue()


class _FakeResidentSD:
    def __init__(self) -> None:
        self.open_count = 0
        self.close_count = 0
        self.writes: list[bytes] = []
        self.last_kwargs: dict = {}

    def RawOutputStream(self, **kwargs):
        sd_ref = self
        sd_ref.last_kwargs = dict(kwargs)

        class _Stream:
            def start(self):
                sd_ref.open_count += 1

            def write(self, data: bytes):
                sd_ref.writes.append(bytes(data))

            def stop(self):
                pass

            def close(self):
                sd_ref.close_count += 1

        return _Stream()


# ---------------------------------------------------------------------------
# 1. UnifiedAudioBus: 常驻流、测试模式零声卡、20ms 淡入淡出、-18dBFS + tanh
# ---------------------------------------------------------------------------

def test_audio_bus_test_mode_never_touches_sounddevice(monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    fake_sd = _FakeResidentSD()
    bus = UnifiedAudioBus(sd_module=fake_sd, idle_close_sec=0.5)
    try:
        pcm = _sine_pcm16(1600, sr=16000)
        assert bus.play_pcm(pcm, 16000, block=True) is False
        assert bus.play_wav_bytes(_make_wav(pcm, sr=16000), block=True) is False
        assert fake_sd.open_count == 0
    finally:
        bus.close()


def test_audio_bus_resident_stream_reused_and_observer_called(monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "0")
    fake_sd = _FakeResidentSD()
    bus = UnifiedAudioBus(sd_module=fake_sd, idle_close_sec=1.5)
    observed: list[tuple[bytes, int]] = []
    bus.set_pcm_observer(lambda data, sr: observed.append((data, sr)))
    try:
        pcm = _sine_pcm16(3200, sr=16000, amp=0.15)
        wav = _make_wav(pcm, sr=16000)
        assert bus.play_wav_bytes(wav, volume=100, cfg={"night_whisper_auto": False}, block=True) is True
        assert bus.play_wav_bytes(wav, volume=100, cfg={"night_whisper_auto": False}, block=True) is True
        # 两次连续播放复用同一个常驻 RawOutputStream，避免反复开关声卡爆音
        assert fake_sd.open_count == 1
        assert len(fake_sd.writes) >= 2
        assert observed and all(sr == 16000 for _, sr in observed)
    finally:
        bus.close()


def test_audio_bus_fade_loudness_and_soft_limit():
    sr = 16000
    # 极弱信号应被拉齐至接近 -18 dBFS (DEFAULT_TARGET_RMS ~= 0.1259)
    quiet = _sine_pcm16(sr // 2, sr=sr, amp=0.05)
    normed = normalize_master_pcm16(quiet, sr, fade_in_ms=20.0, fade_out_ms=20.0)
    arr = np.frombuffer(normed, dtype="<i2").astype(np.float32) / 32768.0
    mid = arr[sr // 10 : -sr // 10]
    mid_rms = float(np.sqrt(np.mean(mid * mid)))
    assert abs(mid_rms - DEFAULT_TARGET_RMS) < 0.03
    # 20ms 首尾淡入淡出：首尾样本接近 0
    assert abs(float(arr[0])) < 0.005
    assert abs(float(arr[-1])) < 0.005

    # 超大增益经 tanh 软限幅后绝不硬削波溢出
    loud = _sine_pcm16(sr // 4, sr=sr, amp=0.98)
    limited = normalize_master_pcm16(loud, sr, target_rms=0.0, volume_scale=1.5, fade_in_ms=0.0, fade_out_ms=0.0)
    lim_arr = np.frombuffer(limited, dtype="<i2").astype(np.float32) / 32768.0
    assert float(np.max(np.abs(lim_arr))) <= 0.93

    faded = apply_fade_pcm16(loud, sr, fade_in_ms=20.0, fade_out_ms=20.0)
    f_arr = np.frombuffer(faded, dtype="<i2").astype(np.float32) / 32768.0
    assert abs(float(f_arr[0])) < 0.005 and abs(float(f_arr[-1])) < 0.005


# ---------------------------------------------------------------------------
# 2. BargeInPrerollBuffer（400ms 环形缓冲，打断回吐 320ms）
# ---------------------------------------------------------------------------

def test_barge_in_preroll_buffer_ring_and_pop():
    buf = BargeInPrerollBuffer(sample_rate=16000, capacity_ms=400.0, preroll_ms=320.0)
    # 推入 500ms（16000 * 0.5 * 2 = 16000 bytes），应自动裁剪至 400ms (12800 bytes)
    chunk_100ms = struct.pack("<%dh" % 1600, *range(1600))
    for i in range(5):
        tagged = struct.pack("<%dh" % 1600, *([i + 1] * 1600))
        buf.push(tagged)
    assert buf.buffered_bytes() == 12800
    assert abs(buf.buffered_ms() - 400.0) < 0.5

    # peek 不清空，pop 吐出最后 320ms (10240 bytes) 且清空
    peeked = buf.peek_preroll()
    assert len(peeked) == 10240
    assert buf.buffered_bytes() == 12800

    popped = buf.pop_preroll()
    assert popped == peeked
    assert buf.buffered_bytes() == 0
    # 尾部应来自最后推入的块（值 5）
    tail_samples = np.frombuffer(popped[-200:], dtype="<i2")
    assert np.all(tail_samples == 5)
    assert len(chunk_100ms) == 3200


# ---------------------------------------------------------------------------
# 3. TailEchoGuard（TTS 结束 200ms 内 +0.15 VAD 阈值抬升）
# ---------------------------------------------------------------------------

def test_tail_echo_guard_200ms_window():
    now = [100.0]
    guard = TailEchoGuard(guard_ms=200.0, vad_boost=0.15, clock=lambda: now[0])

    assert guard.is_active() is False
    assert guard.vad_threshold_boost() == 0.0

    guard.mark_tts_start()
    assert guard.is_active() is False

    guard.mark_tts_end()
    assert guard.is_active() is True
    assert abs(guard.vad_threshold_boost() - 0.15) < 1e-6
    assert abs(guard.effective_threshold(0.50) - 0.65) < 1e-6

    now[0] = 100.199
    assert guard.is_active() is True
    assert abs(guard.vad_threshold_boost() - 0.15) < 1e-6

    now[0] = 100.200
    assert guard.is_active() is False
    assert guard.vad_threshold_boost() == 0.0
    assert abs(guard.effective_threshold(0.50) - 0.50) < 1e-6


# ---------------------------------------------------------------------------
# 4. VoicePlayer 走内存 audio_bus（无临时文件、补齐 polish + effective_voice_volume）
# ---------------------------------------------------------------------------

def test_voice_player_uses_memory_audio_bus_and_night_volume(monkeypatch):
    calls: list[dict] = []

    class _StubBus:
        def play_wav_bytes(self, wav_bytes, *, volume=None, cfg=None, **kw):
            calls.append({"len": len(wav_bytes), "volume": volume, "cfg": cfg})
            return True

        def state(self):
            return "stopped"

        def is_playing(self):
            return False

        def played_ratio(self):
            return 0.0

        def stop(self, fade_ms=None):
            return True

    vp = VoicePlayer(lambda: {"enabled": True, "volume": 80, "night_whisper_auto": True})
    vp._audio_bus = _StubBus()
    monkeypatch.setattr("petcore.voice.night_mode.is_night_whisper_time", lambda *_a, **_k: True)
    monkeypatch.setenv("DFY_VOICE_POLISH", "0")

    wav = _make_wav(_sine_pcm16(1600, sr=16000), sr=16000)
    vp._play_bytes(wav, 80)

    assert len(calls) == 1
    # 深夜模式 80 * 0.80 = 64
    assert calls[0]["volume"] == 64
    assert calls[0]["len"] == len(wav)


# ---------------------------------------------------------------------------
# 5. voice_polish 复用 night_mode 统一 22:30-07:00
# ---------------------------------------------------------------------------

def test_voice_polish_unifies_night_mode_2230_0700():
    assert select_voice_preset(now=datetime.time(22, 29)) == DAY_PRESET
    assert select_voice_preset(now=datetime.time(22, 30)) == NIGHT_WHISPER_PRESET
    assert select_voice_preset(hour=22, minute=30) == NIGHT_WHISPER_PRESET
    assert select_voice_preset(now=datetime.time(6, 59)) == NIGHT_WHISPER_PRESET
    assert select_voice_preset(now=datetime.time(7, 0)) == DAY_PRESET


# ---------------------------------------------------------------------------
# 6. fish_tts 连接池 + WAV 回退真实采样率/声道解析
# ---------------------------------------------------------------------------

def test_fish_tts_session_singleton_and_wav_header_real_sr(monkeypatch):
    assert _get_fish_session() is _get_fish_session()

    import requests

    # 模拟服务端回退返回 24kHz 双声道 WAV（而非入参请求的 44.1kHz 单声道）
    pcm_stereo = _sine_pcm16(2400 * 2, sr=24000, amp=0.25)
    real_wav = pcm_to_wav(pcm_stereo, sample_rate=24000, channels=2, sample_width=2)

    class _Resp:
        def __init__(self, code: int, chunks: list[bytes], text: str = "") -> None:
            self.status_code = code
            self._chunks = chunks
            self.text = text

        def iter_content(self, chunk_size: int = 4096):
            del chunk_size
            yield from self._chunks

        def close(self) -> None:
            pass

    resps = [
        _Resp(422, [], text="pcm not allowed"),
        _Resp(200, [real_wav[:18], real_wav[18:60], real_wav[60:]]),
    ]
    monkeypatch.setattr(requests, "post", lambda *a, **k: resps.pop(0))

    wav, err = fish_tts_stream(
        {"fish_api_key": "sk-test-sr"},
        "真实采样率解析",
        sample_rate=44100,
    )
    assert err == "" and wav is not None
    with wave.open(io.BytesIO(wav), "rb") as wf:
        assert wf.getframerate() == 24000
        assert wf.getnchannels() == 2
        assert wf.getsampwidth() == 2
        assert wf.getnframes() == 2400


# ---------------------------------------------------------------------------
# 7. coordinator 日常聊天 Fish 边下边播
# ---------------------------------------------------------------------------

def test_coordinator_try_stream_to_wav_supports_fish(monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    fake_wav = _make_wav(_sine_pcm16(2205, sr=44100), sr=44100)
    seen: list[dict] = []

    def fake_stream(cfg, text, lp, should_stop=None, **kw):
        seen.append({"lp": lp, "text": text, "volume": kw.get("volume"), "instruct": kw.get("instruct")})
        return fake_wav, "", True

    monkeypatch.setattr("petcore.voice.live_playback.stream_fish_to_player", fake_stream)
    app = types.SimpleNamespace(cfg={"voice": {"engine": "fish", "stream": True, "volume": 70}})
    vc = VoiceCoordinator(app=app, voice_factory=lambda: None, app_dir=os.getcwd())

    wav, err = vc._try_stream_to_wav(
        {"engine": "fish", "stream": True, "volume": 70, "night_whisper_auto": False},
        "你好鱼鱼",
        emotion="happy",
        instruct="轻声",
    )
    assert err == ""
    assert wav == fake_wav
    assert len(seen) == 1
    assert seen[0]["text"] == "你好鱼鱼"
    assert seen[0]["instruct"] == "轻声"
    assert seen[0]["volume"] == 70
