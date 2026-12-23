# -*- coding: utf-8 -*-
"""code_block_widget.py — 围栏代码块紧凑头部 + 一键复制反馈控件（方案 B Phase 1）。

设计要点：
- 解析 assistant 回复中的围栏代码块（```lang ... ```），拆分为普通文本段与代码块段；
- 每个代码块渲染紧凑语言头（26px）+ 「复制代码」按钮，点击后复制纯代码并反馈 `✓ 已复制` 1.5s；
- 严格适配 420–560px 窄窗：代码块使用水平滚动或自动折行，绝不撑破气泡宽度。
"""
from __future__ import annotations

import re
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QFont, QGuiApplication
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

from petcore.consts import CHAT_CODE_FONT, chat_render_html

_FENCE_RE = re.compile(r"```([A-Za-z0-9_+#.-]*)[ \t]*\r?\n(.*?)```", re.DOTALL)
COPY_FEEDBACK_MS = 1500
CODE_BLOCK_MAX_H = 260


def has_fenced_code(text: str) -> bool:
    """快速判断文本中是否包含完整的围栏代码块。"""
    return bool(text and "```" in text and _FENCE_RE.search(text))


def split_markdown_code_blocks(text: str) -> list[dict[str, str]]:
    """将文本按围栏代码块拆分为有序段落列表。

    返回元素格式：
      - {"kind": "text", "content": "..."}
      - {"kind": "code", "lang": "python", "code": "..."}
    """
    src = text or ""
    if not src:
        return []
    out: list[dict[str, str]] = []
    pos = 0
    for m in _FENCE_RE.finditer(src):
        if m.start() > pos:
            chunk = src[pos:m.start()].strip("\r\n")
            if chunk.strip():
                out.append({"kind": "text", "content": chunk})
        lang = (m.group(1) or "").strip() or "text"
        code = m.group(2).rstrip("\r\n")
        out.append({"kind": "code", "lang": lang, "code": code})
        pos = m.end()
    if pos < len(src):
        tail = src[pos:].strip("\r\n")
        if tail.strip():
            out.append({"kind": "text", "content": tail})
    return out


