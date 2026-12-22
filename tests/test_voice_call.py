# -*- coding: utf-8 -*-
"""test_voice_call.py — 全双工语音通话引擎（VAD/识别/静音/回声抑制/3帧防抖打断）单测。"""
import struct
import time

from PySide6.QtCore import Qt

from petcore.chat.voice_call import VoiceCallEngine
from petcore.chat.voice_ptt import SAMPLE_RATE
from petcore.voice.voice_input import LocalSpeechRecognizer, VoiceInputConfig


class _FakeStream:
    def __init__(self, cb):
        self.cb = cb
        self.closed = False

    def stop(self):
        pass

    def close(self):
        self.closed = True


def _pcm(sec=0.032, amp=2500):
    n = int(SAMPLE_RATE * sec)
    return struct.pack("<%dh" % n, *([amp, -amp] * (n // 2)))


def test_全双工VAD识别并带情绪标签触发():
    streams = []
    utterances = []
    states = []
    vad_flags = [0.9] * 10 + [0.05] * 25
    idx = [0]

    def fake_vad(samples, sample_rate=16000):
        i = idx[0]
        idx[0] += 1
        return vad_flags[i] if i < len(vad_flags) else 0.05

    rec = LocalSpeechRecognizer(
        VoiceInputConfig(min_speech_sec=0.1, min_silence_sec=0.25, parse_tags=True),
        vad_engine=fake_vad,
        asr_engine=lambda s, sample_rate=16000: "<|zh|><|HAPPY|><|Speech|>帮我看一下屏幕",
    )
    eng = VoiceCallEngine(
        stream_factory=lambda cb: streams.append(_FakeStream(cb)) or streams[-1],
        recognizer_factory=lambda: rec,
    )
    eng.state_changed.connect(
        lambda st, lbl: states.append(st), Qt.ConnectionType.DirectConnection)
    eng.utterance_ready.connect(
        lambda t, h: utterances.append((t, h)), Qt.ConnectionType.DirectConnection)

    assert eng.start() is True
    for _ in range(30):
        streams[0].cb(_pcm(0.032, amp=2200))

    deadline = time.monotonic() + 2.0
    while not utterances and time.monotonic() < deadline:
        time.sleep(0.02)

    assert utterances == [("帮我看一下屏幕", "[用户当前语气: 开心]")]
    assert eng.state == "thinking"

    # 播完回复自动回聆听态
    eng.sync_playback_state(busy=False, playing=True)
    assert eng.state == "speaking"
    eng.sync_playback_state(busy=False, playing=False)
    assert eng.state == "listening"

    eng.stop()
    assert streams[0].closed is True
    assert eng.active is False


def test_播放态回声不误触发且3帧真人插嘴触发打断():
    streams = []
    barged = []
    stopped_llm = []
    barge_sig = []

    rec = LocalSpeechRecognizer(
        vad_engine=lambda s, sample_rate=16000: 0.05,
        asr_engine=lambda s, sample_rate=16000: "",
    )
    eng = VoiceCallEngine(
        stream_factory=lambda cb: streams.append(_FakeStream(cb)) or streams[-1],
        recognizer_factory=lambda: rec,
        barge_in_fn=lambda: barged.append(1),
        stop_llm_fn=lambda: stopped_llm.append(1),
        barge_in_frames=3,
    )
    eng.barge_in_triggered.connect(
        lambda: barge_sig.append(1), Qt.ConnectionType.DirectConnection)

    assert eng.start() is True
    eng.sync_playback_state(busy=False, playing=True)
    assert eng.state == "speaking"

    # 1) 低音量回声（amp=600 < floor 1150）绝不触发打断
    for _ in range(6):
        streams[0].cb(_pcm(0.032, amp=600))
    time.sleep(0.08)
    assert barged == []

    # 2) 单帧高音量敲桌杂音后恢复安静 -> 防抖拦截不打断
    streams[0].cb(_pcm(0.032, amp=4000))
    streams[0].cb(_pcm(0.032, amp=300))
    time.sleep(0.08)
    assert barged == []

    # 3) 连续 3 帧真人开口插嘴（amp=4000）-> 立即打断
    for _ in range(3):
        streams[0].cb(_pcm(0.032, amp=4000))
    deadline = time.monotonic() + 2.0
    while not barged and time.monotonic() < deadline:
        time.sleep(0.02)

    assert barged == [1]
    assert stopped_llm == [1]
    assert barge_sig == [1]
    assert eng.state == "hearing"
    eng.stop()


def test_静音时忽略所有麦克风帧():
    streams = []
    barged = []
    rec = LocalSpeechRecognizer(
        vad_engine=lambda s, sample_rate=16000: 0.9,
        asr_engine=lambda s, sample_rate=16000: "不应识别",
    )
    eng = VoiceCallEngine(
        stream_factory=lambda cb: streams.append(_FakeStream(cb)) or streams[-1],
        recognizer_factory=lambda: rec,
        barge_in_fn=lambda: barged.append(1),
    )
    assert eng.start() is True
    eng.set_muted(True)
    assert eng.state == "muted"
    for _ in range(5):
        streams[0].cb(_pcm(0.032, amp=5000))
    time.sleep(0.06)
    assert barged == []
    eng.stop()
