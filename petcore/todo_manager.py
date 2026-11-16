"""待办的只读展示与共用表单；调度和持久化仍由 PetApp 负责。"""
import datetime
import math
import re
import time

from PySide6.QtCore import Qt, QDate, QLocale, Signal, QEvent, QSize, QRectF
from PySide6.QtGui import QFont, QKeySequence, QShortcut, QColor, QTextCharFormat, QTextDocument
from PySide6.QtWidgets import (QWidget, QDialog, QVBoxLayout, QHBoxLayout,
                               QLabel, QLineEdit, QSpinBox, QComboBox, QMenu, QWidgetAction,
                               QPushButton, QListWidget, QListWidgetItem,
                               QScrollArea, QSplitter, QMessageBox, QApplication, QCalendarWidget, QTabBar,
                               QBoxLayout, QButtonGroup, QStyledItemDelegate, QStyleOptionViewItem, QStyle)

from petcore import consts
from petcore import todo_events


def todo_muted_color(theme):
    """原主题次文字偏浅时向正文收敛；不更改全局或岛主题。"""
    foreground = QColor(theme.get("fg", "#2c3040"))
    secondary = QColor(theme.get("sub", "#626779"))
    return QColor(*[round((a + b) / 2) for a, b in zip(foreground.getRgb()[:3], secondary.getRgb()[:3])]).name()


def todo_group(item):
    """不将送达标记 done 误当成完成，也不猜测迁移旧记录。"""
    if not item.get("enabled", True):
        return "paused"
    if item.get("done"):
        if item.get("_record_kind") == "schedule":
            return "history"
        if item.get("notified_at") and not item.get("completed_at"):
            return "pending"
        return "history"
    return "pending"


def todo_deadline(item):
    if todo_events.is_event(item):
        return todo_events.next_deadline(item)
    try:
        value = float(item.get("snoozed_until") or item.get("due") or 0)
        return value if math.isfinite(value) and value > 0 else float("inf")
    except (TypeError, ValueError, OverflowError):
        return float("inf")


def todo_stamp(value):
    try:
        return datetime.datetime.fromtimestamp(value).strftime("%Y-%m-%d %H:%M")
    except (ValueError, TypeError, OverflowError, OSError):
        return "未设有效时间"


def todo_day(item):
    """日历只投影真实截止时间（稍后优先），不生成未保存的重复周期。"""
    if todo_events.is_event(item):
        ranges = todo_events.calendar_ranges(item)
        return datetime.datetime.fromtimestamp(ranges[0][1]).date().isoformat() if ranges else None
    try:
        return datetime.datetime.fromtimestamp(todo_deadline(item)).date().isoformat()
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def absolute_due(day, clock, now=None):
    """指定日期必须精确且未过期；不能偷偷顺延一天或一年。"""
    value = datetime.datetime.strptime(day + " " + clock, "%Y-%m-%d %H:%M")
    if value.strftime("%Y-%m-%d %H:%M") != day + " " + clock:
        raise ValueError("日期或时刻格式无效")
    timestamp = value.timestamp()
    if timestamp <= (time.time() if now is None else now):
        raise ValueError("所选日期或时刻已经过去，请修改后保存；不会自动顺延。")
    return timestamp


def normalize_clock(text):
    """接受完整24小时时刻，不补缺失分钟、不纠正超范围数字。"""
    match = re.fullmatch(r"([0-9]{1,2})[:：]([0-9]{2})", text.strip())
    if match is None or int(match[1]) > 23 or int(match[2]) > 59:
        raise ValueError("请填写有效的24小时时刻，例如09:00或18:30；小时0–23，分钟00–59。")
    return "%02d:%02d" % (int(match[1]), int(match[2]))


def date_description(day, clock):
    value = datetime.datetime.strptime(day + " " + clock, "%Y-%m-%d %H:%M")
    period = "凌晨" if value.hour == 0 else "上午" if value.hour < 12 else "中午" if value.hour == 12 else "下午"
    hour = 0 if value.hour == 0 else value.hour % 12 or 12
    return "%s %s%d:%02d（%s）" % (value.strftime("%Y年%m月%d日"), period, hour, value.minute, clock)


class TodoCalendar(QCalendarWidget):
    """原生Qt月历；项目数是展示标记，不是新提醒记录。"""
    def __init__(self, parent=None):
        super().__init__(parent)
        self._counts = {}
        self.setLocale(QLocale(QLocale.Language.Chinese, QLocale.Country.China))
        self.setFirstDayOfWeek(Qt.DayOfWeek.Monday)
        self.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
        self.setAccessibleName("待办月历，有记录的日期显示条数")
        self.setMinimumDate(QDate(1900, 1, 1))
        self.setMaximumDate(QDate(9999, 12, 31))
        self.setGridVisible(False)

    def set_counts(self, counts):
        if counts == self._counts:
            return
        for day in self._counts:
            self.setDateTextFormat(QDate.fromString(day, "yyyy-MM-dd"), QTextCharFormat())
        self._counts = dict(counts)
        for day, count in counts.items():
            fmt = QTextCharFormat()
            fmt.setFontWeight(QFont.Weight.Bold)
            fmt.setToolTip("%s · 当前分类 %d 条记录" % (day, count))
            self.setDateTextFormat(QDate.fromString(day, "yyyy-MM-dd"), fmt)
        self.updateCells()

    def paintCell(self, painter, rect, date):
        super().paintCell(painter, rect, date)
        count = self._counts.get(date.toString("yyyy-MM-dd"))
        if not count:
            return
        theme = consts._CHAT_THEME
        painter.save()
        font = painter.font()
        font.setPixelSize(10)
        painter.setFont(font)
        painter.setPen(QColor(theme.get("accent_fg", "#ffffff") if date == self.selectedDate()
                              else theme.get("accent", "#5686fe")))
        painter.drawText(rect.adjusted(2, 0, -3, -1), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom,
                         "%d项" % count)
        painter.restore()


class TodoDateEdit(QPushButton):
    """明确日期按钮；弹出月历或复用管理窗口已有月历。"""
    dateChanged = Signal(QDate)

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app = app
        self.use_calendar = None
        self._day = QDate.currentDate()
        self.popup = QMenu(self)
        self.popup.installEventFilter(self)
        self.calendar = TodoCalendar()
        self.calendar.setParent(self.popup)  # 键盘/截图守卫可沿父链定位管理窗口。
        action = QWidgetAction(self.popup)
        action.setDefaultWidget(self.calendar)
        self.popup.addAction(action)
        self.calendar.clicked.connect(self._picked)
        self.calendar.activated.connect(self._picked)
        self.clicked.connect(self.choose)
        self.setDate(self._day)

    def date(self):
        return self._day

    def calendarWidget(self):
        return self.calendar

    def setDate(self, day):
        if not day.isValid() or day.year() < 1900:
            return
        changed = day != self._day
        self._day = QDate(day)
        weekday = ("一", "二", "三", "四", "五", "六", "日")[day.dayOfWeek() - 1]
        self.setText(("%d年 " % day.year() if day.year() != QDate.currentDate().year() else "")
                     + "%d月%d日 周%s" % (day.month(), day.day(), weekday))
        self.setToolTip(day.toString("yyyy-MM-dd") + " · 点击选择日期")
        self.setAccessibleDescription(day.toString("yyyy年M月d日") + "，点击打开日历")
        if changed:
            self.dateChanged.emit(day)

    def choose(self):
        if self.use_calendar is not None and self.use_calendar():
            return
        self.calendar.setSelectedDate(self._day)
        self.calendar.showSelectedDate()
        self.popup.popup(self.mapToGlobal(self.rect().bottomLeft()))
        self.calendar.setFocus()

    def _picked(self, day):
        self.setDate(day)
        self.popup.hide()
        self.setFocus()

    def eventFilter(self, watched, event):
        if watched is self.popup and event.type() == QEvent.Type.Show:
            if not consts.TEST_MODE:
                self.app.apply_capture_exclude(self.popup)
        return super().eventFilter(watched, event)

    def hideEvent(self, event):
        self.popup.hide()
        super().hideEvent(event)


class TodoSegments(QWidget):
    """原生按钮分段选择；程序回填与用户选择共用一个值。"""
    currentIndexChanged = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._index = -1
        self._values = []
        self.buttons = []
        self.group = QButtonGroup(self)
        self.setObjectName("TodoSegments")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(4, 4, 4, 4)
        self.row.setSpacing(4)
        self.group.idClicked.connect(self.setCurrentIndex)

    def addItem(self, label, value):
        button = QPushButton(label, self)
        button.setCheckable(True)
        button.setAutoDefault(False)
        button.setAccessibleName(label)
        self.group.addButton(button, len(self.buttons))
        self.buttons.append(button)
        self._values.append(value)
        self.row.addWidget(button)
        if self._index < 0:
            self.setCurrentIndex(0)

    def currentData(self):
        return self._values[self._index] if self._index >= 0 else None

    def currentIndex(self):
        return self._index

    def findData(self, value):
        return self._values.index(value) if value in self._values else -1

    def setCurrentIndex(self, index):
        if not 0 <= index < len(self.buttons):
            return
        changed = index != self._index
        self._index = index
        self.buttons[index].setChecked(True)
        if changed:
            self.currentIndexChanged.emit(index)


