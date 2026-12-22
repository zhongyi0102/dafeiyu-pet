# -*- coding: utf-8 -*-
"""test_fish_stream_bargein.py — Stage 2A：Fish 流式 PCM、首句抢跑断句、Silero VAD 智能打断单测。"""
from __future__ import annotations

import io
import struct
import threading
import time
import wave

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from petcore.chat.voice_call import VoiceCallEngine
from petcore.chat.voice_ptt import SAMPLE_RATE
from petcore.voice.fish_tts import fish_tts_stream, pcm_to_wav
from petcore.voice.live_dialogue import StreamingSentenceSplitter
from petcore.voice.live_playback import LiveAudioPlayer
from petcore.voice.voice_input import LocalSpeechRecognizer


@pytest.fixture(scope="module", autouse=True)
def _ensure_qapp():
    return QApplication.instance() or QApplication([])


class _FakeResp:
    def __init__(self, status_code: int, chunks: list[bytes], text: str = "") -> None:
        self.status_code = status_code
        self._chunks = chunks
        self.text = text
        self.closed = False

    def iter_content(self, chunk_size: int = 4096):
        del chunk_size
        for c in self._chunks:
            yield c

    def close(self) -> None:
        self.closed = True


class _FakeRawSD:
    """无声卡环境下模拟 sounddevice.RawOutputStream。"""

    def __init__(self, on_write=None) -> None:
        self.opened_count = 0
        self.writes: list[bytes] = []
        self.last_kwargs: dict = {}
        self._on_write = on_write

    def RawOutputStream(self, **kwargs):
        sd_ref = self
        sd_ref.last_kwargs = dict(kwargs)

        class _Stream:
            def __enter__(self):
                sd_ref.opened_count += 1
                return self

            def write(self, data: bytes):
                raw = bytes(data)
                sd_ref.writes.append(raw)
                if callable(sd_ref._on_write):
                    sd_ref._on_write(raw, len(sd_ref.writes))

            def __exit__(self, exc_type, exc, tb):
                return False

        return _Stream()


