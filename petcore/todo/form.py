"""待办的只读展示与共用表单；调度和持久化仍由 PetApp 负责。"""
import datetime
import math
import re
import time

from PySide6.QtCore import Qt, QDate, QLocale, Signal, QEvent, QSize, QRectF
from PySide6.QtGui import QFont, QKeySequence, QShortcut, QColor, QTextCharFormat
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout,
                               QLabel, QLineEdit, QSpinBox, QComboBox, QMenu, QWidgetAction,
                               QPushButton, QListWidgetItem,
                               QScrollArea, QApplication, QCalendarWidget, QBoxLayout, QButtonGroup, QStyledItemDelegate, QStyleOptionViewItem, QStyle)

from petcore import consts
from petcore.todo import events as todo_events
from petcore.todo import render as todo_render
from petcore.todo import text as todo_text
from petcore.todo.model import group as todo_group, state as todo_state, legacy_deadline


def todo_muted_color(theme):
    """原主题次文字偏浅时向正文收敛；不更改全局或岛主题。"""
    foreground = QColor(theme.get("fg", "#2c3040"))
    secondary = QColor(theme.get("sub", "#626779"))
    return QColor(*[round((a + b) / 2) for a, b in zip(foreground.getRgb()[:3], secondary.getRgb()[:3])]).name()


def todo_deadline(item):
    if todo_events.is_event(item):
        return todo_events.next_deadline(item)
    return legacy_deadline(item)


def todo_stamp(value):
    """真源在 todo_text.stamp；保留本名供既有调用点使用。"""
    return todo_text.stamp(value)


def todo_day(item):
    """日历只投影真实截止时间（稍后优先），不生成未保存的重复周期。"""
    if todo_events.is_event(item):
        ranges = todo_events.calendar_ranges(item)
        return todo_text.day(ranges[0][1]) if ranges else None
    return todo_text.day(todo_deadline(item))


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


def todo_summary(item, now=None):
    if todo_events.is_event(item):
        return "%s · %s · %s" % (todo_events.event_range_text(item),
            todo_text.repeat_label(item.get("repeat")), todo_state(item, now))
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
    repeat = todo_text.repeat_label(item.get("repeat"))
    stamp = todo_stamp(todo_deadline(item))
    if item.get("repeat") != "once" and item.get("notified_at") and not item.get("snoozed_until"):
        stamp = "下次 " + stamp
    return "%s · %s · %s" % (stamp, repeat, state)


def todo_rows(items, group="all"):
    """仅排序展示副本，不调整真实提醒队列或列表顺序。"""
    rows = [item for item in items if group == "all" or todo_group(item) == group]
    return sorted(rows, key=lambda item: (todo_deadline(item), str(item.get("id", ""))))


_MANAGER_ROW = Qt.ItemDataRole.UserRole + 1


