"""待办的只读展示与共用表单；调度和持久化仍由 PetApp 负责。"""
import datetime
import math
import time

from PySide6.QtCore import Qt, QTime, Signal, QEvent
from PySide6.QtGui import QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (QWidget, QDialog, QVBoxLayout, QHBoxLayout,
                               QLabel, QLineEdit, QSpinBox, QComboBox, QTimeEdit,
                               QPushButton, QListWidget, QListWidgetItem,
                               QScrollArea, QSplitter, QMessageBox, QApplication)

from petcore import consts


def todo_group(item):
    """不将送达标记 done 误当成完成，也不猜测迁移旧记录。"""
    if not item.get("enabled", True):
        return "paused"
    if item.get("done"):
        if item.get("notified_at") and not item.get("completed_at"):
            return "pending"
        return "history"
    return "pending"


def todo_deadline(item):
    try:
        value = float(item.get("snoozed_until") or item.get("due") or 0)
        return value if math.isfinite(value) and value > 0 else float("inf")
    except (TypeError, ValueError, OverflowError):
        return float("inf")


def todo_stamp(value):
    try:
        return datetime.datetime.fromtimestamp(value).strftime("%m-%d %H:%M")
    except (ValueError, TypeError, OverflowError, OSError):
        return "未设有效时间"


def todo_summary(item):
    if item.get("done"):
        state = ("已完成" if item.get("completed_at") else "已提醒 · 未确认完成"
                 if item.get("notified_at") else "旧记录：已提醒/完成")
    elif item.get("snoozed_until"):
        state = "稍后提醒"
    elif item.get("notified_at", 0) > item.get("completed_at", 0):
        state = "本次已提醒 · 未确认完成"
    else:
        state = "待提醒"
    if not item.get("enabled", True):
        state = "已停用 · " + state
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


