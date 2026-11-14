"""桌宠内置信息岛。借鉴岛仔交互边界，未复制其代码或素材。

只负责显示与用户操作；原提醒队列/冷却/静默/记账仍由 PetApp 管理。
"""
import datetime
import re
import time

from PySide6.QtCore import (Qt, QTimer, QRectF, QPoint, QVariantAnimation,
                            QEasingCurve, Signal, QObject, QEvent)
from PySide6.QtGui import QColor, QPainter, QPainterPath, QRegion, QCursor, QFont
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
                               QLabel, QTabWidget, QListWidget, QFrame,
                               QSpinBox, QApplication, QListWidgetItem, QInputDialog,
                               QMessageBox, QLineEdit, QScrollArea, QLayout, QSizePolicy)

from petcore.consts import (CHAT_FONT_FAMILY, REMIND_TITLES, REMIND_BUBBLE_HOLD,
                            TEST_MODE, APP_DIR, log, mask_secrets)
from petcore.island_state import IslandState
from petcore.island_layout import placement, select_screen, screen_identity, offset_for_delta
from petcore.island_avoidance import WindowsAvoidance
from petcore.consts import TODO_MAX
from petcore.weather_service import summary as weather_summary, FRESH_SECONDS


SURFACE = "#151517"
CONTROL = "#242427"
BORDER = "#36363a"
TEXT = "#f3f2ef"
MUTED = "#b7b6b2"
ACCENT = "#e8bc85"
ISLAND_KINDS = frozenset(("todo", "water", "stand", "eyes"))
POSITION_HOLD_MS = 500


def snooze_stamp(deadline):
    """实际延后时间直接格式化；跨天时带日期，不让模型改写。"""
    at = datetime.datetime.fromtimestamp(deadline)
    return at.strftime("%H:%M" if at.date() == datetime.date.today() else "%m-%d %H:%M")


class IslandSignals(QObject):
    display_changed = Signal()


