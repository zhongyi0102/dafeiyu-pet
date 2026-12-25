# -*- coding: utf-8 -*-
"""gesture_paint.py — 灵动岛定位、拖拽手势、悬停状态应用、几何动画与圆角自绘。"""
import time
from PySide6.QtCore import (Qt, QRectF, QRect, QEvent, QTimer, QPropertyAnimation, QEasingCurve)
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QRadialGradient, QCursor
from PySide6.QtWidgets import QApplication, QWidget
from petcore.consts import TEST_MODE
from petcore.island import hover_state
from petcore.island.layout import placement, offset_for_delta
from petcore.island.seg_bar import SEGMENT_KEYS

POSITION_HOLD_MS = 500
TODO_PANEL_WIDTH = 720
DRAG_START_PX = 8
EXPANDED_HEADER_HEIGHT = 36
GEO_ANIM_MS = 200


def init_hover(self):
    """初始化悬停状态机、延迟定时器、几何动画槽与氛围微光字段。"""
    self._hover_machine = hover_state.HoverStateMachine()
    self._hover_timer = QTimer(self)
    self._hover_timer.setSingleShot(True)
    self._hover_timer.setTimerType(Qt.TimerType.PreciseTimer)
    self._hover_timer.timeout.connect(lambda: _hover_tick(self))
    self._geo_anim = None
    self._ambient_color = None
    self._app_filter_on = False


def _screen_area(screen):
    screen = screen or QApplication.primaryScreen()
    return screen.availableGeometry() if screen else QApplication.primaryScreen().availableGeometry()


def place(self, animate=False):
    restoring = self._scroll_restoring
    self._scroll_restoring = True
    try:
        self._place(animate=animate)
        if hasattr(self, "scroll") and self.expanded and not self.reminder:
            self._restore_scroll(self._page_scroll.get(self.tabs.currentWidget(), (0, 0)))
    finally:
        self._scroll_restoring = restoring


def _place(self, animate=False):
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
    minimal = self.minimal()
    side = not self.expanded and options["dock"] != "top"
    scale = self._scale
    margin = 0 if minimal else round((4 if side else 16) * scale)
    self.layout().setContentsMargins(margin, round(4 * scale) if side and not minimal else 0,
                                     margin, 0 if minimal else round((4 if side else 16 if self.expanded else 0) * scale))
    self._sync_header_mode()
    self.header.setFixedHeight(round((120 if side else 44) * scale))
    if hasattr(self, "expanded_bar"):
        self.expanded_bar.setFixedHeight(round(EXPANDED_HEADER_HEIGHT * scale))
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
    tab_bar = self.tabs.tabBar()
    bar_height = 0 if tab_bar.isHidden() else tab_bar.sizeHint().height()
    self.tabs.setFixedHeight(bar_height + page_height)
    compact = self.expanded and not self.reminder
    self.body.setMinimumHeight(0 if self.expanded else round((410 - 68) * scale))
    self.body.layout().invalidate()
    content_height = None
    if compact:
        head_h = self.expanded_bar.height() if hasattr(self, "expanded_bar") else self.header.height()
        margins = self.layout().contentsMargins()
        total = (head_h + self.layout().spacing() + self.body.layout().sizeHint().height()
                 + margins.top() + margins.bottom())
        content_height = total / scale
    self._content_height = content_height
    self.header.setText("大\n肥\n鱼" if side else self._header_summary)
    self.header.setToolTip((self._header_summary + "\n" if side else "") + "短按展开/收起 · 长按或拖动沿边调位")
    x, y, width, height = placement((area.x(), area.y(), area.width(), area.height()), options,
                                    self.expanded, bool(self.reminder), minimal, content_height,
                                    content_width=content_width)
    self._apply_geometry(x, y, width, height, animate)
    if self.reminder:
        self._fit_alert_text(width, height)
    self._open_position = self.pos()
    self._update_mask()
    self.setAccessibleDescription("应用避让中，点击细线展开" if minimal else
                                  "已展开" if self.expanded else "已收起")
    self.setToolTip("应用避让中 · 短按展开 · 长按半秒后沿边拖动" if minimal else "")
    self.update()


