# -*- coding: utf-8 -*-
"""health_cards.py — 灵动岛「日常」页喝水/起身/护眼三张打卡进度卡（Qt UI 层）。"""
from __future__ import annotations

from collections.abc import Mapping
import logging

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

LOG = logging.getLogger(__name__)
HEALTH_KINDS = (("water", "💧", "喝水"), ("stand", "🧘", "起身"), ("eyes", "👀", "护眼"))
CHECKIN_TEXT = "打卡 ✓"
CHECKED_TEXT = "已打卡 ✓"
CHECKED_HOLD_MS = 1200


class HealthCards(QWidget):
    """喝水/起身/护眼三张紧凑圆角打卡卡，保留旧 health_labels/intervals 接口。"""

    def __init__(self, theme=None, owner=None, parent=None):
        super().__init__(parent)
        self.theme = theme
        self.owner = owner
        self.health_labels = {}
        self.health_intervals = {}
        self.progress_bars = {}
        self.buttons = {}
        self.cards = {}
        self._reset_timers = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)
        for kind, icon, _title in HEALTH_KINDS:
            root.addWidget(self._build_card(kind, icon))

    def _build_card(self, kind: str, icon: str) -> QFrame:
        card = QFrame(self)
        card.setObjectName("IslandHealthCard")
        card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        body = QVBoxLayout(card)
        body.setContentsMargins(10, 8, 10, 8)
        body.setSpacing(6)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)
        icon_label = QLabel(icon)
        icon_label.setObjectName("IslandHealthIcon")
        icon_label.setFixedWidth(22)
        icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top.addWidget(icon_label, 0, Qt.AlignmentFlag.AlignVCenter)

        primary = QLabel("")
        primary.setObjectName("IslandHealthPrimary")
        primary.setTextFormat(Qt.TextFormat.RichText)
        primary.setProperty("islandTone", "primary")
        primary.setWordWrap(False)
        primary.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        top.addWidget(primary, 1, Qt.AlignmentFlag.AlignVCenter)

        interval = QLabel("")
        interval.setObjectName("IslandHealthInterval")
        interval.setProperty("islandSmall", True)
        interval.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top.addWidget(interval, 0, Qt.AlignmentFlag.AlignVCenter)

        button = QPushButton(CHECKIN_TEXT)
        button.setObjectName("IslandHealthCheckin")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setFixedHeight(24)
        button.setAccessibleName("立即打卡")
        button.clicked.connect(lambda _checked=False, k=kind: self._on_checkin(k))
        top.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)
        body.addLayout(top)

        bar = QProgressBar(card)
        bar.setObjectName("IslandHealthProgress")
        bar.setTextVisible(False)
        bar.setFixedHeight(4)
        bar.setRange(0, 100)
        bar.setValue(0)
        body.addWidget(bar)

        secondary = QLabel("")
        secondary.setProperty("islandTone", "muted")
        secondary.setProperty("islandSmall", True)
        secondary.setWordWrap(True)
        body.addWidget(secondary)

        self.health_labels[kind] = (primary, secondary)
        self.health_intervals[kind] = interval
        self.progress_bars[kind] = bar
        self.buttons[kind] = button
        self.cards[kind] = card
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda k=kind: self._reset_button(k))
        self._reset_timers[kind] = timer
        return card

    def _on_checkin(self, kind: str) -> None:
        owner = self.owner
        fn = getattr(owner, "checkin_health", None) if owner is not None else None
        if not callable(fn):
            return
        try:
            ok = fn(kind)
        except Exception as exc:
            LOG.debug("[island.health_cards] 健康打卡失败(%s): %s", kind, exc)
            return
        if not ok:
            return
        button = self.buttons.get(kind)
        if button is not None:
            button.setText(CHECKED_TEXT)
        timer = self._reset_timers.get(kind)
        if timer is not None:
            timer.start(CHECKED_HOLD_MS)

    def _reset_button(self, kind: str) -> None:
        button = self.buttons.get(kind)
        if button is not None:
            button.setText(CHECKIN_TEXT)

    def update_progress(self, kind: str, value) -> None:
        """按 confirmed / max(1, cap) 更新今日完成进度条与按钮提示。"""
        bar = self.progress_bars.get(kind)
        if bar is None or not isinstance(value, Mapping):
            return
        try:
            cap = max(1, int(value.get("cap") or 0))
            confirmed = max(0, min(cap, int(value.get("confirmed") or 0)))
        except (TypeError, ValueError, OverflowError):
            return
        bar.setRange(0, cap)
        bar.setValue(confirmed)
        bar.setToolTip("今日已确认 %d / %d" % (confirmed, cap))
        button = self.buttons.get(kind)
        if button is not None and not (self._reset_timers.get(kind) and self._reset_timers[kind].isActive()):
            button.setToolTip("直接打卡：记录一次今日健康确认（今日 %d / %d）" % (confirmed, cap))

    def set_theme(self, theme) -> None:
        self.theme = theme
        self.update()

    def button(self, kind: str):
        return self.buttons.get(kind)

    def progress_bar(self, kind: str):
        return self.progress_bars.get(kind)
