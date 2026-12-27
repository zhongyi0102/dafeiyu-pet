# -*- coding: utf-8 -*-
"""记忆本：自然短句记忆的可编辑手账面板。

包含顶部「大肥鱼眼中的你」温暖扉页小档案、四维分类胶囊
（全部 / 关于你 / 喜好习惯 / 共同约定 / 近期印象）、
搜索框、「+ 记一条新事」内联录入，以及行内编辑/遗忘。
"""
from __future__ import annotations

import datetime

from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtWidgets import (
    QButtonGroup,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from petcore.memory.companion_memory_view import (
    MEMORY_CATEGORIES,
    build_memory_profile,
    classify_memory_category,
)
from petcore.room.theme_tokens import RoomPalette, resolve_room_palette

_FIELDS = ("mem_id", "sentence", "updated_at", "source", "category")
_SOURCE_LABELS = (
    ("chat", "聊天"),
    ("diary", "日记"),
    ("journal", "日记"),
    ("manual", "手动"),
    ("user", "手动"),
)
_CAT_LABELS = dict(MEMORY_CATEGORIES)


def normalize_memory(entry) -> dict:
    """把 NaturalMemoryEntry / dict 统一成内部 dict。"""
    out: dict = {}
    for f in _FIELDS:
        val = entry.get(f, "") if isinstance(entry, dict) else getattr(entry, f, "")
        out[f] = val
    out["mem_id"] = str(out["mem_id"] or out["sentence"] or "")
    out["sentence"] = str(out["sentence"] or "").strip()
    out["source"] = str(out["source"] or "manual").strip().lower()
    try:
        out["updated_at"] = float(out["updated_at"] or 0.0)
    except (TypeError, ValueError):
        out["updated_at"] = 0.0
    cat = str(out["category"] or "").strip().lower()
    if cat not in _CAT_LABELS or cat == "all":
        cat = classify_memory_category(out["sentence"])
    out["category"] = cat
    return out


def source_label(source: str) -> str:
    """来源键 → 中文小标签。"""
    key = str(source or "").strip().lower()
    for needle, label in _SOURCE_LABELS:
        if needle in key:
            return label
    return "手动"


def _fmt_date(ts: float) -> str:
    if not ts or ts <= 0:
        return ""
    try:
        return datetime.date.fromtimestamp(float(ts)).strftime("%m.%d")
    except (OSError, OverflowError, ValueError):
        return ""


class _MemoryRow(QWidget):
    edit_confirmed = Signal(str, str)
    forget_requested = Signal(str)

    def __init__(self, data: dict, palette: RoomPalette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.data = data
        self._palette = palette
        self._editing = False
        self.setObjectName("memoryRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 10)
        root.setSpacing(7)

        top = QHBoxLayout()
        top.setSpacing(6)
        self._sentence = QLabel(data["sentence"], self)
        self._sentence.setWordWrap(True)
        self._sentence.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        top.addWidget(self._sentence, 1)

        cat_txt = _CAT_LABELS.get(data.get("category", "recent"), "近期印象")
        self._cat_tag = QLabel(cat_txt, self)
        self._cat_tag.setObjectName("memoryCat")
        self._cat_tag.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top.addWidget(self._cat_tag, 0)

        self._source = QLabel(source_label(data["source"]), self)
        self._source.setObjectName("memorySource")
        self._source.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top.addWidget(self._source, 0)
        root.addLayout(top)

        self._editor = QLineEdit(self)
        self._editor.returnPressed.connect(self._confirm_edit)
        self._editor.hide()
        root.addWidget(self._editor)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        date_str = _fmt_date(data.get("updated_at", 0.0))
        self._date_lbl = QLabel(date_str, self)
        self._date_lbl.setObjectName("memoryDate")
        actions.addWidget(self._date_lbl)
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
            f"#memoryRow {{ background: {pal.surface}; border: 1px solid {pal.divider}; border-radius: 12px; }}"
            f"QLabel {{ color: {pal.text_primary}; font-size: 13px; background: transparent; }}"
            f"#memoryCat {{ background: {pal.chip_bg}; color: {pal.text_secondary};"
            f" border-radius: 8px; padding: 2px 7px; font-size: 11px; }}"
            f"#memorySource {{ background: {pal.accent_soft}; color: {pal.accent_text};"
            f" border-radius: 8px; padding: 2px 7px; font-size: 11px; }}"
            f"#memoryDate {{ color: {pal.text_tertiary}; font-size: 11px; }}"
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
            self.data["category"] = classify_memory_category(text)
            self._sentence.setText(text)
            self._cat_tag.setText(_CAT_LABELS.get(self.data["category"], "近期印象"))
            self.edit_confirmed.emit(self.data["mem_id"], text)


class _EmptyMemory(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = resolve_room_palette(False, 12, "")
        self.setMinimumHeight(180)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 18, 24, 18)
        lay.addStretch(1)
        self._card = QLabel("还没有记住什么，\n点上方「+ 记一条」，或聊着聊着我会悄悄写在这里。", self)
        self._card.setObjectName("memoryEmptyCard")
        self._card.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._card.setWordWrap(True)
        lay.addWidget(self._card)
        lay.addStretch(1)
        self.set_palette(self._palette)

    def set_palette(self, palette: RoomPalette) -> None:
        self._palette = palette
        pal = palette
        self._card.setStyleSheet(
            f"#memoryEmptyCard {{ background: {pal.surface}; color: {pal.text_secondary};"
            f" border: 1px dashed {pal.overlay_border}; border-radius: 14px;"
            f" padding: 24px 18px; font-size: 13px; }}"
        )


class MemorySheetWidget(QWidget):
    """记忆本：扉页档案 + 分类胶囊 + 搜索 + 新增 + 自然短句编辑/遗忘。"""

    memory_edited = Signal(str, str)
    memory_forgotten = Signal(str)
    memory_added = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = resolve_room_palette(False, 12, "")
        self._entries: list[dict] = []
        self._rows: list[_MemoryRow] = []
        self._query = ""
        self._category = "all"
        self._companion_days = 0
        self.setObjectName("memorySheetRoot")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setMinimumSize(320, 300)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(9)
        self._build_profile_card(root)
        self._build_controls(root)

        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._container = QWidget(self._scroll)
        self._list = QVBoxLayout(self._container)
        self._list.setContentsMargins(2, 2, 6, 10)
        self._list.setSpacing(8)
        self._list.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._scroll.setWidget(self._container)
        root.addWidget(self._scroll, 1)

        self._empty = _EmptyMemory(self)
        root.addWidget(self._empty, 1)
        self._empty.hide()

        self._refresh_profile()
        self._apply_styles()

    def _build_profile_card(self, root: QVBoxLayout) -> None:
        self._profile_card = QWidget(self)
        self._profile_card.setObjectName("memoryProfileCard")
        self._profile_card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        p_lay = QVBoxLayout(self._profile_card)
        p_lay.setContentsMargins(14, 10, 14, 10)
        p_lay.setSpacing(4)
        p_top = QHBoxLayout()
        self._profile_title = QLabel("大肥鱼眼中的你", self._profile_card)
        self._profile_title.setObjectName("profileTitle")
        p_top.addWidget(self._profile_title)
        p_top.addStretch(1)
        self._profile_tags = QLabel("", self._profile_card)
        self._profile_tags.setObjectName("profileTags")
        p_top.addWidget(self._profile_tags)
        p_lay.addLayout(p_top)
        self._profile_summary = QLabel("", self._profile_card)
        self._profile_summary.setObjectName("profileSummary")
        self._profile_summary.setWordWrap(True)
        p_lay.addWidget(self._profile_summary)
        root.addWidget(self._profile_card)

    def _build_controls(self, root: QVBoxLayout) -> None:
        cat_row = QHBoxLayout()
        cat_row.setSpacing(6)
        self._cat_group = QButtonGroup(self)
        self._cat_group.setExclusive(True)
        self._cat_buttons: dict[str, QPushButton] = {}
        for key, label in MEMORY_CATEGORIES:
            btn = QPushButton(label, self)
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setProperty("memChip", True)
            btn.clicked.connect(lambda _=False, k=key: self.set_category_filter(k))
            self._cat_group.addButton(btn)
            cat_row.addWidget(btn)
            self._cat_buttons[key] = btn
        self._cat_buttons["all"].setChecked(True)
        cat_row.addStretch(1)
        root.addLayout(cat_row)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self._search = QLineEdit(self)
        self._search.setPlaceholderText("搜一搜记住的小事…")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self.set_search_query)
        bar.addWidget(self._search, 1)
        self._add_toggle_btn = QPushButton("+ 记一条", self)
        self._add_toggle_btn.setObjectName("memAddToggle")
        self._add_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._add_toggle_btn.clicked.connect(self._toggle_add_bar)
        bar.addWidget(self._add_toggle_btn)
        root.addLayout(bar)

        self._add_bar = QWidget(self)
        self._add_bar.setObjectName("memAddBar")
        self._add_bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        ab = QHBoxLayout(self._add_bar)
        ab.setContentsMargins(10, 7, 10, 7)
        ab.setSpacing(8)
        self._add_input = QLineEdit(self._add_bar)
        self._add_input.setPlaceholderText("例如：我不吃香菜 / 周五想一起看电影")
        self._add_input.returnPressed.connect(self._submit_add)
        ab.addWidget(self._add_input, 1)
        self._add_save_btn = QPushButton("记住", self._add_bar)
        self._add_save_btn.setObjectName("memAddSave")
        self._add_save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._add_save_btn.clicked.connect(self._submit_add)
        ab.addWidget(self._add_save_btn)
        self._add_bar.hide()
        root.addWidget(self._add_bar)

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

    def set_companion_days(self, days: int) -> None:
        self._companion_days = max(0, int(days or 0))
        self._refresh_profile()

    def set_memories(self, entries) -> None:
        self._entries = [normalize_memory(e) for e in (entries or [])]
        self._refresh_profile()
        self._rebuild()

    def entries(self) -> list[dict]:
        return list(self._entries)

    def set_category_filter(self, category: str) -> None:
        key = str(category or "all").strip().lower()
        if key not in self._cat_buttons:
            key = "all"
        self._category = key
        btn = self._cat_buttons[key]
        if not btn.isChecked():
            btn.setChecked(True)
        self._rebuild()

    def category_filter(self) -> str:
        return self._category

    def visible_entries(self) -> list[dict]:
        q = self._query.strip().lower()
        out = []
        for e in self._entries:
            if self._category != "all" and e.get("category") != self._category:
                continue
            if q and q not in e["sentence"].lower():
                continue
            out.append(e)
        return out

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
    def _toggle_add_bar(self) -> None:
        vis = not self._add_bar.isVisible()
        self._add_bar.setVisible(vis)
        if vis:
            self._add_input.setFocus()

    def _submit_add(self) -> None:
        text = self._add_input.text().strip()
        if not text:
            return
        self._add_input.clear()
        self._add_bar.hide()
        self.memory_added.emit(text)

    def _refresh_profile(self) -> None:
        prof = build_memory_profile(self._entries, companion_days=self._companion_days)
        self._profile_summary.setText(prof["summary_line"])
        kws = prof.get("keywords") or []
        self._profile_tags.setText(" · ".join(f"#{k}" for k in kws) if kws else "")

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
        new_category = ""
        for item in self._entries:
            if item["mem_id"] == mem_id:
                item["sentence"] = text
                item["category"] = classify_memory_category(text)
                new_category = item["category"]
                break
        self._refresh_profile()
        self.memory_edited.emit(mem_id, text)
        if self._category != "all" and new_category and new_category != self._category:
            QTimer.singleShot(0, self._rebuild)

    def _on_row_forget(self, mem_id: str) -> None:
        self._entries = [e for e in self._entries if e["mem_id"] != mem_id]
        self._refresh_profile()
        self._rebuild()
        self.memory_forgotten.emit(mem_id)

    def _apply_styles(self) -> None:
        pal = self._palette
        page_bg = "#131722" if pal.dark else "#F8FAFC"
        self._container.setStyleSheet("background: transparent;")
        self._scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.setStyleSheet(
            f"#memorySheetRoot {{ background: {page_bg}; }}"
            f"#memoryProfileCard {{ background: {pal.surface}; border: 1px solid {pal.overlay_border}; border-radius: 13px; }}"
            f"#profileTitle {{ color: {pal.text_primary}; font-size: 13px; font-weight: 700; background: transparent; }}"
            f"#profileTags {{ color: {pal.accent_text}; font-size: 11px; background: transparent; }}"
            f"#profileSummary {{ color: {pal.text_secondary}; font-size: 12px; background: transparent; }}"
            f"QPushButton[memChip='true'] {{ background: {pal.chip_bg}; color: {pal.text_secondary};"
            f" border: none; border-radius: 12px; padding: 4px 11px; font-size: 12px; }}"
            f"QPushButton[memChip='true']:hover {{ background: {pal.accent_soft}; color: {pal.accent_text}; }}"
            f"QPushButton[memChip='true']:checked {{ background: {pal.chip_active_bg}; color: {pal.chip_active_text}; }}"
            f"QLineEdit {{ background: {pal.surface_alt}; color: {pal.text_primary};"
            f" border: 1px solid {pal.overlay_border}; border-radius: 14px; padding: 6px 13px; font-size: 12.5px; }}"
            f"#memAddToggle {{ background: {pal.accent_soft}; color: {pal.accent_text};"
            f" border: 1px solid {pal.overlay_border}; border-radius: 14px; padding: 6px 13px; font-size: 12px; font-weight: 600; }}"
            f"#memAddToggle:hover {{ background: {pal.accent}; color: {pal.text_on_accent}; }}"
            f"#memAddBar {{ background: {pal.surface}; border: 1px solid {pal.overlay_border}; border-radius: 12px; }}"
            f"#memAddSave {{ background: {pal.accent}; color: {pal.text_on_accent};"
            f" border: none; border-radius: 10px; padding: 5px 13px; font-size: 12px; font-weight: 600; }}"
        )
