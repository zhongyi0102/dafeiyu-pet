# -*- coding: utf-8 -*-
"""form_sections.py — 待办表单复用 Qt 控件与列表委托（从 todo/form.py 拆出）。"""
import math

from PySide6.QtCore import Qt, QDate, QLocale, Signal, QEvent, QSize, QRectF

_MANAGER_ROW = int(Qt.ItemDataRole.UserRole) + 1
from PySide6.QtGui import QFont, QColor, QTextCharFormat
from PySide6.QtWidgets import (
    QWidget, QHBoxLayout, QLabel, QComboBox, QMenu, QWidgetAction,
    QPushButton, QListWidgetItem, QCalendarWidget, QButtonGroup,
    QStyledItemDelegate, QStyleOptionViewItem, QStyle,
)
from petcore import consts
from petcore.todo import events as todo_events
from petcore.todo import render as todo_render
from petcore.todo import text as todo_text
from petcore.todo.form_rules import (
    normalize_clock, todo_day, todo_deadline, todo_stamp, todo_summary,
)


def todo_muted_color(theme):
    """原主题次文字偏浅时向正文收敛；不更改全局或岛主题。"""
    foreground = QColor(theme.get("fg", "#2c3040"))
    secondary = QColor(theme.get("sub", "#626779"))
    return QColor(*[round((a + b) / 2) for a, b in zip(foreground.getRgb()[:3], secondary.getRgb()[:3])]).name()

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

