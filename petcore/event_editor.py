"""待办管理中的事件区间/多提醒编辑区；不持有配置、不建立调度器。"""
import copy
import datetime
import time
import uuid

from PySide6.QtCore import Qt, QDate, QEvent, QLocale, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QTextCharFormat
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QBoxLayout, QLabel, QLineEdit,
                               QPushButton, QComboBox,
                               QCalendarWidget, QFrame, QSizePolicy, QApplication)


def clock_choices():
    from petcore.todo_manager import TodoClockChoices
    control = TodoClockChoices()
    control.setEditable(True)
    control.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
    control.setCompleter(None)
    for clock in ("08:00", "09:00", "10:00", "12:00", "14:00", "16:00", "18:00", "20:00"):
        control.addItem(clock)
    control.lineEdit().setPlaceholderText("例如09:50")
    control.setToolTip("冒号固定；可分别修改两位小时/分钟，或全选后输入、粘贴0950。")
    control.setMinimumWidth(0)
    return control


class DateTimeRow(QWidget):
    changed = Signal()

    def __init__(self, app, title):
        super().__init__()
        from petcore.todo_manager import TodoDateEdit
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.column.setSpacing(4)
        self.column.addWidget(QLabel(title))
        self.row = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.date = TodoDateEdit(app)
        self.clock = clock_choices()
        self.date.setMinimumWidth(0)
        self.date.setAccessibleName(title + "日期")
        self.clock.setAccessibleName(title + "时刻，24小时制，可输入或粘贴")
        self.column.itemAt(0).widget().setBuddy(self.date)
        self.date.dateChanged.connect(self.changed)
        self.clock.currentTextChanged.connect(self.changed)
        self.row.addWidget(self.date, 5)
        self.row.addWidget(self.clock, 3)
        self.column.addLayout(self.row)
        self.error = QLabel()
        self.error.setWordWrap(True)
        self.error.setProperty("todoTone", "error")
        self.error.hide()
        self.column.addWidget(self.error)
        self.clock._todo_error = self.error
        self.clock.lineEdit()._todo_error = self.error
        self.date._todo_error = self.error

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.row.setDirection(QBoxLayout.Direction.TopToBottom if self.width() < 260
                              else QBoxLayout.Direction.LeftToRight)

    def draft(self):
        return (self.date.date().toString("yyyy-MM-dd"), self.clock.clock_text())

    def load(self, draft):
        self.date.setDate(QDate.fromString(draft[0], "yyyy-MM-dd"))
        self.clock.setEditText(draft[1])

    def value(self):
        from petcore.todo_manager import normalize_clock
        day, clock = self.draft()
        return datetime.datetime.fromisoformat(day + " " + normalize_clock(clock)).timestamp()


class EventRangeCalendar(QCalendarWidget):
    """事件区间专用月历；只绘制当前页附近的范围，不改变管理页月历。"""
    def __init__(self, parent=None):
        super().__init__(parent)
        self._formatted = []
        self._range = (QDate(), QDate())
        self.setLocale(QLocale(QLocale.Language.Chinese, QLocale.Country.China))
        self.setFirstDayOfWeek(Qt.DayOfWeek.Monday)
        self.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
        self.setMinimumDate(QDate(1900, 1, 1))
        self.setMaximumDate(QDate(9999, 12, 31))
        self.setGridVisible(False)
        self.setMinimumSize(280, 220)
        self.currentPageChanged.connect(lambda *_args: self.refresh_range())

    def set_range(self, start, end):
        self._range = (QDate(start), QDate(end))
        self.refresh_range()

    def refresh_range(self):
        for day in self._formatted:
            self.setDateTextFormat(day, QTextCharFormat())
        self._formatted = []
        start, end = self._range
        if not start.isValid() or not end.isValid():
            self.updateCells()
            return
        if start.daysTo(end) < 0:
            start, end = end, start
        from petcore import consts
        theme = consts._CHAT_THEME
        first = QDate(self.yearShown(), self.monthShown(), 1).addDays(-7)
        last = first.addDays(QDate(self.yearShown(), self.monthShown(), 1).daysInMonth() + 20)
        day = first
        while day <= last:
            if start.daysTo(day) >= 0 and day.daysTo(end) >= 0:
                fmt = QTextCharFormat()
                endpoint = day == start or day == end
                fmt.setBackground(QColor(theme.get("accent", "#5686fe") if endpoint
                                         else theme.get("focus_bg", "#eef0fd")))
                if endpoint:
                    fmt.setForeground(QColor(theme.get("accent_fg", "#ffffff")))
                    fmt.setFontWeight(QFont.Weight.DemiBold)
                self.setDateTextFormat(day, fmt)
                self._formatted.append(QDate(day))
            day = day.addDays(1)
        self.updateCells()


