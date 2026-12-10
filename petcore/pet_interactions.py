# -*- coding: utf-8 -*-
"""桌宠扩展交互 Mixin：自定义动作槽位选择、分部位触摸、拖文件喂她、贴边探头与趴窗口。"""
import ctypes
import logging
import math
import os
import random

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication


def compute_perch_target(
    win_rect,
    pet_w: int,
    pet_h: int,
    screen_rect,
    bubble_h: int = 0,
    foot_pad: int = 14,
):
    """根据前台窗口逻辑坐标 (l, t, r, b) 与屏幕可用区 (sl, st, sr, sb) 计算趴窗目标 (tx, ty)。

    优先级（保证非全屏内屏始终趴在窗口外面，绝不进入窗口内部遮挡内容）：
    1. 窗口上方有足够空间 → 坐在窗口顶边外侧。
    2. 窗口靠顶但右侧外面有空间 → 贴在窗口右侧外面（不进内屏）。
    3. 窗口靠顶且右侧满，但左侧外面有空间 → 贴在窗口左侧外面（不进内屏）。
    4. 窗口下方外面有空间 → 贴在窗口底边外侧。
    5. 真正全屏 / 最大化（四周外面都放不下）→ 落到右上角标题栏下方安全区。
    """
    wl, wt, wr, wb = win_rect
    sl, st, sr, sb = screen_rect
    w_width = wr - wl
    w_height = wb - wt
    if w_width < max(220, int(pet_w * 0.9)) or w_height < 140:
        return None
    bh = max(0, int(bubble_h))
    sprite_h = max(80, pet_h - bh)

    # 1) 顶边外侧空间足够 → 坐在窗口顶边上
    if wt - st >= int(sprite_h * 0.55):
        tx = max(sl, min(sr - pet_w, wr - pet_w - 44))
        ty = wt - pet_h + foot_pad
    # 2) 右侧外面空间足够 → 趴在内屏右侧外面，绝不进入内屏
    elif sr - wr >= pet_w - 8:
        tx = min(sr - pet_w, wr + 6)
        ty = wt + 44 - bh
    # 3) 左侧外面空间足够 → 趴在内屏左侧外面，绝不进入内屏
    elif wl - sl >= pet_w - 8:
        tx = max(sl, wl - pet_w - 6)
        ty = wt + 44 - bh
    # 4) 底边外侧空间足够 → 趴在内屏下方外面
    elif sb - wb >= int(sprite_h * 0.65):
        tx = max(sl, min(sr - pet_w, wr - pet_w - 44))
        ty = wb - bh + 4
    # 5) 真全屏 / 最大化窗口（四周外面均无空间）→ 落到右上角安全区
    else:
        tx = max(sl, min(sr - pet_w, wr - pet_w - 24))
        ty = max(st, wt + 44 - bh)

    ty = max(st - bh, min(sb - pet_h, ty))
    return int(tx), int(ty)