def _apply_geometry(self, x, y, width, height, animate):
    """几何过渡：开启动画时用 OutCubic 平滑过渡，结束后再锁定固定尺寸。"""
    target = QRect(x, y, width, height)
    anim = getattr(self, "_geo_anim", None)
    if anim is not None:
        anim.stop()
        self._geo_anim = None
    can_animate = (bool(animate) and self.isVisible() and not TEST_MODE
                   and self.owner.animations_on() and self.geometry() != target
                   and self._position_gesture is None)
    if can_animate:
        self.setMinimumSize(0, 0)
        self.setMaximumSize(16777215, 16777215)
        anim = QPropertyAnimation(self, b"geometry", self)
        anim.setDuration(GEO_ANIM_MS)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.setStartValue(self.geometry())
        anim.setEndValue(target)
        anim.finished.connect(lambda t=target: self._finish_geometry_anim(t))
        self._geo_anim = anim
        anim.start()
        return
    self.setFixedSize(width, height)
    self.move(x, y)


def _finish_geometry_anim(self, target):
    self._geo_anim = None
    self.setFixedSize(target.width(), target.height())
    self.move(target.topLeft())
    self._open_position = self.pos()
    self.update()


def _sync_header_mode(self):
    """折叠态显示摘要顶栏；展开态显示唤醒徽章 + 4 分段胶囊 + 锁定按钮。"""
    minimal = self.minimal()
    reminder = getattr(self, "reminder", None) is not None
    show_bar = bool(getattr(self, "expanded", False)) and not reminder and not minimal
    show_bar = show_bar and hasattr(self, "expanded_bar")
    if hasattr(self, "expanded_bar"):
        self.expanded_bar.setVisible(show_bar)
    self.header.setVisible(not minimal and not show_bar)
    if hasattr(self, "header_row"):
        self.header_row.setVisible(not minimal)
    if hasattr(self, "seg_bar"):
        index = self.tabs.currentIndex()
        key = SEGMENT_KEYS[index] if 0 <= index < len(SEGMENT_KEYS) else "overview"
        if self.seg_bar.current() != key:
            self.seg_bar.set_current(key)
    machine = getattr(self, "_hover_machine", None)
    if hasattr(self, "collapse_btn") and machine is not None:
        locked = machine.pinned
        self.collapse_btn.setText("🔒" if locked else "🔓")
        self.collapse_btn.setToolTip("已锁定展开 · 点击收起" if locked else "预览展开 · 点击收起")
    if machine is not None and machine.pinned and not reminder:
        _install_app_filter(self)
    else:
        _remove_app_filter(self)


def _todo_panel_width(self):
    """4 分段统一 460 基准宽度，不再为待办单独加宽。"""
    return None


