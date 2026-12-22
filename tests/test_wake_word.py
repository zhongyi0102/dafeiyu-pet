# -*- coding: utf-8 -*-
"""tests/test_wake_word.py — 离线中文唤醒词检测器单元测试。"""
from __future__ import annotations

import ast
import os
import struct

from petcore.voice.wake_word import (
    DEFAULT_COOLDOWN_SEC,
    DEFAULT_KEYWORDS,
    OfflineWakeWordDetector,
    default_kws_model_dir,
    should_suspend_wake_word,
)


class _FakeStream:
    def __init__(self) -> None:
        self.accepted: list[tuple[int, int]] = []

    def accept_waveform(self, sample_rate: int, samples) -> None:
        self.accepted.append((int(sample_rate), len(samples)))


class _FakeSpotter:
    def __init__(self, results: list[str]) -> None:
        self._results = list(results)
        self._ready = False
        self.decode_calls = 0
        self.reset_calls = 0

    def create_stream(self) -> _FakeStream:
        return _FakeStream()

    def is_ready(self, _stream) -> bool:
        if not self._ready:
            return False
        self._ready = False
        return True

    def decode_stream(self, _stream) -> None:
        self.decode_calls += 1

    def get_result(self, _stream) -> str:
        if not self._results:
            return ""
        return self._results.pop(0)

    def reset_stream(self, _stream) -> None:
        self.reset_calls += 1


def _pcm16_frame(n_samples: int = 320, amplitude: int = 1000) -> bytes:
    return struct.pack(f"<{n_samples}h", *([amplitude] * n_samples))


def test_should_suspend_wake_word_gates() -> None:
    assert should_suspend_wake_word() is False
    assert should_suspend_wake_word(in_dnd=True) is True
    assert should_suspend_wake_word(meeting_paused=True) is True
    assert should_suspend_wake_word(call_active=True) is True
    assert should_suspend_wake_word(singing=True) is True
    assert should_suspend_wake_word(in_dnd=True, call_active=True) is True


def test_keyword_detection_and_refractory_cooldown() -> None:
    now = [10.0]
    spotter = _FakeSpotter(["", "大肥鱼", "大肥鱼", "大肥鱼"])
    det = OfflineWakeWordDetector(
        spotter=spotter,
        cooldown_sec=DEFAULT_COOLDOWN_SEC,
        clock=lambda: now[0],
    )
    ok, reason = det.availability()
    assert ok is True and reason == "ok"

    frame = _pcm16_frame()
    assert det.feed_pcm16(frame) == ""
    assert det.feed_pcm16(frame) == "大肥鱼"
    assert spotter.reset_calls == 1

    # 冷却窗口（< 2.5s）内二次命中被抑制，但仍重置 stream
    now[0] += 1.2
    assert det.feed_pcm16(frame) == ""
    assert spotter.reset_calls == 2

    # 超过 2.5s 后允许再次触发
    now[0] += 1.5
    assert det.feed_pcm16(frame) == "大肥鱼"
    assert spotter.reset_calls == 3


def test_empty_pcm_and_reset() -> None:
    spotter = _FakeSpotter(["大肥鱼"])
    det = OfflineWakeWordDetector(spotter=spotter)
    assert det.feed_pcm16(b"") == ""
    assert det.feed_pcm16(b"\x01") == ""
    det.reset()
    assert spotter.reset_calls == 0 or det._stream is not None
    assert det.feed_pcm16(_pcm16_frame()) == "大肥鱼"
    det.reset()
    assert spotter.reset_calls >= 2


def test_real_kws_model_availability_and_silence_feed() -> None:
    model_dir = default_kws_model_dir()
    assert os.path.isdir(model_dir), f"missing model dir: {model_dir}"

    # 校验 DEFAULT_KEYWORDS 中的拼音 token 全部存在于 tokens.txt
    tokens_path = os.path.join(model_dir, "tokens.txt")
    with open(tokens_path, "r", encoding="utf-8") as fh:
        vocab = {line.split()[0] for line in fh if line.strip()}
    pinyin_part = DEFAULT_KEYWORDS.strip().split("@")[0].strip().split()
    assert pinyin_part == ["d", "à", "f", "éi", "y", "ú"]
    for tok in pinyin_part:
        assert tok in vocab, f"token {tok!r} not in tokens.txt"

    det = OfflineWakeWordDetector(model_dir=model_dir)
    ok, reason = det.availability()
    assert ok is True, f"KWS model should be available, got: {reason}"

    # 喂入 0.2s 静音不应误触发，且能正常懒加载并重置
    silence = b"\x00\x00" * 3200
    assert det.feed_pcm16(silence, sample_rate=16000) == ""
    det.reset()


def test_missing_model_dir_reports_unavailable() -> None:
    det = OfflineWakeWordDetector(model_dir=os.path.join(default_kws_model_dir(), "__nonexistent__"))
    ok, reason = det.availability()
    assert ok is False
    assert "不存在" in reason
    assert det.feed_pcm16(_pcm16_frame()) == ""


def test_wake_word_module_zero_qt_imports() -> None:
    src_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "petcore",
        "voice",
        "wake_word.py",
    )
    assert os.path.getsize(src_path) <= 12 * 1024
    with open(src_path, "r", encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), filename=src_path)
    qt_prefixes = ("PySide6", "PyQt5", "PyQt6", "qtpy")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith(qt_prefixes), f"Qt import forbidden: {alias.name}"
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith(qt_prefixes), f"Qt import forbidden: {node.module}"
