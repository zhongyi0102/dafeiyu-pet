"""桌宠内置信息岛。借鉴岛仔交互边界，未复制其代码或素材。

只负责显示与用户操作；原提醒队列/冷却/静默/记账仍由 PetApp 管理。
"""
import datetime
import re
import time

from PySide6.QtCore import (Qt, QRect, QPoint, QVariantAnimation, QCoreApplication,
                            QEasingCurve, QEvent)
from PySide6.QtGui import (QFont)
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QPushButton,
                               QLabel, QFrame,
                               QApplication, QLayout)

from petcore.consts import (CHAT_FONT_FAMILY, REMIND_TITLES, REMIND_BUBBLE_HOLD,
                            TEST_MODE)
from petcore.island.theme import THEMES, theme_key, theme_stylesheet
from petcore.island import gesture_paint, panels, notify, resize_grip


ISLAND_KINDS = frozenset(("todo", "water", "stand", "eyes"))
from petcore.island.todo_table import (  # noqa: F401
    TODO_DISPLAY_ROLE, todo_display_fields, IslandTodoDelegate,
    IslandTodoTable, snooze_stamp,
)


def _screen_area(screen):
    """该屏幕的可用工作区（逻辑坐标）。屏幕为 None 时返回主屏，仍无则空矩形。"""
    screen = screen or QApplication.primaryScreen()
    return screen.availableGeometry() if screen else QRect()