class PetInteractionMixin:
    """挂接在 PetWindow 上的轻量交互域，保持 pet_window.py 体积可控。"""

    def _init_desktop_behaviors(self):
        """初始化趴活动窗口低频定时器与情绪粒子系统（桌宠始终完整留在屏内）。"""
        from petcore.pet_particles import EmotionParticleSystem
        self._perch_active = False
        self._perch_manual_hold_rect = None
        self._perch_target = None
        self._perch_fx = None
        self._perch_fy = None
        self._particles = EmotionParticleSystem()
        self._ambient_particle_cd = 0.0
        self._perch_timer = QTimer(self)
        self._perch_timer.setInterval(200)
        self._perch_timer.timeout.connect(self._tick_perch)
        if self.perch_enabled() and os.environ.get("DFY_TEST_MODE") != "1":
            self._perch_active = True
            self._perch_timer.start()
            QTimer.singleShot(250, self._tick_perch)

    # ---- 整套服装换装（outfits） ----
    def current_outfit_id(self) -> str:
        try:
            from petcore import outfits as _OF
            return str(self.app.cfg.get("pet_outfit") or _OF.DEFAULT_OUTFIT_ID)
        except Exception:
            return "default"

    def set_outfit(self, outfit_id: str) -> bool:
        """一键整套换装：持久化配置、重载三视图、清理跨衣穿帮帧并给反馈。"""
        try:
            from petcore import consts as _C, outfits as _OF
            info = _OF.find_outfit(_C.SPRITE_DIR, outfit_id)
            oid = info["id"]
            self.app.cfg["pet_outfit"] = oid
            if hasattr(self.app, "save_cfg"):
                self.app.save_cfg()
            self._stop_frame_anim(transition=False)
            self._clear_action_transition()
            self._load_sprites()
            self.prev_key = None
            self.cross_t = 0.0
            self.update()
            self.emit_emotion_particles("star", count=5)
            lines = info.get("lines") or [f"换上「{info['label']}」啦，好看吗？"]
            self.say(random.choice(lines))
            self._pet_runtime["log"]("[换装] 切换套装：%s (%s)" % (info["label"], oid))
            return True
        except Exception as ex:
            self._pet_runtime["log"]("[换装] 切换失败: %s" % ex, logging.WARNING)
            return False

    def open_outfits_dir(self):
        """在资源管理器打开 sprites/outfits/，方便直接放入整套现成衣服。"""
        try:
            from PySide6.QtCore import QUrl as _QUrl
            from PySide6.QtGui import QDesktopServices as _QDS
            from petcore import consts as _C, outfits as _OF
            odir = _OF.outfits_dir_for(_C.SPRITE_DIR)
            os.makedirs(odir, exist_ok=True)
            _QDS.openUrl(_QUrl.fromLocalFile(odir))
        except Exception:
            pass

    def emit_emotion_particles(self, kind: str, count: int = 4):
        """在桌宠头顶/肩旁发射情绪粒子（heart / star / note / zzz）。"""
        ps = getattr(self, "_particles", None)
        if ps is None:
            return
        bh = int(self._bubble_area_h()) if hasattr(self, "_bubble_area_h") else 80
        cx = self.width() * 0.5
        cy = bh + max(18.0, getattr(self, "cur_h", 200) * 0.22)
        ps.emit(kind, cx, cy, count=count)

    def _step_emotion_particles(self, dt: float):
        """步进粒子，并在播歌 / 睡觉态下周期性缓缓飘出音符或 Zzz。"""
        ps = getattr(self, "_particles", None)
        if ps is None:
            return
        ps.step(dt)
        self._ambient_particle_cd = max(0.0, getattr(self, "_ambient_particle_cd", 0.0) - dt)
        if self._ambient_particle_cd > 0.0:
            return
        isl = getattr(self.app, "_island", None)
        mp = getattr(getattr(isl, "window", None), "music_page", None)
        if mp is not None and getattr(mp, "_playing", False):
            self.emit_emotion_particles("note", count=1)
            self._ambient_particle_cd = 1.1
        elif getattr(self, "_idle_stage", "normal") == "sleep":
            self.emit_emotion_particles("zzz", count=1)
            self._ambient_particle_cd = 1.4

    def _paint_emotion_particles(self, painter):
        ps = getattr(self, "_particles", None)
        if ps is not None and ps.particles:
            ps.paint(painter)

    def perch_enabled(self) -> bool:
        try:
            return bool(self.app.cfg.get("pet_perch_enabled", False))
        except Exception:
            return False

    def set_perch_enabled(self, on: bool):
        on = bool(on)
        try:
            self.app.cfg["pet_perch_enabled"] = on
            if hasattr(self.app, "save_cfg"):
                self.app.save_cfg()
        except Exception:
            pass
        if on:
            self._perch_manual_hold_rect = None
            if os.environ.get("DFY_TEST_MODE") != "1":
                self._perch_timer.start()
            self._perch_active = True
            act, clines = self._pick_slot_anim("perch", ("perch_sit", "idle_squat"))
            if act:
                self._play_temp(act, total=10.0)
            self.say(random.choice(clines) if clines else "好呀，我趴在你窗口上看你忙～")
            QTimer.singleShot(80, self._tick_perch)
        else:
            self._perch_timer.stop()
            self._perch_active = False
            self._perch_manual_hold_rect = None
            self._perch_target = None
            self._perch_fx = None
            self._perch_fy = None
            self.say("那我先下来自由活动啦。")

    def _on_perch_manual_drag_end(self):
        """用户在趴窗模式下手动拖动松手：暂不硬拉回原位，直到切换或移动前台窗口。"""
        if not self.perch_enabled():
            return
        self._perch_manual_hold_rect = self._foreground_win_rect() or ()
        self._perch_active = False
        self._perch_target = None
        self._perch_fx = None
        self._perch_fy = None

    # ---- 专用素材贴边探头（不裁切窗口位置，仅切换专用扒边动画） ----
    def _maybe_play_edge_peek_anim(self):
        """拖到屏幕左/右边缘松手时，若存在专用扒边素材则切换探头动画（窗口始终完整在屏内）。"""
        if self.perch_enabled():
            return False
        geo = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        side = None
        if self.x() <= geo.left() + 12:
            side = "left"
        elif self.x() + self.width() >= geo.right() - 12:
            side = "right"
        if not side:
            return False
        act = "edge_peek_left" if side == "left" else "edge_peek_right"
        if not self._frame_list(act):
            return False
        # 紧贴边界但 100% 完整在屏幕内，绝不截出屏外
        tx = geo.left() if side == "left" else (geo.right() - self.width())
        self.move(tx, self.y())
        self._body_state()
        self._play_temp(act, total=8.0)
        try:
            from petcore import custom_actions as _CA
            lines = _CA.custom_lines(act)
            if lines:
                self.say(random.choice(lines))
        except Exception:
            pass
        return True

    # ---- 趴活动窗口顶栏 ----
    def _foreground_win_rect(self):
        """取前台外部窗口矩形 (l, t, r, b)；忽略自身进程和桌面窗口。"""
        try:
            u32 = ctypes.windll.user32
            hwnd = u32.GetForegroundWindow()
            if not hwnd or not u32.IsWindowVisible(hwnd):
                return None
            pid = ctypes.c_ulong(0)
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == os.getpid():
                return None
            cls = ctypes.create_unicode_buffer(64)
            u32.GetClassNameW(hwnd, cls, 64)
            if cls.value in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
                return None
            rect = ctypes.wintypes.RECT() if hasattr(ctypes, "wintypes") else None
            if rect is None:
                import ctypes.wintypes as _wt
                rect = _wt.RECT()
            if not u32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return None
            scr = self.screen() or QApplication.primaryScreen()
            dpr = max(1.0, float(scr.devicePixelRatio() if scr is not None else 1.0))
            return (
                int(round(rect.left / dpr)),
                int(round(rect.top / dpr)),
                int(round(rect.right / dpr)),
                int(round(rect.bottom / dpr)),
            )
        except Exception:
            return None

    def _tick_perch(self):
        if not self.perch_enabled() or getattr(self, "dragging", False) or not self.isVisible():
            return
        # 甩抛物理运动期间绝不抢坐标，避免与重力/反弹拉扯抽搐
        body = getattr(self, "body", None)
        if body is not None and getattr(body, "active", False):
            return
        wrect = self._foreground_win_rect()
        if not wrect:
            self._perch_active = False
            return
        hold = getattr(self, "_perch_manual_hold_rect", None)
        if hold is not None:
            if len(hold) == 4 and all(abs(wrect[i] - hold[i]) <= 8 for i in range(4)):
                return
            self._perch_manual_hold_rect = None
        geo = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        bh = int(self._bubble_area_h()) if hasattr(self, "_bubble_area_h") else 0
        target = compute_perch_target(
            wrect, self.width(), self.height(),
            (geo.left(), geo.top(), geo.right(), geo.bottom()),
            bubble_h=bh,
        )
        if target is None:
            self._perch_active = False
            self._perch_target = None
            return
        self._perch_target = target
        self._step_perch_motion(0.032)
        if not self._perch_active:
            self._perch_active = True
            # 仅在刚进入趴窗且当前无其他动作/连招时，播一次默认趴窗姿态，不抢占其他动作
            if not getattr(self, "action", None) and getattr(self, "_combo", None) is None:
                act, _cl = self._pick_slot_anim("perch", ("perch_sit", "idle_squat"))
                if act:
                    self._play_temp(act, total=10.0)

    def _step_perch_motion(self, dt: float):
        """在主渲染循环中以 60 FPS 指数缓动平滑追随 _perch_target，消除 350ms 跳帧卡顿。"""
        target = getattr(self, "_perch_target", None)
        if target is None or not self.perch_enabled() or getattr(self, "dragging", False):
            return
        body = getattr(self, "body", None)
        if body is not None and getattr(body, "active", False):
            return
        tx, ty = float(target[0]), float(target[1])
        cx, cy = float(self.x()), float(self.y())
        fx = getattr(self, "_perch_fx", None)
        fy = getattr(self, "_perch_fy", None)
        if fx is None or fy is None or abs(fx - cx) > 3.0 or abs(fy - cy) > 3.0:
            fx, fy = cx, cy
        dx, dy = tx - fx, ty - fy
        dist = math.hypot(dx, dy)
        if dist <= 1.0:
            self._perch_fx, self._perch_fy = tx, ty
            if int(round(tx)) != self.x() or int(round(ty)) != self.y():
                self.target = None
                self.move(int(round(tx)), int(round(ty)))
                self._body_state()
            return
        alpha = 1.0 - math.exp(-11.0 * max(0.008, min(0.08, float(dt))))
        fx += dx * alpha
        fy += dy * alpha
        self._perch_fx, self._perch_fy = fx, fy
        nx, ny = int(round(fx)), int(round(fy))
        if nx != self.x() or ny != self.y():
            self.target = None
            self.move(nx, ny)
            self._body_state()

    # ---- 分部位槽位与拖文件 ----
    def _pick_slot_anim(self, slot, fallback):
        """从自定义槽位优先挑一个有帧序列的动作；返回 (action_name, custom_lines)。"""
        try:
            from petcore import custom_actions as _CA
            cands = _CA.slot_actions(slot, fallback)
            avail = [a for a in cands if self._frame_list(a)]
            if avail:
                chosen = random.choice(avail)
                return chosen, _CA.custom_lines(chosen)
        except Exception:
            pass
        return "", []

    def _try_belly_click(self):
        """腹部点击优先触发挠痒痒 / 傲娇槽位（支持 custom_actions.json 扩展）。"""
        if getattr(self, "_last_click_zone", None) != "body":
            return False
        b_act, b_lines = self._pick_slot_anim("poke_belly", ("tickle", "tsundere"))
        if not b_act:
            return False
        self.last_click_action = b_act
        cr = self._pet_runtime.get("CLICK_RESPONSES") or {}
        dur = float((cr.get(b_act) or {}).get("duration", 3.2))
        self._play_temp(b_act, total=dur, squash=True)
        lines = b_lines or (cr.get(b_act) or {}).get("lines") or ["好痒呀，别戳肚子啦！"]
        self.say(random.choice(lines))
        self.app.chat_paused = False
        return True

    def dragEnterEvent(self, e):
        """支持把桌面图片/文件直接拖到桌宠身上，转交聊天窗口看图/解读。"""
        md = e.mimeData()
        if md is not None and md.hasUrls():
            if any(u.isLocalFile() and os.path.isfile(u.toLocalFile()) for u in md.urls()):
                e.acceptProposedAction()
                return
        e.ignore()

    def dropEvent(self, e):
        md = e.mimeData()
        if md is None or not md.hasUrls():
            e.ignore()
            return
        paths = [
            u.toLocalFile() for u in md.urls()
            if u.isLocalFile() and os.path.isfile(u.toLocalFile())
        ][:5]
        if not paths:
            e.ignore()
            return
        e.acceptProposedAction()
        self._handle_dropped_files(paths)

    def _handle_dropped_files(self, paths):
        """把拖到桌宠身上的文件交给聊天窗口附件区，并给一句可爱反馈。"""
        self.mark_interact()
        self._play_temp("happy_jump", total=2.2, squash=True)
        self.emit_emotion_particles("star", count=4)
        self.say("让我看看你拖了什么过来～")
        try:
            self.app._open_chat()
            cw = getattr(self.app, "chat_window", None)
            if cw is not None and hasattr(cw, "_add_attachment_path"):
                for p in paths:
                    cw._add_attachment_path(p)
                if hasattr(cw, "input"):
                    cw.input.setFocus()
            self._pet_runtime["log"]("[交互] 拖文件到桌宠：%d 个" % len(paths))
        except Exception as ex:
            self._pet_runtime["log"](
                "[交互] 处理拖入文件失败: %s" % ex, logging.WARNING)
