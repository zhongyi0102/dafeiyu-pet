"""桌宠内置信息岛。借鉴岛仔交互边界，未复制其代码或素材。

只负责显示与用户操作；原提醒队列/冷却/静默/记账仍由 PetApp 管理。
"""
import datetime
import html
import math
import re
import time

from PySide6.QtCore import (Qt, QTimer, QRectF, QPoint, QSize, QVariantAnimation, QCoreApplication,
                            QEasingCurve, Signal, QObject, QEvent)
from PySide6.QtGui import (QColor, QPainter, QPainterPath, QRegion, QCursor, QFont,
                           QTextDocument, QTextOption)
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
                               QLabel, QTabWidget, QListWidget, QFrame,
                               QApplication, QScrollArea, QLayout, QSizePolicy,
                               QStyledItemDelegate, QStyle)

from petcore.consts import (CHAT_FONT_FAMILY, REMIND_TITLES, REMIND_BUBBLE_HOLD,
                            TEST_MODE, APP_DIR, log, mask_secrets)
from petcore.island_state import IslandState
from petcore.island_layout import placement, select_screen, screen_identity, offset_for_delta
from petcore.island_avoidance import WindowsAvoidance
from petcore.todo_manager import (TodoManagerWindow, todo_rows,
                                  todo_deadline, todo_state, fill_todo_list)
from petcore.weather_service import summary as weather_summary, FRESH_SECONDS


SURFACE = "#151517"
CONTROL = "#242427"
BORDER = "#36363a"
TEXT = "#f3f2ef"
MUTED = "#b7b6b2"
ACCENT = "#e8bc85"
ISLAND_KINDS = frozenset(("todo", "water", "stand", "eyes"))
POSITION_HOLD_MS = 500
TODO_DISPLAY_ROLE = Qt.ItemDataRole.UserRole + 1


def todo_display_fields(row, now=None):
    """只格式化真实日期/标记；不解析或改写用户内容。"""
    repeat = {"daily": "每天", "workday": "周一至周五"}.get(row.get("repeat"), "仅一次")
    state = todo_state(row, now)
    try:
        at = datetime.datetime.fromtimestamp(todo_deadline(row))
        date = at.strftime("%Y年%m月%d日")
        date += " 周" + "一二三四五六日"[at.weekday()]
        clock = at.strftime("%H:%M")
        if row.get("repeat") != "once" and row.get("notified_at") and not row.get("snoozed_until"):
            date = "下次 " + date
    except (ValueError, OverflowError, OSError, TypeError):
        clock, date = "—", "未设有效时间"
    return {"text": row.get("text") or "（无内容）", "clock": clock, "date": date,
            "state": state, "repeat": repeat,
            "notify": "仅文字" if row.get("notify") == "text" else "文字＋提示音"}


