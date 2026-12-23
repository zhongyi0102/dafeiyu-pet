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

    def is_speech(self, samples, sample_rate=16000):
        del samples, sample_rate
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


def test_tail_echo_guard_blocks_low_vad_right_after_tts():
    from petcore.chat.voice_call import VoiceCallEngine

    rec = _FakeRecognizer(vad_prob=0.55)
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
    eng._handle_frame(_loud_frame())
    assert rec.fed == []


def test_cover_colab_respects_force_local_env(monkeypatch):
    from petcore.voice import cover_colab

    monkeypatch.setenv("DFY_COVER_FORCE_LOCAL", "1")
    assert cover_colab.is_available() is False
