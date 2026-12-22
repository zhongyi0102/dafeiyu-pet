# -*- coding: utf-8 -*-
"""test_voice_ptt.py — 聊天语音输入控制器（PTT 采麦 / 电平 / 打断 / 取消 / 识别）单测。"""
import struct
import time

from petcore.chat.voice_ptt import SAMPLE_RATE, VoicePttController, pcm16_rms_norm


class _FakeStream:
    def __init__(self, cb):
        self.cb = cb
        self.stopped = False
        self.closed = False

    def stop(self):
        self.stopped = True

    def close(self):
        self.closed = True


class _FakeRecognizer:
    def __init__(self, result):
        self.result = result
        self.seen_bytes = 0

    def recognize(self, pcm, sample_rate=SAMPLE_RATE):
        self.seen_bytes = len(pcm)
        return self.result


def _sine_pcm(sec=0.4, amp=3000):
    n = int(SAMPLE_RATE * sec)
    return struct.pack("<%dh" % n, *([amp, -amp] * (n // 2)))


def test_pcm16_rms_norm范围与单调性():
    assert pcm16_rms_norm(b"") == 0.0
    low = pcm16_rms_norm(_sine_pcm(0.05, amp=200))
    high = pcm16_rms_norm(_sine_pcm(0.05, amp=4000))
    assert 0.0 < low < high <= 1.0


def test_ptt开始触发打断并完整识别发送():
    barged = []
    states = []
    recognized = []
    streams = []
    rec = _FakeRecognizer("<|zh|><|HAPPY|><|Speech|><|withitn|>今天天气真不错")

    def _make_stream(cb):
        s = _FakeStream(cb)
        streams.append(s)
        return s

    ctrl = VoicePttController(
        stream_factory=_make_stream,
        recognizer_factory=lambda: rec,
        barge_in_fn=lambda: barged.append(1),
    )
    from PySide6.QtCore import Qt

    ctrl.state_changed.connect(
        lambda st, hint: states.append(st), Qt.ConnectionType.DirectConnection)
    ctrl.recognized.connect(
        lambda txt: recognized.append(txt), Qt.ConnectionType.DirectConnection)

    assert ctrl.start() is True
    assert barged == [1]
    assert ctrl.is_recording is True
    streams[0].cb(_sine_pcm(0.35, amp=2500))

    assert ctrl.stop(cancel=False) is True
    assert streams[0].stopped and streams[0].closed

    deadline = time.monotonic() + 2.0
    while not recognized and time.monotonic() < deadline:
        time.sleep(0.02)

    assert recognized == ["今天天气真不错"]
    assert rec.seen_bytes > 0
    assert "recording" in states and "recognizing" in states and states[-1] == "idle"


def test_ptt取消不触发识别():
    called = []
    streams = []

    ctrl = VoicePttController(
        stream_factory=lambda cb: streams.append(_FakeStream(cb)) or streams[-1],
        recognizer_factory=lambda: called.append(1) or _FakeRecognizer("不应调用"),
    )
    assert ctrl.start() is True
    streams[0].cb(_sine_pcm(0.4, amp=2000))
    assert ctrl.stop(cancel=True) is True
    assert ctrl.state == "idle"
    assert called == []


def test_ptt过短音频给出轻量提示():
    errs = []
    streams = []
    ctrl = VoicePttController(
        stream_factory=lambda cb: streams.append(_FakeStream(cb)) or streams[-1],
        recognizer_factory=lambda: _FakeRecognizer("ignored"),
    )
    ctrl.error_occurred.connect(lambda m: errs.append(m))
    assert ctrl.start() is True
    streams[0].cb(_sine_pcm(0.05, amp=2000))
    assert ctrl.stop(cancel=False) is False
    assert errs and "短" in errs[0]


def test_真实LocalSpeechRecognizer类recognize_pcm16联调():
    from petcore.voice.voice_input import LocalSpeechRecognizer

    rec = LocalSpeechRecognizer(
        vad_engine=lambda samples: 0.9,
        asr_engine=lambda samples: "<|zh|><|HAPPY|><|Speech|>你好大肥鱼",
    )
    out = rec.recognize_pcm16(_sine_pcm(0.3, amp=2000))
    assert out["text"] == "你好大肥鱼"
    assert out["emotion"] == "happy"
