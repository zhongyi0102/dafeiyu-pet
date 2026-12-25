# -*- coding: utf-8 -*-
"""gesture_paint.py — 灵动岛定位、跟手拖动/三边吸附、失焦收回、几何动画与圆角自绘。"""
import time
from PySide6.QtCore import (Qt, QRectF, QRect, QEvent, QPropertyAnimation, QEasingCurve)
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QRadialGradient, QCursor
from PySide6.QtWidgets import QApplication, QWidget
from petcore.consts import TEST_MODE
from petcore.island import hover_state, dock_menu, resize_grip
from petcore.island.layout import placement, snap_edge_for_point
from petcore.island.seg_bar import SEGMENT_KEYS

DRAG_START_PX = 6
EXPANDED_HEADER_HEIGHT = 44
GEO_ANIM_MS = 150


def init_hover(self):
    """初始化交互状态机（无悬停自动展开）、几何动画槽、悬停提亮与菜单守卫字段。"""
    self._hover_machine = hover_state.HoverStateMachine()
    self._geo_anim = None
    self._ambient_color = None
    self._app_filter_on = False
    self._hovered = False
    self._menu_open = False
    self._pending_snap_anim = False
    self.setCursor(Qt.CursorShape.PointingHandCursor)


def _screen_area(screen):
    screen = screen or QApplication.primaryScreen()
    return screen.availableGeometry() if screen else QApplication.primaryScreen().availableGeometry()


def place(self, animate=False):
    if getattr(self, "_pending_snap_anim", False):
        self._pending_snap_anim = False
        animate = True
    anim = getattr(self, "_geo_anim", None)
    if anim is not None:
        if not animate:
            return  # 动画期间锁住目标布局，防止逐帧 reflow 抖动或反复重入 place()
        anim.stop()
        anim.deleteLater()
        self._geo_anim = None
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
    self.header.setToolTip((self._header_summary + "\n" if side else "") + "短按展开/收起 · 拖动可停靠到顶/左/右")
    x, y, width, height = placement((area.x(), area.y(), area.width(), area.height()), options,
                                    self.expanded, bool(self.reminder), minimal, content_height,
                                    content_width=content_width)
    self._apply_geometry(x, y, width, height, animate)
    if self.reminder:
        self._fit_alert_text(width, height)
    self._open_position = self.pos()
    self._update_mask()
    resize_grip.sync(self)
    self.setAccessibleDescription("应用避让中，点击细线展开" if minimal else
                                  "已展开" if self.expanded else "已收起")
    self.setToolTip("应用避让中 · 短按展开 · 拖动停靠到边缘" if minimal else "")
    self.update()


def _apply_geometry(self, x, y, width, height, animate):
    """几何过渡：150ms OutCubic 平滑过渡，结束后再锁定固定尺寸。"""
    target = QRect(x, y, width, height)
    anim = getattr(self, "_geo_anim", None)
    if anim is not None:
        anim.stop()
        anim.deleteLater()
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
        anim.finished.connect(lambda t=target, a=anim: _finish_geometry_anim(self, t, a))
        self._geo_anim = anim
        anim.start()
        return
    self.setFixedSize(width, height)
    self.move(x, y)


def _finish_geometry_anim(self, target, anim=None):
    if anim is not None and anim is not getattr(self, "_geo_anim", None):
        return  # 已被新的几何动画替换
    self._geo_anim = None
    self.setFixedSize(target.width(), target.height())
    self.move(target.topLeft())
    self._open_position = self.pos()
    self.update()


def _sync_header_mode(self):
    """折叠态显示摘要顶栏；展开态显示唤醒徽章 + 4 分段胶囊 + 钉住/收起按钮。"""
    minimal = self.minimal()
    reminder = getattr(self, "reminder", None) is not None
    show_bar = bool(getattr(self, "expanded", False)) and not reminder and not minimal
    show_bar = show_bar and hasattr(self, "expanded_bar")
    if hasattr(self, "expanded_bar"):
        self.expanded_bar.setVisible(show_bar)
    self.header.setVisible(not minimal and not show_bar)
    self.header.setCursor(Qt.CursorShape.PointingHandCursor)
    if hasattr(self, "header_row"):
        self.header_row.setVisible(not minimal)
    if hasattr(self, "seg_bar"):
        index = self.tabs.currentIndex()
        key = SEGMENT_KEYS[index] if 0 <= index < len(SEGMENT_KEYS) else "overview"
        if self.seg_bar.current() != key:
            self.seg_bar.set_current(key)
    machine = getattr(self, "_hover_machine", None)
    pin_btn = getattr(self, "pin_btn", None)
    if pin_btn is not None and machine is not None:
        locked = machine.pinned
        pin_btn.setChecked(locked)
        pin_btn.setToolTip("已钉住 · 点击取消钉住" if locked else "钉住灵动岛")
        pin_btn.setAccessibleName("取消钉住灵动岛" if locked else "钉住灵动岛")
        pin_btn.setProperty("islandPinned", "true" if locked else "false")
        pin_btn.style().unpolish(pin_btn)
        pin_btn.style().polish(pin_btn)
    if hasattr(self, "collapse_btn"):
        self.collapse_btn.setToolTip("收起灵动岛")
    if machine is not None and machine.state == hover_state.OPEN and not reminder:
        _install_app_filter(self)
    else:
        _remove_app_filter(self)


