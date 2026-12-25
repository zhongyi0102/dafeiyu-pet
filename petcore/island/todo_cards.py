# -*- coding: utf-8 -*-
"""todo_cards.py — 灵动岛「日常」页现代待办卡片列表与岛内直操（Qt UI 层）。"""
from __future__ import annotations

import logging

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from petcore.island.todo_table import TODO_DISPLAY_ROLE

LOG = logging.getLogger(__name__)
QUICK_ADD_PLACEHOLDER = "输入待办，回车快速添加..."


def _subtitle(fields) -> str:
    """把展示字段压成一行精炼副文：事件/提醒时间 + 重复标签。"""
    fields = fields or {}
    parts = []
    event_time = str(fields.get("event_time") or "").replace("\n", " ").strip()
    if event_time and event_time != "未设置":
        parts.append("事件 " + event_time)
    reminder_time = str(fields.get("reminder_time") or "").replace("\n", " ").strip()
    if reminder_time:
        parts.append("提醒 " + reminder_time)
    if not parts:
        state = str(fields.get("state") or "").strip()
        if state:
            parts.append(state)
    repeat = str(fields.get("repeat") or "").strip()
    if repeat:
        parts.append(repeat)
    return " · ".join(parts) or "待办"


def _tooltip(fields) -> str:
    fields = fields or {}
    return "%s\n事件：%s\n提醒：%s\n%s · %s · %s\n点击在桌宠编辑" % (
        fields.get("text") or "（无内容）",
        fields.get("event_full") or fields.get("event_time") or "",
        fields.get("reminder_full") or fields.get("reminder_time") or "",
        fields.get("state") or "", fields.get("repeat") or "", fields.get("notify") or "",
    )


