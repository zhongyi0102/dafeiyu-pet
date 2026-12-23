# -*- coding: utf-8 -*-
"""attachment_chip.py — 输入框上方紧凑附件芯片条（方案 B Phase 2）。

设计要点：
- 剪贴板图片 Ctrl+V 粘贴与文件拖拽到聊天框时，在输入框上方以紧凑可关闭芯片展示；
- 单行高度 <= 36px，不撑高输入框，适配 420–560px 窄窗；
- 图片芯片显示 22×22 微缩略图 + 文件名 + ×；文档芯片显示 📄 + 文件名 + ×；
- 完全复用现有 `self._pending_atts` 与 `self._remove_attachment` / `_send_with_attachments` 流程。
"""
from __future__ import annotations

import os
from typing import Any, Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QWidget,
)

CHIP_BAR_MAX_H = 36
CHIP_ITEM_H = 28
CHIP_MAX_NAME_CHARS = 18


def _short_filename(att: dict[str, Any]) -> str:
    raw = str(att.get("name") or "")
    if not raw:
        path = str(att.get("path") or "")
        raw = os.path.basename(path) if path else ("图片" if att.get("kind") == "image" else "文件")
    if len(raw) <= CHIP_MAX_NAME_CHARS:
        return raw
    base, ext = os.path.splitext(raw)
    keep = max(4, CHIP_MAX_NAME_CHARS - len(ext) - 1)
    return f"{base[:keep]}…{ext}"


class AttachmentChipItem(QFrame):
    """单个紧凑可关闭附件芯片（缩略图/图标 + 文件名 + ×）。"""

    remove_clicked = Signal(int)

    def __init__(self, att: dict[str, Any], index: int, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("CompactAttachChip")
        self.index = index
        self.setFixedHeight(CHIP_ITEM_H)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(5, 2, 4, 2)
        lay.setSpacing(5)

        self.icon_label = QLabel(self)
        self.icon_label.setFixedSize(20, 20)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if att.get("kind") == "image":
            src = str(att.get("thumb") or att.get("path") or "")
            pm = QPixmap(src) if src else QPixmap()
            if not pm.isNull():
                self.icon_label.setPixmap(
                    pm.scaled(20, 20, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                              Qt.TransformationMode.SmoothTransformation)
                )
            else:
                self.icon_label.setText("🖼")
        else:
            self.icon_label.setText("📄")
        lay.addWidget(self.icon_label)

        self.name_label = QLabel(_short_filename(att), self)
        self.name_label.setObjectName("CompactAttachName")
        lay.addWidget(self.name_label)

        self.close_btn = QPushButton("×", self)
        self.close_btn.setObjectName("CompactAttachClose")
        self.close_btn.setFixedSize(16, 16)
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.setToolTip("移除附件")
        self.close_btn.clicked.connect(lambda: self.remove_clicked.emit(self.index))
        lay.addWidget(self.close_btn)

        tip = str(att.get("name") or att.get("path") or "附件")
        self.setToolTip(tip)
        self.setStyleSheet(
            "QFrame#CompactAttachChip{"
            "background:#f2f5fb;border:1px solid #dce3f0;border-radius:10px;}"
            "QLabel#CompactAttachName{color:#3c465c;font-size:11px;background:transparent;}"
            "QPushButton#CompactAttachClose{"
            "background:transparent;border:none;border-radius:8px;"
            "color:#7a8499;font-size:12px;font-weight:bold;padding:0;}"
            "QPushButton#CompactAttachClose:hover{background:#e05353;color:#ffffff;}"
        )


class AttachmentChipBar(QFrame):
    """输入框上方紧凑附件芯片条（不撑高输入框）。"""

    remove_requested = Signal(int)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("AttachmentChipBar")
        self.setMaximumHeight(CHIP_BAR_MAX_H)
        self._items: list[AttachmentChipItem] = []

        self._lay = QHBoxLayout(self)
        self._lay.setContentsMargins(2, 2, 2, 2)
        self._lay.setSpacing(6)
        self.hide()

    def set_attachments(self, atts: Sequence[dict[str, Any]] | None):
        while self._lay.count():
            it = self._lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()
        self._items.clear()
        items = list(atts or ())
        if not items:
            self.hide()
            return
        for idx, att in enumerate(items):
            if not isinstance(att, dict):
                continue
            chip = AttachmentChipItem(att, idx, self)
            chip.remove_clicked.connect(self.remove_requested.emit)
            self._items.append(chip)
            self._lay.addWidget(chip)
        self._lay.addStretch(1)
        self.show()

    def chip_count(self) -> int:
        return len(self._items)

    def chips(self) -> list[AttachmentChipItem]:
        return list(self._items)


def refresh_compact_attach_bar(win) -> bool:
    """若窗口挂载了 AttachmentChipBar，用紧凑芯片模式刷新并返回 True。"""
    bar = getattr(win, "attach_chip_bar", None)
    if bar is None:
        return False
    bar.set_attachments(getattr(win, "_pending_atts", None) or [])
    return True