class IslandWindow(QWidget):
    def __init__(self, owner):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.owner = owner
        self.setWindowTitle("大肥鱼灵动岛")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFont(QFont(CHAT_FONT_FAMILY, 10))
        self.setStyleSheet(f"""
            QWidget {{ color: {TEXT}; font-family: '{CHAT_FONT_FAMILY}'; font-size: 13px; }}
            QLabel {{ background: transparent; }}
            QPushButton {{ background: {CONTROL}; border: 1px solid {BORDER};
                border-radius: 8px; padding: 6px 10px; min-height: 24px; }}
            QPushButton:hover {{ background: {BORDER}; }}
            QPushButton:focus {{ border: 1px solid {ACCENT}; }}
            QPushButton:disabled {{ color: {MUTED}; }}
            QTabWidget::pane {{ border: none; }}
            QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 10px 8px; }}
            QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {ACCENT}; }}
            QTabBar::tab:focus {{ border: 1px solid {ACCENT}; }}
            QListWidget {{ background: transparent; border: none; }}
            QListWidget::item {{ padding: 8px 0; }}
            QSpinBox {{ background: {CONTROL}; border: 1px solid {BORDER};
                border-radius: 4px; padding: 6px; min-height: 24px; }}
            QSpinBox:focus {{ border: 1px solid {ACCENT}; }}
            QScrollBar:vertical {{ background: {SURFACE}; width: 10px; margin: 0; }}
            QScrollBar:horizontal {{ background: {SURFACE}; height: 10px; margin: 0; }}
            QScrollBar::handle {{ background: {BORDER}; border-radius: 4px; min-height: 24px; min-width: 24px; }}
            QScrollBar::handle:hover {{ background: {MUTED}; }}
            QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
            QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
        """)
        self.expanded = False
        self.avoiding = False
        self.remind_text = ""  # 与原队列的“实际显示结束”接口兼容
        self.reminder = None
        self._reminder_view = None
        self._response_failed = False
        self._remaining = 0.0
        self._last_tick = time.monotonic()
        self._screen = None
        self._scale = None
        self._header_summary = "大肥鱼 · 提醒与日常"
        self._open_position = None
        self._position_gesture = None
        self._position_hold = QTimer(self)
        self._position_hold.setSingleShot(True)
        self._position_hold.setTimerType(Qt.TimerType.PreciseTimer)
        self._position_hold.setInterval(POSITION_HOLD_MS)
        self._position_hold.timeout.connect(self._arm_position_gesture)
        root = QVBoxLayout(self)
        root.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        root.setContentsMargins(16, 0, 16, 0)
        root.setSpacing(8)
        self.header = QPushButton("大肥鱼 · 提醒与日常")
        self.header.setFixedHeight(44)
        self.header.setAccessibleName("展开或收起大肥鱼灵动岛")
        self.header.setStyleSheet("QPushButton { background: transparent; border: none; padding: 0; min-height: 0; }"
                                 f"QPushButton:focus {{ border: 1px solid {ACCENT}; border-radius: 16px; }}")
        self.header.clicked.connect(self.toggle)
        self.header.installEventFilter(self)
        self.installEventFilter(self)
        root.addWidget(self.header)

        self.body = QWidget()
        self.body.setMinimumWidth(0)
        content = QVBoxLayout(self.body)
        content.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(8)
        self.alert = QFrame()
        alert_layout = QVBoxLayout(self.alert)
        alert_layout.setContentsMargins(0, 0, 0, 8)
        self.alert_title = QLabel()
        self.alert_title.setTextFormat(Qt.TextFormat.PlainText)
        self.alert_title.setStyleSheet(f"color: {ACCENT}; font-weight: 600;")
        self.alert_text = QLabel()
        self.alert_text.setTextFormat(Qt.TextFormat.PlainText)
        self.alert_text.setWordWrap(True)
        self.alert_text.setMaximumHeight(100)
        alert_layout.addWidget(self.alert_title)
        alert_layout.addWidget(self.alert_text)
        buttons = QHBoxLayout()
        self.know = self.button("知道了", lambda: owner.respond("know"), buttons)
        self.later = self.button("稍后再提醒", lambda: owner.respond("snooze"), buttons)
        alert_layout.addLayout(buttons)
        content.addWidget(self.alert)
        self.alert.hide()

        self.tabs = QTabWidget()
        self.tabs.setStyleSheet("QStackedWidget { background: transparent; }")
        self.tabs.setMinimumWidth(0)
        content.addWidget(self.tabs)
        self.todos = QListWidget()
        self.todos.setAccessibleName("待办列表")
        page, layout = self.page("待办")
        layout.addWidget(self.todos)
        row = QHBoxLayout()
        self.button("添加", owner.add_todo, row)
        self.todo_edit = self.button("编辑", owner.edit_todo, row)
        self.todo_toggle = self.button("启用/停用", owner.toggle_todo, row)
        self.todo_remove = self.button("删除", owner.remove_todo, row)
        layout.addLayout(row)
        self.todo_hint = self.hint("内容最多100字；定时日程仍在桌宠提醒设置中。", layout)
        self.todos.itemSelectionChanged.connect(owner.update_todo_buttons)
        self.todos.itemDoubleClicked.connect(lambda _item: owner.edit_todo())
        self.water_value = QLabel()
        self.water_value.setObjectName("IslandWaterValue")
        page, layout = self.page("饮水")
        layout.addWidget(self.water_value)
        self.water_reminder_status = self.hint("", layout)
        self.button("设置喝水提醒", lambda: owner.app.open_reminder_settings("water"), layout)
        self.water_hint = self.hint("仅记录你主动填写的饮水量，不把提醒确认当成已喝水。", layout)
        row = QHBoxLayout()
        self.drink_button = self.button("记录 250 ml", owner.drink, row)
        self.undo_button = self.button("撤销上一笔", lambda: owner.drink(True), row)
        layout.addLayout(row)
        self.goal = self.spin("每日目标（ml）", 500, 6000, 100, layout)
        self.serving = self.spin("单次饮水（ml）", 50, 1000, 50, layout)
        self.button("保存饮水设置", owner.save_water_options, layout)
        layout.addStretch()
        page, layout = self.page("休息")
        self.health = self.hint("", layout)
        for label in (self.water_reminder_status, self.water_hint, self.health):
            label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        row = QHBoxLayout()
        self.button("设置起身提醒", lambda: owner.app.open_reminder_settings("stand"), row)
        self.button("设置护眼提醒", lambda: owner.app.open_reminder_settings("eyes"), row)
        layout.addLayout(row)
        layout.addStretch()
        page, layout = self.page("天气")
        self.weather = self.hint("尚未查询。点击刷新查看天气。", layout)
        self.forecast = QListWidget()
        self.forecast.setAccessibleName("天气预报，接口实际返回天数")
        layout.addWidget(self.forecast)
        self.weather_button = self.button("刷新天气", owner.query_weather, layout)
        self.weather_status = self.hint("手动查询；来源 wttr.in。", layout)
        page, layout = self.page("余额")
        self.balance = self.hint("", layout)
        self.balance_button = self.button("查询余额", owner.query_balance, layout)
        self.hint("仅主动查询，不自动联网；Key 不传入岛界面。", layout)
        layout.addStretch()
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self.hint("桌宠控制 · Esc 收起 · 提醒按钮沿用原规则", content)
        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.scroll.setWidget(self.body)
        self.body.setAutoFillBackground(False)
        self.scroll.viewport().setAutoFillBackground(False)
        root.addWidget(self.scroll)
        self.fade = QVariantAnimation(self)
        self.fade.setDuration(200)
        self.fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.fade.valueChanged.connect(self._animate_open)
        self.scroll.hide()
        # 仅观察岛内原控件；提醒按钮不算转去操作其他功能，不劫持输入。
        for widget in self.body.findChildren(QWidget):
            widget.installEventFilter(self)
        # 从现有样式/布局取基准，反复缩放不累计误差；不改变主题。
        self._base_qss = self.styleSheet() + "\nQLabel#IslandWaterValue { font-size: 24px; }"
        self._base_styles = [(widget, widget.styleSheet()) for widget in self.findChildren(QWidget)
                             if "px" in widget.styleSheet()]
        self._base_layouts = []
        for layout in self.findChildren(QLayout):
            if layout is root:
                continue
            margins = layout.contentsMargins()
            self._base_layouts.append((layout, (margins.left(), margins.top(), margins.right(), margins.bottom()),
                                       layout.spacing()))
        self.resize(280, 44)
        self.place()

    @staticmethod
    def button(text, callback, layout):
        button = QPushButton(text)
        button.setAccessibleName(text)
        button.clicked.connect(lambda _checked=False: callback())
        layout.addWidget(button)
        return button

    @staticmethod
    def hint(text, layout):
        label = QLabel(text)
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setStyleSheet(f"color: {MUTED};")
        layout.addWidget(label)
        return label

    @staticmethod
    def spin(title, minimum, maximum, step, layout):
        row = QHBoxLayout()
        label = QLabel(title)
        spin = QSpinBox()
        spin.setRange(minimum, maximum)
        spin.setSingleStep(step)
        spin.setAccessibleName(title)
        label.setBuddy(spin)
        row.addWidget(label)
        row.addWidget(spin)
        layout.addLayout(row)
        return spin

    def page(self, title):
        page = QWidget()
        page.setMinimumWidth(0)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 8, 0, 8)
        layout.setSpacing(8)
        self.tabs.addTab(page, title)
        return page, layout

    def place(self):
        self._cancel_position_gesture(reposition=False)
        screen = self.owner.target_screen()
        if screen is None:
            return
        area = screen.availableGeometry()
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
        self.header.setVisible(not minimal)
        self.header.setFixedHeight(round((120 if side else 44) * scale))
        self.body.setMinimumHeight(round(((540 if self.reminder else 410) - 68) * scale))
        self.header.setText("大\n肥\n鱼" if side else self._header_summary)
        self.header.setToolTip((self._header_summary + "\n" if side else "") + "短按展开/收起 · 长按半秒后沿边拖动")
        x, y, width, height = placement((area.x(), area.y(), area.width(), area.height()), options,
                                        self.expanded, bool(self.reminder), minimal)
        self.setFixedSize(width, height)
        self.move(x, y)
        self._open_position = self.pos()
        self._update_mask()
        self.setAccessibleDescription("应用避让中，靠近或点击细线展开" if minimal else
                                      "已展开" if self.expanded else "已收起")
        self.setToolTip("应用避让中 · 靠近/短按展开 · 长按半秒后沿边拖动" if minimal else "")
        self.update()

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
                                  "area": self._screen.availableGeometry(),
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
                                  delta.x() if options["dock"] == "top" else delta.y())
        if offset == gesture["offset"]:
            return
        gesture["offset"] = options["offset"] = offset
        x, y, _w, _h = placement((area.x(), area.y(), area.width(), area.height()), options,
                                 self.expanded, bool(self.reminder), self.minimal)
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
        if (self.reminder is not None and self._reminder_view is not None
                and self.tabs.isAncestorOf(watched)
                and kind in (QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress, QEvent.Type.Wheel)):
            self._reminder_view["expanded"] = True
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
        return super().eventFilter(watched, event)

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
            area = self._screen.availableGeometry()
            x, y, w, h = placement((area.x(), area.y(), area.width(), area.height()),
                                   self.owner.state.data["display"], minimal=True)
            return x <= cursor.x() < x + w and y <= cursor.y() < y + h
        return False

    def _apply_scale(self, scale):
        if self._scale == scale:
            return
        self._scale = scale
        def scaled_qss(style):
            return re.sub(r"(\d+(?:\.\d+)?)px", lambda match: "%dpx" % max(1, round(float(match[1]) * scale)), style)
        self.setStyleSheet(scaled_qss(self._base_qss))
        for widget, style in self._base_styles:
            widget.setStyleSheet(scaled_qss(style))
        for layout, margins, spacing in self._base_layouts:
            layout.setContentsMargins(*(round(value * scale) for value in margins))
            if spacing >= 0:
                layout.setSpacing(round(spacing * scale))
        self.layout().setSpacing(round(8 * scale))
        self.alert_text.setMaximumHeight(round(100 * scale))

    def set_header_summary(self, text):
        self._header_summary = text
        side = not self.expanded and self.owner.state.data["display"]["dock"] != "top"
        self.header.setText("大\n肥\n鱼" if side else text)
        if side:
            self.header.setToolTip(text + "\n短按展开/收起 · 长按半秒后沿边拖动")

    def _animate_open(self, value):
        self.setWindowOpacity(float(value))
        if self._open_position is None or self._screen is None:
            return
        # 只移动窗口，不逐帧缩放控件；动画范围始终在本屏内。
        shift = round(12 * self._scale * (1 - float(value)))
        dock = self.owner.state.data["display"]["dock"]
        delta = QPoint(shift if dock == "left" else -shift if dock == "right" else 0,
                       shift if dock == "top" else 0)
        candidate = self._open_position + delta
        area = self._screen.availableGeometry()
        self.move(max(area.left(), min(area.right() - self.width() + 1, candidate.x())),
                  max(area.top(), min(area.bottom() - self.height() + 1, candidate.y())))

    def set_expanded(self, expanded):
        if self._position_gesture is not None:
            return  # 按住标题时暂停自动展开/收起，不改变抓取点。
        if self.reminder and not expanded:
            return  # 有未处理提醒时不把内容藏进胶囊却仍占用显示锁。
        opening = bool(expanded) and not self.expanded
        self.expanded = bool(expanded)
        self.fade.stop()
        # 清除旧固定尺寸约束，几何由当前停靠/缩放统一计算。
        self.setMinimumSize(0, 0)
        self.setMaximumSize(16777215, 16777215)
        self.scroll.setVisible(self.expanded)
        self.place()
        if expanded:
            if opening:
                self.scroll.verticalScrollBar().setValue(0)
                self.scroll.horizontalScrollBar().setValue(0)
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
        self.update()

    def _on_tab_changed(self, _index):
        if self.reminder is not None and self._reminder_view is not None:
            self._reminder_view["expanded"] = True
        self.owner.refresh()

    def _scroll_position(self):
        return (self.scroll.horizontalScrollBar().value(), self.scroll.verticalScrollBar().value())

    def _restore_scroll(self, position):
        # 同步当前几何后回填，避免插入/移除提醒卡把原页面拉到顶部。
        self.layout().activate()
        self.body.layout().activate()
        self.scroll.horizontalScrollBar().setValue(position[0])
        self.scroll.verticalScrollBar().setValue(position[1])

    def toggle(self):
        self.set_expanded(not self.expanded)

    def enterEvent(self, event):
        if not self.expanded:
            self.set_expanded(True)
        super().enterEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            if self._position_gesture is not None:
                self._cancel_position_gesture()
                event.accept()
                return
            if self.reminder:
                self.owner.respond("snooze")
            else:
                self.set_expanded(False)
            event.accept()
            return
        super().keyPressEvent(event)

    def show_reminder(self, ctx):
        if (TEST_MODE or not self.isVisible() or self.reminder or self.minimal
                or self._position_gesture is not None or self.owner._editing):
            return False
        was_expanded = self.expanded
        self._reminder_view = {"expanded": was_expanded, "focus": QApplication.focusWidget()}
        position = self._scroll_position()
        if not was_expanded:
            # 仅自动从收起展开时导航；不会覆盖用户已打开的页面。
            self.tabs.setCurrentIndex({"todo": 0, "water": 1, "stand": 2, "eyes": 2}.get(ctx["kind"], 0))
        self.reminder = dict(ctx)
        self._response_failed = False
        self.remind_text = str(ctx["text"])
        self._remaining = float(REMIND_BUBBLE_HOLD)
        self._last_tick = time.monotonic()
        self.alert_title.setText(REMIND_TITLES.get(ctx["kind"], "提醒"))
        self.know.setText("关闭测试" if ctx.get("test") else "确认完成" if ctx["kind"] == "todo" else "知道了")
        self.know.setAccessibleName(self.know.text())
        self.know.setToolTip("仅关闭预览，不记确认次数。" if ctx.get("test") else (
            "将本次待办记为完成；保留原重复规则。" if ctx["kind"] == "todo"
            else "确认收到本次提醒，不记录饮水毫升。"))
        if ctx.get("test"):
            self.alert_title.setText("测试 · " + self.alert_title.text())
        self.owner._refresh_health_status()
        self.alert_text.setText(self.remind_text)
        self.alert_text.setToolTip(self.remind_text)
        self.alert.show()
        self.set_expanded(True)
        if was_expanded:
            self._restore_scroll(position)
        delivered = self.isVisible() and bool(self.remind_text)
        if not delivered:
            self.clear_reminder()
        elif not TEST_MODE:
            self.owner.play_reminder_sound(ctx["kind"])
        return delivered

    def clear_reminder(self, refresh=True):
        had_reminder = self.reminder is not None
        position = self._scroll_position()
        self.reminder = None
        self._reminder_view = None
        self._response_failed = False
        self.remind_text = ""
        self.alert.hide()
        if self.expanded:
            self.place()
            self._restore_scroll(position)
        if had_reminder and refresh and self.isVisible():
            self.owner.refresh()

    def pulse(self):
        now = time.monotonic()
        elapsed = max(0.0, now - self._last_tick)
        self._last_tick = now
        if self._position_gesture is not None:
            return  # 长按/拖动时提醒计时暂停，松手重新起算，不清理失败提醒。
        hovered = self.pointer_inside()
        if self.reminder and not self._response_failed and not hovered and not self.isActiveWindow():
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
        super().resizeEvent(event)

    def hideEvent(self, event):
        self._cancel_position_gesture()
        self.fade.stop()
        self.setWindowOpacity(1.0)
        super().hideEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QColor(BORDER))
        painter.setBrush(QColor(MUTED if self.minimal else SURFACE))
        radius = min(round((24 if self.expanded else 22) * (self._scale or 1)),
                     self.width() / 2, self.height() / 2)
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), radius, radius)