class EventRangePanel(QFrame):
    """双月日期范围和两个端点时刻；编辑草稿，不持久化。"""
    changed = Signal()
    closed = Signal()

    def __init__(self, app, start, end, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Popup)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setObjectName("EventRangePopup")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.start = start
        self.end = end
        self._anchor = None
        self._endpoint = None
        column = QVBoxLayout(self)
        column.setContentsMargins(12, 12, 12, 12)
        column.setSpacing(10)
        self.hint = QLabel("先选开始日期，再选结束日期")
        self.hint.setProperty("todoTone", "muted")
        column.addWidget(self.hint)
        self.calendar_row = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.left = EventRangeCalendar()
        self.right = EventRangeCalendar()
        for title, calendar in (("开始日期月历", self.left), ("结束日期月历", self.right)):
            calendar.setAccessibleName(title + "，选择事件日期范围")
            calendar.clicked.connect(self._picked)
            calendar.activated.connect(self._picked)
            self.calendar_row.addWidget(calendar, 1)
        column.addLayout(self.calendar_row)
        self.endpoint_row = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.endpoint_row.setSpacing(12)
        self.endpoint_row.addWidget(self.start, 1)
        self.endpoint_row.addWidget(self.end, 1)
        column.addLayout(self.endpoint_row)
        self.start.date.use_calendar = lambda: self._edit_endpoint("start")
        self.end.date.use_calendar = lambda: self._edit_endpoint("end")
        self.start.changed.connect(self._values_changed)
        self.end.changed.connect(self._values_changed)
        self.set_available_size(800, 800)

    def set_available_size(self, width, height):
        """双月始终并排；小工作区压缩日期格，避免上下堆叠反而越出屏幕。"""
        compact = width < 760
        target_width = 650 if not compact else max(320, min(650, width - 8))
        calendar_height = 220 if not compact else max(145, min(205, height - 185))
        self.calendar_row.setDirection(QBoxLayout.Direction.LeftToRight)
        self.endpoint_row.setDirection(QBoxLayout.Direction.LeftToRight)
        for calendar in (self.left, self.right):
            calendar.setMinimumSize(0, 0)
            calendar.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            calendar.setFixedHeight(calendar_height)
        self.setFixedWidth(target_width)

    def prepare(self):
        self._anchor = None
        self._endpoint = None
        self.hint.setText("先选开始日期，再选结束日期")
        start, end = self.start.date.date(), self.end.date.date()
        self.left.setSelectedDate(start)
        self.left.setCurrentPage(start.year(), start.month())
        right_page = end if (end.year(), end.month()) != (start.year(), start.month()) else start.addMonths(1)
        self.right.setSelectedDate(end)
        self.right.setCurrentPage(right_page.year(), right_page.month())
        self._refresh_range()

    def _edit_endpoint(self, endpoint):
        self._anchor = None
        self._endpoint = endpoint
        row = self.start if endpoint == "start" else self.end
        calendar = self.left if endpoint == "start" else self.right
        day = row.date.date()
        calendar.setCurrentPage(day.year(), day.month())
        calendar.setSelectedDate(day)
        calendar.setFocus()
        self.hint.setText("请选择%s日期" % ("开始" if endpoint == "start" else "结束"))
        return True

    def _picked(self, day):
        if self._endpoint:
            row = self.start if self._endpoint == "start" else self.end
            row.date.setDate(day)
            self.hint.setText("已修改%s日期" % ("开始" if self._endpoint == "start" else "结束"))
            self._endpoint = None
            self._refresh_range()
            return
        if self._anchor is None:
            self._anchor = QDate(day)
            # 第一击先形成同日范围；第二击再扩展，关闭弹层也不会留下半个选择。
            self.start.date.setDate(day)
            self.end.date.setDate(day)
            self.hint.setText("已选开始日期；再选结束日期")
        else:
            if self._anchor.daysTo(day) >= 0:
                self.start.date.setDate(self._anchor)
                self.end.date.setDate(day)
            else:
                self.start.date.setDate(day)
                self.end.date.setDate(self._anchor)
            self._anchor = None
            self.hint.setText("日期区间已选择；可继续修改时刻")
        self._refresh_range()

    def _values_changed(self):
        self._refresh_range()
        self.changed.emit()

    def _refresh_range(self):
        start, end = self.start.date.date(), self.end.date.date()
        self.left.set_range(start, end)
        self.right.set_range(start, end)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            event.accept()
            return
        super().keyPressEvent(event)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.closed.emit()


