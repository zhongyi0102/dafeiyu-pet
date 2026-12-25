# -*- coding: utf-8 -*-
"""bubble_actions.py — 气泡悬浮微操作条、右键菜单增强与候选回复切换器（方案 B Phase 1）。

设计要点：
- BubbleActionBar：Hover 显示、平时零常驻高度，支持 Quote / Regenerate / Edit & Resend / Speak / Delete / Copy；
- VariantSwitcherWidget：SillyTavern 式 `‹ 1/2 ›` 候选回复切换器，原地更新气泡与 chats.json；
- 全部元数据（variants / active_variant）均为可选字段，向后兼容旧 chats.json；
- 宿主窗口（ChatWindow / ChatBubble）仅需极简胶水调用。
"""
from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import QEvent, QObject, QSize, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from petcore.chat.svg_icons import render_svg_icon
from petcore.chat.ui_tokens import (
    BTN_ACTION,
    ICON_ACTION,
    ICON_DEFAULT,
    RADIUS_ACTION_BTN,
    SURFACE_HOVER,
)
from petcore.consts import log


# ---------------- 纯逻辑辅助（便于单测与数据一致性） ----------------

def init_message_variants(msg: dict[str, Any]) -> tuple[list[str], int]:
    """确保 assistant 消息的 variants / active_variant 合法，返回 (variants, active_idx)。"""
    content = str(msg.get("content") or "")
    raw = msg.get("variants")
    if isinstance(raw, list) and raw:
        variants = [str(x or "") for x in raw]
    else:
        variants = [content]
    idx = msg.get("active_variant", len(variants) - 1)
    try:
        idx = int(idx)
    except (TypeError, ValueError):
        idx = 0
    idx = max(0, min(idx, len(variants) - 1))
    return variants, idx


def append_message_variant(msg: dict[str, Any], new_text: str) -> tuple[int, list[str]]:
    """为 assistant 消息追加一版重生成候选，并激活新版本。"""
    variants, _ = init_message_variants(msg)
    variants.append(str(new_text or ""))
    active = len(variants) - 1
    msg["variants"] = variants
    msg["active_variant"] = active
    msg["content"] = variants[active]
    return active, variants


def switch_message_variant(msg: dict[str, Any], delta: int) -> tuple[int, str]:
    """原地切换候选回复索引（不越界），同步更新 msg['content']。"""
    variants, cur = init_message_variants(msg)
    nxt = max(0, min(len(variants) - 1, cur + int(delta)))
    msg["variants"] = variants
    msg["active_variant"] = nxt
    msg["content"] = variants[nxt]
    return nxt, variants[nxt]


def truncate_after_edit(
    messages: list[dict[str, Any]], index: int, new_text: str
) -> list[dict[str, Any]]:
    """就地编辑第 index 条用户消息并截断其后全部历史，返回新列表（原地修改并返回）。"""
    if index < 0 or index >= len(messages):
        return messages
    messages[index]["content"] = (new_text or "").strip()
    del messages[index + 1:]
    return messages


def delete_message_at(messages: list[dict[str, Any]], index: int) -> dict[str, Any] | None:
    """删除第 index 条消息，返回被删消息对象。"""
    if index < 0 or index >= len(messages):
        return None
    return messages.pop(index)


# ---------------- UI 控件：悬浮微操作条 & 候选切换器 ----------------

