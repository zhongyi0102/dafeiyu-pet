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


def test_翻唱期间自动软暂停收麦且不改手动静音_结束后恢复():
    from types import SimpleNamespace
    from petcore.chat.voice_call import VoiceCallPanel, _poll_call_state
    from tests.conftest import get_qapp

    get_qapp()
    streams = []
    utterances = []
    rec = LocalSpeechRecognizer(
        VoiceInputConfig(min_speech_sec=0.05, min_silence_sec=0.1, parse_tags=False),
        vad_engine=lambda s, sample_rate=16000: 0.9,
        asr_engine=lambda s, sample_rate=16000: "误识别歌词",
    )
    eng = VoiceCallEngine(
        stream_factory=lambda cb: streams.append(_FakeStream(cb)) or streams[-1],
        recognizer_factory=lambda: rec,
    )
    eng.utterance_ready.connect(
        lambda t, h: utterances.append(t), Qt.ConnectionType.DirectConnection)
    panel = VoiceCallPanel()
    win = SimpleNamespace(pet=None, busy=False, _cover_session_id="cover-1")

    try:
        assert eng.start() is True
        _poll_call_state(win, eng, panel, None)
        assert eng.singing_paused is True
        assert eng.muted is False
        assert eng.state == "singing"

        # 翻唱期间喂入高音量音频不触发误识别
        for _ in range(8):
            streams[0].cb(_pcm(0.032, amp=4500))
        time.sleep(0.06)
        assert utterances == []

        # 翻唱结束自动恢复聆听
        win._cover_session_id = None
        _poll_call_state(win, eng, panel, None)
        assert eng.singing_paused is False
        assert eng.muted is False
        assert eng.state == "listening"

        # 用户手动静音时，翻唱起止不得覆盖手动静音状态
        eng.set_muted(True)
        win._cover_session_id = "cover-2"
        _poll_call_state(win, eng, panel, None)
        assert eng.muted is True
        assert eng.state == "muted"
        win._cover_session_id = None
        _poll_call_state(win, eng, panel, None)
        assert eng.muted is True
        assert eng.state == "muted"
    finally:
        eng.stop()
        panel.close()


def test_离线回退本地音色状态追踪与面板浮窗温和提示(monkeypatch):
    from types import SimpleNamespace
    from petcore.chat.voice_call import VoiceCallPanel, _poll_call_state
    from petcore.chat.voice_call_overlay import VoiceCallOverlay
    from petcore.voice import fish_tts as fish_mod
    from petcore.voice import tts as tts_mod
    from petcore.voice.coordinator import VoiceCoordinator
    from tests.conftest import get_qapp

    get_qapp()
    cfg = {"engine": "fish", "gpt_url": "http://127.0.0.1:9882", "timeout": 30}

    # 1) Fish 失败 -> 自动回退本地 yin1 -> 记录回退标记
    monkeypatch.setattr(fish_mod, "fish_tts", lambda *a, **k: (None, "network timeout"))
    monkeypatch.setattr(tts_mod, "gptsovits_tts", lambda *a, **k: (b"RIFFfake", ""))
    vc = VoiceCoordinator(SimpleNamespace(), lambda: tts_mod, ".")
    wav, err = vc._synthesize_with_fallback(cfg, "测试一下", "", "", None, None)
    assert wav == b"RIFFfake" and err == ""
    assert tts_mod.last_fallback_engine == "yin1"
    assert tts_mod.last_fallback_ts > 0.0
    assert vc.last_fallback_engine == "yin1"

    streams = []
    rec = LocalSpeechRecognizer(
        vad_engine=lambda s, sample_rate=16000: 0.05,
        asr_engine=lambda s, sample_rate=16000: "",
    )
    eng = VoiceCallEngine(
        stream_factory=lambda cb: streams.append(_FakeStream(cb)) or streams[-1],
        recognizer_factory=lambda: rec,
    )
    panel = VoiceCallPanel()
    overlay = VoiceCallOverlay()
    win = SimpleNamespace(
        pet=SimpleNamespace(_voice_coordinator=vc, _voice_player=None),
        busy=False,
        _cover_session_id=None,
    )
    try:
        assert eng.start() is True
        _poll_call_state(win, eng, panel, overlay)
        assert "离线本地李诗雅" in panel._status.text()
        assert "离线本地李诗雅" in overlay._sub

        # 2) 下一轮 Fish 恢复成功 -> 自动清除标记与界面提示
        monkeypatch.setattr(fish_mod, "fish_tts", lambda *a, **k: (b"RIFFfish", ""))
        wav2, err2 = vc._synthesize_with_fallback(cfg, "恢复啦", "", "", None, None)
        assert wav2 == b"RIFFfish" and err2 == ""
        assert tts_mod.last_fallback_engine == ""
        assert vc.last_fallback_engine == ""

        _poll_call_state(win, eng, panel, overlay)
        assert "离线本地李诗雅" not in panel._status.text()
        assert "离线本地李诗雅" not in overlay._sub
    finally:
        eng.stop()
        panel.close()
        overlay.close()
