# -*- coding: utf-8 -*-
"""incoming_call_card.py — 手机来电风格的桌面「回拨」浮窗。"""
from __future__ import annotations

import logging
import os

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush, QColor, QFont, QFontMetrics, QGuiApplication,
    QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
)
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

_logger = logging.getLogger("dafeiyu.incoming_call")

_CARD_W, _CARD_H = 320, 112
_AVATAR_D, _AVATAR_X = 44, 16
_TEXT_X = 70
_BTN_W, _BTN_H, _BTN_Y, _BTN_GAP, _BTN_RIGHT = 52, 34, 39, 8, 14
_AA = QPainter.RenderHint.Antialiasing
_NO_PEN = Qt.PenStyle.NoPen
_ELIDE_R = Qt.TextElideMode.ElideRight


def _btn_style(bg: str, hover: str) -> str:
    return (
        f"QPushButton{{background:{bg};color:#f8fafc;border:none;border-radius:{_BTN_H // 2}px;"
        "font-size:12px;font-weight:600;padding:0;}"
        f"QPushButton:hover{{background:{hover};}}"
        "QPushButton:pressed{background:rgba(255,255,255,0.28);}"
    )


class IncomingCallCard(QWidget):
    """手机来电式浮窗：头像 + 标题/副标题 + 接听/稍后，超时自动记为未接。"""

    accepted = Signal()
    declined = Signal()
    missed = Signal()

    def __init__(
        self,
        parent=None,
        *,
        title: str = "大肥鱼",
        subtitle: str = "想跟你聊两句 · 来电中…",
        avatar: QPixmap | None = None,
        timeout_ms: int = 15000,
        ring: bool = True,
    ):
        super().__init__(parent)
        self.setObjectName("IncomingCallCard")
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(_CARD_W, _CARD_H)
        self.title = (title or "").strip() or "大肥鱼"
        self.subtitle = (subtitle or "").strip()
        self.timeout_ms = max(1, int(timeout_ms))
        self._avatar = avatar if (avatar is not None and not avatar.isNull()) else None
        self._bg = QColor(18, 24, 38, 236)
        self._bg_hi = QColor(12, 16, 28, 244)
        self._text = QColor("#f8fafc")
        self._muted = QColor(226, 232, 240, 205)
        self._accent = QColor("#2dd4bf")
        self._resolved = False
        self._ring = bool(ring)
        self.accept_btn = self._make_btn("接听", "IncomingAcceptBtn", "#22c55e", "#16a34a")
        self.decline_btn = self._make_btn("稍后", "IncomingDeclineBtn", "#ef4444", "#dc2626")
        self.accept_btn.clicked.connect(self._on_accept)
        self.decline_btn.clicked.connect(self._on_decline)
        dec_x = _CARD_W - _BTN_RIGHT - _BTN_W
        self.decline_btn.move(dec_x, _BTN_Y)
        self.accept_btn.move(dec_x - _BTN_GAP - _BTN_W, _BTN_Y)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_timeout)

    def _make_btn(self, text: str, name: str, bg: str, hover: str) -> QPushButton:
        btn = QPushButton(text, self)
        btn.setObjectName(name)
        btn.setFixedSize(_BTN_W, _BTN_H)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setStyleSheet(_btn_style(bg, hover))
        return btn

    # ---- 主题与内容 ----
    def apply_theme(self, bg: str = "", text: str = "", muted: str = "", accent: str = "") -> None:
        """按主题切换卡片底色、主/副文字色与强调色。"""
        c_bg, c_text, c_muted, c_accent = QColor(bg), QColor(text), QColor(muted), QColor(accent)
        if bg and c_bg.isValid():
            c_bg.setAlpha(236)
            self._bg, self._bg_hi = c_bg, c_bg.darker(118)
        if text and c_text.isValid():
            self._text = c_text
        if muted and c_muted.isValid():
            self._muted = QColor(c_muted)
            self._muted.setAlpha(205)
        if accent and c_accent.isValid():
            self._accent = c_accent
        self.update()

    def set_content(self, title: str = "", subtitle: str = "") -> None:
        """更新主标题与动态副标题。"""
        if title:
            self.title = title.strip() or self.title
        if subtitle:
            self.subtitle = subtitle.strip()
        self.update()

    def set_avatar(self, pixmap: QPixmap | None) -> None:
        self._avatar = pixmap if (pixmap is not None and not pixmap.isNull()) else None
        self.update()

    # ---- 弹出 / 关闭保护 ----
    def _dock_corner(self) -> None:
        scr = QGuiApplication.primaryScreen()
        if scr is None:
            return
        g = scr.availableGeometry()
        x = max(g.left(), g.right() - self.width() - 19)
        y = max(g.top(), g.bottom() - self.height() - 19)
        self.move(x, y)

    def _play_soft_ring(self) -> None:
        """播放 1 声轻柔提示音；测试模式下绝不触达声卡。"""
        if not self._ring or os.environ.get("DFY_TEST_MODE") == "1":
            return
        try:
            QApplication.beep()
        except Exception as ex:  # pragma: no cover - 无音频后端时降级
            _logger.debug("提示音播放失败: %s", ex)

    def _finish(self, sig) -> None:
        if self._resolved:
            return
        self._resolved = True
        self._timer.stop()
        self.hide()
        sig.emit()

    def _on_accept(self) -> None:
        self._finish(self.accepted)

    def _on_decline(self) -> None:
        self._finish(self.declined)

    def _on_timeout(self) -> None:
        self._finish(self.missed)

    def showEvent(self, e):
        super().showEvent(e)
        self._resolved = False
        self._dock_corner()
        self._timer.start(self.timeout_ms)
        self._play_soft_ring()

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    # ---- 自绘 ----
    def _draw_avatar(self, p: QPainter) -> None:
        r = _AVATAR_D / 2.0
        cx, cy = _AVATAR_X + r, self.height() / 2.0
        rect, clip = QRectF(cx - r, cy - r, _AVATAR_D, _AVATAR_D), QPainterPath()
        clip.addEllipse(rect)
        p.save()
        p.setClipPath(clip)
        if self._avatar:
            d = _AVATAR_D
            sc = self._avatar.scaled(
                d, d, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            p.drawPixmap(rect, sc, QRectF((sc.width() - d) / 2, (sc.height() - d) / 2, d, d))
        else:
            orb = QLinearGradient(cx - r, cy - r, cx + r, cy + r)
            orb.setColorAt(0, self._accent.lighter(125))
            orb.setColorAt(1, self._accent.darker(160))
            p.setPen(_NO_PEN)
            p.setBrush(QBrush(orb))
            p.drawEllipse(rect)
            p.setPen(self._text)
            f = QFont(self.font())
            f.setPixelSize(20)
            p.setFont(f)
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "🐟")
        p.restore()
        ring = QColor(self._accent)
        ring.setAlpha(190)
        p.setPen(QPen(ring, 1.6))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(rect)

    def _draw_texts(self, p: QPainter) -> None:
        max_w = max(40, self.accept_btn.x() - _TEXT_X - 8)
        f_title = QFont(self.font())
        f_title.setPixelSize(14)
        f_title.setBold(True)
        fm_title = QFontMetrics(f_title)
        title = fm_title.elidedText(self.title, _ELIDE_R, max_w)
        f_sub = QFont(self.font())
        f_sub.setPixelSize(10)
        fm_sub = QFontMetrics(f_sub)
        sub = fm_sub.elidedText(self.subtitle, _ELIDE_R, max_w)
        top_y = (self.height() - (fm_title.height() + 4 + fm_sub.height())) / 2.0
        p.setFont(f_title)
        p.setPen(self._text)
        p.drawText(QRectF(_TEXT_X, top_y, max_w, fm_title.height()),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title)
        p.setFont(f_sub)
        p.setPen(self._muted)
        p.drawText(QRectF(_TEXT_X, top_y + fm_title.height() + 4, max_w, fm_sub.height()),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, sub)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(_AA, True)
        rect = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        bg = QLinearGradient(0, 0, 0, self.height())
        bg.setColorAt(0, self._bg)
        bg.setColorAt(1, self._bg_hi)
        bd = QColor(self._accent)
        bd.setAlpha(125)
        p.setBrush(QBrush(bg))
        p.setPen(QPen(bd, 1.25))
        p.drawRoundedRect(rect, 22, 22)
        self._draw_avatar(p)
        self._draw_texts(p)
        p.end()
