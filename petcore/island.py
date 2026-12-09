"""桌宠内置信息岛。借鉴岛仔交互边界，未复制其代码或素材。

只负责显示与用户操作；原提醒队列/冷却/静默/记账仍由 PetApp 管理。
"""
import datetime
import html
import math
import re
import time

from PySide6.QtCore import (Qt, QTimer, QRect, QRectF, QPoint, QSize, QVariantAnimation, QCoreApplication,
                            QEasingCurve, Signal, QObject, QEvent, QUrl)
from PySide6.QtGui import (QColor, QPainter, QPainterPath, QRegion, QCursor, QFont,
                           QDesktopServices)
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
                               QLabel, QTabWidget, QTableWidget, QTableWidgetItem, QHeaderView, QFrame,
                               QApplication, QScrollArea, QLayout, QSizePolicy,
                               QStyledItemDelegate, QStyle)

from petcore.consts import (CHAT_FONT_FAMILY, REMIND_TITLES, REMIND_BUBBLE_HOLD,
                            TEST_MODE, APP_DIR, log, mask_secrets)
from petcore.island_state import IslandState
from petcore.island_theme import THEMES, theme_key, theme_stylesheet
from petcore.island_layout import placement, select_screen, screen_identity, offset_for_delta
from petcore.island_avoidance import WindowsAvoidance
from petcore.todo_manager import TodoManagerWindow, todo_rows, todo_state
from petcore import todo_events
from petcore import todo_render
from petcore import todo_text
from petcore.todo_model import reminder_entries
from petcore.weather_service import FRESH_SECONDS
from petcore import ui_style
from petcore.bluetooth_service import BluetoothService, MAX_DEVICES


ISLAND_KINDS = frozenset(("todo", "water", "stand", "eyes"))
POSITION_HOLD_MS = 500
TODO_DISPLAY_ROLE = Qt.ItemDataRole.UserRole + 1
TODO_PANEL_WIDTH = 720  # 仅待办展开页；Qt逻辑像素，沿用岛自身显示比例。


def _screen_area(screen):
    """该屏幕的可用工作区（逻辑坐标）。屏幕为 None 时返回主屏，仍无则空矩形。"""
    screen = screen or QApplication.primaryScreen()
    return screen.availableGeometry() if screen else QRect()


def todo_display_fields(row, now=None):
    """四列只投影保存的区间与实际提醒；不解析正文或生成重复周期。"""
    repeat = todo_text.repeat_label(row.get("repeat"))
    event_time, event_full = "未设置", "未设置事件区间（旧待办）"
    alarms = []
    try:
        state = todo_state(row, now)
        if todo_events.is_event(row):
            if (row.get("todo_version") != todo_events.VERSION or row.get("event_error")
                    or not row.get("alarm_instances")):
                raise ValueError("无效事件版本")
            ranges = todo_events.calendar_ranges(row)
            if ranges:
                # 尚未确认的旧实例会与下一周期并存。区间必须对应优先展示的
                # 实际待触发提醒；延后可跨日，不能由提醒日期反推事件日期。
                pending = todo_events.pending(row)
                selected_cycle = pending[0]["cycle"] if pending else ranges[0][0]
                _cycle, start, end = next((value for value in ranges if value[0] == selected_cycle), ranges[0])
                first, last = (datetime.datetime.fromtimestamp(value) for value in (start, end))
                event_full = "\n".join(todo_text.stamp(datetime.datetime.fromtimestamp(begin))
                                       + " → " + todo_text.stamp(datetime.datetime.fromtimestamp(finish))
                                       for _cycle, begin, finish in ranges)
                # 同一天的日期与时刻分行显示；这是事件列专用排版，
                # 由 todo_text.stamp_two_line 统一（不能套 stamp()，会丢换行）。
                event_time = (todo_text.stamp_two_line(first) + "–" + last.strftime("%H:%M")
                              if first.date() == last.date() else
                              todo_text.stamp(first) + "\n→ " + todo_text.stamp(last))
            else:
                event_time = "暂无未完成周期"
                event_full = event_time
        # 送达待确认不冒充“下一次”；先展示真正待触发/已延后的提醒。
        alarms = reminder_entries(row)
        stamps = [(todo_text.stamp(datetime.datetime.fromtimestamp(at))
                   + (" · " + label if label else "")) for at, label in alarms]
        reminder_full = "\n".join(stamps) or "提醒已处理 · 事件未完成"
        reminder_time = "\n".join(stamps)
        if not stamps:
            reminder_time = "提醒已处理" if not row.get("done") else "事件已完成"
    except (ValueError, OverflowError, OSError, TypeError, KeyError):
        state = row.get("event_error") or "未设有效时间"
        reminder_time = reminder_full = "请在桌宠检查时间"
        if todo_events.is_event(row):
            event_time = event_full = "事件数据无效"
    return {"text": str(row.get("text") or "（无内容）"), "event_time": event_time,
            "reminder_time": reminder_time, "event_full": event_full,
            "reminder_full": reminder_full, "state": state, "repeat": repeat,
            "notify": todo_text.notify_label(row.get("notify"))}


