# -*- coding: utf-8 -*-
"""PetWindow 绘制与动作变形组件（组合注入，替代原 PetRenderMixin 的渲染部分）。"""
import logging
import math
from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import (
    QPainter, QPixmap, QFont, QColor, QFontMetrics, QPolygonF,
)
from petcore.consts import (
    ACTION_STYLE,
    ANIM_CROSS_FADE_MS,
    BUBBLE_H,
    BUBBLE_SCALE_MAX,
    BUBBLE_SCALE_MIN,
    MARGIN,
    SQUASH_CURVE,
    SQUASH_UNITS,
    TICK,
    TURN_DIRS,
    log,
)
from petcore.pet.unread_badge import paint_unread_badge
from petcore.text_layout import wrap_plain_text
from petcore.voice.voice_profile import compute_speech_motion


class PetRenderer:
    """持有 PetWindow 引用，负责气泡缩放、动作变形、交叉淡入与角色绘制。"""

    def __init__(self, window):
        self._w = window

    def bubble_scale(self):
        """当前气泡文字缩放系数。"""
        try:
            return max(BUBBLE_SCALE_MIN,
                       min(BUBBLE_SCALE_MAX,
                           float(self._w.app.cfg.get("bubble_scale", 1.0))))
        except Exception:
            return 1.0

    def bubble_area_h(self):
        """气泡区高度：随缩放等比放大（BUBBLE_H 是 100% 时的基准）。"""
        return int(BUBBLE_H * self.bubble_scale()) + 18

    def apply_bubble_scale(self):
        """缩放变化后重设窗口尺寸（气泡区跟着变高）。"""
        w = self._w
        try:
            total_h = w.cur_h + self.bubble_area_h() + MARGIN * 2 + 10
            w.setFixedSize(w.win_w, total_h)
            w.update()
        except Exception:
            pass

    def temp_progress(self):
        w = self._w
        total = max(0.001, getattr(w, "action_total", 1.0))
        return max(0.0, min(1.0, 1.0 - w.action_t / total))

    def squash_amount(self):
        """Q 弹挤压：结束时压扁再回弹；落地/碰撞用物理形变弹簧"""
        w = self._w
        if not w._anim_enabled():
            return 0.0, 0.0
        sx = sy = 0.0
        if w.squash_t > 0:
            k = w.squash_t / SQUASH_UNITS
            wave = math.sin(k * math.pi * SQUASH_CURVE["freq"]) * k
            sx += SQUASH_CURVE["amp_x"] * wave
            sy += SQUASH_CURVE["amp_y"] * wave
        wob = getattr(w.wobble, "value", 0.0)
        if wob:
            sx -= wob * SQUASH_CURVE["amp_x"]
            sy += wob * SQUASH_CURVE["amp_y"]
        return sx, sy

    def paint_event(self, _):
        w = self._w
        p = QPainter(w)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        now = w.t * TICK / 1000.0

        if w.bubble_text and now < w.bubble_until:
            bscale = self.bubble_scale()
            base_px = w.bubble_font.pixelSize()
            if base_px <= 0:
                base_px = max(9, int(w.bubble_font.pointSizeF() * 1.34))
            size_px = max(6, int(base_px * bscale))
            if w.bubble_inner:
                bfont = QFont(w.bubble_font)
                bfont.setPixelSize(size_px)
                bfont.setItalic(True)
                bg, fg = QColor(232, 232, 238, 235), QColor(125, 125, 138)
            else:
                bfont = QFont(w.bubble_font)
                bfont.setPixelSize(size_px)
                bg, fg = QColor(255, 255, 255, 235), QColor(60, 60, 80)
            fm = QFontMetrics(bfont)
            max_w = max(60, w.width() - 16)
            max_h = max(20, self.bubble_area_h() - 8)
            lines = wrap_plain_text(w.bubble_text, fm, max_w - 20)
            max_lines = max(1, (max_h - 22) // max(1, fm.height()))
            if len(lines) > max_lines:
                lines = lines[:max_lines]
                if lines:
                    lines[-1] = lines[-1][:-1] + "…" if len(lines[-1]) > 1 else "…"
            bw = max(fm.horizontalAdvance(line) for line in lines) + 20
            bh = len(lines) * fm.height() + 14
            bx = (w.width() - bw) / 2
            age = max(0.0, now - float(getattr(w, "_bubble_born", 0.0)))
            fade = min(1.0, age / 0.18) if w._anim_enabled() else 1.0
            by = 6.0 + (1.0 - fade) * 6.0
            w._speech_rect = QRectF(bx, by, bw, bh)
            p.save()
            p.setOpacity(0.15 + 0.85 * fade)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(QRectF(bx, by, bw, bh), 10, 10)
            tail = QPointF(w.width() / 2, by + bh)
            p.drawPolygon(QPolygonF([
                tail, QPointF(tail.x() - 6, tail.y() + 8), QPointF(tail.x() + 6, tail.y() + 8),
            ]))
            p.setPen(fg)
            p.setFont(bfont)
            for i, line in enumerate(lines):
                p.drawText(QRectF(bx, by + 7 + i * fm.height(), bw, fm.height()),
                           Qt.AlignmentFlag.AlignCenter, line)
            p.restore()

        fx = w._fx
        if fx is not None and not fx.dead:
            p.save()
            p.translate(fx.rect[0], fx.rect[1])
            fx.paint(p)
            p.restore()
        self.paint_character(p)
        w._paint_emotion_particles(p)
        try:
            paint_unread_badge(w, p, now)
        except Exception as _ex:
            log("未读留痕角标绘制失败: %s" % _ex, logging.DEBUG)
        try:
            w._paint_remind_bubble(p)
        except Exception as _ex:
            log("提醒气泡绘制失败: %s" % _ex, logging.DEBUG)

    def character_canvas(self):
        w = self._w
        ratio = w.devicePixelRatioF()
        canvas = QPixmap(max(1, math.ceil(w.width() * ratio)),
                         max(1, math.ceil(w.height() * ratio)))
        canvas.setDevicePixelRatio(ratio)
        canvas.fill(Qt.GlobalColor.transparent)
        return canvas

    def clear_action_transition(self):
        w = self._w
        w._action_fade = 0.0
        w._action_outgoing = None
        w.prev_action_key = None

    def begin_action_transition(self):
        """切换时才保存角色实际画面（含镜像/形变），不截屏、不带气泡。"""
        w = self._w
        if w._paused_for_hidden or not w._anim_enabled():
            self.clear_action_transition()
            return
        canvas = self.character_canvas()
        painter = QPainter(canvas)
        try:
            self.paint_character(painter)
        finally:
            painter.end()
        w._action_outgoing = canvas
        w._action_fade = 1.0

    def step_action_transition(self, dt):
        w = self._w
        if not w._anim_enabled():
            self.clear_action_transition()
        elif w._action_fade > 0:
            w._action_fade = max(0.0, w._action_fade - dt * 1000.0 / ANIM_CROSS_FADE_MS)
            if w._action_fade == 0:
                self.clear_action_transition()

    def paint_character(self, p, transition=True):
        """角色层独立绘制，正常播放不额外生成画布。"""
        w = self._w
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if transition and w._action_outgoing is not None and w._action_fade > 0 and w._anim_enabled():
            self.paint_cross_fade(p)
            return
        ctx = self.character_transform_ctx()
        self.draw_character_frame(p, ctx)

    def paint_cross_fade(self, p):
        """动作切换的交叉淡入：两张画面按 alpha 相加，重叠处不变暗。"""
        w = self._w
        canvas = self.character_canvas()
        painter = QPainter(canvas)
        try:
            self.paint_character(painter, transition=False)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
            painter.fillRect(QRectF(0, 0, w.width(), w.height()),
                             QColor(0, 0, 0, round(255 * (1.0 - w._action_fade))))
            outgoing = w._action_outgoing.copy()
            outgoing_painter = QPainter(outgoing)
            try:
                outgoing_painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
                outgoing_painter.fillRect(QRectF(0, 0, w.width(), w.height()),
                                          QColor(0, 0, 0, 255 - round(255 * (1.0 - w._action_fade))))
            finally:
                outgoing_painter.end()
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
            painter.drawPixmap(0, 0, outgoing)
        finally:
            painter.end()
        p.drawPixmap(0, 0, canvas)

    def _speech_level(self):
        """当前播放语音电平 [0.0, 1.0]：拖动/睡眠时静默，支持 w._speech_level 覆盖。"""
        w = self._w
        try:
            if getattr(w, "dragging", False) or getattr(w, "chain_action", None) == "idle_sleep":
                return 0.0
            override = getattr(w, "_speech_level", None)
            if override is not None:
                return max(0.0, min(1.0, float(override)))
            app = getattr(w, "app", None)
            fn = getattr(getattr(app, "_voice_coordinator", None), "speech_level", None)
            if callable(fn):
                try:
                    return max(0.0, min(1.0, float(fn())))
                except Exception:
                    pass
            engine = getattr(getattr(app, "chat_window", None), "call_engine", None)
            lvl = getattr(engine, "play_level", None)
            if lvl is not None:
                return max(0.0, min(1.0, float(lvl)))
        except Exception:
            pass
        return 0.0

    def character_transform_ctx(self):
        """算出这一帧的位移/缩放/旋转参数，返回绘制上下文 dict。"""
        w = self._w
        ft = w._frame_turn
        now = w.t * TICK / 1000.0
        cx = w.width() / 2
        moving = w.target is not None and not w.dragging
        if moving:
            sway = math.sin(now * 9.0) * 3.5
            bob = -abs(math.sin(now * 4.5)) * 7.0
        else:
            sway = math.sin(now * 2.5) * 1.5
            bob = 0.0
        breath = 1.0 + ACTION_STYLE["breath_amp"] * ft.action_strength() * math.sin(now * 2.5)
        jump = -abs(math.sin(w.jump_t * 3.14159)) * 14 * w.jump_t if w.jump_t > 0 else 0

        act_rot, act_sx, act_sy, act_dx, act_dy = self.action_deform()
        if hasattr(w, "_current_proc_pose"):
            p_rot, p_sx, p_sy, p_dx, p_dy, _p_view = w._current_proc_pose()
            act_rot += p_rot
            act_sx += p_sx
            act_sy += p_sy
            act_dx += p_dx
            act_dy += p_dy
        lvl = 0.0
        anim = getattr(w, "_anim_enabled", None)
        anim_on = anim() if callable(anim) else True
        if anim_on:
            lvl = self._speech_level()
        if lvl > 0.02:
            s_rot, s_sx, s_sy, s_dy = compute_speech_motion(lvl, now, enabled=anim_on)
            act_rot += s_rot
            act_sx += s_sx
            act_sy += s_sy
            act_dy += s_dy
        sq_x, sq_y = self.squash_amount()
        scale = breath
        t_sx, t_sy, t_hop = ft.turn_scale()
        sx = (1 + act_sx - sq_x) * t_sx
        sy = (1 + act_sy + sq_y) * t_sy
        if t_hop:
            act_dy += t_hop
        return {
            "cx": cx, "sway": sway, "bob": bob, "jump": jump,
            "scale": scale, "sx": sx, "sy": sy,
            "act_rot": act_rot, "act_dx": act_dx, "act_dy": act_dy,
            "shade_amt": ft.turn_shade(), "speech_level": lvl,
        }

    def action_deform(self):
        """按当前动作算出 (rot, sx, sy, dx, dy) 变形量。"""
        w = self._w
        act_rot = act_sx = act_sy = act_dx = act_dy = 0.0
        temp = w.action if w.action_t > 0 else None
        if temp is None and w.chain_action is not None:
            temp = w.chain_action
        prog = self.temp_progress() if w.action_t > 0 else (
            max(0.0, min(1.0, w.chain_elapsed / max(0.001, w.chain_dur)))
            if w.chain_action else 0.0)

        as_cfg = ACTION_STYLE
        ak = w._frame_turn.action_strength()
        if temp in ("sway",):
            act_rot = math.sin(prog * math.pi * 2) * as_cfg["sway_deg"] * ak * (1 - prog)
        elif temp == "stretch":
            wv = math.sin(prog * math.pi)
            act_sy = as_cfg["stretch_sy"] * ak * wv
            act_sx = as_cfg["stretch_sx"] * ak * wv
            act_rot = -1.6 * ak * wv
        elif temp == "pat":
            act_rot = math.sin(prog * math.pi * 2) * as_cfg["pat_rot"] * ak * (1 - prog)
            act_sy = as_cfg["pat_sy"] * ak * abs(math.sin(prog * math.pi * 2)) * (1 - prog)
        elif temp == "poke":
            act_sx = as_cfg["poke_sx"] * ak * math.sin(prog * math.pi)
            act_dx = math.sin(prog * math.pi * 9) * as_cfg["poke_dx"] * ak * (1 - prog)
        elif temp == "stroke":
            act_rot = math.sin(prog * math.pi * 3) * as_cfg["stroke_rot"] * ak * (1 - prog)
            act_dx = math.sin(prog * math.pi * 3) * as_cfg["stroke_dx"] * ak * (1 - prog)
        elif temp == "idle_breath":
            act_sy = as_cfg["breath_amp"] * ak * math.sin(prog * math.pi * 2)
        elif temp == "idle_stretch":
            wv = math.sin(prog * math.pi)
            act_sy = as_cfg["stretch_sy"] * ak * wv
            act_sx = as_cfg["stretch_sx"] * ak * wv
            act_rot = -1.6 * ak * wv
        elif temp == "idle_yawn":
            wv = math.sin(prog * math.pi)
            act_sy = as_cfg["yawn_sy"] * ak * wv
            act_sx = as_cfg["stretch_sx"] * 0.5 * ak * wv
            act_rot = as_cfg["yawn_rot"] * ak * wv
            act_dy = 2.0 * ak * wv
        elif temp == "idle_rubeye":
            act_dx = math.sin(prog * math.pi * 10) * 2.6 * ak * (1 - prog)
            act_rot = math.sin(prog * math.pi * 5) * 3.5 * ak * (1 - prog)
        elif temp in ("idle_sit", "idle_lie"):
            key = "sit" if temp == "idle_sit" else "lie"
            wv = math.sin(prog * math.pi) ** 0.75
            act_sy = as_cfg[key + "_sy"] * ak * wv
            act_sx = as_cfg[key + "_sx"] * ak * wv
        elif temp == "idle_sleep":
            act_sy = (as_cfg["sleep_sy"] * ak
                      + 0.028 * ak * math.sin(prog * math.pi * 4))
            act_sx = as_cfg["sleep_sx"] * ak + 0.012 * ak * math.sin(prog * math.pi * 4)
        elif temp in TURN_DIRS:
            act_rot = math.sin(prog * math.pi) * as_cfg["turn_rot"] * ak
        elif temp in ("walk", "hop"):
            act_dy = -abs(math.sin(prog * math.pi * 2)) * as_cfg["walk_dy"] * ak
        elif temp == "happy_jump":
            act_dy = -abs(math.sin(prog * math.pi * 2)) * as_cfg["jump_dy"] * ak
            act_sy = -0.10 * ak * math.sin(prog * math.pi)
        elif temp == "shy":
            act_dx = -4 * math.sin(prog * math.pi)
            act_sx = -0.05 * math.sin(prog * math.pi)
            act_rot = 4 * math.sin(prog * math.pi)
        elif temp == "tsundere":
            act_dx = math.sin(prog * math.pi * 6) * 5 * (1 - prog)
            act_rot = math.sin(prog * math.pi * 3) * 4 * (1 - prog)
        elif temp == "tickle":
            act_dx = math.sin(prog * math.pi * 14) * 6 * (1 - prog)
            act_rot = math.sin(prog * math.pi * 7) * 3 * (1 - prog)
            act_sy = 0.03 * abs(math.sin(prog * math.pi * 4))
        elif temp == "wave":
            act_dx = math.sin(prog * math.pi) * 5
            act_rot = math.sin(prog * math.pi * 4) * 7 * (1 - prog)
        elif temp == "remind":
            act_dy = -abs(math.sin(prog * math.pi * 2)) * as_cfg["jump_dy"] * ak
            act_dx = math.sin(prog * math.pi * 12) * 3.2 * ak * (1 - prog)
            act_rot = math.sin(prog * math.pi * 6) * 2.5 * ak * (1 - prog)
        return act_rot, act_sx, act_sy, act_dx, act_dy

    def draw_character_frame(self, p, ctx):
        """按「帧序列优先 / 三视图交叉淡入 / 单帧」三种情况绘制角色。"""
        w = self._w
        ft = w._frame_turn
        cx, scale, sx, sy = ctx["cx"], ctx["scale"], ctx["sx"], ctx["sy"]
        act_rot, act_dx = ctx["act_rot"], ctx["act_dx"]
        sway, bob, jump = ctx["sway"], ctx["bob"], ctx["jump"]
        act_dy, shade_amt = ctx["act_dy"], ctx["shade_amt"]

        def _place(pix):
            ph = pix.height() * scale * sy
            pw = pix.width() * scale * sx
            feet = BUBBLE_H + MARGIN + w.cur_h
            dx = cx - pw / 2 + act_dx
            dy = feet - ph + jump + bob + act_dy
            return dx, dy, pw, ph, feet

        def _transform(pix, dx, dy, pw, ph, feet, facing, opacity):
            p.save()
            p.setOpacity(opacity)
            p.translate(cx, feet)
            p.rotate(sway + act_rot + getattr(w, "_smash_spin", 0.0))
            p.translate(-cx, -feet)
            if facing < 0:
                p.translate(cx, 0)
                p.scale(-1, 1)
                p.translate(-cx, 0)
            p.drawPixmap(QRectF(dx, dy, pw, ph), pix,
                         QRectF(0, 0, pix.width(), pix.height()))
            if shade_amt < 0.999:
                p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
                p.fillRect(QRectF(dx, dy, pw, ph),
                           QColor(20, 24, 40, int(255 * (1.0 - shade_amt))))
            p.restore()

        def draw_pix(pix, facing, opacity):
            if pix is None or pix.isNull():
                return
            dx, dy, pw, ph, feet = _place(pix)
            _transform(pix, dx, dy, pw, ph, feet, facing, opacity)

        def draw_one(key, opacity):
            if key is None:
                return
            name, h, facing = key
            pix = w.sprites.get((name, h))
            if pix is None or pix.isNull():
                return
            dx, dy, pw, ph, feet = _place(pix)
            _transform(pix, dx, dy, pw, ph, feet, facing, opacity)

        cur_key = self.sprite_key()
        fade = w.cross_t if w.cross_t > 0 else 0.0
        if not w._anim_enabled():
            fade = 0.0

        frame_pix = ft.current_frame_pix() if ft.frame_anim_active() else None
        if frame_pix is not None:
            spec = ft.frame_spec(w._frame_action) or {}
            face = ft.frame_facing(spec)
            mirror = -1 if (face == "side" and w.facing < 0) else 1
            draw_pix(frame_pix, mirror, 1.0)
        elif fade > 0 and w.prev_key is not None:
            draw_one(w.prev_key, fade)
            draw_one(cur_key, 1.0 - fade)
        else:
            draw_one(cur_key, 1.0)

    def sprite_key(self):
        w = self._w
        if hasattr(w, "_current_proc_pose"):
            _v = w._current_proc_pose()[5]
            if _v is not None:
                return (_v[0], w.cur_h, _v[1])
        if w.mode == "still":
            return ("正面", w.cur_h, 1)
        name = {"left": "侧面", "right": "侧面", "up": "背面", "down": "正面"}[w.dir]
        return (name, w.cur_h, w.facing if w.dir in ("left", "right") else 1)
