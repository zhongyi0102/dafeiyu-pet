# -*- coding: utf-8 -*-
"""unread_badge.py — 桌宠主动搭话未读留痕角标绘制。

气泡收起后，若仍有未读主动搭话，在精灵右上角绘制轻量胶囊徽标，
并将命中矩形记录在 ``window._unread_badge_rect`` 供点击接续聊天使用。
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen

from petcore.consts import BUBBLE_H, MARGIN


def mark_proactive_unread(window, preview: str = "") -> None:
    """记录一条主动搭话未读留痕，更新角标计数与悬停提示。"""
    cur = int(getattr(window, "proactive_unread_count", 0) or 0)
    window.proactive_unread_count = min(99, cur + 1)
    text = " ".join(str(preview or "").split())
    if len(text) > 28:
        text = text[:27] + "…"
    if text:
        window.proactive_unread_preview = text
    tip = getattr(window, "proactive_unread_preview", "")
    if tip:
        window.setToolTip(f"她刚找过你：「{tip}」（点我接着聊）")
    else:
        window.setToolTip("她刚找过你（点我接着聊）")
    window.update()


def clear_proactive_unread(window) -> None:
    """清零主动搭话未读留痕并恢复默认提示。"""
    window.proactive_unread_count = 0
    window.proactive_unread_preview = ""
    window._unread_badge_rect = None
    window.setToolTip("")
    window.update()


def paint_unread_badge(window, painter: QPainter, now: float) -> QRectF | None:
    """在主气泡收起且存在未读主动搭话时绘制右上角留痕胶囊。"""
    bubble_active = bool(
        getattr(window, "bubble_text", "")
        and now < float(getattr(window, "bubble_until", 0.0))
    )
    count = int(getattr(window, "proactive_unread_count", 0) or 0)
    if bubble_active or count <= 0:
        window._unread_badge_rect = None
        return None

    label = f"💬 {min(count, 99)}"
    font = QFont("Microsoft YaHei UI", 9, QFont.Weight.Bold)
    fm = QFontMetrics(font)
    badge_h = max(20.0, float(fm.height()) + 6.0)
    badge_w = max(badge_h + 8.0, float(fm.horizontalAdvance(label)) + 14.0)

    win_w = float(max(1, window.width()))
    cur_w = float(getattr(window, "cur_w", 120) or 120)
    cx = win_w / 2.0
    bx = min(win_w - badge_w - 6.0, cx + cur_w * 0.26)
    bx = max(6.0, bx)
    by = max(6.0, float(BUBBLE_H + MARGIN) - badge_h * 0.35)
    rect = QRectF(bx, by, badge_w, badge_h)
    window._unread_badge_rect = rect

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    radius = badge_h / 2.0
    # 轻微投影增强桌面可读性
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(0, 0, 0, 42))
    painter.drawRoundedRect(rect.translated(0.0, 1.5), radius, radius)

    # 暖珊瑚强调色胶囊 + 白色细描边
    painter.setBrush(QColor(255, 107, 107, 242))
    painter.setPen(QPen(QColor(255, 255, 255, 238), 1.5))
    painter.drawRoundedRect(rect, radius, radius)

    painter.setFont(font)
    painter.setPen(QColor(255, 255, 255, 255))
    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
    painter.restore()
    return rect