class TodoMessage(QLabel):
    """空反馈不占一行；保留原调用点及原位失败说明。"""
    def setText(self, text):
        super().setText(text)
        self.setVisible(bool(text))
        if self.property("todoFeedback"):
            self.setProperty("todoTone", "error" if text and not text.startswith("已保存") else "muted")
            self.style().unpolish(self)
            self.style().polish(self)

    def clear(self):
        self.setText("")


class TodoClockChoices(QComboBox):
    """打开候选时定位当前时刻附近，不改变输入草稿。"""
    def setEditable(self, editable):
        super().setEditable(editable)
        if editable:
            # 原生掩码的冒号为固定分隔符；删除只清数字，不补零或改时间。
            self.lineEdit().setInputMask("00:00;_")
            self.lineEdit().setAccessibleDescription("小时和分钟各两位，中间冒号固定；可全选或粘贴四位数字。")

    def clock_text(self):
        # text()/currentText()会移除掩码空位，可能把未填完整的_9:50误当9:50。
        return self.lineEdit().displayText()

    def showPopup(self):
        super().showPopup()
        try:
            clock = normalize_clock(self.clock_text())
        except ValueError:
            return
        minutes = int(clock[:2]) * 60 + int(clock[3:])
        candidates = [(abs(int(self.itemText(i)[:2]) * 60 + int(self.itemText(i)[3:]) - minutes), i)
                      for i in range(self.count()) if self.itemData(i) is not None]
        if not candidates:
            return
        index = self.model().index(min(candidates)[1], 0)
        self.view().setCurrentIndex(index)
        self.view().scrollTo(index, self.view().ScrollHint.PositionAtCenter)


def todo_state(item, now=None):
    """只根据真实截止和送达标记解释状态，不重排、不迁移旧记录。"""
    current = time.time() if now is None else float(now)
    if todo_events.is_event(item):
        if item.get("event_error"):
            return item["event_error"]
        if item.get("done"):
            return "事件已完成"
        pending = todo_events.pending(item)
        unack = sum(bool(row["notified_at"] and not row["acknowledged_at"] and not row["snoozed_until"]
                         and row["cycle"] not in item["completed_cycles"])
                    for row in item["alarm_instances"])
        state = ("%d次提醒待确认" % unack if unack else
                 "已到提醒时间" if pending and todo_events.deadline(pending[0]) <= current else
                 "还有%d次提醒" % len(pending) if pending else "提醒已处理 · 事件未完成")
        return state if item.get("enabled", True) else "已停用 · " + state
    deadline = todo_deadline(item)
    due = math.isfinite(deadline) and deadline <= current
    if item.get("done"):
        state = ("已完成" if item.get("completed_at") else "已提醒 · 未确认完成"
                 if item.get("notified_at") else "旧记录：已提醒/完成")
    elif item.get("snoozed_until"):
        state = "延后已到时间，等待提醒" if due else "已延后，未到时间"
    elif item.get("repeat", "once") == "once" and item.get("notified_at", 0) > item.get("completed_at", 0):
        state = "已提醒 · 未确认完成"
    elif due:
        state = "已到时间，等待提醒"
    elif item.get("notified_at", 0) > item.get("completed_at", 0):
        state = "本次已提醒 · 未确认完成"
    else:
        state = "未到时间" if math.isfinite(deadline) else "未设有效时间"
    if not item.get("enabled", True):
        state = "已停用 · " + state
    return state


def todo_summary(item, now=None):
    if todo_events.is_event(item):
        return "%s · %s · %s" % (todo_events.event_range_text(item),
            {"daily": "每天", "workday": "周一至周五"}.get(item.get("repeat"), "仅一次"), todo_state(item, now))
    if item.get("_record_kind") == "schedule":
        current = time.time() if now is None else now
        deadline = todo_deadline(item)
        state = ("已提醒" if item.get("done") else "未设有效时间" if not math.isfinite(deadline)
                 else "已到时间，等待提醒" if deadline <= current else "未到时间")
        if item.get("snoozed_until") and not item.get("done"):
            state = "已延后 · " + state
        if not item.get("enabled", True):
            state = "已停用 · " + state
    else:
        state = todo_state(item, now)
    repeat = {"daily": "每天", "workday": "周一至周五"}.get(item.get("repeat"), "仅一次")
    stamp = todo_stamp(todo_deadline(item))
    if item.get("repeat") != "once" and item.get("notified_at") and not item.get("snoozed_until"):
        stamp = "下次 " + stamp
    return "%s · %s · %s" % (stamp, repeat, state)


def todo_rows(items, group="all"):
    """仅排序展示副本，不调整真实提醒队列或列表顺序。"""
    rows = [item for item in items if group == "all" or todo_group(item) == group]
    return sorted(rows, key=lambda item: (todo_deadline(item), str(item.get("id", ""))))


def fill_todo_list(widget, rows, empty):
    selected = widget.currentItem()
    selected_id = selected.data(Qt.ItemDataRole.UserRole) if selected else None
    scroll = widget.verticalScrollBar().value()
    widget.blockSignals(True)
    widget.clear()
    for row in rows:
        text = "%s\n%s" % (row.get("text") or "（无内容）", todo_summary(row))
        entry = QListWidgetItem(text)
        entry.setData(Qt.ItemDataRole.UserRole, row.get("id"))
        entry.setToolTip(text)
        widget.addItem(entry)
        if row.get("id") == selected_id:
            widget.setCurrentItem(entry)
    if not rows:
        entry = QListWidgetItem(empty)
        entry.setFlags(Qt.ItemFlag.NoItemFlags)
        widget.addItem(entry)
    widget.verticalScrollBar().setValue(scroll)
    widget.blockSignals(False)


_MANAGER_ROW = Qt.ItemDataRole.UserRole + 1


class TodoListDelegate(QStyledItemDelegate):
    """只绘制管理列表；不为每条事项创建控件，不影响岛的三项预览。"""
    @staticmethod
    def _document(text, size, width, bold=False):
        document = QTextDocument()
        document.setDocumentMargin(0)
        font = QFont(consts.CHAT_FONT_FAMILY)
        font.setPixelSize(size)
        font.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
        document.setDefaultFont(font)
        document.setPlainText(text)
        document.setTextWidth(max(1, width))
        return document

    def _parts(self, index, width):
        data = index.data(_MANAGER_ROW)
        if not data:
            return None
        if data.get("header"):
            return data, self._document(data["header"], 12, width - 24), None
        return (data, self._document(data["title"], 15, width - 92, True),
                self._document(data["meta"], 12, width - 92))

    def sizeHint(self, option, index):
        width = self.parent().viewport().width()
        parts = self._parts(index, width)
        if parts is None:
            return super().sizeHint(option, index)
        data, title, meta = parts
        height = title.size().height() + 20 if data.get("header") else title.size().height() + meta.size().height() + 28
        return QSize(0, math.ceil(height))

    @staticmethod
    def _draw_document(painter, document, x, y, color):
        context = document.documentLayout().PaintContext()
        context.palette.setColor(context.palette.ColorRole.Text, QColor(color))
        painter.save()
        painter.translate(x, y)
        document.documentLayout().draw(painter, context)
        painter.restore()

    def paint(self, painter, option, index):
        parts = self._parts(index, option.rect.width())
        if parts is None:
            return super().paint(painter, option, index)
        data, title, meta = parts
        theme = consts._CHAT_THEME
        fg = theme.get("fg", "#2c3040")
        muted = todo_muted_color(theme)
        painter.save()
        if data.get("header"):
            painter.fillRect(option.rect, QColor(theme.get("window", "#f5f5f5")))
            self._draw_document(painter, title, option.rect.x() + 12, option.rect.y() + 12, muted)
        else:
            opt = QStyleOptionViewItem(option)
            self.initStyleOption(opt, index)
            opt.text = ""
            option.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, option.widget)
            painter.setPen(QColor(theme.get("border", "#e4e7ef")))
            painter.drawLine(option.rect.bottomLeft(), option.rect.bottomRight())
            font = QFont(consts.CHAT_FONT_FAMILY)
            font.setPixelSize(16)
            font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(font)
            painter.setPen(QColor(fg))
            painter.drawText(QRectF(option.rect.x() + 12, option.rect.y() + 12, 62, 26),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, data["clock"])
            x, y = option.rect.x() + 80, option.rect.y() + 12
            self._draw_document(painter, title, x, y, fg)
            self._draw_document(painter, meta, x, y + title.size().height() + 4, muted)
        painter.restore()


