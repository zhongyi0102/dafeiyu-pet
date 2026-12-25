# -*- coding: utf-8 -*-
"""gesture_paint.py — 灵动岛定位、拖拽手势、避让与圆角自绘（从 island/widget.py 拆出）。"""
import time
from PySide6.QtCore import Qt, QRectF, QEvent
from PySide6.QtGui import QColor, QPainter, QPainterPath, QRegion, QCursor
from PySide6.QtWidgets import QApplication, QWidget
from petcore.island.layout import placement, offset_for_delta

POSITION_HOLD_MS = 500
TODO_PANEL_WIDTH = 720

def _screen_area(screen):
    screen = screen or QApplication.primaryScreen()
    return screen.availableGeometry() if screen else QApplication.primaryScreen().availableGeometry()

def place(self):
    restoring = self._scroll_restoring
    self._scroll_restoring = True
    try:
        self._place()
        if hasattr(self, "scroll") and self.expanded and not self.reminder:
            self._restore_scroll(self._page_scroll.get(self.tabs.currentWidget(), (0, 0)))
    finally:
        self._scroll_restoring = restoring

def _place(self):
    self._cancel_position_gesture(reposition=False)
    screen = self.owner.target_screen()
    if screen is None:
        return
    area = _screen_area(screen)
    self._screen = screen
    self.fade.stop()
    self.setWindowOpacity(1.0)
    options = self.owner.state.data["display"]
    self._apply_scale(options["size"] / 100)
    minimal = self.minimal
    side = not self.expanded and options["dock"] != "top"
    scale = self._scale
    margin = 0 if minimal else round((4 if side else 16) * scale)
    self.layout().setContentsMargins(margin, round(4 * scale) if side and not minimal else 0,
                                     margin, 0 if minimal else round((4 if side else 16 if self.expanded else 0) * scale))
    if hasattr(self, "header_row"):
        self.header_row.setVisible(not minimal)
    self.header.setVisible(not minimal)
    self.header.setFixedHeight(round((120 if side else 44) * scale))
    if hasattr(self, "_sync_capsule_controls_visibility"):
        self._sync_capsule_controls_visibility()
    content_width = self._todo_panel_width()
    panel_width = placement((area.x(), area.y(), area.width(), area.height()), options, True,
                            bool(self.reminder), content_width=content_width)[2]
    self._fit_todo_preview(panel_width - round(32 * scale))
    page_layout = self.tabs.currentWidget().layout()
    page_layout.invalidate()
    page_width = max(1, panel_width - round(32 * scale))
    page_height = (page_layout.heightForWidth(page_width) if page_layout.hasHeightForWidth()
                   else page_layout.sizeHint().height())
    self.tabs.setFixedHeight(self.tabs.tabBar().sizeHint().height() + page_height)
    compact = self.expanded and not self.reminder
    self.body.setMinimumHeight(0 if self.expanded else round((410 - 68) * scale))
    self.body.layout().invalidate()
    content_height = (self.body.layout().sizeHint().height() / scale + 68) if compact else None
    self._content_height = content_height
    self.header.setText("大\n肥\n鱼" if side else self._header_summary)
    self.header.setToolTip((self._header_summary + "\n" if side else "") + "短按展开/收起 · 长按半秒后沿边拖动")
    x, y, width, height = placement((area.x(), area.y(), area.width(), area.height()), options,
                                    self.expanded, bool(self.reminder), minimal, content_height,
                                    content_width=content_width)
    self.setFixedSize(width, height)
    if self.reminder:
        self._fit_alert_text(width, height)
    self.move(x, y)
    self._open_position = self.pos()
    self._update_mask()
    self.setAccessibleDescription("应用避让中，点击细线展开" if minimal else
                                  "已展开" if self.expanded else "已收起")
    self.setToolTip("应用避让中 · 短按展开 · 长按半秒后沿边拖动" if minimal else "")
    self.update()

