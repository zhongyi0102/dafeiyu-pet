# -*- coding: utf-8 -*-
"""test_voice_call_preroll.py — 验证 voice_call 打断 Preroll 回灌、TailEchoGuard 与 DFY_COVER_FORCE_LOCAL。"""
from __future__ import annotations

import os
import struct
import sys

os.environ["DFY_TEST_MODE"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class _DummyVad:
    def __init__(self, prob: float = 0.9):
        self.prob = prob
        self.calls = 0

    def is_speech(self, samples, sample_rate=16000):
        del samples, sample_rate
        self.calls += 1
        return self.prob


class _FakeRecognizer:
    def __init__(self, vad_prob: float = 0.9):
        self._vad_engine = _DummyVad(vad_prob)
        self._in_speech = False
        self.fed: list[bytes] = []
        self.resets = 0

    def availability(self):
        return True, "ok"

    def reset(self):
        self.resets += 1

    def feed_pcm16(self, pcm: bytes):
        self.fed.append(bytes(pcm))
        return []


def _loud_frame(n_samples: int = 512, amp: int = 8000) -> bytes:
    return struct.pack("<%dh" % n_samples, *([amp] * n_samples))


def test_barge_in_replays_preroll_into_recognizer():
    from petcore.chat.voice_call import VoiceCallEngine

    rec = _FakeRecognizer(vad_prob=0.9)
    barge_hits = []
    eng = VoiceCallEngine(
        recognizer_factory=lambda: rec,
        stream_factory=lambda cb: object(),
        barge_in_fn=lambda: barge_hits.append(1),
        barge_in_frames=3,
    )
    eng._aec = None
    eng._recognizer = rec
    eng._active = True
    eng._state = "speaking"
    eng._echo.set_tts_playing(True, tts_rms=700.0)

    frame = _loud_frame()
    for _ in range(3):
        eng._handle_frame(frame)

    assert len(barge_hits) == 1
    assert rec.resets == 1
    assert len(rec.fed) == 1
    assert len(rec.fed[0]) == len(frame) * 3


def test_tail_echo_guard_stateless_gate_without_touching_vad():
    """F-03: 尾音保护窗内用无状态能量门控拦截低能量尾音，且绝不预喂入有状态 VAD。"""
    from petcore.chat.voice_call import VoiceCallEngine

    rec = _FakeRecognizer(vad_prob=0.95)
    eng = VoiceCallEngine(
        recognizer_factory=lambda: rec,
        stream_factory=lambda cb: object(),
    )
    eng._aec = None
    eng._recognizer = rec
    eng._active = True
    eng._state = "speaking"
    eng._tail_guard.mark_tts_start()
    eng.sync_playback_state(busy=False, playing=False)

    assert eng.state == "listening"
    # 低能量房间尾音被拦截，且 _vad_engine.is_speech 调用次数为 0
    eng._handle_frame(_loud_frame(amp=600))
    assert rec.fed == []
    assert rec._vad_engine.calls == 0

    # 高能量真人开口直接放行至 rec.feed_pcm16，仍不重复预喂入 _vad_engine
    eng._handle_frame(_loud_frame(amp=8000))
    assert len(rec.fed) == 1
    assert rec._vad_engine.calls == 0


def test_attach_voice_call_queues_stop_llm_on_main_thread():
    """F-01: attach_voice_call_to_chat 不直接传 stop_llm_fn，改为 QueuedConnection 信号。"""
    import types
    from PySide6.QtCore import QObject
    from PySide6.QtWidgets import QApplication
    from petcore.chat.voice_call import attach_voice_call_to_chat

    app = QApplication.instance() or QApplication([])
    stopped = []

    class _Win(QObject):
        def __init__(self):
            super().__init__()
            self.pet = types.SimpleNamespace(voice_cfg=lambda: {"enabled": True})
            self.busy = True

        def stop_stream(self):
            stopped.append(1)

    win = _Win()
    eng = attach_voice_call_to_chat(win)
    assert eng._stop_llm_fn is None
    eng._fire_barge_in()
    assert stopped == []  # 未在发射点同步执行
    app.processEvents()
    assert stopped == [1]


def test_nlms_backend_handles_empty_and_mismatched_ref_frames():
    """F-02: NumpyVecNlmsBackend.process_frame 对空帧与不等长参考帧不抛 ValueError。"""
    import numpy as np
    from petcore.voice.aec_backends import NumpyVecNlmsBackend

    be = NumpyVecNlmsBackend(filter_len=64)
    empty = np.empty(0, dtype=np.float32)
    assert be.process_frame(empty, empty).size == 0

    mic = np.ones(256, dtype=np.float32) * 0.1
    short_ref = np.ones(40, dtype=np.float32) * 0.05
    long_ref = np.ones(400, dtype=np.float32) * 0.05
    assert be.process_frame(mic, short_ref).shape == (256,)
    assert be.process_frame(mic, long_ref).shape == (256,)


def test_cover_colab_respects_force_local_env(monkeypatch):
    from petcore.voice import cover_colab

    monkeypatch.setenv("DFY_COVER_FORCE_LOCAL", "1")
    assert cover_colab.is_available() is False
