# -*- coding: utf-8 -*-
"""灵动岛待办表格与委托组件（从 island.py 拆出）。"""
import datetime
import math
from PySide6.QtCore import Qt, QRectF, QSize
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QFrame, QHeaderView, QSizePolicy, QStyle, QStyledItemDelegate,
    QTableWidget, QTableWidgetItem,
)
from petcore.todo import events as todo_events
from petcore.todo import render as todo_render
from petcore.todo import text as todo_text
from petcore.todo.manager import todo_state
from petcore.todo.model import reminder_entries

TODO_DISPLAY_ROLE = Qt.ItemDataRole.UserRole + 1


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