class BubbleActionBar(QFrame):
    """气泡悬浮微操作条（Hover 显示，平时隐藏、零常驻高度）。"""

    quote_requested = Signal()
    regenerate_requested = Signal()
    edit_requested = Signal()
    recall_requested = Signal()
    speak_requested = Signal()
    delete_requested = Signal()
    copy_requested = Signal()

    def __init__(self, role: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.role = role
        self.setObjectName("BubbleActionBar")
        self.setFixedHeight(BTN_ACTION + 2)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 1, 0, 1)
        lay.setSpacing(2)

        self.buttons: dict[str, QPushButton] = {}
        self._add_btn("quote", "reply", "引用回复", self.quote_requested.emit, lay)
        if role == "assistant":
            self._add_btn("regenerate", "refresh-cw", "换一版（重新生成）", self.regenerate_requested.emit, lay)
            self._add_btn("speak", "volume-2", "朗读这条消息", self.speak_requested.emit, lay)
        elif role == "user":
            self._add_btn("edit", "pencil", "编辑并重发", self.edit_requested.emit, lay)
        self._add_btn("copy", "copy", "复制", self.copy_requested.emit, lay)
        self._add_btn("delete", "trash-2", "删除这条消息", self.delete_requested.emit, lay)

        self.setStyleSheet(
            "QFrame#BubbleActionBar{"
            "background:transparent;border:none;}"
            "QPushButton#BubbleActBtn{"
            "background:transparent;border:none;border-radius:%dpx;padding:0;}"
            "QPushButton#BubbleActBtn:hover{"
            "background:%s;}"
            "QPushButton#BubbleActBtn:pressed{"
            "background:rgba(15, 23, 42, 0.10);}"
            % (RADIUS_ACTION_BTN, SURFACE_HOVER)
        )
        self.hide()

    def _add_btn(self, key: str, icon_name: str, tip: str, cb, lay: QHBoxLayout):
        btn = QPushButton("", self)
        btn.setObjectName("BubbleActBtn")
        btn.setFixedSize(BTN_ACTION, BTN_ACTION)
        btn.setIcon(render_svg_icon(icon_name, color=ICON_DEFAULT, size=ICON_ACTION))
        btn.setIconSize(QSize(ICON_ACTION, ICON_ACTION))
        btn.setToolTip(tip)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn.clicked.connect(cb)
        lay.addWidget(btn)
        self.buttons[key] = btn


class VariantSwitcherWidget(QWidget):
    """SillyTavern 式 `‹ 1/2 ›` 候选回复切换器（单版自动隐藏）。"""

    variant_changed = Signal(int, str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("VariantSwitcher")
        self._variants: list[str] = []
        self._active = 0
        self.setFixedHeight(20)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 0)
        lay.setSpacing(3)

        self.prev_btn = QPushButton("‹", self)
        self.prev_btn.setObjectName("VariantNavBtn")
        self.prev_btn.setFixedSize(18, 18)
        self.prev_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.prev_btn.clicked.connect(self.prev_variant)

        self.counter = QLabel("1/1", self)
        self.counter.setObjectName("VariantCounter")

        self.next_btn = QPushButton("›", self)
        self.next_btn.setObjectName("VariantNavBtn")
        self.next_btn.setFixedSize(18, 18)
        self.next_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.next_btn.clicked.connect(self.next_variant)

        lay.addWidget(self.prev_btn)
        lay.addWidget(self.counter)
        lay.addWidget(self.next_btn)

        self.setStyleSheet(
            "QPushButton#VariantNavBtn{"
            "background:transparent;border:none;border-radius:4px;"
            "color:#6c768a;font-size:12px;font-weight:bold;padding:0;}"
            "QPushButton#VariantNavBtn:hover{background:#e9eef8;color:#2b354a;}"
            "QPushButton#VariantNavBtn:disabled{color:#c0c7d4;}"
            "QLabel#VariantCounter{color:#7a8499;font-size:11px;background:transparent;}"
        )
        self.hide()

    def set_variants(self, variants: list[str] | None, active_idx: int = 0):
        self._variants = [str(v or "") for v in (variants or [])]
        if len(self._variants) <= 1:
            self._active = 0
            self.hide()
            return
        self._active = max(0, min(int(active_idx), len(self._variants) - 1))
        self._sync()
        self.show()

    def current_index(self) -> int:
        return self._active

    def current_text(self) -> str:
        if 0 <= self._active < len(self._variants):
            return self._variants[self._active]
        return ""

    def prev_variant(self):
        if self._active > 0:
            self._active -= 1
            self._sync()
            self.variant_changed.emit(self._active, self._variants[self._active])

    def next_variant(self):
        if self._active + 1 < len(self._variants):
            self._active += 1
            self._sync()
            self.variant_changed.emit(self._active, self._variants[self._active])

    def _sync(self):
        total = len(self._variants)
        self.counter.setText(f"{self._active + 1}/{total}")
        self.prev_btn.setEnabled(self._active > 0)
        self.next_btn.setEnabled(self._active + 1 < total)