def _begin_position_gesture(self, point, toggle=True):
    if self.owner._editing or not self.isVisible():
        return
    # 按下时先停止原淡入/位移动画，预览从正式位置起算，不累计动画偏移。
    self.place()
    if self._screen is None:
        return
    self._position_gesture = {"started": time.monotonic(), "current": point,
                              "press": point, "anchor": point, "armed": False,
                              "click_cancelled": False, "toggle": bool(toggle),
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
    self._set_drag_cursor(True)


def _set_drag_cursor(self, dragging):
    cursor = Qt.CursorShape.ClosedHandCursor if dragging else None
    self.header.setDown(False)
    for target in (self, self.header, getattr(self, "expanded_bar", None)):
        if target is None:
            continue
        if cursor is None:
            target.unsetCursor()
        else:
            target.setCursor(cursor)


def _move_position_gesture(self, point):
    gesture = self._position_gesture
    if gesture is None:
        return
    gesture["current"] = point
    distance = (point - gesture["press"]).manhattanLength()
    if not gesture["armed"] and distance >= DRAG_START_PX:
        # 位移超过 8px 即进入沿边调位，不与单击展开/锁定冲突。
        gesture["armed"] = True
        gesture["anchor"] = gesture["press"]
        gesture["click_cancelled"] = True
        self._position_hold.stop()
        self._set_drag_cursor(True)
    elif distance >= QApplication.startDragDistance():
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
                             self.expanded, bool(self.reminder), self.minimal(), self._content_height,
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
    elif not long_press and not gesture["click_cancelled"] and gesture.get("toggle", True):
        self.toggle()


def _cancel_position_gesture(self, reposition=True):
    if self._position_gesture is None:
        return
    self._position_gesture = None
    self._position_hold.stop()
    self._set_drag_cursor(False)
    self._last_tick = time.monotonic()
    if reposition:
        self.place()


# ---- 悬停预览 / 锁定 / 外部点击收回 ----

def _schedule_hover_timer(self):
    machine = getattr(self, "_hover_machine", None)
    timer = getattr(self, "_hover_timer", None)
    if machine is None or timer is None:
        return
    delay = machine.next_delay_ms(time.monotonic())
    if delay is None:
        timer.stop()
    else:
        timer.start(delay)


def _hover_tick(self):
    machine = getattr(self, "_hover_machine", None)
    if machine is None:
        return
    now = time.monotonic()
    if machine.state == hover_state.COLLAPSED and not self.pointer_inside():
        machine.hover_leave(now)
    prev = machine.state
    new = machine.tick(now)
    if new != prev:
        _apply_hover_state(self, prev, new)
    _schedule_hover_timer(self)


def _apply_hover_state(self, prev, new):
    if new == hover_state.HOVER_PREVIEW and prev == hover_state.COLLAPSED:
        self.set_expanded(True, pin=False, animate=True)
    elif new == hover_state.COLLAPSED and prev != hover_state.COLLAPSED:
        self.set_expanded(False, animate=True)
    else:
        _sync_header_mode(self)


def _install_app_filter(self):
    if getattr(self, "_app_filter_on", False):
        return
    app = QApplication.instance()
    if app is None:
        return
    app.installEventFilter(self)
    self._app_filter_on = True


def _remove_app_filter(self):
    if not getattr(self, "_app_filter_on", False):
        return
    app = QApplication.instance()
    if app is not None:
        app.removeEventFilter(self)
    self._app_filter_on = False


def _collapse_outside(self):
    machine = getattr(self, "_hover_machine", None)
    if machine is None or self.reminder:
        return
    if machine.click(outside=True):
        self.set_expanded(False, animate=True)


def _pin_from_click(self):
    machine = getattr(self, "_hover_machine", None)
    if machine is None or self.reminder:
        return
    if machine.click():
        _sync_header_mode(self)


def _on_collapse_button(self):
    machine = getattr(self, "_hover_machine", None)
    if machine is not None and self.reminder:
        return
    if machine is not None:
        machine.click(collapse_button=True)
    if self.expanded:
        self.set_expanded(False, animate=True)


def enterEvent(self, event):
    machine = getattr(self, "_hover_machine", None)
    if machine is not None and not self.reminder:
        machine.hover_enter(time.monotonic())
        _schedule_hover_timer(self)
    QWidget.enterEvent(self, event)


def leaveEvent(self, event):
    machine = getattr(self, "_hover_machine", None)
    if machine is not None and not self.reminder:
        machine.hover_leave(time.monotonic())
        _schedule_hover_timer(self)
    QWidget.leaveEvent(self, event)


def eventFilter(self, watched, event):
    kind = event.type()
    machine = getattr(self, "_hover_machine", None)
    if self.reminder is not None and kind == QEvent.Type.Wheel:
        self._reminder_scroll_changed()
    if (self.reminder is not None and self._reminder_view is not None
            and self.tabs.isAncestorOf(watched)
            and kind in (QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress, QEvent.Type.Wheel)):
        self._reminder_view["expanded"] = True
        self._reminder_view["scroll_changed"] = True
    if kind == QEvent.Type.MouseButtonPress and machine is not None and not self.reminder:
        inside = watched is self or (isinstance(watched, QWidget) and self.isAncestorOf(watched))
        if not inside:
            _collapse_outside(self)  # 点击岛外：pinned 收回
            return QWidget.eventFilter(self, watched, event)
        if machine.in_preview and watched is not self and watched is not self.header:
            _pin_from_click(self)  # 预览态点击内部控件 → 固定展开
    if kind in (QEvent.Type.Hide, QEvent.Type.WindowDeactivate, QEvent.Type.UngrabMouse):
        self._cancel_position_gesture()
    expanded_bar = getattr(self, "expanded_bar", None)
    if watched is self.header or watched is self or (expanded_bar is not None and watched is expanded_bar):
        is_bar = expanded_bar is not None and watched is expanded_bar
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            if event.button() == Qt.MouseButton.LeftButton and (is_bar or watched is self.header or not self.expanded):
                self._begin_position_gesture(event.globalPosition().toPoint(), toggle=not is_bar)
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
    machine = getattr(self, "_hover_machine", None)
    if machine is None or self.reminder:
        return
    if not hovered and not self.isActiveWindow():
        machine.hover_leave(now)
    prev = machine.state
    new = machine.tick(now)
    if new != prev:
        _apply_hover_state(self, prev, new)
    _schedule_hover_timer(self)


def _update_mask(self):
    """真透明抗锯齿圆角自绘：不再设置锯齿裁切 mask。"""
    self.clearMask()


def resizeEvent(self, event):
    self._update_mask()
    QWidget.resizeEvent(self, event)


def hideEvent(self, event):
    self._cancel_position_gesture()
    _remove_app_filter(self)
    timer = getattr(self, "_hover_timer", None)
    if timer is not None:
        timer.stop()
    self.fade.stop()
    self.setWindowOpacity(1.0)
    self.owner.sync_bluetooth()
    QWidget.hideEvent(self, event)


def set_ambient_color(self, color):
    """设置专辑封面主色氛围微光；None 表示不绘制。"""
    self._ambient_color = QColor(color) if color is not None else None
    self.update()


def _base_fill_color(theme, minimal):
    """返回底板填充色；展开态必须使用 surface，不把 muted 当背景。"""
    return theme.muted if minimal else theme.surface


def paintEvent(self, event):
    painter = QPainter(self)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
    radius = min(round((24 if self.expanded else 22) * (self._scale or 1)),
                 rect.width() / 2, rect.height() / 2)
    minimal = self.minimal()
    base = QColor(_base_fill_color(self.theme, minimal))
    if not minimal:
        base.setAlpha(max(0, min(255, int(getattr(self.theme, "surface_alpha", 240)))))
    # 柔和外缘阴影边
    for spread, alpha in ((2.4, 22), (1.2, 44)):
        pen = QPen(QColor(0, 0, 0, alpha), spread)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect.adjusted(spread / 2, spread / 2, -spread / 2, -spread / 2),
                                radius, radius)
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(base)
    painter.drawPath(path)
    ambient = getattr(self, "_ambient_color", None)
    if ambient is not None and ambient.isValid() and not minimal:
        painter.save()
        painter.setClipPath(path)
        glow = QRadialGradient(rect.center().x(), rect.top(),
                               max(rect.width(), rect.height()) * 0.85)
        center = QColor(ambient)
        center.setAlpha(60)
        edge = QColor(ambient)
        edge.setAlpha(0)
        glow.setColorAt(0.0, center)
        glow.setColorAt(1.0, edge)
        painter.fillRect(rect, glow)
        painter.restore()
    highlight = QColor(getattr(self.theme, "highlight", "#ffffff"))
    highlight.setAlpha(40 if minimal else 78)
    painter.setPen(QPen(highlight, 1.0))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
    border = QColor(self.theme.border)
    border.setAlpha(150)
    painter.setPen(QPen(border, 1.0))
    painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
