# -*- coding: utf-8 -*-
"""待办管理主窗口（表单与辅助控件已拆至 todo_form.py，保留原导出兼容）。"""
import datetime
import time

from PySide6.QtCore import Qt, QDate, QEvent
from PySide6.QtGui import QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QBoxLayout, QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMenu, QMessageBox, QPushButton, QScrollArea,
    QSplitter, QTabBar, QVBoxLayout, QWidget,
)

from petcore import consts
from petcore.todo import events as todo_events, render as todo_render, text as todo_text
from petcore.todo.model import group as todo_group, state as todo_state, legacy_deadline  # noqa: F401
from petcore.todo.form import (  # noqa: F401
    todo_muted_color, todo_deadline, todo_stamp, todo_day, absolute_due,
    normalize_clock, TodoCalendar, TodoDateEdit, TodoSegments, TodoMessage,
    TodoClockChoices, todo_summary, todo_rows, TodoListDelegate,
    fill_manager_list, TodoForm,
)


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
        self._build_ui()
        self._bind_signals()
        self._apply_theme()
        self.refresh()
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)

    def _build_ui(self):
        """构建窗口控件树：顶部工具行 + 左右分栏 + 底部提示与关闭。"""
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(16)
        self._build_toolbar(root)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self._build_left_pane()
        self._build_right_pane()
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setSizes([360, 420])
        root.addWidget(self.splitter, 1)
        self._build_bottom(root)

    def _build_toolbar(self, root):
        """顶部：待办/定时切换、状态文字、新建按钮。"""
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
        row.addWidget(self.add_button)
        root.addLayout(row)

    def _build_left_pane(self):
        """左栏：视图切换 + 分类筛选 + 日历 + 待办列表。"""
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

    def _build_right_pane(self):
        """右栏：详情文字 + 编辑表单 + 确认完成/更多操作。"""
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(8, 0, 0, 0)
        self.details = TodoMessage()
        self.details.setProperty("todoTone", "muted")
        self.details.setWordWrap(True)
        self.details.setTextFormat(Qt.TextFormat.PlainText)
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.form = TodoForm(self.app)
        self.form.date.use_calendar = self._use_visible_calendar
        right_layout.addWidget(self.form, 1)
        self.form.footer_layout.insertWidget(0, self.details)
        row = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.actions_row = row
        self.complete = QPushButton("确认完成")
        self.complete.setAccessibleName("确认完成已提醒的待办")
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

    def _build_bottom(self, root):
        """底部：操作提示 + 关闭按钮。"""
        self.notice = TodoMessage()
        self.notice.hide()
        self.notice.setWordWrap(True)
        self.notice.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(self.notice)
        close = QPushButton("关闭")
        close.clicked.connect(self.close)
        root.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)

    def _bind_signals(self):
        """连接控件信号、全局状态订阅与快捷键。"""
        self.add_button.clicked.connect(lambda: self.start_new())
        self.complete.clicked.connect(self.complete_selected)
        self.filter.currentIndexChanged.connect(self.refresh)
        self.record_kind.currentIndexChanged.connect(self._kind_changed)
        self.views.currentChanged.connect(self._view_changed)
        self.calendar.selectionChanged.connect(self._calendar_selected)
        self.calendar.currentPageChanged.connect(lambda *_args: self.refresh())
        self.calendar.clicked.connect(self._calendar_selected)
        self.calendar.activated.connect(self._calendar_selected)
        self.list.currentItemChanged.connect(self._select_changed)
        self.form.saved.connect(self._saved)
        self.app.state.todo_changed.connect(self._state_changed)
        QApplication.instance().aboutToQuit.connect(self._quit)
        QApplication.instance().focusChanged.connect(self._calendar_focus_changed)
        QShortcut(QKeySequence("Escape"), self.calendar,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut,
                  activated=self._cancel_calendar_pick)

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
        # theme_qss 属组件层令牌，当前 consts 尚未提供；与 settings 页同一防御口径，
        # 缺失时只丢基础控件样式，不让整个窗口构造失败。
        base = consts.theme_qss(theme) if callable(getattr(consts, "theme_qss", None)) else ""
        self.setStyleSheet(base + form_sizing_qss() + """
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
