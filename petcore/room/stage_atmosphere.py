# -*- coding: utf-8 -*-
"""stage_atmosphere.py — 伴侣小屋四季底图加载、昼夜光罩、节气粒子、互动热区与置物架绘制。"""
from __future__ import annotations

import math
import os
import time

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
    QRadialGradient,
)

_BG_CACHE_TTL = 2.0
_BG_CACHE_MAX = 16
_SEASON_BG_CACHE: dict[tuple[str, str, str], tuple[QPixmap, float]] = {}

_PROP_LINES: dict[str, dict[str, str]] = {
    "spring": {
        "left": "这壶春茶刚泡好，花瓣差点飘进杯子里啦。",
        "right": "小盆景冒出新花苞了，春天真的住进窗台里了。",
        "window": "你看窗外樱花配着纸鸢，风吹过来软软的。",
    },
    "summer": {
        "left": "冰镇青梅气泡水和冰西瓜都留好啦，快歇一口气。",
        "right": "小电扇嗡嗡吹着风，整间屋子都凉快下来了。",
        "window": "风铃叮当响了一下，今天的积雨云像超大号棉花糖。",
    },
    "autumn": {
        "left": "桌角放着桂花热茶和两颗甜柿子，秋风起要保暖呀。",
        "right": "小暖灯已经先点亮了，金桂的香味把屋子填得满满的。",
        "window": "漫窗都是红枫和银杏，傍晚这抹橘粉霞光真耐看。",
    },
    "winter": {
        "left": "棉花糖热可可和香薰小蜡烛都温着呢，手凉就来烤烤暖。",
        "right": "蜂蜜小台灯照着腊梅，外头越冷屋里越安心。",
        "window": "雪花正一片片落到松枝和红梅上，幸好我们就在暖屋里。",
    },
}


def _c(hex_color: str, alpha: int = 255) -> QColor:
    col = QColor(hex_color)
    col.setAlpha(max(0, min(255, int(alpha))))
    return col


def _evict_oldest_bg() -> None:
    """淘汰最旧的一条缓存项（按 timestamp），不超过 MAX 项。"""
    if len(_SEASON_BG_CACHE) <= _BG_CACHE_MAX:
        return
    oldest_key = min(_SEASON_BG_CACHE, key=lambda k: _SEASON_BG_CACHE[k][1])
    _SEASON_BG_CACHE.pop(oldest_key, None)


def load_seasonal_room_bg(bg_dir: str, season: str, env_key: str) -> QPixmap | None:
    """按四季优先加载手绘房间底图：room_<season>.* → room_<env>.* → room_bg.*。"""
    if not bg_dir or not os.path.isdir(bg_dir):
        return None
    cache_key = (bg_dir, season, env_key)
    now = time.time()
    cached = _SEASON_BG_CACHE.get(cache_key)
    if cached is not None and (now - cached[1]) < _BG_CACHE_TTL:
        return cached[0]
    stems: list[str] = []
    if season:
        stems.append(f"room_{season}")
    if env_key:
        stems.append(f"room_{env_key}")
    stems.append("room_bg")
    for stem in stems:
        for ext in (".png", ".webp", ".jpg", ".jpeg"):
            path = os.path.join(bg_dir, stem + ext)
            if not os.path.isfile(path):
                continue
            try:
                pix = QPixmap(path)
                if not pix.isNull():
                    _evict_oldest_bg()
                    _SEASON_BG_CACHE[cache_key] = (pix, now)
                    return pix
            except Exception:
                continue
    return None


def stage_hotspots(w: float, h: float) -> dict[str, QRectF]:
    """桌面左/右风物摆件与窗景可点击交互热区（匹配四季底图构图）。"""
    return {
        "left": QRectF(w * 0.03, h * 0.68, w * 0.24, h * 0.24),
        "right": QRectF(w * 0.74, h * 0.64, w * 0.23, h * 0.28),
        "window": QRectF(w * 0.24, h * 0.12, w * 0.52, h * 0.36),
    }


