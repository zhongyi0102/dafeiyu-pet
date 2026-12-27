# -*- coding: utf-8 -*-
"""postcard_card.py — 纸艺明信片单卡与空状态绘制（二十四节气邮票 + 翻面回信）。"""
from __future__ import annotations

import math

from PySide6.QtCore import Property, QEasingCurve, QPointF, QPropertyAnimation, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from petcore.memory.solar_terms import resolve_solar_term
from petcore.room.theme_tokens import RoomPalette, kind_label, mood_gradient, resolve_room_palette

_FIELDS = (
    "card_id", "kind", "date_str", "title", "front_caption", "back_text",
    "mood", "weather", "collected", "note", "solar_term",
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
        val = item.get(f, "") if isinstance(item, dict) else getattr(item, f, "")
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
    out["note"] = str(out["note"] or "").strip()
    term = str(out["solar_term"] or "").strip()
    if not term and out["date_str"]:
        term = resolve_solar_term(out["date_str"]).name
    out["solar_term"] = term
    return out


class _PostcardCard(QWidget):
    collect_toggled = Signal(str)
    reply_clicked = Signal(str)

    def __init__(self, data: dict, palette: RoomPalette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.data = data
        self._palette = palette
        self._flip = 0.0
        self._press_pos: QPointF | None = None
        self.setFixedSize(244, 178)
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
        return QRectF(self.width() - 36, 12, 24, 24)

    def reply_rect(self) -> QRectF:
        return QRectF(14, self.height() - 34, 86, 22)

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
            elif self.is_back_showing() and self.reply_rect().contains(pos):
                self.reply_clicked.emit(self.data["card_id"])
            elif self.rect().contains(pos.toPoint()):
                self.toggle_flip(True)
        event.accept()

    def paintEvent(self, event) -> None:
        del event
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
        path.addRoundedRect(card, 13, 13)
        p.save()
        p.setClipPath(path)
        p.fillPath(path, grad)
        # 顶部当日心情细色带
        term = resolve_solar_term(self.data.get("date_str") or None)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_c(term.accent_hex, 185))
        p.drawRect(QRectF(card.left(), card.top(), card.width(), 4.5))
        # 信纸淡横纹
        p.setPen(QPen(_c(pal.paper_line, 62), 1.0))
        for i in range(1, 7):
            y = card.top() + card.height() * i / 7.0
            p.drawLine(QPointF(card.left() + 12, y), QPointF(card.right() - 12, y))
        p.restore()
        p.setPen(QPen(_c(pal.paper_card_edge, 235), 1.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(card, 13, 13)

        self._paint_solar_stamp(p, card, term)
        self._paint_front_meta(p, card, w, term)
        self._paint_star(p)

    def _paint_solar_stamp(self, p: QPainter, card: QRectF, term) -> None:
        """左侧二十四节气邮票方章 + 轻邮戳圆弧。"""
        pal = self._palette
        accent = QColor(term.accent_hex)
        box = QRectF(card.left() + 14, card.top() + 16, 44, 48)
        p.setPen(QPen(_c(term.accent_hex, 175), 1.2, Qt.PenStyle.DashLine))
        p.setBrush(_c(pal.paper_card, 215))
        p.drawRoundedRect(box, 5.0, 5.0)
        term_f = QFont(self.font())
        term_f.setPointSize(9)
        term_f.setBold(True)
        p.setFont(term_f)
        p.setPen(accent)
        label = self.data.get("solar_term") or term.name
        p.drawText(QRectF(box.left(), box.top() + 5, box.width(), 20), Qt.AlignmentFlag.AlignCenter, label)
        date_f = QFont(self.font())
        date_f.setPointSize(7)
        p.setFont(date_f)
        p.setPen(_c(pal.stamp_color, 210))
        p.drawText(QRectF(box.left(), box.top() + 26, box.width(), 16), Qt.AlignmentFlag.AlignCenter, self._stamp_date())

    def _paint_front_meta(self, p: QPainter, card: QRectF, w: float, term) -> None:
        pal = self._palette
        badge_f = QFont(self.font())
        badge_f.setPointSize(8)
        p.setFont(badge_f)
        p.setPen(_c(pal.text_tertiary, 235))
        kind_text = f"{kind_label(self.data.get('kind', 'diary'))} · {term.season_cn}"
        p.drawText(QRectF(card.left() + 66, card.top() + 18, 124, 18),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, kind_text)
        self._paint_weather_badge(p, card, badge_f)

        title_f = QFont(self.font())
        title_f.setPointSize(11)
        title_f.setBold(True)
        p.setFont(title_f)
        p.setPen(QColor(pal.text_primary))
        title = QFontMetrics(title_f).elidedText(self.data.get("title", ""), Qt.TextElideMode.ElideRight, int(w - 40))
        p.drawText(QRectF(card.left() + 16, card.bottom() - 88, card.width() - 32, 24),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, title)

        cap_f = QFont(self.font())
        cap_f.setPointSize(9)
        p.setFont(cap_f)
        p.setPen(QColor(pal.text_secondary))
        cap = QFontMetrics(cap_f).elidedText(self.data.get("front_caption", ""), Qt.TextElideMode.ElideRight, int((w - 40) * 2.0))
        p.drawText(QRectF(card.left() + 16, card.bottom() - 62, card.width() - 32, 38),
                   int(Qt.TextFlag.TextWordWrap) | int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop), cap)

        if self.data.get("note"):
            foot_f = QFont(self.font())
            foot_f.setPointSize(7)
            p.setFont(foot_f)
            p.setPen(_c(pal.accent_text, 220))
            p.drawText(QRectF(card.left() + 16, card.bottom() - 22, card.width() - 32, 16),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, "已回信")

    def _stamp_date(self) -> str:
        digits = "".join(ch for ch in self.data.get("date_str", "") if ch.isdigit())
        if len(digits) >= 8:
            return f"{digits[4:6]}.{digits[6:8]}"
        raw = self.data.get("date_str", "").strip()
        return raw[-5:] if raw else "今日"

    def _paint_weather_badge(self, p: QPainter, card: QRectF, font: QFont) -> None:
        pal = self._palette
        weather = self.data.get("weather", "").strip()
        if not weather:
            return
        p.setFont(font)
        fm = QFontMetrics(font)
        text = fm.elidedText(weather, Qt.TextElideMode.ElideRight, 64)
        bw = fm.horizontalAdvance(text) + 16.0
        rect = QRectF(card.left() + 66, card.top() + 40, bw, 18)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_c(pal.paper_card, 160))
        p.drawRoundedRect(rect, 9, 9)
        p.setPen(_c(pal.text_secondary, 235))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    def _paint_star(self, p: QPainter) -> None:
        pal = self._palette
        rect = self.star_rect()
        collected = bool(self.data.get("collected"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_c(pal.paper_card, 155))
        p.drawEllipse(rect)
        star = _star_path(rect.center().x(), rect.center().y(), 8.0, 3.6)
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
        p.drawRoundedRect(card, 13, 13)
        p.setPen(QPen(_c(pal.paper_line, 125), 1.0))
        for i in range(1, 5):
            y = card.bottom() - 34 - i * 18
            p.drawLine(QPointF(card.left() + 14, y), QPointF(card.right() - 14, y))

        head_f = QFont(self.font())
        head_f.setPointSize(8)
        p.setFont(head_f)
        p.setPen(_c(pal.text_tertiary, 240))
        term_lbl = f" · {self.data.get('solar_term')}" if self.data.get("solar_term") else ""
        head = f"{kind_label(self.data.get('kind', 'diary'))}{term_lbl} · {self.data.get('date_str', '')}"
        p.drawText(QRectF(card.left() + 14, card.top() + 10, card.width() - 28, 18),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, head)

        body_f = QFont(self.font())
        body_f.setPointSize(8)
        p.setFont(body_f)
        note = str(self.data.get("note") or "").strip()
        body_h = card.height() - (92 if note else 66)
        body = QFontMetrics(body_f).elidedText(self.data.get("back_text", ""), Qt.TextElideMode.ElideRight, int((w - 36) * 4.5))
        p.setPen(QColor(pal.text_primary))
        p.drawText(QRectF(card.left() + 14, card.top() + 30, card.width() - 28, body_h),
                   int(Qt.TextFlag.TextWordWrap) | int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop), body)

        if note:
            note_rect = QRectF(card.left() + 14, card.bottom() - 58, card.width() - 28, 20)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_c(pal.accent_soft, 185))
            p.drawRoundedRect(note_rect, 6.0, 6.0)
            p.setPen(QColor(pal.accent_text))
            nt = QFontMetrics(body_f).elidedText("回信：" + note, Qt.TextElideMode.ElideRight, int(note_rect.width() - 12))
            p.drawText(note_rect.adjusted(6, 0, -6, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, nt)

        # 左下「回一句」按钮 + 右下日期落款
        rbtn = self.reply_rect()
        p.setPen(QPen(_c(pal.accent, 140), 1.0))
        p.setBrush(_c(pal.accent_soft, 220))
        p.drawRoundedRect(rbtn, 10.0, 10.0)
        p.setPen(QColor(pal.accent_text))
        p.drawText(rbtn, Qt.AlignmentFlag.AlignCenter, "回一句")

        p.setPen(_c(pal.text_secondary, 225))
        sign = f"— {self.data.get('date_str', '')}"
        p.drawText(QRectF(rbtn.right() + 6, rbtn.top(), card.right() - rbtn.right() - 18, rbtn.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, sign)

    def _paint_shadow(self, p: QPainter, card: QRectF) -> None:
        shadow = QColor(self._palette.paper_shadow)
        shadow.setAlpha(60 if self._palette.dark else 42)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(shadow)
        p.drawRoundedRect(card.translated(0, 4), 13, 13)


class _EmptyPostcards(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = resolve_room_palette(False, 12, "")
        self.setMinimumHeight(240)

    def set_palette(self, palette: RoomPalette) -> None:
        self._palette = palette
        self.update()

    def paintEvent(self, event) -> None:
        del event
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
                   "还没有明信片，点右上角先寄一张今日明信片吧")
        small = QFont(self.font())
        small.setPointSize(8)
        p.setFont(small)
        p.setPen(QColor(pal.text_tertiary))
        p.drawText(QRectF(0, cy + 80, self.width(), 22), Qt.AlignmentFlag.AlignCenter,
                   "日记、梦境、二十四节气与共同日常，会在这里变成纸片")
        p.end()
