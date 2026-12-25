# -*- coding: utf-8 -*-
"""resize_grip.py — 灵动岛右下角拖拽调尺寸角标、精简/标准态切换与分段记忆。"""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from petcore.island.layout import (
    COMPACT_MAX_WIDTH,
    COMPACT_WIDTH,
    CUSTOM_HEIGHT_RANGE,
    CUSTOM_WIDTH_RANGE,
    SEGMENT_KEYS,
    display_options,
)

GRIP_SIZE = 14
GRIP_MARGIN = 4
_COMPACT_TEXT = {True: "▫", False: "▤"}


def _display(window):
    state = getattr(window.owner, "state", None)
    data = getattr(state, "data", None) or {}
    return display_options(data.get("display"))


def _stop_geo_anim(window):
    anim = getattr(window, "_geo_anim", None)
    if anim is None:
        return
    anim.stop()
    anim.deleteLater()
    window._geo_anim = None


class IslandResizeGrip(QWidget):
    """展开态右下角 14x14 调尺寸角标；折叠/提醒态由 sync() 隐藏。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("IslandResizeGrip")
        self.setFixedSize(GRIP_SIZE, GRIP_SIZE)
        self.setMouseTracking(True)
        self.setToolTip("拖动调整大小 · 双击恢复默认")
        self.setAccessibleName("拖动调整灵动岛大小")
        self._hovered = False
        self._drag = None

    def reposition(self):
        parent = self.parentWidget()
        if parent is None:
            return
        self.move(max(0, parent.width() - GRIP_SIZE - GRIP_MARGIN),
                  max(0, parent.height() - GRIP_SIZE - GRIP_MARGIN))

    def enterEvent(self, event):
        self._hovered = True
        self.setCursor(Qt.CursorShape.SizeFDiagCursor)
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.unsetCursor()
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        window = self.parentWidget()
        if event.button() != Qt.MouseButton.LeftButton or window is None:
            return super().mousePressEvent(event)
        _stop_geo_anim(window)
        self._drag = {
            "press": event.globalPosition().toPoint(),
            "size": (window.width(), window.height()),
            "moved": False,
        }
        event.accept()

    def mouseMoveEvent(self, event):
        if self._drag is None or not (event.buttons() & Qt.MouseButton.LeftButton):
            return super().mouseMoveEvent(event)
        window = self.parentWidget()
        if window is None:
            return
        delta = event.globalPosition().toPoint() - self._drag["press"]
        start_w, start_h = self._drag["size"]
        width = max(CUSTOM_WIDTH_RANGE[0], min(CUSTOM_WIDTH_RANGE[1], start_w + delta.x()))
        height = max(CUSTOM_HEIGHT_RANGE[0], min(CUSTOM_HEIGHT_RANGE[1], start_h + delta.y()))
        if delta.x() or delta.y():
            self._drag["moved"] = True
        window.setFixedSize(width, height)
        self.reposition()
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self._drag is None:
            return super().mouseReleaseEvent(event)
        drag = self._drag
        self._drag = None
        window = self.parentWidget()
        if not drag["moved"] or window is None:
            event.accept()
            return
        ok = window.owner.set_display_options({
            "custom_width": window.width(), "custom_height": window.height(),
        })
        if ok is False:
            window.place()
        event.accept()

    def mouseDoubleClickEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mouseDoubleClickEvent(event)
        window = self.parentWidget()
        self._drag = None
        if window is None:
            return
        _stop_geo_anim(window)
        ok = window.owner.set_display_options({"custom_width": 0, "custom_height": 0})
        if ok is not False:
            window.place()
        event.accept()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        theme = getattr(self.parentWidget(), "theme", None)
        color = QColor(getattr(theme, "border", "#8892a0"))
        color.setAlpha(170 if self._hovered else 90)
        pen = QPen(color, 1.2)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        rect = QRectF(self.rect())
        painter.drawArc(rect.adjusted(1.5, 1.5, -1.5, -1.5), 270 * 16, 90 * 16)
        color.setAlpha(110 if self._hovered else 50)
        painter.setPen(QPen(color, 1.0))
        painter.drawArc(rect.adjusted(4.5, 4.5, -4.5, -4.5), 270 * 16, 90 * 16)


def mount(window):
    grip = IslandResizeGrip(window)
    grip.hide()
    return grip


def sync(window):
    """按展开/提醒状态显示并定位角标；供 place()/resizeEvent 调用。"""
    grip = getattr(window, "resize_grip", None)
    if grip is None:
        return
    visible = bool(getattr(window, "expanded", False)) and getattr(window, "reminder", None) is None
    grip.setVisible(visible)
    if visible:
        grip.reposition()
        grip.raise_()


def sync_compact_button(window):
    button = getattr(window, "compact_btn", None)
    if button is not None:
        button.setText(_COMPACT_TEXT[_display(window)["compact_mode"]])


def toggle_compact_mode(window):
    """切换精简/标准展开并持久化；立即以动画重新布局。"""
    target = not _display(window)["compact_mode"]
    from petcore.island import dock_menu
    ok = dock_menu.apply_display_changes(window, {"compact_mode": target})
    if ok is False:
        return False
    sync_compact_button(window)
    return True


def remember_last_segment(window, key):
    """静默记录最近分段 key；优先直接落盘状态，避免触发布局回环。"""
    from petcore.island.seg_bar import resolve_segment
    name = resolve_segment(key)
    if name not in SEGMENT_KEYS:
        name = SEGMENT_KEYS[0]
    if _display(window)["last_segment"] == name:
        return name
    state = getattr(window.owner, "state", None)
    setter = getattr(state, "set_display", None)
    if callable(setter):
        try:
            setter({"last_segment": name})
        except OSError:
            return name
        return name
    window.owner.set_display_options({"last_segment": name})
    return name


def restore_last_segment(window):
    """展开时恢复上次停留的分段页；提醒态不覆盖提醒页。"""
    if getattr(window, "reminder", None) is not None:
        return None
    key = _display(window)["last_segment"]
    tabs = getattr(window, "tabs", None)
    if tabs is not None:
        from petcore.island.seg_bar import segment_index
        if tabs.currentIndex() == segment_index(key):
            seg = getattr(window, "seg_bar", None)
            if seg is not None and seg.current() != key:
                seg.set_current(key)
            return key
    window.select_segment(key)
    return key


def compact_width(options):
    """精简态展开宽度基准：min(custom_width or 360, 380)。"""
    opts = display_options(options)
    return min(opts["custom_width"] or COMPACT_WIDTH, COMPACT_MAX_WIDTH)
