# -*- coding: utf-8 -*-
"""记忆本：自然短句记忆的可编辑手账面板。

每条记忆以自然短句呈现，附来源小标签（聊天 / 日记 / 手动）与
「改一改」（行内输入框 + 确认）和「忘掉」按钮；顶部搜索框实时过滤，
无数据时显示柔色提示卡片。所有样式由 RoomPalette 驱动。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from petcore.room.theme_tokens import RoomPalette, resolve_room_palette

_FIELDS = ("mem_id", "sentence", "updated_at", "source")
_SOURCE_LABELS = (
    ("chat", "聊天"),
    ("diary", "日记"),
    ("journal", "日记"),
    ("manual", "手动"),
    ("user", "手动"),
)


def normalize_memory(entry) -> dict:
    """把 NaturalMemoryEntry / dict 统一成内部 dict。"""
    out: dict = {}
    for f in _FIELDS:
        if isinstance(entry, dict):
            val = entry.get(f, "")
        else:
            val = getattr(entry, f, "")
        out[f] = val
    out["mem_id"] = str(out["mem_id"] or out["sentence"] or "")
    out["sentence"] = str(out["sentence"] or "").strip()
    out["source"] = str(out["source"] or "manual").strip().lower()
    try:
        out["updated_at"] = float(out["updated_at"] or 0.0)
    except (TypeError, ValueError):
        out["updated_at"] = 0.0
    return out


def source_label(source: str) -> str:
    """来源键 → 中文小标签。"""
    key = str(source or "").strip().lower()
    for needle, label in _SOURCE_LABELS:
        if needle in key:
            return label
    return "手动"


class _MemoryRow(QWidget):
    edit_confirmed = Signal(str, str)
    forget_requested = Signal(str)

    def __init__(self, data: dict, palette: RoomPalette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.data = data
        self._palette = palette
        self._editing = False
        self.setObjectName("memoryRow")
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 10)
        root.setSpacing(8)
        top = QHBoxLayout()
        top.setSpacing(8)
        self._sentence = QLabel(data["sentence"], self)
        self._sentence.setWordWrap(True)
        self._sentence.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        top.addWidget(self._sentence, 1)
        self._source = QLabel(source_label(data["source"]), self)
        self._source.setObjectName("memorySource")
        self._source.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top.addWidget(self._source, 0)
        root.addLayout(top)
        self._editor = QLineEdit(self)
        self._editor.hide()
        root.addWidget(self._editor)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        actions.addStretch(1)
        self._edit_btn = QPushButton("改一改", self)
        self._edit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._edit_btn.clicked.connect(self._toggle_edit)
        actions.addWidget(self._edit_btn)
        self._confirm_btn = QPushButton("确认", self)
        self._confirm_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._confirm_btn.clicked.connect(self._confirm_edit)
        self._confirm_btn.hide()
        actions.addWidget(self._confirm_btn)
        self._forget_btn = QPushButton("忘掉", self)
        self._forget_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._forget_btn.clicked.connect(lambda: self.forget_requested.emit(self.data["mem_id"]))
        actions.addWidget(self._forget_btn)
        root.addLayout(actions)
        self.set_palette(palette)

    def set_palette(self, palette: RoomPalette) -> None:
        self._palette = palette
        pal = palette
        self.setStyleSheet(
            f"#memoryRow {{ background: {pal.surface}; border: 1px solid {pal.divider};"
            f" border-radius: 12px; }}"
            f"QLabel {{ color: {pal.text_primary}; font-size: 13px; background: transparent; }}"
            f"#memorySource {{ background: {pal.accent_soft}; color: {pal.accent_text};"
            f" border-radius: 8px; padding: 2px 8px; font-size: 11px; }}"
            f"QLineEdit {{ background: {pal.surface_alt}; color: {pal.text_primary};"
            f" border: 1px solid {pal.overlay_border}; border-radius: 8px; padding: 6px 8px; }}"
            f"QPushButton {{ background: {pal.chip_bg}; color: {pal.text_secondary};"
            f" border: none; border-radius: 11px; padding: 4px 12px; font-size: 12px; }}"
            f"QPushButton:hover {{ background: {pal.accent_soft}; color: {pal.accent_text}; }}"
        )
        self._forget_btn.setStyleSheet(
            f"QPushButton {{ background: {pal.danger_soft}; color: {pal.danger};"
            f" border: none; border-radius: 11px; padding: 4px 12px; font-size: 12px; }}"
            f"QPushButton:hover {{ background: {pal.danger}; color: {pal.text_on_accent}; }}"
        )

    def is_editing(self) -> bool:
        return self._editing

    def _toggle_edit(self) -> None:
        if self._editing:
            self._confirm_edit()
            return
        self._editing = True
        self._editor.setText(self.data["sentence"])
        self._editor.show()
        self._confirm_btn.show()
        self._edit_btn.setText("取消")
        self._editor.setFocus()

    def _confirm_edit(self) -> None:
        if not self._editing:
            return
        self._editing = False
        text = self._editor.text().strip()
        self._editor.hide()
        self._confirm_btn.hide()
        self._edit_btn.setText("改一改")
        if text and text != self.data["sentence"]:
            self.data["sentence"] = text
            self._sentence.setText(text)
            self.edit_confirmed.emit(self.data["mem_id"], text)


class _EmptyMemory(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = resolve_room_palette(False, 12, "")
        self.setMinimumHeight(220)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 24, 24, 24)
        lay.addStretch(1)
        self._card = QLabel("还没有记住什么，\n聊着聊着，我会把小事情悄悄记在这里。", self)
        self._card.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._card.setWordWrap(True)
        lay.addWidget(self._card)
        lay.addStretch(1)
        self.set_palette(self._palette)

    def set_palette(self, palette: RoomPalette) -> None:
        self._palette = palette
        pal = palette
        self.setStyleSheet(
            f"#memoryEmptyCard {{ background: {pal.surface}; color: {pal.text_secondary};"
            f" border: 1px dashed {pal.overlay_border}; border-radius: 14px;"
            f" padding: 28px 18px; font-size: 13px; }}"
        )
        self._card.setObjectName("memoryEmptyCard")
        self._card.setStyleSheet(
            f"#memoryEmptyCard {{ background: {pal.surface}; color: {pal.text_secondary};"
            f" border: 1px dashed {pal.overlay_border}; border-radius: 14px;"
            f" padding: 28px 18px; font-size: 13px; }}"
        )


class MemorySheetWidget(QWidget):
    """记忆本：搜索 + 自然短句列表 + 行内改写 / 遗忘。"""

    memory_edited = Signal(str, str)
    memory_forgotten = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = resolve_room_palette(False, 12, "")
        self._entries: list[dict] = []
        self._rows: list[_MemoryRow] = []
        self._query = ""
        self.setMinimumSize(320, 300)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)
        self._search = QLineEdit(self)
        self._search.setPlaceholderText("搜一搜记住的小事…")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self.set_search_query)
        root.addWidget(self._search)
        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._container = QWidget(self._scroll)
        self._list = QVBoxLayout(self._container)
        self._list.setContentsMargins(2, 2, 6, 10)
        self._list.setSpacing(10)
        self._list.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._scroll.setWidget(self._container)
        root.addWidget(self._scroll, 1)
        self._empty = _EmptyMemory(self)
        root.addWidget(self._empty, 1)
        self._empty.hide()
        self._apply_styles()

    # ---------- 外部接口 ----------
    def palette(self) -> RoomPalette:
        return self._palette

    def set_palette(self, palette: RoomPalette) -> None:
        self._palette = palette
        self._empty.set_palette(palette)
        for row in self._rows:
            row.set_palette(palette)
        self._apply_styles()
        self.update()

    def set_dark_mode(self, dark: bool) -> None:
        self.set_palette(resolve_room_palette(bool(dark), 12, ""))

    def set_memories(self, entries) -> None:
        self._entries = [normalize_memory(e) for e in (entries or [])]
        self._rebuild()

    def entries(self) -> list[dict]:
        return list(self._entries)

    def visible_entries(self) -> list[dict]:
        q = self._query.strip().lower()
        if not q:
            return list(self._entries)
        return [e for e in self._entries if q in e["sentence"].lower()]

    def set_search_query(self, q: str) -> None:
        self._query = str(q or "")
        if self._search.text() != self._query:
            self._search.blockSignals(True)
            self._search.setText(self._query)
            self._search.blockSignals(False)
        self._rebuild()

    def rows(self) -> list[_MemoryRow]:
        return list(self._rows)

    # ---------- 内部 ----------
    def _rebuild(self) -> None:
        for row in self._rows:
            row.setParent(None)
            row.deleteLater()
        self._rows = []
        visible = self.visible_entries()
        for item in visible:
            row = _MemoryRow(item, self._palette, self._container)
            row.edit_confirmed.connect(self._on_row_edit)
            row.forget_requested.connect(self._on_row_forget)
            self._list.addWidget(row)
            self._rows.append(row)
        if visible:
            self._empty.hide()
            self._scroll.show()
        else:
            self._scroll.hide()
            self._empty.show()

    def _on_row_edit(self, mem_id: str, text: str) -> None:
        for item in self._entries:
            if item["mem_id"] == mem_id:
                item["sentence"] = text
                break
        self.memory_edited.emit(mem_id, text)

    def _on_row_forget(self, mem_id: str) -> None:
        self._entries = [e for e in self._entries if e["mem_id"] != mem_id]
        self._rebuild()
        self.memory_forgotten.emit(mem_id)

    def _apply_styles(self) -> None:
        pal = self._palette
        self._container.setStyleSheet("background: transparent;")
        self._scroll.setStyleSheet("QScrollArea { background: transparent; }")
        self.setStyleSheet(
            f"QLineEdit {{ background: {pal.surface_alt}; color: {pal.text_primary};"
            f" border: 1px solid {pal.overlay_border}; border-radius: 15px;"
            f" padding: 7px 14px; font-size: 13px; }}"
        )
