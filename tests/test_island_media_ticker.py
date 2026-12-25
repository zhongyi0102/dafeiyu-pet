# -*- coding: utf-8 -*-
"""Wave 15 Slice B 音乐进度平滑走秒插值器单测。"""
from __future__ import annotations

import os
import sys

os.environ.setdefault("DFY_TEST_MODE", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from petcore.island.media_ticker import MediaProgressTicker, interpolate_position_ms


def test_interpolate_position_ms_bounds():
    assert interpolate_position_ms(10_000, 200_000, 1.5, True) == 11_500
    assert interpolate_position_ms(199_000, 200_000, 5.0, True) == 200_000
    assert interpolate_position_ms(10_000, 200_000, 3.0, False) == 10_000
    assert interpolate_position_ms(10_000, 200_000, -2.0, True) == 10_000
    assert interpolate_position_ms(-50, 200_000, 0.0, False) == 0


def test_media_progress_ticker_lifecycle_and_signal():
    app = QApplication.instance() or QApplication(sys.argv[:1])
    assert app is not None
    now = [100.0]
    ticker = MediaProgressTicker(clock=lambda: now[0])
    seen: list[tuple[int, int]] = []
    ticker.progressed.connect(lambda p, d: seen.append((p, d)))

    ticker.sync(5_000, 120_000, True, now=100.0)
    assert ticker.is_running() is True
    now[0] = 101.25
    assert ticker.current_position_ms() == 6_250
    ticker._on_tick()
    assert seen[-1] == (6_250, 120_000)

    ticker.sync(6_250, 120_000, False, now=101.25)
    assert ticker.is_running() is False
    now[0] = 105.0
    assert ticker.current_position_ms() == 6_250

    ticker.stop()
    assert ticker.is_running() is False
