# -*- coding: utf-8 -*-
"""chat_search_bar.py — 聊天内极简搜索条（方案 B Phase 3）。

设计要点：
- Ctrl+F 或顶栏 `⋯` 菜单「搜索本会话」触发，在顶栏下方滑出（不挤占 Sticky 翻唱任务条）；
- 显示实时匹配计数（如 `1/5`）、上一个/下一个按钮、Esc 关闭；
- 适配 420–560px 窄窗，默认隐藏，零常驻高度。
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QWidget,
)

SEARCH_BAR_H = 34


class ChatSearchBar(QFrame):
    """顶栏下方滑出的会话内极简搜索条。"""

    query_changed = Signal(str)
    next_requested = Signal()
    prev_requested = Signal()
    closed = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("ChatSearchBar")
        self.setFixedHeight(SEARCH_BAR_H)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 3, 10, 3)
        lay.setSpacing(6)

        self.input = QLineEdit(self)
        self.input.setObjectName("ChatSearchInput")
        self.input.setPlaceholderText("搜索本会话…")
        self.input.setClearButtonEnabled(True)
        self.input.textChanged.connect(self.query_changed.emit)
        self.input.installEventFilter(self)
        lay.addWidget(self.input, 1)

        self.count_label = QLabel("0/0", self)
        self.count_label.setObjectName("ChatSearchCount")
        self.count_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.count_label.setMinimumWidth(36)
        lay.addWidget(self.count_label, 0)

        self.prev_btn = QPushButton("▲", self)
        self.prev_btn.setObjectName("ChatSearchNavBtn")
        self.prev_btn.setFixedSize(24, 24)
        self.prev_btn.setToolTip("上一个 (Shift+Enter)")
        self.prev_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.prev_btn.clicked.connect(self.prev_requested.emit)
        lay.addWidget(self.prev_btn, 0)

        self.next_btn = QPushButton("▼", self)
        self.next_btn.setObjectName("ChatSearchNavBtn")
        self.next_btn.setFixedSize(24, 24)
        self.next_btn.setToolTip("下一个 (Enter)")
        self.next_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.next_btn.clicked.connect(self.next_requested.emit)
        lay.addWidget(self.next_btn, 0)

        self.close_btn = QPushButton("×", self)
        self.close_btn.setObjectName("ChatSearchCloseBtn")
        self.close_btn.setFixedSize(24, 24)
        self.close_btn.setToolTip("关闭 (Esc)")
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.clicked.connect(self.close_search)
        lay.addWidget(self.close_btn, 0)

        self.setStyleSheet(
            "QFrame#ChatSearchBar{"
            "background:#f6f8fc;border-bottom:1px solid #dfe5f0;}"
            "QLineEdit#ChatSearchInput{"
            "background:#ffffff;border:1px solid #d5dceb;border-radius:6px;"
            "padding:2px 8px;font-size:12px;color:#2c3548;}"
            "QLineEdit#ChatSearchInput:focus{border-color:#5b8def;}"
            "QLabel#ChatSearchCount{color:#737e96;font-size:11px;background:transparent;}"
            "QPushButton#ChatSearchNavBtn,QPushButton#ChatSearchCloseBtn{"
            "background:transparent;border:none;border-radius:5px;"
            "color:#5b667e;font-size:11px;}"
            "QPushButton#ChatSearchNavBtn:hover,QPushButton#ChatSearchCloseBtn:hover{"
            "background:#e6ecf7;color:#242d40;}"
            "QPushButton#ChatSearchNavBtn:disabled{color:#c0c7d6;}"
        )
        self.set_match_status(0, 0)
        self.hide()

    def query(self) -> str:
        return self.input.text()

    def open_search(self):
        self.show()
        self.input.setFocus()
        self.input.selectAll()

    def close_search(self):
        self.input.clear()
        self.set_match_status(0, 0)
        self.hide()
        self.closed.emit()

    def set_match_status(self, current: int, total: int):
        total = max(0, int(total))
        current = max(0, min(int(current), total))
        self.count_label.setText(f"{current}/{total}")
        has_any = total > 0
        self.prev_btn.setEnabled(has_any)
        self.next_btn.setEnabled(has_any)

    def eventFilter(self, obj, event):
        if obj is self.input and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            mods = event.modifiers()
            if key == Qt.Key.Key_Escape:
                self.close_search()
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if mods & Qt.KeyboardModifier.ShiftModifier:
                    self.prev_requested.emit()
                else:
                    self.next_requested.emit()
                return True
        return super().eventFilter(obj, event)


def attach_chat_search_to_window(win, parent: QWidget, rlay) -> ChatSearchBar:
    """将 ChatSearchBar 挂在顶栏下方（不挤占 Sticky 翻唱任务条），绑定 Ctrl+F 与顶栏入口。"""
    from petcore.chat.search_highlighter import SessionSearchController

    bar = ChatSearchBar(parent)
    win.chat_search_bar = bar
    idx = rlay.indexOf(win.top_bar) if hasattr(win, "top_bar") else 0
    rlay.insertWidget(max(0, idx + 1), bar)

    ctrl = SessionSearchController(win, search_bar=bar)
    win.chat_search_ctrl = ctrl

    bar.query_changed.connect(ctrl.search)
    bar.next_requested.connect(ctrl.next_match)
    bar.prev_requested.connect(ctrl.prev_match)
    bar.closed.connect(ctrl.clear)

    win.open_chat_search = bar.open_search
    if hasattr(win, "top_bar") and hasattr(win.top_bar, "search_requested"):
        win.top_bar.search_requested.connect(bar.open_search)

    sc = QShortcut(QKeySequence("Ctrl+F"), win)
    sc.activated.connect(bar.open_search)
    win._chat_search_shortcut = sc
    return bar