class EventRangeTrigger(QLineEdit):
    """可收缩的只读区间入口；保留完整值，点击打开编辑弹层。"""
    activated = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(0)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton:
            self.activated.emit()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Space:
            self.activated.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class EventRangeEditor(QWidget):
    """主表单只显示完整区间；详细编辑集中在一个弹层中。"""
    changed = Signal()

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app = app
        self.start = DateTimeRow(app, "开始")
        self.end = DateTimeRow(app, "结束")
        row = QVBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        self.button = EventRangeTrigger()
        self.button.setAccessibleName("事件时间区间，点击打开双月日历")
        self.button.activated.connect(self.open_popup)
        row.addWidget(self.button)
        self.error = QLabel()
        self.error.setWordWrap(True)
        self.error.setProperty("todoTone", "error")
        self.error.hide()
        row.addWidget(self.error)
        self.button._todo_error = self.error
        self.panel = EventRangePanel(app, self.start, self.end, self)
        self.popup = self.panel
        self.popup.installEventFilter(self)
        self.panel.closed.connect(self._restore_focus)
        self.panel.changed.connect(self._changed)
        self._changed()

    def _changed(self):
        start_day, start_clock = self.start.draft()
        end_day, end_clock = self.end.draft()
        text = "%s %s  →  %s %s" % (start_day, start_clock, end_day, end_clock)
        self.button.setText(text)
        self.button.setCursorPosition(0)
        self.button.setToolTip(text + "\n点击打开双月日历并编辑起止时刻")
        self.button.setAccessibleDescription(text)
        self.changed.emit()

    def open_popup(self, focus=None):
        screen = self.screen() or QApplication.primaryScreen()
        available = screen.availableGeometry() if screen is not None else None
        self.panel.set_available_size(available.width() if available is not None else 800,
                                      available.height() if available is not None else 800)
        self.panel.prepare()
        self.panel.adjustSize()
        point = self.button.mapToGlobal(self.button.rect().bottomLeft())
        x, y = point.x(), point.y()
        if available is not None:
            # 顶层Popup的系统边框可能比内容多2px，预留4px避免贴边后越出工作区。
            x = max(available.left() + 4, min(x, available.right() - self.panel.width() - 3))
            if y + self.panel.height() + 4 > available.bottom() + 1:
                above = self.button.mapToGlobal(self.button.rect().topLeft()).y() - self.panel.height()
                y = max(available.top() + 4,
                        min(above, available.bottom() - self.panel.height() - 3))
        self.panel.move(x, y)
        self.panel.show()
        self.panel.raise_()
        QTimer.singleShot(0, self._clamp_popup)
        if focus is not None:
            QTimer.singleShot(0, focus.setFocus)
        else:
            QTimer.singleShot(0, self.panel.left.setFocus)

    def _clamp_popup(self):
        if not self.panel.isVisible():
            return
        screen = self.panel.screen() or self.screen() or QApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        # 某些Qt缩放下Popup显示时会被平台插件再次挪动；事件循环后按真实外框复核。
        frame = self.panel.frameGeometry()
        dx = (available.left() - frame.left() if frame.left() < available.left() else
              available.right() - frame.right() if frame.right() > available.right() else 0)
        dy = (available.top() - frame.top() if frame.top() < available.top() else
              available.bottom() - frame.bottom() if frame.bottom() > available.bottom() else 0)
        if dx or dy:
            self.panel.move(self.panel.x() + dx, self.panel.y() + dy)

    def _restore_focus(self):
        if self.isVisible() and self.window().isVisible():
            self.button.setFocus(Qt.FocusReason.PopupFocusReason)

    def close_popup(self):
        self.panel.hide()
        self.start.date.popup.hide()
        self.end.date.popup.hide()
        self.start.clock.hidePopup()
        self.end.clock.hidePopup()

    def eventFilter(self, watched, event):
        if watched is self.panel and event.type() == QEvent.Type.Show:
            from petcore import consts
            if not consts.TEST_MODE:
                self.app.apply_capture_exclude(self.panel)
        return super().eventFilter(watched, event)


