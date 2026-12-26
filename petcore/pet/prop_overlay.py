# -*- coding: utf-8 -*-
"""全皮肤通用道具/场景前景层矢量渲染（抗锯齿；无专属帧时由 renderer 调用）。"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF as P, QRectF as R, Qt
from PySide6.QtGui import (
    QColor as C, QFont, QPainterPath as PP, QPen as Pen,
    QPolygonF as Poly, QRadialGradient as RG,
)

from petcore.pet.prop_specs import compute_prop_phase, resolve_prop_kind

NOPEN = Qt.PenStyle.NoPen
NOBR = Qt.BrushStyle.NoBrush
ROUND = Qt.PenCapStyle.RoundCap
CENTER = Qt.AlignmentFlag.AlignCenter


def _a(col, a):
    """带透明度的颜色（支持 QColor 或 (r, g, b) 元组）。"""
    c = C(*col) if isinstance(col, (tuple, list)) else C(col)
    c.setAlpha(max(0, min(255, int(a))))
    return c


def _pen(p, col, wd, cap=False):
    """设置画笔。"""
    q = Pen(col, wd)
    if cap:
        q.setCapStyle(ROUND)
    p.setPen(q)
    return q


def _draw_snowman(p, rect, ph, side, action):
    """雪人 + 6 朵飘雪。"""
    x, y, w, h = rect
    s = max(14.0, min(w, h) * 0.16) * (0.72 + 0.28 * math.sin(ph * math.pi))
    cx = x + w * (0.78 if side > 0 else 0.22)
    p.save()
    p.translate(cx, y + h * 0.97)
    p.rotate(math.sin(ph * math.pi * 4.0) * 5.0)
    _pen(p, C(190, 214, 235, 220), max(1.0, s * 0.05))
    p.setBrush(C(245, 250, 255, 245))
    p.drawEllipse(P(0, -s * 0.55), s * 0.72, s * 0.62)
    p.setBrush(C(252, 254, 255, 250))
    p.drawEllipse(P(0, -s * 1.25), s * 0.52, s * 0.48)
    p.drawEllipse(P(0, -s * 1.85), s * 0.40, s * 0.38)
    p.setPen(NOPEN)
    p.setBrush(C(45, 50, 65, 230))
    for dy in (-s * 1.40, -s * 1.12):
        p.drawEllipse(P(0, dy), s * 0.075, s * 0.075)
    for dx in (-s * 0.15, s * 0.15):
        p.drawEllipse(P(dx, -s * 1.92), s * 0.055, s * 0.06)
    p.setBrush(C(255, 140, 60, 240))
    p.drawPolygon(Poly([P(0, -s * 1.84), P(s * 0.34, -s * 1.78), P(0, -s * 1.72)]))
    p.setBrush(C(225, 55, 70, 240))
    p.drawRoundedRect(R(-s * 0.38, -s * 1.58, s * 0.76, s * 0.16), s * 0.08, s * 0.08)
    p.drawRoundedRect(R(s * 0.16, -s * 1.54, s * 0.16, s * 0.42), s * 0.06, s * 0.06)
    p.restore()
    p.setPen(NOPEN)
    for i in range(6):
        ang = i * math.pi / 3.0 + ph * math.pi * 2.0
        rad = 0.50 + 0.10 * ((i % 3) - 1)
        sx = x + w * 0.5 + math.cos(ang) * w * rad
        sy = y + h * 0.42 + math.sin(ang) * h * 0.36 - ph * 18.0 + i * 3.0
        p.setBrush(_a((255, 255, 255), 120 + 80 * abs(math.sin(ang))))
        d = 2.0 + (i % 3)
        p.drawEllipse(P(sx, sy), d, d)


def _draw_firework(p, rect, ph, side, action):
    """头顶斜上方两朵渐变尾迹星芒烟花。"""
    x, y, w, h = rect
    bursts = (
        (x + w * 0.74, y + h * 0.10, C(255, 120, 150), 0.0),
        (x + w * 0.24, y - h * 0.02, C(120, 200, 255), 0.45),
    )
    base = max(10.0, min(w, h) * 0.19)
    for bx, by, col, off in bursts:
        q = (ph + off) % 1.0
        r = base * (0.35 + 0.65 * q)
        fade = max(0.0, 1.0 - q) * 0.95
        g = RG(P(bx, by), r * 1.5)
        g.setColorAt(0.0, _a(col, 180 * fade))
        g.setColorAt(1.0, _a(col, 0))
        p.setPen(NOPEN)
        p.setBrush(g)
        p.drawEllipse(P(bx, by), r * 1.5, r * 1.5)
        for k in range(8):
            ang = k * math.pi / 4.0 + q * 0.8
            ex = bx + math.cos(ang) * r * 1.25
            ey = by + math.sin(ang) * r * 1.25
            _pen(p, _a(col, 220 * fade), max(1.2, r * 0.09), cap=True)
            p.drawLine(P(bx + math.cos(ang) * r * 0.3, by + math.sin(ang) * r * 0.3),
                       P(ex, ey))
            p.setPen(NOPEN)
            p.setBrush(_a((255, 250, 210), 230 * fade))
            p.drawEllipse(P(ex, ey), max(1.2, r * 0.07), max(1.2, r * 0.07))


def _draw_festival(p, rect, ph, side, action):
    """围绕宠物的金红星光环与漂浮彩点。"""
    x, y, w, h = rect
    cx, cy = x + w * 0.5, y + h * 0.46
    rad = max(w, h) * 0.56
    pulse = 0.75 + 0.25 * math.sin(ph * math.pi * 2.0)
    g = RG(P(cx, cy), rad)
    g.setColorAt(0.0, C(255, 226, 140, 0))
    g.setColorAt(0.55, _a((255, 196, 90), 70 * pulse))
    g.setColorAt(0.82, _a((235, 70, 70), 125 * pulse))
    g.setColorAt(1.0, C(255, 230, 160, 0))
    p.setPen(NOPEN)
    p.setBrush(g)
    p.drawEllipse(P(cx, cy), rad, rad * 0.94)
    _pen(p, C(255, 210, 110, 150), max(1.5, rad * 0.045))
    p.setBrush(NOBR)
    p.drawEllipse(P(cx, cy), rad * 0.78, rad * 0.74)
    pal = (C(255, 120, 120), C(255, 220, 120), C(140, 220, 255),
           C(200, 150, 255), C(140, 240, 170))
    p.setPen(NOPEN)
    d = max(1.8, rad * 0.07)
    for i in range(10):
        ang = i * math.pi * 2.0 / 10.0 + ph * math.pi * 2.0
        rr = rad * (0.58 + 0.16 * ((i % 4) / 3.0))
        px = cx + math.cos(ang) * rr
        py = cy + math.sin(ang) * rr * 0.9 - math.sin(ph * math.pi * 2.0 + i) * 4.0
        p.setBrush(_a(pal[i % len(pal)], 170 + 60 * abs(math.sin(ang))))
        p.drawEllipse(P(px, py), d, d)


def _draw_milktea(p, rect, ph, side, action):
    """Q 版奶茶杯（半透杯身 + 珍珠 + 吸管 + 热气）。"""
    x, y, w, h = rect
    s = max(12.0, min(w, h) * 0.16)
    cx = x + w * (0.84 if side > 0 else 0.16)
    cy = y + h * 0.70 + math.sin(ph * math.pi * 4.0) * 3.0
    p.setBrush(NOBR)
    for i in (-1, 0, 1):
        path = PP()
        bx = cx + i * s * 0.26
        path.moveTo(bx, cy - s * 0.78)
        for j in range(1, 5):
            path.lineTo(bx + math.sin(ph * math.pi * 4.0 + j * 1.2 + i) * s * 0.10,
                        cy - s * 0.78 - j * s * 0.16)
        _pen(p, C(255, 255, 255, 170), max(1.2, s * 0.075), cap=True)
        p.drawPath(path)
    _pen(p, C(150, 110, 80, 190), max(1.0, s * 0.06))
    body = PP()
    body.addRoundedRect(R(cx - s * 0.42, cy - s * 0.55, s * 0.84, s * 1.10), s * 0.20, s * 0.20)
    p.setBrush(C(238, 214, 184, 205))
    p.drawPath(body)
    p.setPen(NOPEN)
    p.setBrush(C(70, 44, 32, 235))
    for ox, oy in ((-0.20, 0.34), (0.0, 0.40), (0.20, 0.33), (-0.10, 0.22), (0.12, 0.22)):
        p.drawEllipse(P(cx + ox * s, cy + oy * s), s * 0.095, s * 0.095)
    _pen(p, C(240, 110, 130, 235), max(2.0, s * 0.11), cap=True)
    p.drawLine(P(cx + s * 0.12, cy - s * 0.30), P(cx + s * 0.36, cy - s * 1.02))


def _draw_snack(p, rect, ph, side, action):
    """草莓顶饰迷你奶油小蛋糕 + 飘香波浪。"""
    x, y, w, h = rect
    s = max(12.0, min(w, h) * 0.16)
    cx = x + w * (0.84 if side > 0 else 0.16)
    cy = y + h * 0.76 + math.sin(ph * math.pi * 4.0) * 2.5
    p.setBrush(NOBR)
    for i in (-1, 1):
        path = PP()
        bx = cx + i * s * 0.30
        path.moveTo(bx, cy - s * 1.15)
        for j in range(1, 4):
            path.lineTo(bx + math.sin(ph * math.pi * 4.0 + j + i) * s * 0.14,
                        cy - s * 1.15 - j * s * 0.14)
        _pen(p, C(255, 180, 120, 165), max(1.2, s * 0.07), cap=True)
        p.drawPath(path)
    _pen(p, C(190, 140, 90, 180), max(1.0, s * 0.055))
    p.setBrush(C(250, 226, 176, 245))
    p.drawRoundedRect(R(cx - s * 0.52, cy - s * 0.20, s * 1.04, s * 0.72), s * 0.14, s * 0.14)
    p.setPen(NOPEN)
    p.setBrush(C(255, 250, 245, 250))
    p.drawRoundedRect(R(cx - s * 0.56, cy - s * 0.42, s * 1.12, s * 0.34), s * 0.17, s * 0.17)
    p.setBrush(C(235, 62, 82, 245))
    b = PP()
    b.moveTo(cx, cy - s * 0.94)
    b.cubicTo(cx + s * 0.30, cy - s * 0.82, cx + s * 0.24, cy - s * 0.40, cx, cy - s * 0.30)
    b.cubicTo(cx - s * 0.24, cy - s * 0.40, cx - s * 0.30, cy - s * 0.82, cx, cy - s * 0.94)
    p.drawPath(b)
    p.setBrush(C(95, 190, 105, 240))
    p.drawEllipse(P(cx, cy - s * 0.96), s * 0.14, s * 0.07)


def _draw_music(p, rect, ph, side, action):
    """头顶两侧漂浮律动音符与声波弧。"""
    x, y, w, h = rect
    base = max(12.0, min(w, h) * 0.13)
    cx = x + w * 0.5
    top = y + h * 0.10
    p.setBrush(NOBR)
    for i in range(3):
        alpha = 170 * (0.45 + 0.55 * abs(math.sin(ph * math.pi * 2.0 - i * 0.7)))
        _pen(p, _a((140, 200, 255), alpha), max(1.4, base * 0.12), cap=True)
        rr = base * (1.05 + i * 0.42) * (0.85 + 0.15 * math.sin(ph * math.pi * 2.0))
        p.drawArc(R(cx - rr, top - rr * 0.25, rr * 2, rr * 2), 35 * 16, 110 * 16)
    font = QFont()
    font.setBold(True)
    for i, ch in enumerate(("♪", "♫")):
        nx = cx + (-1 if i == 0 else 1) * w * 0.42
        ny = top + h * 0.12 + math.sin(ph * math.pi * 4.0 + i * 1.6) * h * 0.07
        size = max(11, int(base * (1.5 + 0.25 * math.sin(ph * math.pi * 4.0 + i))))
        font.setPixelSize(size)
        p.setFont(font)
        p.setPen(C(255, 130, 190, 235) if i == 0 else C(120, 205, 255, 235))
        p.drawText(R(nx - size, ny - size, size * 2, size * 2), CENTER, ch)
    _pen(p, C(160, 220, 255, 150), max(1.5, base * 0.14))
    p.setBrush(NOBR)
    p.drawArc(R(cx - w * 0.30, top + h * 0.12, w * 0.60, h * 0.46), 20 * 16, 140 * 16)


def _draw_handheld(p, rect, ph, side, action):
    """发光 Q 版掌机（方向键 + 彩色按键）。"""
    x, y, w, h = rect
    s = max(14.0, min(w, h) * 0.18)
    cx = x + w * 0.5
    cy = y + h * 0.72 + math.sin(ph * math.pi * 4.0) * 2.0
    g = RG(P(cx, cy), s * 1.6)
    g.setColorAt(0.0, C(150, 225, 255, 120))
    g.setColorAt(1.0, C(150, 225, 255, 0))
    p.setPen(NOPEN)
    p.setBrush(g)
    p.drawEllipse(P(cx, cy), s * 1.6, s * 1.2)
    _pen(p, C(80, 110, 160, 220), max(1.0, s * 0.06))
    p.setBrush(C(60, 74, 110, 240))
    p.drawRoundedRect(R(cx - s * 0.86, cy - s * 0.52, s * 1.72, s * 1.04), s * 0.28, s * 0.28)
    p.setPen(NOPEN)
    p.setBrush(C(140, 235, 255, 235))
    p.drawRoundedRect(R(cx - s * 0.30, cy - s * 0.38, s * 0.82, s * 0.72), s * 0.12, s * 0.12)
    p.setBrush(C(240, 255, 255, 160))
    p.drawEllipse(P(cx + s * 0.11, cy - s * 0.02), s * 0.15, s * 0.20)
    p.setBrush(C(220, 232, 250, 235))
    p.drawRoundedRect(R(cx - s * 0.70, cy - s * 0.36, s * 0.14, s * 0.44), 2, 2)
    p.drawRoundedRect(R(cx - s * 0.85, cy - s * 0.21, s * 0.44, s * 0.14), 2, 2)
    p.setBrush(C(255, 110, 130, 240))
    p.drawEllipse(P(cx + s * 0.52, cy + s * 0.26), s * 0.10, s * 0.10)
    p.setBrush(C(255, 210, 110, 240))
    p.drawEllipse(P(cx + s * 0.32, cy + s * 0.34), s * 0.10, s * 0.10)


def _draw_coding(p, rect, ph, side, action):
    """悬浮发光代码窗格（3 条动态进度光条）。"""
    x, y, w, h = rect
    s = max(14.0, min(w, h) * 0.20)
    sx = x + w * (0.80 if side > 0 else 0.20)
    cy = y + h * 0.56 + math.sin(ph * math.pi * 4.0) * 3.0
    g = RG(P(sx, cy), s * 1.7)
    g.setColorAt(0.0, C(120, 200, 255, 95))
    g.setColorAt(1.0, C(120, 200, 255, 0))
    p.setPen(NOPEN)
    p.setBrush(g)
    p.drawEllipse(P(sx, cy), s * 1.7, s * 1.3)
    _pen(p, C(90, 130, 190, 225), max(1.0, s * 0.055))
    p.setBrush(C(36, 48, 78, 235))
    p.drawRoundedRect(R(sx - s * 0.95, cy - s * 0.68, s * 1.90, s * 1.28), s * 0.18, s * 0.18)
    p.setPen(NOPEN)
    tones = (C(120, 235, 190), C(130, 195, 255), C(255, 180, 120))
    for i in range(3):
        frac = 0.35 + 0.55 * abs(math.sin(ph * math.pi * 2.0 + i * 0.9))
        p.setBrush(tones[i])
        p.drawRoundedRect(R(sx - s * 0.72, cy - s * 0.45 + i * s * 0.34,
                            s * 1.35 * frac, s * 0.17), s * 0.08, s * 0.08)
    p.setBrush(C(255, 110, 120, 235))
    p.drawEllipse(P(sx + s * 0.66, cy - s * 0.50), s * 0.07, s * 0.07)
    p.drawEllipse(P(sx + s * 0.44, cy - s * 0.50), s * 0.07, s * 0.07)


def _draw_sleep(p, rect, ph, side, action):
    """右上方飘起 3 个错落渐隐的 Z。"""
    x, y, w, h = rect
    base = max(12.0, min(w, h) * 0.14)
    cx = x + w * 0.80
    top = y + h * 0.10
    font = QFont()
    font.setBold(True)
    for i in range(3):
        q = (ph + i / 3.0) % 1.0
        alpha = 235 * max(0.0, 1.0 - q) * min(1.0, q * 4.0 + 0.25)
        size = max(10, int(base * (1.0 + q * 1.2)))
        zx = cx + math.sin(q * math.pi * 2.0 + i) * base * 0.35 + q * w * 0.10
        zy = top + h * 0.12 + i * base * 0.30 - q * h * 0.32
        font.setPixelSize(size)
        p.setFont(font)
        p.setPen(_a((170, 205, 255), alpha))
        p.drawText(R(zx - size, zy - size, size * 2, size * 2), CENTER, "Z")


def _draw_blush(p, rect, ph, side, action):
    """脸颊粉红光晕；tsundere 额外画红色小十字。"""
    x, y, w, h = rect
    cx, cy = x + w * 0.5, y + h * 0.5
    pulse = 0.82 + 0.18 * math.sin(ph * math.pi * 2.0)
    rw = max(6.0, w * 0.115) * pulse
    rh = max(4.0, h * 0.055) * pulse
    for sgn in (-1, 1):
        bx, by = cx + sgn * w * 0.235, cy + h * 0.055
        g = RG(P(bx, by), max(rw, rh) * 1.3)
        g.setColorAt(0.0, C(255, 130, 165, 155))
        g.setColorAt(1.0, C(255, 150, 180, 0))
        p.setPen(NOPEN)
        p.setBrush(g)
        p.drawEllipse(P(bx, by), rw, rh)
        p.setBrush(C(255, 170, 190, 90))
        p.drawEllipse(P(bx, by), rw * 0.72, rh * 0.72)
    if str(action).strip() == "tsundere":
        mark = max(8.0, min(w, h) * 0.09)
        mx, my = x + w * 0.78, y + h * 0.22
        _pen(p, C(240, 65, 80, 235), max(1.8, mark * 0.24), cap=True)
        for ang in (0.0, math.pi / 2.0):
            dx, dy = math.cos(ang) * mark, math.sin(ang) * mark
            p.drawLine(P(mx - dx, my - dy), P(mx + dx, my + dy))


_DRAWERS = {
    "snowman": _draw_snowman, "firework": _draw_firework, "festival": _draw_festival,
    "milktea": _draw_milktea, "snack": _draw_snack, "music": _draw_music,
    "handheld": _draw_handheld, "coding": _draw_coding, "sleep": _draw_sleep,
    "blush": _draw_blush,
}


def draw_action_prop_overlay(painter, *, action_name, pet_rect, elapsed, duration,
                             facing=1):
    """按动作名绘制通用道具/场景前景层；有道具返回 True，无道具返回 False。"""
    fn = _DRAWERS.get(resolve_prop_kind(action_name))
    if not fn or painter is None:
        return False
    try:
        rect = tuple(float(v) for v in pet_rect)
    except (TypeError, ValueError):
        return False
    if len(rect) != 4:
        return False
    phase = compute_prop_phase(elapsed, duration)
    side = 1 if int(facing) >= 0 else -1
    try:
        painter.save()
        try:
            fn(painter, rect, phase, side, str(action_name or ""))
        finally:
            painter.restore()
        return True
    except Exception:
        return False
