# -*- coding: utf-8 -*-
"""quote_reply_bar.py — 输入框上方引用预览条与气泡内紧凑引用块（方案 B Phase 2）。

设计要点：
- QuoteReplyBar：输入框上方紧凑预览条（角色 + 单行截断预览 + × 取消），高度 <= 32px；
- 发送时通过 format_quoted_prompt 把引用内容作为用户消息上下文前缀附带给模型，不改 system prompt；
- BubbleQuoteBlock：渲染在新发出气泡顶部的紧凑引用块，点击可滚动回原消息。
"""
from __future__ import annotations

import re
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QWidget,
)

QUOTE_BAR_MAX_H = 32
QUOTE_PREVIEW_CHARS = 80


def _role_display_name(role: str, pet_name: str = "大肥鱼") -> str:
    if role == "user":
        return "我"
    return (pet_name or "大肥鱼").strip() or "大肥鱼"


def compact_quote_preview(text: str, max_chars: int = QUOTE_PREVIEW_CHARS) -> str:
    """将多行引用文本折叠为单行紧凑摘要。"""
    one = re.sub(r"\s+", " ", (text or "").strip())
    if len(one) <= max_chars:
        return one
    return one[: max(8, max_chars - 1)] + "…"


def format_quoted_prompt(
    quote: dict[str, Any] | None, user_text: str, pet_name: str = "大肥鱼"
) -> str:
    """构造带引用上下文前缀的用户发言（只追加在 user content，不破坏 Prefix Cache）。"""
    body = (user_text or "").strip()
    if not quote or not isinstance(quote, dict):
        return body
    qtext = compact_quote_preview(str(quote.get("text") or ""), max_chars=120)
    if not qtext:
        return body
    who = _role_display_name(str(quote.get("role") or ""), pet_name=pet_name)
    prefix = f"[引用 {who} 的消息：“{qtext}”]"
    return f"{prefix}\n{body}" if body else prefix


