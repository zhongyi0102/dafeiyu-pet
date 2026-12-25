# -*- coding: utf-8 -*-
"""media_ticker.py — 灵动岛音乐进度平滑走秒插值器（250ms 步进，暂停/隐藏零耗电）。"""
from __future__ import annotations

import time
from typing import Callable

from PySide6.QtCore import QObject, QTimer, Signal

TICK_INTERVAL_MS = 250


def interpolate_position_ms(
    base_pos_ms: int,
    duration_ms: int,
    elapsed_sec: float,
    playing: bool,
) -> int:
    """根据基准进度与经过秒数计算平滑进度（毫秒），不超出总时长。"""
    base = max(0, int(base_pos_ms or 0))
    dur = max(0, int(duration_ms or 0))
    if not playing or elapsed_sec <= 0:
        return min(dur, base) if dur > 0 else base
    pos = base + int(round(float(elapsed_sec) * 1000.0))
    return min(dur, pos) if dur > 0 else pos


class MediaProgressTicker(QObject):
    """在两次 1s Folia 轮询之间平滑推进进度条；暂停或离线自动停表。"""

    progressed = Signal(int, int)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        clock: Callable[[], float] | None = None,
        interval_ms: int = TICK_INTERVAL_MS,
    ) -> None:
        super().__init__(parent)
        self._clock = clock or time.monotonic
        self._base_pos_ms = 0
        self._duration_ms = 0
        self._playing = False
        self._anchor_ts = float(self._clock())
        self._timer = QTimer(self)
        self._timer.setInterval(max(50, int(interval_ms)))
        self._timer.timeout.connect(self._on_tick)

    def sync(
        self,
        position_ms: int,
        duration_ms: int,
        playing: bool,
        *,
        now: float | None = None,
    ) -> None:
        self._base_pos_ms = max(0, int(position_ms or 0))
        self._duration_ms = max(0, int(duration_ms or 0))
        self._playing = bool(playing)
        self._anchor_ts = float(self._clock() if now is None else now)
        if self._playing and self._duration_ms > 0:
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()

    def stop(self) -> None:
        self._playing = False
        self._timer.stop()

    def is_running(self) -> bool:
        return self._timer.isActive()

    def current_position_ms(self, now: float | None = None) -> int:
        ts = float(self._clock() if now is None else now)
        elapsed = max(0.0, ts - self._anchor_ts)
        return interpolate_position_ms(
            self._base_pos_ms, self._duration_ms, elapsed, self._playing
        )

    def _on_tick(self) -> None:
        if not self._playing:
            self._timer.stop()
            return
        pos = self.current_position_ms()
        self.progressed.emit(pos, self._duration_ms)
        if self._duration_ms > 0 and pos >= self._duration_ms:
            self._timer.stop()