def _todo_panel_width(self):
    return TODO_PANEL_WIDTH if self.expanded and not self.reminder and self.tabs.currentWidget() is self.todo_page else None

def _begin_position_gesture(self, point):
    if self.owner._editing or not self.isVisible():
        return
    # 按下时先停止原淡入/位移动画，预览从正式位置起算，不累计动画偏移。
    self.place()
    if self._screen is None:
        return
    self._position_gesture = {"started": time.monotonic(), "current": point,
                              "press": point, "anchor": point, "armed": False,
                              "click_cancelled": False,
                              "area": _screen_area(self._screen),
                              "options": dict(self.owner.state.data["display"]),
                              "offset": self.owner.state.data["display"]["offset"]}
    self.header.setDown(True)
    self.header.setFocus(Qt.FocusReason.MouseFocusReason)
    self._position_hold.start(POSITION_HOLD_MS)

def _arm_position_gesture(self):
    gesture = self._position_gesture
    if gesture is None:
        return
    if not QApplication.mouseButtons() & Qt.MouseButton.LeftButton:
        self._cancel_position_gesture()
        return
    # 精确定时器仍可能被事件循环推迟；不在半秒前开启移动。
    remaining = POSITION_HOLD_MS - (time.monotonic() - gesture["started"]) * 1000
    if remaining > 0:
        self._position_hold.start(max(1, int(remaining) + 1))
        return
    gesture["armed"] = True
    gesture["anchor"] = gesture["current"]  # 半秒前的鼠标位移不补跳到新位置。
    self.header.setDown(False)
    self.setCursor(Qt.CursorShape.ClosedHandCursor)
    self.header.setCursor(Qt.CursorShape.ClosedHandCursor)

def _move_position_gesture(self, point):
    gesture = self._position_gesture
    if gesture is None:
        return
    gesture["current"] = point
    if (point - gesture["press"]).manhattanLength() >= QApplication.startDragDistance():
        gesture["click_cancelled"] = True
    if not gesture["armed"]:
        return
    area = gesture["area"]
    options = dict(gesture["options"])
    delta = point - gesture["anchor"]
    offset = offset_for_delta((area.x(), area.y(), area.width(), area.height()), options,
                              delta.x() if options["dock"] == "top" else delta.y(),
                              expanded=self._todo_panel_width() is not None,
                              content_width=self._todo_panel_width())
    if offset == gesture["offset"]:
        return
    gesture["offset"] = options["offset"] = offset
    x, y, _w, _h = placement((area.x(), area.y(), area.width(), area.height()), options,
                             self.expanded, bool(self.reminder), self.minimal, self._content_height,
                             content_width=self._todo_panel_width())
    # 只移动现有窗口，不逐帧重建控件或写配置；松手才原子保存一次。
    self.move(x, y)
    self._open_position = self.pos()

def _finish_position_gesture(self, point):
    gesture = self._position_gesture
    if gesture is None:
        return
    self._move_position_gesture(point)
    long_press = gesture["armed"] or (time.monotonic() - gesture["started"]) * 1000 >= POSITION_HOLD_MS
    offset = gesture["offset"]
    changed = offset != gesture["options"]["offset"]
    self._cancel_position_gesture(reposition=False)
    if changed:
        if not self.owner.set_display_options({"offset": offset}):
            self.place()  # 写盘失败返回原位置，不保留看似已保存的预览。
            self.header.setToolTip("位置保存失败，已恢复原位置；请重试。")
            self.setToolTip("位置保存失败，已恢复原位置；请重试。")
            self.owner.signals.display_changed.emit()
    elif not long_press and not gesture["click_cancelled"]:
        self.toggle()

def _cancel_position_gesture(self, reposition=True):
    if self._position_gesture is None:
        return
    self._position_gesture = None
    self._position_hold.stop()
    self.header.setDown(False)
    self.header.unsetCursor()
    self.unsetCursor()
    self._last_tick = time.monotonic()
    if reposition:
        self.place()

