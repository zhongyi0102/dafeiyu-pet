"""待办管理中的事件区间/多提醒编辑区；不持有配置、不建立调度器。"""
import copy
import datetime
import time
import uuid

from PySide6.QtCore import Qt, QDate, QEvent, Signal
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QBoxLayout, QLabel, QPushButton, QComboBox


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
        self.start = DateTimeRow(app, "开始")
        self.end = DateTimeRow(app, "结束")
        column.addWidget(self.start)
        column.addWidget(self.end)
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
        self.start.changed.connect(self._changed)
        self.end.changed.connect(self._changed)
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
            self.start.clock.setFocus()
            raise
        try:
            end = self.end.value()
        except (ValueError, OverflowError, OSError):
            self.end.clock.setFocus()
            raise
        if end <= start:
            self.end.clock.setFocus()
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
        for date in self.findChildren(type(self.start.date)):
            date.popup.hide()
        for combo in self.findChildren(QComboBox):
            combo.hidePopup()

    def eventFilter(self, watched, event):
        from petcore import consts
        if event.type() == QEvent.Type.Show and not consts.TEST_MODE:
            self.app.apply_capture_exclude(watched)
        return super().eventFilter(watched, event)