def fill_manager_list(widget, rows, empty):
    """按保存的真实日期分组；UserRole始终为ID，标题不可选择。"""
    selected = widget.currentItem()
    selected_id = selected.data(Qt.ItemDataRole.UserRole) if selected else None
    scroll = widget.verticalScrollBar().value()
    blocked = widget.blockSignals(True)
    widget.clear()
    previous_day = object()
    for row in rows:
        day = todo_day(row)
        if day != previous_day:
            date = QDate.fromString(day or "", "yyyy-MM-dd")
            if date.isValid():
                weekday = ("一", "二", "三", "四", "五", "六", "日")[date.dayOfWeek() - 1]
                heading = ("%d年 " % date.year() if date.year() != QDate.currentDate().year() else "")
                heading += "%d月%d日 周%s" % (date.month(), date.day(), weekday)
            else:
                heading = "未设有效日期"
            entry = QListWidgetItem(heading)
            entry.setFlags(Qt.ItemFlag.NoItemFlags)
            entry.setData(_MANAGER_ROW, {"header": heading})
            widget.addItem(entry)
            previous_day = day
        title = row.get("text") or "（无内容）"
        summary = todo_summary(row)
        meta = summary.split(" · ", 1)[1]
        if summary.startswith("下次 "):
            meta = "下次 · " + meta
        if row.get("_record_kind") != "schedule":
            meta += " · " + ("仅文字" if row.get("notify") == "text" else "文字＋提示音")
        stamp = todo_stamp(todo_deadline(row))
        if todo_events.is_event(row):
            ranges = todo_events.calendar_ranges(row)
            stamp = todo_stamp(ranges[0][1]) if ranges else "—"
            meta = summary + "\n下次提醒：" + todo_stamp(todo_deadline(row))
        entry = QListWidgetItem(title + "\n" + summary)
        entry.setData(Qt.ItemDataRole.UserRole, row.get("id"))
        entry.setData(_MANAGER_ROW, {"title": title, "clock": stamp[-5:] if day else "—", "meta": meta})
        entry.setToolTip(title + "\n" + summary)
        widget.addItem(entry)
        if row.get("id") == selected_id:
            widget.setCurrentItem(entry)
    if not rows:
        entry = QListWidgetItem(empty)
        entry.setFlags(Qt.ItemFlag.NoItemFlags)
        widget.addItem(entry)
    widget.verticalScrollBar().setValue(scroll)
    widget.blockSignals(blocked)