class IslandTodoDelegate(QStyledItemDelegate):
    """每个单元格全文测量/绘制共用文档，长词也换行，不省略或缩字。"""
    def __init__(self, view, theme):
        super().__init__(view)
        self.view = view
        self.scale = 1.0
        self.theme = theme

    def _document(self, index, width):
        """真源在 todo_render.document_for_text；保留签名供 sizeHint/paint 调用。"""
        return todo_render.document_for_text(
            str(index.data(Qt.ItemDataRole.DisplayRole) or ""),
            round(13 * self.scale), width - round(16 * self.scale),
            bold=index.column() == 1, wrap_words=True)

    def sizeHint(self, option, index):
        width = self.view.columnWidth(index.column())
        height = math.ceil(self._document(index, width).size().height()) + round(16 * self.scale) + 1
        return QSize(1, max(round(48 * self.scale), height))

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(option.rect)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        focused = bool(option.state & QStyle.StateFlag.State_HasFocus)
        painter.fillRect(rect, QColor(self.theme.hover if hovered or selected else self.theme.control))
        painter.setPen(QColor(self.theme.border))
        painter.drawLine(rect.bottomLeft(), rect.bottomRight())
        if focused:
            painter.setPen(QColor(self.theme.accent))
            painter.drawRect(rect.adjusted(.5, .5, -.5, -.5))
        padding = round(8 * self.scale)
        painter.setClipRect(rect.adjusted(padding, padding, -padding, -padding))
        painter.translate(rect.left() + padding, rect.top() + padding)
        doc = self._document(index, rect.width())
        todo_render.draw_layout(painter, doc, 0, 0,
                                self.theme.text if index.column() <= 1 else self.theme.muted, True)
        painter.restore()