def _todo_panel_width(self):
    """4 分段统一 460 基准宽度，不再为待办单独加宽。"""
    return None


def _begin_position_gesture(self, point, toggle=True):
    if getattr(self.owner, "_editing", False) or not self.isVisible():
        return
    anim = getattr(self, "_geo_anim", None)
    if anim is not None:
        anim.stop()
        anim.deleteLater()
        self._geo_anim = None
    # 按下时先稳定到当前正式位置，拖动从真实几何起算；不再等待半秒长按。
    self.place()
    if self._screen is None:
        return
    self._position_gesture = {
        "press": point, "current": point, "armed": False, "click_cancelled": False,
        "toggle": bool(toggle), "grab": point - self.pos(),
        "area": _screen_area(self._screen),
        "options": dict(self.owner.state.data["display"]),
    }
    self.header.setDown(True)
    if not TEST_MODE:
        self.grabMouse()


def _set_drag_cursor(self, dragging):
    self.header.setDown(False)
    expanded_bar = getattr(self, "expanded_bar", None)
    for target in (self, self.header, expanded_bar):
        if target is None:
            continue
        if dragging:
            target.setCursor(Qt.CursorShape.ClosedHandCursor)
        elif target is expanded_bar:
            target.unsetCursor()
        else:
            target.setCursor(Qt.CursorShape.PointingHandCursor)


def _move_position_gesture(self, point):
    gesture = self._position_gesture
    if gesture is None:
        return
    gesture["current"] = point
    distance = (point - gesture["press"]).manhattanLength()
    if not gesture["armed"]:
        if distance >= DRAG_START_PX:
            gesture["armed"] = True  # 超过 6px 立即进入拖动，窗口视觉跟手
            gesture["click_cancelled"] = True
            _set_drag_cursor(self, True)
        else:
            if distance >= QApplication.startDragDistance():
                gesture["click_cancelled"] = True
            return
    target = point - gesture["grab"]
    area = gesture["area"]
    x = max(area.left(), min(area.right() - self.width() + 1, target.x()))
    y = max(area.top(), min(area.bottom() - self.height() + 1, target.y()))
    # 只移动现有窗口，不逐帧重排控件或写配置；松手才吸附并原子保存一次。
    self.move(x, y)
    self._open_position = self.pos()


def _finish_position_gesture(self, point):
    gesture = self._position_gesture
    if gesture is None:
        return
    if gesture["armed"]:
        _move_position_gesture(self, point)
        area = gesture["area"]
        snap = snap_edge_for_point((area.x(), area.y(), area.width(), area.height()),
                                   (point.x(), point.y()), gesture["options"])
        current = self.owner.state.data["display"]
        changed = snap["dock"] != current.get("dock") or snap["offset"] != current.get("offset")
        _cancel_position_gesture(self, reposition=False)
        if not changed:
            self.place(animate=True)
            return
        ok = dock_menu.apply_display_changes(self, {"dock": snap["dock"], "offset": snap["offset"]})
        if ok is False:
            self.header.setToolTip("位置保存失败，已恢复原位置；请重试。")
            self.setToolTip("位置保存失败，已恢复原位置；请重试。")
            signals = getattr(self.owner, "signals", None)
            if signals is not None:
                signals.display_changed.emit()
        return
    cancel = gesture["click_cancelled"]
    toggle = gesture.get("toggle", True)
    _cancel_position_gesture(self, reposition=False)
    if not cancel and toggle:
        self.toggle()


def _cancel_position_gesture(self, reposition=True):
    if self._position_gesture is None:
        return
    self._position_gesture = None
    if QWidget.mouseGrabber() is self:
        self.releaseMouse()
    _set_drag_cursor(self, False)
    self._last_tick = time.monotonic()
    if reposition:
        self.place()


# ---- 点击展开 / 钉住 / 失焦收回 ----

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
    if machine is None or self.reminder or getattr(self, "_menu_open", False):
        return
    if machine.click(outside=True):
        self.set_expanded(False, animate=True)


