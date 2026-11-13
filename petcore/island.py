"""桌宠内置信息岛。借鉴岛仔交互边界，未复制其代码或素材。

只负责显示与用户操作；原提醒队列/冷却/静默/记账仍由 PetApp 管理。
"""
import datetime
import time

from PySide6.QtCore import Qt, QTimer, QRectF, QVariantAnimation, QEasingCurve
from PySide6.QtGui import QColor, QPainter, QPainterPath, QRegion, QCursor, QFont
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
                               QLabel, QTabWidget, QListWidget, QFrame,
                               QSpinBox, QApplication)

from petcore.consts import (CHAT_FONT_FAMILY, REMIND_TITLES, REMIND_BUBBLE_HOLD,
                            TEST_MODE, APP_DIR, log, mask_secrets)
from petcore.island_state import IslandState


SURFACE = "#151517"
CONTROL = "#242427"
BORDER = "#36363a"
TEXT = "#f3f2ef"
MUTED = "#b7b6b2"
ACCENT = "#e8bc85"
ISLAND_KINDS = frozenset(("todo", "water", "stand", "eyes"))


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
        """)
        self.expanded = False
        self.remind_text = ""  # 与原队列的“实际显示结束”接口兼容
        self.reminder = None
        self._remaining = 0.0
        self._last_tick = time.monotonic()
        self._screen = None
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 0, 16, 0)
        root.setSpacing(8)
        self.header = QPushButton("大肥鱼 · 提醒与日常")
        self.header.setFixedHeight(44)
        self.header.setAccessibleName("展开或收起大肥鱼灵动岛")
        self.header.setStyleSheet("QPushButton { background: transparent; border: none; padding: 0; min-height: 44px; max-height: 44px; }"
                                 f"QPushButton:focus {{ border: 1px solid {ACCENT}; border-radius: 16px; }}")
        self.header.clicked.connect(self.toggle)
        root.addWidget(self.header)

        self.body = QWidget()
        self.body.setMinimumWidth(0)
        content = QVBoxLayout(self.body)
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
        self.todos.setAccessibleName("原待办列表，只读")
        page, layout = self.page("待办")
        layout.addWidget(self.todos)
        self.button("管理待办与定时", lambda: owner.app.open_settings("reminder"), layout)
        self.water_value = QLabel()
        self.water_value.setStyleSheet("font-size: 24px;")
        page, layout = self.page("饮水")
        layout.addWidget(self.water_value)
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
        self.button("设置提醒间隔与免打扰", lambda: owner.app.open_settings("reminder"), layout)
        layout.addStretch()
        page, layout = self.page("天气")
        self.weather = self.hint("尚未查询。点击刷新使用桌宠现有天气服务。", layout)
        self.weather_button = self.button("刷新天气", owner.query_weather, layout)
        self.hint("本阶段先接现有实况；预报尚未接入。", layout)
        layout.addStretch()
        page, layout = self.page("余额")
        self.balance = self.hint("", layout)
        self.balance_button = self.button("查询余额", owner.query_balance, layout)
        self.hint("仅主动查询，不自动联网；Key 不传入岛界面。", layout)
        layout.addStretch()
        self.tabs.currentChanged.connect(lambda _index: owner.refresh())
        self.hint("桌宠控制 · Esc 收起 · 提醒按钮沿用原规则", content)
        root.addWidget(self.body)
        self.fade = QVariantAnimation(self)
        self.fade.setDuration(200)
        self.fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.fade.valueChanged.connect(self.setWindowOpacity)
        self.body.hide()
        self.setFixedSize(280, 44)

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
        screen = self.owner.app.main_pet.screen() if self.owner.app.main_pet else None
        screen = screen or QApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        self._screen = screen
        self.setFixedWidth(min(460 if self.expanded else 280, area.width() - 16))
        self.setFixedHeight(min((540 if self.reminder else 410) if self.expanded else 44,
                                area.height() - 16))
        self.move(area.left() + max(0, (area.width() - self.width()) // 2), area.top() + 8)

    def set_expanded(self, expanded):
        if self.reminder and not expanded:
            return  # 有未处理提醒时不把内容藏进胶囊却仍占用显示锁。
        self.expanded = bool(expanded)
        self.fade.stop()
        self.layout().setContentsMargins(16, 0, 16, 16 if expanded else 0)
        self.body.setVisible(self.expanded)
        self.setFixedSize(460, 540 if self.reminder else 410) if expanded else self.setFixedSize(280, 44)
        self.place()
        if expanded:
            self.owner.refresh()
            if not TEST_MODE and self.owner.animations_on():
                self.fade.setStartValue(0.0)
                self.fade.setEndValue(1.0)
                self.fade.start()
            else:
                self.setWindowOpacity(1.0)
        else:
            self.setWindowOpacity(1.0)
        self.header.setAccessibleDescription("已展开" if expanded else "已收起")
        self.update()

    def toggle(self):
        self.set_expanded(not self.expanded)

    def enterEvent(self, event):
        if not self.expanded:
            self.set_expanded(True)
        super().enterEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            if self.reminder:
                self.owner.respond("snooze")
            else:
                self.set_expanded(False)
            event.accept()
            return
        super().keyPressEvent(event)

    def show_reminder(self, ctx):
        if TEST_MODE or not self.isVisible() or self.reminder:
            return False
        self.reminder = dict(ctx)
        self.remind_text = str(ctx["text"])
        self._remaining = float(REMIND_BUBBLE_HOLD)
        self._last_tick = time.monotonic()
        self.alert_title.setText(REMIND_TITLES.get(ctx["kind"], "提醒"))
        self.alert_text.setText(self.remind_text)
        self.alert_text.setToolTip(self.remind_text)
        self.alert.show()
        self.set_expanded(True)
        delivered = self.isVisible() and bool(self.remind_text)
        if not delivered:
            self.clear_reminder()
        elif not TEST_MODE:
            self.owner.play_reminder_sound(ctx["kind"])
        return delivered

    def clear_reminder(self):
        self.reminder = None
        self.remind_text = ""
        self.alert.hide()
        if self.expanded:
            self.setFixedSize(460, 410)
            self.place()

    def pulse(self):
        now = time.monotonic()
        elapsed = max(0.0, now - self._last_tick)
        self._last_tick = now
        hovered = self.rect().contains(self.mapFromGlobal(QCursor.pos()))
        if self.reminder and not hovered and not self.isActiveWindow():
            self._remaining -= elapsed
            if self._remaining <= 0:
                self.clear_reminder()
        if self.expanded and not self.reminder and not hovered and not self.isActiveWindow():
            self.set_expanded(False)

    def resizeEvent(self, event):
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), 24 if self.expanded else 22,
                            24 if self.expanded else 22)
        self.setMask(QRegion(path.toFillPolygon().toPolygon()))
        super().resizeEvent(event)

    def hideEvent(self, event):
        self.fade.stop()
        self.setWindowOpacity(1.0)
        super().hideEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QColor(BORDER))
        painter.setBrush(QColor(SURFACE))
        radius = 24 if self.expanded else 22
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), radius, radius)


class IslandController:
    def __init__(self, app):
        self.app = app
        self.state = IslandState(APP_DIR)
        self.window = IslandWindow(self)
        self._todo_snapshot = None
        self._temporary_hidden = False
        self._placement_key = None
        self._last_refresh = 0.0
        self.timer = QTimer(app)
        self.timer.timeout.connect(self.tick)
        QApplication.instance().aboutToQuit.connect(self.stop)
        self.refresh()
        water = self.state.water()
        self.window.goal.setValue(water["goal"])
        self.window.serving.setValue(water["serving"])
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
        self.timer.start(1000)

    def stop(self):
        self.timer.stop()
        self.window.clear_reminder()
        self.window.hide()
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
            self.window.clear_reminder()
            self.window.hide()
        elif not blocked and self._temporary_hidden:
            self._temporary_hidden = False
            self.window._last_tick = time.monotonic()
            if self.state.data["enabled"]:
                self.window.set_expanded(False)
                self.window.show()
        if not self.window.isVisible():
            return  # 隐藏时不重建列表、不重绘内容、不发起网络请求
        screen = self.app.main_pet.screen() if self.app.main_pet is not None else QApplication.primaryScreen()
        placement_key = (screen, screen.availableGeometry()) if screen else None
        if placement_key != self._placement_key:
            self._placement_key = placement_key
            self.window.place()
        self.window.pulse()
        if self.window.expanded and time.monotonic() - self._last_refresh >= 10:
            self.refresh()

    def refresh(self):
        self._last_refresh = time.monotonic()
        rows = []
        # 直接读取原列表；不将旧 done 状态擅自反向迁移。
        for item in self.app._rem_extras().get("todos") or []:
            status = "已提醒/完成" if item.get("done") else (
                "已停用" if not item.get("enabled", True) else "待提醒")
            deadline = item.get("snoozed_until") or item.get("due") or 0
            try:
                stamp = datetime.datetime.fromtimestamp(deadline).strftime("%m-%d %H:%M") if deadline else "未设时间"
            except (ValueError, TypeError, OSError, OverflowError):
                stamp = "时间无效"
            rows.append("%s · %s\n%s" % (stamp, status, item.get("text") or ""))
        snapshot = tuple(rows)
        if snapshot != self._todo_snapshot:
            self._todo_snapshot = snapshot
            self.window.todos.clear()
            self.window.todos.addItems(rows or ["没有待办。原列表与编辑入口仍保留。"])
        water = self.state.water()
        self.window.water_value.setText("%d / %d ml" % (water["total"], water["goal"]))
        self.window.drink_button.setText("记录 %d ml" % water["serving"])
        self.window.undo_button.setEnabled(water["last"] > 0)
        self.window.health.setText("\n\n".join(
            "%s：%s · 每 %d 分钟" % (title, "开启" if self.app._rem_on(kind) else "关闭",
                                    self.app._rem_minutes(kind))
            for kind, title in (("water", "喝水"), ("stand", "起身"), ("eyes", "护眼"))))
        self.window.header.setText("大肥鱼 · %s" % (
            REMIND_TITLES.get(self.window.reminder["kind"], "提醒") if self.window.reminder
            else "待办 %d · 饮水 %d ml" % (len(rows), water["total"])))

    def drink(self, undo=False):
        try:
            self.state.drink(undo)
            self.refresh()
        except OSError as error:
            self.window.water_hint.setText("记录保存失败，请重试。")
            log("[灵动岛] 饮水保存失败：%s" % mask_secrets(str(error)))

    def save_water_options(self):
        try:
            self.state.set_water_options(self.window.goal.value(), self.window.serving.value())
            self.window.water_hint.setText("饮水设置已保存；提醒间隔仍由桌宠管理。")
            self.refresh()
        except OSError:
            self.window.water_hint.setText("设置保存失败，请重试。")

    def deliver(self, ctx):
        if not self.state.data["enabled"] or ctx["kind"] not in ISLAND_KINDS:
            return None  # 没启用/未选种类：继续原气泡
        if self.app._capture_hidden or TEST_MODE:
            return False
        return self.window.show_reminder(ctx)

    def respond(self, action):
        ctx = self.window.reminder
        if ctx is None:
            return
        self.window.clear_reminder()
        if action == "know":
            self.app.acknowledge_reminder(ctx["kind"], ctx.get("todo_id"), ctx.get("schedule_id"))
        else:
            self.app.snooze_reminder(ctx["kind"], ctx.get("todo_id"), ctx.get("schedule_id"))
        self.window.set_expanded(False)
        self.refresh()

    def query_weather(self):
        if TEST_MODE:
            return
        self.window.weather_button.setEnabled(False)
        self.window.weather.setText("正在查询天气…")
        def done(text):
            self.window.weather.setText(mask_secrets(text))
            self.window.weather_button.setEnabled(True)
        try:
            self.app._get_weather(on_done=done)
        except Exception:
            done("查询未能启动，请重试。")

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