class _BubbleHoverFilter(QObject):
    """给气泡外层纵向容器安装 Hover 监听，悬停时在气泡下方外侧展示 BubbleActionBar。"""

    def __init__(self, target: QWidget, bar: BubbleActionBar):
        super().__init__(target)
        self._target = target
        self._bar = bar

    def eventFilter(self, obj, event):
        et = event.type()
        if et == QEvent.Type.Enter:
            self._bar.show()
        elif et == QEvent.Type.Leave:
            self._bar.hide()
        return False


def attach_bubble_controls(bubble) -> None:
    """给 ChatBubble 挂载隐藏的动作信号源（供右键菜单与双击引用复用）与候选回复切换器。"""
    if getattr(bubble, "role", "") not in ("user", "assistant"):
        return
    bar = BubbleActionBar(bubble.role, bubble)
    bar.hide()
    bubble.action_bar = bar
    bubble._hover_filter = None

    if bubble.role == "assistant":
        sw = VariantSwitcherWidget(bubble)
        bubble.variant_switcher = sw
        lay = bubble.layout()
        if lay is not None:
            lay.addWidget(sw, 0, Qt.AlignmentFlag.AlignRight)


def mount_bubble_with_action_bar(bubble, parent: QWidget | None = None) -> QWidget:
    """将 ChatBubble 装入对齐容器；悬停操作条默认隐藏不占位，所有操作统一收进右键菜单与双击引用。"""
    col = QWidget(parent)
    col.setObjectName("BubbleActionColumn")
    vlay = QVBoxLayout(col)
    vlay.setContentsMargins(0, 0, 0, 0)
    vlay.setSpacing(0)

    align = (
        Qt.AlignmentFlag.AlignRight
        if getattr(bubble, "role", "") == "user"
        else Qt.AlignmentFlag.AlignLeft
    )
    vlay.addWidget(bubble, 0, align)

    bar = getattr(bubble, "action_bar", None)
    if bar is not None:
        old_flt = getattr(bubble, "_hover_filter", None)
        if old_flt is not None:
            bubble.removeEventFilter(old_flt)
        bar.setParent(col)
        bar.hide()
        bubble._hover_filter = None

    bubble._action_col = col
    return col


def populate_bubble_context_menu(bubble, menu) -> None:
    """往 ChatBubble 的右键菜单追加方案 B 快捷动作。"""
    bar = getattr(bubble, "action_bar", None)
    if bar is None:
        return
    if menu.actions():
        menu.addSeparator()
    menu.addAction("引用回复", bar.quote_requested.emit)
    if bubble.role == "assistant":
        menu.addAction("换一版（重新生成）", bar.regenerate_requested.emit)
        menu.addAction("朗读这条消息", bar.speak_requested.emit)
    elif bubble.role == "user":
        menu.addAction("编辑并重发", bar.edit_requested.emit)
        msg_ref = getattr(bubble, "_msg_ref", None)
        already_recalled = isinstance(msg_ref, dict) and (
            msg_ref.get("recalled") is True or msg_ref.get("kind") == "recalled")
        if not already_recalled:
            menu.addAction("撤回消息", bar.recall_requested.emit)
    menu.addAction("删除这条消息", bar.delete_requested.emit)


# ---------------- ChatWindow 级动作胶水 ----------------