class AlarmRow(QWidget):
    changed = Signal()
    removed = Signal(object)

    def __init__(self, app, draft=None):
        super().__init__()
        self.alarm_id = uuid.uuid4().hex[:24]
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        self.row = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.kind = QComboBox()
        for label, kind in (("开始前", "start"), ("结束前", "end"), ("指定日期与时刻", "absolute"),
                            ("几分钟后", "minutes")):
            self.kind.addItem(label, kind)
        self.offset = QComboBox()
        self.offset.setEditable(True)
        self.offset.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.offset.setCompleter(None)
        self.offset.addItems(["0", "5", "10", "15", "30", "60"])
        self.offset.setEditText("10")
        self.unit = QLabel("分钟")
        self.delete = QPushButton("移除")
        self.delete.setProperty("quiet", True)
        self.delete.setAutoDefault(False)
        self.delete.clicked.connect(lambda: self.removed.emit(self))
        self.relative = QWidget()
        relative = QHBoxLayout(self.relative)
        relative.setContentsMargins(0, 0, 0, 0)
        relative.addWidget(self.offset, 1)
        relative.addWidget(self.unit)
        self.row.addWidget(self.kind, 3)
        self.row.addWidget(self.relative, 2)
        self.row.addWidget(self.delete)
        column.addLayout(self.row)
        self.absolute = DateTimeRow(app, "独立提醒时间")
        # 该行上方的“指定日期与时刻”已经说明用途，保留可访问名称即可。
        self.absolute.column.itemAt(0).widget().hide()
        column.addWidget(self.absolute)
        self.kind.setAccessibleName("提醒相对事件开始、结束或指定日期")
        self.offset.setAccessibleName("提前分钟数，0为当时，负数为延后")
        self.delete.setAccessibleName("移除这一次提醒计划")
        self.preview = QLabel()
        self.preview.setWordWrap(True)
        self.preview.setProperty("todoTone", "muted")
        column.addWidget(self.preview)
        self.error = QLabel()
        self.error.setWordWrap(True)
        self.error.setProperty("todoTone", "error")
        self.error.hide()
        column.addWidget(self.error)
        self.offset._todo_error = self.error
        self.offset.lineEdit()._todo_error = self.error
        for control in (self.kind, self.offset, self.delete):
            control.setMinimumWidth(0)
        self.kind.currentIndexChanged.connect(self._changed)
        self.offset.currentTextChanged.connect(self.changed)
        self.absolute.changed.connect(self.changed)
        self.load(draft)

    def _changed(self, *_args):
        absolute = self.kind.currentData() == "absolute"
        self.absolute.setVisible(absolute)
        self.relative.setVisible(not absolute)
        self.unit.setText("分钟后" if self.kind.currentData() == "minutes" else "分钟")
        self.offset.setAccessibleName("保存后多少分钟提醒" if self.kind.currentData() == "minutes"
                                      else "提前分钟数，0为当时，负数为延后")
        self.offset.setToolTip("保存时起算，1–600分钟，仅提醒一次。" if self.kind.currentData() == "minutes"
                               else "0为当时；正数为提前，负数为延后。可直接输入任意整数分钟。")
        self.changed.emit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.row.setDirection(QBoxLayout.Direction.TopToBottom if self.width() < 300
                              else QBoxLayout.Direction.LeftToRight)

    def draft(self):
        return {"id": self.alarm_id, "kind": self.kind.currentData(),
                "minutes": self.offset.currentText(), "absolute": self.absolute.draft()}

    def load(self, draft=None):
        default = datetime.datetime.now() + datetime.timedelta(hours=1)
        self.absolute.load((default.strftime("%Y-%m-%d"), default.strftime("%H:%M")))
        if draft:
            self.alarm_id = draft["id"]
            self.kind.setCurrentIndex(max(0, self.kind.findData(draft["kind"])))
            self.offset.setEditText(draft.get("minutes", "10"))
            self.absolute.load(draft["absolute"])
        self._changed()

    def value(self, *, focus_error=True):
        import re
        result = {"id": self.alarm_id, "kind": self.kind.currentData()}
        if result["kind"] == "absolute":
            result["at"] = self.absolute.value()
        else:
            text = self.offset.currentText().strip()
            if not re.fullmatch(r"[+-]?[0-9]+", text):
                if focus_error:
                    self.offset.setFocus()
                raise ValueError("提前分钟数请填写整数；0为当时，负数为延后。")
            minutes = int(text)
            if result["kind"] == "minutes":
                if not 1 <= minutes <= 600:
                    if focus_error:
                        self.offset.setFocus()
                    raise ValueError("几分钟后请填写1–600分钟，保存时起算，仅提醒一次。")
                result.update(kind="absolute", at=time.time() + minutes * 60)
            else:
                result["offset_min"] = -minutes
        return result