class TodoListDelegate(QStyledItemDelegate):
    """只绘制管理列表；不为每条事项创建控件，不影响岛的三项预览。"""
    @staticmethod
    def _document(text, size, width, bold=False):
        """真源在 todo_render.document_for_text；保留签名供 _parts/sizeHint/paint 调用。"""
        return todo_render.document_for_text(text, size, width, bold)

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
        """真源在 todo_render.draw_layout；保留签名供 paint 调用。"""
        todo_render.draw_layout(painter, document, x, y, color)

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
            meta += " · " + todo_text.notify_label(row.get("notify"))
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
        self._build_ui()
        self._bind_signals()
        self.load()

    def _build_ui(self):
        """构建表单控件树：滚动正文 + 底部提交区。

        只建控件与布局，不连信号、不加载数据 —— 那是 _bind_signals / load 的职责。
        """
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
        self._build_content(layout)
        self._build_options(layout)
        self._build_footer(layout)

    def _build_content(self, layout):
        """正文：标题、内容、台词、事件区间、提醒时间、事件编辑器。"""
        app = self.app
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
        self.line = QLineEdit()
        self.line.setPlaceholderText("留空使用默认提醒台词")
        self.field(layout, "提醒台词（可选，最多120字）", self.line)
        self._build_mode(layout)
        self._build_legacy_event(layout)
        self._build_legacy_reminders(layout)
        from petcore.todo.event_editor import EventEditor
        self.event_editor = EventEditor(app)
        layout.addWidget(self.event_editor)

    def _build_mode(self, layout):
        """内部模式选择器（隐藏，仅供保存与草稿比较）。"""
        self.mode = TodoSegments(self)
        self.mode.addItem("日期与时刻", "date")
        self.mode.addItem("几分钟后", "minutes")
        self.mode.addItem("事件区间", "event")
        # 内部模式仍用于原保存/草稿比较，不再作为三个同级选择展示。
        self.mode.hide()

    def _build_legacy_event(self, layout):
        """旧格式事件区间提示区。"""
        self.legacy_event = QWidget()
        legacy = QVBoxLayout(self.legacy_event)
        legacy.setContentsMargins(0, 8, 0, 0)
        legacy.addWidget(QLabel("事件时间"))
        self.legacy_event_note = QLabel("未设置")
        self.legacy_event_note.setProperty("todoTone", "muted")
        legacy.addWidget(self.legacy_event_note)
        self.set_event = QPushButton("设置事件时间")
        self.set_event.setProperty("quiet", True)
        legacy.addWidget(self.set_event, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.legacy_event)

    def _build_legacy_reminders(self, layout):
        """提醒时间：快捷选择、几分钟后、日期与时刻。"""
        app = self.app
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
        self._build_clock_choices()
        self.field(self.datetime_row, "时刻 · 24小时制", self.clock_choices)
        self.datetime_row.setStretch(0, 5)
        self.datetime_row.setStretch(1, 4)
        self.clock_choices._todo_label.setBuddy(self.clock)
        self.clock.setAccessibleName("提醒时刻，可直接输入或粘贴")
        layout.addWidget(self.legacy_reminders)

    def _build_clock_choices(self):
        """时刻选择器：上午/下午/晚上分组 + 可自由输入。"""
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

    def _build_options(self, layout):
        """「更多设置」折叠区：重复与提醒方式。"""
        self.repeat = QComboBox()
        # 下拉项与显示投影共用 todo_text.REPEAT_LABELS，避免「选的是不重复、
        # 列表显示仅一次」这种同一状态两套叫法。
        for value in ("once", "daily", "workday"):
            self.repeat.addItem(todo_text.repeat_label(value), value)
        self.notify = QComboBox()
        self.notify.addItem(todo_text.NOTIFY_LABELS["text"], "text")
        self.notify.addItem(todo_text.NOTIFY_LABELS["sound"], "sound")
        self.options_toggle = QPushButton("更多设置 · 展开")
        self.options_toggle.setProperty("quiet", True)
        self.options_toggle.setCheckable(True)
        self.options_toggle.setAccessibleName("展开或收起重复与提醒方式")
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

    def _build_footer(self, layout):
        """底部：保存结果提示 + 提交按钮。"""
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
        row.addWidget(self.submit)
        self.footer_layout.addLayout(row)
        layout.addStretch()

    def _bind_signals(self):
        """连接全部信号、快捷键与通用控件初始化。"""
        self.set_event.clicked.connect(lambda: self.mode.setCurrentIndex(self.mode.findData("event")))
        self.text.textChanged.connect(self._update_length)
        self.reminder_choice.currentIndexChanged.connect(self._reminder_choice_changed)
        self.event_editor.changed.connect(self._date_preview)
        self.options_toggle.toggled.connect(self._toggle_options)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.date.dateChanged.connect(self._date_preview)
        self.clock.textChanged.connect(self._date_preview)
        self.minutes.valueChanged.connect(self._date_preview)
        self.repeat.currentIndexChanged.connect(self._date_preview)
        self.notify.currentIndexChanged.connect(self._options_summary)
        self.submit.clicked.connect(self.save)
        QShortcut(QKeySequence("Ctrl+S"), self, activated=self.save)
        for control in (self.text, self.line, self.mode, self.minutes, self.date, self.clock, self.clock_choices,
                        self.repeat, self.notify, self.submit, self.reminder_choice):
            control.setMinimumWidth(0)
            control.installEventFilter(self)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)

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
                normalize_clock(self.clock_choices.clock_text())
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