def prop_reaction_line(season: str, prop_key: str, term_name: str = "") -> str:
    table = _PROP_LINES.get(season) or _PROP_LINES["spring"]
    base = table.get(prop_key) or "屋里安安静静的，刚好适合陪你待一会儿。"
    return f"【{term_name}】{base}" if term_name and prop_key == "window" else base


def draw_time_atmosphere(
    p: QPainter, w: float, h: float, env_key: str, dark: bool, lofi_lamp: bool
) -> None:
    """在四季底图之上叠加昼/暮/夜/雨实时色温光罩与暖灯局部光晕。"""
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    if env_key == "dusk":
        grad = QLinearGradient(0, 0, w, h)
        grad.setColorAt(0.0, QColor(242, 148, 86, 46 if not dark else 64))
        grad.setColorAt(1.0, QColor(92, 62, 118, 36 if not dark else 68))
        p.fillRect(QRectF(0, 0, w, h), grad)
    elif env_key == "night" or dark:
        alpha = 96 if env_key == "night" else 62
        grad = QLinearGradient(0, 0, 0, h)
        grad.setColorAt(0.0, QColor(18, 28, 56, alpha))
        grad.setColorAt(1.0, QColor(14, 18, 34, int(alpha * 0.85)))
        p.fillRect(QRectF(0, 0, w, h), grad)
    elif env_key == "rain":
        p.fillRect(QRectF(0, 0, w, h), QColor(58, 78, 102, 42))

    if lofi_lamp or env_key == "night" or dark:
        strength = 95 if lofi_lamp else 52
        lamp = QRadialGradient(QPointF(w * 0.84, h * 0.72), max(w, h) * 0.42)
        lamp.setColorAt(0.0, QColor(255, 206, 126, strength))
        lamp.setColorAt(0.5, QColor(255, 184, 96, int(strength * 0.35)))
        lamp.setColorAt(1.0, QColor(255, 184, 96, 0))
        p.fillRect(QRectF(0, 0, w, h), lamp)
    p.restore()


