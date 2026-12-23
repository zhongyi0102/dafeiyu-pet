# -*- coding: utf-8 -*-
"""test_voice_phase2_pipeline.py — Phase 2 单测：Fish WS 双轨与熔断、生产/消费预取流水线、首句激进切分。"""
from __future__ import annotations

import io
import struct
import threading
import wave

import ormsgpack

from petcore.voice.fish_tts import pcm_to_wav
from petcore.voice.fish_ws_client import (
    FishWsCircuitBreaker,
    fish_dual_track_stream,
    fish_ws_tts_stream,
)
from petcore.voice.live_dialogue import StreamingSentenceSplitter
from petcore.voice.live_playback import (
    LiveAudioPlayer,
    LiveTurnSynthWorker,
    stream_fish_to_player,
)


def _pcm16(n_samples: int, amp: int = 3000) -> bytes:
    seq = ([amp, -amp] * ((n_samples + 1) // 2))[:n_samples]
    return struct.pack("<%dh" % n_samples, *seq)


def _wav16(n_samples: int = 2205, sr: int = 44100, amp: int = 3000) -> bytes:
    return pcm_to_wav(_pcm16(n_samples, amp=amp), sample_rate=sr)


class _FakeWsConn:
    def __init__(self, frames: list[bytes | Exception]) -> None:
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
        nxt = self._frames.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


# ---------------------------------------------------------------------------
# 1. Fish WS MessagePack 协议 + 1.5s 首包超时 + 60s 熔断 + HTTP 回退
# ---------------------------------------------------------------------------

def test_fish_ws_stream_msgpack_success():
    pcm = _pcm16(4410, amp=2600)
    frames = [
        ormsgpack.packb({"event": "audio", "audio": pcm[:1001]}),
        ormsgpack.packb({"event": "audio", "audio": pcm[1001:]}),
        ormsgpack.packb({"event": "finish"}),
    ]
    conn = _FakeWsConn(frames)
    cb = FishWsCircuitBreaker(open_sec=60.0)
    chunks: list[bytes] = []

    wav, err = fish_ws_tts_stream(
        {"fish_api_key": "sk-ws-test", "fish_model": "s3-pro"},
        "你好呀",
        sample_rate=44100,
        on_pcm_chunk=chunks.append,
        circuit=cb,
        ws_connect=lambda *_a, **_k: conn,
    )
    assert err == "" and wav is not None
    assert cb.is_open() is False
    assert [m["event"] for m in conn.sent] == ["start", "text", "stop"]
    assert all(len(c) % 2 == 0 for c in chunks)
    assert b"".join(chunks) == pcm
    with wave.open(io.BytesIO(wav), "rb") as wf:
        assert wf.getframerate() == 44100
        assert wf.getnframes() == 4410


def test_fish_ws_first_chunk_timeout_trips_60s_circuit_and_falls_back_http():
    now = [500.0]
    cb = FishWsCircuitBreaker(open_sec=60.0, clock=lambda: now[0])
    ws_calls = [0]
    http_calls = [0]
    fallback_wav = _wav16(2205)

    def fake_ws_connect(*_a, **_k):
        ws_calls[0] += 1
        return _FakeWsConn([TimeoutError("first chunk timeout")])

    def fake_http(cfg, text, **kw):
        del cfg, text, kw
        http_calls[0] += 1
        return fallback_wav, ""

    # 第 1 次：WS 首包超时 -> 触发 60s 熔断 -> 立即无感回退 HTTP
    wav1, err1 = fish_dual_track_stream(
        {"fish_api_key": "sk-ws-fb"},
        "第一句",
        first_chunk_timeout=1.5,
        circuit=cb,
        ws_connect=fake_ws_connect,
        http_stream_fn=fake_http,
    )
    assert err1 == "" and wav1 == fallback_wav
    assert ws_calls[0] == 1 and http_calls[0] == 1
    assert cb.is_open() is True
    assert cb.remaining_sec() == 60.0

    # 30s 后仍在熔断期内：直接跳过 WS 走 HTTP
    now[0] += 30.0
    wav2, err2 = fish_dual_track_stream(
        {"fish_api_key": "sk-ws-fb"},
        "第二句",
        circuit=cb,
        ws_connect=fake_ws_connect,
        http_stream_fn=fake_http,
    )
    assert err2 == "" and wav2 == fallback_wav
    assert ws_calls[0] == 1 and http_calls[0] == 2

    # 满 60s 后熔断恢复，允许重新探测 WS
    now[0] += 31.0
    assert cb.is_open() is False


# ---------------------------------------------------------------------------
# 2. LiveTurnSynthWorker 生产/消费并发预取流水线
# ---------------------------------------------------------------------------

def test_live_turn_worker_prefetches_next_sentence_during_playback():
    s2_started = threading.Event()
    release_play1 = threading.Event()
    submitted: list[bytes] = []

    class _BlockingBridge:
        def is_stale(self, _tid: int) -> bool:
            return False

        def submit_synthesized_wav(self, _tid: int, wav: bytes) -> bool:
            submitted.append(wav)
            if len(submitted) == 1:
                # 模拟第 1 句正在播放，等待第 2 句在后台开始合成
                release_play1.wait(timeout=2.0)
            return True

    def synth_fn(sent: str):
        if sent == "第二句。":
            s2_started.set()
        return _wav16(1102), ""

    worker = LiveTurnSynthWorker(1, _BlockingBridge(), synth_fn)
    worker.enqueue(["第一句。", "第二句。"])
    worker.finish()

    # 关键断言：第 1 句尚未播完（release_play1 未放行）时，第 2 句已在后台并发开始合成！
    assert s2_started.wait(timeout=2.0), "第 2 句未在第 1 句播放期间并发预取"
    release_play1.set()

    full_wav, ok = worker.wait_and_collect(timeout=3.0)
    assert ok is True
    assert len(submitted) == 2
    with wave.open(io.BytesIO(full_wav), "rb") as wf:
        assert wf.getnframes() == 2204


# ---------------------------------------------------------------------------
# 3. stream_fish_to_player 走 effective_voice_volume + StreamingAudioAssembler
# ---------------------------------------------------------------------------

def test_stream_fish_to_player_no_chunk_duplication(monkeypatch):
    """回归防线：20 块连续 PCM 流式喂入，播放总字节数必须严格等于原始总字节数（绝不 O(N^2) 重复）。"""
    monkeypatch.setenv("DFY_TEST_MODE", "0")
    received: list[bytes] = []

    class _CapturePlayer(LiveAudioPlayer):
        def play_pcm_stream(self, pcm_iter, *, sample_rate=44100, volume=None, **kw):
            del sample_rate, volume, kw
            received.extend(pcm_iter)
            return len(received) > 0

    chunk = _pcm16(1024, amp=2500)
    n_chunks = 20

    def fake_fish(cfg, text, **kw):
        del cfg, text
        cb = kw.get("on_pcm_chunk")
        for _ in range(n_chunks):
            cb(chunk)
        return pcm_to_wav(chunk * n_chunks, sample_rate=44100), ""

    wav, err, played = stream_fish_to_player(
        {"volume": 80}, "测试连续流", _CapturePlayer(), fish_stream_fn=fake_fish,
    )
    assert err == "" and wav is not None and played is True
    assert len(b"".join(received)) == len(chunk) * n_chunks


def test_stream_fish_to_player_applies_night_volume_and_assembler(monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "0")
    monkeypatch.setattr("petcore.voice.night_mode.is_night_whisper_time", lambda *_a, **_k: True)
    seen_vol: list[float] = []

    class _FakePlayer(LiveAudioPlayer):
        def play_pcm_stream(self, pcm_iter, *, sample_rate=44100, volume=None, **kw):
            del sample_rate, kw
            seen_vol.append(float(volume))
            chunks = list(pcm_iter)
            return len(chunks) > 0

    pcm = _pcm16(4410, amp=3000)

    def fake_fish(cfg, text, **kw):
        del cfg, text
        cb = kw.get("on_pcm_chunk")
        if callable(cb):
            cb(pcm[:4410])
            cb(pcm[4410:])
        return pcm_to_wav(pcm, sample_rate=44100), ""

    wav, err, played = stream_fish_to_player(
        {"volume": 80, "night_whisper_auto": True},
        "晚安呀",
        _FakePlayer(),
        fish_stream_fn=fake_fish,
    )
    assert err == "" and wav is not None and played is True
    # 深夜柔化 80 * 0.80 = 64
    assert seen_vol == [64.0]


# ---------------------------------------------------------------------------
# 4. StreamingSentenceSplitter 首句激进切分（，/、/： 且 >= 6 字）+ 后续句末切分
# ---------------------------------------------------------------------------

def test_aggressive_first_sentence_6_chars_and_natural_subsequent_sentences():
    splitter = StreamingSentenceSplitter()
    # 首句 6 字遇逗号/顿号/冒号立即切出
    for sample, expected_first in (
        ("我刚刚看到了，后面还有很长的话要说。", "我刚刚看到了，"),
        ("苹果香蕉橘子、西瓜草莓蓝莓都很好吃。", "苹果香蕉橘子、"),
        ("重点只有一条：千万不要忘记先跑测试。", "重点只有一条："),
    ):
        splitter.reset()
        emitted: list[str] = []
        for ch in sample:
            emitted.extend(splitter.feed(ch))
        emitted.extend(splitter.flush())
        assert emitted[0] == expected_first
        # 后续句保持完整句末切分，不因逗号/顿号被切碎
        assert len(emitted) == 2

    # 后续长句含多个逗号（< max_chars）不会在逗号处切碎，保持自然韵律
    splitter.reset()
    text = "我刚刚看到了，今天早上起来，洗完脸，吃过早饭，然后就去写代码了。"
    out: list[str] = []
    for ch in text:
        out.extend(splitter.feed(ch))
    out.extend(splitter.flush())
    assert out == ["我刚刚看到了，", "今天早上起来，洗完脸，吃过早饭，然后就去写代码了。"]
