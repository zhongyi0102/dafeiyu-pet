# -*- coding: utf-8 -*-
"""门廊纸艺明信片手账（纯 Qt 原生绘制）。

聚合日记 / 梦境 / 故事线 / 今日来信，支持二十四节气邮票翻面、
顶部筛选胶囊、一键「寄一张今日明信片」与背面回信留痕。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtWidgets import (
    QButtonGroup,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from petcore.room.postcard_card import _EmptyPostcards, _PostcardCard, normalize_postcard
from petcore.room.theme_tokens import RoomPalette, kind_filter_key, resolve_room_palette

_FILTERS = (
    ("all", "全部"),
    ("diary", "日记"),
    ("dream", "梦境"),
    ("life_arc", "故事"),
    ("collected", "已珍藏"),
)


class PostcardDeckWidget(QWidget):
    """门廊纸艺明信片手账：筛选 + 二十四节气可翻转卡片网格 + 回信抽屉 + 今日寄卡。"""

    collect_toggled = Signal(str)
    reply_submitted = Signal(str, str)
    send_today_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = resolve_room_palette(False, 12, "")
        self._items: list[dict] = []
        self._cards: list[_PostcardCard] = []
        self._filter = "all"
        self._reply_target_id = ""
        self._last_cols = 0
        self.setObjectName("postcardDeckRoot")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setMinimumSize(320, 300)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(10)

        self._filter_row = QHBoxLayout()
        self._filter_row.setSpacing(6)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._filter_buttons: dict[str, QPushButton] = {}
        for key, label in _FILTERS:
            btn = QPushButton(label, self)
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setProperty("roomChip", True)
            btn.clicked.connect(lambda _=False, k=key: self._set_filter(k))
            self._group.addButton(btn)
            self._filter_row.addWidget(btn)
            self._filter_buttons[key] = btn
        self._filter_buttons["all"].setChecked(True)
        self._filter_row.addStretch(1)

        self._send_today_btn = QPushButton("+ 寄今日明信片", self)
        self._send_today_btn.setObjectName("sendTodayBtn")
        self._send_today_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._send_today_btn.setToolTip("融合今日聊天与节气，寄一张今日专属明信片")
        self._send_today_btn.clicked.connect(self.send_today_requested.emit)
        self._filter_row.addWidget(self._send_today_btn)
        root.addLayout(self._filter_row)

        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._container = QWidget(self._scroll)
        self._grid = QGridLayout(self._container)
        self._grid.setContentsMargins(2, 2, 6, 10)
        self._grid.setHorizontalSpacing(12)
        self._grid.setVerticalSpacing(12)
        self._grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self._scroll.setWidget(self._container)
        root.addWidget(self._scroll, 1)

        self._empty = _EmptyPostcards(self)
        root.addWidget(self._empty, 1)
        self._empty.hide()

        # 底部轻量回信条（点明信片背面「回一句」展开）
        self._reply_bar = QWidget(self)
        self._reply_bar.setObjectName("postcardReplyBar")
        self._reply_bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        rb = QHBoxLayout(self._reply_bar)
        rb.setContentsMargins(12, 8, 12, 8)
        rb.setSpacing(8)
        self._reply_title = QLabel("写一句回信：", self._reply_bar)
        self._reply_title.setObjectName("replyTargetLabel")
        rb.addWidget(self._reply_title)
        self._reply_input = QLineEdit(self._reply_bar)
        self._reply_input.setPlaceholderText("写一句留在这张明信片背面，同时告诉大肥鱼…")
        self._reply_input.returnPressed.connect(self._submit_reply)
        rb.addWidget(self._reply_input, 1)
        self._reply_send_btn = QPushButton("寄出回信", self._reply_bar)
        self._reply_send_btn.setObjectName("replySendBtn")
        self._reply_send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._reply_send_btn.clicked.connect(self._submit_reply)
        rb.addWidget(self._reply_send_btn)
        self._reply_close_btn = QPushButton("取消", self._reply_bar)
        self._reply_close_btn.setObjectName("replyCancelBtn")
        self._reply_close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._reply_close_btn.clicked.connect(self._close_reply_bar)
        rb.addWidget(self._reply_close_btn)
        self._reply_bar.hide()
        root.addWidget(self._reply_bar)

        self._apply_styles()

    def palette(self) -> RoomPalette:
        return self._palette

    def set_palette(self, palette: RoomPalette) -> None:
        self._palette = palette
        self._empty.set_palette(palette)
        for card in self._cards:
            card.set_palette(palette)
        self._apply_styles()
        self.update()

    def set_dark_mode(self, dark: bool) -> None:
        self.set_palette(resolve_room_palette(bool(dark), 12, ""))

    def cards(self) -> list[_PostcardCard]:
        return list(self._cards)

    def visible_cards(self) -> list[_PostcardCard]:
        return [c for c in self._cards if not c.isHidden()]

    def set_postcards(self, items) -> None:
        self._items = [normalize_postcard(it) for it in (items or [])]
        self._rebuild()

    def open_reply_for(self, card_id: str) -> None:
        target = next((it for it in self._items if it["card_id"] == card_id), None)
        if target is None:
            return
        self._reply_target_id = card_id
        self._reply_title.setText(f"回信《{target['title'][:12]}》")
        self._reply_input.setText(target.get("note") or "")
        self._reply_bar.show()
        self._reply_input.setFocus()

    def _close_reply_bar(self) -> None:
        self._reply_target_id = ""
        self._reply_input.clear()
        self._reply_bar.hide()

    def _submit_reply(self) -> None:
        cid = self._reply_target_id
        text = self._reply_input.text().strip()
        if not cid or not text:
            return
        for it in self._items:
            if it["card_id"] == cid:
                it["note"] = text
                break
        for c in self._cards:
            if c.data.get("card_id") == cid:
                c.data["note"] = text
                c.update()
                break
        self._close_reply_bar()
        self.reply_submitted.emit(cid, text)

    def _set_filter(self, key: str) -> None:
        self._filter = key
        btn = self._filter_buttons.get(key)
        if btn is not None and not btn.isChecked():
            btn.setChecked(True)
        self._rebuild()

    def _matches(self, item: dict) -> bool:
        key = self._filter
        if key == "all":
            return True
        if key == "collected":
            return bool(item.get("collected"))
        return kind_filter_key(item.get("kind", "")) == key

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        cols = self._calc_cols()
        if cols != self._last_cols and self._items:
            self._rebuild()

    def _calc_cols(self) -> int:
        w = max(self.width(), self._scroll.viewport().width())
        if w >= 780:
            return 3
        return 2 if w >= 510 else 1

    def _rebuild(self) -> None:
        for card in self._cards:
            card.setParent(None)
            card.deleteLater()
        self._cards = []
        visible = 0
        cols = self._calc_cols()
        self._last_cols = cols
        for item in self._items:
            card = _PostcardCard(item, self._palette, self._container)
            card.collect_toggled.connect(self._on_card_collect)
            card.reply_clicked.connect(self.open_reply_for)
            self._cards.append(card)
            if self._matches(item):
                self._grid.addWidget(card, visible // cols, visible % cols)
                card.show()
                visible += 1
            else:
                card.hide()
        if visible == 0:
            self._scroll.hide()
            self._empty.show()
        else:
            self._empty.hide()
            self._scroll.show()

    def _on_card_collect(self, card_id: str) -> None:
        self.collect_toggled.emit(card_id)
        if self._filter == "collected":
            QTimer.singleShot(0, self._rebuild)

    def _apply_styles(self) -> None:
        pal = self._palette
        page_bg = "#131722" if pal.dark else "#F8FAFC"
        self._container.setStyleSheet("background: transparent;")
        self._scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.setStyleSheet(
            f"#postcardDeckRoot {{ background: {page_bg}; }}"
            f"QPushButton[roomChip='true'] {{ background: {pal.chip_bg}; color: {pal.text_secondary};"
            f" border: none; border-radius: 13px; padding: 5px 13px; font-size: 12px; }}"
            f"QPushButton[roomChip='true']:hover {{ background: {pal.accent_soft}; color: {pal.accent_text}; }}"
            f"QPushButton[roomChip='true']:checked {{ background: {pal.chip_active_bg}; color: {pal.chip_active_text}; }}"
            f"#sendTodayBtn {{ background: {pal.accent_soft}; color: {pal.accent_text};"
            f" border: 1px solid {pal.overlay_border}; border-radius: 13px; padding: 5px 12px; font-size: 12px; font-weight: 600; }}"
            f"#sendTodayBtn:hover {{ background: {pal.accent}; color: {pal.text_on_accent}; }}"
            f"#postcardReplyBar {{ background: {pal.surface}; border: 1px solid {pal.overlay_border}; border-radius: 12px; }}"
            f"#replyTargetLabel {{ color: {pal.text_secondary}; font-size: 12px; font-weight: 600; }}"
            f"#postcardReplyBar QLineEdit {{ background: {pal.surface_alt}; color: {pal.text_primary};"
            f" border: 1px solid {pal.divider}; border-radius: 9px; padding: 5px 10px; font-size: 12px; }}"
            f"#replySendBtn {{ background: {pal.accent}; color: {pal.text_on_accent};"
            f" border: none; border-radius: 10px; padding: 5px 12px; font-size: 12px; font-weight: 600; }}"
            f"#replyCancelBtn {{ background: {pal.chip_bg}; color: {pal.text_secondary};"
            f" border: none; border-radius: 10px; padding: 5px 10px; font-size: 12px; }}"
        )


__all__ = ["PostcardDeckWidget", "_PostcardCard", "normalize_postcard"]
