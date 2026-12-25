# -*- coding: utf-8 -*-
"""聊天操作 UI 组件（撤回灰条/重新编辑 + 清除上下文按钮与分隔线 UI）。"""
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget


# ---------------- UI 控件 ----------------

class RecalledStrip(QWidget):
    """撤回消息提示条（居中淡灰 + 重新编辑按钮）。"""

    reedit_clicked = Signal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("RecalledStrip")
        self.setFixedHeight(32)
        self._recalled_text = ""
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addStretch(1)

        # 你撤回了一条消息
        self.label = QLabel("你撤回了一条消息", self)
        self.label.setObjectName("RecalledLabel")
        self.label.setStyleSheet("QLabel#RecalledLabel{color:#6b7280;font-size:12px;}")
        lay.addWidget(self.label)

        # 重新编辑按钮
        self.reedit_btn = QPushButton("重新编辑", self)
        self.reedit_btn.setObjectName("RecalledLinkBtn")
        self.reedit_btn.setFixedSize(60, 20)
        self.reedit_btn.setStyleSheet(
            "QPushButton#RecalledLinkBtn{"
            "background:transparent;border:none;border-radius:4px;"
            "color:#3b82f6;font-size:11px;padding:0;}"
            "QPushButton#RecalledLinkBtn:hover{background:#dbeafe;}"
            "QPushButton#RecalledLinkBtn:pressed{background:#bfdbfe;}"
        )
        self.reedit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reedit_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.reedit_btn.clicked.connect(lambda: self.reedit_clicked.emit(self._recalled_text))
        lay.addWidget(self.reedit_btn)

        lay.addStretch(1)

    def set_text(self, text: str):
        self._recalled_text = text


class ContextBreakStrip(QWidget):
    """上下文分隔线（居中分隔线 + 撤销按钮）。"""

    undo_clicked = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("ContextBreakStrip")
        self.setFixedHeight(32)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addStretch(1)

        self.label = QLabel("── 以上内容已清除上下文", self)
        self.label.setObjectName("BreakLabel")
        self.label.setStyleSheet("QLabel#BreakLabel{color:#6b7280;font-size:11px;}")
        lay.addWidget(self.label)

        self.undo_btn = QPushButton("撤销", self)
        self.undo_btn.setObjectName("UndoLinkBtn")
        self.undo_btn.setFixedSize(40, 20)
        self.undo_btn.setStyleSheet(
            "QPushButton#UndoLinkBtn{"
            "background:transparent;border:none;border-radius:4px;"
            "color:#3b82f6;font-size:11px;padding:0;}"
            "QPushButton#UndoLinkBtn:hover{background:#dbeafe;}"
            "QPushButton#UndoLinkBtn:pressed{background:#bfdbfe;}"
        )
        self.undo_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.undo_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.undo_btn.clicked.connect(self.undo_clicked.emit)
        lay.addWidget(self.undo_btn)

        lay.addStretch(1)


# ---------------- 组件构建函数 ----------------

def build_recalled_strip(recalled_text: str, on_reedit) -> QWidget:
    """构建撤回消息提示条。

    Args:
        recalled_text: 原始消息内容
        on_reedit: 重新编辑回调函数，参数为原始文本

    Returns:
        RecalledStrip 实例
    """
    widget = RecalledStrip()
    widget.set_text(recalled_text)
    widget.reedit_clicked.connect(on_reedit)
    return widget


def build_context_break_strip(on_undo) -> QWidget:
    """构建上下文分隔线。

    Args:
        on_undo: 撤销回调函数

    Returns:
        ContextBreakStrip 实例
    """
    widget = ContextBreakStrip()
    widget.undo_clicked.connect(on_undo)
    return widget