def draw_seasonal_particles(
    p: QPainter,
    w: float,
    h: float,
    season: str,
    phase: float,
    env_key: str,
    lofi_rain: bool,
) -> None:
    """绘制四季柔光粒子（春樱瓣 / 夏流萤 / 秋落叶 / 冬飞雪）与可选窗外雨丝。"""
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    win_l, win_r = w * 0.10, w * 0.90
    win_w = max(40.0, win_r - win_l)

    if season == "spring":
        for i in range(14):
            prog = ((i * 0.137 + phase * (0.045 + (i % 3) * 0.012)) % 1.0)
            x = win_l + ((i * 73) % 100) / 100.0 * win_w + math.sin(phase * 0.9 + i) * 18.0
            y = h * 0.06 + prog * h * 0.68
            p.save()
            p.translate(x, y)
            p.rotate((phase * 28.0 + i * 35.0) % 360.0)
            p.setBrush(QColor(246, 184, 202, 165 if i % 2 == 0 else 125))
            p.drawEllipse(QPointF(0, 0), 4.6, 2.5)
            p.restore()
    elif season == "summer":
        for i in range(13):
            x = win_l + ((i * 83) % 100) / 100.0 * win_w + math.sin(phase * 0.7 + i * 1.3) * 14.0
            y = h * 0.14 + ((i * 47) % 100) / 100.0 * h * 0.50 + math.cos(phase * 0.6 + i) * 10.0
            glow = 0.45 + 0.55 * math.sin(phase * 1.4 + i * 1.9)
            r = 2.2 + 1.5 * glow
            p.setBrush(QColor(255, 245, 175, int(155 * glow)))
            p.drawEllipse(QPointF(x, y), r, r)
    elif season == "autumn":
        cols = (QColor(218, 108, 66, 175), QColor(232, 166, 72, 170), QColor(198, 86, 58, 160))
        for i in range(12):
            prog = ((i * 0.163 + phase * (0.038 + (i % 3) * 0.01)) % 1.0)
            x = win_l + ((i * 67) % 100) / 100.0 * win_w + math.sin(phase * 0.8 + i * 1.7) * 22.0
            y = h * 0.06 + prog * h * 0.68
            p.save()
            p.translate(x, y)
            p.rotate((phase * 22.0 + i * 48.0) % 360.0)
            p.setBrush(cols[i % len(cols)])
            p.drawRoundedRect(QRectF(-4.5, -2.5, 9.0, 5.0), 2.5, 2.5)
            p.restore()
    else:
        for i in range(22):
            prog = ((i * 0.119 + phase * (0.042 + (i % 4) * 0.009)) % 1.0)
            x = win_l + ((i * 59) % 100) / 100.0 * win_w + math.sin(phase * 0.7 + i) * 12.0
            y = h * 0.05 + prog * h * 0.70
            r = 1.8 + (i % 3) * 0.9
            p.setBrush(QColor(255, 255, 255, 190 if i % 2 == 0 else 135))
            p.drawEllipse(QPointF(x, y), r, r)

    if lofi_rain or env_key == "rain":
        p.setPen(QPen(QColor(205, 224, 248, 130), 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for i in range(26):
            rx = w * 0.16 + ((i * 89) % 100) / 100.0 * (w * 0.68)
            ry = h * 0.08 + ((i * 53 + phase * 82.0) % 100) / 100.0 * (h * 0.52)
            p.drawLine(QPointF(rx, ry), QPointF(rx - 3.5, ry + 12.0))
    p.restore()


def draw_solar_term_pill(
    p: QPainter, pal, base_font: QFont, stamp_label: str, accent_hex: str
) -> QRectF:
    """左上角柔和二十四节气微胶囊（如 `冬至 · 瑞雪`）。"""
    if not stamp_label:
        return QRectF()
    font = QFont(base_font)
    font.setPointSize(9)
    font.setBold(True)
    p.setFont(font)
    fm = QFontMetrics(font)
    tw = fm.horizontalAdvance(stamp_label)
    rect = QRectF(14.0, 12.0, tw + 30.0, 26.0)
    p.setPen(QPen(_c(pal.overlay_border, 195), 1.0))
    p.setBrush(_c(pal.overlay_bg, 222))
    p.drawRoundedRect(rect, 13.0, 13.0)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(accent_hex or pal.accent))
    p.drawEllipse(QPointF(rect.left() + 13.0, rect.center().y()), 3.5, 3.5)
    p.setPen(QColor(pal.text_primary))
    p.drawText(rect.adjusted(22, 0, -8, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, stamp_label)
    return rect


def draw_lofi_controls(
    p: QPainter,
    w: float,
    h: float,
    pal,
    base_font: QFont,
    lofi_rain: bool,
    lofi_lamp: bool,
    now_playing: str,
    phase: float,
) -> dict[str, QRectF]:
    """右上角 Lofi 轻控条（雨丝开关 / 暖灯开关 / 听歌黑胶微标），返回可点击矩形表。"""
    del h
    font = QFont(base_font)
    font.setPointSize(8)
    p.setFont(font)
    fm = QFontMetrics(font)
    rects: dict[str, QRectF] = {}
    right_x = w - 14.0
    y = 12.0

    for key, label, active in (("lamp", "暖灯", lofi_lamp), ("rain", "雨声景", lofi_rain)):
        bw = fm.horizontalAdvance(label) + 22.0
        rect = QRectF(right_x - bw, y, bw, 25.0)
        bg = _c(pal.accent, 225) if active else _c(pal.overlay_bg, 215)
        fg = QColor("#FFFFFF") if active else QColor(pal.text_secondary)
        p.setPen(QPen(_c(pal.overlay_border, 190) if not active else bg, 1.0))
        p.setBrush(bg)
        p.drawRoundedRect(rect, 12.5, 12.5)
        p.setPen(fg)
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
        rects[key] = rect
        right_x = rect.left() - 6.0

    song = str(now_playing or "").strip()
    if song:
        short = fm.elidedText(song, Qt.TextElideMode.ElideRight, 130)
        bw = fm.horizontalAdvance(short) + 32.0
        rect = QRectF(right_x - bw, y, bw, 25.0)
        p.setPen(QPen(_c(pal.overlay_border, 190), 1.0))
        p.setBrush(_c(pal.overlay_bg, 222))
        p.drawRoundedRect(rect, 12.5, 12.5)
        # 旋转迷你黑胶圆点
        cx, cy = rect.left() + 13.0, rect.center().y()
        p.save()
        p.translate(cx, cy)
        p.rotate((phase * 48.0) % 360.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#2C3240"))
        p.drawEllipse(QPointF(0, 0), 6.5, 6.5)
        p.setBrush(QColor(pal.accent))
        p.drawEllipse(QPointF(0, 0), 2.3, 2.3)
        p.setPen(QPen(QColor(255, 255, 255, 110), 1.0))
        p.drawArc(QRectF(-4.5, -4.5, 9.0, 9.0), 30 * 16, 75 * 16)
        p.restore()
        p.setPen(QColor(pal.text_primary))
        p.drawText(rect.adjusted(24, 0, -8, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, short)
        rects["vinyl"] = rect
    return rects


def draw_souvenir_drawer(
    p: QPainter,
    w: float,
    h: float,
    pal,
    base_font: QFont,
    arc_summary: str,
    souvenirs: list[str],
    poetic_cue: str,
) -> QRectF:
    """点击左下故事线胶囊展开的「故事进度 + 漂流小物置物架」浮层卡。"""
    dw = min(356.0, max(240.0, w - 32.0))
    items = [str(s).strip() for s in (souvenirs or []) if str(s).strip()][:7]
    rows_h = 34.0 + (26.0 * max(1, (len(items) + 1) // 2))
    dh = min(210.0, 72.0 + rows_h)
    rect = QRectF(16.0, max(46.0, h - 48.0 - dh), dw, dh)
    p.save()
    path = QPainterPath()
    path.addRoundedRect(rect, 14.0, 14.0)
    p.setPen(QPen(_c(pal.overlay_border, 220), 1.1))
    p.setBrush(_c(pal.overlay_bg, 242))
    p.drawPath(path)

    title_f = QFont(base_font)
    title_f.setPointSize(9)
    title_f.setBold(True)
    p.setFont(title_f)
    p.setPen(QColor(pal.text_primary))
    p.drawText(QRectF(rect.left() + 14, rect.top() + 10, dw - 28, 20),
               Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "小屋故事与漂流置物架")

    sub_f = QFont(base_font)
    sub_f.setPointSize(8)
    p.setFont(sub_f)
    p.setPen(QColor(pal.text_secondary))
    body = arc_summary or poetic_cue or "慢慢收集每一段在一起的小事。"
    p.drawText(QRectF(rect.left() + 14, rect.top() + 32, dw - 28, 34),
               int(Qt.TextFlag.TextWordWrap) | int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop),
               body)

    y0 = rect.top() + 72.0
    if not items:
        p.setPen(QColor(pal.text_tertiary))
        p.drawText(QRectF(rect.left() + 14, y0, dw - 28, 24),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   "置物架还空着，等第一段小故事结出纪念小物吧。")
    else:
        col_w = (dw - 36.0) * 0.5
        fm = QFontMetrics(sub_f)
        for idx, name in enumerate(items):
            r, c = divmod(idx, 2)
            chip = QRectF(rect.left() + 14 + c * (col_w + 8), y0 + r * 26.0, col_w, 22.0)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_c(pal.accent_soft, 210))
            p.drawRoundedRect(chip, 10.0, 10.0)
            p.setPen(QColor(pal.accent_text))
            txt = fm.elidedText("✦ " + name, Qt.TextElideMode.ElideRight, int(col_w - 14))
            p.drawText(chip.adjusted(8, 0, -6, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, txt)
    p.restore()
    return rect
