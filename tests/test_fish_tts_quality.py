# -*- coding: utf-8 -*-
"""test_fish_tts_quality.py — Fish Audio 云端语音 4 项提质隔离单测。"""
from __future__ import annotations

import io
import os
import re
import shutil
import tempfile
import time
import wave

import numpy as np
import ormsgpack
import pyloudnorm as pyln
import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTDIR = os.path.join(tempfile.gettempdir(), "dfy-fish-tts-quality")
shutil.rmtree(TESTDIR, ignore_errors=True)
os.makedirs(TESTDIR, exist_ok=True)
os.environ["DFY_APP_DIR"] = TESTDIR
os.environ["DFY_BUNDLE_DIR"] = BASE
os.environ["DFY_TEST_MODE"] = "1"

import petcore.consts as _consts  # noqa: E402

_consts.APP_DIR = TESTDIR
assert _consts.APP_DIR == TESTDIR, "测试隔离失败"

from petcore.voice import tts  # noqa: E402
from petcore.voice.fish_tts import (  # noqa: E402
    DEFAULT_FISH_MODEL,
    FALLBACK_FISH_MODEL,
    _EMO_TO_TAG,
    _build_fish_request,
    fish_tts,
    inject_fish_emotion_tags,
    pcm_to_wav,
    reset_fish_model_fallback,
)
from petcore.voice.fish_ws_client import (  # noqa: E402
    FishWsCircuitBreaker,
    _build_ws_start_payload,
    fish_ws_tts_stream,
)
from petcore.voice.tts_mastering import master_tts_wav  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_fallback_cache():
    reset_fish_model_fallback()
    yield
    reset_fish_model_fallback()


def _make_speech_like_wav(
    dur_sec: float = 1.2,
    sr: int = 44100,
    amp: float = 0.06,
) -> bytes:
    """生成一段含基频+泛音的 16-bit 单声道测试 WAV（模拟偏轻人声）。"""
    t = np.linspace(0.0, dur_sec, int(sr * dur_sec), endpoint=False, dtype=np.float64)
    sig = (
        0.55 * np.sin(2.0 * np.pi * 240.0 * t)
        + 0.30 * np.sin(2.0 * np.pi * 480.0 * t)
        + 0.15 * np.sin(2.0 * np.pi * 1200.0 * t)
    )
    env = 0.6 + 0.4 * np.sin(2.0 * np.pi * 3.0 * t)
    pcm = np.rint(np.clip(sig * env * amp, -1.0, 1.0) * 32767.0).astype("<i2")
    return pcm_to_wav(pcm.tobytes(), sample_rate=sr, channels=1, sample_width=2)


class _FakeHttpResp:
    def __init__(self, status_code: int, content: bytes = b"", text: str = "") -> None:
        self.status_code = status_code
        self.content = content
        self.text = text


class _FakeWsConn:
    def __init__(self, frames: list[bytes]) -> None:
        self._frames = list(frames)
        self.sent: list[dict] = []

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False

    def send(self, raw: bytes) -> None:
        self.sent.append(ormsgpack.unpackb(raw))

    def recv(self, timeout: float = 1.5) -> bytes:
        del timeout
        if not self._frames:
            return ormsgpack.packb({"event": "finish"})
        return self._frames.pop(0)


# ---------------------------------------------------------------------------
# 1. 模型升级 s3-pro-free 与无感回退 s2.1-pro-free（HTTP + WS + 缓存）
# ---------------------------------------------------------------------------


def test_default_model_and_http_fallback_cached(monkeypatch):
    import requests

    assert DEFAULT_FISH_MODEL == "s3-pro-free"
    assert FALLBACK_FISH_MODEL == "s2.1-pro-free"

    good_wav = _make_speech_like_wav(dur_sec=0.3)
    seen_models: list[str] = []

    def fake_post(url, headers=None, json=None, timeout=None, stream=False):
        del url, json, timeout, stream
        m = (headers or {}).get("model", "")
        seen_models.append(m)
        if m == "s3-pro-free":
            return _FakeHttpResp(404, b"", "model not available")
        return _FakeHttpResp(200, good_wav, "")

    monkeypatch.setattr(requests, "post", fake_post)
    cfg = {"fish_api_key": "sk-test-fb"}

    wav1, err1 = fish_tts(cfg, "第一句测试")
    assert err1 == "" and wav1 is not None
    assert seen_models == ["s3-pro-free", "s2.1-pro-free"]

    # 第二句命中短暂回退缓存，不再重复撞墙 s3-pro-free
    wav2, err2 = fish_tts(cfg, "第二句测试")
    assert err2 == "" and wav2 is not None
    assert seen_models == ["s3-pro-free", "s2.1-pro-free", "s2.1-pro-free"]


def test_explicit_fish_model_priority():
    req, err = _build_fish_request(
        {"fish_api_key": "sk-test", "fish_model": "s2.1-pro-free"},
        "你好",
    )
    assert err == "" and req is not None
    assert req["headers"]["model"] == "s2.1-pro-free"


def test_ws_model_fallback_on_server_error():
    pcm = b"\x10\x00" * 1000
    seen_models: list[str] = []

    def fake_ws_connect(url, additional_headers=None, open_timeout=1.5):
        del url, open_timeout
        m = (additional_headers or {}).get("model", "")
        seen_models.append(m)
        if m == "s3-pro-free":
            return _FakeWsConn([ormsgpack.packb({"event": "error", "message": "model unavailable"})])
        return _FakeWsConn([
            ormsgpack.packb({"event": "audio", "audio": pcm}),
            ormsgpack.packb({"event": "finish"}),
        ])

    cb = FishWsCircuitBreaker(open_sec=60.0)
    wav, err = fish_ws_tts_stream(
        {"fish_api_key": "sk-ws-fb"},
        "通话测试",
        circuit=cb,
        ws_connect=fake_ws_connect,
    )
    assert err == "" and wav is not None
    assert seen_models == ["s3-pro-free", "s2.1-pro-free"]
    assert cb.is_open() is False