def attach_special_message(win, msg_ref) -> bool:
    """按消息类型向消息区追加撤回灰条或上下文分隔线；非特殊消息返回 False。"""
    if not isinstance(msg_ref, dict):
        return False
    kind = msg_ref.get("kind")
    layout = getattr(win, "msg_layout", None)
    if layout is None:
        return False
    if kind == "recalled" or msg_ref.get("recalled") is True:
        text = str(msg_ref.get("recalled_text") or "")
        strip = build_recalled_strip(
            text, lambda txt, w=win: fill_input_for_reedit(w, txt))
        layout.insertWidget(layout.count() - 1, strip)
        return True
    if kind == "context_break":
        strip = build_context_break_strip(
            lambda m=msg_ref, w=win: undo_context_break(w, m))
        layout.insertWidget(layout.count() - 1, strip)
        return True
    return False


# ---------------- 窗口级操作函数 ----------------

def _save_and_rerender(win) -> None:
    """保存历史并重绘当前会话（缺失方法时安全跳过）。"""
    if hasattr(win, "save_history"):
        win.save_history()
    if hasattr(win, "_render_current_session"):
        win._render_current_session()


def recall_bubble(win, bubble) -> bool:
    """撤回指定气泡消息。

    Args:
        win: ChatWindow 实例
        bubble: ChatBubble 实例

    Returns:
        bool: 是否成功撤回
    """
    if getattr(win, "busy", False) or is_voice_busy(win):
        if hasattr(win, "stop_stream"):
            win.stop_stream()

    idx = _find_bubble_index(win, bubble)
    if idx >= 0:
        from petcore.chat.chat_ops import recall_message_at
        result = recall_message_at(win.messages, idx)
        if result["ok"]:
            _save_and_rerender(win)
            return True
    return False


def insert_context_break(win) -> bool:
    """在当前消息末尾插入上下文分隔线。

    Args:
        win: ChatWindow 实例

    Returns:
        bool: 是否成功插入
    """
    if not hasattr(win, "messages"):
        return False

    # 检查末尾是否已有分隔线
    messages = win.messages
    if messages and messages[-1].get("kind") == "context_break":
        return False

    from petcore.chat.chat_ops import make_context_break_msg
    msg = make_context_break_msg()
    messages.append(msg)
    _save_and_rerender(win)
    return True


def undo_context_break(win, msg_ref) -> bool:
    """撤销上下文分隔线。

    Args:
        win: ChatWindow 实例
        msg_ref: context_break 消息对象

    Returns:
        bool: 是否成功撤销
    """
    if not hasattr(win, "messages"):
        return False

    from petcore.chat.chat_ops import remove_context_break_at
    messages = win.messages
    for i, msg in enumerate(messages):
        if msg is msg_ref and msg.get("kind") == "context_break":
            if remove_context_break_at(messages, i):
                _save_and_rerender(win)
                return True
    return False


def fill_input_for_reedit(win, text: str) -> None:
    """将文本填入输入框并聚焦。

    Args:
        win: ChatWindow 实例
        text: 要填入的文本
    """
    if hasattr(win, "input"):
        win.input.setPlainText(text)
        # 将光标移到末尾
        cursor = win.input.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        win.input.setTextCursor(cursor)
        # 聚焦输入框
        win.input.setFocus()


def is_voice_busy(win) -> bool:
    """判断是否存在进行中的语音任务。"""
    from petcore.chat.chat_ops import is_voice_busy
    return is_voice_busy(win)


def _find_bubble_index(win, bubble) -> int:
    """在窗口消息列表中找到气泡对应的索引。"""
    msg_ref = getattr(bubble, "_msg_ref", None)
    messages = getattr(win, "messages", None) or []
    if msg_ref is not None:
        for i, m in enumerate(messages):
            if m is msg_ref:
                return i

    ts = getattr(bubble, "ts", None)
    txt = bubble.plain_text()
    for i in range(len(messages) - 1, -1, -1):
        m = messages[i]
        if m.get("role") == bubble.role and str(m.get("content") or "") == txt:
            if ts is None or m.get("ts") == ts:
                return i
    return -1