class TodoForm(QWidget):
    """快速添加和完整管理共用；事件更新不回填正在编辑的字段。"""
    saved = Signal(str)
    more_requested = Signal()
    cancel_requested = Signal()

    def __init__(self, app, parent=None, quick=False):
        super().__init__(parent)
        self.app = app
        self.quick = quick
        self.todo_id = None
        self._saving = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.title = QLabel("快速添加" if quick else "添加待办")
        self.title.setStyleSheet("font-weight: 600;")
        layout.addWidget(self.title)
        self.text = QLineEdit()
        self.text.setPlaceholderText("例如：把报告发给同事")
        self.field(layout, "待办内容（最多100字）", self.text)
        self.mode = QComboBox(self)
        self.mode.addItem("几分钟后", "minutes")
        if not quick:
            self.mode.addItem("指定时刻（已过则明天）", "once")
            self.mode.addItem("每天某时刻", "daily")
            self.mode.addItem("周一至周五某时刻", "workday")
            self.field(layout, "提醒方式", self.mode)
        else:
            self.mode.hide()
        self.minutes = QSpinBox()
        self.minutes.setRange(1, 600)
        self.minutes.setSuffix(" 分钟后")
        self.minutes.setKeyboardTracking(False)
        self.field(layout, "提醒时间", self.minutes)
        self.clock = QTimeEdit()
        self.clock.setDisplayFormat("HH:mm")
        self.field(layout, "提醒时刻", self.clock)
        self.time_note = QLabel()
        self.time_note.setWordWrap(True)
        self.time_note.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.time_note)
        self.feedback = QLabel()
        self.feedback.setWordWrap(True)
        self.feedback.setTextFormat(Qt.TextFormat.PlainText)
        self.feedback.setAccessibleName("待办保存结果")
        layout.addWidget(self.feedback)
        row = QHBoxLayout()
        self.submit = QPushButton("添加待办")
        self.submit.setProperty("primary", True)
        self.submit.clicked.connect(self.save)
        row.addWidget(self.submit)
        if quick:
            more = QPushButton("更多选项")
            more.clicked.connect(self.more_requested.emit)
            row.addWidget(more)
            cancel = QPushButton("取消")
            cancel.clicked.connect(self.cancel_requested.emit)
            row.addWidget(cancel)
        layout.addLayout(row)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        QShortcut(QKeySequence("Ctrl+S"), self, activated=self.save)
        for control in (self.text, self.mode, self.minutes, self.clock, self.submit):
            control.setMinimumWidth(0)
            control.installEventFilter(self)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
        self.load()

    def eventFilter(self, watched, event):
        if (event.type() == QEvent.Type.KeyPress
                and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and watched in (self.text, self.mode, self.minutes, self.clock)):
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
        layout.addWidget(label)
        layout.addWidget(control)

    def draft(self):
        self.minutes.interpretText()
        self.clock.interpretText()
        return (self.text.text(), self.mode.currentData(), self.minutes.value(),
                self.clock.time().toString("HH:mm"))

    @property
    def dirty(self):
        return self.draft() != self._baseline

    def load(self, item=None, draft=None):
        self.todo_id = item.get("id") if item else None
        keep = self.mode.findData("keep")
        if keep >= 0:
            self.mode.removeItem(keep)
        if item and not self.quick:
            self.mode.insertItem(0, "保留原提醒时间与重复规则", "keep")
        self.text.setText(item.get("text") or "" if item else "")
        self.minutes.setValue(10)
        clock = QTime.fromString((item or {}).get("at", "12:00"), "HH:mm")
        self.clock.setTime(clock if clock.isValid() else QTime(12, 0))
        self.mode.setCurrentIndex(0)
        self.title.setText("编辑待办" if item else "快速添加" if self.quick else "添加待办")
        self.submit.setText("保存修改" if item else "添加待办")
        self.feedback.clear()
        self._mode_changed()
        self._baseline = self.draft()
        if draft:
            self.text.setText(draft[0])
            self.mode.setCurrentIndex(max(0, self.mode.findData(draft[1])))
            self.minutes.setValue(draft[2])
            self.clock.setTime(QTime.fromString(draft[3], "HH:mm"))

    def _mode_changed(self, *_args):
        mode = self.mode.currentData()
        for control, visible in ((self.minutes, mode == "minutes"),
                                 (self.clock, mode in ("once", "daily", "workday") and not self.quick)):
            control.setVisible(visible)
            control._todo_label.setVisible(visible)
        self.time_note.setText("只修改内容；原到期、稍后、重复和完成状态都保留。" if mode == "keep"
                               else "重新安排时间会清除原稍后与送达/完成标记，按新规则提醒。" if self.todo_id
                               else "到时仍遵守桌宠的提醒开关、免打扰和原队列规则。")

    def save(self):
        if self._saving:
            return
        text, mode, minutes, clock = self.draft()
        text = text.strip()
        if not text or len(text) > 100:
            self.feedback.setText("请输入1–100字的待办内容；其他输入已保留。")
            self.text.setFocus()
            return
        if self.todo_id and mode != "keep" and self.app.todo_is_presenting(self.todo_id):
            self.feedback.setText("这条待办的提醒正在处理。请先处理提醒，再修改时间；草稿已保留。")
            return
        self._saving = True
        self.submit.setEnabled(False)
        try:
            if mode == "keep":
                saved = self.app.edit_todo(self.todo_id, text)
                tid = self.todo_id
            else:
                repeat = mode if mode in ("daily", "workday") else "once"
                due = time.time() + minutes * 60 if mode == "minutes" else self.app._next_due(clock, repeat)
                at = datetime.datetime.fromtimestamp(due).strftime("%H:%M") if mode == "minutes" else clock
                if self.todo_id:
                    tid = self.todo_id
                    saved = self.app.edit_todo(tid, text, due_ts=due, repeat=repeat, at=at)
                else:
                    tid = self.app.add_todo(text, due, repeat, at)
                    saved = bool(tid)
            if not saved:
                self.feedback.setText("未能保存：请检查条数限制、文件权限或待办是否已删除。草稿已保留，可重试。")
                return
            self._baseline = self.draft()
            self.feedback.setText("已保存。")
            self.saved.emit(tid)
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
        self.setWindowTitle("大肥鱼桌宠 · 待办管理")
        self.setFont(QFont(consts.CHAT_FONT_FAMILY, 10))
        self.resize(850, 580)
        self.setMinimumSize(420, 350)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(16)
        row = QHBoxLayout()
        self.status = QLabel()
        self.status.setWordWrap(True)
        row.addWidget(self.status, 1)
        self.add_button = QPushButton("添加待办")
        self.add_button.clicked.connect(lambda: self.start_new())
        row.addWidget(self.add_button)
        root.addLayout(row)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 8, 0)
        self.filter = QComboBox()
        self.filter.setAccessibleName("待办分类")
        for title, group in (("待处理", "pending"), ("历史记录", "history"), ("已停用", "paused"), ("全部", "all")):
            self.filter.addItem(title, group)
        left_layout.addWidget(self.filter)
        self.list = QListWidget()
        self.list.setWordWrap(True)
        self.list.setAccessibleName("完整待办列表")
        left_layout.addWidget(self.list)
        self.splitter.addWidget(left)
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(8, 0, 0, 0)
        self.details = QLabel("选择待办查看详情，或直接添加。")
        self.details.setWordWrap(True)
        self.details.setTextFormat(Qt.TextFormat.PlainText)
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        right_layout.addWidget(self.details)
        self.form = TodoForm(app)
        right_layout.addWidget(self.form)
        row = QHBoxLayout()
        self.toggle = QPushButton("停用待办")
        self.toggle.clicked.connect(self.toggle_selected)
        self.remove = QPushButton("删除待办")
        self.remove.clicked.connect(self.remove_selected)
        row.addWidget(self.toggle)
        row.addStretch()
        row.addWidget(self.remove)
        right_layout.addLayout(row)
        right_layout.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(right)
        self.splitter.addWidget(scroll)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setSizes([360, 420])
        root.addWidget(self.splitter, 1)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.notice.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(self.notice)
        close = QPushButton("关闭")
        close.clicked.connect(self.close)
        root.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
        self.filter.currentIndexChanged.connect(self.refresh)
        self.list.currentItemChanged.connect(self._select_changed)
        self.form.saved.connect(self._saved)
        app.reminder_state_changed.connect(self._state_changed)
        QApplication.instance().aboutToQuit.connect(self._quit)
        self._apply_theme()
        self.refresh()
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)

    def _apply_theme(self):
        theme = consts._CHAT_THEME
        self.setStyleSheet(consts.theme_qss(theme) + """
            QDialog { background: %(bg)s; color: %(fg)s; }
            QLabel { color: %(fg)s; background: transparent; }
            QListWidget { background: %(card)s; color: %(fg)s; border: 1px solid %(border)s; border-radius: 8px; }
            QListWidget::item { padding: 12px 8px; border-bottom: 1px solid %(border)s; }
            QListWidget::item:selected { background: %(focus_bg)s; color: %(fg)s; }
            QListWidget:focus { border: 1px solid %(accent)s; }
            QScrollArea, QScrollArea > QWidget > QWidget { background: %(bg)s; }
            QPushButton[primary="true"] { background: %(accent)s; color: %(accent_fg)s; }
        """ % {key: theme.get(key, fallback) for key, fallback in (
            ("bg", "#f5f5f5"), ("fg", "#2c3040"), ("card", "#ffffff"),
            ("border", "#e4e7ef"), ("focus_bg", "#eef0fd"),
            ("accent", "#5686fe"), ("accent_fg", "#ffffff"))})

    def items(self):
        return self.app.cfg.get("remind_extras", {}).get("todos") or []

    def item(self, tid=None):
        tid = self._loaded_id if tid is None else tid
        return next((row for row in self.items() if row.get("id") == tid), None)

    def refresh(self, *_args):
        rows = todo_rows(self.items(), self.filter.currentData())
        snapshot = tuple((row.get("id"), row.get("text"), todo_summary(row)) for row in rows)
        if snapshot != self._snapshot:
            self._snapshot = snapshot
            fill_todo_list(self.list, rows, "这个分类暂无待办。")
        self.status.setText("待处理 %d · 共 %d/%d 条\n时间到达后仍按原提醒规则显示。" % (
            len(todo_rows(self.items(), "pending")), len(self.items()), consts.TODO_MAX))
        self._details()

    def _details(self):
        row = self.item()
        self.toggle.setEnabled(row is not None)
        self.remove.setEnabled(row is not None)
        self.toggle.setText("停用待办" if (row or {}).get("enabled", True) else "启用待办")
        if row:
            text = todo_summary(row)
            if row.get("notified_at"):
                text += "\n上次提醒 " + todo_stamp(row["notified_at"])
            if row.get("completed_at"):
                text += " · 上次确认 " + todo_stamp(row["completed_at"])
            self.details.setText(text)
        else:
            self.details.setText("原待办已删除；草稿仍保留，不能再写回。" if self._loaded_id else "添加一条待办，或从左侧选择编辑。")

    def _state_changed(self):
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
        self.list.clearSelection()
        self.list.setCurrentRow(-1)
        self.form.load(draft=draft)
        self.notice.clear()
        self._details()
        self.form.text.setFocus()
        return True

    def select_id(self, tid):
        if tid == self._loaded_id:
            return True
        if not self.can_leave():
            return False
        row = self.item(tid)
        if row is None:
            self.notice.setText("这条待办已被删除。")
            return False
        self.filter.blockSignals(True)
        self.filter.setCurrentIndex(self.filter.findData(todo_group(row)))
        self.filter.blockSignals(False)
        self._loaded_id = tid
        self.form.load(row)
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
        self.notice.setText("待办已保存；灵动岛与这里使用同一份数据。")

    def toggle_selected(self):
        if self._loaded_id:
            saved = self.app.toggle_todo(self._loaded_id)
            self.notice.setText("状态已保存；未改提醒时间。" if saved else "状态保存失败，原状态保留。")

    def remove_selected(self):
        row = self.item()
        if row is None or not self._ask("删除待办", "删除这条待办？此操作不能撤销。\n" + row.get("text", "")):
            return
        if self.form.dirty and not self.can_leave():
            return
        if not self.app.remove_todo(row["id"]):
            self.notice.setText("删除保存失败，待办仍保留。")
            return
        self._loaded_id = None
        self.form.load()
        self.refresh()
        self.notice.setText("已删除选中的待办。")

    def present(self, tid=None, draft=None):
        self._apply_theme()
        self.refresh()
        if draft is not None and not self.start_new(draft):
            return False
        if tid is not None and not self.select_id(tid):
            return False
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

    def reject(self):
        self.close()

    def closeEvent(self, event):
        if not self.can_leave():
            event.ignore()
            return
        self.form.load()
        self._loaded_id = None
        self.list.blockSignals(True)
        self.list.clearSelection()
        self.list.setCurrentRow(-1)
        self.list.blockSignals(False)
        self._capture_hidden = False
        event.accept()

    def _quit(self):
        self._capture_hidden = False
        self.hide()