class CodeBlockWidget(QFrame):
    """单个围栏代码块控件：语言头 + 一键复制按钮 + 等宽代码区。"""

    copied = Signal(str)

    def __init__(self, code: str, lang: str = "text", parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("ChatCodeBlock")
        self._code = code or ""
        self._lang = (lang or "text").strip() or "text"
        self._reset_timer = QTimer(self)
        self._reset_timer.setSingleShot(True)
        self._reset_timer.setInterval(COPY_FEEDBACK_MS)
        self._reset_timer.timeout.connect(self._restore_copy_btn)

        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # 紧凑语言头
        header = QFrame(self)
        header.setObjectName("ChatCodeHeader")
        header.setFixedHeight(26)
        hlay = QHBoxLayout(header)
        hlay.setContentsMargins(10, 0, 6, 0)
        hlay.setSpacing(6)

        self.lang_label = QLabel(self._lang, header)
        self.lang_label.setObjectName("ChatCodeLang")
        hlay.addWidget(self.lang_label, 1)

        self.copy_btn = QPushButton("复制代码", header)
        self.copy_btn.setObjectName("ChatCodeCopyBtn")
        self.copy_btn.setFixedHeight(20)
        self.copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_btn.clicked.connect(self.copy_code)
        hlay.addWidget(self.copy_btn, 0)
        lay.addWidget(header)

        # 代码主体（只读，水平按需滚动，绝不撑破窄窗）
        self.editor = QPlainTextEdit(self)
        self.editor.setObjectName("ChatCodeBody")
        self.editor.setReadOnly(True)
        self.editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.editor.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.editor.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.editor.setFrameShape(QFrame.Shape.NoFrame)
        font = QFont(CHAT_CODE_FONT)
        font.setStyleHint(QFont.StyleHint.Monospace)
        font.setPointSize(9)
        self.editor.setFont(font)
        self.editor.setPlainText(self._code)
        self._fit_editor_height()
        lay.addWidget(self.editor)

        self._apply_style()

    def _fit_editor_height(self):
        lines = max(1, self._code.count("\n") + 1)
        fm = self.editor.fontMetrics()
        line_h = max(15, fm.lineSpacing())
        target = min(CODE_BLOCK_MAX_H, lines * line_h + 18)
        self.editor.setFixedHeight(target)

    def _apply_style(self):
        self.setStyleSheet(
            "QFrame#ChatCodeBlock{"
            "background:#1e222a;border:1px solid #2e3440;border-radius:8px;}"
            "QFrame#ChatCodeHeader{"
            "background:#272c36;border-top-left-radius:8px;"
            "border-top-right-radius:8px;border-bottom:1px solid #323846;}"
            "QLabel#ChatCodeLang{"
            "color:#9aa5b8;font-size:11px;font-weight:600;background:transparent;}"
            "QPushButton#ChatCodeCopyBtn{"
            "background:rgba(255,255,255,0.08);color:#d7deea;border:none;"
            "border-radius:4px;padding:0 8px;font-size:11px;}"
            "QPushButton#ChatCodeCopyBtn:hover{"
            "background:rgba(255,255,255,0.16);color:#ffffff;}"
            "QPlainTextEdit#ChatCodeBody{"
            "background:transparent;color:#e6edf7;border:none;padding:6px 8px;}"
        )

    def code_text(self) -> str:
        return self._code

    def lang(self) -> str:
        return self._lang

    def copy_code(self):
        """复制纯代码到剪贴板并显示 1.5s 已复制反馈。"""
        try:
            cb = QGuiApplication.clipboard()
            if cb is not None:
                cb.setText(self._code)
        except Exception:
            pass
        self.copy_btn.setText("✓ 已复制")
        self._reset_timer.start()
        self.copied.emit(self._code)

    def _restore_copy_btn(self):
        self.copy_btn.setText("复制代码")


class CodeRichContainer(QWidget):
    """混合排版容器：普通文本段落 + 独立 CodeBlockWidget。"""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("CodeRichContainer")
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(6)
        self._code_blocks: list[CodeBlockWidget] = []

    def code_blocks(self) -> list[CodeBlockWidget]:
        return list(self._code_blocks)

    def set_content(self, text: str, font: QFont, theme: dict[str, Any], max_width: int):
        while self._lay.count():
            item = self._lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._code_blocks.clear()

        from petcore.chat.format import chat_render_markdown

        segs = split_markdown_code_blocks(text)
        cap = max(180, int(max_width))
        for seg in segs:
            if seg["kind"] == "code":
                blk = CodeBlockWidget(seg["code"], seg["lang"], self)
                blk.setFixedWidth(cap)
                self._code_blocks.append(blk)
                self._lay.addWidget(blk)
            else:
                lab = QLabel(self)
                lab.setObjectName("BubbleText")
                lab.setWordWrap(True)
                lab.setFont(font)
                lab.setTextFormat(Qt.TextFormat.RichText)
                lab.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                html_out, _ = chat_render_markdown(seg["content"], font, theme)
                lab.setText(html_out or chat_render_html(seg["content"]))
                lab.setFixedWidth(cap)
                self._lay.addWidget(lab)


def render_bubble_with_code_blocks(bubble, text: str, theme: dict[str, Any], max_width: int) -> bool:
    """若气泡包含围栏代码块，切换到 CodeRichContainer 渲染并返回 True。"""
    if not has_fenced_code(text):
        container = getattr(bubble, "_code_container", None)
        if container is not None:
            container.hide()
        bubble.label.show()
        return False

    container = getattr(bubble, "_code_container", None)
    if container is None:
        container = CodeRichContainer(bubble)
        bubble._code_container = container
        lay = bubble.layout()
        idx = lay.indexOf(bubble.label)
        if idx >= 0:
            lay.insertWidget(idx + 1, container)
        else:
            lay.addWidget(container)
    cap = max(180, int(max_width))
    container.set_content(text, bubble.label.font(), theme, cap)
    container.setFixedWidth(cap)
    container.show()
    bubble.label.hide()
    bubble.setMaximumWidth(cap + 26)
    return True
