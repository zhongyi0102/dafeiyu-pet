# -*- coding: utf-8 -*-
"""test_night_mode.py — 自动深夜轻声模式（22:30–07:00）单测。"""
from __future__ import annotations

import datetime
import os
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from petcore.voice.coordinator import VoiceCoordinator
from petcore.voice.night_mode import (
    effective_voice_volume,
    is_night_whisper_time,
    select_polish_preset,
)
from petcore.voice.voice_polish import DAY_PRESET, NIGHT_WHISPER_PRESET


@pytest.mark.parametrize(
    ("hour", "minute", "expected"),
    [
        (22, 29, False),
        (22, 30, True),
        (23, 59, True),
        (0, 0, True),
        (2, 0, True),
        (6, 59, True),
        (7, 0, False),
        (14, 0, False),
    ],
)
def test_night_whisper_boundary_times(hour: int, minute: int, expected: bool):
    dt = datetime.datetime(2026, 12, 22, hour, minute)
    assert is_night_whisper_time(dt) is expected
    assert is_night_whisper_time(dt.time()) is expected


def test_select_polish_preset_respects_time_and_opt_out():
    night = datetime.datetime(2026, 12, 22, 23, 15)
    day = datetime.datetime(2026, 12, 22, 14, 0)

    assert select_polish_preset(None, now=night) == "night_whisper"
    assert select_polish_preset({}, now=night) == "night_whisper"
    assert select_polish_preset({"night_whisper_auto": True}, now=night) == "night_whisper"
    assert select_polish_preset({"night_whisper_auto": False}, now=night) == "day"
    assert select_polish_preset(None, now=day) == "day"
    assert select_polish_preset({"night_whisper_auto": True}, now=day) == "day"


def test_effective_voice_volume_softening_floor_and_opt_out():
    night = datetime.datetime(2026, 12, 22, 2, 0)
    day = datetime.datetime(2026, 12, 22, 14, 0)

    # 深夜柔化 20%
    assert effective_voice_volume(80, {}, now=night) == 64
    assert effective_voice_volume(100, {}, now=night) == 80
    # 下限钳制到 18
    assert effective_voice_volume(20, {}, now=night) == 18
    assert effective_voice_volume(10, {}, now=night) == 18
    # 静音保持 0，不意外取消静音
    assert effective_voice_volume(0, {}, now=night) == 0
    # 白天原样返回
    assert effective_voice_volume(80, {}, now=day) == 80
    assert effective_voice_volume(10, {}, now=day) == 10
    # 显式关闭自动深夜模式时不降音量
    assert effective_voice_volume(80, {"night_whisper_auto": False}, now=night) == 80


def test_coordinator_maybe_polish_wav_uses_night_mode_preset():
    cfg = {"volume": 80, "night_whisper_auto": True}
    app = SimpleNamespace(cfg={"voice": cfg})
    voice_mod = SimpleNamespace(normalize_voice_cfg=lambda v: dict(v or {}), DEFAULT_VOICE_CFG={})
    coord = VoiceCoordinator(app, lambda: voice_mod, ".")
    captured = {}

    def _fake_polish(wav, preset=None):
        captured["preset"] = preset
        return wav

    with (
        patch("petcore.voice.coordinator.select_polish_preset", return_value="night_whisper"),
        patch("petcore.voice.voice_polish.polish_dialogue_wav_bytes", side_effect=_fake_polish),
    ):
        assert coord._maybe_polish_wav(b"RIFF" + b"\x00" * 44) == b"RIFF" + b"\x00" * 44
        assert captured["preset"] == NIGHT_WHISPER_PRESET

    with (
        patch("petcore.voice.coordinator.select_polish_preset", return_value="day"),
        patch("petcore.voice.voice_polish.polish_dialogue_wav_bytes", side_effect=_fake_polish),
    ):
        coord._maybe_polish_wav(b"RIFF" + b"\x00" * 44)
        assert captured["preset"] == DAY_PRESET


def test_coordinator_effective_volume_hooks_night_mode():
    cfg = {"volume": 80, "night_whisper_auto": True}
    app = SimpleNamespace(cfg={"voice": cfg})
    voice_mod = SimpleNamespace(normalize_voice_cfg=lambda v: dict(v or {}), DEFAULT_VOICE_CFG={})
    coord = VoiceCoordinator(app, lambda: voice_mod, ".")

    with patch("petcore.voice.night_mode.is_night_whisper_time", return_value=True):
        assert coord._effective_volume() == 64
        assert coord._effective_volume({"volume": 80, "night_whisper_auto": False}) == 80
    with patch("petcore.voice.night_mode.is_night_whisper_time", return_value=False):
        assert coord._effective_volume() == 80


def test_night_mode_zero_qt_and_size_budget():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    nm_path = os.path.join(root, "petcore", "voice", "night_mode.py")
    coord_path = os.path.join(root, "petcore", "voice", "coordinator.py")
    nm_src = open(nm_path, encoding="utf-8").read()
    assert "PySide6" not in nm_src and "PyQt" not in nm_src
    assert len(nm_src.encode("utf-8")) <= 8 * 1024
    assert os.path.getsize(coord_path) <= 25 * 1024
