# -*- coding: utf-8 -*-
"""call_invite_ui.py — 主动语音通话邀请的轻量顶部横幅组件。

原则：
  - 仅展示可点击/可关闭的提示条，绝不在未点击「接听」前自动开麦。
  - 在 DFY_TEST_MODE=1 且无 QApplication 时安全跳过，避免测试弹窗或崩溃。
"""

from __future__ import annotations

import logging
import os
import time

_logger = logging.getLogger("dafeiyu.call_invite_ui")

_BANNER_QSS = (
    "QFrame#CallInviteBanner {"
    "  background: rgba(255, 248, 240, 235);"
    "  border: 1px solid rgba(235, 195, 155, 210);"
    "  border-radius: 10px;"
    "  margin: 4px 10px 2px 10px;"
    "}"
    "QLabel#CallInviteText {"
    "  color: #4a3525; font-size: 12px; background: transparent;"
    "}"
    "QPushButton#CallInviteAccept {"
    "  background: #4caf7d; color: #ffffff; border: none;"
    "  border-radius: 6px; padding: 3px 10px; font-size: 12px;"
    "}"
    "QPushButton#CallInviteAccept:hover { background: #3f9b6d; }"
    "QPushButton#CallInviteDismiss {"
    "  background: rgba(0, 0, 0, 14); color: #665544; border: none;"
    "  border-radius: 6px; padding: 3px 10px; font-size: 12px;"
    "}"
    "QPushButton#CallInviteDismiss:hover { background: rgba(0, 0, 0, 24); }"
)


def _find_host_layout(win):
    """定位聊天窗口右栏布局与插入位置（优先紧跟在顶栏/通话面板之后）。"""
    for attr in ("call_panel", "top_bar"):
        anchor = getattr(win, attr, None)
        if anchor is None:
            continue
        parent = anchor.parentWidget() if callable(getattr(anchor, "parentWidget", None)) else None
        lay = parent.layout() if parent is not None and callable(getattr(parent, "layout", None)) else None
        if lay is not None:
            idx = lay.indexOf(anchor)
            return parent, lay, (idx + 1 if idx >= 0 else 1)
    lay = win.layout() if callable(getattr(win, "layout", None)) else None
    return win, lay, 0


def _create_banner_widget(win, qt_mods):
    """创建并挂载可复用的顶部邀请横幅。"""
    QFrame, QHBoxLayout, QLabel, QPushButton, Qt = qt_mods
    parent, lay, insert_idx = _find_host_layout(win)

    banner = QFrame(parent)
    banner.setObjectName("CallInviteBanner")
    banner.setStyleSheet(_BANNER_QSS)

    row = QHBoxLayout(banner)
    row.setContentsMargins(10, 6, 10, 6)
    row.setSpacing(8)

    label = QLabel("", banner)
    label.setObjectName("CallInviteText")
    label.setWordWrap(True)
    row.addWidget(label, 1)

    accept_btn = QPushButton("接听", banner)
    accept_btn.setObjectName("CallInviteAccept")
    accept_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    row.addWidget(accept_btn)

    dismiss_btn = QPushButton("稍后", banner)
    dismiss_btn.setObjectName("CallInviteDismiss")
    dismiss_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    row.addWidget(dismiss_btn)

    banner._text_label = label
    banner._accept_btn = accept_btn
    banner._dismiss_btn = dismiss_btn
    banner._on_accept = None
    banner._on_dismiss = None

    def _handle_accept():
        banner.hide()
        cb = banner._on_accept
        if callable(cb):
            cb()
            return
        in_call = bool(getattr(win, "_in_voice_call", False))
        toggle = getattr(win, "toggle_voice_call", None)
        if not in_call and callable(toggle):
            toggle()

    def _handle_dismiss():
        banner.hide()
        win._last_call_invite_ts = time.time()
        cb = banner._on_dismiss
        if callable(cb):
            cb()

    accept_btn.clicked.connect(_handle_accept)
    dismiss_btn.clicked.connect(_handle_dismiss)

    if lay is not None:
        if callable(getattr(lay, "insertWidget", None)):
            lay.insertWidget(insert_idx, banner)
        elif callable(getattr(lay, "addWidget", None)):
            lay.addWidget(banner)

    win._call_invite_banner = banner
    return banner


def show_call_invite_banner(
    win,
    message: str,
    *,
    on_accept=None,
    on_dismiss=None,
) -> object | None:
    """在聊天窗口顶部展示/复用语音通话邀请横幅。

    用户必须显式点击「接听」才会触发通话；点击「稍后」会隐藏并记录冷却时间戳。
    """
    if win is None:
        return None
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import (
            QApplication,
            QFrame,
            QHBoxLayout,
            QLabel,
            QPushButton,
        )
    except Exception as ex:
        _logger.debug("加载 PySide6 失败，跳过通话邀请横幅: %s", ex)
        return None

    if os.environ.get("DFY_TEST_MODE") == "1" and QApplication.instance() is None:
        return None

    banner = getattr(win, "_call_invite_banner", None)
    if banner is None:
        banner = _create_banner_widget(
            win, (QFrame, QHBoxLayout, QLabel, QPushButton, Qt)
        )

    banner._on_accept = on_accept
    banner._on_dismiss = on_dismiss
    banner._text_label.setText(f"📞 {message}")
    banner.show()
    return banner
