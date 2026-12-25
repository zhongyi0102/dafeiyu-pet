# -*- coding: utf-8 -*-
"""seg_bar.py — 展开态分段胶囊控制器、旧页面名映射与紧凑顶栏构造。"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QPushButton, QWidget,
)

from petcore.island import resize_grip

SEGMENTS = (("overview", "概览"), ("daily", "日常"), ("music", "音乐"), ("status", "状态"))
SEGMENT_KEYS = tuple(key for key, _label in SEGMENTS)
DEFAULT_SEGMENT = "overview"

# 旧版 tab 名称 / 中文名 → 新 4 分段
LEGACY_ALIASES = {
    "overview": "overview", "概览": "overview", "首页": "overview",
    "daily": "daily", "日常": "daily", "todo": "daily", "health": "daily",
    "待办": "daily", "健康": "daily",
    "music": "music", "音乐": "music", "歌单": "music", "songs": "music",
    "status": "status", "状态": "status", "weather": "status", "bluetooth": "status",
    "天气": "status", "蓝牙": "status",
}


def resolve_segment(page=None) -> str:
    """把旧版 tab 名称 / 中文名 / 分段索引统一映射为 4 分段 key。"""
    if page is None or isinstance(page, bool):
        return DEFAULT_SEGMENT
    if isinstance(page, int):
        return SEGMENT_KEYS[page] if 0 <= page < len(SEGMENT_KEYS) else DEFAULT_SEGMENT
    raw = str(page).strip()
    alias = LEGACY_ALIASES.get(raw.lower())
    if alias:
        return alias
    for key, label in SEGMENTS:
        if raw == label:
            return key
    return DEFAULT_SEGMENT


def segment_index(page=None) -> int:
    """返回 4 分段在 tabs 中的索引。"""
    return SEGMENT_KEYS.index(resolve_segment(page))


class SegmentedBar(QFrame):
    """胶囊分段控制器：概览 ｜ 日常 ｜ 音乐 ｜ 状态。"""

    changed = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("IslandSegBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(2)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: dict[str, QPushButton] = {}
        for index, (key, label) in enumerate(SEGMENTS):
            button = QPushButton(label, self)
            button.setObjectName("IslandSegBtn")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setAccessibleName("切换到%s页" % label)
            button.clicked.connect(lambda _checked=False, k=key: self._on_clicked(k))
            self._group.addButton(button, index)
            layout.addWidget(button, 1)
            self._buttons[key] = button
        self._current = DEFAULT_SEGMENT
        self.set_current(DEFAULT_SEGMENT, emit=False)

    def _on_clicked(self, key: str) -> None:
        if key == self._current:
            button = self._buttons.get(key)
            if button is not None:
                button.setChecked(True)
            return
        self._current = key
        self.changed.emit(key)

    def set_current(self, key, emit: bool = False) -> None:
        name = key if key in SEGMENT_KEYS else resolve_segment(key)
        self._current = name
        button = self._buttons.get(name)
        if button is not None:
            button.setChecked(True)
        if emit:
            self.changed.emit(name)

    def current(self) -> str:
        return self._current

    def button(self, key: str) -> QPushButton | None:
        return self._buttons.get(key)


def build_expanded_bar(window) -> QWidget:
    """展开态紧凑顶栏：唤醒徽章 + 4 分段胶囊 + 📌钉住 / ✕收起按钮。"""
    bar = QWidget()
    bar.setObjectName("IslandExpandedBar")
    layout = QHBoxLayout(bar)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    hand = Qt.CursorShape.PointingHandCursor

    wake = QPushButton("🐟")
    wake.setObjectName("IslandWakeBadge")
    wake.setFixedSize(30, 30)
    wake.setCursor(hand)
    wake.setToolTip("唤醒大肥鱼")
    wake.setAccessibleName("唤醒大肥鱼聊天窗")
    wake.clicked.connect(window._wake_pet)
    layout.addWidget(wake, 0, Qt.AlignmentFlag.AlignVCenter)

    seg = SegmentedBar(bar)
    seg.changed.connect(window.select_segment)
    layout.addWidget(seg, 1, Qt.AlignmentFlag.AlignVCenter)

    compact = QPushButton("▤")
    compact.setObjectName("IslandCompactBtn")
    compact.setFixedSize(28, 28)
    compact.setCursor(hand)
    compact.setToolTip("切换精简/标准展开")
    compact.setAccessibleName("切换精简/标准展开")
    compact.clicked.connect(lambda _checked=False: resize_grip.toggle_compact_mode(window))
    layout.addWidget(compact, 0, Qt.AlignmentFlag.AlignVCenter)

    pin = QPushButton("📌")
    pin.setObjectName("IslandPinBtn")
    pin.setFixedSize(30, 30)
    pin.setCheckable(True)
    pin.setCursor(hand)
    pin.setToolTip("钉住灵动岛")
    pin.setAccessibleName("钉住灵动岛")
    pin.clicked.connect(lambda _checked=False: window._on_pin_button())
    layout.addWidget(pin, 0, Qt.AlignmentFlag.AlignVCenter)

    close = QPushButton("✕")
    close.setObjectName("IslandCollapseBtn")
    close.setFixedSize(28, 28)
    close.setCursor(hand)
    close.setToolTip("收起灵动岛")
    close.setAccessibleName("收起灵动岛")
    close.clicked.connect(window._on_collapse_button)
    layout.addWidget(close, 0, Qt.AlignmentFlag.AlignVCenter)

    bar.installEventFilter(window)
    for child in bar.findChildren(QWidget):
        child.installEventFilter(window)
    window.wake_btn = wake
    window.seg_bar = seg
    window.compact_btn = compact
    resize_grip.sync_compact_button(window)
    window.pin_btn = pin
    window.collapse_btn = close
    window.expanded_bar = bar
    return bar