class EventEditor(QWidget):
    changed = Signal()

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.alarm_rows = []
        self._loading = False
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        column.addWidget(QLabel("事件时间"))
        self.range = EventRangeEditor(app)
        self.start = self.range.start
        self.end = self.range.end
        column.addWidget(self.range)
        head = QHBoxLayout()
        head.addWidget(QLabel("提醒时间"))
        head.addStretch()
        self.add = QPushButton("添加提醒")
        self.add.setProperty("quiet", True)
        self.add.setAutoDefault(False)
        self.add.clicked.connect(lambda: self.add_alarm())
        head.addWidget(self.add)
        column.addLayout(head)
        self.plans = QVBoxLayout()
        self.plans.setSpacing(8)
        column.addLayout(self.plans)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setProperty("todoTone", "error")
        self.note.hide()
        self.add._todo_error = self.note
        column.addWidget(self.note)
        self.range.changed.connect(self._changed)
        self.load()

    def _changed(self):
        if not self._loading:
            self.refresh_preview()
            self.changed.emit()

    def refresh_preview(self):
        """仅投影编辑中的时间，不排期、不改规则或补正输入。"""
        for row in self.alarm_rows:
            try:
                rule = row.value(focus_error=False)
                if rule["kind"] == "absolute":
                    at = rule["at"]
                else:
                    anchor = self.start if rule["kind"] == "start" else self.end
                    at = anchor.value() + rule["offset_min"] * 60
                row.preview.setText("保存后 %s 分钟提醒，仅一次" % row.offset.currentText()
                                    if row.kind.currentData() == "minutes" else
                                    "提醒于 " + datetime.datetime.fromtimestamp(at).strftime("%Y-%m-%d %H:%M"))
            except (ValueError, OverflowError, OSError):
                # 预览不能抢走正在输入其他字段的焦点。
                row.preview.setText("填写完整时间后显示实际提醒时刻")

    def add_alarm(self, draft=None):
        row = AlarmRow(self.app, draft)
        row.changed.connect(self._changed)
        row.removed.connect(self.remove_alarm)
        self.alarm_rows.append(row)
        self.plans.addWidget(row)
        parent = self.parentWidget()
        if parent is not None:
            for control in row.findChildren(QWidget):
                control.installEventFilter(parent)
            for combo in row.findChildren(QComboBox):
                combo.view().window().installEventFilter(self)
        self._changed()
        return row

    def remove_alarm(self, row):
        self.alarm_rows.remove(row)
        self.plans.removeWidget(row)
        row.hide()
        row.deleteLater()
        self._changed()

    def draft(self):
        return {"start": self.start.draft(), "end": self.end.draft(),
                "alarms": [row.draft() for row in self.alarm_rows]}

    def load(self, item=None, draft=None, day=None):
        self._loading = True
        try:
            for row in list(self.alarm_rows):
                self.remove_alarm(row)
            begin = (datetime.datetime.now() + datetime.timedelta(hours=1)).replace(second=0, microsecond=0)
            if day:
                begin = begin.replace(year=day.year(), month=day.month(), day=day.day())
            end = begin + datetime.timedelta(hours=1)
            plans = []
            if item and item.get("event") and not item.get("event_error"):
                begin = datetime.datetime.fromtimestamp(item["event"]["start"])
                end = datetime.datetime.fromtimestamp(item["event"]["end"])
                for rule in item["alarms"]:
                    absolute = datetime.datetime.fromtimestamp(rule.get("at", begin.timestamp()))
                    plans.append({"id": rule["id"], "kind": rule["kind"],
                                  "minutes": str(-rule.get("offset_min", -10)),
                                  "absolute": (absolute.strftime("%Y-%m-%d"), absolute.strftime("%H:%M"))})
            elif item and not item.get("todo_version"):
                try:
                    old_due = datetime.datetime.fromtimestamp(item.get("snoozed_until") or item["due"])
                    plans.append({"id": uuid.uuid4().hex[:24], "kind": "absolute", "minutes": "10",
                                  "absolute": (old_due.strftime("%Y-%m-%d"), old_due.strftime("%H:%M"))})
                except (ValueError, TypeError, KeyError, OverflowError, OSError):
                    pass
            self.start.load((begin.strftime("%Y-%m-%d"), begin.strftime("%H:%M")))
            self.end.load((end.strftime("%Y-%m-%d"), end.strftime("%H:%M")))
            if draft:
                self.start.load(draft["start"])
                self.end.load(draft["end"])
                plans = copy.deepcopy(draft["alarms"])
            for plan in plans or ([None] if not draft else []):
                self.add_alarm(plan)
        finally:
            self._loading = False
        self.refresh_preview()

    def values(self):
        try:
            start = self.start.value()
        except (ValueError, OverflowError, OSError):
            self.range.open_popup(self.start.clock)
            raise
        try:
            end = self.end.value()
        except (ValueError, OverflowError, OSError):
            self.range.open_popup(self.end.clock)
            raise
        if end <= start:
            self.range.open_popup(self.end.clock)
            raise ValueError("事件结束必须晚于开始；跨日请同时修改结束日期。")
        if not self.alarm_rows:
            self.add.setFocus()
            raise ValueError("请至少添加一次提醒。")
        values = []
        for row in self.alarm_rows:
            try:
                values.append(row.value())
            except (ValueError, OverflowError, OSError):
                if row.kind.currentData() == "absolute":
                    row.absolute.clock.setFocus()
                raise
        return {"start": start, "end": end}, values

    def close_popups(self):
        self.range.close_popup()
        for date in self.findChildren(type(self.start.date)):
            date.popup.hide()
        for combo in self.findChildren(QComboBox):
            combo.hidePopup()

    def eventFilter(self, watched, event):
        from petcore import consts
        if event.type() == QEvent.Type.Show and not consts.TEST_MODE:
            self.app.apply_capture_exclude(watched)
        return super().eventFilter(watched, event)