class IslandWindow(QWidget):
    def __init__(self, owner):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.owner = owner
        self.theme = THEMES[theme_key(owner.state.data.get("theme"))]
        self._init_window()
        self._init_state()
        self._build_ui()
        self.resize_grip = resize_grip.mount(self)
        self.resize(280, 44)
        self.place()

    def _init_window(self):
        """窗口级外观：标题、透明与置顶属性、字体、主题样式表。"""
        self.setWindowTitle("大肥鱼灵动岛")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFont(QFont(CHAT_FONT_FAMILY, 10))
        self.setStyleSheet(theme_stylesheet(self.theme, CHAT_FONT_FAMILY))

    def _init_state(self):
        """运行期状态字段；全部在 _build_ui 之前就位，供控件回调读取。"""
        self.expanded = False
        self.avoiding = False
        self.remind_text = ""  # 与原队列的“实际显示结束”接口兼容
        self.reminder = None
        self._reminder_view = None
        self._reminder_scroll_programmatic = False
        self._page_scroll = {}
        self._scroll_page = None
        self._scroll_restoring = False
        self._response_failed = False
        self._remaining = 0.0
        self._last_tick = time.monotonic()
        self._screen = None
        self._scale = None
        self._header_summary = "大肥鱼 · 提醒与日常"
        self._capsule_controls = []
        self._capsule_playing = False
        self._music_source = "cover"
        self._music_source_user_locked = False
        self._folia_was_active = False
        self._open_position = None
        self._position_gesture = None
        gesture_paint.init_hover(self)

    def _build_ui(self):
        """构建整棵控件树：头部 + 待办/健康/天气/蓝牙四页 + 滚动区 + 淡入动画。

        只建控件与连接，不做定位与尺寸计算 —— 那是 place() 的职责。
        """
        root = QVBoxLayout(self)
        root.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        root.setContentsMargins(16, 0, 16, 0)
        root.setSpacing(8)
        self._build_header(root)
        self._build_body(root)
        self._build_scroll(root)
        self._build_fade()
        self._capture_scale_baseline(root)

    def _build_header(self, root): return panels._build_header(self, root)

    def _build_body(self, root): return panels._build_body(self, root)

    def _build_alert(self, content): return panels._build_alert(self, content)

    def _on_music_playback_changed(self, title): return panels._on_music_playback_changed(self, title)

    def _build_scroll(self, root): return panels._build_scroll(self, root)

    def _build_fade(self):
        """展开/收起的淡入动画。"""
        self.fade = QVariantAnimation(self)
        self.fade.setDuration(150)
        self.fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.fade.valueChanged.connect(self._animate_open)

    def _capture_scale_baseline(self, root):
        """从 100% 样式/布局取缩放基准，反复缩放或切主题不累计误差。"""
        self._base_qss = self.styleSheet()
        self._base_styles = [(widget, widget.styleSheet()) for widget in self.findChildren(QWidget)
                             if "px" in widget.styleSheet()]
        self._base_layouts = []
        for layout in self.findChildren(QLayout):
            if layout is root:
                continue
            margins = layout.contentsMargins()
            self._base_layouts.append((layout, (margins.left(), margins.top(), margins.right(), margins.bottom()),
                                       layout.spacing()))

    @staticmethod
    def button(text, callback, layout):
        button = QPushButton(text)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setAccessibleName(text)
        button.clicked.connect(lambda _checked=False: callback())
        layout.addWidget(button)
        return button

    @staticmethod
    def hint(text, layout):
        label = QLabel(text)
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setProperty("islandTone", "muted")
        layout.addWidget(label)
        return label

    @staticmethod
    def divider(layout):
        line = QFrame()
        line.setObjectName("IslandDivider")
        layout.addWidget(line)
        return line

    def page(self, title):
        page = QWidget()
        page.setMinimumWidth(0)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 8, 0, 8)
        layout.setSpacing(8)
        self.tabs.addTab(page, title)
        return page, layout

    def place(self, animate=False):
        return gesture_paint.place(self, animate)

    def _place(self, animate=False):
        return gesture_paint._place(self, animate)

    def _sync_header_mode(self):
        return gesture_paint._sync_header_mode(self)

    def _apply_geometry(self, x, y, width, height, animate):
        return gesture_paint._apply_geometry(self, x, y, width, height, animate)

    def _finish_geometry_anim(self, target):
        return gesture_paint._finish_geometry_anim(self, target)

    def enterEvent(self, event):
        return gesture_paint.enterEvent(self, event)

    def leaveEvent(self, event):
        return gesture_paint.leaveEvent(self, event)

    def set_ambient_color(self, color):
        return gesture_paint.set_ambient_color(self, color)

    def _on_collapse_button(self):
        return gesture_paint._on_collapse_button(self)

    def _wake_pet(self): return panels._wake_pet(self)

    def _refresh_overview(self): return panels._refresh_overview(self)

    def select_segment(self, page=None):
        from petcore.island.seg_bar import resolve_segment, segment_index
        key = resolve_segment(page)
        resize_grip.remember_last_segment(self, key)
        index = segment_index(key)
        if self.tabs.currentIndex() != index:
            self.tabs.setCurrentIndex(index)
        elif hasattr(self, "seg_bar"):
            self.seg_bar.set_current(key)
        return key

    def _todo_panel_width(self):
        return gesture_paint._todo_panel_width(self)

    def _begin_position_gesture(self, point):
        return gesture_paint._begin_position_gesture(self, point)

    def _on_pin_button(self):
        return gesture_paint._on_pin_button(self)

    def changeEvent(self, event):
        return gesture_paint.changeEvent(self, event)

    def _move_position_gesture(self, point):
        return gesture_paint._move_position_gesture(self, point)

    def _finish_position_gesture(self, point):
        return gesture_paint._finish_position_gesture(self, point)

    def _cancel_position_gesture(self, reposition=True):
        return gesture_paint._cancel_position_gesture(self, reposition)

    def eventFilter(self, watched, event):
        return gesture_paint.eventFilter(self, watched, event)

    def minimal(self):
        return gesture_paint.minimal(self)

    def set_avoiding(self, avoiding):
        return gesture_paint.set_avoiding(self, avoiding)

    def pointer_inside(self):
        return gesture_paint.pointer_inside(self)

    def _apply_scale(self, scale):
        if self._scale == scale:
            return
        self._scale = scale
        self._apply_style_scale(scale)
        for layout, margins, spacing in self._base_layouts:
            layout.setContentsMargins(*(round(value * scale) for value in margins))
            if spacing >= 0:
                layout.setSpacing(round(spacing * scale))
        self.layout().setSpacing(round(8 * scale))

    def _fit_alert_text(self, width, height):
        """正文独立滚动，标题与操作不随长正文滑走；短正文不留大空白。"""
        scale = self._scale or 1
        margins = self.layout().contentsMargins()
        alert_layout = self.alert.layout()
        alert_margins = alert_layout.contentsMargins()
        available_w = max(1, width - margins.left() - margins.right()
                          - alert_margins.left() - alert_margins.right()
                          - self.scroll.verticalScrollBar().sizeHint().width() - 2)
        bar_width = self.alert_scroll.verticalScrollBar().sizeHint().width()
        text_width = max(1, available_w - bar_width)
        text_height = max(self.alert_text.fontMetrics().height(),
                          self.alert_text.heightForWidth(text_width))
        # 为标题、两按钮及岛标题保留真实字号/样式所需空间。
        reserved = (self.header.height() + margins.top() + margins.bottom()
                    + self.layout().spacing() + self.alert_title.sizeHint().height()
                    + max(self.know.sizeHint().height(), self.later.sizeHint().height())
                    + alert_margins.top() + alert_margins.bottom()
                    + 2 * alert_layout.spacing())
        body_height = max(1, min(round(240 * scale), height - reserved))
        self.alert_scroll.setFixedHeight(min(text_height, body_height))
        self.alert_text.setFixedSize(text_width, text_height)

    def _apply_style_scale(self, scale):
        def scaled_qss(style):
            return re.sub(r"(\d+(?:\.\d+)?)px", lambda match: "%dpx" % max(1, round(float(match[1]) * scale)), style)
        self.setStyleSheet(scaled_qss(self._base_qss))
        for widget, style in self._base_styles:
            widget.setStyleSheet(scaled_qss(style))
        for primary, _secondary in self.health_labels.values():
            primary.setText(re.sub(r"font-size: \d+px", "font-size: %dpx" % round(12 * scale), primary.text()))
        self.weather_temperature.setText(re.sub(
            r"font-size: \d+px", "font-size: %dpx" % round(18 * scale), self.weather_temperature.text()))

    def apply_theme(self):
        # 只重绘，不place/refresh、不清列表、不送达提醒或重播声音。
        position = self._scroll_position()
        self.theme = THEMES[theme_key(self.owner.state.data.get("theme"))]
        self.todos.set_theme(self.theme)
        if hasattr(self, "health_cards"):
            self.health_cards.set_theme(self.theme)
        if hasattr(self, "folia_card"):
            self.folia_card.apply_theme(self.theme)
        self._base_qss = theme_stylesheet(self.theme, CHAT_FONT_FAMILY)
        self._apply_style_scale(self._scale or 1)
        self.todos.update()
        self._restore_scroll(position)
        self.update()

    def set_weather_warning(self, warning):
        label = self.weather_status
        label.setProperty("islandTone", "accent" if warning else "muted")
        label.style().unpolish(label)
        label.style().polish(label)
        label.update()

    def fit_data_page(self, page):
        """只更新当前可见页的几何；不展开、抢焦点或刷新业务。"""
        if (self.isVisible() and self.expanded and self.tabs.currentWidget() is page
                and self._position_gesture is None):
            position = self._scroll_position()
            self.place()
            self._restore_scroll(position)

    def show_bluetooth(self, service_state):
        snapshot = service_state.get("snapshot")
        pending = bool(service_state.get("pending"))
        message = str(service_state.get("message") or "")
        devices = snapshot["devices"] if snapshot else []
        for row, name, connection, battery in self.bluetooth_rows:
            row.hide()
        for values, device in zip(self.bluetooth_rows, devices):
            row, name, connection, battery = values
            name.setText(device["name"])
            connection.setText("上次读取时已连接" if pending or message else "已连接")
            percent = device["battery"]
            battery.setText("电量未知" if percent is None else "%d%%" % percent)
            battery.setProperty("islandUnknown", percent is None)
            battery.setProperty("islandLowBattery", percent is not None and percent <= 20)
            battery.style().unpolish(battery)
            battery.style().polish(battery)
            row.setAccessibleName(device["name"] + " · " + connection.text() + " · " + battery.text())
            row.show()
        self.bluetooth_count.setText("%s %d 台" % (
            "上次已连接" if snapshot and (pending or message) else "已连接", len(devices)))
        self.bluetooth_empty.setVisible(not devices)
        self.bluetooth_empty.setText("正在读取已连接设备…" if pending and not snapshot else
                                     "尚未确认已连接设备，部分状态未取得。" if snapshot and (snapshot["partial"] or snapshot["unknown_count"]) else
                                     "暂未发现已连接的蓝牙设备。" if snapshot else
                                     "尚未取得蓝牙状态，请刷新。")
        status = []
        if snapshot:
            stamp = datetime.datetime.fromtimestamp(snapshot["fetched_at"]).strftime("%m-%d %H:%M:%S")
            status.append("上次读取 " + stamp + " · 系统电量，非实时")
            if snapshot["partial"] or snapshot["unknown_count"]:
                status.append("部分设备状态未读取到，可刷新或查看系统设置。")
        if message:
            status.append(message + ("，保留上次结果。" if snapshot and not pending else ""))
        self.bluetooth_status.setText("\n".join(status))
        self.bluetooth_button.setEnabled(not pending)
        self.bluetooth_button.setText("读取中…" if pending else "刷新")
        self.fit_data_page(self.bluetooth_page)
        self._maybe_alert_low_battery(devices)

    def _pet_gentle_alert(self, text): return notify.pet_gentle_alert(self, text)

    def _maybe_alert_low_battery(self, devices): return notify.maybe_alert_low_battery(self, devices)

    def health_display_snapshot(self):
        return (self.health_reason.text(),
                tuple(label.text() for pair in self.health_labels.values() for label in pair),
                tuple(label.text() for label in self.health_intervals.values()))

    def _fit_todo_preview(self, width=None):
        if self.todos.isHidden():
            return
        self.todo_delegate.scale = self._scale or 1
        self.todos.fit(width)

    def set_header_summary(self, text):
        self._header_summary = text
        side = not self.expanded and self.owner.state.data["display"]["dock"] != "top"
        self.header.setText("大\n肥\n鱼" if side else text)
        if side:
            self.header.setToolTip(text + "\n短按展开/收起 · 长按半秒后沿边拖动")
        self._refresh_overview()

    def _sync_capsule_controls_visibility(self):
        if not hasattr(self, "capsule_controls"):
            return
        is_minimal = bool(self.avoiding and not self.expanded and not self.reminder)
        side = not self.expanded and self.owner.state.data["display"]["dock"] != "top"
        visible = (
            not is_minimal and not self.expanded and not self.reminder
            and not side and bool(self._capsule_controls)
        )
        self.capsule_controls.setVisible(visible)

    def set_capsule_controls(self, controls, playing=False):
        self._capsule_controls = list(controls or ())
        self._capsule_playing = bool(playing)
        if hasattr(self, "capsule_pause_btn"):
            self.capsule_pause_btn.setText("⏸" if self._capsule_playing else "▶")
            self.capsule_pause_btn.setToolTip("暂停播放" if self._capsule_playing else "继续播放")
        self._sync_capsule_controls_visibility()

    def set_music_source(self, source, *, user_action=False):
        key = "folia" if source == "folia" else "cover"
        self._music_source = key
        if user_action:
            self._music_source_user_locked = True
        if hasattr(self, "music_stack"):
            self.music_stack.setCurrentIndex(0 if key == "folia" else 1)
        if hasattr(self, "music_src_folia_btn"):
            self.music_src_folia_btn.setChecked(key == "folia")
        if hasattr(self, "music_src_cover_btn"):
            self.music_src_cover_btn.setChecked(key == "cover")

    def update_folia_media(self, snap):
        if hasattr(self, "folia_card"):
            self.folia_card.update_snapshot(snap)
        active = bool(
            snap and getattr(snap, "active", False)
            and str(getattr(snap, "title", "") or "").strip()
        )
        if not self._music_source_user_locked:
            self.set_music_source("folia" if active else "cover", user_action=False)
        self._folia_was_active = active
        self._refresh_overview()

    def _animate_open(self, value):
        self.setWindowOpacity(float(value))
        if getattr(self, "_geo_anim", None) is not None:
            return  # 几何尺寸过渡由 QPropertyAnimation 接管，避免双动画抢 move
        if self._open_position is None or self._screen is None:
            return
        # 只移动窗口，不逐帧缩放控件；动画范围始终在本屏内。
        shift = round(12 * self._scale * (1 - float(value)))
        dock = self.owner.state.data["display"]["dock"]
        delta = QPoint(shift if dock == "left" else -shift if dock == "right" else 0,
                       shift if dock == "top" else 0)
        candidate = self._open_position + delta
        area = _screen_area(self._screen)
        self.move(max(area.left(), min(area.right() - self.width() + 1, candidate.x())),
                  max(area.top(), min(area.bottom() - self.height() + 1, candidate.y())))

    def set_expanded(self, expanded, *, pin=None, animate=True):
        if self._position_gesture is not None:
            return  # 按住标题时暂停自动展开/收起，不改变抓取点。
        if self.reminder and not expanded:
            return  # 有未处理提醒时不把内容藏进胶囊却仍占用显示锁。
        opening = bool(expanded) and not self.expanded
        self.expanded = bool(expanded)
        machine = getattr(self, "_hover_machine", None)
        if machine is not None and not self.reminder:
            if expanded:
                if pin is True:
                    machine.pin()
                elif opening:
                    machine.open()
            else:
                machine.collapse()
        self.fade.stop()
        # 清除旧固定尺寸约束，几何由当前停靠/缩放统一计算。
        self.setMinimumSize(0, 0)
        self.setMaximumSize(16777215, 16777215)
        self.scroll.setVisible(self.expanded)
        if opening and not self.reminder:
            resize_grip.restore_last_segment(self)
        self.place(animate=animate)
        if expanded:
            if not self.reminder:
                self.raise_()
                self.activateWindow()
            if opening:
                self._restore_scroll((0, 0) if self.reminder else
                                     self._page_scroll.get(self.tabs.currentWidget(), (0, 0)))
            self.owner.refresh()
            if opening and not TEST_MODE and self.owner.animations_on():
                self.fade.setStartValue(0.0)
                self.fade.setEndValue(1.0)
                self.fade.start()
            else:
                self.setWindowOpacity(1.0)
        else:
            self.setWindowOpacity(1.0)
        self.header.setAccessibleDescription("已展开" if expanded else "已收起")
        self.owner.sync_bluetooth()
        self.update()

    def _on_tab_changed(self, _index):
        if self.reminder is not None and self._reminder_view is not None:
            self._reminder_view["expanded"] = True
            self._reminder_view["scroll_changed"] = True
        self._scroll_page = self.tabs.currentWidget()
        if self.reminder is None:
            resize_grip.remember_last_segment(self, self.tabs.currentIndex())
        restoring = self._scroll_restoring
        self._scroll_restoring = True
        try:
            self.owner.refresh()
            self.place(animate=True)
            self._restore_scroll((0, 0) if self.reminder else self._page_scroll.get(self._scroll_page, (0, 0)))
        finally:
            self._scroll_restoring = restoring
        self._refresh_overview()
        self.owner.sync_bluetooth(entering=True)

    def _scroll_position(self):
        return (self.scroll.horizontalScrollBar().value(), self.scroll.verticalScrollBar().value())

    def _restore_scroll(self, position):
        # 同步当前几何后回填，避免插入/移除提醒卡把原页面拉到顶部。
        restoring = self._scroll_restoring
        self._scroll_restoring = True
        try:
            self.layout().activate()
            self.body.layout().activate()
            if self.reminder:
                self.alert.layout().activate()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
            self.scroll.horizontalScrollBar().setValue(position[0])
            self.scroll.verticalScrollBar().setValue(position[1])
        finally:
            self._scroll_restoring = restoring

    def _remember_page_scroll(self, *_args):
        if (not self._scroll_restoring and not self._reminder_scroll_programmatic and
                not self.reminder and self.expanded and self._scroll_page is self.tabs.currentWidget()):
            self._page_scroll[self._scroll_page] = self._scroll_position()

    def _reminder_scroll_changed(self, *_args):
        if self._reminder_view is not None and not self._reminder_scroll_programmatic:
            self._reminder_view["scroll_changed"] = True
            self._reminder_view.setdefault("scrolled_pages", set()).add(self.tabs.currentWidget())

    def _reminder_controls_visible(self):
        """送达和倒计时以提醒内容/按钮进入视口为准，不只检查岛窗口。"""
        if not self.isVisible() or not self.expanded or not self.alert.isVisible():
            return False
        viewport = self.scroll.viewport()
        area = viewport.rect()
        for control in (self.alert_title, self.alert_scroll, self.know, self.later):
            rect = control.rect().translated(control.mapTo(viewport, QPoint(0, 0)))
            if rect.isEmpty() or not area.contains(rect):
                return False
        # 标签不再裁正文：全文装入独立滚动区，滚动可达不等于要求用户读到底。
        if self.alert_text.height() < self.alert_text.heightForWidth(self.alert_text.width()):
            return False
        if self.alert_scroll.viewport().height() < self.alert_text.fontMetrics().height():
            return False
        if self.alert_scroll.viewport().width() < self.alert_text.width():
            return False
        return True

    def toggle(self):
        if not self.expanded and hasattr(self.owner, "handle_header_click"):
            if self.owner.handle_header_click():
                return
        machine = getattr(self, "_hover_machine", None)
        if machine is not None and not self.reminder:
            if machine.toggle():
                self.set_expanded(machine.expanded, pin=machine.pinned)
            return
        self.set_expanded(not self.expanded)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            if self._position_gesture is not None:
                self._cancel_position_gesture()
                event.accept()
                return
            if self.reminder:
                self.owner.respond("snooze")
            else:
                machine = getattr(self, "_hover_machine", None)
                if machine is not None:
                    machine.escape()
                self.set_expanded(False)
            event.accept()
            return
        super().keyPressEvent(event)

    def show_reminder(self, ctx):
        if (TEST_MODE or not self.isVisible() or self.reminder or self.minimal()
                or self._position_gesture is not None or self.owner._editing):
            return False
        was_expanded = self.expanded
        position = self._scroll_position()
        if not was_expanded:
            # 仅自动从收起展开时导航；不会覆盖用户已打开的页面。
            self.tabs.setCurrentWidget(self.health_page if ctx["kind"] in ("water", "stand", "eyes") else self.todo_page)
        self._reminder_view = {"expanded": was_expanded, "focus": QApplication.focusWidget(),
                               "scroll": position, "page": self.tabs.currentWidget(),
                               "scroll_changed": False, "scrolled_pages": set()}
        self.reminder = dict(ctx)
        if getattr(self, "_hover_machine", None) is not None:
            self._hover_machine.set_reminder(True)
        self._response_failed = False
        self.remind_text = str(ctx["text"])
        self._remaining = float(REMIND_BUBBLE_HOLD)
        self._last_tick = time.monotonic()
        self.alert_title.setText(REMIND_TITLES.get(ctx["kind"], "提醒"))
        event_reminder = bool(ctx.get("todo_delivery"))
        self.know.setText("关闭测试" if ctx.get("test") else "确认完成"
                          if ctx["kind"] == "todo" and not event_reminder else "知道了")
        self.know.setAccessibleName(self.know.text())
        self.know.setToolTip("仅关闭预览，不记确认次数。" if ctx.get("test") else (
            "只确认本次提醒，不完成事件，也不停止后续提醒。" if event_reminder else
            "将本次待办记为完成；保留原重复规则。" if ctx["kind"] == "todo"
            else "确认收到本次提醒，不记录饮水毫升。"))
        if ctx.get("test"):
            self.alert_title.setText("测试 · " + self.alert_title.text())
        self.owner._refresh_health_status()
        self.alert_text.setText(self.remind_text)
        self.alert_text.setToolTip(self.remind_text)
        self.alert_scroll.verticalScrollBar().setValue(0)
        self.alert.show()
        self.set_expanded(True)
        self._reminder_scroll_programmatic = True
        try:
            self._restore_scroll((0, 0))  # 提醒位于内容顶部；不切换用户已打开的页面。
        finally:
            self._reminder_scroll_programmatic = False
        delivered = self._reminder_controls_visible() and bool(self.remind_text)
        if not delivered:
            self.clear_reminder()
        elif not TEST_MODE and ctx.get("sound", True):
            self.owner.play_reminder_sound(ctx["kind"])
        return delivered

    def clear_reminder(self, refresh=True):
        had_reminder = self.reminder is not None
        position = self._scroll_position()
        view = self._reminder_view or {}
        if (view.get("expanded") and not view.get("scroll_changed")
                and view.get("page") is self.tabs.currentWidget()):
            position = view.get("scroll", position)
        elif view and self.tabs.currentWidget() not in view.get("scrolled_pages", set()):
            position = self._page_scroll.get(self.tabs.currentWidget(), position)
        self.reminder = None
        self._reminder_view = None
        self._response_failed = False
        self.remind_text = ""
        if getattr(self, "_hover_machine", None) is not None:
            self._hover_machine.set_reminder(False)
        self.alert.hide()
        if self.expanded:
            self.place()
            self._restore_scroll(position)
            self._page_scroll[self.tabs.currentWidget()] = self._scroll_position()
        if had_reminder and refresh and self.isVisible():
            self.owner.refresh()

    def pulse(self):
        return gesture_paint.pulse(self)

    def _update_mask(self):
        return gesture_paint._update_mask(self)

    def resizeEvent(self, event):
        return gesture_paint.resizeEvent(self, event)

    def hideEvent(self, event):
        return gesture_paint.hideEvent(self, event)

    def paintEvent(self, event):
        return gesture_paint.paintEvent(self, event)


from petcore.island.controller import (  # noqa: F401
    IslandSignals, IslandController,
)