class _FakeCallStream:
    def __init__(self, cb) -> None:
        self.cb = cb
        self.closed = False

    def stop(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True


def _pcm16_samples(n_samples: int, amp: int = 4000) -> bytes:
    seq = ([amp, -amp] * ((n_samples + 1) // 2))[:n_samples]
    return struct.pack("<%dh" % n_samples, *seq)


def _call_pcm(sec: float = 0.032, amp: int = 2500) -> bytes:
    n = int(SAMPLE_RATE * sec)
    return struct.pack("<%dh" % n, *([amp, -amp] * (n // 2)))


# =====================================================================
# 1. Fish Audio HTTP Chunked Streaming PCM
# =====================================================================


def test_fish_tts_stream_pcm_yields_chunks_and_wraps_wav(monkeypatch):
    import requests

    pcm = _pcm16_samples(4410, amp=3000)  # 100ms @ 44.1kHz (8820 bytes)
    # 故意在奇数边界切片，验证 2 字节对齐不会撕裂采样
    wire_chunks = [pcm[:1001], pcm[1001:4003], pcm[4003:]]
    posted: list[dict] = []
    resp = _FakeResp(200, wire_chunks)

    def fake_post(url, headers=None, json=None, timeout=None, stream=False):
        posted.append({"url": url, "headers": headers, "json": json, "stream": stream})
        return resp

    monkeypatch.setattr(requests, "post", fake_post)

    received: list[bytes] = []
    wav, err = fish_tts_stream(
        {"fish_api_key": "sk-test-stream", "fish_model": "s3-pro"},
        "你好呀",
        on_pcm_chunk=received.append,
    )

    assert err == ""
    assert wav is not None
    assert resp.closed is True
    assert len(posted) == 1
    assert posted[0]["stream"] is True
    assert posted[0]["json"]["format"] == "pcm"
    assert posted[0]["json"]["sample_rate"] == 44100
    assert len(received) == 3
    assert all(len(c) % 2 == 0 for c in received)
    assert b"".join(received) == pcm

    with wave.open(io.BytesIO(wav), "rb") as w:
        assert w.getnchannels() == 1
        assert w.getsampwidth() == 2
        assert w.getframerate() == 44100
        assert w.getnframes() == 4410
        assert w.readframes(w.getnframes()) == pcm


def test_fish_tts_stream_falls_back_to_wav_and_strips_header(monkeypatch):
    import requests

    pcm = _pcm16_samples(2205, amp=2000)
    full_wav = pcm_to_wav(pcm, sample_rate=44100)
    calls: list[dict] = []
    resps = [
        _FakeResp(422, [], text="pcm unsupported"),
        _FakeResp(200, [full_wav[:20], full_wav[20:100], full_wav[100:]]),
    ]

    def fake_post(url, headers=None, json=None, timeout=None, stream=False):
        calls.append({"json": dict(json or {}), "stream": stream})
        return resps.pop(0)

    monkeypatch.setattr(requests, "post", fake_post)

    received: list[bytes] = []
    wav, err = fish_tts_stream(
        {"fish_api_key": "sk-test-fallback"},
        "测试回退",
        on_pcm_chunk=received.append,
    )

    assert err == ""
    assert wav is not None
    assert [c["json"]["format"] for c in calls] == ["pcm", "wav"]
    assert all(c["stream"] is True for c in calls)
    # 回调收到的是剥离 RIFF 头后的纯 PCM
    assert b"".join(received) == pcm
    assert not received[0].startswith(b"RIFF")
    with wave.open(io.BytesIO(wav), "rb") as w:
        assert w.getnframes() == 2205


def test_fish_tts_stream_no_key(monkeypatch):
    monkeypatch.delenv("FISH_AUDIO_API_KEY", raising=False)
    wav, err = fish_tts_stream({}, "你好")
    assert wav is None and "API Key" in err


# =====================================================================
# 2. LiveAudioPlayer.play_pcm_stream (~150ms 首包即播 + 80ms 余弦淡出)
# =====================================================================


def test_play_pcm_stream_test_mode_noop(monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    fake_sd = _FakeRawSD()
    player = LiveAudioPlayer(sd_module=fake_sd)
    ok = player.play_pcm_stream([_pcm16_samples(8820)], sample_rate=44100, volume=80)
    assert ok is False
    assert fake_sd.opened_count == 0


def test_play_pcm_stream_starts_after_150ms_prebuffer(monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "0")
    fake_sd = _FakeRawSD()
    player = LiveAudioPlayer(sd_module=fake_sd)
    opened_before_chunk2 = {"val": False}

    # 每块 ~160ms（7056 采样 @ 44.1kHz）
    chunk = _pcm16_samples(7056, amp=6000)

    def gen():
        yield chunk
        # 第一块已 >= 150ms，此时应已打开 RawOutputStream 并开始写入，无需等第二块
        opened_before_chunk2["val"] = fake_sd.opened_count == 1 and len(fake_sd.writes) > 0
        yield chunk

    ok = player.play_pcm_stream(gen(), sample_rate=44100, volume=50)
    assert ok is True
    assert opened_before_chunk2["val"] is True
    assert fake_sd.last_kwargs["samplerate"] == 44100
    assert fake_sd.last_kwargs["dtype"] == "int16"
    # 验证 50% 音量生效（6000 * 0.5 = 3000）
    all_samples = np.frombuffer(b"".join(fake_sd.writes), dtype="<i2")
    assert int(np.max(np.abs(all_samples))) == 3000


def test_play_pcm_stream_80ms_cosine_fade_on_stop(monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "0")
    player_box: list[LiveAudioPlayer] = []
    stop_triggered = threading.Event()

    def on_write(_raw: bytes, count: int):
        # 写入第 4 块后从另一线程触发 80ms 余弦淡出停止
        if count == 4 and not stop_triggered.is_set():
            stop_triggered.set()
            threading.Thread(
                target=player_box[0].stop,
                kwargs={"fade_ms": 80.0},
                daemon=True,
            ).start()
            time.sleep(0.03)

    fake_sd = _FakeRawSD(on_write=on_write)
    player = LiveAudioPlayer(sd_module=fake_sd)
    player_box.append(player)

    # 准备 2 秒音频（远大于 80ms 淡出时长），验证打断后不会播完
    chunk = _pcm16_samples(4410, amp=10000)  # 100ms / 块
    yielded = {"n": 0}

    def gen():
        for _ in range(20):
            yielded["n"] += 1
            yield chunk

    ok = player.play_pcm_stream(gen(), sample_rate=44100, volume=100)
    assert ok is True
    assert stop_triggered.is_set()
    assert yielded["n"] < 20
    played = np.frombuffer(b"".join(fake_sd.writes), dtype="<i2")
    # 淡出尾帧应平滑归零
    assert abs(int(played[-1])) == 0
    assert int(np.max(np.abs(played[:512]))) == 10000
    assert player.is_playing() is False


# =====================================================================
# 3. Ultra-fast first-sentence split (StreamingSentenceSplitter)
# =====================================================================


def test_first_sentence_flushes_at_8_char_clause_and_colon():
    splitter = StreamingSentenceSplitter()
    out: list[str] = []
    for ch in "我刚刚看了一下屏幕，发现你在写代码。":
        out.extend(splitter.feed(ch))
    assert out == ["我刚刚看了一下屏幕，"]
    assert splitter.flush() == ["发现你在写代码。"]

    # 支持顿号 / 冒号在首句 >= 8 字时立即抢跑
    splitter.reset()
    out2: list[str] = []
    for ch in "今天要做三件事情：写代码、跑测试。":
        out2.extend(splitter.feed(ch))
    assert out2[0] == "今天要做三件事情："


def test_first_sentence_flushes_at_14_chars_without_comma():
    splitter = StreamingSentenceSplitter()
    text = "今天天气真的非常非常非常好我想出去玩"
    emitted: list[tuple[int, str]] = []
    for i, ch in enumerate(text):
        for s in splitter.feed(ch):
            emitted.append((i, s))
    assert len(emitted) == 1
    idx, first = emitted[0]
    assert idx == 13  # 第 14 个字（0-based 下标 13）到达时立即抢跑
    assert len(first) == 14
    assert splitter.flush() == ["想出去玩"]


def test_subsequent_sentences_avoid_choppy_comma_fragments():
    splitter = StreamingSentenceSplitter()
    text = "我刚刚看了一下屏幕，然后呢，我就去了，最后回家了。"
    emitted: list[str] = []
    for ch in text:
        emitted.extend(splitter.feed(ch))
    emitted.extend(splitter.flush())
    # 首句在 9 字逗号处抢跑；后续句不会在「然后呢，」「我就去了，」处被切碎
    assert emitted == ["我刚刚看了一下屏幕，", "然后呢，我就去了，最后回家了。"]


# =====================================================================
# 4. Smart ~256ms Dynamic Silero VAD Barge-in (VoiceCallEngine)
# =====================================================================


def test_voice_call_default_8_frames_and_silero_vad_blocks_loud_echo():
    streams: list[_FakeCallStream] = []
    barged: list[int] = []
    vad_prob = [0.25]  # 低于 0.75：大响动/扬声器回声

    class _FakeSilero:
        def is_speech(self, samples, sample_rate=16000):
            del samples, sample_rate
            return vad_prob[0]

    rec = LocalSpeechRecognizer(
        vad_engine=_FakeSilero(),
        asr_engine=lambda s, sample_rate=16000: "",
    )
    eng = VoiceCallEngine(
        stream_factory=lambda cb: streams.append(_FakeCallStream(cb)) or streams[-1],
        recognizer_factory=lambda: rec,
        barge_in_fn=lambda: barged.append(1),
    )
    assert eng._barge_in_need == 8
    assert eng.start() is True
    eng.sync_playback_state(busy=False, playing=True)
    assert eng.state == "speaking"

    # 1) 高音量但 Silero VAD 概率低（0.25 < 0.75）：连续 12 帧也不得误打断
    for _ in range(12):
        streams[0].cb(_call_pcm(0.032, amp=4500))
    time.sleep(0.08)
    assert barged == []
    assert eng.state == "speaking"

    # 2) Silero VAD 升高至 0.85 (>= 0.75)，但只有 7 帧 (< 8)：尚未打断
    vad_prob[0] = 0.85
    for _ in range(7):
        streams[0].cb(_call_pcm(0.032, amp=4500))
    time.sleep(0.08)
    assert barged == []

    # 3) 第 8 帧到达（~256ms 持续人声）：立即触发打断
    streams[0].cb(_call_pcm(0.032, amp=4500))
    deadline = time.monotonic() + 2.0
    while not barged and time.monotonic() < deadline:
        time.sleep(0.02)
    assert barged == [1]
    assert eng.state == "hearing"
    eng.stop()


def test_voice_call_callable_vad_with_default_8_frames():
    streams: list[_FakeCallStream] = []
    barged: list[int] = []
    barge_sig: list[int] = []
    vad_prob = [0.40]

    rec = LocalSpeechRecognizer(
        vad_engine=lambda s, sample_rate=16000: vad_prob[0],
        asr_engine=lambda s, sample_rate=16000: "",
    )
    eng = VoiceCallEngine(
        stream_factory=lambda cb: streams.append(_FakeCallStream(cb)) or streams[-1],
        recognizer_factory=lambda: rec,
        barge_in_fn=lambda: barged.append(1),
    )
    eng.barge_in_triggered.connect(
        lambda: barge_sig.append(1), Qt.ConnectionType.DirectConnection,
    )
    assert eng.start() is True
    eng.sync_playback_state(busy=False, playing=True)

    # 低 VAD 概率被拦截
    for _ in range(10):
        streams[0].cb(_call_pcm(0.032, amp=4500))
    time.sleep(0.08)
    assert barged == []

    # 切到真人语音（prob=0.90）持续 8 帧触发打断
    vad_prob[0] = 0.90
    for _ in range(8):
        streams[0].cb(_call_pcm(0.032, amp=4500))
    deadline = time.monotonic() + 2.0
    while not barged and time.monotonic() < deadline:
        time.sleep(0.02)
    assert barged == [1]
    assert barge_sig == [1]
    assert eng.state == "hearing"
    eng.stop()