class TodoForm(QWidget):
    """桌宠统一编辑表单；岛仅提供入口，事件更新不回填编辑字段。"""
    saved = Signal(str)

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app = app
        self.todo_id = None
        self.kind = "todo"
        self._saving = False
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)
        self.body = QWidget()
        layout = QVBoxLayout(self.body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.body_scroll = QScrollArea()
        self.body_scroll.setWidgetResizable(True)
        self.body_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.body_scroll.setWidget(self.body)
        root.addWidget(self.body_scroll, 1)
        self.footer = QWidget()
        self.footer_layout = QVBoxLayout(self.footer)
        self.footer_layout.setContentsMargins(0, 8, 0, 0)
        self.footer_layout.setSpacing(8)
        root.addWidget(self.footer)
        self.title = QLabel("新建待办")
        self.title.setObjectName("TodoFormTitle")
        layout.addWidget(self.title)
        self.text = QLineEdit()
        self.text.setPlaceholderText("例如：把报告发给同事")
        text_field = self.field(layout, "待办内容", self.text)
        self.length = QLabel("0/100")
        self.length.setProperty("todoTone", "muted")
        text_header = QHBoxLayout()
        text_header.addWidget(self.text._todo_label)
        text_header.addStretch()
        text_header.addWidget(self.length)
        text_field.insertLayout(0, text_header)
        self.text.textChanged.connect(self._update_length)
        self.line = QLineEdit()
        self.line.setPlaceholderText("留空使用默认提醒台词")
        self.field(layout, "提醒台词（可选，最多120字）", self.line)
        self.mode = TodoSegments(self)
        self.mode.addItem("日期与时刻", "date")
        self.mode.addItem("几分钟后", "minutes")
        self.mode.addItem("事件区间", "event")
        # 内部模式仍用于原保存/草稿比较，不再作为三个同级选择展示。
        self.mode.hide()
        self.legacy_event = QWidget()
        legacy = QVBoxLayout(self.legacy_event)
        legacy.setContentsMargins(0, 8, 0, 0)
        legacy.addWidget(QLabel("事件时间"))
        self.legacy_event_note = QLabel("未设置")
        self.legacy_event_note.setProperty("todoTone", "muted")
        legacy.addWidget(self.legacy_event_note)
        self.set_event = QPushButton("设置事件时间")
        self.set_event.setProperty("quiet", True)
        self.set_event.clicked.connect(lambda: self.mode.setCurrentIndex(self.mode.findData("event")))
        legacy.addWidget(self.set_event, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.legacy_event)
        self.legacy_reminders = QWidget()
        reminders = QVBoxLayout(self.legacy_reminders)
        reminders.setContentsMargins(0, 8, 0, 0)
        reminders.setSpacing(8)
        reminders.addWidget(QLabel("提醒时间"))
        self.reminder_choice = QComboBox()
        self.reminder_choice.addItem("指定日期与时刻", "date")
        self.reminder_choice.addItem("几分钟后", "minutes")
        self.reminder_choice.setAccessibleName("提醒时间的快捷选择")
        self.reminder_choice.view().window().installEventFilter(self)
        self.reminder_choice.currentIndexChanged.connect(self._reminder_choice_changed)
        reminders.addWidget(self.reminder_choice)
        self.minutes = QSpinBox()
        self.minutes.setRange(1, 600)
        self.minutes.setSuffix(" 分钟后")
        self.minutes.setKeyboardTracking(False)
        self.field(reminders, "多久后提醒", self.minutes)
        self.date = TodoDateEdit(app)
        self.date_row = QWidget()
        dates = QVBoxLayout(self.date_row)
        dates.setContentsMargins(0, 0, 0, 0)
        dates.setSpacing(4)
        self.datetime_row = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.datetime_row.setSpacing(8)
        self.field(self.datetime_row, "日期", self.date)
        dates.addLayout(self.datetime_row)
        quick_dates = QHBoxLayout()
        self.today = QPushButton("今天")
        self.tomorrow = QPushButton("明天")
        for button, offset in ((self.today, 0), (self.tomorrow, 1)):
            button.setProperty("quiet", True)
            button.clicked.connect(lambda _checked=False, days=offset: self.date.setDate(QDate.currentDate().addDays(days)))
            quick_dates.addWidget(button)
        quick_dates.addStretch()
        dates.addLayout(quick_dates)
        reminders.addWidget(self.date_row)
        self.date.setAccessibleName("提醒日期，点击选择")
        self.clock_choices = TodoClockChoices()
        self.clock_choices.setEditable(True)
        self.clock_choices.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.clock_choices.setCompleter(None)  # 不自动补全或改写输入到一半的时刻。
        for title, clocks in (("上午", ("08:00", "09:00", "10:00")),
                              ("下午", ("13:00", "14:00", "16:00")),
                              ("晚上", ("18:00", "20:00", "21:00"))):
            self.clock_choices.addItem(title)
            self.clock_choices.model().item(self.clock_choices.count() - 1).setFlags(Qt.ItemFlag.NoItemFlags)
            for clock in clocks:
                self.clock_choices.addItem(clock, clock)
        self.clock_choices.setMaxVisibleItems(12)
        self.clock = self.clock_choices.lineEdit()
        self.clock.setObjectName("TodoClockInput")
        self.clock.setPlaceholderText("例如09:00或18:30（24小时制）")
        self.clock_choices.setToolTip("冒号固定，只需填写两位小时和两位分钟，如09:50；可粘贴0950。Ctrl+A修改，Enter保存。")
        self.field(self.datetime_row, "时刻 · 24小时制", self.clock_choices)
        self.datetime_row.setStretch(0, 5)
        self.datetime_row.setStretch(1, 4)
        self.clock_choices._todo_label.setBuddy(self.clock)
        self.clock.setAccessibleName("提醒时刻，可直接输入或粘贴")
        layout.addWidget(self.legacy_reminders)
        from petcore.event_editor import EventEditor
        self.event_editor = EventEditor(app)
        self.event_editor.changed.connect(self._date_preview)
        layout.addWidget(self.event_editor)
        self.repeat = QComboBox()
        for label, value in (("不重复", "once"), ("每天", "daily"), ("周一至周五", "workday")):
            self.repeat.addItem(label, value)
        self.notify = QComboBox()
        self.notify.addItem("仅文字", "text")
        self.notify.addItem("文字＋提示音", "sound")
        self.options_toggle = QPushButton("更多设置 · 展开")
        self.options_toggle.setProperty("quiet", True)
        self.options_toggle.setCheckable(True)
        self.options_toggle.setAccessibleName("展开或收起重复与提醒方式")
        self.options_toggle.toggled.connect(self._toggle_options)
        self.options_summary = QLabel()
        self.options_summary.setWordWrap(True)
        self.options_summary.setProperty("todoTone", "muted")
        self.options_header = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.options_header.addWidget(self.options_toggle)
        self.options_header.addWidget(self.options_summary, 1)
        layout.addLayout(self.options_header)
        self.options_panel = QWidget()
        options = QBoxLayout(QBoxLayout.Direction.LeftToRight, self.options_panel)
        options.setContentsMargins(0, 0, 0, 0)
        self.options_row = options
        for label, control in (("重复", self.repeat), ("提醒方式", self.notify)):
            group = QWidget()
            column = QVBoxLayout(group)
            column.setContentsMargins(0, 0, 0, 0)
            self.field(column, label, control)
            options.addWidget(group, 1)
            if control is self.notify:
                self.notify_column = group
        layout.addWidget(self.options_panel)
        self.options_panel.hide()
        self.notify.setToolTip("灵动岛开启时在岛显示，关闭时由桌宠气泡承接；不同时显示两份。")
        for combo in (self.clock_choices, self.repeat, self.notify):
            combo.view().window().installEventFilter(self)
        self.time_note = TodoMessage()
        self.time_note.setWordWrap(True)
        self.time_note.setTextFormat(Qt.TextFormat.PlainText)
        self.time_note.setProperty("todoTone", "muted")
        layout.addWidget(self.time_note)
        self.feedback = TodoMessage()
        self.feedback.setWordWrap(True)
        self.feedback.setTextFormat(Qt.TextFormat.PlainText)
        self.feedback.setAccessibleName("待办保存结果")
        self.feedback.setProperty("todoFeedback", True)
        self.feedback.hide()
        self.footer_layout.addWidget(self.feedback)
        row = QHBoxLayout()
        self.submit = QPushButton("添加待办")
        self.submit.setProperty("primary", True)
        self.submit.clicked.connect(self.save)
        row.addWidget(self.submit)
        self.footer_layout.addLayout(row)
        layout.addStretch()
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.date.dateChanged.connect(self._date_preview)
        self.clock.textChanged.connect(self._date_preview)
        self.minutes.valueChanged.connect(self._date_preview)
        self.repeat.currentIndexChanged.connect(self._date_preview)
        self.notify.currentIndexChanged.connect(self._options_summary)
        QShortcut(QKeySequence("Ctrl+S"), self, activated=self.save)
        for control in (self.text, self.line, self.mode, self.minutes, self.date, self.clock, self.clock_choices,
                        self.repeat, self.notify, self.submit, self.reminder_choice):
            control.setMinimumWidth(0)
            control.installEventFilter(self)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
        self.load()

    def _reminder_choice_changed(self, *_args):
        if self.kind != "schedule" and self.mode.currentData() != "event":
            self.mode.setCurrentIndex(self.mode.findData(self.reminder_choice.currentData()))

    def _toggle_options(self, expanded):
        self.options_panel.setVisible(expanded)
        self.options_toggle.setText("更多设置 · 收起" if expanded else "更多设置 · 展开")

    def _options_summary(self, *_args):
        repeat = "仅一次" if self.mode.currentData() == "minutes" and self.kind != "schedule" else self.repeat.currentText()
        self.options_summary.setText(repeat + (" · " + self.notify.currentText() if self.kind != "schedule" else ""))

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self.event_editor.isAncestorOf(watched) and isinstance(watched, (QLineEdit, QComboBox)):
                if any(date.popup.isVisible() for date in self.event_editor.findChildren(TodoDateEdit)):
                    return super().eventFilter(watched, event)
                if any(combo.view().isVisible() for combo in self.event_editor.findChildren(QComboBox)):
                    return super().eventFilter(watched, event)
                if not event.isAutoRepeat() and not isinstance(watched, QPushButton):
                    self.save()
                    return True
        if (event.type() == QEvent.Type.Show and any(watched is combo.view().window()
                for combo in (self.clock_choices, self.repeat, self.notify, self.reminder_choice))):
            if not consts.TEST_MODE:
                self.app.apply_capture_exclude(watched)
        if (event.type() == QEvent.Type.KeyPress
                and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and watched in (self.text, self.line, self.mode, self.minutes, self.clock, self.clock_choices,
                                self.repeat, self.notify, self.reminder_choice)):
            if (self.clock_choices.view().isVisible()
                    or self.repeat.view().isVisible() or self.notify.view().isVisible()
                    or self.reminder_choice.view().isVisible()):
                return super().eventFilter(watched, event)
            if not event.isAutoRepeat():
                self.save()
            return True
        return super().eventFilter(watched, event)

    @staticmethod
    def field(layout, title, control):
        label = QLabel(title)
        label.setBuddy(control)
        control.setAccessibleName(title)
        control._todo_label = label
        group = QVBoxLayout()
        group.setContentsMargins(0, 0, 0, 0)
        group.setSpacing(4)
        group.addWidget(label)
        group.addWidget(control)
        error = TodoMessage()
        error.setWordWrap(True)
        error.setProperty("todoTone", "error")
        error.hide()
        control._todo_error = error
        if isinstance(control, QComboBox) and control.isEditable():
            control.lineEdit()._todo_error = error
        group.addWidget(error)
        layout.addLayout(group)
        return group

    def _clear_errors(self):
        for label in self.body.findChildren(QLabel):
            if label.property("todoTone") == "error":
                label.clear()
                label.hide()

    def _field_error(self, control, text):
        error = getattr(control, "_todo_error", None)
        if error is not None:
            error.setText(text)
            error.show()
        control.setFocus()
        self.body_scroll.ensureWidgetVisible(control, 0, 24)

    def _update_length(self, *_args):
        limit = 40 if self.kind == "schedule" else 100
        self.length.setText("%d/%d" % (len(self.text.text()), limit))
        self.text.setAccessibleDescription("最多%d字，当前%d字" % (limit, len(self.text.text())))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "datetime_row"):
            self.datetime_row.setDirection(QBoxLayout.Direction.TopToBottom if self.width() < 340
                                           else QBoxLayout.Direction.LeftToRight)
        if hasattr(self, "options_row"):
            self.options_row.setDirection(QBoxLayout.Direction.TopToBottom if self.width() < 340
                                          else QBoxLayout.Direction.LeftToRight)
            self.options_header.setDirection(QBoxLayout.Direction.TopToBottom if self.width() < 340
                                             else QBoxLayout.Direction.LeftToRight)

    def draft(self):
        self.minutes.interpretText()
        values = (self.text.text(), "date" if self.kind == "schedule" else self.mode.currentData(), self.minutes.value(),
                self.clock_choices.clock_text(), self.date.date().toString("yyyy-MM-dd"),
                self.repeat.currentData(), self.notify.currentData())
        return values + (self.line.text(),) if self.kind == "schedule" else values + (self.event_editor.draft(),)

    def schedule_changed(self, draft):
        """比较用户实际安排，而非内容、通知方式或时刻的等价写法。"""
        baseline = self._baseline
        if draft[1] != baseline[1]:
            return True
        if draft[1] == "minutes":
            return draft[2] != baseline[2]
        if draft[1] == "event":
            return draft[7] != baseline[7] or draft[5] != baseline[5]
        def clock_value(value):
            try:
                return normalize_clock(value)
            except ValueError:
                return value
        return (draft[4], clock_value(draft[3]), draft[5]) != (
            baseline[4], clock_value(baseline[3]), baseline[5])

    @property
    def dirty(self):
        return self.draft() != self._baseline

    def load(self, item=None, draft=None, day=None, *, kind=None):
        if kind is not None:
            self.kind = kind
        self.todo_id = item.get("id") if item else None
        self._event_item = bool(item and todo_events.is_event(item))
        schedule = self.kind == "schedule"
        noun = "定时" if schedule else "待办"
        self.text._todo_label.setText("名称" if schedule else "待办内容")
        self.text.setAccessibleName(self.text._todo_label.text())
        self.text.setPlaceholderText("例如：吃饭" if schedule else "例如：把报告发给同事")
        self.text.setText(item.get("name" if schedule else "text") or "" if item else "")
        self.line.setText((item or {}).get("line") or "")
        self.line.setVisible(schedule)
        self.line._todo_label.setVisible(schedule)
        self.mode.hide()
        self.options_toggle.setChecked(False)
        self._clear_errors()
        self.notify.setVisible(not schedule)
        self.notify._todo_label.setVisible(not schedule)
        self.notify_column.setVisible(not schedule)
        self.feedback.setAccessibleName(noun + "保存结果")
        self.minutes.setValue(10)
        original_day = None
        try:
            original_due = float((item or {}).get("next_due" if schedule else "due") or 0)
            if item and math.isfinite(original_due) and original_due > 0:
                original_day = datetime.datetime.fromtimestamp(original_due)
        except (ValueError, TypeError, OverflowError, OSError):
            pass
        default_time = (datetime.datetime.now() + datetime.timedelta(hours=1)).replace(second=0, microsecond=0)
        loaded_day = (QDate(original_day.year, original_day.month, original_day.day)
                      if original_day and original_day.year >= 1900 else QDate(default_time.year, default_time.month, default_time.day))
        self.date.setDate(day if day is not None else loaded_day)
        try:
            clock = (original_day.strftime("%H:%M") if original_day and item.get("repeat") == "once"
                     else normalize_clock((item or {}).get("at", default_time.strftime("%H:%M"))))
        except (ValueError, AttributeError):
            clock = "12:00"
        self.clock_choices.setCurrentIndex(self.clock_choices.findText(clock))
        self.clock_choices.setEditText(clock)
        self.mode.setCurrentIndex(0)
        self.event_editor.load(item=item, day=day)
        if not schedule and (self._event_item or item is None):
            self.mode.setCurrentIndex(self.mode.findData("event"))
        for button, value in zip(self.mode.buttons, self.mode._values):
            button.setEnabled(not self._event_item or value == "event")
            button.setToolTip("多提醒事件不能切回单提醒覆盖原计划。" if self._event_item and value != "event" else "")
        self.repeat.setCurrentIndex(max(0, self.repeat.findData((item or {}).get("repeat", "daily" if schedule else "once"))))
        self.notify.setCurrentIndex(self.notify.findData((item or {}).get("notify", "sound")))
        if self.notify.currentIndex() < 0:
            self.notify.setCurrentIndex(self.notify.findData("sound"))
        self._update_length()
        self.title.setText(("编辑" if item else "新建") + noun)
        self.submit.setText("保存修改" if item else "添加" + noun)
        self.feedback.clear()
        self._mode_changed()
        self._baseline = self.draft()
        if draft:
            self.text.setText(draft[0])
            self.mode.setCurrentIndex(self.mode.findData(draft[1] if not schedule else "date"))
            self.minutes.setValue(draft[2])
            self.clock.setText(draft[3])
            if len(draft) >= 5:
                self.date.setDate(QDate.fromString(draft[4], "yyyy-MM-dd"))
            self.repeat.setCurrentIndex(max(0, self.repeat.findData(draft[5] if len(draft) >= 6 else draft[1])))
            if len(draft) >= 7:
                self.notify.setCurrentIndex(max(0, self.notify.findData(draft[6])))
            if schedule and len(draft) >= 8:
                self.line.setText(draft[7])
            elif not schedule and len(draft) >= 8 and isinstance(draft[7], dict):
                self.event_editor.load(draft=draft[7])
        for control in self.event_editor.findChildren(QWidget):
            control.installEventFilter(self)
        for combo in self.event_editor.findChildren(QComboBox):
            combo.view().window().installEventFilter(self.event_editor)
        self._date_preview()
        self.body_scroll.verticalScrollBar().setValue(0)

    def follow_calendar(self, day):
        """只联动未修改的空新增；程序带日期本身不制造未保存草稿。"""
        if self.todo_id or self.text.text() or self.dirty:
            return False
        if self.mode.currentData() == "event":
            if self.event_editor.start.date.date() != day:
                self.load(day=day, kind=self.kind)
        elif self.mode.currentData() != "date" or self.date.date() != day:
            self.load(day=day, kind=self.kind)
        return True

    def _mode_changed(self, *_args):
        mode = "date" if self.kind == "schedule" else self.mode.currentData()
        self.legacy_event.setVisible(self.kind != "schedule" and mode != "event")
        self.legacy_reminders.setVisible(mode != "event")
        self.reminder_choice.setVisible(self.kind != "schedule")
        self.reminder_choice.blockSignals(True)
        self.reminder_choice.setCurrentIndex(max(0, self.reminder_choice.findData(mode)))
        self.reminder_choice.blockSignals(False)
        self.minutes.setVisible(mode == "minutes")
        self.minutes._todo_label.setVisible(mode == "minutes")
        self.date_row.setVisible(mode == "date")
        self.event_editor.setVisible(mode == "event")
        self.repeat.setEnabled(mode != "minutes")
        self.repeat.setToolTip("几分钟后为一次性提醒；切回日期与时刻仍保留重复选择。" if mode == "minutes"
                               else "重复只推进相对事件开始/结束的提醒；指定日期提醒只执行那一次。周一至周五不判断法定节假日。" if mode == "event"
                               else "周一至周五，不包含法定节假日判断。")
        self._date_preview()

    def _date_preview(self, *_args):
        if not hasattr(self, "event_editor"):
            return
        self._options_summary()
        if self.kind != "schedule" and self.mode.currentData() == "event":
            self.event_editor.refresh_preview()
            self.time_note.setText("保存后设置事件时间；原提醒时间保留在独立提醒中。"
                                   if self.todo_id and not self._event_item else "")
            return
        if self.kind != "schedule" and self.mode.currentData() == "minutes":
            description = ""
        else:
            try:
                clock = normalize_clock(self.clock_choices.clock_text())
            except ValueError:
                self.time_note.setText("填写完整时刻后显示日期说明，例如09:00或18:30。")
                return
            description = ""
        if self.todo_id and hasattr(self, "_baseline"):
            if self.schedule_changed(self.draft()):
                description = "时间已修改，保存后重新安排。"
        self.time_note.setText(description)
        self.time_note.setToolTip("按电脑本地时间提醒，不自动顺延；原免打扰和提醒规则仍生效。\n"
                                  "只改内容保留原到期、稍后与完成状态；改时间才清除原标记。")

    def save(self):
        if self._saving:
            return
        self._clear_errors()
        draft = self.draft()
        text, mode, minutes, clock, day, repeat, notify = draft[:7]
        schedule = self.kind == "schedule"
        line = draft[7] if schedule else ""
        reschedule = not self.todo_id or self.schedule_changed(draft)
        text = text.strip()
        if not text or len(text) > (40 if schedule else 100):
            self.feedback.setText("请输入1–40字的定时名称；其他输入已保留。" if schedule
                                  else "请输入1–100字的待办内容；其他输入已保留。")
            self._field_error(self.text, "请填写1–%d字。" % (40 if schedule else 100))
            return
        if schedule and len(line) > 120:
            self.feedback.setText("提醒台词最多120字；其他输入已保留。")
            self._field_error(self.line, "提醒台词最多120字。")
            return
        if mode == "date":
            try:
                clock = normalize_clock(clock)
            except ValueError as error:
                self.feedback.setText(str(error))
                self._field_error(self.clock, str(error))
                return
        presenting = self.app.schedule_is_presenting if schedule else self.app.todo_is_presenting
        if self.todo_id and reschedule and presenting(self.todo_id):
            self.feedback.setText("这条提醒正在处理。请先处理提醒，再修改时间；草稿已保留。")
            return
        if mode == "date" and reschedule:
            try:
                due = absolute_due(day, clock)
                if repeat == "workday" and self.date.date().dayOfWeek() > 5:
                    raise ValueError("周一至周五重复请选择工作日起始日期；不会自动改日期。")
            except (ValueError, OverflowError, OSError) as error:
                self.feedback.setText(str(error))
                self._field_error(self.date, str(error))
                return
        self._saving = True
        self.submit.setEnabled(False)
        try:
            if schedule:
                tid = self.todo_id
                if tid:
                    changes = dict(due_ts=due, at=clock, repeat=repeat) if reschedule else {}
                    saved = self.app.edit_schedule(tid, text, line, **changes)
                else:
                    tid = self.app.add_schedule(text, clock, repeat, line, due_ts=due)
                    saved = bool(tid)
            elif mode == "event":
                if self.todo_id and not reschedule:
                    saved = self.app.edit_event_todo(self.todo_id, text, notify=notify)
                    tid = self.todo_id
                else:
                    interval, alarms = self.event_editor.values()
                    if self.todo_id:
                        tid = self.todo_id
                        saved = self.app.edit_event_todo(tid, text, event=interval, alarms=alarms,
                                                        repeat=repeat, notify=notify)
                    else:
                        tid = self.app.add_event_todo(text, interval, alarms, repeat, notify=notify)
                        saved = bool(tid)
            elif not reschedule:
                saved = self.app.edit_todo(self.todo_id, text, notify=notify)
                tid = self.todo_id
            else:
                if mode == "minutes":
                    repeat = "once"
                    due = time.time() + minutes * 60
                at = datetime.datetime.fromtimestamp(due).strftime("%H:%M") if mode == "minutes" else clock
                if self.todo_id:
                    tid = self.todo_id
                    saved = self.app.edit_todo(tid, text, due_ts=due, repeat=repeat, at=at, notify=notify)
                else:
                    tid = self.app.add_todo(text, due, repeat, at, notify=notify)
                    saved = bool(tid)
            if not saved:
                self.feedback.setText("未能保存：请检查条数限制、文件权限或记录是否已删除。草稿已保留，可重试。")
                return
            if mode == "date":
                self.clock.setText(clock)
            self._baseline = self.draft()
            self.feedback.setText("已保存。")
            self.saved.emit(tid)
        except (ValueError, OverflowError, OSError) as error:
            self.feedback.setText(str(error) + " 草稿已保留。")
            focused = QApplication.focusWidget()
            if focused is not None and self.body.isAncestorOf(focused):
                self._field_error(focused, str(error))
        except Exception:
            self.feedback.setText("保存失败，草稿已保留；请重试。")
        finally:
            self._saving = False
            self.submit.setEnabled(True)


