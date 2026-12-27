# -*- coding: utf-8 -*-
"""stage_artwork.py — 伴侣小屋原生精绘摆件、落地投影、自定义背景槽与伴侣气泡。"""
from __future__ import annotations

import math
import os

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)

_BG_CACHE: dict[tuple[str, float], QPixmap] = {}


def _c(hex_color: str, alpha: int = 255) -> QColor:
    col = QColor(hex_color)
    col.setAlpha(max(0, min(255, int(alpha))))
    return col


def load_custom_room_bg(bg_dir: str, env_key: str) -> QPixmap | None:
    """从自定义目录加载小屋插画背景：优先 room_<env>.*，其次 room_bg.*。"""
    if not bg_dir or not os.path.isdir(bg_dir):
        return None
    stems = (f"room_{env_key}", "room_bg") if env_key else ("room_bg",)
    for stem in stems:
        for ext in (".png", ".webp", ".jpg", ".jpeg"):
            path = os.path.join(bg_dir, stem + ext)
            if not os.path.isfile(path):
                continue
            try:
                mtime = os.path.getmtime(path)
                key = (path, mtime)
                cached = _BG_CACHE.get(key)
                if cached is not None:
                    return cached
                pix = QPixmap(path)
                if not pix.isNull():
                    if len(_BG_CACHE) > 12:
                        _BG_CACHE.clear()
                    _BG_CACHE[key] = pix
                    return pix
            except Exception:
                continue
    return None