class IslandTodoTable(QTableWidget):
    """岛内只读四列表格；稳定ID存在每列，编辑仍交给原桌宠窗口。"""
    def __init__(self, theme):
        super().__init__(0, 4)
        self.setHorizontalHeaderLabels(("序号", "内容", "事件时间", "提醒时间"))
        self.setAccessibleName("最近三项待办：序号、内容、事件时间、提醒时间")
        self.setObjectName("IslandTodoPreview")
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setShowGrid(False)
        self.setSortingEnabled(False)
        self.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.setWordWrap(True)
        self.setMouseTracking(True)
        self.setVerticalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.verticalHeader().hide()
        header = self.horizontalHeader()
        header.setSectionsClickable(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setMinimumSectionSize(1)
        self.delegate = IslandTodoDelegate(self, theme)
        self.setItemDelegate(self.delegate)
        self._fitting = False

    def fill(self, displays):
        selected = self.currentItem()
        selected_id = selected.data(Qt.ItemDataRole.UserRole) if selected else None
        column = max(0, self.currentColumn())
        vertical, horizontal = self.verticalScrollBar().value(), self.horizontalScrollBar().value()
        blocked = self.blockSignals(True)
        try:
            self.clearContents()
            self.setRowCount(len(displays))
            for position, (todo_id, fields) in enumerate(displays):
                tip = (fields["text"] + "\n事件：" + fields["event_full"] + "\n提醒："
                       + fields["reminder_full"] + "\n" + fields["state"] + " · "
                       + fields["repeat"] + " · " + fields["notify"] + "\n点击在桌宠编辑")
                for col, value in enumerate((str(position + 1), fields["text"], fields["event_time"], fields["reminder_time"])):
                    entry = QTableWidgetItem(value)
                    entry.setData(Qt.ItemDataRole.UserRole, todo_id)
                    entry.setData(TODO_DISPLAY_ROLE, fields)
                    entry.setToolTip(tip)
                    entry.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                    self.setItem(position, col, entry)
                if todo_id == selected_id:
                    self.setCurrentCell(position, column)
            self.fit()
            self.verticalScrollBar().setValue(vertical)
            self.horizontalScrollBar().setValue(horizontal)
        finally:
            self.blockSignals(blocked)

    def fit(self, width=None):
        if self._fitting:
            return
        self._fitting = True
        try:
            scale = self.delegate.scale
            # 极窄工作区允许横滚，不能压缩表头/日期或改变用户字号。
            metrics = self.fontMetrics()
            widths = [max(round(base * scale), metrics.horizontalAdvance(label) + round(16 * scale))
                      for base, label in zip((42, 168, 204, 180), ("序号", "内容", "事件时间", "提醒时间"))]
            available = self.viewport().width() if width is None else max(1, width - self.verticalScrollBar().sizeHint().width())
            widths[1] += max(0, available - sum(widths))
            for column, size in enumerate(widths):
                self.setColumnWidth(column, size)
            for row in range(self.rowCount()):
                self.setRowHeight(row, max(self.sizeHintForIndex(self.model().index(row, col)).height()
                                          for col in range(4)))
            header = self.horizontalHeader()
            header.setFixedHeight(max(header.sizeHint().height(), metrics.height() + round(16 * scale)))
            horizontal = self.horizontalScrollBar().sizeHint().height() if sum(widths) > available else 0
            total = header.height() + sum(self.rowHeight(row) for row in range(self.rowCount())) + horizontal + 2
            self.setFixedHeight(max(header.height() + round(48 * scale) + horizontal,
                                    min(round(200 * scale), total)))
        finally:
            self._fitting = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()


def snooze_stamp(deadline):
    """真源在 todo_text.snooze；保留本名供岛内既有调用点使用。"""
    return todo_text.snooze(deadline)


class IslandSignals(QObject):
    display_changed = Signal()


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


class IslandController:
    def __init__(self, app):
        self.app = app
        self.state = IslandState(APP_DIR)
        self.signals = IslandSignals(app)
        self.bluetooth = BluetoothService(app, test_mode=TEST_MODE)
        self.window = IslandWindow(self)
        self.bluetooth.changed.connect(self._publish_bluetooth_state)
        self._todo_snapshot = None
        self._active_todo_count = 0
        self.todo_manager = None
        self._temporary_hidden = False
        self._placement_key = None
        self._last_refresh = 0.0
        self._weather_view_id = 0
        self._weather_city = None
        self._weather_busy_city = None
        self._responding = False
        self._reminder_feedback = ""
        self._reminder_feedback_until = 0.0
        self.avoidance = WindowsAvoidance()
        self.timer = QTimer(app)
        self.timer.timeout.connect(self.tick)
        QApplication.instance().aboutToQuit.connect(self.stop)
        QApplication.instance().aboutToQuit.connect(self.bluetooth.close)
        self._screens = []
        qt_app = QApplication.instance()
        qt_app.screenAdded.connect(self._screens_changed)
        qt_app.screenRemoved.connect(self._screens_changed)
        qt_app.primaryScreenChanged.connect(self._screens_changed)
        self._screens_changed()
        app.state.reminder_changed.connect(self._on_reminder_state_changed)
        app.state.todo_changed.connect(self._on_todo_state_changed)
        app.state.weather_changed.connect(self._on_weather_state_changed)
        app.state.bluetooth_changed.connect(self._on_bluetooth_state_changed)
        self._publish_bluetooth_state()
        self.refresh()
        self._on_weather_state_changed(app.state.snapshot("weather"))
        self.window.show_bluetooth(app.state.data("bluetooth"))
        if self.state.data["enabled"] and not TEST_MODE:
            self.start()

    @property
    def active(self):
        return bool(self.window.remind_text)

    @property
    def _editing(self):
        manager = self.todo_manager
        return manager is not None and manager.isVisible() and manager.form.dirty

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
        self._placement_key = (screen, _screen_area(screen)) if screen else None
        self.signals.display_changed.emit()

    def set_display_options(self, changes):
        try:
            self.state.set_display(changes)
        except OSError:
            log("[灵动岛] 显示设置保存失败，状态未改变")
            return False
        self._display_geometry_changed()
        return True

    def set_theme(self, value):
        try:
            self.state.set_theme(value)
        except OSError:
            log("[灵动岛] 主题保存失败，状态未改变")
            return False
        self.window.apply_theme()
        self.signals.display_changed.emit()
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
        area = _screen_area(screen)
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
        self._placement_key = (screen, _screen_area(screen)) if screen else None
        self.window.show()
        self.app.apply_capture_exclude(self.window)
        self._sync_avoidance()
        self.timer.start(1000)

    def stop(self):
        self.bluetooth.pause()
        self.timer.stop()
        if hasattr(self.window, "music_page"):
            self.window.music_page.stop_playback()
        self.window.hide()
        self.window.clear_reminder(refresh=False)
        self.window.set_avoiding(False)
        self._temporary_hidden = False

    def refresh_music(self):
        """翻唱完成或外部更新后刷新灵动岛歌单页。"""
        try:
            if hasattr(self.window, "music_page"):
                self.window.music_page.refresh()
        except Exception:
            pass

    def play_track(self, track_id_or_path: str) -> bool:
        """供聊天秒播调用：在灵动岛歌单中播放指定曲目。"""
        try:
            if hasattr(self.window, "music_page"):
                return bool(self.window.music_page.play_track(track_id_or_path))
        except Exception:
            pass
        return False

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
        placement_key = (screen, _screen_area(screen)) if screen else None
        if placement_key != self._placement_key:
            self._placement_key = placement_key
            self.window.place()
        self._sync_avoidance()
        self.window.pulse()
        self.sync_bluetooth()
        if self.window.expanded and time.monotonic() - self._last_refresh >= 10:
            self.refresh()

    def selected_todo(self):
        selected = self.window.todos.currentItem()
        if selected is None:
            return None
        todo_id = selected.data(Qt.ItemDataRole.UserRole)
        return next((item for item in self.app.state.data("todo").get("todos") or ()
                     if item.get("id") == todo_id), None)

    def add_todo(self):
        return self.open_todo_manager(new=True)

    def edit_todo(self, entry=None):
        todo_id = entry.data(Qt.ItemDataRole.UserRole) if entry is not None else None
        item = self.selected_todo() if todo_id is None else next(
            (item for item in self.app.state.data("todo").get("todos") or ()
             if item.get("id") == todo_id), None)
        if item is not None:
            return self.open_todo_manager(item["id"])

    def open_todo_manager(self, todo_id=None, *, new=False, kind="todo"):
        if self.todo_manager is None:
            self.todo_manager = TodoManagerWindow(self.app)
        return self.todo_manager.present(todo_id, new=new, kind=kind)

    def sync_todo_capture(self, hidden):
        if self.todo_manager is not None:
            self.todo_manager.sync_capture(hidden)

    def refresh(self):
        """对外门面：全量刷新（tick、初始加载、城市与状态变化共用）。"""
        self._last_refresh = time.monotonic()
        self._refresh_weather_domain()
        todo_changed = self._refresh_todo_domain()
        health_changed, todo_side_changed = self._refresh_health_domain()
        self._refresh_header_and_place(todo_changed or todo_side_changed, health_changed)

    def _refresh_weather_domain(self):
        """天气域：只在城市变了时同步缓存，不额外查询。"""
        city = self.weather_city()
        if city != self._weather_city:
            self.show_weather(self.app.state.data("weather").get("snapshot"), "缓存")

    def _refresh_todo_domain(self):
        """待办域：投影 + 快照 diff + 控件显隐/计数文案。返回列表是否变化。"""
        pending = todo_rows(self.app.state.data("todo").get("todos") or (), "pending")
        active_todos = len(pending)
        self._active_todo_count = active_todos
        rows = pending[:3]
        now = time.time()
        displays = [(row.get("id"), todo_display_fields(row, now)) for row in rows]
        snapshot = tuple((todo_id, tuple(fields.items())) for todo_id, fields in displays)
        changed = snapshot != self._todo_snapshot
        if changed:
            self._todo_snapshot = snapshot
            self.window.todos.fill(displays)
        self.window.todos.setVisible(bool(rows))
        self.window.todo_empty.setVisible(not rows)
        self.window.todo_count.setVisible(bool(rows))
        self.window.todo_hint.hide()
        self.window.todo_count.setText("待处理 %d 项%s" % (
            active_todos, " · 显示最近3项" if active_todos > 3 else ""))
        return changed

    def _refresh_health_domain(self):
        """健康域：健康状态 + 待办暂缓文案。返回 (健康是否变化, 待办侧文案是否变化)。"""
        health_before = self.window.health_display_snapshot()
        todo_status_before = self.window.todo_status.text()
        self._refresh_health_status()
        todo_changed = todo_status_before != self.window.todo_status.text()
        health_changed = health_before != self.window.health_display_snapshot()
        return health_changed, todo_changed

    def _refresh_header_and_place(self, todo_changed=False, health_changed=False):
        """页头文案 + 当前页变化时重算放置。"""
        active_todos = self._active_todo_count
        self.window.set_header_summary("大肥鱼 · %s" % (
            REMIND_TITLES.get(self.window.reminder["kind"], "提醒") if self.window.reminder
            else self._reminder_feedback if time.monotonic() < self._reminder_feedback_until
            else "待办 %d · 健康提醒" % active_todos))
        page = self.window.tabs.currentWidget()
        page_changed = (todo_changed if page is self.window.todo_page
                        else health_changed if page is self.window.health_page else False)
        if page_changed and self.window.expanded and self.window._position_gesture is None:
            self.window.place()

    def _on_reminder_state_changed(self, _snapshot):
        if self.window.isVisible():
            # 只更新提醒领域（健康 + 待办暂缓文案），不重算天气或待办投影，不触发网络查询。
            health_changed, todo_side_changed = self._refresh_health_domain()
            self._refresh_header_and_place(todo_side_changed, health_changed)

    def _on_todo_state_changed(self, _snapshot):
        if self.window.isVisible():
            # 只更新待办投影，不覆盖桌宠中的编辑草稿，也不重算健康与天气。
            todo_changed = self._refresh_todo_domain()
            self._refresh_header_and_place(todo_changed, False)

    def _refresh_health_status(self):
        status = self.app.state.data("reminder")
        reasons = [status["health"][kind]["reason"] for kind in ("water", "stand", "eyes")]
        common_reasons = {"提醒总开关关闭", "免打扰时段中", "截图期间暂停显示", "锁屏",
                          "空闲/离开", "全屏/演示模式", "提醒编辑中", "已有提醒显示中",
                          "翻唱中", "语音播放中", "聊天输入中", "全局静默中",
                          "启动保护中", "等待当前提醒间隔结束"}
        health_reminder = self.window.reminder and self.window.reminder["kind"] in ("water", "stand", "eyes")
        shared = reasons[0] if len(set(reasons)) == 1 and reasons[0] in common_reasons and not health_reminder else ""
        self.window.health_reason.setText(shared + " · 健康提醒暂停" if shared else "")
        self.window.health_reason.setVisible(bool(shared))
        minutes = int(status.get("snooze_minutes") or self.app.reminder_snooze_minutes())
        self.window.later.setText("稍后 %d 分钟" % minutes)
        self.window.later.setAccessibleName("稍后 %d 分钟再提醒" % minutes)
        self.window.later.setToolTip("延后本次提醒；到时仍遵守免打扰、每日上限和原队列规则。")
        if self.window.reminder and self.window.reminder.get("test"):
            self.window.later.setText("关闭测试（不延后）")
            self.window.later.setAccessibleName("关闭测试，不修改延后时间")
            self.window.later.setToolTip("仅关闭预览；Esc 也不会延后正式提醒。")
        for kind, title in (("water", "喝水"), ("stand", "起身"), ("eyes", "护眼")):
            value = status["health"][kind]
            state = {"本类提醒关闭": "已关闭", "提醒间隔尚未到时": "等待下次提醒",
                     "等待当前提醒间隔结束": "等待提醒间隔", "本次延后尚未到时": "已延后",
                     "等待原队列重试": "暂缓，等待重试"}.get(value["reason"], value["reason"])
            state = state or "已开启 · 按规则提醒"
            if shared:
                state = "已关闭" if shared == "提醒总开关关闭" else "已暂停"
            if self.window.reminder and self.window.reminder["kind"] == kind:
                state = "正在提醒"
            interval = self.window.health_intervals[kind]
            interval.setText("每 %d 分钟" % value["minutes"])
            interval.setAccessibleName(title + "提醒间隔 · " + interval.text())
            metrics = "今日显示 %d / %d · 已确认 %d" % (
                value["shown"], value["cap"], value["confirmed"])
            detail = ""
            if value["snoozed_until"]:
                if value["snoozed_until"] <= time.time():
                    detail = "延后已到时间，等待规则允许"
                    if not value["reason"]:
                        state = "延后已到时间，等待提醒"
                else:
                    detail = "延后至 %s" % snooze_stamp(value["snoozed_until"])
            primary, secondary = self.window.health_labels[kind]
            primary.setText('<b>%s</b>　<span style="font-size: %dpx;">%s</span>' % (
                html.escape(title), round(12 * (self.window._scale or 1)), html.escape(state)))
            primary.setAccessibleName(title + "提醒 · " + state)
            secondary.setText(metrics + ("\n" + detail if detail else ""))
            secondary.setAccessibleName(secondary.text())
            explanation = title + "提醒 · " + state + "\n" + interval.text() + "\n" + secondary.text()
            primary.setToolTip(explanation)
            secondary.setToolTip("今日显示为实际送达次数/每日上限；确认只表示收到，不代表完成健康活动。")
        todo_reason = ("提醒总开关关闭" if not status["enabled"] else
                       "待办提醒关闭" if not status["todo_on"] else status["pause_reason"])
        self.window.todo_status.setText("暂缓提醒：" + todo_reason if todo_reason else "")
        self.window.todo_status.setVisible(bool(todo_reason))
        self.window.todo_status.setAccessibleDescription(self.window.todo_status.text())
        self.window.todos.setToolTip("单击事项或用方向键选择后按 Enter，在桌宠中编辑。")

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
            saved = operation(ctx["kind"], ctx.get("todo_id"), ctx.get("schedule_id"),
                              todo_delivery=ctx.get("todo_delivery"))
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
            deadline = self.app.reminder_snoozed_until(ctx["kind"], ctx.get("todo_id"), ctx.get("schedule_id"),
                                                     todo_delivery=ctx.get("todo_delivery"))
            message = "已延后至 %s" % snooze_stamp(deadline) if deadline else "本次提醒已延后"
        else:
            message = "本次提醒已确认" if ctx.get("todo_delivery") else (
                "本次待办已确认完成" if ctx["kind"] == "todo" else "本次提醒已确认")
        self._reminder_feedback = message
        self._reminder_feedback_until = time.monotonic() + 3.0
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

    def weather_city(self):
        return str(self.app.state.data("weather").get("city") or "").strip()

    def _on_weather_state_changed(self, snapshot):
        self.show_weather(snapshot.data.get("snapshot"), "缓存")

    def weather_action(self):
        if not self.weather_city():
            return self.open_weather_settings()
        self.query_weather()

    def open_weather_settings(self):
        result = self.app.open_weather_settings()
        self.refresh()  # 原城市对话框保存/取消后立即同步，不额外查询天气。
        return result

    def query_weather(self):
        city = self.weather_city()
        if not city:
            return self.weather_action()
        if self._weather_busy_city == city:
            return
        if TEST_MODE:
            return
        if city != self._weather_city:
            self.show_weather(self.app.state.data("weather").get("snapshot"), "缓存")
        self._weather_busy_city = city
        self.window.weather_button.setEnabled(False)
        self.window.weather_button.setText("查询中…")
        self.window.weather_message.setText("正在查询天气…")
        self.window.weather_message.show()
        self.window.fit_data_page(self.window.weather_page)
        self._weather_view_id += 1
        request_id = self._weather_view_id
        def done(snapshot, message):
            if request_id != self._weather_view_id:
                return
            self._weather_busy_city = None
            if city != self.weather_city():
                snapshot = self.app.state.data("weather").get("snapshot")
                message = "城市已改变，请刷新"
            self.show_weather(snapshot, message)
        try:
            self.app._weather_service.request(city, done, force=True)
        except Exception:
            done(self.app.state.data("weather").get("snapshot"), "查询未能启动，请重试。")

    def _maybe_alert_severe_weather(self, snapshot):
        """恶劣天气或极端温度时通过桌宠轻提醒（同一预警 6 小时冷却，受免打扰保护）。"""
        if not isinstance(snapshot, dict):
            return
        desc = str(snapshot.get("description") or "")
        city = str(snapshot.get("city") or "")
        temp = snapshot.get("temperature")
        severe_words = ("暴雨", "雷暴", "台风", "暴雪", "冰雹", "沙尘暴", "大雾", "冻雨")
        hit = next((w for w in severe_words if w in desc), "")
        msg = ""
        tag = ""
        if hit:
            tag = hit
            msg = "%s外面%s呢，出门一定要带好伞注意安全哦～" % (city, desc)
        elif temp is not None:
            try:
                tv = float(temp)
                if tv <= 2.0:
                    tag = "cold"
                    msg = "%s今天只有 %g°C，好冷哦，多穿点别冻着啦～" % (city, tv)
                elif tv >= 37.0:
                    tag = "hot"
                    msg = "%s今天高达 %g°C，出门注意防晒多喝水呀～" % (city, tv)
            except Exception:
                pass
        if not msg:
            return
        import time as _t
        now = _t.time()
        hist = getattr(self, "_weather_alert_ts", None)
        if hist is None:
            hist = {}
            self._weather_alert_ts = hist
        key = (city, tag)
        if (now - hist.get(key, 0.0)) < 21600.0:
            return
        hist[key] = now
        w = getattr(self, "window", None)
        if w is not None and hasattr(w, "_pet_gentle_alert"):
            w._pet_gentle_alert(msg)

    def show_weather(self, snapshot, message=""):
        city = self.weather_city()
        if city != self._weather_city:
            self._weather_view_id += 1
            self._weather_busy_city = None
        self._weather_city = city
        # 换城市后只使用对应缓存，不能把上一个城市温度当作新城市展示。
        if snapshot is not None and snapshot.get("city") != city:
            snapshot = self.app.state.data("weather").get("snapshot")
        if not city:
            snapshot, message = None, ""
        window = self.window
        window.weather_button.setText("设置城市" if not city else "查询中…" if self._weather_busy_city else "刷新")
        window.weather_button.setAccessibleName("在桌宠中设置天气城市" if not city else "刷新天气")
        window.weather_button.setEnabled(not self._weather_busy_city)
        window.weather_settings.setVisible(bool(city))
        for row, *_labels in window.forecast_rows:
            row.hide()
        window.weather_city.setText(snapshot["city"] if snapshot else city or "未设置城市")
        window.weather_temperature.setVisible(snapshot is not None)
        window.forecast_empty.hide()
        window.weather_message.setText(message if message and message != "缓存" else "")
        window.weather_message.setVisible(bool(window.weather_message.text()))
        if snapshot is None:
            window.weather.setText("在桌宠中设置城市后即可查询。" if not city else
                                   "暂无天气数据，请稍后刷新。" if message and message != "缓存" else
                                   "暂无天气数据，点击刷新查询。")
            window.weather_extra.hide()
            window.forecast.hide()
            window.set_weather_warning(bool(message and message != "缓存"))
            window.weather_status.setText("城市由桌宠设置" if not city else
                                          "暂无可用数据 · wttr.in" if message and message != "缓存" else
                                          "尚未查询 · wttr.in")
            window.fit_data_page(window.weather_page)
            return
        window.weather.setText(snapshot.get("description") or "天气现象未知")
        self._maybe_alert_severe_weather(snapshot)
        window.weather_temperature.setText('%g<span style="font-size: %dpx; font-weight: 400;">°C</span>' % (
            snapshot["temperature"], round(18 * (window._scale or 1))))
        window.weather_temperature.setAccessibleName("当前温度 %g 摄氏度" % snapshot["temperature"])
        details = []
        if "feels_like" in snapshot:
            details.append("体感 %g°" % snapshot["feels_like"])
        if "humidity" in snapshot:
            details.append("湿度 %g%%" % snapshot["humidity"])
        window.weather_extra.setText(" · ".join(details))
        window.weather_extra.setVisible(bool(details))
        today = datetime.date.today().isoformat()
        days = [row for row in snapshot["days"] if row["date"] >= today]
        tomorrow = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
        for values, row in zip(window.forecast_rows, days):
            widget, day, date, condition, rain, temperature = values
            relative_day = ("今天" if row["date"] == today else "明天" if row["date"] == tomorrow
                            else "周" + "一二三四五六日"[datetime.date.fromisoformat(row["date"]).weekday()])
            day.setText(relative_day)
            date.setText(row["date"][5:] if row["date"][:4] == today[:4] else row["date"])
            condition.setText(row["description"])
            rain.setText("降雨最高 %g%%" % row["rain"] if "rain" in row else "")
            rain.setVisible("rain" in row)
            temperature.setText("%g～%g°" % (row["low"], row["high"]))
            widget.show()
        window.forecast.setVisible(bool(days))
        if not days:
            window.forecast_empty.setText("缓存中无当前日期的预报，请刷新。")
            window.forecast_empty.show()
        date = datetime.datetime.fromtimestamp(snapshot["fetched_at"])
        stamp = date.strftime("%m-%d %H:%M" if date.year == datetime.date.today().year else "%Y-%m-%d %H:%M")
        stale = time.time()-snapshot["fetched_at"] >= FRESH_SECONDS
        warning = bool(message and message != "缓存") or stale
        status = "上次更新 %s · %s" % (stamp, "过期缓存，非实时" if stale else
                                      "保留缓存，非实时" if message and message != "缓存" else
                                      "缓存" if message == "缓存" else "wttr.in")
        window.set_weather_warning(warning)
        window.weather_status.setText(status)
        window.fit_data_page(window.weather_page)

    def _bluetooth_visible(self):
        return (self.window.isVisible() and self.window.expanded and
                self.window.tabs.currentWidget() is self.window.bluetooth_page)

    def sync_bluetooth(self, entering=False):
        if not hasattr(self, "window"):
            return
        if not self._bluetooth_visible():
            self.bluetooth.pause()
            self._publish_bluetooth_state()
            return
        if entering:
            self.window.show_bluetooth(self.app.state.data("bluetooth"))
        self.bluetooth.request()

    def _publish_bluetooth_state(self):
        self.app.state.publish("bluetooth", self.bluetooth.state())

    def _on_bluetooth_state_changed(self, snapshot):
        if self._bluetooth_visible():
            self.window.show_bluetooth(snapshot.data)

    def query_bluetooth(self):
        if self._bluetooth_visible():
            self.bluetooth.request(force=True)

    def open_bluetooth_settings(self):
        if not TEST_MODE:
            if not QDesktopServices.openUrl(QUrl("ms-settings:bluetooth")):
                self.bluetooth.message = "无法打开系统蓝牙设置，请在 Windows 设置中手动打开。"
                self.bluetooth.changed.emit()