class QuoteReplyBar(QFrame):
    """输入框上方的紧凑引用预览条。"""

    cancelled = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("QuoteReplyBar")
        self.setMaximumHeight(QUOTE_BAR_MAX_H)
        self._quote: dict[str, Any] | None = None
        self._target_bubble = None
        self._full_preview = ""

        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 3, 6, 3)
        lay.setSpacing(6)

        self.accent = QFrame(self)
        self.accent.setFixedWidth(3)
        self.accent.setStyleSheet("background:#5b8def;border-radius:1px;")
        lay.addWidget(self.accent)

        self.preview_label = QLabel("", self)
        self.preview_label.setObjectName("QuotePreviewLabel")
        self.preview_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.preview_label.setMinimumWidth(40)
        lay.addWidget(self.preview_label, 1)

        self.close_btn = QPushButton("×", self)
        self.close_btn.setObjectName("QuoteCloseBtn")
        self.close_btn.setFixedSize(20, 20)
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.setToolTip("取消引用")
        self.close_btn.clicked.connect(self.clear_quote)
        lay.addWidget(self.close_btn, 0)

        self.setStyleSheet(
            "QFrame#QuoteReplyBar{"
            "background:#f3f6fc;border:1px solid #dde4f2;border-radius:8px;}"
            "QLabel#QuotePreviewLabel{color:#556075;font-size:11px;background:transparent;}"
            "QPushButton#QuoteCloseBtn{"
            "background:transparent;border:none;border-radius:10px;"
            "color:#7a8499;font-size:13px;font-weight:bold;}"
            "QPushButton#QuoteCloseBtn:hover{background:#e4eaf6;color:#2b354a;}"
        )
        self.hide()

    def set_quote(
        self,
        role: str,
        text: str,
        ts: Any = None,
        bubble=None,
        pet_name: str = "大肥鱼",
    ):
        preview = compact_quote_preview(text)
        if not preview:
            self.clear_quote()
            return
        self._quote = {"role": role, "text": preview, "ts": ts}
        self._target_bubble = bubble
        who = _role_display_name(role, pet_name=pet_name)
        self._full_preview = f"引用 {who}：{preview}"
        self._apply_elide()
        self.setToolTip(self._full_preview)
        self.show()

    def clear_quote(self):
        had = self._quote is not None
        self._quote = None
        self._target_bubble = None
        self._full_preview = ""
        self.preview_label.setText("")
        self.hide()
        if had:
            self.cancelled.emit()

    def has_quote(self) -> bool:
        return self._quote is not None

    def active_quote(self) -> dict[str, Any] | None:
        return dict(self._quote) if self._quote is not None else None

    def target_bubble(self):
        return self._target_bubble

    def _apply_elide(self):
        avail = max(80, self.preview_label.width() - 4)
        fm = QFontMetrics(self.preview_label.font())
        self.preview_label.setText(
            fm.elidedText(self._full_preview, Qt.TextElideMode.ElideRight, avail)
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._full_preview:
            self._apply_elide()


class BubbleQuoteBlock(QFrame):
    """渲染在消息气泡顶部的紧凑引用块，点击可尝试滚动回原消息。"""

    clicked = Signal(object)

    def __init__(self, quote: dict[str, Any] | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("BubbleQuoteBlock")
        self._quote: dict[str, Any] | None = None
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 3, 6, 3)
        lay.setSpacing(5)

        bar = QFrame(self)
        bar.setFixedWidth(2)
        bar.setStyleSheet("background:rgba(91,141,239,0.75);border-radius:1px;")
        lay.addWidget(bar)

        self.label = QLabel("", self)
        self.label.setObjectName("BubbleQuoteText")
        self.label.setWordWrap(False)
        lay.addWidget(self.label, 1)

        self.setStyleSheet(
            "QFrame#BubbleQuoteBlock{"
            "background:rgba(0,0,0,0.045);border-radius:6px;margin-bottom:4px;}"
            "QLabel#BubbleQuoteText{color:#667085;font-size:11px;background:transparent;}"
        )
        self.set_quote(quote)

    def set_quote(self, quote: dict[str, Any] | None, pet_name: str = "大肥鱼"):
        if not quote or not isinstance(quote, dict) or not str(quote.get("text") or "").strip():
            self._quote = None
            self.hide()
            return
        self._quote = dict(quote)
        who = _role_display_name(str(quote.get("role") or ""), pet_name=pet_name)
        preview = compact_quote_preview(str(quote.get("text") or ""), max_chars=44)
        self.label.setText(f"{who}：{preview}")
        self.setToolTip(f"点击定位原消息：{preview}")
        self.show()

    def quote_data(self) -> dict[str, Any] | None:
        return dict(self._quote) if self._quote else None

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._quote is not None:
            self.clicked.emit(dict(self._quote))
            event.accept()
            return
        super().mouseReleaseEvent(event)


def scroll_to_quoted_message(win, quote: dict[str, Any] | None) -> bool:
    """根据 quote 的 ts / text 在当前会话气泡中定位并滚动到原消息。"""
    if not quote or not hasattr(win, "msg_layout") or not hasattr(win, "scroll"):
        return False
    target_ts = quote.get("ts")
    target_text = compact_quote_preview(str(quote.get("text") or ""), max_chars=40)
    from petcore.chat.widgets import ChatBubble

    found = None
    for i in range(win.msg_layout.count()):
        w = win.msg_layout.itemAt(i).widget()
        if w is None:
            continue
        b = w.findChild(ChatBubble)
        if b is None:
            continue
        if target_ts is not None and getattr(b, "ts", None) == target_ts:
            found = b
            break
        if target_text and target_text in compact_quote_preview(b.plain_text(), max_chars=120):
            found = b
    if found is None:
        return False
    try:
        win.scroll.ensureWidgetVisible(found, 20, 60)
    except Exception:
        pass
    return True


def attach_quote_bar_to_window(win, parent: QWidget, card_layout) -> QuoteReplyBar:
    """将 QuoteReplyBar 挂载到输入框卡片顶部，并给 ChatWindow 绑定 set_quote_reply。"""
    bar = QuoteReplyBar(parent)
    win.quote_bar = bar
    card_layout.insertWidget(0, bar)

    def _set_quote(role: str, text: str, ts=None, bubble=None):
        pet_name = "大肥鱼"
        try:
            from petcore.consts import pet_name_from_cfg
            pet_name = pet_name_from_cfg(win.pet.cfg)
        except Exception:
            pass
        bar.set_quote(role, text, ts=ts, bubble=bubble, pet_name=pet_name)
        if hasattr(win, "input"):
            win.input.setFocus()

    win.set_quote_reply = _set_quote
    return bar


def consume_pending_quote(win, user_text: str) -> tuple[str, dict[str, Any] | None]:
    """发送消息时取出并清空当前引用，返回 (附带引用上下文的文本, quote元数据)。"""
    bar = getattr(win, "quote_bar", None)
    if bar is None or not bar.has_quote():
        return user_text, None
    quote = bar.active_quote()
    bar.clear_quote()
    pet_name = "大肥鱼"
    try:
        from petcore.consts import pet_name_from_cfg
        pet_name = pet_name_from_cfg(win.pet.cfg)
    except Exception:
        pass
    return format_quoted_prompt(quote, user_text, pet_name=pet_name), quote


def record_user_turn_with_quote(win, text: str) -> str:
    """消费待发送引用、写入用户消息并渲染气泡，返回最终发给模型的文本。"""
    send_text, quote_meta = consume_pending_quote(win, text)
    u_msg = {"role": "user", "content": send_text, "ts": win._chat_runtime["time"].time()}
    if quote_meta:
        u_msg["quote"] = quote_meta
    win.messages.append(u_msg)
    win._maybe_auto_title(text)
    win._turn_user_bubble = win.render_message("user", text, msg_ref=u_msg, quote=quote_meta)
    win._turn_user_text = send_text
    return send_text