def eventFilter(self, watched, event):
    kind = event.type()
    if self.reminder is not None and kind == QEvent.Type.Wheel:
        self._reminder_scroll_changed()
    if (self.reminder is not None and self._reminder_view is not None
            and self.tabs.isAncestorOf(watched)
            and kind in (QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress, QEvent.Type.Wheel)):
        self._reminder_view["expanded"] = True
        self._reminder_view["scroll_changed"] = True
    if kind in (QEvent.Type.Hide, QEvent.Type.WindowDeactivate, QEvent.Type.UngrabMouse):
        self._cancel_position_gesture()
    if watched is self.header or watched is self:
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            if event.button() == Qt.MouseButton.LeftButton and (watched is self.header or not self.expanded):
                self._begin_position_gesture(event.globalPosition().toPoint())
                event.accept()
                return True
        elif kind == QEvent.Type.MouseMove and self._position_gesture is not None:
            if event.buttons() & Qt.MouseButton.LeftButton:
                self._move_position_gesture(event.globalPosition().toPoint())
            else:
                self._cancel_position_gesture()
            event.accept()
            return True
        elif kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            if self._position_gesture is not None:
                self._finish_position_gesture(event.globalPosition().toPoint())
                event.accept()
                return True
    return QWidget.eventFilter(self, watched, event)

@property
def minimal(self):
    return self.avoiding and not self.expanded and not self.reminder

def set_avoiding(self, avoiding):
    if self.avoiding == bool(avoiding):
        return
    self.avoiding = bool(avoiding)
    if self.avoiding and self.expanded and not self.reminder and not self.owner._editing:
        if not self.pointer_inside() and not self.isActiveWindow():
            self.set_expanded(False)
            return
    self.place()

def pointer_inside(self):
    cursor = QCursor.pos()
    if self.rect().contains(self.mapFromGlobal(cursor)):
        return True
    # 顶部细线贴边，而展开面板有8px间距；停在原细线也算悬停，避免反复开合。
    # 仅检测原细线安全区，不创建挡鼠标的大透明窗口。
    if self.avoiding and self.expanded and self._screen is not None:
        area = _screen_area(self._screen)
        x, y, w, h = placement((area.x(), area.y(), area.width(), area.height()),
                               self.owner.state.data["display"], minimal=True)
        return x <= cursor.x() < x + w and y <= cursor.y() < y + h
    return False


def pulse(self):
    now = time.monotonic()
    elapsed = max(0.0, now - self._last_tick)
    self._last_tick = now
    if self._position_gesture is not None:
        return  # 长按/拖动时提醒计时暂停，松手重新起算，不清理失败提醒。
    hovered = self.pointer_inside()
    if (self.reminder and self._reminder_controls_visible() and not self._response_failed
            and not hovered and not self.isActiveWindow()):
        self._remaining -= elapsed
        if self._remaining <= 0:
            self.clear_reminder()
    if self.expanded and not self.reminder and not hovered and not self.isActiveWindow():
        self.set_expanded(False)

def _update_mask(self):
    path = QPainterPath()
    radius = min(round((24 if self.expanded else 22) * (self._scale or 1)),
                 self.width() / 2, self.height() / 2)
    path.addRoundedRect(QRectF(self.rect()), radius, radius)
    self.setMask(QRegion(path.toFillPolygon().toPolygon()))

def resizeEvent(self, event):
    self._update_mask()
    QWidget.resizeEvent(self, event)

def hideEvent(self, event):
    self._cancel_position_gesture()
    self.fade.stop()
    self.setWindowOpacity(1.0)
    self.owner.sync_bluetooth()
    QWidget.hideEvent(self, event)

def paintEvent(self, event):
    painter = QPainter(self)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QColor(self.theme.border))
    painter.setBrush(QColor(self.theme.muted if self.minimal else self.theme.surface))
    radius = min(round((24 if self.expanded else 22) * (self._scale or 1)),
                 self.width() / 2, self.height() / 2)
    painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), radius, radius)