class IslandController:
    def __init__(self, app):
        self.app = app
        self.state = IslandState(APP_DIR)
        self.signals = IslandSignals(app)
        self.window = IslandWindow(self)
        self._todo_snapshot = None
        self._temporary_hidden = False
        self._placement_key = None
        self._last_refresh = 0.0
        self._weather_view_id = 0
        self._weather_city = None
        self._editing = False
        self._responding = False
        self._reminder_feedback = ""
        self._reminder_feedback_until = 0.0
        self.avoidance = WindowsAvoidance()
        self.timer = QTimer(app)
        self.timer.timeout.connect(self.tick)
        QApplication.instance().aboutToQuit.connect(self.stop)
        self._screens = []
        qt_app = QApplication.instance()
        qt_app.screenAdded.connect(self._screens_changed)
        qt_app.screenRemoved.connect(self._screens_changed)
        qt_app.primaryScreenChanged.connect(self._screens_changed)
        self._screens_changed()
        self.refresh()
        app.reminder_state_changed.connect(self._on_reminder_state_changed)
        self.show_weather(app._weather_service.cached(app.cfg.get("city", "汕头")), "缓存")
        water = self.state.water()
        self.window.goal.setValue(water["goal"])
        self.window.serving.setValue(water["serving"])
        self.window.goal.valueChanged.connect(self._water_options_changed)
        self.window.serving.valueChanged.connect(self._water_options_changed)
        balance = app._balance_cfg()
        try:
            if balance.get("last_value") is None:
                raise ValueError("no cached balance")
            stamp = datetime.datetime.fromtimestamp(balance.get("last_time") or 0).strftime("%m-%d %H:%M")
            self.window.balance.setText("上次合计 ¥%.2f · %s（非实时）" % (balance["last_value"], stamp))
        except (ValueError, TypeError, OverflowError, OSError):
            self.window.balance.setText("尚无可用余额记录。")
        if self.state.data["enabled"] and not TEST_MODE:
            self.start()

    @property
    def active(self):
        return bool(self.window.remind_text)

    def animations_on(self):
        return self.app.main_pet is not None and self.app.main_pet._anim_enabled()

    def target_screen(self):
        pet = self.app.main_pet
        return select_screen(QApplication.screens(), QApplication.primaryScreen(),
                             pet.screen() if pet is not None else None, self.state.data["display"])

    def screen_choices(self):
        primary = QApplication.primaryScreen()
        return [(screen_identity(screen), "%s · %d × %d%s" % (
            screen.model() or screen.name(), screen.geometry().width(), screen.geometry().height(),
            " · 主屏" if screen == primary else "")) for screen in QApplication.screens()]

    def _screens_changed(self, *_args):
        screens = QApplication.screens()
        for screen in screens:
            if screen not in self._screens:
                screen.geometryChanged.connect(self._display_geometry_changed)
                screen.availableGeometryChanged.connect(self._display_geometry_changed)
                screen.logicalDotsPerInchChanged.connect(self._display_geometry_changed)
        self._screens = screens
        self._display_geometry_changed()

    def _display_geometry_changed(self, *_args):
        self.window.place()
        screen = self.window._screen
        self._placement_key = (screen, screen.availableGeometry()) if screen else None
        self.signals.display_changed.emit()

    def set_display_options(self, changes):
        try:
            self.state.set_display(changes)
        except OSError:
            log("[灵动岛] 显示设置保存失败，状态未改变")
            return False
        self._display_geometry_changed()
        return True

    def set_avoidance_options(self, changes):
        try:
            self.state.set_avoidance(changes)
        except OSError:
            log("[灵动岛] 避让设置保存失败，状态未改变")
            return False
        if not self.state.data["avoidance"]["enabled"]:
            self.window.set_avoiding(False)
        elif self.window.isVisible():
            self._sync_avoidance()
        self.signals.display_changed.emit()
        return True

    def _sync_avoidance(self):
        if self.window._position_gesture is not None:
            return  # 手势期间固定现有外形，免打扰/截图隐藏仍由外层 tick 优先处理。
        options = self.state.data["avoidance"]
        if not options["enabled"] or not options["apps"]:
            self.window.set_avoiding(False)
            return
        if not self.window.isVisible():
            return
        screen = self.target_screen()
        if screen is None:
            self.window.set_avoiding(False)
            return
        area = screen.availableGeometry()
        collapsed = placement((area.x(), area.y(), area.width(), area.height()), self.state.data["display"])
        window = self.window
        result = self.avoidance.check(int(window.winId()),
                                      (window.x(), window.y(), window.width(), window.height()),
                                      collapsed, window.devicePixelRatioF(), options["apps"])
        if result is not None:  # 自身设置/岛/托盘取得焦点时保持原状态，避免收起展开抖动。
            window.set_avoiding(result)

    def play_reminder_sound(self, kind):
        # 使用原宠物的音色数据，不改 remind_kind，也不启动第二套声音服务。
        if TEST_MODE:
            return
        pet = self.app.main_pet
        if pet is None:
            return
        try:
            import winsound
            freq, duration, amplitude = pet.REMIND_SOUNDS.get(kind, pet.REMIND_SOUNDS["_neutral"])
            data = pet._remind_wav_bytes(freq, duration, amplitude)
            winsound.PlaySound(data, winsound.SND_MEMORY | winsound.SND_ASYNC)
        except Exception:
            pass

    def start(self):
        if TEST_MODE:
            return
        self._temporary_hidden = False
        self.window._last_tick = time.monotonic()
        from proactive import screen_locked
        if self.app._capture_hidden or self.app._notification_paused() or screen_locked():
            self._temporary_hidden = True
            self.window.hide()
            self.timer.start(1000)
            return
        self.window.place()
        screen = self.window._screen
        self._placement_key = (screen, screen.availableGeometry()) if screen else None
        self.window.show()
        self.app.apply_capture_exclude(self.window)
        self._sync_avoidance()
        self.timer.start(1000)

    def stop(self):
        self.timer.stop()
        self.window.hide()
        self.window.clear_reminder(refresh=False)
        self.window.set_avoiding(False)
        self._temporary_hidden = False

    def toggle_enabled(self):
        enabled = not self.state.data["enabled"]
        try:
            self.state.set_enabled(enabled)
        except OSError:
            log("[灵动岛] 开关保存失败，状态未改变")
            return
        if enabled:
            self.start()
        else:
            self.stop()

    def open(self, page=0):
        if not self.state.data["enabled"]:
            try:
                self.state.set_enabled(True)
            except OSError:
                log("[灵动岛] 启用保存失败，状态未改变")
                return
        if not TEST_MODE:
            self.start()
            self.window.tabs.setCurrentIndex(page)
            self.window.set_expanded(True)
            # 只有用户主动从菜单打开时取得焦点；自动提醒不抢焦点。
            if self.window.isVisible():
                self.window.activateWindow()
                self.window.header.setFocus()

    def tick(self):
        from proactive import screen_locked
        blocked = self.app._capture_hidden or self.app._notification_paused() or screen_locked()
        if blocked and not self._temporary_hidden:
            self._temporary_hidden = True
            self.window.hide()
            self.window.clear_reminder(refresh=False)
        elif not blocked and self._temporary_hidden:
            self._temporary_hidden = False
            self.window._last_tick = time.monotonic()
            if self.state.data["enabled"]:
                self.window.set_expanded(False)
                self.window.show()
                self.refresh()
        if not self.window.isVisible():
            return  # 隐藏时不重建列表、不重绘内容、不发起网络请求
        if self._reminder_feedback and time.monotonic() >= self._reminder_feedback_until:
            self._reminder_feedback = ""
            self.refresh()
        screen = self.target_screen()
        placement_key = (screen, screen.availableGeometry()) if screen else None
        if placement_key != self._placement_key:
            self._placement_key = placement_key
            self.window.place()
        self._sync_avoidance()
        if not self._editing:
            self.window.pulse()
        if self.window.expanded and time.monotonic() - self._last_refresh >= 10:
            self.refresh()

    def update_todo_buttons(self):
        selected = self.selected_todo()
        enabled = selected is not None
        for button in (self.window.todo_edit, self.window.todo_toggle, self.window.todo_remove):
            button.setEnabled(enabled)
        self.window.todo_toggle.setText("停用" if (selected or {}).get("enabled", True) else "启用")

    def selected_todo(self):
        selected = self.window.todos.currentItem()
        if selected is None:
            return None
        todo_id = selected.data(Qt.ItemDataRole.UserRole)
        return next((item for item in self.app._rem_extras().get("todos") or []
                     if item.get("id") == todo_id), None)

    def _run_todo_dialog(self, operation):
        if TEST_MODE:
            return
        self._editing = True
        try:
            operation()
        finally:
            self._editing = False
            self.window._last_tick = time.monotonic()
            self.refresh()
            self.window.todos.setFocus()

    def add_todo(self):
        def operation():
            if len(self.app._rem_extras().get("todos") or []) >= TODO_MAX:
                self.window.todo_hint.setText("最多 %d 条，请先删除不需要的待办。" % TODO_MAX)
                return
            text, ok = QInputDialog.getText(self.window, "添加待办", "待办内容（最多100字）：")
            if not ok:
                return
            text = text.strip()
            if not text or len(text) > 100:
                self.window.todo_hint.setText("内容不能为空，也不能超过100字；未保存。")
                return
            mode, ok = QInputDialog.getItem(self.window, "提醒时间", "什么时候提醒？",
                                           ["几分钟后", "指定时刻（已过则明天）", "每天某时刻", "工作日某时刻"], 0, False)
            if not ok:
                return
            repeat = "once"
            if mode == "几分钟后":
                minutes, ok = QInputDialog.getInt(self.window, "几分钟后", "多少分钟后提醒？", 10, 1, 600, 5)
                if not ok:
                    return
                due = time.time() + minutes*60
                at = datetime.datetime.fromtimestamp(due).strftime("%H:%M")
            else:
                at, ok = QInputDialog.getText(self.window, "时刻", "时刻（HH:MM）：", text="12:00")
                if not ok:
                    return
                at = at.strip()
                try:
                    datetime.datetime.strptime(at, "%H:%M")
                    if len(at) != 5:
                        raise ValueError()
                except ValueError:
                    self.window.todo_hint.setText("时刻格式不正确，未保存。请使用 HH:MM。")
                    return
                repeat = "workday" if mode == "工作日某时刻" else "daily" if mode == "每天某时刻" else "once"
                due = self.app._next_due(at, repeat)
            todo_id = self.app.add_todo(text, due, repeat, at)
            self.window.todo_hint.setText("已保存。" if todo_id else "未能添加，请检查条数限制。")
        self._run_todo_dialog(operation)

    def edit_todo(self):
        def operation():
            item = self.selected_todo()
            if item is None:
                return
            todo_id = item["id"]
            text, ok = QInputDialog.getText(self.window, "编辑待办", "内容（不改提醒时间）：",
                                            QLineEdit.EchoMode.Normal, item.get("text", ""))
            if ok:
                self.window.todo_hint.setText("已保存。" if self.app.edit_todo(todo_id, text)
                                              else "内容无效或待办已被删除，未保存。")
        self._run_todo_dialog(operation)

    def toggle_todo(self):
        item = self.selected_todo()
        if item is not None:
            saved = self.app.toggle_todo(item["id"])
            self.window.todo_hint.setText("状态已保存。" if saved else "状态保存失败，未改变。")
            self.refresh()

    def remove_todo(self):
        def operation():
            item = self.selected_todo()
            if item is None:
                return
            todo_id = item["id"]
            question = QMessageBox(self.window)
            question.setWindowTitle("删除待办")
            question.setTextFormat(Qt.TextFormat.PlainText)
            question.setText("删除这条待办？\n" + item.get("text", ""))
            question.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            question.setDefaultButton(QMessageBox.StandardButton.No)
            if question.exec() == QMessageBox.StandardButton.Yes:
                saved = self.app.remove_todo(todo_id)
                self.window.todo_hint.setText("已删除选中的待办。" if saved else "删除保存失败，待办仍保留。")
        self._run_todo_dialog(operation)

    def refresh(self):
        self._last_refresh = time.monotonic()
        city = self.app.cfg.get("city", "汕头")
        if city != self._weather_city:
            self.show_weather(self.app._weather_service.cached(city), "缓存")
        rows = []
        active_todos = 0
        # 直接读取原列表；不将旧 done 状态擅自反向迁移。
        for item in self.app._rem_extras().get("todos") or []:
            if item.get("done"):
                status = "已完成" if item.get("completed_at") else "已提醒" if item.get("notified_at") else "旧记录：已提醒/完成"
            else:
                enabled = item.get("enabled", True)
                status = "已停用" if not enabled else "稍后提醒" if item.get("snoozed_until") else "待提醒"
                active_todos += int(bool(enabled))
            repeat = {"daily": "每天", "workday": "工作日"}.get(item.get("repeat"))
            if repeat:
                status += " · " + repeat
            deadline = item.get("snoozed_until") or item.get("due") or 0
            try:
                stamp = datetime.datetime.fromtimestamp(deadline).strftime("%m-%d %H:%M") if deadline else "未设时间"
            except (ValueError, TypeError, OSError, OverflowError):
                stamp = "时间无效"
            rows.append((item.get("id"), "%s · %s\n%s" % (stamp, status, item.get("text") or "")))
        snapshot = tuple(rows)
        if snapshot != self._todo_snapshot:
            self._todo_snapshot = snapshot
            selected = self.selected_todo()
            selected_id = selected.get("id") if selected else None
            self.window.todos.clear()
            for todo_id, text in rows:
                item = QListWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, todo_id)
                self.window.todos.addItem(item)
                if todo_id == selected_id:
                    self.window.todos.setCurrentItem(item)
            if not rows:
                self.window.todos.addItem("没有待办，点击添加。")
        self.update_todo_buttons()
        water = self.state.water()
        self.window.water_value.setText("%d / %d ml" % (water["total"], water["goal"]))
        self.window.drink_button.setText("记录 %d ml" % water["serving"])
        self.window.undo_button.setEnabled(water["last"] > 0)
        self._refresh_health_status()
        self.window.set_header_summary("大肥鱼 · %s" % (
            REMIND_TITLES.get(self.window.reminder["kind"], "提醒") if self.window.reminder
            else self._reminder_feedback if time.monotonic() < self._reminder_feedback_until
            else "待办 %d · 饮水 %d ml" % (active_todos, water["total"])))

    def _on_reminder_state_changed(self):
        if self.window.isVisible():
            self.refresh()  # 不回填目标/单次输入，不触发网络查询或新轮询。

    def _refresh_health_status(self):
        status = self.app.reminder_status()
        minutes = self.app.reminder_snooze_minutes()
        self.window.later.setText("稍后 %d 分钟" % minutes)
        self.window.later.setAccessibleName("稍后 %d 分钟再提醒" % minutes)
        self.window.later.setToolTip("延后本次提醒；到时仍遵守免打扰、每日上限和原队列规则。")
        if self.window.reminder and self.window.reminder.get("test"):
            self.window.later.setText("关闭测试（不延后）")
            self.window.later.setAccessibleName("关闭测试，不修改延后时间")
            self.window.later.setToolTip("仅关闭预览；Esc 也不会延后正式提醒。")
        def describe(kind, title):
            value = status["health"][kind]
            state = "开启" if value["on"] else "关闭"
            if value["on"] and not status["enabled"]:
                state = "已开启，提醒总开关关闭"
            text = "%s：%s · 每 %d 分钟\n今日提醒 %d/%d · 已确认 %d" % (
                title, state, value["minutes"], value["shown"], value["cap"], value["confirmed"])
            if value["snoozed_until"]:
                if value["snoozed_until"] <= status["now"]:
                    text += "\n延后时间已到，等待原提醒规则允许。"
                else:
                    text += "\n本次已延后至 %s；到时仍按原规则处理。" % snooze_stamp(value["snoozed_until"])
            if value["reason"]:
                text += "\n当前：" + value["reason"]
            return text
        self.window.water_reminder_status.setText(describe("water", "喝水提醒"))
        self.window.health.setText("\n\n".join(describe(kind, title) for kind, title in (
            ("stand", "起身提醒"), ("eyes", "护眼提醒"))))
        self.window.todos.setToolTip("待办提醒已开启" if status["enabled"] and status["todo_on"]
                                     else "待办提醒已关闭；保留列表和原时间，不改变条目开关。")

    def _water_draft_notice(self):
        water = self.state.water()
        if (self.window.goal.value(), self.window.serving.value()) != (water["goal"], water["serving"]):
            return "饮水设置尚未保存；当前仍按 %d ml 记录，目标仍为 %d ml。" % (water["serving"], water["goal"])
        return ""

    def _water_options_changed(self, _value):
        self.window.water_hint.setText(self._water_draft_notice() or "输入与已保存设置一致，无需保存。")

    def drink(self, undo=False):
        try:
            previous = self.state.water()["total"]
            record = self.state.drink(undo)
            self.refresh()
            amount = abs(record["total"] - previous)
            if amount:
                self.window.water_hint.setText("%s %d ml；今日共 %d ml。" % (
                    "已撤销" if undo else "已记录", amount, record["total"]))
            else:
                self.window.water_hint.setText("没有可撤销的记录。" if undo else "今日已达记录上限，未增加饮水量。")
            notice = self._water_draft_notice()
            if notice:
                self.window.water_hint.setText(self.window.water_hint.text() + "\n" + notice)
        except OSError as error:
            notice = self._water_draft_notice()
            self.window.water_hint.setText("记录保存失败，请重试。" + ("\n" + notice if notice else ""))
            log("[灵动岛] 饮水保存失败：%s" % mask_secrets(str(error)))

    def save_water_options(self):
        try:
            self.state.set_water_options(self.window.goal.value(), self.window.serving.value())
            self.window.water_hint.setText("饮水设置已保存；提醒间隔仍由桌宠管理。")
            self.refresh()
        except OSError:
            self.window.water_hint.setText("设置保存失败，输入已保留，请重试。\n" + (self._water_draft_notice() or "已保存的设置未改变。"))

    def deliver(self, ctx):
        if not self.state.data["enabled"] or ctx["kind"] not in ISLAND_KINDS:
            return None  # 没启用/未选种类：继续原气泡
        if self.app._capture_hidden or TEST_MODE:
            return False
        self._sync_avoidance()  # 细线不算实际送达；原队列保留到期项，未耗用 on_shown。
        return self.window.show_reminder(ctx)

    def respond(self, action):
        ctx = self.window.reminder
        if ctx is None or self._responding or action not in ("know", "snooze"):
            return
        self._responding = True
        try:
            operation = self.app.acknowledge_reminder if action == "know" else self.app.snooze_reminder
            saved = operation(ctx["kind"], ctx.get("todo_id"), ctx.get("schedule_id"))
        except Exception as error:
            saved = False
            log("[灵动岛] 提醒操作失败：%s" % mask_secrets(str(error)))
        finally:
            self._responding = False
        if not saved:
            self.window._response_failed = True
            self.window.alert_title.setText("操作未完成，请重试；原提醒保留")
            self.window._remaining = float(REMIND_BUBBLE_HOLD)
            self.window._last_tick = time.monotonic()
            return
        view = self.window._reminder_view or {}
        response_had_focus = self.window.know.hasFocus() or self.window.later.hasFocus()
        keep_expanded = view.get("expanded", False)
        if ctx.get("test"):
            message = "测试已关闭，正式记录未改变"
        elif action == "snooze":
            deadline = self.app.reminder_snoozed_until(ctx["kind"], ctx.get("todo_id"), ctx.get("schedule_id"))
            message = "已延后至 %s" % snooze_stamp(deadline) if deadline else "本次提醒已延后"
        else:
            message = "本次待办已确认完成" if ctx["kind"] == "todo" else "本次提醒已确认"
        self._reminder_feedback = message
        self._reminder_feedback_until = time.monotonic() + 3.0
        if ctx["kind"] == "todo":
            self.window.todo_hint.setText(message + "；原时间与重复规则保留。")
        self.window.clear_reminder()
        if not keep_expanded:
            self.window.set_expanded(False)
        elif response_had_focus:
            focus = view.get("focus")
            if focus is not None and focus.isVisible() and self.window.isAncestorOf(focus):
                focus.setFocus(Qt.FocusReason.OtherFocusReason)
            else:
                self.window.header.setFocus(Qt.FocusReason.OtherFocusReason)
        self.refresh()

    def query_weather(self):
        if TEST_MODE:
            return
        self.window.weather_button.setEnabled(False)
        self.window.weather_status.setText("正在查询天气…")
        self._weather_view_id += 1
        request_id = self._weather_view_id
        city = self.app.cfg.get("city", "汕头")
        def done(snapshot, message):
            if request_id != self._weather_view_id:
                return
            if city != self.app.cfg.get("city", "汕头"):
                snapshot, message = self.app._weather_service.cached(self.app.cfg.get("city", "汕头")), "城市已改变，请刷新"
            self.show_weather(snapshot, message)
            self.window.weather_button.setEnabled(True)
        try:
            self.app._weather_service.request(city, done, force=True)
        except Exception:
            done(self.app._weather_service.cached(city), "查询未能启动，请重试。")

    def show_weather(self, snapshot, message=""):
        self._weather_city = self.app.cfg.get("city", "汕头")
        self.window.forecast.clear()
        if snapshot is None:
            self.window.weather.setText("暂无天气数据。")
            self.window.weather_status.setStyleSheet("color: %s;" % MUTED)
            self.window.weather_status.setText(message if message != "缓存" else "点击刷新；手动查询。")
            return
        details = [weather_summary(snapshot)]
        if "feels_like" in snapshot:
            details.append("体感 %g°" % snapshot["feels_like"])
        if "humidity" in snapshot:
            details.append("湿度 %g%%" % snapshot["humidity"])
        self.window.weather.setText(" · ".join(details))
        today = datetime.date.today().isoformat()
        days = [row for row in snapshot["days"] if row["date"] >= today]
        for row in days:
            line = "%s  %s  %g～%g°" % (row["date"][5:], row["description"], row["low"], row["high"])
            if "rain" in row:
                line += "  降雨最高 %g%%" % row["rain"]
            self.window.forecast.addItem(line)
        if not days:
            self.window.forecast.addItem("缓存中无当前日期的预报，请刷新。")
        stamp = datetime.datetime.fromtimestamp(snapshot["fetched_at"]).strftime("%m-%d %H:%M")
        stale = time.time()-snapshot["fetched_at"] >= FRESH_SECONDS
        warning = bool(message and message != "缓存") or stale
        status = "上次更新 %s · %s" % (stamp, "过期缓存，非实时" if stale else "缓存" if message == "缓存" else "wttr.in")
        if message and message != "缓存":
            status += "\n" + message
        self.window.weather_status.setStyleSheet("color: %s;" % (ACCENT if warning else MUTED))
        self.window.weather_status.setText(status)

    def query_balance(self):
        if TEST_MODE:
            return
        self.window.balance_button.setEnabled(False)
        self.window.balance.setText("正在查询余额…")
        def done(parts, ok_count, total):
            self.window.balance.setText("\n".join(parts) if parts else "未配置可查询的 Key，或已有查询正在进行。")
            self.window.balance_button.setEnabled(True)
        try:
            self.app.query_balance(manual=False, on_done=done)
        except Exception:
            done([], 0, 0)