class TodoManagerWindow(QDialog):
    """桌宠持有的单实例管理窗口；关闭不退出桌宠。"""
    def __init__(self, app):
        super().__init__(None)
        self.app = app
        self._snapshot = None
        self._capture_hidden = False
        self._capture_focus = None
        self._loaded_id = None
        self._kind = "todo"
        self._calendar_day = QDate.currentDate()
        self._date_pick_active = False
        self.setWindowTitle("大肥鱼桌宠 · 待办与定时管理")
        self.setFont(QFont(consts.CHAT_FONT_FAMILY, 10))
        self.resize(850, 580)
        self.setMinimumSize(420, 350)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(16)
        row = QHBoxLayout()
        self.record_kind = TodoSegments()
        self.record_kind.addItem("待办", "todo")
        self.record_kind.addItem("定时", "schedule")
        self.record_kind.setAccessibleName("管理待办或定时")
        row.addWidget(self.record_kind)
        self.status = QLabel()
        self.status.setWordWrap(True)
        row.addWidget(self.status, 1)
        self.add_button = QPushButton("新建待办")
        self.add_button.clicked.connect(lambda: self.start_new())
        row.addWidget(self.add_button)
        root.addLayout(row)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 8, 0)
        left_layout.setSpacing(8)
        self.views = QTabBar()
        self.views.addTab("列表")
        self.views.addTab("日历")
        self.views.setAccessibleName("待办列表或日历视图")
        self.views.setExpanding(False)
        tools = QHBoxLayout()
        tools.addWidget(self.views)
        tools.addStretch()
        self.filter = QComboBox()
        self.filter.setAccessibleName("待办分类")
        for title, group in (("待处理", "pending"), ("历史记录", "history"), ("已停用", "paused"), ("全部", "all")):
            self.filter.addItem(title, group)
        self.filter.setMinimumWidth(0)
        tools.addWidget(self.filter)
        left_layout.addLayout(tools)
        self.calendar = TodoCalendar()
        self.calendar.setSelectedDate(self._calendar_day)
        self.calendar.hide()
        left_layout.addWidget(self.calendar)
        self.day_hint = QLabel()
        self.day_hint.setWordWrap(True)
        self.day_hint.setTextFormat(Qt.TextFormat.PlainText)
        self.day_hint.hide()
        left_layout.addWidget(self.day_hint)
        self.list = QListWidget()
        self.list.setWordWrap(True)
        self.list.setAccessibleName("完整待办列表")
        self.list.setMinimumHeight(150)
        self.list.setItemDelegate(TodoListDelegate(self.list))
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setResizeMode(QListWidget.ResizeMode.Adjust)
        left_layout.addWidget(self.list)
        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        left_scroll.setWidget(left)
        self.splitter.addWidget(left_scroll)
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(8, 0, 0, 0)
        self.details = TodoMessage()
        self.details.setProperty("todoTone", "muted")
        self.details.setWordWrap(True)
        self.details.setTextFormat(Qt.TextFormat.PlainText)
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.form = TodoForm(app)
        self.form.date.use_calendar = self._use_visible_calendar
        right_layout.addWidget(self.form, 1)
        self.form.footer_layout.insertWidget(0, self.details)
        row = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.actions_row = row
        self.complete = QPushButton("确认完成")
        self.complete.setAccessibleName("确认完成已提醒的待办")
        self.complete.clicked.connect(self.complete_selected)
        row.addWidget(self.complete)
        row.addStretch()
        self.more = QPushButton("更多操作")
        self.more.setProperty("quiet", True)
        self.more_menu = QMenu(self.more)
        self.toggle = self.more_menu.addAction("停用待办", self.toggle_selected)
        self.remove = self.more_menu.addAction("删除待办", self.remove_selected)
        self.more.setMenu(self.more_menu)
        self.more_menu.installEventFilter(self)
        row.addWidget(self.more)
        self.form.footer_layout.addLayout(row)
        self.splitter.addWidget(right)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setSizes([360, 420])
        root.addWidget(self.splitter, 1)
        self.notice = TodoMessage()
        self.notice.hide()
        self.notice.setWordWrap(True)
        self.notice.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(self.notice)
        close = QPushButton("关闭")
        close.clicked.connect(self.close)
        root.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
        self.filter.currentIndexChanged.connect(self.refresh)
        self.record_kind.currentIndexChanged.connect(self._kind_changed)
        self.views.currentChanged.connect(self._view_changed)
        self.calendar.selectionChanged.connect(self._calendar_selected)
        self.calendar.currentPageChanged.connect(lambda *_args: self.refresh())
        self.calendar.clicked.connect(self._calendar_selected)
        self.calendar.activated.connect(self._calendar_selected)
        self.list.currentItemChanged.connect(self._select_changed)
        self.form.saved.connect(self._saved)
        app.state.todo_changed.connect(self._state_changed)
        QApplication.instance().aboutToQuit.connect(self._quit)
        QApplication.instance().focusChanged.connect(self._calendar_focus_changed)
        QShortcut(QKeySequence("Escape"), self.calendar,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut,
                  activated=self._cancel_calendar_pick)
        self._apply_theme()
        self.refresh()
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)

    def _apply_theme(self):
        theme = consts._CHAT_THEME
        values = {key: theme.get(key, fallback) for key, fallback in (
            ("fg", "#2c3040"), ("card", "#ffffff"), ("border", "#e4e7ef"),
            ("focus_bg", "#eef0fd"), ("accent", "#5686fe"), ("accent_fg", "#ffffff"),
            ("sub", "#626779"))}
        values["bg"] = theme.get("window", "#f5f5f5")
        values["sub"] = todo_muted_color(theme)
        values["error"] = theme.get("error_fg", values["fg"])
        from petcore.form_layout import form_sizing_qss
        self.setStyleSheet(consts.theme_qss(theme) + form_sizing_qss() + """
            QDialog { background: %(bg)s; color: %(fg)s; }
            QLabel { color: %(fg)s; background: transparent; }
            QLabel[todoTone="muted"] { color: %(sub)s; font-size: 12px; }
            QLabel[todoTone="error"] { color: %(error)s; font-size: 12px; }
            QLabel#TodoFormTitle { font-size: 17px; font-weight: 600; }
            QListWidget { background: %(card)s; color: %(fg)s; border: 1px solid %(border)s; border-radius: 8px; }
            QListWidget::item { padding: 0; }
            QListWidget::item:selected { background: %(focus_bg)s; color: %(fg)s; }
            QListWidget:focus { border: 1px solid %(accent)s; }
            QScrollArea, QScrollArea > QWidget > QWidget { background: %(bg)s; }
            QPushButton[primary="true"] { background: %(accent)s; color: %(accent_fg)s; }
            QWidget#TodoSegments { background: %(focus_bg)s; border-radius: 6px; }
            QWidget#TodoSegments QPushButton { background: transparent; color: %(sub)s;
                border: 1px solid transparent; border-radius: 4px; padding: 5px 10px; }
            QWidget#TodoSegments QPushButton:checked { background: %(card)s; color: %(fg)s; }
            QWidget#TodoSegments QPushButton:focus { border: 1px solid %(accent)s; }
            QPushButton[quiet="true"] { background: transparent; color: %(sub)s;
                border: 1px solid transparent; padding: 4px 8px; }
            QPushButton[quiet="true"]:hover { background: %(focus_bg)s; color: %(fg)s; }
            QPushButton[quiet="true"]:focus { border: 1px solid %(accent)s; }
            QLineEdit#TodoClockInput { background: %(card)s; color: %(fg)s;
                border: 1px solid %(border)s; border-radius: 4px; padding: 8px; }
            QLineEdit#TodoClockInput:focus { border: 1px solid %(accent)s; }
            QTabBar::tab { background: transparent; color: %(fg)s; padding: 8px 16px; }
            QTabBar::tab:selected { border-bottom: 2px solid %(accent)s; }
            QTabBar::tab:focus { border: 1px solid %(accent)s; }
            QCalendarWidget QWidget { background: %(card)s; color: %(fg)s; }
            QCalendarWidget QToolButton { color: %(fg)s; background: %(card)s; padding: 4px; }
            QCalendarWidget QAbstractItemView { selection-background-color: %(accent)s;
                selection-color: %(accent_fg)s; alternate-background-color: %(card)s; }
            QCalendarWidget QSpinBox { padding: 2px; }
            QFrame#EventRangePopup { background: %(card)s; color: %(fg)s;
                border: 1px solid %(border)s; border-radius: 8px; }
            QFrame#EventRangePopup QCalendarWidget,
            QFrame#EventRangePopup QLabel,
            QFrame#EventRangePopup QPushButton,
            QFrame#EventRangePopup QComboBox { border-radius: 4px; }
        """ % values)

    def items(self):
        extras = self.app.state.data("todo")
        if self._kind == "schedule":
            # 只读投影：复用列表/日历，不向真实日程写入待办字段。
            return [dict(row, text=row.get("name"), due=row.get("next_due"), _record_kind="schedule")
                    for row in extras.get("schedules") or []]
        return extras.get("todos") or []

    def _kind_changed(self, _index):
        requested = self.record_kind.currentData()
        if not self.set_kind(requested):
            self.record_kind.blockSignals(True)
            self.record_kind.setCurrentIndex(self.record_kind.findData(self._kind))
            self.record_kind.blockSignals(False)

    def set_kind(self, kind):
        if kind not in ("todo", "schedule"):
            return False
        if kind == self._kind:
            return True
        if not self.can_leave():
            return False
        self._kind = kind
        self._loaded_id = None
        self._snapshot = None
        self._date_pick_active = False
        self.record_kind.blockSignals(True)
        self.record_kind.setCurrentIndex(self.record_kind.findData(kind))
        self.record_kind.blockSignals(False)
        self.list.blockSignals(True)
        self.list.clear()
        self.list.blockSignals(False)
        self.form.load(kind=kind, day=self._calendar_day if self.views.currentIndex() == 1 else None)
        self.notice.clear()
        self.refresh()
        self.form.text.setFocus()
        return True

    def item(self, tid=None):
        tid = self._loaded_id if tid is None else tid
        return next((row for row in self.items() if row.get("id") == tid), None)

    def refresh(self, *_args):
        noun = "定时" if self._kind == "schedule" else "待办"
        self.add_button.setText("新建" + noun)
        self.views.setAccessibleName(noun + "列表或日历视图")
        self.filter.setAccessibleName(noun + "分类")
        self.calendar.setAccessibleName(noun + "月历，有记录的日期显示条数")
        self.list.setAccessibleName("所选日期的" + noun + "列表" if self.views.currentIndex() == 1 else "完整" + noun + "列表")
        rows = todo_rows(self.items(), self.filter.currentData())
        in_calendar = self.views.currentIndex() == 1
        if in_calendar:
            counts = {}
            month_start = QDate(self.calendar.yearShown(), self.calendar.monthShown(), 1).addDays(-7)
            month_end = month_start.addDays(49)
            for row in rows:
                if todo_events.is_event(row):
                    marked = set()
                    for _cycle, start, end in todo_events.calendar_ranges(row):
                        first = max(datetime.datetime.fromtimestamp(start).date(),
                                    month_start.toPython())
                        last = min(datetime.datetime.fromtimestamp(end - .001).date(), month_end.toPython())
                        while first <= last:
                            marked.add(first.isoformat())
                            first += datetime.timedelta(days=1)
                    for day in marked:
                        counts[day] = counts.get(day, 0) + 1
                else:
                    day = todo_day(row)
                    if day is not None:
                        counts[day] = counts.get(day, 0) + 1
            self.calendar.set_counts(counts)
            date = self._calendar_day.toString("yyyy-MM-dd")
            invalid = sum(todo_day(row) is None for row in rows)
            rows = [row for row in rows if (todo_events.cycle_on_day(row, date)
                    if todo_events.is_event(row) else todo_day(row) == date)]
            self.day_hint.setText("%s · %s · %d 项%s" % (
                date, self.filter.currentText(), len(rows),
                "\n另有%d项日期无效，请在列表查看。" % invalid if invalid else ""))
            self.day_hint.setToolTip("事件按覆盖日期显示；结束为00:00不占次日。只显示保存过的实例，不无限展开重复。旧待办按提醒日期。")
        snapshot = (self._kind, in_calendar, self.filter.currentData(), self._calendar_day.toString("yyyy-MM-dd"),
                    QDate.currentDate().year(),
                    tuple((row.get("id"), row.get("text"), row.get("notify"), todo_summary(row)) for row in rows))
        if snapshot != self._snapshot:
            self._snapshot = snapshot
            fill_manager_list(self.list, rows, ("当天暂无" if in_calendar else "这个分类暂无") + noun + "。")
        self.status.setText("待处理 %d · 共 %d/%d 条" % (
            len(todo_rows(self.items(), "pending")), len(self.items()), consts.TODO_MAX))
        self.status.setToolTip("时间到达后仍按原提醒规则显示。")
        self._details()

    def _view_changed(self, index):
        self._date_pick_active = False
        self.calendar.setVisible(index == 1)
        self.day_hint.setVisible(index == 1)
        self.list.setAccessibleName("所选日期的待办列表" if index == 1 else "完整待办列表")
        if index == 1:
            row = self.item()
            if row is not None:
                self._locate_calendar(row)
            else:
                self.form.follow_calendar(self._calendar_day)
        self.refresh()

    def _calendar_selected(self, *_args):
        self._calendar_day = self.calendar.selectedDate()
        if self._date_pick_active and _args and isinstance(_args[0], QDate):
            self._date_pick_active = False
            target = getattr(self, "_date_pick_target", self.form.date)
            target.setDate(self._calendar_day)
            target.setFocus()
        else:
            self.form.follow_calendar(self._calendar_day)
        self.refresh()  # 编辑和草稿只浏览；空白新增直接带日期。

    def _use_visible_calendar(self, target=None):
        if self.views.currentIndex() != 1:
            return False
        target = target or self.form.date
        self._date_pick_target = target
        self.calendar.blockSignals(True)
        self.calendar.setSelectedDate(target.date())
        self.calendar.showSelectedDate()
        self.calendar.blockSignals(False)
        self._calendar_day = target.date()
        self.refresh()
        self.calendar.setFocus()
        self._date_pick_active = True
        self.form.time_note.setText("请在左侧月历点选日期；其他输入保留。")
        return True

    def _calendar_focus_changed(self, _old, new):
        if self._date_pick_active and not (new is self.calendar or (new is not None and self.calendar.isAncestorOf(new))):
            self._date_pick_active = False
            self.form._date_preview()

    def _cancel_calendar_pick(self):
        if self._date_pick_active:
            self._date_pick_active = False
            getattr(self, "_date_pick_target", self.form.date).setFocus()
            self.form._date_preview()
        else:
            self.close()

    def _details(self):
        row = self.item()
        noun = "定时" if self._kind == "schedule" else "待办"
        self.toggle.setEnabled(row is not None)
        self.remove.setEnabled(row is not None)
        self.toggle.setVisible(row is not None)
        self.remove.setVisible(row is not None)
        self.more.setVisible(row is not None)
        self.toggle.setText(("停用" if (row or {}).get("enabled", True) else "启用") + noun)
        self.remove.setText("删除" + noun)
        if row and row.get("event_error"):
            self.toggle.setEnabled(False)
            self.toggle.setToolTip("事件数据无效，请先检查区间和提醒计划后保存。")
        else:
            self.toggle.setToolTip("")
        can_complete = bool(row and self._kind == "todo" and row.get("notified_at")
                            and row.get("notified_at", 0) > row.get("completed_at", 0))
        event = bool(row and todo_events.is_event(row))
        if event:
            can_complete = not row.get("done") and not row.get("event_error")
        self.complete.setText("完成本次事件" if event and row.get("repeat") != "once" else
                              "完成事件" if event else "确认完成")
        self.complete.setAccessibleName(self.complete.text())
        self.complete.setVisible(can_complete)
        presenting = can_complete and self.app.todo_is_presenting(row["id"])
        self.complete.setEnabled(can_complete and not presenting)
        self.complete.setToolTip("请先处理当前提醒。" if presenting else
                                 "完成事件停止本次剩余提醒；知道了只确认提醒。" if event else
                                 "补确认已提醒的待办；重复待办保留下一次时间，不播放桌宠回应动作。")
        if row:
            text = todo_summary(row).split(" · ", 2)[-1]
            if row.get("notified_at"):
                text += "\n上次提醒 " + todo_stamp(row["notified_at"])
            if row.get("completed_at"):
                text += " · 上次确认 " + todo_stamp(row["completed_at"])
            self.details.setText(text)
        else:
            self.details.setText("原记录已删除；草稿仍保留，不能再写回。" if self._loaded_id else "")
        self.details.setVisible(bool(self.details.text()))

    def _state_changed(self, _snapshot=None):
        if self.isVisible():
            self.refresh()  # 仅更新列表和只读详情，不覆盖表单草稿。

    def _ask(self, title, text):
        if consts.TEST_MODE:
            return False
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(text)
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        box.show()
        self.app.apply_capture_exclude(box)
        return box.exec() == QMessageBox.StandardButton.Yes

    def can_leave(self):
        return not self.form.dirty or self._ask("放弃未保存修改", "当前修改尚未保存。放弃这份草稿并继续？")

    def start_new(self, draft=None):
        if not self.can_leave():
            return False
        self._loaded_id = None
        self._date_pick_active = False
        self.list.clearSelection()
        self.list.setCurrentRow(-1)
        self.form.load(draft=draft, day=self._calendar_day if draft is None and self.views.currentIndex() == 1 else None)
        self.notice.clear()
        self._details()
        self.form.text.setFocus()
        return True

    def select_id(self, tid):
        if tid == self._loaded_id:
            row = self.item(tid)
            if row is None:
                self.notice.setText("这条记录已被删除；当前草稿仍保留。")
                self.refresh()
                return False
            self._locate_calendar(row)
            self.refresh()
            return True
        if not self.can_leave():
            return False
        row = self.item(tid)
        if row is None:
            self.notice.setText("这条记录已被删除。")
            return False
        self.filter.blockSignals(True)
        self.filter.setCurrentIndex(self.filter.findData(todo_group(row)))
        self.filter.blockSignals(False)
        self._loaded_id = tid
        self._date_pick_active = False
        self.form.load(row)
        self._locate_calendar(row)
        self.refresh()
        self.list.blockSignals(True)
        for index in range(self.list.count()):
            if self.list.item(index).data(Qt.ItemDataRole.UserRole) == tid:
                self.list.setCurrentRow(index)
                self.list.scrollToItem(self.list.item(index))
                break
        self.list.blockSignals(False)
        self.notice.clear()
        return True

    def _locate_calendar(self, row):
        if self.views.currentIndex() == 1:
            if todo_events.is_event(row) and todo_events.cycle_on_day(row, self._calendar_day.toString("yyyy-MM-dd")):
                return  # 从区间中间某天选中事件，不跳回开始那天。
            day = todo_day(row)
            if day is not None:
                self._calendar_day = QDate.fromString(day, "yyyy-MM-dd")
                self.calendar.blockSignals(True)
                self.calendar.setSelectedDate(self._calendar_day)
                self.calendar.showSelectedDate()
                self.calendar.blockSignals(False)
            else:
                self.views.setCurrentIndex(0)

    def _select_changed(self, current, _previous):
        tid = current.data(Qt.ItemDataRole.UserRole) if current else None
        if tid and not self.select_id(tid):
            self.list.blockSignals(True)
            self.list.setCurrentRow(-1)
            for index in range(self.list.count()):
                if self.list.item(index).data(Qt.ItemDataRole.UserRole) == self._loaded_id:
                    self.list.setCurrentRow(index)
            self.list.blockSignals(False)

    def _saved(self, tid):
        self._loaded_id = None  # 保存已成功，允许重新载入同一条的真实时刻。
        self.select_id(tid)
        self.form.feedback.setText("已保存。")
        self.notice.clear()

    def toggle_selected(self):
        if self._loaded_id:
            operation = self.app.toggle_schedule if self._kind == "schedule" else self.app.toggle_todo
            saved = operation(self._loaded_id)
            self.notice.setText("状态已保存；未改提醒时间。" if saved else "状态保存失败，原状态保留。")

    def _completion_cycle(self, row):
        # 列表展示首个区间，不能使用上次浏览后隐藏的日历日期。
        if self.views.currentIndex() == 1:
            cycle = todo_events.cycle_on_day(row, self._calendar_day.toString("yyyy-MM-dd"))
            if cycle is not None:
                return cycle
        ranges = todo_events.calendar_ranges(row)
        return ranges[0][0] if ranges else None

    def complete_selected(self):
        row = self.item()
        if self._kind != "todo" or row is None:
            return
        if self.form.dirty:
            self.notice.setText("请先保存当前修改，再确认完成；草稿仍保留。")
            return
        if todo_events.is_event(row):
            cycle = self._completion_cycle(row)
            if row.get("done") or row.get("event_error") or cycle is None:
                self.notice.setText("当前没有可完成的事件周期；请检查记录。")
                self.refresh()
                return
            tid, revision = row["id"], row["event_revision"]
            label = "本次事件（%s）" % cycle if row.get("repeat") != "once" else "这件事件"
            if not self._ask("完成事件", "完成%s并停止它的剩余提醒？其他周期继续。" % label):
                return
            # 确认框运行嵌套事件循环；删除/修改/切换后不能使用旧确认。
            current = self.item(tid)
            if (self._kind != "todo" or self._loaded_id != tid or self.form.dirty
                    or current is None or current.get("event_revision") != revision
                    or current.get("done") or current.get("event_error")
                    or cycle not in {value[0] for value in todo_events.calendar_ranges(current)}):
                self.notice.setText("记录或编辑状态已变化，本次未完成；请检查后重试，草稿仍保留。")
                self.refresh()
                return
            saved = self.app.complete_event_todo(tid, cycle=cycle)
            self.refresh()
            self.notice.setText("已完成%s。" % label if saved else "未能完成事件，原记录保留。")
            return
        if not self.app.complete_notified_todo(row["id"]):
            self.notice.setText("未能确认：可能已处理、正在提醒或保存失败；原记录保留。")
            self.refresh()
            return
        self.refresh()
        self.notice.setText("已确认完成；重复待办的下一次安排保留。" if row.get("repeat") != "once"
                            else "已确认完成。")

    def remove_selected(self):
        row = self.item()
        noun = "定时" if self._kind == "schedule" else "待办"
        if row is None or not self._ask("删除" + noun, "删除这条" + noun + "？此操作不能撤销。\n" + (row.get("text") or "")):
            return
        if self.form.dirty and not self.can_leave():
            return
        operation = self.app.remove_schedule if self._kind == "schedule" else self.app.remove_todo
        if not operation(row["id"]):
            self.notice.setText("删除保存失败，原记录仍保留。")
            return
        self._loaded_id = None
        self.form.load()
        if self.views.currentIndex() == 1:
            self.form.follow_calendar(self._calendar_day)
        self.refresh()
        self.notice.setText("已删除选中的" + noun + "。")

    def present(self, tid=None, draft=None, *, new=False, kind="todo"):
        if not self.set_kind(kind):
            return False
        self._apply_theme()
        self.refresh()
        if new and not (self._loaded_id is None and self.form.dirty) and not self.start_new():
            return False
        if draft is not None and not self.start_new(draft):
            return False
        if tid is not None and not self.select_id(tid):
            return False
        if self.views.currentIndex() == 1:
            self.form.follow_calendar(self._calendar_day)
        if not consts.TEST_MODE:
            if self.app._capture_hidden:
                self._capture_hidden = True
                self._capture_focus = self.form.text
            else:
                self.show()
                self.app.apply_capture_exclude(self)
                self.raise_()
                self.activateWindow()
                self.form.text.setFocus()
        return True

    def sync_capture(self, hidden):
        if hidden and self.isVisible():
            self._date_pick_active = False
            self.form.date.popup.hide()
            self.form.event_editor.close_popups()
            self.more_menu.hide()
            for combo in (self.form.clock_choices, self.form.repeat, self.form.notify, self.form.reminder_choice):
                combo.hidePopup()
            self._capture_hidden = True
            self._capture_focus = self.focusWidget() if self.isActiveWindow() else None
            self.hide()  # 隐藏不关闭，不触发草稿确认。
        elif not hidden and self._capture_hidden:
            self._capture_hidden = False
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            self.show()
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
            self.app.apply_capture_exclude(self)
            self.refresh()
            if self._capture_focus is not None:
                self._capture_focus.setFocus(Qt.FocusReason.OtherFocusReason)
            self._capture_focus = None

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "splitter"):
            return
        orientation = Qt.Orientation.Vertical if self.width() < 720 else Qt.Orientation.Horizontal
        if self.splitter.orientation() != orientation:
            self.splitter.setOrientation(orientation)
            self.splitter.setSizes([170, 320] if orientation == Qt.Orientation.Vertical else [360, 420])
        self.form.mode.row.setDirection(QBoxLayout.Direction.TopToBottom if self.form.width() < 310
                                       else QBoxLayout.Direction.LeftToRight)
        self.actions_row.setDirection(QBoxLayout.Direction.TopToBottom if self.form.width() < 260
                                      else QBoxLayout.Direction.LeftToRight)

    def eventFilter(self, watched, event):
        if watched is self.more_menu and event.type() == QEvent.Type.Show and not consts.TEST_MODE:
            self.app.apply_capture_exclude(self.more_menu)
        return super().eventFilter(watched, event)

    def reject(self):
        self.close()

    def closeEvent(self, event):
        if not self.can_leave():
            event.ignore()
            return
        self.form.date.popup.hide()
        self.form.event_editor.close_popups()
        self.more_menu.hide()
        for combo in (self.form.clock_choices, self.form.repeat, self.form.notify, self.form.reminder_choice):
            combo.hidePopup()
        self._date_pick_active = False
        self.form.load()
        self._loaded_id = None
        self.list.blockSignals(True)
        self.list.clearSelection()
        self.list.setCurrentRow(-1)
        self.list.blockSignals(False)
        self._capture_hidden = False
        event.accept()

    def _quit(self):
        self.form.date.popup.hide()
        self.form.event_editor.close_popups()
        self.more_menu.hide()
        for combo in (self.form.clock_choices, self.form.repeat, self.form.notify, self.form.reminder_choice):
            combo.hidePopup()
        self._date_pick_active = False
        self._capture_hidden = False
        self.hide()