def _on_pin_button(self):
    """「📌」按钮：open <-> pinned。"""
    machine = getattr(self, "_hover_machine", None)
    if machine is None or self.reminder:
        return
    if machine.toggle_pin():
        _sync_header_mode(self)


def _on_collapse_button(self):
    machine = getattr(self, "_hover_machine", None)
    if machine is not None and self.reminder:
        return
    if machine is not None:
        machine.click(collapse_button=True)
    if self.expanded:
        self.set_expanded(False, animate=True)


def _on_window_deactivate(self):
    """点桌面/其他软件失焦：open 平滑收回；pinned、提醒、拖动、菜单期间保持。"""
    machine = getattr(self, "_hover_machine", None)
    if machine is None or self.reminder or getattr(self, "_menu_open", False):
        return
    if self._position_gesture is not None:
        _cancel_position_gesture(self)
        return
    if getattr(self.owner, "_editing", False):
        return
    if machine.deactivate():
        self.set_expanded(False, animate=True)


def changeEvent(self, event):
    if event.type() == QEvent.Type.WindowDeactivate:
        _on_window_deactivate(self)
    QWidget.changeEvent(self, event)


def enterEvent(self, event):
    # 悬停只做柔和提亮，绝不自动展开。
    self._hovered = True
    self.update()
    QWidget.enterEvent(self, event)


def leaveEvent(self, event):
    self._hovered = False
    self.update()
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
    expanded_bar = getattr(self, "expanded_bar", None)
    seg_bar = getattr(self, "seg_bar", None)
    is_bar = expanded_bar is not None and watched is expanded_bar
    is_grab = is_bar or (seg_bar is not None and watched is seg_bar)
    if kind == QEvent.Type.ContextMenu and (watched is self.header or watched is self or is_grab):
        dock_menu.show_dock_menu(self, event.globalPos())
        event.accept()
        return True
    if kind == QEvent.Type.WindowDeactivate and watched is self:
        _on_window_deactivate(self)  # 应用级过滤器先于窗口 changeEvent 兜底
        return QWidget.eventFilter(self, watched, event)
    if kind == QEvent.Type.MouseButtonPress and machine is not None and not self.reminder:
        if not isinstance(watched, QWidget):
            return QWidget.eventFilter(self, watched, event)
        inside = watched is self or self.isAncestorOf(watched)
        if not inside:
            _collapse_outside(self)  # 点击岛外：仅 open 收回
            return QWidget.eventFilter(self, watched, event)
    if kind in (QEvent.Type.Hide, QEvent.Type.UngrabMouse):
        _cancel_position_gesture(self)
    if watched is self.header or watched is self or is_grab:
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            if event.button() == Qt.MouseButton.LeftButton and (is_grab or watched is self.header or not self.expanded):
                _begin_position_gesture(self, event.globalPosition().toPoint(), toggle=not is_grab)
                event.accept()
                return True
        elif kind == QEvent.Type.MouseMove and self._position_gesture is not None:
            if event.buttons() & Qt.MouseButton.LeftButton:
                _move_position_gesture(self, event.globalPosition().toPoint())
            else:
                _cancel_position_gesture(self)
            event.accept()
            return True
        elif kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            if self._position_gesture is not None:
                _finish_position_gesture(self, event.globalPosition().toPoint())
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
        return  # 拖动时提醒计时暂停，松手重新起算，不清理失败提醒。
    hovered = self.pointer_inside()
    if (self.reminder and self._reminder_controls_visible() and not self._response_failed
            and not hovered and not self.isActiveWindow()):
        self._remaining -= elapsed
        if self._remaining <= 0:
            self.clear_reminder()


def _update_mask(self):
    """真透明抗锯齿圆角自绘：不再设置锯齿裁切 mask。"""
    self.clearMask()


def resizeEvent(self, event):
    self._update_mask()
    resize_grip.sync(self)
    QWidget.resizeEvent(self, event)


def hideEvent(self, event):
    self._cancel_position_gesture()
    _remove_app_filter(self)
    self._hovered = False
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
    if getattr(self, "_hovered", False) and not self.expanded and not minimal:
        # 折叠态悬停：柔和提亮 + 强调色描边，提示可点击（不自动展开）。
        painter.save()
        painter.setClipPath(path)
        wash = QColor(getattr(self.theme, "highlight", "#ffffff"))
        wash.setAlpha(18)
        painter.fillRect(rect, wash)
        painter.restore()
        rim = QColor(getattr(self.theme, "accent", self.theme.border))
        rim.setAlpha(170)
        painter.setPen(QPen(rim, 1.4))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect.adjusted(0.7, 0.7, -0.7, -0.7), radius, radius)