def draw_cover_pixmap(
    p: QPainter, pix: QPixmap, w: float, h: float, par_x: float, par_y: float
) -> None:
    """以 cover 裁切 + 轻微 2.5D 视差绘制自定义背景插画。"""
    pad = 16.0
    tw, th = w + pad * 2.0, h + pad * 2.0
    scaled = pix.scaled(
        int(math.ceil(tw)),
        int(math.ceil(th)),
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    dx = (w - scaled.width()) * 0.5 + par_x * 6.0
    dy = (h - scaled.height()) * 0.5 + par_y * 4.0
    p.drawPixmap(QPointF(dx, dy), scaled)


def draw_ceramic_mug(
    p: QPainter, x: float, desk_y: float, pal, phase: float
) -> None:
    """绘制桌面左侧温暖陶瓷热饮杯（杯耳 + 柔高光 + 轻袅热气）。"""
    # 桌面接触投影
    sh = QRadialGradient(QPointF(x, desk_y + 2.0), 26.0)
    sh.setColorAt(0.0, QColor(30, 24, 20, 56 if not pal.dark else 95))
    sh.setColorAt(1.0, QColor(30, 24, 20, 0))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(sh)
    p.drawEllipse(QPointF(x, desk_y + 2.0), 24.0, 5.5)

    # 杯耳
    cup_w, cup_h = 30.0, 26.0
    cup = QRectF(x - cup_w * 0.5, desk_y - cup_h, cup_w, cup_h)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(pal.frame_color), 3.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawArc(QRectF(cup.right() - 6.0, cup.top() + 5.0, 13.0, 15.0), -90 * 16, 180 * 16)

    # 杯身（暖陶釉渐变）
    body = QPainterPath()
    body.addRoundedRect(cup, 7.0, 7.0)
    grad = QLinearGradient(cup.left(), cup.top(), cup.right(), cup.top())
    grad.setColorAt(0.0, QColor(pal.frame_color))
    grad.setColorAt(0.75, _c(pal.surface, 245))
    grad.setColorAt(1.0, _c(pal.desk_edge, 210))
    p.setPen(QPen(_c(pal.desk_edge, 130), 1.1))
    p.setBrush(grad)
    p.drawPath(body)

    # 杯身柔色装饰带 + 左侧微高光
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(_c(pal.accent, 95))
    p.drawRoundedRect(QRectF(cup.left() + 2.0, cup.top() + 12.0, cup_w - 4.0, 4.5), 2.0, 2.0)
    p.setBrush(QColor(255, 255, 255, 85 if not pal.dark else 45))
    p.drawRoundedRect(QRectF(cup.left() + 4.5, cup.top() + 3.5, 4.0, cup_h - 8.0), 2.0, 2.0)

    # 轻袅热气（2 条柔曲线）
    p.setBrush(Qt.BrushStyle.NoBrush)
    for i, ox in enumerate((-5.0, 4.5)):
        drift = math.sin(phase * 0.8 + i * 2.1) * 3.0
        alpha = int(52 + 24 * math.sin(phase * 0.6 + i * 1.4))
        p.setPen(QPen(_c(pal.frame_color, alpha), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        path = QPainterPath(QPointF(x + ox, cup.top() - 4.0))
        path.cubicTo(
            QPointF(x + ox - 3.0 + drift, cup.top() - 12.0),
            QPointF(x + ox + 4.0 - drift, cup.top() - 20.0),
            QPointF(x + ox + drift * 0.6, cup.top() - 28.0),
        )
        p.drawPath(path)


def draw_layered_plant(
    p: QPainter, x: float, desk_y: float, pal, phase: float
) -> None:
    """绘制桌面右侧精修分层叶片小盆栽（带盆沿与落地影）。"""
    sh = QRadialGradient(QPointF(x, desk_y + 2.0), 26.0)
    sh.setColorAt(0.0, QColor(30, 24, 20, 58 if not pal.dark else 96))
    sh.setColorAt(1.0, QColor(30, 24, 20, 0))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(sh)
    p.drawEllipse(QPointF(x, desk_y + 2.0), 23.0, 5.5)

    sway = math.sin(phase * 0.45) * 2.2
    leaf_base = QColor(pal.plant_leaf)
    leaf_light = leaf_base.lighter(118)
    leaf_dark = leaf_base.darker(115)

    # 分层贝塞尔叶片（后暗前亮）
    leaves = (
        (-16.0, -50.0, -14.0, -28.0, leaf_dark),
        (16.0, -48.0, 14.0, -28.0, leaf_dark),
        (-9.0, -64.0, -4.0, -34.0, leaf_base),
        (10.0, -62.0, 6.0, -34.0, leaf_base),
        (0.0, -70.0, 0.0, -38.0, leaf_light),
    )
    for tx, ty, cx, cy, col in leaves:
        p.setBrush(col)
        p.setPen(Qt.PenStyle.NoPen)
        stem = QPointF(x, desk_y - 26.0)
        tip = QPointF(x + tx + sway, desk_y + ty)
        path = QPainterPath(stem)
        path.quadTo(QPointF(x + cx - 8.0, desk_y + cy), tip)
        path.quadTo(QPointF(x + cx + 8.0, desk_y + cy), stem)
        p.drawPath(path)

    # 陶盆体 + 盆沿高光
    pot = QPolygonF([
        QPointF(x - 16.0, desk_y - 25.0),
        QPointF(x + 16.0, desk_y - 25.0),
        QPointF(x + 11.5, desk_y),
        QPointF(x - 11.5, desk_y),
    ])
    p.setBrush(QColor(pal.plant_pot))
    p.drawPolygon(pot)
    p.setBrush(QColor(pal.plant_pot).lighter(112))
    p.drawRoundedRect(QRectF(x - 18.0, desk_y - 30.0, 36.0, 7.0), 3.0, 3.0)


def draw_pet_floor_shadow(
    p: QPainter, pet_rect: QRectF, desk_y: float, dark: bool
) -> None:
    """在大肥鱼脚底绘制柔和椭圆落地投影，消除悬空贴图感。"""
    cx = pet_rect.center().x()
    cy = min(desk_y + 12.0, pet_rect.bottom() - 4.0)
    rx = max(36.0, pet_rect.width() * 0.34)
    ry = max(8.0, rx * 0.22)
    grad = QRadialGradient(QPointF(cx, cy), rx)
    grad.setColorAt(0.0, QColor(28, 32, 48, 72 if not dark else 115))
    grad.setColorAt(0.65, QColor(28, 32, 48, 28 if not dark else 48))
    grad.setColorAt(1.0, QColor(28, 32, 48, 0))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(grad)
    p.drawEllipse(QPointF(cx, cy), rx, ry)


def draw_companion_speech_bubble(
    p: QPainter,
    w: float,
    h: float,
    pet_rect: QRectF,
    text: str,
    pal,
    base_font: QFont,
) -> QRectF:
    """在舞台大肥鱼右上方/侧边绘制精致伴侣对话气泡，返回气泡矩形供点击收起。"""
    clean = str(text or "").strip()
    if not clean:
        return QRectF()
    shown = clean if len(clean) <= 130 else clean[:129] + "…"
    font = QFont(base_font)
    font.setPointSize(10)
    p.setFont(font)
    fm = QFontMetrics(font)

    avail_right = w - pet_rect.right() - 24.0
    max_w = max(160.0, min(260.0, avail_right if avail_right >= 165.0 else w * 0.54))
    flags = int(Qt.TextFlag.TextWordWrap) | int(Qt.AlignmentFlag.AlignLeft)
    bound = fm.boundingRect(0, 0, int(max_w - 28.0), 180, flags, shown)
    bw = max(92.0, min(max_w, bound.width() + 28.0))
    bh = max(38.0, bound.height() + 20.0)

    if avail_right >= bw + 8.0:
        bx = pet_rect.right() + 6.0
        by = max(16.0, min(pet_rect.top() + 14.0, h * 0.72 - bh))
    else:
        bx = max(16.0, min(w - bw - 16.0, pet_rect.center().x() - bw * 0.5))
        by = max(14.0, pet_rect.top() - bh - 12.0)

    rect = QRectF(bx, by, bw, bh)
    # 柔和卡片投影
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(20, 26, 44, 24 if not pal.dark else 64))
    p.drawRoundedRect(rect.translated(0, 3), 14.0, 14.0)

    # 气泡主体
    bg = QColor("#FFFFFF") if not pal.dark else QColor("#252B3B")
    bg.setAlpha(242)
    border = QColor("#DCE4F5") if not pal.dark else QColor("#3A4359")
    fg = QColor("#1E293B") if not pal.dark else QColor("#EEF2FF")
    p.setPen(QPen(border, 1.2))
    p.setBrush(bg)
    p.drawRoundedRect(rect, 14.0, 14.0)

    # 指向大肥鱼的精致小圆点气尾
    if avail_right >= bw + 8.0:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawEllipse(QPointF(rect.left() - 6.0, rect.top() + min(26.0, bh * 0.5)), 4.0, 4.0)
        p.drawEllipse(QPointF(rect.left() - 12.0, rect.top() + min(31.0, bh * 0.62)), 2.4, 2.4)

    p.setPen(fg)
    p.drawText(rect.adjusted(14.0, 10.0, -14.0, -10.0), flags, shown)
    return rect