class TodoCard(QFrame):
    """单条待办卡片：左侧圆形勾选，中间标题/副文，点击主体打开桌宠编辑。"""

    def __init__(self, parent_list, todo_id, fields, theme=None):
        super().__init__(parent_list)
        self._list = parent_list
        self.todo_id = todo_id
        self.fields = dict(fields or {})
        self.theme = theme
        self._full_text = str(self.fields.get("text") or "（无内容）")
        self.setObjectName("IslandTodoItem")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(_tooltip(self.fields))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(8)

        self.check_btn = QPushButton("○")
        self.check_btn.setObjectName("IslandTodoCheck")
        self.check_btn.setFixedSize(22, 22)
        self.check_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.check_btn.setToolTip("标记完成")
        self.check_btn.setAccessibleName("完成待办：" + self._full_text)
        self.check_btn.clicked.connect(self._on_check)
        layout.addWidget(self.check_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(2)
        self.title_label = QLabel(self._full_text)
        self.title_label.setObjectName("IslandTodoTitle")
        self.title_label.setProperty("islandTone", "primary")
        self.title_label.setWordWrap(False)
        self.title_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.title_label.setToolTip(_tooltip(self.fields))
        self.sub_label = QLabel(_subtitle(self.fields))
        self.sub_label.setObjectName("IslandTodoSub")
        self.sub_label.setProperty("islandTone", "muted")
        self.sub_label.setProperty("islandSmall", True)
        self.sub_label.setWordWrap(False)
        self.sub_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.sub_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        text_col.addWidget(self.title_label)
        text_col.addWidget(self.sub_label)
        layout.addLayout(text_col, 1)

    def data(self, role=Qt.ItemDataRole.UserRole):
        """兼容旧 QTableWidgetItem 的 data(UserRole) 读取待办 ID。"""
        if role == Qt.ItemDataRole.UserRole:
            return self.todo_id
        if role == TODO_DISPLAY_ROLE:
            return self.fields
        return None

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", bool(selected))
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def set_theme(self, theme) -> None:
        self.theme = theme
        self.update()

    def _on_check(self) -> None:
        owner = getattr(self._list, "owner", None)
        fn = getattr(owner, "complete_todo", None) if owner is not None else None
        if not callable(fn):
            return
        try:
            fn(self.todo_id)
        except Exception as exc:
            LOG.debug("[island.todo_cards] 完成待办失败: %s", exc)

    def _request_edit(self) -> None:
        self._list._on_card_edit(self)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self._request_edit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _elide(self, width: int | None = None) -> None:
        label_width = self.title_label.width() if width is None else width
        label_width = max(48, int(label_width))
        metrics = self.title_label.fontMetrics()
        self.title_label.setText(metrics.elidedText(self._full_text, Qt.TextElideMode.ElideRight, label_width))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._elide()


class IslandTodoCardList(QWidget):
    """日常页待办卡片列表：顶部快捷新建条 + 最近待办圆角卡片，兼容旧表格接口。"""

    def __init__(self, theme=None, owner=None, parent=None):
        super().__init__(parent)
        self.theme = theme
        self.owner = owner
        self.scale = 1.0
        self.delegate = self  # 兼容旧 todo_delegate.theme / .scale 访问
        self._displays = []
        self._cards = []
        self._current = None
        self._fitting = False
        self.setAccessibleName("最近待办卡片列表")
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)
        self._build_quick_add(root)
        self._list = QWidget(self)
        self._list_layout = QVBoxLayout(self._list)
        self._list_layout.setContentsMargins(0, 0, 0, 0)
        self._list_layout.setSpacing(6)
        root.addWidget(self._list)

    def _build_quick_add(self, root) -> None:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.input = QLineEdit(self)
        self.input.setObjectName("IslandQuickAdd")
        self.input.setPlaceholderText(QUICK_ADD_PLACEHOLDER)
        self.input.setAccessibleName("快速添加待办")
        self.input.setMinimumWidth(0)
        self.input.returnPressed.connect(self._submit_quick_add)
        self.add_btn = QPushButton("+")
        self.add_btn.setObjectName("IslandQuickAddBtn")
        self.add_btn.setFixedSize(28, 28)
        self.add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_btn.setToolTip("快速添加待办")
        self.add_btn.setAccessibleName("快速添加待办")
        self.add_btn.clicked.connect(self._submit_quick_add)
        row.addWidget(self.input, 1)
        row.addWidget(self.add_btn, 0)
        root.addLayout(row)

    def _submit_quick_add(self) -> None:
        text = self.input.text().strip()
        if not text:
            return
        owner = self.owner
        fn = getattr(owner, "quick_add_todo", None) if owner is not None else None
        if not callable(fn):
            return
        try:
            result = fn(text)
        except Exception as exc:
            LOG.debug("[island.todo_cards] 快速添加待办失败: %s", exc)
            return
        if result is not False:
            self.input.clear()

    def _on_card_edit(self, card: TodoCard) -> None:
        self._set_current(card)
        owner = self.owner
        fn = getattr(owner, "edit_todo", None) if owner is not None else None
        if not callable(fn):
            return
        try:
            fn(card.todo_id)
        except Exception as exc:
            LOG.debug("[island.todo_cards] 打开待办编辑失败: %s", exc)

    def _set_current(self, card) -> None:
        if self._current is not None and self._current is not card:
            self._current.set_selected(False)
        self._current = card
        if card is not None:
            card.set_selected(True)

    def _clear_cards(self) -> None:
        for card in self._cards:
            self._list_layout.removeWidget(card)
            card.deleteLater()
        self._cards = []

    def fill(self, displays) -> None:
        """按 (todo_id, fields) 列表重建卡片，保留原选中项。"""
        self._displays = list(displays or ())
        selected_id = self._current.todo_id if self._current is not None else None
        self._clear_cards()
        self._current = None
        for todo_id, fields in self._displays:
            card = TodoCard(self, todo_id, fields, self.theme)
            self._list_layout.addWidget(card)
            self._cards.append(card)
            if todo_id == selected_id:
                self._set_current(card)
        self.fit()

    def currentItem(self):
        """兼容旧表格：返回带 data(UserRole) 的当前卡片或 None。"""
        return self._current

    def set_theme(self, theme) -> None:
        self.theme = theme
        for card in self._cards:
            card.set_theme(theme)

    def fit(self, width=None) -> None:
        if self._fitting:
            return
        self._fitting = True
        try:
            available = self.width() if width is None else int(width)
            label_width = max(48, available - round(110 * (self.scale or 1.0)))
            for card in self._cards:
                card._elide(label_width)
            self._list_layout.activate()
        finally:
            self._fitting = False
