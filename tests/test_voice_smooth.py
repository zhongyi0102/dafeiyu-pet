# -*- coding: utf-8 -*-
"""test_voice_smooth.py — 语音朗读清洗、首字抢跑分句、播放电平信号与打断灵敏度档位。"""
from __future__ import annotations

import os
import struct
import sys
import time

os.environ["DFY_TEST_MODE"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from petcore.voice.speech_chunker import IncrementalSpeechChunker, speakable_text  # noqa: E402


def _pcm(amp: int, n: int = 512) -> bytes:
    return struct.pack("<%dh" % n, *([amp] * n))


class _DummyVad:
    def __init__(self, prob: float = 0.9):
        self.prob = prob

    def is_speech(self, samples, sample_rate=16000):
        del samples, sample_rate
        return self.prob


class _FakeRecognizer:
    def __init__(self):
        self._vad_engine = _DummyVad()
        self._in_speech = False

    def availability(self):
        return True, "ok"

    def reset(self):
        pass

    def feed_pcm16(self, pcm: bytes):
        del pcm
        return []


class _FakeStream:
    def __init__(self, cb):
        self.cb = cb

    def stop(self):
        pass

    def close(self):
        pass


def test_speakable_text_cleans_markdown_code_url_table_and_tags():
    raw = (
        "你好\n```python\nprint('secret')\n```\n"
        "看这个 `inline_code` 和 [链接文字](https://example.com/x) "
        "还有 ![图片说明](https://img.example.com/a.png)\n"
        "| 列1 | 列2 |\n|---|---|\n| a | b |\n"
        "访问 https://example.com/raw 吧（开心地摇尾巴）【开心】"
    )
    out = speakable_text(raw)
    assert "```" not in out
    assert "print" not in out
    assert "inline_code" not in out
    assert "https://" not in out
    assert "|" not in out
    assert "列1" not in out
    assert "链接文字" in out
    assert "图片说明" in out
    assert "开心地摇尾巴" not in out
    assert "【开心】" not in out
    assert "  " not in out
    assert out.startswith("你好")


def test_speakable_text_keeps_non_action_parentheses():
    out = speakable_text("版本（正式版说明很长并且带有句号。）保留")
    assert "版本" in out and "保留" in out
    assert "（" in out


def test_chunker_first_chunk_races_at_min_chars():
    ck = IncrementalSpeechChunker(first_min_chars=8)
    assert ck.feed("今天") == []
    chunks = ck.feed("的天气真的很不错呀，我们")
    assert len(chunks) == 1
    assert chunks[0].startswith("今天的天气真的很不错呀")
    rest = ck.flush()
    assert rest == ["我们"]
    assert ck.flush() == []


def test_chunker_first_chunk_ignores_too_early_punctuation():
    ck = IncrementalSpeechChunker(first_min_chars=8)
    assert ck.feed("好。") == []
    chunks = ck.feed("我们继续往前走，")
    assert len(chunks) == 1
    assert "好。" in chunks[0] and "往前走" in chunks[0]


def test_chunker_subsequent_chunks_split_near_target_and_respect_max():
    ck = IncrementalSpeechChunker(first_min_chars=8, target_chars=12, max_chars=24)
    first = ck.feed("第一句话说完了呀。")
    assert len(first) == 1
    text = "第二句话比较长一些我们继续说说看。第三句话也在这里结束了。"
    chunks = ck.feed(text)
    chunks += ck.flush()
    assert len(chunks) >= 2
    assert all(0 < len(c) <= 24 for c in chunks)
    assert "".join(chunks).replace(" ", "").endswith("结束了。")


def test_chunker_force_split_without_punctuation_and_reset():
    ck = IncrementalSpeechChunker(first_min_chars=4, target_chars=6, max_chars=10)
    out = ck.feed("abcdefghijklmnopqrstuvwxyz")
    out += ck.flush()
    assert len(out) >= 2
    assert all(len(c) <= 10 for c in out)
    ck.reset()
    out2 = ck.feed("重置后第一句呀，")
    assert len(out2) == 1


def test_voice_call_play_level_signal_and_zero_on_stop():
    from PySide6.QtCore import Qt
    from petcore.chat.voice_call import VoiceCallEngine

    eng = VoiceCallEngine(
        stream_factory=lambda cb: _FakeStream(cb),
        recognizer_factory=lambda: _FakeRecognizer(),
    )
    levels: list[float] = []
    eng.play_level_changed.connect(
        lambda v: levels.append(v), Qt.ConnectionType.DirectConnection)

    eng.feed_aec_reference(_pcm(16384))
    assert levels and levels[-1] > 0.3
    assert abs(eng.play_level - levels[-1]) < 1e-6

    time.sleep(0.07)
    eng.feed_aec_reference(_pcm(0))
    assert levels[-1] == 0.0
    assert eng.play_level == 0.0

    time.sleep(0.07)
    eng.feed_aec_reference(_pcm(16384))
    assert eng.play_level > 0.3
    levels.clear()
    eng.stop()
    assert 0.0 in levels
    assert eng.play_level == 0.0


def test_barge_in_presets_and_effective_floor_relaxes_in_pause():
    from petcore.chat.voice_call import BARGE_IN_PRESETS, VoiceCallEngine

    assert set(BARGE_IN_PRESETS) == {"quick", "normal", "patient"}

    default = VoiceCallEngine()
    assert default._barge_in_need == 8
    assert abs(default._barge_in_vad_threshold - 0.75) < 1e-6
    assert abs(default.effective_barge_in_rms_floor() - 1150.0 * 0.75) < 1e-6

    eng = VoiceCallEngine(barge_in_sensitivity="quick")
    assert eng.barge_in_sensitivity == "quick"
    assert eng._barge_in_need == 3
    assert abs(eng._barge_in_vad_threshold - 0.58) < 1e-6
    assert abs(eng.effective_barge_in_rms_floor() - 650.0 * 0.75) < 1e-6

    for mode, preset in BARGE_IN_PRESETS.items():
        assert eng.set_barge_in_sensitivity(mode) is True
        assert eng._barge_in_need == preset["frames"]
        assert abs(eng._barge_in_vad_threshold - preset["vad_threshold"]) < 1e-6
        assert abs(eng.effective_barge_in_rms_floor()
                   - max(450.0, preset["rms_floor"] * 0.75)) < 1e-6

    assert eng.set_barge_in_sensitivity("unknown") is False
    assert eng.barge_in_sensitivity == "patient"

    # 播放电平足够高时不再放宽门限
    eng.feed_aec_reference(_pcm(16384))
    assert eng.play_level >= 0.08
    assert abs(eng.effective_barge_in_rms_floor() - 1150.0) < 1e-6


def test_thinking_state_blocks_non_speech_noise_and_grace_window():
    """回归：thinking 态不得因无 VAD/降门限/刚说完话尾音假打断而静默掐死 LLM。"""
    from petcore.chat.voice_call import VoiceCallEngine

    rec = _FakeRecognizer()
    rec._vad_engine.prob = 0.15  # 非人声底噪
    stopped: list[int] = []
    eng = VoiceCallEngine(
        stream_factory=lambda cb: _FakeStream(cb),
        recognizer_factory=lambda: rec,
        stop_llm_fn=lambda: stopped.append(1),
        barge_in_sensitivity="normal",
    )
    eng._aec = None
    eng._recognizer = rec
    eng._active = True
    eng.sync_playback_state(busy=True, playing=False)
    assert eng.state == "thinking"

    # 1) 刚进入 thinking 的 550ms 保护窗内，即便高音量+高 VAD 也不误自杀
    rec._vad_engine.prob = 0.95
    for _ in range(8):
        eng._handle_frame(_pcm(4000))
    assert stopped == []

    # 2) 过保护窗后：环境底噪（700 RMS，以前会被 820*0.75=615 误触发）且非人声 VAD 不得打断
    eng._thinking_since = time.monotonic() - 1.0
    rec._vad_engine.prob = 0.15
    for _ in range(10):
        eng._handle_frame(_pcm(2500))
    assert stopped == []

    # 3) 过保护窗后：750 RMS 虽高于旧版 615，但低于 thinking 满门限 1150，不得打断
    rec._vad_engine.prob = 0.95
    for _ in range(10):
        eng._handle_frame(_pcm(750))
    assert stopped == []

    # 4) 过保护窗后：真正开口高能量 + 真人 VAD 连续满足帧数，正常打断
    for _ in range(5):
        eng._handle_frame(_pcm(3500))
    assert stopped == [1]
    assert eng.state == "hearing"
