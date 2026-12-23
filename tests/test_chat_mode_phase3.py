# -*- coding: utf-8 -*-
"""tests/test_chat_mode_phase3.py — 聊天模式方案 B Phase 3 隔离单元测试。"""
from __future__ import annotations

import os
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["DFY_TEST_MODE"] = "1"
os.environ.setdefault("DFY_APP_DIR", os.path.join(tempfile.gettempdir(), "dfy-chat-mode-p3"))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from petcore.chat.chat_search_bar import (  # noqa: E402
    SEARCH_BAR_H,
    ChatSearchBar,
    attach_chat_search_to_window,
)
from petcore.chat.search_highlighter import (  # noqa: E402
    PULSE_HIGHLIGHT_MS,
    SessionSearchController,
    compute_center_scroll_value,
    find_matching_bubbles,
    pulse_highlight_bubble,
)
from petcore.chat.topbar import ChatTopBar  # noqa: E402
from petcore.chat.widgets import ChatBubble  # noqa: E402


def _ensure_app():
    return QApplication.instance() or QApplication([])


def test_search_bar_lifecycle_and_esc_close():
    _ensure_app()
    bar = ChatSearchBar()
    assert bar.isHidden()
    assert bar.height() == SEARCH_BAR_H

    bar.open_search()
    assert not bar.isHidden()

    bar.set_match_status(2, 5)
    assert bar.count_label.text() == "2/5"
    assert bar.next_btn.isEnabled() and bar.prev_btn.isEnabled()

    closed = []
    bar.closed.connect(lambda: closed.append(True))
    esc = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
    assert bar.eventFilter(bar.input, esc) is True
    assert bar.isHidden()
    assert closed == [True]
    assert bar.count_label.text() == "0/0"


def test_search_highlighter_scan_center_and_pulse():
    _ensure_app()
    b1 = ChatBubble("user", "今天上海天气怎么样？")
    b2 = ChatBubble("assistant", "上海今天多云，晚上有点凉。")
    b3 = ChatBubble("user", "那明天还去外滩吗？")
    b4 = ChatBubble("assistant", "SHANGHAI 明天晴天，适合去外滩！")

    hits = find_matching_bubbles([b1, b2, b3, b4], "上海")
    assert hits == [b1, b2]

    hits_ci = find_matching_bubbles([b1, b2, b3, b4], "shanghai")
    assert hits_ci == [b4]

    # 居中计算
    assert compute_center_scroll_value(bubble_y=500, bubble_h=60, viewport_h=300, max_scroll=1000) == 380
    assert compute_center_scroll_value(bubble_y=20, bubble_h=40, viewport_h=300, max_scroll=1000) == 0
    assert compute_center_scroll_value(bubble_y=1100, bubble_h=60, viewport_h=300, max_scroll=900) == 900

    # 脉冲高亮（约 0.6s）
    assert PULSE_HIGHLIGHT_MS == 600
    pulse_highlight_bubble(b2, duration_ms=120)
    assert b2.property("searchPulse") == "true"
    assert "#4c8bf5" in b2.styleSheet()


def test_controller_and_window_attachment_without_displacing_task_banner():
    _ensure_app()
    win = QWidget()
    rlay = QVBoxLayout(win)
    win.top_bar = ChatTopBar(win)
    rlay.addWidget(win.top_bar)
    win.task_banner = QWidget(win)
    rlay.addWidget(win.task_banner)

    win.scroll = QScrollArea(win)
    win.scroll.setWidgetResizable(True)
    cont = QWidget()
    win.msg_layout = QVBoxLayout(cont)
    b1 = ChatBubble("user", "第一条关于火锅的消息")
    b2 = ChatBubble("assistant", "普通聊天内容")
    b3 = ChatBubble("assistant", "第二条也是火锅推荐")
    for b in (b1, b2, b3):
        win.msg_layout.addWidget(b)
    win.msg_layout.addStretch(1)
    win.scroll.setWidget(cont)
    rlay.addWidget(win.scroll, 1)

    bar = attach_chat_search_to_window(win, win, rlay)
    # 搜索条位于 top_bar 下方、task_banner 上方，不挤占 task_banner
    assert rlay.indexOf(bar) == rlay.indexOf(win.top_bar) + 1
    assert rlay.indexOf(win.task_banner) == rlay.indexOf(bar) + 1

    # 顶栏 ⋯ 菜单入口触发搜索条展开
    win.top_bar.search_session_action.trigger()
    assert not bar.isHidden()

    ctrl: SessionSearchController = win.chat_search_ctrl
    bar.input.setText("火锅")
    assert ctrl.match_count() == 2
    assert bar.count_label.text() == "1/2"
    assert ctrl.current_bubble() is b1

    ctrl.next_match()
    assert bar.count_label.text() == "2/2"
    assert ctrl.current_bubble() is b3

    ctrl.prev_match()
    assert bar.count_label.text() == "1/2"
    assert ctrl.current_bubble() is b1
