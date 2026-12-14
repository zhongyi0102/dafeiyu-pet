"""桌宠内置信息岛。借鉴岛仔交互边界，未复制其代码或素材。

只负责显示与用户操作；原提醒队列/冷却/静默/记账仍由 PetApp 管理。
"""
import datetime
import re
import time

from PySide6.QtCore import (Qt, QTimer, QRect, QRectF, QPoint, QVariantAnimation, QCoreApplication,
                            QEasingCurve, QEvent)
from PySide6.QtGui import (QColor, QPainter, QPainterPath, QRegion, QCursor, QFont)
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
                               QLabel, QTabWidget, QFrame,
                               QApplication, QScrollArea, QLayout, QSizePolicy)

from petcore.consts import (CHAT_FONT_FAMILY, REMIND_TITLES, REMIND_BUBBLE_HOLD,
                            TEST_MODE)
from petcore.island_theme import THEMES, theme_key, theme_stylesheet
from petcore.island_layout import placement, offset_for_delta
from petcore import ui_style
from petcore.bluetooth_service import MAX_DEVICES


ISLAND_KINDS = frozenset(("todo", "water", "stand", "eyes"))
POSITION_HOLD_MS = 500
TODO_PANEL_WIDTH = 720  # 仅待办展开页；Qt逻辑像素，沿用岛自身显示比例。
from petcore.island_todo_table import (  # noqa: F401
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
        self._open_position = None
        self._position_gesture = None
        self._position_hold = QTimer(self)
        self._position_hold.setSingleShot(True)
        self._position_hold.setTimerType(Qt.TimerType.PreciseTimer)
        self._position_hold.setInterval(POSITION_HOLD_MS)
        self._position_hold.timeout.connect(self._arm_position_gesture)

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

    def _build_header(self, root):
        """顶部按钮：点击展开/收起，长按后沿边拖动。"""
        self.header = QPushButton("大肥鱼 · 提醒与日常")
        self.header.setObjectName("IslandHeader")
        self.header.setFixedHeight(44)
        self.header.setAccessibleName("展开或收起大肥鱼灵动岛")
        self.header.clicked.connect(self.toggle)
        self.header.installEventFilter(self)
        self.installEventFilter(self)
        root.addWidget(self.header)

    def _build_body(self, root):
        """提醒卡 + 四个页面容器。"""
        self.body = QWidget()
        self.body.setMinimumWidth(0)
        content = QVBoxLayout(self.body)
        content.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(8)
        content.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._build_alert(content)
        self.tabs = QTabWidget()
        self.tabs.setStyleSheet("QStackedWidget { background: transparent; }")
        self.tabs.setMinimumWidth(0)
        self.tabs.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        content.addWidget(self.tabs)
        self._build_todo_page()
        self._build_health_page()
        self._build_weather_page()
        self._build_bluetooth_page()
        self._build_music_page()
        self.tabs.currentChanged.connect(self._on_tab_changed)

    def _build_alert(self, content):
        """提醒卡：标题 + 可滚动正文 + 知道了/稍后再提醒。"""
        owner = self.owner
        self.alert = QFrame()
        self.alert.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        alert_layout = QVBoxLayout(self.alert)
        alert_layout.setContentsMargins(0, 0, 0, 8)
        self.alert_title = QLabel()
        self.alert_title.setTextFormat(Qt.TextFormat.PlainText)
        self.alert_title.setProperty("islandTone", "accent")
        self.alert_title.setProperty("islandEmphasis", True)
        self.alert_text = QLabel()
        self.alert_text.setTextFormat(Qt.TextFormat.PlainText)
        self.alert_text.setWordWrap(True)
        self.alert_text.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.alert_scroll = QScrollArea()
        self.alert_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.alert_scroll.setWidgetResizable(False)
        self.alert_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.alert_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.alert_scroll.setStyleSheet(ui_style.SCROLL_FLAT)
        self.alert_scroll.setAccessibleName("提醒正文，可滚动阅读完整内容")
        self.alert_scroll.setWidget(self.alert_text)
        self.alert_scroll.viewport().setAutoFillBackground(False)
        alert_layout.addWidget(self.alert_title)
        alert_layout.addWidget(self.alert_scroll)
        buttons = QHBoxLayout()
        self.know = self.button("知道了", lambda: owner.respond("know"), buttons)
        self.later = self.button("稍后再提醒", lambda: owner.respond("snooze"), buttons)
        alert_layout.addLayout(buttons)
        content.addWidget(self.alert)
        self.alert.hide()

    def _build_todo_page(self):
        """待办页：表格 + 添加/全部待办按钮 + 空态提示。"""
        owner = self.owner
        self.todos = IslandTodoTable(self.theme)
        self.todo_delegate = self.todos.delegate
        self.todo_page, layout = self.page("待办")
        self.todo_count = self.hint("待处理", layout)
        self.todo_count.setProperty("islandTone", "primary")
        self.todo_count.setProperty("islandEmphasis", True)
        self.todo_status = self.hint("", layout)
        self.todo_status.setTextFormat(Qt.TextFormat.PlainText)
        self.todo_status.setAccessibleName("待办提醒暂停原因")
        self.todo_status.hide()
        layout.addWidget(self.todos)
        self.todo_empty = self.hint("暂无待处理事项\n添加一条待办，提醒时间会显示在这里。", layout)
        self.todo_actions = QWidget()
        row = QHBoxLayout(self.todo_actions)
        row.setContentsMargins(0, 0, 0, 0)
        self.todo_add = self.button("添加待办", owner.add_todo, row)
        self.todo_add.setObjectName("IslandTodoAdd")
        self.todo_all = self.button("全部待办", owner.open_todo_manager, row)
        layout.addWidget(self.todo_actions)
        self.todo_hint = self.hint("点击事项，在桌宠中编辑。", layout)
        self.todo_hint.hide()
        self.todos.setToolTip("单击事项或用方向键选择后按 Enter，在桌宠中编辑。")
        self.todos.itemClicked.connect(owner.edit_todo)
        self.todos.itemActivated.connect(owner.edit_todo)

    def _build_health_page(self):
        """健康页：喝水/起身/护眼三行 + 共同暂停原因 + 提醒设置入口。"""
        owner = self.owner
        self.health_page, layout = self.page("健康")
        self.health_reason = self.hint("", layout)
        self.health_reason.setProperty("islandTone", "accent")
        self.health_reason.setProperty("islandSmall", True)
        self.health_reason.setAccessibleName("健康提醒共同暂停原因")
        self.health_reason.hide()
        self.health_labels = {}
        self.health_intervals = {}
        for index, kind in enumerate(("water", "stand", "eyes")):
            if index:
                self.divider(layout)
            row = QWidget()
            body = QVBoxLayout(row)
            body.setContentsMargins(0, 4, 0, 4)
            body.setSpacing(4)
            heading = QHBoxLayout()
            primary = self.hint("", heading)
            primary.setObjectName("IslandHealthPrimary")
            primary.setTextFormat(Qt.TextFormat.RichText)
            primary.setProperty("islandTone", "primary")
            primary.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
            interval = self.hint("", heading)
            interval.setProperty("islandSmall", True)
            interval.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            body.addLayout(heading)
            secondary = self.hint("", body)
            secondary.setProperty("islandSmall", True)
            self.health_labels[kind] = (primary, secondary)
            self.health_intervals[kind] = interval
            layout.addWidget(row)
        self.health_settings = self.button("提醒设置", lambda: owner.app.open_settings("reminder"), layout)
        self.health_settings.setToolTip("在桌宠设置中调整喝水、起身、护眼提醒与免打扰。")

    def _build_weather_page(self):
        """天气页：当前天气 + 7 行预建预报 + 刷新/城市设置。"""
        owner = self.owner
        self.weather_page, layout = self.page("天气")
        current = QHBoxLayout()
        description = QVBoxLayout()
        description.setSpacing(4)
        self.weather_city = self.hint("", description)
        self.weather_city.setObjectName("IslandWeatherCity")
        self.weather_city.setProperty("islandTone", "primary")
        self.weather = self.hint("暂无天气数据", description)
        self.weather.setProperty("islandSmall", True)
        current.addLayout(description, 1)
        self.weather_temperature = self.hint("", current)
        self.weather_temperature.setTextFormat(Qt.TextFormat.RichText)
        self.weather_temperature.setObjectName("IslandReading")
        self.weather_temperature.setProperty("islandTone", "primary")
        self.weather_temperature.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.weather_temperature.hide()
        layout.addLayout(current)
        self.weather_extra = self.hint("", layout)
        self.weather_extra.setProperty("islandSmall", True)
        self.weather_extra.hide()
        # 预报是显示行，不是第二层滚动列表；预建上限行以复用原缩放基准。
        self.forecast = QWidget()
        self.forecast.setAccessibleName("天气预报，接口实际返回天数")
        forecast_layout = QVBoxLayout(self.forecast)
        forecast_layout.setContentsMargins(0, 0, 0, 0)
        forecast_layout.setSpacing(0)
        self.forecast_rows = []
        for _index in range(7):
            row = QWidget()
            body = QVBoxLayout(row)
            body.setContentsMargins(0, 0, 0, 0)
            self.divider(body)
            line = QHBoxLayout()
            line.setContentsMargins(0, 4, 0, 4)
            dates = QVBoxLayout()
            dates.setSpacing(4)
            day = self.hint("", dates)
            day.setProperty("islandTone", "primary")
            day.setProperty("islandEmphasis", True)
            date = self.hint("", dates)
            date.setProperty("islandSmall", True)
            line.addLayout(dates)
            conditions = QVBoxLayout()
            conditions.setSpacing(4)
            condition = self.hint("", conditions)
            condition.setProperty("islandTone", "primary")
            rain = self.hint("", conditions)
            rain.setProperty("islandSmall", True)
            line.addLayout(conditions, 1)
            temperature = self.hint("", line)
            temperature.setObjectName("IslandForecastRange")
            temperature.setProperty("islandTone", "primary")
            temperature.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            body.addLayout(line)
            forecast_layout.addWidget(row)
            row.hide()
            self.forecast_rows.append((row, day, date, condition, rain, temperature))
        layout.addWidget(self.forecast)
        self.forecast.hide()
        self.forecast_empty = self.hint("", layout)
        self.forecast_empty.setProperty("islandSmall", True)
        self.forecast_empty.hide()
        query = QHBoxLayout()
        self.weather_status = self.hint("尚未查询 · wttr.in", query)
        self.weather_status.setProperty("islandSmall", True)
        query.setStretch(0, 1)
        self.weather_button = self.button("刷新", owner.weather_action, query)
        self.weather_button.setAccessibleName("刷新天气")
        self.weather_settings = self.button("城市设置", owner.open_weather_settings, query)
        self.weather_settings.setAccessibleName("在桌宠中设置天气城市")
        self.weather_settings.setToolTip("进入桌宠设置 → 通用 → 设置城市。")
        layout.addLayout(query)
        self.weather_message = self.hint("", layout)
        self.weather_message.setProperty("islandSmall", True)
        self.weather_message.setProperty("islandTone", "accent")
        self.weather_message.hide()

    def _build_bluetooth_page(self):
        """蓝牙页：预建设备行 + 刷新/蓝牙设置。"""
        owner = self.owner
        self.bluetooth_page, layout = self.page("蓝牙")
        self.bluetooth_count = self.hint("已连接设备", layout)
        self.bluetooth_count.setProperty("islandTone", "primary")
        self.bluetooth_count.setProperty("islandEmphasis", True)
        self.bluetooth_empty = self.hint("打开此页后读取已连接设备。", layout)
        self.bluetooth_rows = []
        for _index in range(MAX_DEVICES):
            row = QWidget()
            body = QVBoxLayout(row)
            body.setContentsMargins(0, 0, 0, 0)
            self.divider(body)
            line = QHBoxLayout()
            line.setContentsMargins(0, 4, 0, 4)
            description = QVBoxLayout()
            description.setSpacing(4)
            name = self.hint("", description)
            name.setObjectName("IslandBluetoothName")
            name.setProperty("islandTone", "primary")
            connection = self.hint("已连接", description)
            connection.setProperty("islandSmall", True)
            line.addLayout(description, 1)
            battery = self.hint("", line)
            battery.setObjectName("IslandBluetoothBattery")
            battery.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            battery.setProperty("islandTone", "primary")
            body.addLayout(line)
            layout.addWidget(row)
            row.hide()
            self.bluetooth_rows.append((row, name, connection, battery))
        self.bluetooth_status = self.hint("尚未读取", layout)
        self.bluetooth_status.setProperty("islandSmall", True)
        actions = QHBoxLayout()
        self.bluetooth_button = self.button("刷新", owner.query_bluetooth, actions)
        self.bluetooth_button.setAccessibleName("刷新已连接蓝牙设备状态")
        self.bluetooth_settings = self.button("蓝牙设置", owner.open_bluetooth_settings, actions)
        self.bluetooth_settings.setToolTip("打开 Windows 蓝牙设置；配对和连接由系统负责。")
        layout.addLayout(actions)

    def _build_music_page(self):
        """歌单页：播放/管理已翻唱曲库。"""
        from petcore.island_music import IslandMusicPage
        self.music_page = IslandMusicPage(self)
        self.music_page.playback_changed.connect(self._on_music_playback_changed)
        self.tabs.addTab(self.music_page, "歌单")

    def _on_music_playback_changed(self, title: str):
        try:
            if title:
                self.header.setText("🎵 正在播：%s" % title)
            else:
                self.header.setText(self._header_summary)
            app = getattr(getattr(self, "controller", None), "app", None)
            if app is not None and hasattr(app, "notify_music_changed"):
                app.notify_music_changed(title)
        except Exception:
            pass

    def _build_scroll(self, root):
        """页面滚动容器：滚动位置记忆 + 岛内控件事件观察。"""
        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setStyleSheet(ui_style.SCROLL_FLAT)
        self.scroll.setWidget(self.body)
        self.scroll.viewport().installEventFilter(self)
        for bar in (self.scroll.horizontalScrollBar(), self.scroll.verticalScrollBar()):
            bar.sliderMoved.connect(self._reminder_scroll_changed)
            bar.actionTriggered.connect(self._reminder_scroll_changed)
            bar.valueChanged.connect(self._remember_page_scroll)
        self._scroll_page = self.tabs.currentWidget()
        self.body.setAutoFillBackground(False)
        self.scroll.viewport().setAutoFillBackground(False)
        root.addWidget(self.scroll)
        self.scroll.hide()
        # 仅观察岛内原控件；提醒按钮不算转去操作其他功能，不劫持输入。
        for widget in self.body.findChildren(QWidget):
            widget.installEventFilter(self)

    def _build_fade(self):
        """展开/收起的淡入动画。"""
        self.fade = QVariantAnimation(self)
        self.fade.setDuration(200)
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
        self.header.setVisible(not minimal)
        self.header.setFixedHeight(round((120 if side else 44) * scale))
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
            area = _screen_area(self._screen)
            x, y, w, h = placement((area.x(), area.y(), area.width(), area.height()),
                                   self.owner.state.data["display"], minimal=True)
            return x <= cursor.x() < x + w and y <= cursor.y() < y + h
        return False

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
        self.todo_delegate.theme = self.theme
        self._base_qss = theme_stylesheet(self.theme, CHAT_FONT_FAMILY)
        self._apply_style_scale(self._scale or 1)
        self.todos.viewport().update()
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

    def _pet_gentle_alert(self, text):
        """桌宠轻提醒出口：严格受免打扰与 TEST_MODE 保护，语音自动播开启时顺口念一句。"""
        app = getattr(getattr(self, "owner", None), "app", None) or getattr(self, "app", None)
        if app is None or not text:
            return
        try:
            if getattr(app, "_app_runtime", {}).get("TEST_MODE"):
                return
            in_dnd = getattr(app, "_in_dnd", None)
            if callable(in_dnd) and in_dnd():
                return
            if hasattr(app, "say_main"):
                app.say_main(text)
            vcfg = app.voice_cfg() if hasattr(app, "voice_cfg") else {}
            cw = getattr(app, "chat_window", None) or getattr(app, "chat_win", None)
            covering = bool(cw is not None and getattr(cw, "_cover_session_id", None))
            if vcfg.get("enabled") and vcfg.get("chat_voice_autoplay", True) and not covering:
                if hasattr(app, "speak_voice"):
                    app.speak_voice(text)
        except Exception:
            pass

    def _maybe_alert_low_battery(self, devices):
        """蓝牙设备电量 <= 15% 时通过桌宠轻提醒（单设备 2 小时冷却，不刷屏）。"""
        if not devices:
            return
        import time as _t
        now = _t.time()
        hist = getattr(self, "_bt_alert_ts", None)
        if hist is None:
            hist = {}
            self._bt_alert_ts = hist
        for dev in devices:
            pct = dev.get("battery")
            name = (dev.get("name") or "").strip()
            if pct is None or not name:
                continue
            try:
                pct = int(pct)
            except Exception:
                continue
            if 0 < pct <= 15 and (now - hist.get(name, 0.0)) >= 7200.0:
                hist[name] = now
                self._pet_gentle_alert("%s 电量只剩 %d%% 啦，记得充一下电哦～" % (name, pct))
                break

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
        area = _screen_area(self._screen)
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
        restoring = self._scroll_restoring
        self._scroll_restoring = True
        try:
            self.owner.refresh()
            self.place()
            self._restore_scroll((0, 0) if self.reminder else self._page_scroll.get(self._scroll_page, (0, 0)))
        finally:
            self._scroll_restoring = restoring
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
                self.set_expanded(False)
            event.accept()
            return
        super().keyPressEvent(event)

    def show_reminder(self, ctx):
        if (TEST_MODE or not self.isVisible() or self.reminder or self.minimal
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
        self.alert.hide()
        if self.expanded:
            self.place()
            self._restore_scroll(position)
            self._page_scroll[self.tabs.currentWidget()] = self._scroll_position()
        if had_reminder and refresh and self.isVisible():
            self.owner.refresh()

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
        super().resizeEvent(event)

    def hideEvent(self, event):
        self._cancel_position_gesture()
        self.fade.stop()
        self.setWindowOpacity(1.0)
        self.owner.sync_bluetooth()
        super().hideEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QColor(self.theme.border))
        painter.setBrush(QColor(self.theme.muted if self.minimal else self.theme.surface))
        radius = min(round((24 if self.expanded else 22) * (self._scale or 1)),
                     self.width() / 2, self.height() / 2)
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), radius, radius)


from petcore.island_controller import (  # noqa: F401
    IslandSignals, IslandController,
)