class IslandTodoDelegate(QStyledItemDelegate):
    """保持原列表的稳定ID/键盘行为，仅绘制分层事项预览。"""
    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self.scale = 1.0

    def _document(self, index, width):
        fields = index.data(TODO_DISPLAY_ROLE) or {}
        escaped = {key: html.escape(str(value)) for key, value in fields.items()}
        escaped["text"] = escaped.get("text", "").replace("\n", "<br>")
        scale = self.scale
        doc = QTextDocument()
        doc.setDocumentMargin(0)
        font = QFont(CHAT_FONT_FAMILY)
        font.setPixelSize(round(13 * scale))
        doc.setDefaultFont(font)
        option = doc.defaultTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        doc.setDefaultTextOption(option)
        if width < 340 * scale:
            schedule = (f'<div style="color:{TEXT};font-size:{round(20 * scale)}px;font-weight:600;">{escaped.get("clock", "")}</div>'
                        f'<div style="color:{MUTED};font-size:{round(12 * scale)}px;">{escaped.get("date", "")}</div>')
        else:
            schedule = (f'<table cellspacing="0" cellpadding="0" style="margin-top:{round(8 * scale)}px;">'
                        f'<tr><td style="color:{TEXT};font-size:{round(20 * scale)}px;font-weight:600;">'
                        f'{escaped.get("clock", "")}&nbsp;&nbsp;</td>'
                        f'<td style="color:{MUTED};font-size:{round(12 * scale)}px;">'
                        f'{escaped.get("date", "")}</td></tr></table>')
        doc.setHtml(
            f'<div style="color:{TEXT};font-size:{round(16 * scale)}px;font-weight:600;">'
            f'{escaped.get("text", "")}</div>'
            + schedule +
            f'<div style="color:{MUTED};font-size:{round(12 * scale)}px;margin-top:{round(6 * scale)}px;">'
            f'{escaped.get("state", "")} · {escaped.get("repeat", "")} · {escaped.get("notify", "")}</div>')
        doc.setTextWidth(max(1, width - round(24 * scale)))
        return doc

    def sizeHint(self, option, index):
        width = getattr(self.view, "_preview_width", self.view.viewport().width())
        height = math.ceil(self._document(index, width).size().height()) + round(32 * self.scale)
        return QSize(1, height)  # 不让列表按上次窗口宽度制造横向滚动条。

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(option.rect).adjusted(0, 0, 0, -round(8 * self.scale))
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        focused = bool(option.state & QStyle.StateFlag.State_HasFocus)
        painter.setBrush(QColor(BORDER if hovered or selected else CONTROL))
        painter.setPen(QColor(ACCENT if focused else BORDER))
        painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 12 * self.scale, 12 * self.scale)
        padding = round(12 * self.scale)
        painter.setClipRect(rect.adjusted(padding, padding, -padding, -padding))
        painter.translate(rect.left() + padding, rect.top() + padding)
        self._document(index, rect.width()).drawContents(painter)
        painter.restore()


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
            QListWidget::item:selected {{ background: {CONTROL}; color: {TEXT}; }}
            QListWidget:focus {{ border: 1px solid {ACCENT}; }}
            QListWidget#IslandTodoPreview::item {{ padding: 6px 0; }}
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
        self._reminder_scroll_programmatic = False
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
        self.tabs.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        content.addWidget(self.tabs)
        self.todos = QListWidget()
        self.todos.setAccessibleName("最近三项待处理待办")
        self.todos.setObjectName("IslandTodoPreview")
        self.todos.setWordWrap(True)
        self.todos.setMouseTracking(True)
        self.todos.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.todos.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.todos.setCursor(Qt.CursorShape.PointingHandCursor)
        self.todo_delegate = IslandTodoDelegate(self.todos)
        self.todos.setItemDelegate(self.todo_delegate)
        self.todo_page, layout = self.page("待办")
        self.todo_count = self.hint("待处理", layout)
        self.todo_count.setStyleSheet(f"color: {TEXT}; font-weight: 600;")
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
        self.todo_add.setStyleSheet(f"QPushButton {{ background: {ACCENT}; color: {SURFACE}; border-color: {ACCENT}; font-weight: 600; }}"
                                   f"QPushButton:hover, QPushButton:pressed {{ background: {TEXT}; border-color: {TEXT}; }}")
        self.todo_all = self.button("全部待办", owner.open_todo_manager, row)
        layout.addWidget(self.todo_actions)
        self.todo_hint = self.hint("点击事项，在桌宠中编辑。", layout)
        self.todo_hint.hide()
        self.todos.setToolTip("单击事项或用方向键选择后按 Enter，在桌宠中编辑。")
        self.todos.itemClicked.connect(owner.edit_todo)
        self.todos.itemActivated.connect(owner.edit_todo)
        self.health_page, layout = self.page("健康")
        self.health_labels = {}
        for kind in ("water", "stand", "eyes"):
            row = QWidget()
            body = QVBoxLayout(row)
            body.setContentsMargins(0, 0, 0, 0)
            body.setSpacing(4)
            primary = self.hint("", body)
            primary.setTextFormat(Qt.TextFormat.RichText)
            primary.setStyleSheet(f"color: {TEXT};")
            secondary = self.hint("", body)
            secondary.setStyleSheet(f"color: {MUTED}; font-size: 12px;")
            for label in (primary, secondary):
                label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
            self.health_labels[kind] = (primary, secondary)
            layout.addWidget(row)
        self.health_settings = self.button("提醒设置", lambda: owner.app.open_settings("reminder"), layout)
        self.health_settings.setToolTip("在桌宠设置中调整喝水、起身、护眼提醒与免打扰。")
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
        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.scroll.setWidget(self.body)
        self.scroll.viewport().installEventFilter(self)
        for bar in (self.scroll.horizontalScrollBar(), self.scroll.verticalScrollBar()):
            bar.sliderMoved.connect(self._reminder_scroll_changed)
            bar.actionTriggered.connect(self._reminder_scroll_changed)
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
        panel_width = placement((area.x(), area.y(), area.width(), area.height()), options, True)[2]
        self._fit_todo_preview(panel_width - round(32 * scale))
        page_height = self.tabs.currentWidget().layout().sizeHint().height()
        self.tabs.setFixedHeight(self.tabs.tabBar().sizeHint().height() + page_height)
        compact = self.expanded and not self.reminder and self.tabs.currentWidget() in (self.todo_page, self.health_page)
        content_height = (self.body.layout().sizeHint().height() / scale + 68) if compact else None
        self._content_height = content_height
        self.body.setMinimumHeight(0 if compact else round(((540 if self.reminder else 410) - 68) * scale))
        self.header.setText("大\n肥\n鱼" if side else self._header_summary)
        self.header.setToolTip((self._header_summary + "\n" if side else "") + "短按展开/收起 · 长按半秒后沿边拖动")
        x, y, width, height = placement((area.x(), area.y(), area.width(), area.height()), options,
                                        self.expanded, bool(self.reminder), minimal, content_height)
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
                                 self.expanded, bool(self.reminder), self.minimal, self._content_height)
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

    def _fit_todo_preview(self, width=None):
        if self.todos.isHidden():
            return
        self.todo_delegate.scale = self._scale or 1
        self.todos._preview_width = max(1, (width if width is not None else self.todos.viewport().width())
                                       - round(12 * self.todo_delegate.scale))
        self.todos.doItemsLayout()
        height = sum(max(1, self.todos.sizeHintForRow(index)) for index in range(self.todos.count()))
        self.todos.setFixedHeight(min(round(200 * (self._scale or 1)), height + 4))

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
            self._reminder_view["scroll_changed"] = True
        self.owner.refresh()
        self.place()

    def _scroll_position(self):
        return (self.scroll.horizontalScrollBar().value(), self.scroll.verticalScrollBar().value())

    def _restore_scroll(self, position):
        # 同步当前几何后回填，避免插入/移除提醒卡把原页面拉到顶部。
        self.layout().activate()
        self.body.layout().activate()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        self.scroll.horizontalScrollBar().setValue(position[0])
        self.scroll.verticalScrollBar().setValue(position[1])

    def _reminder_scroll_changed(self, *_args):
        if self._reminder_view is not None and not self._reminder_scroll_programmatic:
            self._reminder_view["scroll_changed"] = True

    def _reminder_controls_visible(self):
        """送达和倒计时以提醒内容/按钮进入视口为准，不只检查岛窗口。"""
        if not self.isVisible() or not self.expanded or not self.alert.isVisible():
            return False
        viewport = self.scroll.viewport()
        area = viewport.rect()
        for control in (self.alert_title, self.alert_text, self.know, self.later):
            rect = control.rect().translated(control.mapTo(viewport, QPoint(0, 0)))
            if rect.isEmpty() or not area.contains(rect):
                return False
        return True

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
        position = self._scroll_position()
        if not was_expanded:
            # 仅自动从收起展开时导航；不会覆盖用户已打开的页面。
            self.tabs.setCurrentWidget(self.health_page if ctx["kind"] in ("water", "stand", "eyes") else self.todo_page)
        self._reminder_view = {"expanded": was_expanded, "focus": QApplication.focusWidget(),
                               "scroll": position, "page": self.tabs.currentWidget(), "scroll_changed": False}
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
        self.todo_manager = None
        self._temporary_hidden = False
        self._placement_key = None
        self._last_refresh = 0.0
        self._weather_view_id = 0
        self._weather_city = None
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
        self.window.pulse()
        if self.window.expanded and time.monotonic() - self._last_refresh >= 10:
            self.refresh()

    def selected_todo(self):
        selected = self.window.todos.currentItem()
        if selected is None:
            return None
        todo_id = selected.data(Qt.ItemDataRole.UserRole)
        return next((item for item in self.app._rem_extras().get("todos") or []
                     if item.get("id") == todo_id), None)

    def add_todo(self):
        return self.open_todo_manager(new=True)

    def edit_todo(self, entry=None):
        todo_id = entry.data(Qt.ItemDataRole.UserRole) if entry is not None else None
        item = self.selected_todo() if todo_id is None else next(
            (item for item in self.app._rem_extras().get("todos") or [] if item.get("id") == todo_id), None)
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
        self._last_refresh = time.monotonic()
        city = self.app.cfg.get("city", "汕头")
        if city != self._weather_city:
            self.show_weather(self.app._weather_service.cached(city), "缓存")
        pending = todo_rows(self.app.cfg.get("remind_extras", {}).get("todos") or [], "pending")
        active_todos = len(pending)
        rows = pending[:3]
        now = time.time()
        snapshot = tuple((row.get("id"), tuple(todo_display_fields(row, now).items())) for row in rows)
        todo_changed = snapshot != self._todo_snapshot
        if todo_changed:
            self._todo_snapshot = snapshot
            fill_todo_list(self.window.todos, rows, "暂无待办")
            for index, row in enumerate(rows):
                self.window.todos.item(index).setData(TODO_DISPLAY_ROLE, todo_display_fields(row, now))
        self.window.todos.setVisible(bool(rows))
        self.window.todo_empty.setVisible(not rows)
        self.window.todo_count.setVisible(bool(rows))
        self.window.todo_hint.hide()
        self.window.todo_count.setText("待处理 %d 项%s" % (
            active_todos, " · 显示最近3项" if active_todos > 3 else ""))
        health_before = tuple(label.text() for pair in self.window.health_labels.values() for label in pair)
        todo_status_before = self.window.todo_status.text()
        self._refresh_health_status()
        todo_changed = todo_changed or todo_status_before != self.window.todo_status.text()
        health_changed = health_before != tuple(label.text() for pair in self.window.health_labels.values() for label in pair)
        self.window.set_header_summary("大肥鱼 · %s" % (
            REMIND_TITLES.get(self.window.reminder["kind"], "提醒") if self.window.reminder
            else self._reminder_feedback if time.monotonic() < self._reminder_feedback_until
            else "待办 %d · 健康提醒" % active_todos))
        page = self.window.tabs.currentWidget()
        page_changed = (todo_changed if page is self.window.todo_page
                        else health_changed if page is self.window.health_page else False)
        if page_changed and self.window.expanded and self.window._position_gesture is None:
            self.window.place()

    def _on_reminder_state_changed(self):
        if self.window.isVisible():
            self.refresh()  # 只更新显示，不触发网络查询或新轮询。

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
        for kind, title in (("water", "喝水"), ("stand", "起身"), ("eyes", "护眼")):
            value = status["health"][kind]
            state = {"本类提醒关闭": "已关闭", "提醒间隔尚未到时": "等待下次提醒",
                     "等待当前提醒间隔结束": "等待提醒间隔", "本次延后尚未到时": "已延后",
                     "等待原队列重试": "暂缓，等待重试"}.get(value["reason"], value["reason"])
            state = state or "已开启 · 按规则提醒"
            if self.window.reminder and self.window.reminder["kind"] == kind:
                state = "正在提醒"
            metrics = "每 %d 分钟 · 今日显示 %d/%d · 已确认 %d" % (
                value["minutes"], value["shown"], value["cap"], value["confirmed"])
            detail = ""
            if value["snoozed_until"]:
                if value["snoozed_until"] <= status["now"]:
                    detail = "延后已到时间，等待规则允许"
                    if not value["reason"]:
                        state = "延后已到时间，等待提醒"
                else:
                    detail = "延后至 %s" % snooze_stamp(value["snoozed_until"])
            primary, secondary = self.window.health_labels[kind]
            primary.setText("<b>%s</b>　%s" % (html.escape(title), html.escape(state)))
            primary.setAccessibleName(title + "提醒 · " + state)
            secondary.setText(metrics + ("\n" + detail if detail else ""))
            secondary.setAccessibleName(secondary.text())
            explanation = title + "提醒 · " + state + "\n" + secondary.text()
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