# ---------------------------------------------------------------------------
# 2. 锁音色采样参数（聊天语音条 vs 流式通话 + cfg 覆盖与钳制）
# ---------------------------------------------------------------------------


def test_sampling_params_chat_vs_stream_and_clamping():
    chat_req, err1 = _build_fish_request({"fish_api_key": "sk-t"}, "聊天语音条", latency="normal")
    assert err1 == "" and chat_req is not None
    assert chat_req["payload"]["temperature"] == 0.72
    assert chat_req["payload"]["top_p"] == 0.82
    assert chat_req["payload"]["chunk_length"] == 260

    stream_req, err2 = _build_fish_request({"fish_api_key": "sk-t"}, "流式通话", latency="balanced")
    assert err2 == "" and stream_req is not None
    assert stream_req["payload"]["temperature"] == 0.62
    assert stream_req["payload"]["top_p"] == 0.72
    assert stream_req["payload"]["chunk_length"] == 150

    ws_start = _build_ws_start_payload({}, sample_rate=44100)
    assert ws_start["request"]["temperature"] == 0.62
    assert ws_start["request"]["top_p"] == 0.72
    assert ws_start["request"]["chunk_length"] == 150

    # cfg 覆盖 + 范围安全钳制
    custom_cfg = {
        "fish_api_key": "sk-t",
        "fish_temperature": 9.9,
        "fish_top_p": -1.0,
        "fish_chunk_length": 999,
    }
    ov_req, err3 = _build_fish_request(custom_cfg, "覆盖测试", latency="normal")
    assert err3 == "" and ov_req is not None
    assert ov_req["payload"]["temperature"] == 1.0
    assert ov_req["payload"]["top_p"] == 0.1
    assert ov_req["payload"]["chunk_length"] == 300


# ---------------------------------------------------------------------------
# 3. 零延迟人声母带链：-16 LUFS、无削波、耗时 <100ms、安全回退与 synthesize 接入
# ---------------------------------------------------------------------------


def test_master_tts_wav_lufs_no_clip_and_latency():
    raw_wav = _make_speech_like_wav(dur_sec=1.2, sr=44100, amp=0.06)
    # 预热一次（避免首次 import/JIT 波动干扰计时）
    _ = master_tts_wav(raw_wav, enabled=True, target_lufs=-16.0)

    t0 = time.perf_counter()
    out_wav = master_tts_wav(raw_wav, enabled=True, target_lufs=-16.0)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert elapsed_ms < 100.0, f"母带链耗时过长: {elapsed_ms:.1f}ms"
    assert out_wav != raw_wav

    with wave.open(io.BytesIO(out_wav), "rb") as wf:
        sr = wf.getframerate()
        assert sr == 44100
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        samples = np.frombuffer(wf.readframes(wf.getnframes()), dtype="<i2").astype(np.float64) / 32768.0

    peak = float(np.max(np.abs(samples)))
    assert peak <= 0.98, f"出现削波风险: peak={peak:.4f}"

    loud = float(pyln.Meter(sr).integrated_loudness(samples))
    assert -18.0 <= loud <= -14.0, f"响度偏离 -16 LUFS: {loud:.2f}"


def test_master_tts_wav_disabled_and_bad_input_safe():
    raw_wav = _make_speech_like_wav(dur_sec=0.3)
    assert master_tts_wav(raw_wav, enabled=False) == raw_wav
    assert master_tts_wav(b"") == b""
    assert master_tts_wav(b"not-a-wav-file") == b"not-a-wav-file"
    assert master_tts_wav(b"RIFF" + b"\x00" * 60) == b"RIFF" + b"\x00" * 60


def test_synthesize_respects_tts_mastering_toggle(monkeypatch):
    raw_wav = _make_speech_like_wav(dur_sec=0.5)
    monkeypatch.setattr("petcore.voice.fish_tts.fish_tts", lambda *a, **k: (raw_wav, ""))

    w_on, err_on = tts.synthesize({"engine": "fish", "tts_mastering": True}, "你好")
    assert err_on == "" and w_on is not None and w_on != raw_wav

    w_off, err_off = tts.synthesize({"engine": "fish", "tts_mastering": False}, "你好")
    assert err_off == "" and w_off == raw_wav


# ---------------------------------------------------------------------------
# 4. 情绪标签克制化（不叠加多个标签）
# ---------------------------------------------------------------------------


def test_emotion_tags_restrained_no_stacking():
    tag_re = re.compile(r"\[[^\]]+\]")
    for emo, tag in _EMO_TO_TAG.items():
        assert len(tag_re.findall(tag)) == 1, f"_EMO_TO_TAG[{emo!r}] 不应叠加多标签: {tag!r}"

    out1 = inject_fish_emotion_tags("好吧，我祝你平安。", emotion="sad", instruct="低声略带哽咽")
    assert len(tag_re.findall(out1)) == 1

    out2 = inject_fish_emotion_tags("今天有点累。", emotion="sad")
    assert out2 == "[soft tone] 今天有点累。"
    assert len(tag_re.findall(out2)) == 1

    out3 = inject_fish_emotion_tags("[chuckle] 哈哈", emotion="happy", instruct="轻声")
    assert out3 == "[chuckle] 哈哈"
