# -*- coding: utf-8 -*-
"""门廊纸艺明信片手账（纯 Qt 原生绘制）。

接收 PostcardItem 或同字段 dict，顶部筛选胶囊（全部 / 日记 / 梦境 / 日常 / 已收藏），
每张纸艺卡片可点击平滑翻面（正面氛围渐变 + 邮戳 + 天气徽标 + 一句短语，
背面完整手记与日期落款），右上星标收藏。无数据时展示柔色纸卡空状态。
"""
from __future__ import annotations

import math

from PySide6.QtCore import (
    Property,
    QEasingCurve,
    QPointF,
    QPropertyAnimation,
    QRectF,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QGridLayout,
    QHBoxLayout,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from petcore.room.theme_tokens import (
    RoomPalette,
    kind_filter_key,
    kind_label,
    mood_gradient,
    resolve_room_palette,
)

_FIELDS = ("card_id", "kind", "date_str", "title", "front_caption", "back_text",
           "mood", "weather", "collected")
_FILTERS = (
    ("all", "全部"),
    ("diary", "日记"),
    ("dream", "梦境"),
    ("life_arc", "日常"),
    ("collected", "已收藏"),
)


def _c(hex_color: str, alpha: int = 255) -> QColor:
    col = QColor(hex_color)
    col.setAlpha(max(0, min(255, int(alpha))))
    return col


def _star_path(cx: float, cy: float, r_outer: float, r_inner: float) -> QPainterPath:
    path = QPainterPath()
    for i in range(10):
        angle = -math.pi / 2 + i * math.pi / 5
        r = r_outer if i % 2 == 0 else r_inner
        pt = QPointF(cx + math.cos(angle) * r, cy + math.sin(angle) * r)
        if i == 0:
            path.moveTo(pt)
        else:
            path.lineTo(pt)
    path.closeSubpath()
    return path


def normalize_postcard(item) -> dict:
    """把 PostcardItem / dict / 任意鸭子类型统一成内部 dict。"""
    out: dict = {}
    for f in _FIELDS:
        if isinstance(item, dict):
            val = item.get(f, "")
        else:
            val = getattr(item, f, "")
        out[f] = val
    out["card_id"] = str(out["card_id"] or out["title"] or out["date_str"] or "")
    out["kind"] = str(out["kind"] or "diary")
    out["date_str"] = str(out["date_str"] or "")
    out["title"] = str(out["title"] or "未命名手记")
    out["front_caption"] = str(out["front_caption"] or "")
    out["back_text"] = str(out["back_text"] or out["front_caption"] or "")
    out["mood"] = str(out["mood"] or "calm")
    out["weather"] = str(out["weather"] or "")
    out["collected"] = bool(out["collected"])
    return out


class _PostcardCard(QWidget):
    collect_toggled = Signal(str)

    def __init__(self, data: dict, palette: RoomPalette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.data = data
        self._palette = palette
        self._flip = 0.0
        self._press_pos: QPointF | None = None
        self.setFixedSize(232, 164)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._anim = QPropertyAnimation(self, b"flip", self)
        self._anim.setDuration(240)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def _get_flip(self) -> float:
        return self._flip

    def _set_flip(self, value: float) -> None:
        self._flip = max(0.0, min(1.0, float(value)))
        self.update()

    flip = Property(float, _get_flip, _set_flip)

    def set_palette(self, palette: RoomPalette) -> None:
        self._palette = palette
        self.update()

    def toggle_flip(self, animated: bool = True) -> None:
        target = 1.0 if self._flip < 0.5 else 0.0
        self._anim.stop()
        if animated and self.isVisible():
            self._anim.setStartValue(self._flip)
            self._anim.setEndValue(target)
            self._anim.start()
        else:
            self._set_flip(target)

    def is_back_showing(self) -> bool:
        return self._flip >= 0.5

    def star_rect(self) -> QRectF:
        return QRectF(self.width() - 36, 10, 26, 26)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.position()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self._press_pos is None:
            super().mouseReleaseEvent(event)
            return
        pos = event.position()
        moved = (pos - self._press_pos).manhattanLength()
        self._press_pos = None
        if moved <= 6:
            if not self.is_back_showing() and self.star_rect().contains(pos):
                self.data["collected"] = not bool(self.data.get("collected"))
                self.update()
                self.collect_toggled.emit(self.data["card_id"])
            elif self.rect().contains(pos.toPoint()):
                self.toggle_flip(True)
        event.accept()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        p.translate(w / 2, h / 2)
        sx = abs(math.cos(math.pi * self._flip))
        if sx > 0.04:
            p.scale(max(sx, 0.04), 1.0)
            p.translate(-w / 2, -h / 2)
            if self._flip < 0.5:
                self._paint_front(p, w, h)
            else:
                self._paint_back(p, w, h)
        p.end()

    def _paint_front(self, p: QPainter, w: float, h: float) -> None:
        pal = self._palette
        card = QRectF(4, 4, w - 8, h - 8)
        self._paint_shadow(p, card)
        top, bottom = mood_gradient(self.data.get("mood", "calm"), pal.dark)
        grad = QLinearGradient(card.topLeft(), card.bottomRight())
        grad.setColorAt(0.0, QColor(top))
        grad.setColorAt(1.0, QColor(bottom))
        path = QPainterPath()
        path.addRoundedRect(card, 12, 12)
        p.save()
        p.setClipPath(path)
        p.fillPath(path, grad)
        p.setPen(QPen(_c(pal.paper_line, 70), 1.0))
        for i in range(1, 7):
            y = card.top() + card.height() * i / 7.0
            p.drawLine(QPointF(card.left() + 12, y), QPointF(card.right() - 12, y))
        p.restore()
        p.setPen(QPen(_c(pal.paper_card_edge, 230), 1.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(card, 12, 12)
        # 邮戳圆章 + 日期
        stamp = QPointF(card.left() + 34, card.top() + 34)
        p.setPen(QPen(_c(pal.stamp_color, 170), 1.6))
        p.setBrush(_c(pal.stamp_color, 22))
        p.drawEllipse(stamp, 20, 20)
        p.setPen(QPen(_c(pal.stamp_color, 110), 1.0))
        p.drawEllipse(stamp, 15, 15)
        small = QFont(self.font())
        small.setPointSize(7)
        small.setBold(True)
        p.setFont(small)
        p.setPen(_c(pal.stamp_color, 220))
        p.drawText(QRectF(stamp.x() - 19, stamp.y() - 19, 38, 38),
                   Qt.AlignmentFlag.AlignCenter, self._stamp_text())
        # 类型 + 天气徽标
        badge_font = QFont(self.font())
        badge_font.setPointSize(8)
        p.setFont(badge_font)
        p.setPen(_c(pal.text_tertiary, 235))
        kind_text = kind_label(self.data.get("kind", "diary"))
        p.drawText(QRectF(card.left() + 62, card.top() + 16, 100, 20),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, kind_text)
        self._paint_weather_badge(p, card, badge_font)
        self._paint_star(p)
        # 标题与短语
        title_font = QFont(self.font())
        title_font.setPointSize(12)
        title_font.setBold(True)
        p.setFont(title_font)
        p.setPen(QColor(pal.text_primary))
        fm_t = QFontMetrics(title_font)
        title = fm_t.elidedText(self.data.get("title", ""), Qt.TextElideMode.ElideRight, int(w - 44))
        p.drawText(QRectF(card.left() + 18, card.bottom() - 82, card.width() - 36, 24),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, title)
        cap_font = QFont(self.font())
        cap_font.setPointSize(9)
        p.setFont(cap_font)
        p.setPen(QColor(pal.text_secondary))
        fm_c = QFontMetrics(cap_font)
        cap = fm_c.elidedText(self.data.get("front_caption", ""), Qt.TextElideMode.ElideRight,
                               int((w - 44) * 1.9))
        p.drawText(QRectF(card.left() + 18, card.bottom() - 56, card.width() - 36, 40),
                   int(Qt.TextFlag.TextWordWrap) | int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop),
                   cap)

    def _stamp_text(self) -> str:
        digits = "".join(ch for ch in self.data.get("date_str", "") if ch.isdigit())
        if len(digits) >= 8:
            return f"{digits[4:6]}\n{digits[6:8]}"
        raw = self.data.get("date_str", "").strip()
        return raw[-5:] if raw else "·"

    def _paint_weather_badge(self, p: QPainter, card: QRectF, font: QFont) -> None:
        pal = self._palette
        weather = self.data.get("weather", "").strip()
        if not weather:
            return
        p.setFont(font)
        fm = QFontMetrics(font)
        text = fm.elidedText(weather, Qt.TextElideMode.ElideRight, 54)
        bw = fm.horizontalAdvance(text) + 16.0
        rect = QRectF(card.left() + 62, card.top() + 38, bw, 18)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_c(pal.paper_card, 150))
        p.drawRoundedRect(rect, 9, 9)
        p.setPen(_c(pal.text_secondary, 235))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    def _paint_star(self, p: QPainter) -> None:
        pal = self._palette
        rect = self.star_rect()
        collected = bool(self.data.get("collected"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_c(pal.paper_card, 145))
        p.drawEllipse(rect)
        star = _star_path(rect.center().x(), rect.center().y(), 8.5, 3.8)
        if collected:
            p.setPen(QPen(_c(pal.accent_text, 220), 1.2))
            p.setBrush(QColor(pal.accent))
        else:
            p.setPen(QPen(_c(pal.text_tertiary, 220), 1.3))
            p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(star)

    def _paint_back(self, p: QPainter, w: float, h: float) -> None:
        pal = self._palette
        card = QRectF(4, 4, w - 8, h - 8)
        self._paint_shadow(p, card)
        p.setPen(QPen(QColor(pal.paper_card_edge), 1.2))
        p.setBrush(QColor(pal.paper_back))
        p.drawRoundedRect(card, 12, 12)
        p.setPen(QPen(_c(pal.paper_line, 140), 1.0))
        for i in range(1, 5):
            y = card.bottom() - 12 - i * 16
            p.drawLine(QPointF(card.left() + 16, y), QPointF(card.right() - 16, y))
        head_font = QFont(self.font())
        head_font.setPointSize(8)
        p.setFont(head_font)
        p.setPen(_c(pal.text_tertiary, 240))
        head = f"{kind_label(self.data.get('kind', 'diary'))} · {self.data.get('date_str', '')}"
        p.drawText(QRectF(card.left() + 16, card.top() + 10, card.width() - 32, 18),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, head)
        body_font = QFont(self.font())
        body_font.setPointSize(9)
        p.setFont(body_font)
        fm = QFontMetrics(body_font)
        body = fm.elidedText(self.data.get("back_text", ""), Qt.TextElideMode.ElideRight,
                             int((w - 40) * 5.6))
        p.setPen(QColor(pal.text_primary))
        p.drawText(QRectF(card.left() + 16, card.top() + 32, card.width() - 32, card.height() - 66),
                   int(Qt.TextFlag.TextWordWrap) | int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop),
                   body)
        p.setPen(_c(pal.text_secondary, 235))
        sign = f"— {self.data.get('date_str', '')}"
        p.drawText(QRectF(card.left() + 16, card.bottom() - 30, card.width() - 32, 18),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, sign)

    def _paint_shadow(self, p: QPainter, card: QRectF) -> None:
        shadow = QColor(self._palette.paper_shadow)
        shadow.setAlpha(60 if self._palette.dark else 46)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(shadow)
        p.drawRoundedRect(card.translated(0, 4), 12, 12)


class _EmptyPostcards(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = resolve_room_palette(False, 12, "")
        self.setMinimumHeight(240)

    def set_palette(self, palette: RoomPalette) -> None:
        self._palette = palette
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pal = self._palette
        cx, cy = self.width() / 2.0, self.height() / 2.0 - 18.0
        p.save()
        p.translate(cx, cy)
        p.rotate(-6)
        p.setPen(QPen(_c(pal.paper_card_edge, 220), 1.6))
        p.setBrush(_c(pal.paper_card, 235))
        p.drawRoundedRect(QRectF(-62, -40, 124, 80), 10, 10)
        p.setPen(QPen(_c(pal.stamp_color, 170), 1.5))
        p.setBrush(_c(pal.stamp_color, 24))
        p.drawEllipse(QPointF(36, -18), 15, 15)
        p.setPen(QPen(_c(pal.paper_line, 220), 1.5))
        for i in range(3):
            p.drawLine(QPointF(-42, -12 + i * 14), QPointF(10 - i * 12, -12 + i * 14))
        p.restore()
        font = QFont(self.font())
        font.setPointSize(10)
        p.setFont(font)
        p.setPen(QColor(pal.text_secondary))
        p.drawText(QRectF(0, cy + 54, self.width(), 26), Qt.AlignmentFlag.AlignCenter,
                   "还没有明信片，等一段日子慢慢长出来")
        small = QFont(self.font())
        small.setPointSize(8)
        p.setFont(small)
        p.setPen(QColor(pal.text_tertiary))
        p.drawText(QRectF(0, cy + 80, self.width(), 22), Qt.AlignmentFlag.AlignCenter,
                   "日记、梦境与一起走过的日常，会在这里变成纸片")
        p.end()


class PostcardDeckWidget(QWidget):
    """门廊纸艺明信片手账：筛选 + 可翻转卡片网格 + 精致空状态。"""

    collect_toggled = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = resolve_room_palette(False, 12, "")
        self._items: list[dict] = []
        self._cards: list[_PostcardCard] = []
        self._filter = "all"
        self.setMinimumSize(320, 300)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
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

    def _rebuild(self) -> None:
        for card in self._cards:
            card.setParent(None)
            card.deleteLater()
        self._cards = []
        visible = 0
        cols = 2 if self.width() >= 500 else 1
        for idx, item in enumerate(self._items):
            card = _PostcardCard(item, self._palette, self._container)
            card.collect_toggled.connect(self._on_card_collect)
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
        if self._filter == "collected":
            self._rebuild()
        self.collect_toggled.emit(card_id)

    def _apply_styles(self) -> None:
        pal = self._palette
        self._container.setStyleSheet("background: transparent;")
        self._scroll.setStyleSheet("QScrollArea { background: transparent; }")
        self.setStyleSheet(
            f"QPushButton[roomChip='true'] {{ background: {pal.chip_bg}; color: {pal.text_secondary};"
            f" border: none; border-radius: 13px; padding: 5px 14px; font-size: 12px; }}"
            f"QPushButton[roomChip='true']:hover {{ background: {pal.accent_soft};"
            f" color: {pal.accent_text}; }}"
            f"QPushButton[roomChip='true']:checked {{ background: {pal.chip_active_bg};"
            f" color: {pal.chip_active_text}; }}"
        )
