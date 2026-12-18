# -*- coding: utf-8 -*-
"""PetWindow 帧动画、转向变形与绘制 Mixin（从 pet_window.py 拆出）。"""
import logging
import math
import random
from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import (
    QPainter, QPixmap, QFont, QColor, QFontMetrics, QPolygonF,
    QImage,
)
from petcore.consts import *  # noqa: F401,F403
from petcore.consts import log, _FRAME_CACHE
from petcore.text_layout import wrap_plain_text


class PetRenderMixin:

    def _frame_anim_on(self):
        """帧动画总开关（settings → 动画）"""
        f = self.app.cfg.get("frame_anim")
        if isinstance(f, dict) and isinstance(f.get("enabled"), bool):
            return f["enabled"]
        return True

    def _frame_spec(self, action):
        """动作的帧配置；没有帧目录返回 None（走代码变形）。"""
        if not action or not self._frame_anim_on():
            return None
        return frame_anim_spec(action)

    def _frame_facing(self, spec):
        """帧素材朝向：front 用正面图、side 用侧面、back 用背面。"""
        face = (spec or {}).get("facing") or "front"
        if face not in VALID_FACING:
            face = "front"
        return face

    def _frame_facing_matches(self, spec):
        """当前朝向是否和帧素材朝向一致（不一致时退回三视图）。"""
        want = self._frame_facing(spec)
        cur = {"down": "front", "left": "side", "right": "side", "up": "back"}[self.dir]
        if self.mode == "still":
            cur = "front"
        return want == cur

    def _frame_list(self, action):
        """取（并按需加载）该动作的帧；非默认套装无专属帧时返回 None 防穿帮。"""
        from petcore.pet import outfits as _OF
        oid = self.current_outfit_id()
        if oid != _OF.DEFAULT_OUTFIT_ID and not _OF.outfit_has_action_frames(SPRITE_DIR, oid, action):
            return None
        spec = self._frame_spec(action)
        if spec is None:
            return None
        frames, err = _FRAME_CACHE.get(action, spec, self.cur_h)
        if err:
            log("[帧动画] %s 加载失败，回退代码变形：%s" % (action, err), logging.WARNING)
            return None
        return frames

    def _frame_alpha_bounds(self, pm):
        """返回 (bottom, top) 不透明内容的最下/最上像素 y；失败返回 (0, 0)。

        注意：量化过的 PNG 是索引色（P 模式），QImage 直接 pixel() 取不到 alpha，
        必须先转成 ARGB32 再读。
        """
        try:
            img = pm.toImage().convertToFormat(QImage.Format.Format_ARGB32)
            w, h = img.width(), img.height()
            if h <= 0 or w <= 0:
                return 0, 0
            bottom = 0
            top = h
            for y in range(h):
                row_has = False
                for x in range(0, w, 2):        # 隔列采样：够用且快
                    if ((img.pixel(x, y) >> 24) & 0xFF) > 12:
                        row_has = True
                        break
                if row_has:
                    bottom = y
                    if top == h:
                        top = y
            return bottom, top
        except Exception:
            return 0, 0


    def _start_frame_anim(self, action, start_index=0, transition=True):
        """开始播放某动作的帧序列（返回是否成功）。

        start_index: 从第几帧开始播（情绪动作用来跳过与待机几乎相同的
        开头帧，直接呈现最有表现力的部分）。
        """
        frames = self._frame_list(action)
        if not frames:
            return False
        if transition:
            self._begin_action_transition()
        spec = action_spec(action) or {}
        fps = spec.get("fps") or FRAME_ANIM_FPS_DEFAULT
        try:
            fps = max(1.0, float(fps))
        except Exception:
            fps = FRAME_ANIM_FPS_DEFAULT
        self._frame_action = action
        try:
            self._frame_index = max(0, min(int(start_index), len(frames) - 1))
        except Exception:
            self._frame_index = 0
        self._frame_elapsed = 0.0
        self._frame_fps = fps
        self._frame_loop = bool(spec.get("loop", True))
        self._frame_hold = bool(spec.get("hold_last", True))
        return True

    def _bubble_scale(self):
        """当前气泡文字缩放系数。"""
        try:
            return max(BUBBLE_SCALE_MIN,
                       min(BUBBLE_SCALE_MAX,
                           float(self.app.cfg.get("bubble_scale", 1.0))))
        except Exception:
            return 1.0

    def _bubble_area_h(self):
        """气泡区高度：随缩放等比放大（BUBBLE_H 是 100% 时的基准）。

        额外留 18px 余量：QFontMetrics.height() 不含行距与边框，
        实测 250% 时需要再多一点才不压到宠物头顶。
        """
        return int(BUBBLE_H * self._bubble_scale()) + 18

    def apply_bubble_scale(self):
        """缩放变化后重设窗口尺寸（气泡区跟着变高）。"""
        try:
            total_h = self.cur_h + self._bubble_area_h() + MARGIN * 2 + 10
            self.setFixedSize(self.win_w, total_h)
            self.update()
        except Exception:
            pass

    def _stop_frame_anim(self, transition=True):
        if transition and self._frame_action is not None:
            self._begin_action_transition()
        self._frame_action = None
        self._frame_index = 0
        self._frame_elapsed = 0.0

    def _step_frame_anim(self, dt):
        """推进帧动画（由 tick 调用，非阻塞）。"""
        if self._paused_for_hidden:
            return
        act = self._frame_action
        if act is None:
            return
        if not self._frame_anim_on():
            self._stop_frame_anim(transition=False)
            return
        frames = self._frame_list(act)
        if not frames:
            self._stop_frame_anim()
            return
        n = len(frames)
        # 播放速率：倍速越大，帧推进越快
        rate = 1.0
        try:
            rate = max(0.25, min(8.0, float(self.app.cfg.get("anim_rate", 1.0))))
        except Exception:
            rate = 1.0
        self._frame_elapsed += dt * self._frame_fps * rate
        while self._frame_elapsed >= 1.0:
            self._frame_elapsed -= 1.0
            if self._frame_index + 1 < n:
                self._frame_index += 1
            else:
                if self._frame_loop:
                    self._frame_index = 0
                elif self._turn_frame_action is not None:
                    # 转向帧播完：无缝切到目标朝向的静态图
                    self._finish_turn_frame()
                    return
                elif self._frame_hold:
                    self._frame_index = n - 1
                    break
                else:
                    self._stop_frame_anim()
                    return

    def _current_frame_pix(self):
        """当前帧（没有帧动画返回 None）。"""
        act = self._frame_action
        if act is None:
            return None
        frames = self._frame_list(act)
        if not frames:
            return None
        idx = max(0, min(len(frames) - 1, self._frame_index))
        return frames[idx]

    def _frame_anim_active(self):
        """当前是否应该用帧序列绘制（朝向匹配 + 有帧）。"""
        act = self._frame_action
        if act is None:
            return False
        spec = self._frame_spec(act)
        if spec is None:
            return False
        if not self._frame_facing_matches(spec):
            return False
        return self._current_frame_pix() is not None

    # ---------- 绘制 ----------
    def _temp_progress(self):
        total = max(0.001, getattr(self, "action_total", 1.0))
        return max(0.0, min(1.0, 1.0 - self.action_t / total))

    def _squash_amount(self):
        """Q 弹挤压：结束时压扁再回弹；落地/碰撞用物理形变弹簧"""
        if not self._anim_enabled():
            return 0.0, 0.0
        sx = sy = 0.0
        if self.squash_t > 0:
            k = self.squash_t / SQUASH_UNITS
            wave = math.sin(k * math.pi * SQUASH_CURVE["freq"]) * k
            sx += SQUASH_CURVE["amp_x"] * wave
            sy += SQUASH_CURVE["amp_y"] * wave
        # 物理形变（甩抛落地/互撞）：正值压扁，负值拉长
        w = getattr(self.wobble, "value", 0.0)
        if w:
            sx -= w * SQUASH_CURVE["amp_x"]
            sy += w * SQUASH_CURVE["amp_y"]
        return sx, sy

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        now = self.t * TICK / 1000.0

        if self.bubble_text and now < self.bubble_until:
            # 气泡文字缩放系数（50%~300%，列宽/字号同比放大）
            bscale = 1.0
            try:
                bscale = max(BUBBLE_SCALE_MIN, min(BUBBLE_SCALE_MAX,
                             float(self.app.cfg.get("bubble_scale", 1.0))))
            except Exception:
                bscale = 1.0
            # 基准字号：优先 pixelSize，为 -1 时退回 pointSizeF
            base_px = self.bubble_font.pixelSize()
            if base_px <= 0:
                base_px = max(9, int(self.bubble_font.pointSizeF() * 1.34))
            size_px = max(6, int(base_px * bscale))
            if self.bubble_inner:
                bfont = QFont(self.bubble_font)
                bfont.setPixelSize(size_px)
                bfont.setItalic(True)
                bg, fg = QColor(232, 232, 238, 235), QColor(125, 125, 138)
            else:
                bfont = QFont(self.bubble_font)
                bfont.setPixelSize(size_px)
                bg, fg = QColor(255, 255, 255, 235), QColor(60, 60, 80)
            fm = QFontMetrics(bfont)
            # 气泡宽度上限：不超出窗口（留 8px 边）
            max_w = max(60, self.width() - 16)
            # 高度上限：不超出气泡区（防止画到宠物身上）
            max_h = max(20, self._bubble_area_h() - 8)
            lines = wrap_plain_text(self.bubble_text, fm, max_w - 20)
            # 行数上限：超出气泡区就截断（末尾加省略号）
            max_lines = max(1, (max_h - 22) // max(1, fm.height()))
            if len(lines) > max_lines:
                lines = lines[:max_lines]
                if lines:
                    lines[-1] = lines[-1][:-1] + "…" if len(lines[-1]) > 1 else "…"
            bw = max(fm.horizontalAdvance(l) for l in lines) + 20
            bh = len(lines) * fm.height() + 14
            bx = (self.width() - bw) / 2
            age = max(0.0, now - float(getattr(self, "_bubble_born", 0.0)))
            fade = min(1.0, age / 0.18) if self._anim_enabled() else 1.0
            by = 6.0 + (1.0 - fade) * 6.0
            self._speech_rect = QRectF(bx, by, bw, bh)
            p.save()
            p.setOpacity(0.15 + 0.85 * fade)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(QRectF(bx, by, bw, bh), 10, 10)
            tail = QPointF(self.width() / 2, by + bh)
            p.drawPolygon(QPolygonF([tail, QPointF(tail.x() - 6, tail.y() + 8), QPointF(tail.x() + 6, tail.y() + 8)]))
            p.setPen(fg)
            p.setFont(bfont)
            for i, l in enumerate(lines):
                p.drawText(QRectF(bx, by + 7 + i * fm.height(), bw, fm.height()),
                           Qt.AlignmentFlag.AlignCenter, l)
            p.restore()

        # 气泡和特效不进入动作过渡的快照。
        fx = self._fx
        if fx is not None and not fx.dead:
            p.save()
            p.translate(fx.rect[0], fx.rect[1])
            fx.paint(p)
            p.restore()
        self._paint_character(p)
        self._paint_emotion_particles(p)
        try:
            self._paint_remind_bubble(p)
        except Exception as _ex:
            log("提醒气泡绘制失败: %s" % _ex, logging.DEBUG)

    def _character_canvas(self):
        ratio = self.devicePixelRatioF()
        canvas = QPixmap(max(1, math.ceil(self.width() * ratio)),
                         max(1, math.ceil(self.height() * ratio)))
        canvas.setDevicePixelRatio(ratio)
        canvas.fill(Qt.GlobalColor.transparent)
        return canvas

    def _clear_action_transition(self):
        self._action_fade = 0.0
        self._action_outgoing = None
        self.prev_action_key = None

    def _begin_action_transition(self):
        """切换时才保存角色实际画面（含镜像/形变），不截屏、不带气泡。"""
        if self._paused_for_hidden or not self._anim_enabled():
            self._clear_action_transition()
            return
        canvas = self._character_canvas()
        painter = QPainter(canvas)
        try:
            # 快速连续切换时从当前混合画面衔接，不闪回更早的动作。
            self._paint_character(painter)
        finally:
            painter.end()
        self._action_outgoing = canvas
        self._action_fade = 1.0

    def _step_action_transition(self, dt):
        if not self._anim_enabled():
            self._clear_action_transition()
        elif self._action_fade > 0:
            self._action_fade = max(0.0, self._action_fade - dt * 1000.0 / ANIM_CROSS_FADE_MS)
            if self._action_fade == 0:
                self._clear_action_transition()

    def _paint_character(self, p, transition=True):
        """角色层独立绘制，正常播放不额外生成画布。

        分四段：交叉淡入 → 动作变形量 → 按帧/三视图绘制。
        """
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if transition and self._action_outgoing is not None and self._action_fade > 0 and self._anim_enabled():
            self._paint_cross_fade(p)
            return
        ctx = self._character_transform_ctx()
        self._draw_character_frame(p, ctx)

    def _paint_cross_fade(self, p):
        """动作切换的交叉淡入：两张画面按 alpha 相加，重叠处不变暗。"""
        canvas = self._character_canvas()
        painter = QPainter(canvas)
        try:
            self._paint_character(painter, transition=False)
            # 在透明画布上按预乘 alpha 混合，避免半途透明度变暗。
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
            painter.fillRect(QRectF(0, 0, self.width(), self.height()),
                             QColor(0, 0, 0, round(255 * (1.0 - self._action_fade))))
            # Qt 的 Plus + setOpacity 会退回 SourceOver；先给旧画面
            # 乘 alpha，再以不透明画笔相加，重叠处才不会变透明。
            outgoing = self._action_outgoing.copy()
            outgoing_painter = QPainter(outgoing)
            try:
                outgoing_painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
                outgoing_painter.fillRect(QRectF(0, 0, self.width(), self.height()),
                                          QColor(0, 0, 0, 255 - round(255 * (1.0 - self._action_fade))))
            finally:
                outgoing_painter.end()
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
            painter.drawPixmap(0, 0, outgoing)
        finally:
            painter.end()
        p.drawPixmap(0, 0, canvas)

    def _character_transform_ctx(self):
        """算出这一帧的位移/缩放/旋转参数，返回绘制上下文 dict。"""
        now = self.t * TICK / 1000.0
        cx = self.width() / 2
        moving = self.target is not None and not self.dragging
        if moving:
            sway = math.sin(now * 9.0) * 3.5
            bob = -abs(math.sin(now * 4.5)) * 7.0
        else:
            sway = math.sin(now * 2.5) * 1.5
            bob = 0.0
        breath = 1.0 + ACTION_STYLE["breath_amp"] * self._action_strength() * math.sin(now * 2.5)
        jump = -abs(math.sin(self.jump_t * 3.14159)) * 14 * self.jump_t if self.jump_t > 0 else 0

        act_rot, act_sx, act_sy, act_dx, act_dy = self._action_deform()
        if hasattr(self, "_current_proc_pose"):
            p_rot, p_sx, p_sy, p_dx, p_dy, _p_view = self._current_proc_pose()
            act_rot += p_rot
            act_sx += p_sx
            act_sy += p_sy
            act_dx += p_dx
            act_dy += p_dy
        sq_x, sq_y = self._squash_amount()
        scale = breath
        # 转身：横向压扁 + 轻微下蹲 + 结束小跳
        t_sx, t_sy, t_hop = self._turn_scale()
        sx = (1 + act_sx - sq_x) * t_sx
        sy = (1 + act_sy + sq_y) * t_sy
        if t_hop:
            act_dy += t_hop
        return {
            "cx": cx, "sway": sway, "bob": bob, "jump": jump,
            "scale": scale, "sx": sx, "sy": sy,
            "act_rot": act_rot, "act_dx": act_dx, "act_dy": act_dy,
            # 转身明暗系数（1=正常，越小越暗）
            "shade_amt": self._turn_shade(),
        }

    def _action_deform(self):
        """按当前动作算出 (rot, sx, sy, dx, dy) 变形量。

        代码变形幅度 = ACTION_STYLE × 强度（默认 1.0，已整体放大约 2 倍）。
        """
        act_rot = act_sx = act_sy = act_dx = act_dy = 0.0
        temp = self.action if self.action_t > 0 else None
        if temp is None and self.chain_action is not None:
            temp = self.chain_action
        prog = self._temp_progress() if self.action_t > 0 else (
            max(0.0, min(1.0, self.chain_elapsed / max(0.001, self.chain_dur)))
            if self.chain_action else 0.0)

        AS = ACTION_STYLE
        ak = self._action_strength()
        if temp in ("sway",):
            act_rot = math.sin(prog * math.pi * 2) * AS["sway_deg"] * ak * (1 - prog)
        elif temp == "stretch":
            w = math.sin(prog * math.pi)
            act_sy = AS["stretch_sy"] * ak * w
            act_sx = AS["stretch_sx"] * ak * w
            act_rot = -1.6 * ak * w
        elif temp == "pat":
            act_rot = math.sin(prog * math.pi * 2) * AS["pat_rot"] * ak * (1 - prog)
            act_sy = AS["pat_sy"] * ak * abs(math.sin(prog * math.pi * 2)) * (1 - prog)
        elif temp == "poke":
            act_sx = AS["poke_sx"] * ak * math.sin(prog * math.pi)
            act_dx = math.sin(prog * math.pi * 9) * AS["poke_dx"] * ak * (1 - prog)
        elif temp == "stroke":
            act_rot = math.sin(prog * math.pi * 3) * AS["stroke_rot"] * ak * (1 - prog)
            act_dx = math.sin(prog * math.pi * 3) * AS["stroke_dx"] * ak * (1 - prog)
        elif temp == "idle_breath":
            act_sy = AS["breath_amp"] * ak * math.sin(prog * math.pi * 2)
        elif temp == "idle_stretch":
            w = math.sin(prog * math.pi)
            act_sy = AS["stretch_sy"] * ak * w
            act_sx = AS["stretch_sx"] * ak * w
            act_rot = -1.6 * ak * w
        elif temp == "idle_yawn":
            # 打哈欠：小幅拉伸 + 微后仰 + 轻微下沉
            w = math.sin(prog * math.pi)
            act_sy = AS["yawn_sy"] * ak * w
            act_sx = AS["stretch_sx"] * 0.5 * ak * w
            act_rot = AS["yawn_rot"] * ak * w
            act_dy = 2.0 * ak * w
        elif temp == "idle_rubeye":
            # 揉眼睛：小幅左右摆 + 快速抖动（收敛）
            act_dx = math.sin(prog * math.pi * 10) * 2.6 * ak * (1 - prog)
            act_rot = math.sin(prog * math.pi * 5) * 3.5 * ak * (1 - prog)
        elif temp in ("idle_sit", "idle_lie"):
            # 坐下 / 趴着：压低 + 横向变宽（重心下沉）。
            # 必须用完整的 0→1→0 曲线，否则动作结束时回不到常态，
            # 看起来会像"越来越胖"（旧版 sin(prog*π*0.5) 全程单调）。
            key = "sit" if temp == "idle_sit" else "lie"
            w = math.sin(prog * math.pi)      # 0 → 1 → 0
            w = w ** 0.75                     # 稍早到达峰值，停留更久
            act_sy = AS[key + "_sy"] * ak * w
            act_sx = AS[key + "_sx"] * ak * w
        elif temp == "idle_sleep":
            # 睡觉：持续压低 + 明显的慢呼吸起伏（睡着也要看得出在呼吸）
            act_sy = (AS["sleep_sy"] * ak
                      + 0.028 * ak * math.sin(prog * math.pi * 4))
            act_sx = AS["sleep_sx"] * ak + 0.012 * ak * math.sin(prog * math.pi * 4)
        elif temp in TURN_DIRS:
            act_rot = math.sin(prog * math.pi) * AS["turn_rot"] * ak
        elif temp in ("walk", "hop"):
            act_dy = -abs(math.sin(prog * math.pi * 2)) * AS["walk_dy"] * ak
        elif temp == "happy_jump":
            act_dy = -abs(math.sin(prog * math.pi * 2)) * AS["jump_dy"] * ak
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
            # 提醒：跳两下（abs(sin*2pi*2) 两段）+ 轻微抖动
            act_dy = -abs(math.sin(prog * math.pi * 2)) * AS["jump_dy"] * ak
            act_dx = math.sin(prog * math.pi * 12) * 3.2 * ak * (1 - prog)
            act_rot = math.sin(prog * math.pi * 6) * 2.5 * ak * (1 - prog)
        return act_rot, act_sx, act_sy, act_dx, act_dy

    def _draw_character_frame(self, p, ctx):
        """按「帧序列优先 / 三视图交叉淡入 / 单帧」三种情况绘制角色。"""
        cx, scale, sx, sy = ctx["cx"], ctx["scale"], ctx["sx"], ctx["sy"]
        act_rot, act_dx = ctx["act_rot"], ctx["act_dx"]
        sway, bob, jump = ctx["sway"], ctx["bob"], ctx["jump"]
        act_dy, shade_amt = ctx["act_dy"], ctx["shade_amt"]

        def _place(pix):
            """算出该 pixmap 的 (dx, dy, pw, ph)，脚底线为基准。"""
            ph = pix.height() * scale * sy
            pw = pix.width() * scale * sx
            # 脚底线为基准：无论缩放/镜像，脚底都贴着同一条线
            feet = BUBBLE_H + MARGIN + self.cur_h
            dx = cx - pw / 2 + act_dx
            dy = feet - ph + jump + bob + act_dy
            return dx, dy, pw, ph, feet

        def _transform(pix, dx, dy, pw, ph, feet, facing, opacity):
            """统一的对齐 / 镜像 / 旋转 / 明暗。"""
            p.save()
            p.setOpacity(opacity)
            p.translate(cx, feet)
            p.rotate(sway + act_rot + getattr(self, "_smash_spin", 0.0))
            p.translate(-cx, -feet)
            if facing < 0:
                # 以中轴镜像，脚底坐标不变
                p.translate(cx, 0)
                p.scale(-1, 1)
                p.translate(-cx, 0)
            p.drawPixmap(QRectF(dx, dy, pw, ph), pix,
                         QRectF(0, 0, pix.width(), pix.height()))
            # 转身最窄处叠一层暗色（模拟侧面受光），让朝向切换更不明显
            if shade_amt < 0.999:
                p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
                p.fillRect(QRectF(dx, dy, pw, ph),
                           QColor(20, 24, 40, int(255 * (1.0 - shade_amt))))
            p.restore()

        def draw_pix(pix, facing, opacity):
            """按脚底线绘制任意 pixmap（帧动画与三视图共用同一套对齐/镜像）。"""
            if pix is None or pix.isNull():
                return
            dx, dy, pw, ph, feet = _place(pix)
            _transform(pix, dx, dy, pw, ph, feet, facing, opacity)

        def draw_one(key, opacity, dir_key=None):
            if key is None:
                return
            name, h, facing = key
            pix = self.sprites.get((name, h))
            if pix is None or pix.isNull():
                return
            dx, dy, pw, ph, feet = _place(pix)
            _transform(pix, dx, dy, pw, ph, feet, facing, opacity)

        cur_key = self._sprite_key()
        # 朝向/动作切换：150ms 交叉淡入（减少动效时直接切）
        fade = self.cross_t if self.cross_t > 0 else 0.0
        if not self._anim_enabled():
            fade = 0.0

        # 帧序列动画优先；没有帧（或朝向不匹配）才回到三视图 + 代码变形
        frame_pix = self._current_frame_pix() if self._frame_anim_active() else None
        if frame_pix is not None:
            spec = self._frame_spec(self._frame_action) or {}
            face = self._frame_facing(spec)
            mirror = -1 if (face == "side" and self.facing < 0) else 1
            draw_pix(frame_pix, mirror, 1.0)
        elif fade > 0 and self.prev_key is not None:
            draw_one(self.prev_key, fade)
            draw_one(cur_key, 1.0 - fade)
        else:
            draw_one(cur_key, 1.0)

    def _sprite_key(self):
        # 程序化动作（如转圈圈 spin_360）优先指定三视图朝向，不受 still 模式限制
        if hasattr(self, "_current_proc_pose"):
            _v = self._current_proc_pose()[5]
            if _v is not None:
                return (_v[0], self.cur_h, _v[1])
        # 「原地待着」只用正面：不显示侧面/背面，也不镜像
        if self.mode == "still":
            return ("正面", self.cur_h, 1)
        name = {"left": "侧面", "right": "侧面", "up": "背面", "down": "正面"}[self.dir]
        return (name, self.cur_h, self.facing if self.dir in ("left", "right") else 1)

# ---------- 转向 ----------
    def _turn_strength(self):
        v = self.app.cfg.get("turn_strength")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return max(0.0, min(1.0, float(v)))
        return TURN_STRENGTH_DEFAULT

    def _action_strength(self):
        v = self.app.cfg.get("action_strength")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return max(0.0, min(1.0, float(v)))
        return ACTION_STRENGTH_DEFAULT

    def _turn_progress(self):
        """0→1 的转身进度；不在转身中返回 None。"""
        if self._turn_t <= 0:
            return None
        total = max(0.001, self._turn_total)
        return max(0.0, min(1.0, 1.0 - self._turn_t / total))

    def _turn_phase(self, prog):
        """把转身进度映射成「压扁阶段」的 0→1→0 三角波。

        中间留一段极窄的停留（edge_hold），让朝向切换发生在最窄处、最不可见。
        """
        st = TURN_STYLE
        hold = max(0.0, min(0.4, st["edge_hold"]))
        first = 0.5 - hold / 2.0
        last = 0.5 + hold / 2.0
        if prog <= first:
            return prog / max(1e-6, first)
        if prog < last:
            return 1.0
        return max(0.0, (1.0 - prog) / max(1e-6, 1.0 - last))

    def _turn_scale(self):
        """转身时的横向压缩 / 纵向体积补偿 / 下蹲 / 小跳。

        返回 (sx, sy, hop)。压得越扁，纵向略微拉长（体积守恒感），
        比纯 scale(sx,1) 更像 3D 翻转而不是被压路机压扁。
        """
        prog = self._turn_progress()
        if prog is None:
            return 1.0, 1.0, 0.0
        if not self._anim_enabled():
            return 1.0, 1.0, 0.0
        st = TURN_STYLE
        k = self._turn_strength()
        phase = self._turn_phase(prog)          # 0 → 1 → 0
        narrow = phase ** 0.85                  # 缓动：起步快、到底缓
        # 横向：1 → squash_x → 1
        sx = 1.0 - (1.0 - st["squash_x"]) * k * narrow
        # 纵向体积补偿：只在「真正被压扁」时才轻微拉长（narrow 越大越扁）
        # 起点 narrow=0 时不做补偿，保证第一帧和常态一致
        stretch = narrow * st["volume_keep"] * k
        sy = 1.0 + stretch - st["crouch"] * k * narrow
        # 展开阶段的过冲回弹（只在后半段、且幅度很小）
        if prog > 0.5:
            t = (prog - 0.5) / 0.5
            over = math.sin(t * math.pi) * st["overshoot"] * k
            sx += over * (1.0 - t)
            sy += over * 0.35 * (1.0 - t)
        # 宽度补偿：切换后立刻按比例修正，随展开**平滑**淡出到 1.0
        # 用 (1-t)^2 让补偿在刚切换时保持足量，避免"先缩回去再长"的抖动
        if prog > 0.5 and getattr(self, "_turn_w_comp", 1.0) != 1.0:
            t = (prog - 0.5) / 0.5
            comp = 1.0 + (self._turn_w_comp - 1.0) * ((1.0 - t) ** 2)
            sx *= comp
        # 结束小跳
        hop = 0.0
        if prog > 0.62:
            t = (prog - 0.62) / 0.38
            hop = -abs(math.sin(t * math.pi)) * st["hop"] * k
        return sx, sy, hop

    def _turn_shade(self):
        """转身最窄处的明暗系数（0~1，1=不变暗），模拟侧面受光。"""
        prog = self._turn_progress()
        if prog is None or not self._anim_enabled():
            return 1.0
        st = TURN_STYLE
        narrow = self._turn_phase(prog) ** 0.85
        return 1.0 - st["shade"] * self._turn_strength() * narrow

    def _sprite_content_w(self, key):
        """某张精灵图的不透明内容宽度（用于转身时的宽度补偿）。"""
        try:
            name, h, _facing = key
            pix = self.sprites.get((name, h))
            if pix is None or pix.isNull():
                return 0
            return pix.width()
        except Exception:
            return 0

    def _turn_mid_swap(self):
        """在最窄处切换朝向图（只切一次）。

        正/侧面内容宽度不同（178 vs 156），直接切会看到一下"缩了一下"。
        这里记下宽度比，在绘制时乘一个补偿系数，让切换瞬间总宽度连续。
        """
        if self._turn_swapped:
            return
        self._turn_swapped = True
        before_key = self._sprite_key()
        self.prev_key = before_key
        self.dir = self._turn_target_dir
        if self._turn_target_facing is not None:
            self.facing = self._turn_target_facing
        # 切换瞬间给一个极短的交叉淡化（正常 150ms 的一半），
        # 让两套图在最窄处叠化，而不是硬切（硬切时单帧差异会到 0.62）
        self.cross_t = 0.55 if self._anim_enabled() else 0.0
        # 宽度补偿：切换后按 旧宽/新宽 放大，抵消两套图的宽度差
        w_old = self._sprite_content_w(before_key)
        w_new = self._sprite_content_w(self._sprite_key())
        if w_old > 0 and w_new > 0 and w_new != w_old:
            self._turn_w_comp = max(0.75, min(1.35, float(w_old) / float(w_new)))
        else:
            self._turn_w_comp = 1.0

    def _start_turn(self, target_dir, target_facing=None, line_chance=None):
        """开始一次 350ms 转身过程（代码转向）。"""
        if target_dir == self.dir and (target_facing is None or target_facing == self.facing):
            return False
        st = TURN_STYLE
        self._turn_target_dir = target_dir
        self._turn_target_facing = target_facing
        self._turn_total = max(0.12, st["duration_ms"] / 1000.0)
        self._turn_t = self._turn_total
        self._turn_swapped = False
        # 30% 概率冒一句，且不与上一句重复
        # 提醒回位期间不冒（否则会把「知道了」的短回话盖掉）
        chance = st["line_chance"] if line_chance is None else line_chance
        if getattr(self, "_suppress_turn_lines", False) or not self._is_autonomous_speaker():
            chance = 0.0
        if random.random() < chance:
            choices = [l for l in st["lines"] if l != self.last_line] or st["lines"]
            self.say(random.choice(choices))
        log("[转向] %s → %s" % (self.dir, target_dir))
        return True

    def _step_turn(self, dt):
        """推进转身过程；过半时切换朝向图。"""
        if self._turn_t <= 0:
            return
        self._turn_t = max(0.0, self._turn_t - dt)
        prog = 1.0 - self._turn_t / max(0.001, self._turn_total)
        if prog >= 0.5:
            self._turn_mid_swap()
        if self._turn_t == 0:
            self._turn_swapped = False
            self._turn_w_comp = 1.0

    def _turn_interrupt(self, transition=True):
        """被打断（拖拽/点击/甩抛）：立即切到目标朝向，不等动画。"""
        if self._turn_t <= 0 and self._turn_frame_action is None:
            return
        if transition:
            self._begin_action_transition()
        if self._turn_frame_action is not None:
            if self._turn_target_dir:
                self.dir = self._turn_target_dir
            if self._turn_target_facing is not None:
                self.facing = self._turn_target_facing
            self._stop_turn_frame_anim()
            self._stop_frame_anim(transition=False)
        else:
            self._turn_mid_swap()
        self.cross_t = 0.0
        self._turn_t = 0.0
        self._turn_swapped = False
        self._turn_w_comp = 1.0
        self._turn_target_dir = None
        self._turn_target_facing = None

    # ---------- 转向帧动画 ----------
    @staticmethod
    def _facing_of_dir(d, mode=None):
        if mode == "still":
            return "front"
        return {"down": "front", "left": "side", "right": "side", "up": "back"}[d]

    def _find_turn_frame_action(self, from_face, to_face, reverse_wanted):
        """按命名约定找匹配的转向帧动作：turn_<from>_<to>，支持 reverse。"""
        a = "turn_%s_%s" % (from_face, to_face)
        b = "turn_%s_%s" % (to_face, from_face)
        for name in (a, b):
            spec = ACTIONS.get(name)
            if not spec:
                continue
            if not frame_anim_spec(name):
                continue
            spec_rev = bool(spec.get("reverse", False))
            # 方向相反时要求 reverse 恰好互补
            if name == a and spec_rev == reverse_wanted:
                return name, False
            if name == b and spec_rev != reverse_wanted:
                return name, True
        return None, False

    def _start_turn_frame_anim(self, name, mirror):
        """播放转向帧动画；成功返回 True。"""
        frames = self._frame_list(name)
        if not frames:
            return False
        self._begin_action_transition()
        spec = ACTIONS.get(name) or {}
        try:
            fps = max(1.0, float(spec.get("fps") or FRAME_ANIM_FPS_DEFAULT))
        except Exception:
            fps = FRAME_ANIM_FPS_DEFAULT
        self._turn_frame_action = name
        self._turn_frame_mirror = bool(mirror)
        self._frame_action = name
        self._frame_index = 0
        self._frame_elapsed = 0.0
        self._frame_fps = fps
        self._frame_loop = False        # 转向动画只播一次
        self._frame_hold = True
        return True

    def _stop_turn_frame_anim(self):
        self._turn_frame_action = None
        self._turn_frame_mirror = False

    def _turn_frame_active(self):
        return self._turn_frame_action is not None

    def _finish_turn_frame(self):
        """转向帧播完：切到目标朝向并停止帧动画（无缝接静态图）。"""
        self._begin_action_transition()
        self._stop_turn_frame_anim()
        self._stop_frame_anim(transition=False)
        if self._turn_target_dir and self._turn_target_dir != self.dir:
            self.prev_key = self._sprite_key()
            self.dir = self._turn_target_dir
            if self._turn_target_facing is not None:
                self.facing = self._turn_target_facing
            self.cross_t = 0.0
        self._turn_target_dir = None

    def _set_dir(self, d, facing=None, animate=True):
        """改朝向。animate=True 时走 350ms 转身过程（有转向帧则播帧）。

        物理/移动等需要立刻生效的场景传 animate=False。
        """
        if d == self.dir and (facing is None or facing == self.facing):
            return
        if not animate:
            self._turn_interrupt()
            if d != self.dir:
                self.prev_key = self._sprite_key()
                self.cross_t = 1.0 if self._anim_enabled() else 0.0
                self.dir = d
            if facing is not None:
                self.facing = facing
            return
        # 先尝试转向帧动画
        from_face = self._facing_of_dir(self.dir, self.mode)
        to_face = self._facing_of_dir(d, self.mode)
        reverse_wanted = (d in ("left",) or (self.dir == "right" and d == "left"))
        if from_face != to_face:
            name, mirror = self._find_turn_frame_action(from_face, to_face, reverse_wanted)
            if name and self._start_turn_frame_anim(name, mirror):
                # 帧动画负责整段过渡；朝向在播完后切换
                self._turn_target_dir = d
                self._turn_target_facing = facing
                self._turn_total = 0.0
                self._turn_t = 0.0
                self._turn_swapped = False
                return
        # 回退代码转身
        self._start_turn(d, facing)