def _find_msg_index(win, bubble) -> int:
    msg_ref = getattr(bubble, "_msg_ref", None)
    msgs = getattr(win, "messages", None) or []
    if msg_ref is not None:
        for i, m in enumerate(msgs):
            if m is msg_ref:
                return i
    ts = getattr(bubble, "ts", None)
    txt = bubble.plain_text()
    for i in range(len(msgs) - 1, -1, -1):
        m = msgs[i]
        if m.get("role") == bubble.role and str(m.get("content") or "") == txt:
            if ts is None or m.get("ts") == ts:
                return i
    return -1


def _open_inline_editor(win, bubble):
    """在用户气泡内展开就地编辑器（保存重发 / 取消）。"""
    if getattr(bubble, "_inline_editor", None) is not None:
        return
    box = QFrame(bubble)
    box.setObjectName("InlineEditBox")
    lay = QVBoxLayout(box)
    lay.setContentsMargins(0, 4, 0, 0)
    lay.setSpacing(4)

    ed = QPlainTextEdit(box)
    ed.setPlainText(bubble.plain_text())
    ed.setFixedHeight(64)
    lay.addWidget(ed)

    row = QHBoxLayout()
    row.setSpacing(6)
    row.addStretch(1)
    cancel_btn = QPushButton("取消", box)
    save_btn = QPushButton("保存并重发", box)
    row.addWidget(cancel_btn)
    row.addWidget(save_btn)
    lay.addLayout(row)

    def _close():
        bubble._inline_editor = None
        box.deleteLater()
        bubble.label.show()

    def _commit():
        new_text = ed.toPlainText().strip()
        _close()
        if new_text:
            edit_and_resend_message(win, bubble, new_text)

    cancel_btn.clicked.connect(_close)
    save_btn.clicked.connect(_commit)
    bubble._inline_editor = box
    bubble.label.hide()
    bubble.layout().insertWidget(bubble.layout().indexOf(bubble.label) + 1, box)
    ed.setFocus()


def edit_and_resend_message(win, bubble, new_text: str) -> bool:
    """编辑用户消息并截断其后历史，重新发起对话。"""
    if getattr(win, "busy", False):
        return False
    idx = _find_msg_index(win, bubble)
    if idx < 0:
        return False
    truncate_after_edit(win.messages, idx, new_text)
    win.save_history()
    if hasattr(win, "_render_current_session"):
        win._render_current_session()
    win._turn_user_text = new_text
    if hasattr(win, "_start_plain_chat"):
        win._start_plain_chat(new_text)
    return True


def regenerate_assistant_message(win, bubble) -> bool:
    """对指定 assistant 气泡发起「换一版」重生成（结果写入 variants，不重建气泡）。"""
    if getattr(win, "busy", False):
        return False
    idx = _find_msg_index(win, bubble)
    if idx < 0:
        return False
    msg = win.messages[idx]
    if msg.get("role") != "assistant":
        return False
    init_message_variants(msg)
    win._regen_target_msg = msg
    win._regen_target_bubble = bubble
    win._regen_history_cut = idx
    win.busy = True
    win._stop_seen = False
    win.current_text = ""
    win.current_bubble = bubble
    if hasattr(win, "_update_busy_ui"):
        win._update_busy_ui()
    if hasattr(win, "_show_typing"):
        win._show_typing()
    if hasattr(win, "_start_chat_stream"):
        win._start_chat_stream()
    return True


def apply_regenerated_reply(win, full_text: str) -> bool:
    """流式完成后若处于重生成模式，把新回复追加为新候选并原地更新。"""
    msg = getattr(win, "_regen_target_msg", None)
    bubble = getattr(win, "_regen_target_bubble", None)
    if msg is None or bubble is None:
        return False
    win._regen_target_msg = None
    win._regen_target_bubble = None
    win._regen_history_cut = None

    active, variants = append_message_variant(msg, full_text)
    try:
        bubble.set_text(variants[active])
        sw = getattr(bubble, "variant_switcher", None)
        if sw is not None:
            sw.set_variants(variants, active)
    except Exception as ex:
        log("[聊天] 重生成候选更新失败: %s" % ex, logging.WARNING)
    win.save_history()
    if hasattr(win, "_finish_busy"):
        win._finish_busy()
    return True


