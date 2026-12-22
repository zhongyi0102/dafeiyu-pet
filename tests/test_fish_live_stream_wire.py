# -*- coding: utf-8 -*-
"""Stage 10A: Fish Audio HTTP Chunked PCM 直通 LiveAudioPlayer 与 LiveTurnSynthWorker 接线单测。"""
from __future__ import annotations

import io
import struct
import threading
import time
import types
import wave

from petcore.chat.stream_handler import _ensure_live_synth_worker
from petcore.voice.fish_tts import pcm_to_wav
from petcore.voice.live_playback import (
    LiveAudioPlayer,
    LiveTurnSynthWorker,
    stream_fish_to_player,
)


def _pcm16(n_samples: int, amp: int = 3200) -> bytes:
    seq = ([amp, -amp] * ((n_samples + 1) // 2))[:n_samples]
    return struct.pack("<%dh" % n_samples, *seq)


def _wav16(n_samples: int = 2205, sr: int = 44100, amp: int = 3000) -> bytes:
    return pcm_to_wav(_pcm16(n_samples, amp=amp), sample_rate=sr)


class _FakeLiveBridge:
    def __init__(self, turn_id: int = 1) -> None:
        self.current_turn = int(turn_id)
        self.submitted: list[tuple[int, bytes]] = []

    def is_stale(self, turn_id: int) -> bool:
        return int(turn_id) != self.current_turn

    def submit_synthesized_wav(self, turn_id: int, wav_bytes: bytes) -> bool:
        if self.is_stale(turn_id):
            return False
        self.submitted.append((int(turn_id), bytes(wav_bytes)))
        return True

    def barge_in(self) -> int:
        self.current_turn += 1
        return self.current_turn


class _FakeRawSD:
    def __init__(self, on_write=None) -> None:
        self.opened = 0
        self.writes: list[bytes] = []
        self.last_kwargs: dict = {}
        self._on_write = on_write

    def RawOutputStream(self, **kwargs):
        sd_ref = self
        sd_ref.last_kwargs = dict(kwargs)

        class _Stream:
            def __enter__(self):
                sd_ref.opened += 1
                return self

            def write(self, data: bytes):
                raw = bytes(data)
                sd_ref.writes.append(raw)
                if callable(sd_ref._on_write):
                    sd_ref._on_write(raw, len(sd_ref.writes))

            def __exit__(self, exc_type, exc, tb):
                return False

        return _Stream()


# =====================================================================
# 1. LiveTurnSynthWorker stream_synth_fn 行为
# =====================================================================


def test_worker_stream_synth_already_played_caches_without_double_enqueue():
    lb = _FakeLiveBridge(turn_id=7)
    w1, w2 = _wav16(2205, amp=2000), _wav16(2205, amp=4000)
    wav_map = {"第一句。": w1, "第二句。": w2}
    stream_calls: list[str] = []
    blocking_calls: list[str] = []

    def stream_fn(sent: str, should_stop):
        assert not should_stop()
        stream_calls.append(sent)
        return wav_map[sent], "", True

    def blocking_fn(sent: str):
        blocking_calls.append(sent)
        return _wav16(1000), ""

    worker = LiveTurnSynthWorker(7, lb, blocking_fn, stream_synth_fn=stream_fn)
    worker.enqueue(["第一句。", "第二句。"])
    worker.finish()
    full_wav, ok = worker.wait_and_collect(timeout=5.0)

    assert ok is True
    assert stream_calls == ["第一句。", "第二句。"]
    assert blocking_calls == []
    assert lb.submitted == []
    with wave.open(io.BytesIO(full_wav), "rb") as wf:
        assert wf.getnframes() == 4410


def test_worker_falls_back_to_blocking_synth_on_false_error_or_exception():
    lb = _FakeLiveBridge(turn_id=3)
    w_fallback = _wav16(1102, amp=1800)
    w_unplayed = _wav16(1102, amp=2600)
    blocking_calls: list[str] = []

    def stream_fn(sent: str, _should_stop):
        if sent == "decline":
            return None, "", False
        if sent == "err":
            return None, "Fish HTTP 500", False
        if sent == "boom":
            raise RuntimeError("socket reset")
        if sent == "wav_not_played":
            return w_unplayed, "", False
        return None, "unknown", False

    def blocking_fn(sent: str):
        blocking_calls.append(sent)
        return w_fallback, ""

    worker = LiveTurnSynthWorker(3, lb, blocking_fn, stream_synth_fn=stream_fn)
    worker.enqueue(["decline", "err", "boom", "wav_not_played"])
    worker.finish()
    full_wav, ok = worker.wait_and_collect(timeout=5.0)

    assert ok is True
    assert blocking_calls == ["decline", "err", "boom"]
    assert len(lb.submitted) == 4
    assert lb.submitted[3][1] == w_unplayed
    with wave.open(io.BytesIO(full_wav), "rb") as wf:
        assert wf.getnframes() == 1102 * 4


def test_worker_aborts_cleanly_on_stale_turn_barge_in():
    lb = _FakeLiveBridge(turn_id=9)
    started = threading.Event()
    blocking_calls: list[str] = []

    def stream_fn(sent: str, should_stop):
        started.set()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            if should_stop():
                return None, "stale", False
            time.sleep(0.01)
        return _wav16(2205), "", True

    def blocking_fn(sent: str):
        blocking_calls.append(sent)
        return _wav16(2205), ""

    worker = LiveTurnSynthWorker(9, lb, blocking_fn, stream_synth_fn=stream_fn)
    worker.enqueue(["长句子一。", "长句子二。"])
    assert started.wait(timeout=2.0)
    lb.barge_in()
    worker.finish()
    full_wav, ok = worker.wait_and_collect(timeout=3.0)

    assert ok is False
    assert full_wav == b""
    assert blocking_calls == []
    assert lb.submitted == []


# =====================================================================
# 2. stream_fish_to_player 端到端 PCM 队列直通与打断
# =====================================================================


def test_stream_fish_to_player_streams_pcm_and_returns_wav(monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "0")
    fake_sd = _FakeRawSD()
    player = LiveAudioPlayer(sd_module=fake_sd)
    pcm_total = _pcm16(8820, amp=3500)  # 200ms @ 44.1kHz
    expected_wav = pcm_to_wav(pcm_total, sample_rate=44100)

    def fake_fish_stream(cfg, text, *, sample_rate=44100, on_pcm_chunk=None, should_stop=None):
        assert cfg["engine"] == "fish"
        assert text == "你好呀"
        assert sample_rate == 44100
        step = 2048
        for idx in range(0, len(pcm_total), step):
            if callable(should_stop) and should_stop():
                return None, "stopped"
            if callable(on_pcm_chunk):
                on_pcm_chunk(pcm_total[idx : idx + step])
        return expected_wav, ""

    wav, err, played = stream_fish_to_player(
        {"engine": "fish", "volume": 75},
        "你好呀",
        player,
        lambda: False,
        fish_stream_fn=fake_fish_stream,
    )

    assert err == ""
    assert played is True
    assert wav == expected_wav
    assert fake_sd.opened == 1
    assert fake_sd.last_kwargs["samplerate"] == 44100
    assert sum(len(w) for w in fake_sd.writes) >= len(pcm_total)


def test_stream_fish_to_player_barge_in_stops_http_and_player(monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "0")
    stale = {"flag": False}
    first_write = threading.Event()
    chunks_sent = {"count": 0}

    def on_write(_raw, count):
        if count == 1:
            first_write.set()

    fake_sd = _FakeRawSD(on_write=on_write)
    player = LiveAudioPlayer(sd_module=fake_sd)
    chunk_50ms = _pcm16(2205, amp=3000)

    def fake_fish_stream(cfg, text, *, sample_rate=44100, on_pcm_chunk=None, should_stop=None):
        del cfg, text, sample_rate
        for _ in range(40):
            if callable(should_stop) and should_stop():
                return None, "aborted"
            chunks_sent["count"] += 1
            if callable(on_pcm_chunk):
                on_pcm_chunk(chunk_50ms)
            time.sleep(0.015)
        return _wav16(8820), ""

    holder: dict = {}

    def _run():
        holder["res"] = stream_fish_to_player(
            {"engine": "fish", "volume": 80},
            "持续播报测试",
            player,
            lambda: stale["flag"],
            fish_stream_fn=fake_fish_stream,
        )

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    assert first_write.wait(timeout=2.0)
    stale["flag"] = True
    player.stop(fade_ms=20.0)
    t.join(timeout=3.0)

    assert not t.is_alive()
    assert chunks_sent["count"] < 40
    assert holder["res"] == (None, "stale", False)


def test_stream_fish_to_player_test_mode_noop(monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    fake_sd = _FakeRawSD()
    player = LiveAudioPlayer(sd_module=fake_sd)
    called = {"fish": 0}

    def fake_fish_stream(*_a, **_kw):
        called["fish"] += 1
        return _wav16(2205), ""

    wav, err, played = stream_fish_to_player(
        {"engine": "fish", "volume": 80},
        "测试静默",
        player,
        lambda: False,
        fish_stream_fn=fake_fish_stream,
    )
    assert (wav, err, played) == (None, "", False)
    assert called["fish"] == 0
    assert fake_sd.opened == 0


# =====================================================================
# 3. _ensure_live_synth_worker 接线验证
# =====================================================================


def test_ensure_live_synth_worker_wires_fish_streaming_and_fallbacks(monkeypatch):
    lb = _FakeLiveBridge(turn_id=11)
    fake_sd = _FakeRawSD()
    player = LiveAudioPlayer(sd_module=fake_sd)
    cfg_state = {"enabled": True, "engine": "fish", "chat_voice_autoplay": True, "volume": 80}
    synth_calls: list[str] = []
    stream_calls: list[str] = []
    w_stream = _wav16(4410, amp=3000)
    w_block = _wav16(2205, amp=2000)

    def fake_stream_fish(cfg, sent, pl, should_stop, **_kw):
        assert pl is player
        assert not should_stop()
        stream_calls.append(sent)
        return w_stream, "", True

    monkeypatch.setattr("petcore.voice.live_playback.stream_fish_to_player", fake_stream_fish)

    voice_stub = types.SimpleNamespace(
        synthesize=lambda cfg, sent, emotion="": (synth_calls.append(sent) or w_block, "")
    )
    vc = types.SimpleNamespace(
        live_bridge=lb,
        voice=voice_stub,
        _get_live_player=lambda: player,
    )
    chat_stub = types.SimpleNamespace(
        pet=types.SimpleNamespace(voice_cfg=lambda: dict(cfg_state), _voice_coordinator=vc),
        _live_synth_worker=None,
    )

    # Case A: Fish + autoplay=True + DFY_TEST_MODE=0 -> 直通流式播放且不重复提交
    monkeypatch.setenv("DFY_TEST_MODE", "0")
    worker = _ensure_live_synth_worker(chat_stub, 11)
    assert worker is not None
    worker.enqueue(["你好鱼儿！"])
    worker.finish()
    wav_a, ok_a = worker.wait_and_collect(timeout=5.0)
    assert ok_a is True
    assert wav_a == w_stream
    assert stream_calls == ["你好鱼儿！"]
    assert synth_calls == []
    assert lb.submitted == []

    # Case B: engine != fish -> 回退阻塞合成并提交 live_bridge
    cfg_state["engine"] = "edge"
    lb.current_turn = 12
    worker_b = _ensure_live_synth_worker(chat_stub, 12)
    assert worker_b is not None
    worker_b.enqueue(["切换引擎。"])
    worker_b.finish()
    wav_b, ok_b = worker_b.wait_and_collect(timeout=5.0)
    assert ok_b is True
    assert wav_b == w_block
    assert synth_calls == ["切换引擎。"]
    assert len(lb.submitted) == 1

    # Case C: DFY_TEST_MODE=1 -> 不走流式直通，回退阻塞合成
    cfg_state["engine"] = "fish"
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    lb.current_turn = 13
    worker_c = _ensure_live_synth_worker(chat_stub, 13)
    assert worker_c is not None
    worker_c.enqueue(["测试模式。"])
    worker_c.finish()
    wav_c, ok_c = worker_c.wait_and_collect(timeout=5.0)
    assert ok_c is True
    assert wav_c == w_block
    assert synth_calls == ["切换引擎。", "测试模式。"]
    assert len(lb.submitted) == 2
