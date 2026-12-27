# -*- coding: utf-8 -*-
"""2.5D 视差伴侣小屋舞台（纯 QPainter 原生绘制，零 WebEngine）。

分层绘制：窗外天色（昼 / 昏 / 夜 / 雨）→ 窗框与光束 → 室内桌台微景 →
中心大肥鱼（可注入帧图，否则矢量剪影）→ 声波柔光环 → 语音字幕条 →
故事线胶囊与语音通话按钮。省电动效：仅位移 / 缩放 / 透明度 / 渐变。
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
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
from PySide6.QtWidgets import QWidget

from petcore.memory.solar_terms import normalize_season_mode, solar_term_for_season
from petcore.room.stage_artwork import (
    draw_ceramic_mug,
    draw_companion_speech_bubble,
    draw_cover_pixmap,
    draw_layered_plant,
    draw_pet_floor_shadow,
)
from petcore.room.stage_atmosphere import (
    draw_lofi_controls,
    draw_seasonal_particles,
    draw_solar_term_pill,
    draw_souvenir_drawer,
    draw_time_atmosphere,
    load_seasonal_room_bg,
    prop_reaction_line,
    stage_hotspots,
)
from petcore.room.theme_tokens import RoomPalette, resolve_room_palette


def _c(hex_color: str, alpha: int = 255) -> QColor:
    col = QColor(hex_color)
    col.setAlpha(max(0, min(255, int(alpha))))
    return col


def _clamp01(v: float) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if f < 0.0 else 1.0 if f > 1.0 else f


class CompanionRoomStage(QWidget):
    """伴侣小屋舞台：视差背景 + 角色呼吸律动 + 本地摸鱼互动。"""

    pet_patted = Signal()
    call_toggle_requested = Signal()
    prop_interacted = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(320, 360)
        self.setMouseTracking(True)
        self._hour = 12
        self._weather = ""
        self._dark = False
        self._season_mode = "auto"
        self._solar_term = solar_term_for_season("auto")
        self._palette: RoomPalette = resolve_room_palette(False, 12, "")
        self._pixmap: QPixmap | None = None
        self._subtitle = ""
        self._arc_summary = ""
        self._souvenirs: list[str] = []
        self._shelf_open = False
        self._arc_rect = QRectF()
        self._lofi_rain = False
        self._lofi_lamp = False
        self._now_playing = ""
        self._lofi_rects: dict[str, QRectF] = {}
        self._show_call_btn = True
        self._bg_dir = ""
        self._bubble_rect = QRectF()
        self._call_state = "idle"
        self._call_label = "语音通话"
        self._mic = 0.0
        self._play = 0.0
        self._mic_target = 0.0
        self._play_target = 0.0
        self._par_x = 0.0
        self._par_y = 0.0
        self._par_tx = 0.0
        self._par_ty = 0.0
        self._phase = 0.0
        self._bounce = 0.0
        self._ripples: list[list[float]] = []
        self._stars = [(0.08 + 0.11 * ((i * 37) % 8), 0.10 + 0.09 * ((i * 53) % 5), 1.0 + 0.7 * (i % 3))
                       for i in range(13)]
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)

    # ---------- 外部接口 ----------
    def palette(self) -> RoomPalette:
        return self._palette

    def set_dark_mode(self, dark: bool) -> None:
        self._dark = bool(dark)
        self._palette = resolve_room_palette(self._dark, self._hour, self._weather)
        self.update()

    def set_room_context(self, hour: int, weather: str) -> None:
        self._hour = int(hour) % 24
        self._weather = str(weather or "")
        self._palette = resolve_room_palette(self._dark, self._hour, self._weather)
        self.update()

    def set_pet_pixmap(self, pix: QPixmap | None) -> None:
        if isinstance(pix, QPixmap) and not pix.isNull():
            self._pixmap = pix
        else:
            self._pixmap = None
        self.update()

    def set_voice_levels(self, mic_level: float, play_level: float) -> None:
        self._mic_target = _clamp01(mic_level)
        self._play_target = _clamp01(play_level)
        self._mic = self._mic * 0.30 + self._mic_target * 0.70
        self._play = self._play * 0.30 + self._play_target * 0.70
        self.update()

    def voice_levels(self) -> tuple[float, float]:
        return (self._mic, self._play)

    def set_assistant_subtitle(self, text: str) -> None:
        self._subtitle = str(text or "").strip()
        self.update()

    def set_arc_summary(self, text: str) -> None:
        self._arc_summary = str(text or "").strip()
        self.update()

    def set_voice_call_state(self, state: str, label: str) -> None:
        self._call_state = str(state or "idle").strip().lower()
        self._call_label = str(label or "").strip() or "语音通话"
        self.update()

    def set_show_call_button(self, show: bool) -> None:
        self._show_call_btn = bool(show)
        self.update()

    def set_background_dir(self, bg_dir: str) -> None:
        self._bg_dir = str(bg_dir or "").strip()
        self.update()

    def set_season_mode(self, mode: str) -> None:
        self._season_mode = normalize_season_mode(mode)
        self._solar_term = solar_term_for_season(self._season_mode)
        self.update()

    def season_mode(self) -> str:
        return self._season_mode

    def active_season(self) -> str:
        return self._solar_term.season

    def solar_term_info(self):
        return self._solar_term

    def set_souvenirs(self, items: list[str]) -> None:
        self._souvenirs = [str(x).strip() for x in (items or []) if str(x).strip()][:7]
        self.update()

    def set_now_playing(self, title: str) -> None:
        self._now_playing = str(title or "").strip()
        self.update()

    def is_shelf_open(self) -> bool:
        return self._shelf_open

    def lofi_state(self) -> tuple[bool, bool]:
        return (self._lofi_rain, self._lofi_lamp)

    def call_state(self) -> tuple[str, str]:
        return (self._call_state, self._call_label)

    # ---------- 几何 ----------
    def pet_rect(self) -> QRectF:
        w, h = float(self.width()), float(self.height())
        size = min(w * 0.42, h * 0.42)
        cx = w * 0.5 + self._par_x * 14.0
        cy = h * 0.66 + self._par_y * 8.0 - self._bounce * 12.0
        return QRectF(cx - size * 0.5, cy - size * 0.5, size, size)

    def call_button_rect(self) -> QRectF:
        w, h = float(self.width()), float(self.height())
        bw, bh = 126.0, 36.0
        return QRectF(w - bw - 16.0, h - bh - 14.0, bw, bh)

    # ---------- 动画驱动 ----------
    def _tick(self) -> None:
        if not self.isVisible():
            return
        self._phase += 0.05
        self._par_x += (self._par_tx - self._par_x) * 0.12
        self._par_y += (self._par_ty - self._par_y) * 0.12
        self._mic += (self._mic_target - self._mic) * 0.25
        self._play += (self._play_target - self._play) * 0.25
        self._bounce *= 0.86
        if self._bounce < 0.004:
            self._bounce = 0.0
        for rp in self._ripples:
            rp[0] += 0.045
        self._ripples = [rp for rp in self._ripples if rp[0] < 1.0]
        self.update()

    # ---------- 事件 ----------
    def mouseMoveEvent(self, event) -> None:
        w = max(1, self.width())
        h = max(1, self.height())
        pos = event.position()
        nx = (pos.x() - w * 0.5) / (w * 0.5)
        ny = (pos.y() - h * 0.5) / (h * 0.5)
        self._par_tx = max(-1.0, min(1.0, nx))
        self._par_ty = max(-1.0, min(1.0, ny))
        interactive = (
            self.pet_rect().contains(pos)
            or (not self._arc_rect.isEmpty() and self._arc_rect.contains(pos))
            or any(r.contains(pos) for r in self._lofi_rects.values())
            or any(r.contains(pos) for r in stage_hotspots(float(w), float(h)).values())
        )
        self.setCursor(Qt.CursorShape.PointingHandCursor if interactive else Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self._par_tx = 0.0
        self._par_ty = 0.0
        super().leaveEvent(event)

    def showEvent(self, event) -> None:
        """小屋可见时才启动 33ms 重绘；隐藏/未打开期间零动画开销。"""
        super().showEvent(event)
        if not self._timer.isActive():
            self._timer.start()

    def hideEvent(self, event) -> None:
        """小屋隐藏即停表，避免不可见时仍空转重绘。"""
        self._timer.stop()
        super().hideEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            if self._show_call_btn and self.call_button_rect().contains(pos):
                self.call_toggle_requested.emit()
                event.accept()
                return
            if self._subtitle and not self._bubble_rect.isEmpty() and self._bubble_rect.contains(pos):
                self._subtitle = ""
                self._bubble_rect = QRectF()
                self.update()
                event.accept()
                return
            if self.pet_rect().contains(pos):
                self._bounce = 1.0
                self._ripples.append([0.0, pos.x(), pos.y()])
                self.update()
                self.pet_patted.emit()
                event.accept()
                return
            if not self._arc_rect.isEmpty() and self._arc_rect.contains(pos):
                self._shelf_open = not self._shelf_open
                self.update()
                event.accept()
                return
            for key, r in self._lofi_rects.items():
                if r.contains(pos):
                    if key == "rain":
                        self._lofi_rain = not self._lofi_rain
                    elif key == "lamp":
                        self._lofi_lamp = not self._lofi_lamp
                    elif key == "vinyl" and self._now_playing:
                        self._subtitle = f"正在一起听《{self._now_playing}》呢。"
                    self.update()
                    event.accept()
                    return
            for key, r in stage_hotspots(float(self.width()), float(self.height())).items():
                if r.contains(pos):
                    self._shelf_open = False
                    self._subtitle = prop_reaction_line(self._solar_term.season, key, self._solar_term.name)
                    self.update()
                    self.prop_interacted.emit(key)
                    event.accept()
                    return
            if self._shelf_open:
                self._shelf_open = False
                self.update()
                event.accept()
                return
        super().mousePressEvent(event)

    # ---------- 绘制入口 ----------
    def paintEvent(self, event) -> None:
        del event
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        w, h = float(self.width()), float(self.height())
        custom_bg = load_seasonal_room_bg(self._bg_dir, self._solar_term.season, self._palette.env_key)
        if custom_bg is not None:
            draw_cover_pixmap(p, custom_bg, w, h, self._par_x, self._par_y)
            draw_time_atmosphere(p, w, h, self._palette.env_key, self._dark, self._lofi_lamp)
        else:
            self._draw_wall(p, w, h)
            self._draw_window(p, w, h)
            self._draw_desk(p, w, h)
        draw_seasonal_particles(p, w, h, self._solar_term.season, self._phase, self._palette.env_key, self._lofi_rain)
        self._draw_halo(p)
        draw_pet_floor_shadow(p, self.pet_rect(), h * 0.88, self._dark)
        self._draw_pet(p)
        self._draw_ripples(p)
        draw_solar_term_pill(p, self._palette, self.font(), self._solar_term.stamp_label, self._solar_term.accent_hex)
        self._lofi_rects = draw_lofi_controls(
            p, w, h, self._palette, self.font(), self._lofi_rain, self._lofi_lamp, self._now_playing, self._phase,
        )
        self._draw_arc_capsule(p)
        if self._shelf_open:
            draw_souvenir_drawer(
                p, w, h, self._palette, self.font(), self._arc_summary, self._souvenirs, self._solar_term.poetic_cue,
            )
        self._draw_subtitle(p, w, h)
        if self._show_call_btn:
            self._draw_call_button(p)
        p.end()

    def _draw_wall(self, p: QPainter, w: float, h: float) -> None:
        pal = self._palette
        grad = QLinearGradient(0, 0, 0, h)
        grad.setColorAt(0.0, QColor(pal.wall_top))
        grad.setColorAt(1.0, QColor(pal.wall_bottom))
        p.fillRect(QRectF(0, 0, w, h), grad)
        # 柔和暖光晕（静态，无模糊）
        glow = QRadialGradient(QPointF(w * 0.5, h * 0.42), max(w, h) * 0.55)
        glow.setColorAt(0.0, _c(pal.glow_warm, 34 if self._dark else 52))
        glow.setColorAt(1.0, _c(pal.glow_warm, 0))
        p.fillRect(QRectF(0, 0, w, h), glow)

    def _draw_window(self, p: QPainter, w: float, h: float) -> None:
        px, py = self._par_x, self._par_y
        rect = QRectF(w * 0.16 + px * 6.0, h * 0.07 + py * 4.0, w * 0.68, h * 0.46)
        self._draw_sky(p, rect)
        self._draw_window_frame(p, rect)
        self._draw_rays(p, rect, w, h)

    def _draw_sky(self, p: QPainter, rect: QRectF) -> None:
        pal = self._palette
        path = QPainterPath()
        path.addRoundedRect(rect, 18, 18)
        p.save()
        p.setClipPath(path)
        grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        grad.setColorAt(0.0, QColor(pal.env_top))
        grad.setColorAt(0.55, QColor(pal.env_mid))
        grad.setColorAt(1.0, QColor(pal.env_bottom))
        p.fillRect(rect, grad)
        horizon = QRadialGradient(QPointF(rect.center().x(), rect.bottom() - 8), rect.width() * 0.5)
        horizon.setColorAt(0.0, _c(pal.env_glow, 150))
        horizon.setColorAt(1.0, _c(pal.env_glow, 0))
        p.fillRect(rect, horizon)
        if pal.env_key in ("night", "dusk"):
            for sx, sy, sz in self._stars:
                tw = 0.55 + 0.45 * math.sin(self._phase * 1.3 + sx * 21.0)
                cx = rect.left() + sx * rect.width()
                cy = rect.top() + sy * rect.height() * 0.72
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(_c(pal.star_color, int(200 * tw)))
                p.drawEllipse(QPointF(cx, cy), sz, sz)
        if pal.env_key == "rain":
            p.setPen(QPen(_c(pal.rain_color, 140), 1.4))
            for i in range(34):
                x = rect.left() + ((i * 97) % 100) / 100.0 * rect.width()
                base_y = rect.top() + ((i * 61) % 100) / 100.0 * rect.height()
                y = rect.top() + (base_y - rect.top() + self._phase * 90.0 * (0.7 + (i % 4) * 0.15)) % rect.height()
                p.drawLine(QPointF(x, y), QPointF(x - 3.5, y + 13.0))
        p.restore()

    def _draw_window_frame(self, p: QPainter, rect: QRectF) -> None:
        pal = self._palette
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(pal.frame_color), 7.0))
        p.drawRoundedRect(rect, 18, 18)
        p.setPen(QPen(QColor(pal.frame_color), 4.0))
        midx = rect.center().x()
        midy = rect.top() + rect.height() * 0.46
        p.drawLine(QPointF(midx, rect.top()), QPointF(midx, rect.bottom()))
        p.drawLine(QPointF(rect.left(), midy), QPointF(rect.right(), midy))
        p.setPen(QPen(_c(pal.desk_edge, 70), 1.5))
        p.drawRoundedRect(rect.adjusted(-5, -5, 5, 5), 21, 21)

    def _draw_rays(self, p: QPainter, rect: QRectF, w: float, h: float) -> None:
        pal = self._palette
        alpha = 18 if pal.env_key == "night" else 40
        shift = self._par_x * 10.0
        p.setPen(Qt.PenStyle.NoPen)
        for i, (x0, spread) in enumerate(((0.26, 0.16), (0.64, 0.20))):
            top_x = rect.left() + rect.width() * x0 + shift * (0.5 + i * 0.3)
            poly = QPolygonF([
                QPointF(top_x, rect.bottom()),
                QPointF(top_x + rect.width() * 0.10, rect.bottom()),
                QPointF(top_x + rect.width() * (0.10 + spread), h * 0.86),
                QPointF(top_x + rect.width() * (spread - 0.06), h * 0.86),
            ])
            grad = QLinearGradient(poly[0], poly[2])
            grad.setColorAt(0.0, _c(pal.ray_color, alpha + 14))
            grad.setColorAt(1.0, _c(pal.ray_color, 0))
            p.setBrush(grad)
            p.drawPolygon(poly)

    def _draw_desk(self, p: QPainter, w: float, h: float) -> None:
        pal = self._palette
        top = h * 0.76
        grad = QLinearGradient(0, top, 0, h)
        grad.setColorAt(0.0, QColor(pal.desk_top))
        grad.setColorAt(1.0, QColor(pal.desk_bottom))
        p.fillRect(QRectF(0, top, w, h - top), grad)
        p.setPen(QPen(_c(pal.desk_edge, 160), 2.0))
        p.drawLine(QPointF(0, top), QPointF(w, top))
        px = self._par_x * 4.0
        draw_ceramic_mug(p, w * 0.13 + px, top, pal, self._phase)
        draw_layered_plant(p, w * 0.87 + px, top, pal, self._phase)

    def _draw_halo(self, p: QPainter) -> None:
        pal = self._palette
        energy = max(self._mic, self._play)
        if energy < 0.02:
            return
        rect = self.pet_rect()
        center = rect.center()
        base = rect.width() * 0.5
        p.setBrush(Qt.BrushStyle.NoBrush)
        for i in range(3):
            phase = (self._phase * 0.35 + i / 3.0) % 1.0
            radius = base * (0.85 + phase * 0.55 + 0.25 * energy)
            alpha = int((1.0 - phase) * 110 * energy)
            p.setPen(QPen(_c(pal.halo_color, alpha), 2.2))
            p.drawEllipse(center, radius, radius * 0.92)

    def _draw_pet(self, p: QPainter) -> None:
        rect = self.pet_rect()
        energy = max(self._mic, self._play)
        breath = 1.0 + 0.03 * energy + 0.012 * math.sin(self._phase) + 0.07 * self._bounce
        w = rect.width() * breath
        h = rect.height() * breath
        c = rect.center()
        target = QRectF(c.x() - w / 2, c.y() - h / 2, w, h)
        if self._pixmap is not None and not self._pixmap.isNull():
            scaled = self._pixmap.scaled(
                target.size().toSize(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            dx = target.center().x() - scaled.width() / 2
            dy = target.center().y() - scaled.height() / 2
            p.drawPixmap(QPointF(dx, dy), scaled)
            return
        self._draw_fish_silhouette(p, target)

    def _draw_fish_silhouette(self, p: QPainter, rect: QRectF) -> None:
        pal = self._palette
        c = rect.center()
        rw, rh = rect.width(), rect.height()
        body = QRectF(c.x() - rw * 0.30, c.y() - rh * 0.22, rw * 0.70, rh * 0.46)
        tail = QPolygonF([
            QPointF(body.left() + rw * 0.05, c.y()),
            QPointF(body.left() - rw * 0.20, c.y() - rh * 0.18),
            QPointF(body.left() - rw * 0.18, c.y() + rh * 0.18),
        ])
        grad = QLinearGradient(body.topLeft(), body.bottomRight())
        grad.setColorAt(0.0, QColor(pal.accent))
        grad.setColorAt(1.0, _c(pal.glow_warm, 255))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grad)
        p.drawPolygon(tail)
        p.setBrush(grad)
        p.drawEllipse(body)
        fin = QPolygonF([
            QPointF(c.x() - rw * 0.02, body.top() + rh * 0.02),
            QPointF(c.x() + rw * 0.05, body.top() - rh * 0.14),
            QPointF(c.x() + rw * 0.14, body.top() + rh * 0.03),
        ])
        p.drawPolygon(fin)
        eye_x = body.right() - rw * 0.12
        eye_y = c.y() - rh * 0.04
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QPointF(eye_x, eye_y), rw * 0.055, rw * 0.055)
        p.setBrush(QColor("#2C2823"))
        p.drawEllipse(QPointF(eye_x + rw * 0.012, eye_y), rw * 0.028, rw * 0.028)
        p.setBrush(_c(pal.accent, 90))
        p.drawEllipse(QPointF(body.right() - rw * 0.24, eye_y + rh * 0.09), rw * 0.045, rw * 0.028)
        p.setPen(QPen(QColor("#2C2823"), max(1.6, rw * 0.012)))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(body.right() - rw * 0.17, c.y() + rh * 0.01, rw * 0.09, rh * 0.07), 200 * 16, 120 * 16)

    def _draw_ripples(self, p: QPainter) -> None:
        pal = self._palette
        p.setBrush(Qt.BrushStyle.NoBrush)
        for age, x, y in self._ripples:
            ease = 1.0 - (1.0 - age) ** 2
            radius = 14.0 + ease * 64.0
            alpha = int((1.0 - age) * 170)
            p.setPen(QPen(_c(pal.ripple_color, alpha), 2.6))
            p.drawEllipse(QPointF(x, y), radius, radius)
            p.setPen(QPen(_c(pal.halo_color, alpha // 2), 1.6))
            p.drawEllipse(QPointF(x, y), radius * 0.72, radius * 0.72)

    def _draw_arc_capsule(self, p: QPainter) -> None:
        summary = self._arc_summary or self._solar_term.poetic_cue
        if not summary:
            self._arc_rect = QRectF()
            return
        pal = self._palette
        font = QFont(self.font())
        font.setPointSize(9)
        p.setFont(font)
        fm = QFontMetrics(font)
        suffix = f" · 置物架({len(self._souvenirs)})" if self._souvenirs else " · 置物架"
        max_text_w = max(90, min(self.width() * 0.56, 330))
        text = fm.elidedText(summary, Qt.TextElideMode.ElideRight, int(max_text_w)) + suffix
        tw = fm.horizontalAdvance(text)
        rect = QRectF(16.0, float(self.height()) - 40.0, min(self.width() - 32.0, tw + 34.0), 28.0)
        self._arc_rect = rect
        p.setPen(QPen(_c(pal.overlay_border, 200), 1.0))
        p.setBrush(_c(pal.overlay_bg, 228))
        p.drawRoundedRect(rect, 14.0, 14.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(self._solar_term.accent_hex or pal.accent))
        p.drawEllipse(QPointF(rect.left() + 14.0, rect.center().y()), 3.5, 3.5)
        p.setPen(QColor(pal.text_secondary))
        p.drawText(QRectF(rect.left() + 24.0, rect.top(), rect.width() - 30.0, rect.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)

    def _draw_subtitle(self, p: QPainter, w: float, h: float) -> None:
        self._bubble_rect = draw_companion_speech_bubble(
            p, w, h, self.pet_rect(), self._subtitle, self._palette, self.font()
        )

    def _draw_call_button(self, p: QPainter) -> None:
        pal = self._palette
        rect = self.call_button_rect()
        active = self._call_state in ("active", "connecting", "calling")
        bg = QColor(pal.danger) if active else QColor(pal.overlay_bg)
        fg = QColor("#FFFFFF") if active else QColor(pal.text_primary)
        p.setPen(QPen(_c(pal.overlay_border, 200) if not active else _c(pal.danger, 255), 1.0))
        p.setBrush(bg)
        p.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#FFFFFF") if active else QColor(pal.accent))
        p.drawEllipse(QPointF(rect.left() + 20, rect.center().y()), 5.0, 5.0)
        font = QFont(self.font())
        font.setPointSize(9)
        font.setBold(True)
        p.setFont(font)
        fm = QFontMetrics(font)
        label = fm.elidedText(self._call_label, Qt.TextElideMode.ElideRight, int(rect.width() - 44))
        p.setPen(fg)
        p.drawText(rect.adjusted(32, 0, -8, 0),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