def bind_bubble_actions(win, bubble, msg_ref: dict[str, Any] | None = None) -> None:
    """将 ChatBubble 的悬浮条与候选切换器绑定到 ChatWindow。"""
    if bubble is None:
        return
    if msg_ref is not None:
        bubble._msg_ref = msg_ref
        if bubble.role == "assistant" and msg_ref.get("variants"):
            variants, active = init_message_variants(msg_ref)
            sw = getattr(bubble, "variant_switcher", None)
            if sw is not None:
                sw.set_variants(variants, active)
        if msg_ref.get("traces"):
            from petcore.chat.tool_trace_pill import attach_traces_to_bubble
            attach_traces_to_bubble(bubble, msg_ref.get("traces"))

    bar = getattr(bubble, "action_bar", None)
    if bar is not None:
        bar.copy_requested.connect(
            lambda b=bubble: _copy_bubble(b))
        bar.quote_requested.connect(
            lambda w=win, b=bubble: _quote_bubble(w, b))
        bar.delete_requested.connect(
            lambda w=win, b=bubble: _delete_bubble(w, b))
        if bubble.role == "assistant":
            bar.regenerate_requested.connect(
                lambda w=win, b=bubble: regenerate_assistant_message(w, b))
            bar.speak_requested.connect(
                lambda w=win, b=bubble: _speak_bubble(w, b))
        elif bubble.role == "user":
            bar.edit_requested.connect(
                lambda w=win, b=bubble: _open_inline_editor(w, b))
            bar.recall_requested.connect(
                lambda w=win, b=bubble: _recall_bubble(w, b))

    sw = getattr(bubble, "variant_switcher", None)
    if sw is not None:
        sw.variant_changed.connect(
            lambda idx, text, w=win, b=bubble: _on_variant_switched(w, b, idx, text))


def _copy_bubble(bubble):
    try:
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText(bubble.plain_text())
    except Exception:
        pass


def _quote_bubble(win, bubble):
    setter = getattr(win, "set_quote_reply", None)
    if callable(setter):
        setter(bubble.role, bubble.plain_text(), getattr(bubble, "ts", None), bubble=bubble)
        return
    win._pending_quote = {
        "role": bubble.role,
        "text": bubble.plain_text(),
        "ts": getattr(bubble, "ts", None),
    }


def _delete_bubble(win, bubble):
    if getattr(win, "busy", False):
        return
    idx = _find_msg_index(win, bubble)
    if idx >= 0:
        delete_message_at(win.messages, idx)
        win.save_history()
    if hasattr(win, "_remove_bubble"):
        win._remove_bubble(bubble)
    if hasattr(win, "_update_empty_state"):
        win._update_empty_state()


def _recall_bubble(win, bubble):
    from petcore.chat.chat_ops_ui import recall_bubble
    return recall_bubble(win, bubble)


def _speak_bubble(win, bubble):
    text = (bubble.plain_text() or "").strip()
    if not text:
        return
    if hasattr(win, "_gen_voice_bubble"):
        try:
            win._gen_voice_bubble(text)
            return
        except Exception:
            pass
    try:
        if hasattr(win, "pet") and hasattr(win.pet, "say"):
            win.pet.say(text[:80])
    except Exception:
        pass


def _on_variant_switched(win, bubble, idx: int, text: str):
    msg_ref = getattr(bubble, "_msg_ref", None)
    if msg_ref is None:
        pos = _find_msg_index(win, bubble)
        if pos >= 0:
            msg_ref = win.messages[pos]
            bubble._msg_ref = msg_ref
    if msg_ref is not None:
        msg_ref["active_variant"] = idx
        msg_ref["content"] = text
        if hasattr(win, "save_history"):
            win.save_history()
    bubble.set_text(text)
