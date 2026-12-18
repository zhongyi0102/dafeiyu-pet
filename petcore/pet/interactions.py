# -*- coding: utf-8 -*-
"""桌宠扩展交互 Mixin：自定义动作槽位选择、分部位触摸、拖文件喂她、贴边探头与趴窗口。"""
import ctypes
import logging
import math
import os
import random

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication


PERCH_SIDES = ("auto", "top", "right", "left", "bottom")


def _perch_side_caps(win_rect, pet_w, pet_h, screen_rect, bubble_h=0):
    """返回窗口四条外边在屏内是否有足够空间放下桌宠。"""
    wl, wt, wr, wb = win_rect
    sl, st, sr, sb = screen_rect
    bh = max(0, int(bubble_h))
    sprite_h = max(80, pet_h - bh)
    return {
        "top": (wt - st) >= int(sprite_h * 0.55),
        "right": (sr - wr) >= (pet_w - 8),
        "left": (wl - sl) >= (pet_w - 8),
        "bottom": (sb - wb) >= int(sprite_h * 0.65),
    }


def compute_perch_pose(
    win_rect,
    pet_w: int,
    pet_h: int,
    screen_rect,
    bubble_h: int = 0,
    foot_pad: int = 14,
    prefer_side: str = "auto",
    ratio: float = -1.0,
    corner_offset=None,
    slot_idx: int = 0,
):
    """计算趴窗目标与方位 (tx, ty, side)，side ∈ {top, right, left, bottom, corner}。

    - 若 prefer_side 指定了 top/right/left/bottom 且该边外侧有空间，优先使用指定边；
    - 否则从可用外侧边按 slot_idx 环绕分配（单只时退化为 top → right → left → bottom → corner）；
    - 若 0.0 <= ratio <= 1.0，沿所选边按比例定位（0=左/上端，1=右/下端）；
    - 若处于全屏/最大化 (corner) 且提供了 corner_offset=(ox, oy)，按用户微调位置停靠。
    """
    wl, wt, wr, wb = win_rect
    sl, st, sr, sb = screen_rect
    if (wr - wl) < max(220, int(pet_w * 0.9)) or (wb - wt) < 140:
        return None
    bh = max(0, int(bubble_h))
    caps = _perch_side_caps(win_rect, pet_w, pet_h, screen_rect, bubble_h=bh)

    if prefer_side in ("top", "right", "left", "bottom") and caps[prefer_side]:
        side = prefer_side
    else:
        avail = [s for s in ("top", "right", "left", "bottom") if caps[s]]
        side = avail[max(0, int(slot_idx)) % len(avail)] if avail else "corner"

    has_ratio = (0.0 <= float(ratio) <= 1.0)
    r = max(0.0, min(1.0, float(ratio))) if has_ratio else 0.0

    if side in ("top", "bottom"):
        lo_x = max(sl, wl)
        hi_x = max(lo_x, min(sr - pet_w, wr - pet_w))
        tx = (lo_x + (hi_x - lo_x) * r) if has_ratio else max(sl, min(sr - pet_w, wr - pet_w - 44))
        ty = (wt - pet_h + foot_pad) if side == "top" else (wb - bh + 4)
    elif side in ("right", "left"):
        lo_y = max(st - bh, wt - bh)
        hi_y = max(lo_y, min(sb - pet_h, wb - pet_h))
        tx = min(sr - pet_w, wr + 6) if side == "right" else max(sl, wl - pet_w - 6)
        ty = (lo_y + (hi_y - lo_y) * r) if has_ratio else (wt + 48 - bh)
    else:
        if isinstance(corner_offset, (list, tuple)) and len(corner_offset) == 2:
            tx = max(sl, min(sr - pet_w, wr + float(corner_offset[0])))
            ty = max(st - bh, min(sb - pet_h, wt + float(corner_offset[1])))
        else:
            # 默认下移避开全屏窗口右上角最小化/关闭按钮区
            tx = max(sl, min(sr - pet_w, wr - pet_w - 24))
            ty = max(st + 52 - bh, wt + 56 - bh)

    ty = max(st - bh, min(sb - pet_h, ty))
    return int(round(tx)), int(round(ty)), side


def detect_perch_snap(pet_rect, win_rect, screen_rect, bubble_h: int = 0, foot_pad: int = 14, max_dist: int = 120):
    """松手时检测桌宠是否靠近某条可趴窗边（≤ max_dist px），命中返回 (side, ratio)，否则返回 None。"""
    px, py, pw, ph = pet_rect
    wl, wt, wr, wb = win_rect
    sl, st, sr, sb = screen_rect
    if (wr - wl) < max(220, int(pw * 0.9)) or (wb - wt) < 140:
        return None
    bh = max(0, int(bubble_h))
    caps = _perch_side_caps(win_rect, pw, ph, screen_rect, bubble_h=bh)

    pcx = px + pw * 0.5
    pcy = py + bh + max(40.0, (ph - bh) * 0.5)
    cands = []
    if caps["top"] and (wl - pw * 0.5 <= pcx <= wr + pw * 0.5):
        dist = abs((py + ph - foot_pad) - wt)
        lo_x, hi_x = max(sl, wl), max(max(sl, wl), min(sr - pw, wr - pw))
        ratio = (px - lo_x) / max(1.0, hi_x - lo_x)
        cands.append((dist, "top", max(0.0, min(1.0, ratio))))
    if caps["bottom"] and (wl - pw * 0.5 <= pcx <= wr + pw * 0.5):
        dist = abs((py + bh) - wb)
        lo_x, hi_x = max(sl, wl), max(max(sl, wl), min(sr - pw, wr - pw))
        ratio = (px - lo_x) / max(1.0, hi_x - lo_x)
        cands.append((dist, "bottom", max(0.0, min(1.0, ratio))))
    if caps["right"] and (wt - ph * 0.5 <= pcy <= wb + ph * 0.5):
        dist = abs(px - wr)
        lo_y, hi_y = max(st - bh, wt - bh), max(max(st - bh, wt - bh), min(sb - ph, wb - ph))
        ratio = (py - lo_y) / max(1.0, hi_y - lo_y)
        cands.append((dist, "right", max(0.0, min(1.0, ratio))))
    if caps["left"] and (wt - ph * 0.5 <= pcy <= wb + ph * 0.5):
        dist = abs((px + pw) - wl)
        lo_y, hi_y = max(st - bh, wt - bh), max(max(st - bh, wt - bh), min(sb - ph, wb - ph))
        ratio = (py - lo_y) / max(1.0, hi_y - lo_y)
        cands.append((dist, "left", max(0.0, min(1.0, ratio))))

    if not cands:
        return None
    dist, side, ratio = min(cands, key=lambda x: x[0])
    if dist <= max_dist:
        return side, round(ratio, 3)
    return None


def compute_perch_target(
    win_rect,
    pet_w: int,
    pet_h: int,
    screen_rect,
    bubble_h: int = 0,
    foot_pad: int = 14,
):
    """兼容旧签名：仅返回 (tx, ty) 或 None。"""
    pose = compute_perch_pose(
        win_rect, pet_w, pet_h, screen_rect, bubble_h=bubble_h, foot_pad=foot_pad)
    return (pose[0], pose[1]) if pose is not None else None


_AUTO_ROLE_NAMES = {
    "gemini": "Gemini 娘",
    "claude": "Claude 娘",
    "gpt": "GPT 娘",
    "dafeiyu": "大肥鱼",
}


def _auto_role_name_for_outfit(outfit_id: str) -> str:
    from petcore.pet.outfits import outfit_role
    return _AUTO_ROLE_NAMES.get(outfit_role(outfit_id), "")


def _is_auto_pet_name(name: str) -> bool:
    s = str(name or "").strip()
    return (not s) or s.startswith("小鱼") or (s in _AUTO_ROLE_NAMES.values())


class PetInteractionMixin:
    """挂接在 PetWindow 上的轻量交互域，保持 pet_window.py 体积可控。"""

    def _init_desktop_behaviors(self):
        """初始化趴活动窗口低频定时器与情绪粒子系统（桌宠始终完整留在屏内）。"""
        from petcore.pet.particles import EmotionParticleSystem
        self._perch_active = False
        self._perch_manual_hold_rect = None
        self._last_ext_wrect = None
        self._perch_target = None
        self._perch_side = None
        self._perch_fx = None
        self._perch_fy = None
        self._glide_target = None
        self._glide_fx = None
        self._glide_fy = None
        self._manual_place_until = 0.0
        self._particles = EmotionParticleSystem()
        self._ambient_particle_cd = 0.0
        self._proc_action = None
        self._proc_elapsed = 0.0
        self._proc_dur = 0.0
        self._proc_ambient_cd = random.uniform(14.0, 26.0)
        self._perch_timer = QTimer(self)
        self._perch_timer.setInterval(200)
        self._perch_timer.timeout.connect(self._tick_perch)
        if self.perch_enabled() and os.environ.get("DFY_TEST_MODE") != "1":
            self._perch_active = True
            self._perch_timer.start()
            QTimer.singleShot(250, self._tick_perch)

    # ---- 整套服装换装 & 双形态切换（outfits / form） ----
    def current_outfit_id(self) -> str:
        """优先读取本宠物独立 outfit，缺省时兼容旧顶层 pet_outfit（主宠）。"""
        try:
            from petcore.pet import outfits as _OF
            pet_cfg = getattr(self, "pet", None)
            if isinstance(pet_cfg, dict):
                own = str(pet_cfg.get("outfit") or "").strip()
                if own:
                    return own
            if getattr(self, "pet_id", "main") == "main":
                return str(self.app.cfg.get("pet_outfit") or _OF.DEFAULT_OUTFIT_ID)
            return _OF.DEFAULT_OUTFIT_ID
        except Exception:
            return "default"

    def current_form(self) -> str:
        """返回当前形态：chibi（Q 版）或 adult（成人版）。"""
        try:
            from petcore import consts as _C
            from petcore.pet import outfits as _OF
            return _OF.find_outfit(_C.SPRITE_DIR, self.current_outfit_id())["form"]
        except Exception:
            return "chibi"

    def toggle_form(self) -> bool:
        """在 Q 版与成人版之间一键变身。"""
        try:
            from petcore import consts as _C
            from petcore.pet import outfits as _OF
            mem = getattr(self, "_last_outfit_by_form", None)
            nxt = _OF.pick_toggle_form_outfit(_C.SPRITE_DIR, self.current_outfit_id(), mem)
            if nxt is None:
                self.say("衣橱里还没有另一个形态的套装哦，可以在设置里导入三视图～")
                return False
            return self.set_outfit(nxt["id"])
        except Exception:
            return False

    def set_outfit(self, outfit_id: str) -> bool:
        """一键整套换装/变身：单宠独立持久化、重载三视图、适配成人高度并防跨衣穿帮。"""
        try:
            from petcore import consts as _C
            from petcore.pet import outfits as _OF
            old_form = self.current_form()
            info = _OF.find_outfit(_C.SPRITE_DIR, outfit_id)
            oid = info["id"]
            new_form = info.get("form", _OF.FORM_CHIBI)
            mem = getattr(self, "_last_outfit_by_form", None)
            if not isinstance(mem, dict):
                mem = {}
                self._last_outfit_by_form = mem
            mem[new_form] = oid
            mem[(_OF.outfit_role(oid), new_form)] = oid
            if isinstance(getattr(self, "pet", None), dict):
                self.pet["outfit"] = oid
                # 非主宠若仍为系统默认/自动角色名，换装时同步更新为对应角色名（不覆盖用户自定义名）
                cur_nm = str(self.pet.get("name") or "").strip()
                if getattr(self, "pet_id", "main") != "main" and _is_auto_pet_name(cur_nm):
                    auto_nm = _auto_role_name_for_outfit(oid)
                    if auto_nm and auto_nm != cur_nm:
                        self.pet["name"] = auto_nm
                        if hasattr(self.app, "save_pet_changes"):
                            self.app.save_pet_changes(self.pet_id, {"name": auto_nm})
            if hasattr(self.app, "save_pet_changes") and getattr(self, "pet_id", None):
                self.app.save_pet_changes(self.pet_id, {"outfit": oid})
            if getattr(self, "pet_id", "main") == "main":
                self.app.cfg["pet_outfit"] = oid
                if hasattr(self.app, "save_cfg"):
                    self.app.save_cfg()
            self._stop_frame_anim(transition=False)
            self._clear_action_transition()
            self._load_sprites()
            if hasattr(self, "_clamp_into_work_area"):
                self._clamp_into_work_area()
            if hasattr(self, "_body_state"):
                self._body_state()
            self.prev_key = None
            self.cross_t = 0.0
            self.update()
            self.emit_emotion_particles("star", count=8 if new_form != old_form else 5)
            lines = info.get("lines") or [f"换上「{info['label']}」啦，好看吗？"]
            self.say(random.choice(lines))
            self._pet_runtime["log"]("[换装] %s 切换套装：%s (%s, %s)" % (
                getattr(self, "pet_id", "main"), info["label"], oid, new_form))
            return True
        except Exception as ex:
            self._pet_runtime["log"]("[换装] 切换失败: %s" % ex, logging.WARNING)
            return False

    def locate_highlight(self):
        """「找一下」：把这只宠物置顶显眼提示，发射爱心粒子并打招呼。"""
        try:
            if not self.isVisible():
                self.show()
            self.raise_()
            self.emit_emotion_particles("heart", count=6)
            nm = self.app.pet_name(self.pet_id) if hasattr(self.app, "pet_name") else getattr(self, "pet_id", "我")
            self.say(f"我在这儿呢～（{nm}）")
        except Exception:
            pass

    def open_outfits_dir(self):
        """在资源管理器打开 sprites/outfits/，方便直接放入整套现成衣服。"""
        try:
            from PySide6.QtCore import QUrl as _QUrl
            from PySide6.QtGui import QDesktopServices as _QDS
            from petcore import consts as _C
            from petcore.pet import outfits as _OF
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

    # ---- 全皮肤通用程序化动作（spin_360 / sway_dance / joy_bounce / shy_shrink / greet_nod） ----
    def play_proc_action(
        self, name: str, duration: float | None = None,
        particle: str | None = None, dir_sign: int = 1,
    ) -> bool:
        """播放全皮肤通用程序化动作（Q 版/成人版/Gemini/GPT/Claude 全支持）。"""
        from petcore import proc_actions as _PA
        spec = _PA.PROC_ACTIONS.get(name)
        if spec is None:
            return False
        if hasattr(self, "_stop_frame_anim"):
            self._stop_frame_anim(transition=False)
        self._proc_action = name
        self._proc_elapsed = 0.0
        self._proc_dur = max(0.4, float(duration if duration is not None else spec["duration"]))
        self._proc_dir_sign = -1 if int(dir_sign) < 0 else 1
        pkind = particle if particle is not None else spec.get("particle")
        if pkind:
            self.emit_emotion_particles(pkind, count=int(spec.get("count", 3)))
        self.update()
        return True

    def _is_music_playing(self) -> bool:
        isl = getattr(self.app, "_island", None)
        mp = getattr(getattr(isl, "window", None), "music_page", None)
        return bool(mp is not None and getattr(mp, "_playing", False))

    def _step_proc_action(self, dt: float):
        """推进程序化动作；被拖拽/甩抛/提醒打断时立刻清零防歪头；非默认套装空闲时自动轻播柔和动作。"""
        interrupted = (
            getattr(self, "dragging", False)
            or self._is_physics_busy(getattr(self, "body", None))
            or bool(getattr(self, "remind_text", "") and hasattr(self, "_remind_active") and self._remind_active())
        )
        if getattr(self, "_proc_action", None):
            if interrupted:
                self._proc_action = None
                self._proc_elapsed = 0.0
                self._proc_dur = 0.0
                return
            self._proc_elapsed = float(getattr(self, "_proc_elapsed", 0.0)) + dt
            if self._proc_elapsed >= float(getattr(self, "_proc_dur", 0.0)):
                self._proc_action = None
                self._proc_elapsed = 0.0
                self._proc_dur = 0.0
            return
        # 默认 Q 版已有丰富序列帧；非默认套装（成人版/四大 AI 娘）由程序化动作定期注入活力
        from petcore import proc_actions as _PA
        from petcore.pet import outfits as _OF
        if self.current_outfit_id() == _OF.DEFAULT_OUTFIT_ID:
            return
        if interrupted or getattr(self, "_idle_stage", "normal") == "sleep" or self._is_music_playing():
            return
        self._proc_ambient_cd = max(0.0, float(getattr(self, "_proc_ambient_cd", 20.0)) - dt)
        if self._proc_ambient_cd <= 0.0:
            self._proc_ambient_cd = random.uniform(18.0, 34.0)
            self.play_proc_action(random.choice(_PA.AMBIENT_PROC_POOL))

    def _current_proc_pose(self):
        """返回当前程序化姿态 (rot, sx, sy, dx, dy, view_override)。"""
        from petcore import proc_actions as _PA
        act = getattr(self, "_proc_action", None)
        strength = self._action_strength() if hasattr(self, "_action_strength") else 1.0
        if act:
            dur = max(0.001, float(getattr(self, "_proc_dur", 1.0)))
            prog = max(0.0, min(1.0, float(getattr(self, "_proc_elapsed", 0.0)) / dur))
            sign = int(getattr(self, "_proc_dir_sign", 1))
            return _PA.eval_proc_action(act, prog, strength=strength, dir_sign=sign)
        # 灵动岛播歌且未拖拽/未播帧动画时：使用统一全局时钟让全屏宠物同步节拍摇摆
        if self._is_music_playing() and not getattr(self, "dragging", False):
            if not (hasattr(self, "_frame_anim_active") and self._frame_anim_active()):
                import time as _time
                return _PA.eval_music_sway(_time.monotonic(), strength=strength)
        return 0.0, 0.0, 0.0, 0.0, 0.0, None

    def _save_perch_fields(self, fields: dict):
        """单宠独立持久化趴窗开关/方位/偏移；主宠或无 pet dict 时同步写顶层兼容字段。"""
        try:
            pet_cfg = getattr(self, "pet", None)
            if isinstance(pet_cfg, dict):
                pet_cfg.update(fields)
                if hasattr(self.app, "save_pet_changes") and getattr(self, "pet_id", None):
                    self.app.save_pet_changes(self.pet_id, dict(fields))
            if not isinstance(pet_cfg, dict) or getattr(self, "pet_id", "main") == "main":
                for k, v in fields.items():
                    self.app.cfg["pet_" + k] = v
                if hasattr(self.app, "save_cfg"):
                    self.app.save_cfg()
        except Exception:
            pass

    def perch_enabled(self) -> bool:
        try:
            pet_cfg = getattr(self, "pet", None)
            if isinstance(pet_cfg, dict) and isinstance(pet_cfg.get("perch_enabled"), bool):
                return bool(pet_cfg["perch_enabled"])
            return bool(self.app.cfg.get("pet_perch_enabled", False))
        except Exception:
            return False

    def perch_side(self) -> str:
        try:
            pet_cfg = getattr(self, "pet", None)
            if isinstance(pet_cfg, dict):
                s = str(pet_cfg.get("perch_side") or "")
                if s in PERCH_SIDES:
                    return s
                if getattr(self, "pet_id", "main") != "main":
                    return "auto"
            s = str(self.app.cfg.get("pet_perch_side", "auto") or "auto")
            return s if s in PERCH_SIDES else "auto"
        except Exception:
            return "auto"

    def perch_ratio(self) -> float:
        try:
            pet_cfg = getattr(self, "pet", None)
            if isinstance(pet_cfg, dict) and pet_cfg.get("perch_ratio") is not None:
                v = float(pet_cfg["perch_ratio"])
                if v >= 0.0 or getattr(self, "pet_id", "main") != "main":
                    return v
            return float(self.app.cfg.get("pet_perch_ratio", -1.0))
        except Exception:
            return -1.0

    def perch_corner_offset(self):
        try:
            pet_cfg = getattr(self, "pet", None)
            if isinstance(pet_cfg, dict):
                v = pet_cfg.get("perch_corner_offset")
                if isinstance(v, (list, tuple)) and len(v) == 2:
                    return (float(v[0]), float(v[1]))
                if getattr(self, "pet_id", "main") != "main":
                    return None
            v = self.app.cfg.get("pet_perch_corner_offset")
            if isinstance(v, (list, tuple)) and len(v) == 2:
                return (float(v[0]), float(v[1]))
        except Exception:
            pass
        return None

    def set_perch_side(self, side: str, *, reset_ratio: bool = True):
        """切换当前宠物趴窗偏好方位（auto / top / right / left / bottom），自动开启趴窗并平滑归位。"""
        side = side if side in PERCH_SIDES else "auto"
        fields = {"perch_side": side, "perch_enabled": True}
        if reset_ratio:
            fields["perch_ratio"] = -1.0
            fields["perch_corner_offset"] = None
        self._save_perch_fields(fields)
        self._perch_manual_hold_rect = None
        if os.environ.get("DFY_TEST_MODE") != "1" and not self._perch_timer.isActive():
            self._perch_timer.start()
        QTimer.singleShot(50, self._tick_perch)

    def reset_perch_position(self):
        """重置趴窗方位为自动，并清除沿边偏移记忆。"""
        self.set_perch_side("auto", reset_ratio=True)

    def set_perch_enabled(self, on: bool):
        on = bool(on)
        self._save_perch_fields({"perch_enabled": on})
        if on:
            self._perch_manual_hold_rect = None
            if os.environ.get("DFY_TEST_MODE") != "1":
                self._perch_timer.start()
            self._perch_active = True
            act, clines = self._pick_slot_anim("perch", ("perch_sit", "idle_squat"))
            if act:
                self._play_temp(act, total=self._perch_action_duration(act, default=4.0))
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

    def _on_perch_manual_drag_end(self) -> bool:
        """用户在趴窗模式下手动拖动松手：
        - 拖动时桌宠自身会短暂成为前台窗口，因此回落使用 _last_ext_wrect；
        - 靠近普通窗边 ≤120px 自动吸附、记住本宠专属边与比例并赋予同边最高优先权；
        - 全屏/最大化窗口（四边无外侧空间）记住相对偏移并在同窗内免受避让拽走；
        - 普通窗拖远（>120px）暂留桌面且暂停散步，直到切换或移动窗口。
        返回 True 表示已播报明确状态反馈。
        """
        if not self.perch_enabled():
            return False
        import time as _time
        side_cn = {"top": "顶部", "right": "右侧", "left": "左侧", "bottom": "底部"}
        wrect = self._foreground_win_rect() or getattr(self, "_last_ext_wrect", None)
        if wrect:
            geo = (self.screen() or QApplication.primaryScreen()).availableGeometry()
            srect = (geo.left(), geo.top(), geo.right(), geo.bottom())
            bh = int(self._bubble_area_h()) if hasattr(self, "_bubble_area_h") else 0
            snapped = detect_perch_snap(
                (self.x(), self.y(), self.width(), self.height()),
                wrect, srect, bubble_h=bh,
            )
            if snapped is not None:
                side, ratio = snapped
                self._save_perch_fields({"perch_side": side, "perch_ratio": ratio})
                self._perch_manual_hold_rect = None
                self._avoid_hold_fg_rect = None
                self._perch_manual_ts = _time.monotonic()
                if hasattr(self, "say"):
                    self.say("吸到窗口%s啦～" % side_cn.get(side, "边上"))
                QTimer.singleShot(30, self._tick_perch)
                return True
            # 全屏/最大化窗口（四边外部均放不下）：记住用户微调后的相对位置，并在同窗内保护不被避让拽走
            caps = _perch_side_caps(wrect, self.width(), self.height(), srect, bubble_h=bh)
            if not any(caps.values()):
                ox, oy = float(self.x() - wrect[2]), float(self.y() - wrect[1])
                self._save_perch_fields({"perch_corner_offset": [round(ox, 1), round(oy, 1)]})
                self._perch_manual_hold_rect = None
                self._avoid_hold_fg_rect = tuple(wrect)
                self._perch_manual_ts = _time.monotonic()
                self._perch_target = (self.x(), self.y())
                self._perch_fx, self._perch_fy = float(self.x()), float(self.y())
                if hasattr(self, "say"):
                    self.say("记好这个位置啦～")
                return True
        self._perch_manual_hold_rect = wrect or ()
        self._avoid_hold_fg_rect = tuple(wrect) if wrect else None
        self._perch_active = False
        self._perch_target = None
        self._perch_fx = None
        self._perch_fy = None
        if hasattr(self, "say"):
            self.say("先留在这边，切窗再跟过去～")
        return True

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

    _PERCH_IGNORE_CLASSES = frozenset({
        "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
        "NotifyIconOverflowWindow", "TopLevelWindowForOverflowXamlIsland",
        "Windows.UI.Core.CoreWindow", "Xaml_WindowedPopupClass",
        "#32768", "tooltips_class32", "TaskListThumbnailWnd", "MultitaskingViewFrame",
    })

    # ---- 趴活动窗口顶栏 ----
    def _foreground_win_rect(self):
        """取前台外部主窗口矩形 (l, t, r, b)；忽略自身、桌面、托盘/菜单浮窗及过小小窗口。"""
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
            if cls.value in self._PERCH_IGNORE_CLASSES:
                return None
            # 忽略 WS_EX_TOOLWINDOW (0x80) 工具浮窗（托盘弹窗/悬浮条等）
            if u32.GetWindowLongW(hwnd, -20) & 0x00000080:
                return None
            rect = ctypes.wintypes.RECT() if hasattr(ctypes, "wintypes") else None
            if rect is None:
                import ctypes.wintypes as _wt
                rect = _wt.RECT()
            if not u32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return None
            scr = self.screen() or QApplication.primaryScreen()
            dpr = max(1.0, float(scr.devicePixelRatio() if scr is not None else 1.0))
            l = int(round(rect.left / dpr))
            t = int(round(rect.top / dpr))
            r = int(round(rect.right / dpr))
            b = int(round(rect.bottom / dpr))
            # 小弹窗 / 迷你通知窗（宽 < 420 或高 < 280）不参与趴窗
            if (r - l) < 420 or (b - t) < 280:
                return None
            return (l, t, r, b)
        except Exception:
            return None

    @staticmethod
    def _is_physics_busy(body) -> bool:
        if body is None:
            return False
        if getattr(body, "active", False):
            return True
        if hasattr(body, "asleep"):
            return not bool(body.asleep)
        return False

    def _tick_perch(self):
        if not self.perch_enabled() or getattr(self, "dragging", False) or not self.isVisible():
            return
        # 甩抛/互撞物理运动期间绝不抢坐标，避免与重力/反弹拉扯抽搐
        if self._is_physics_busy(getattr(self, "body", None)):
            return
        wrect = self._foreground_win_rect()
        if not wrect:
            # 焦点短暂落到桌宠或自身设置窗时保持当前停靠态，不翻转 _perch_active 以免与自由散步互抢坐标
            return
        self._last_ext_wrect = wrect
        hold = getattr(self, "_perch_manual_hold_rect", None)
        if hold is not None:
            if len(hold) == 4 and all(abs(wrect[i] - hold[i]) <= 8 for i in range(4)):
                return
            self._perch_manual_hold_rect = None
        geo = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        bh = int(self._bubble_area_h()) if hasattr(self, "_bubble_area_h") else 0
        slot_idx, slot_total, peers = self._perch_slot_info()
        pose = compute_perch_pose(
            wrect, self.width(), self.height(),
            (geo.left(), geo.top(), geo.right(), geo.bottom()),
            bubble_h=bh,
            prefer_side=self.perch_side(),
            ratio=self.perch_ratio(),
            corner_offset=self.perch_corner_offset(),
            slot_idx=slot_idx,
        )
        if pose is None:
            self._perch_active = False
            self._perch_target = None
            return
        tx, ty, side = pose
        # 全屏/最大化窗口无外侧趴边 (corner) 且同时开启「看屏自动避让」时，让权给避让找空白区，杜绝双引擎互抢坐标
        if (side == "corner"
                and hasattr(self.app, "screen_avoid_enabled")
                and self.app.screen_avoid_enabled()):
            self._perch_active = False
            self._perch_target = None
            return
        if slot_total > 1 and slot_idx > 0:
            # 收集前序趴窗宠物的真实占位矩形，严格避开任何坐标重叠（含高矮混排与同边手动指定）
            taken = []
            for p in peers[:slot_idx]:
                pt = getattr(p, "_perch_target", None)
                px, py = (pt[0], pt[1]) if pt is not None else (p.x(), p.y())
                pbh = int(p._bubble_area_h()) if hasattr(p, "_bubble_area_h") else 0
                taken.append((px, py + pbh, p.width(), max(60, p.height() - pbh)))

            def _hits(cx, cy):
                my_y, my_h = cy + bh, max(60, self.height() - bh)
                for ox, oy, ow, oh in taken:
                    if cx < ox + ow + 14 and cx + self.width() + 14 > ox and my_y < oy + oh + 14 and my_y + my_h + 14 > oy:
                        return True
                return False

            if _hits(tx, ty):
                if side in ("top", "bottom", "corner"):
                    step = self.width() + 18
                    for k in range(1, 8):
                        for cand in (tx - k * step, tx + k * step):
                            cand = max(geo.left(), min(geo.right() - self.width(), cand))
                            if not _hits(cand, ty):
                                tx = cand
                                break
                        if not _hits(tx, ty):
                            break
                else:
                    step = int(getattr(self, "cur_h", max(120, self.height() - bh))) + 18
                    for k in range(1, 8):
                        for cand in (ty + k * step, ty - k * step):
                            cand = max(geo.top() - bh, min(geo.bottom() - self.height(), cand))
                            if not _hits(tx, cand):
                                ty = cand
                                break
                        if not _hits(tx, ty):
                            break
        prev_side = getattr(self, "_perch_side", None)
        prev_target = getattr(self, "_perch_target", None)
        self._perch_side = side
        if prev_target is None or abs(tx - prev_target[0]) > 2 or abs(ty - prev_target[1]) > 2:
            self._perch_target = (tx, ty)
            self._step_perch_motion(0.032)

        just_entered = not self._perch_active
        side_changed = (prev_side is not None and prev_side != side)
        self._perch_active = True

        # 动作完全交给原生 ActionScheduler 自然轮播（绝不定格/锁死）；
        # 仅在刚贴到窗口左/右侧外面时，按真实时长轻播一次扒窗探头彩蛋。
        busy = bool(getattr(self, "action", None)) or (getattr(self, "_combo", None) is not None)
        sleeping = getattr(self, "_idle_stage", "normal") == "sleep"
        if (just_entered or side_changed) and side in ("left", "right") and not busy and not sleeping:
            peek_act = self._perch_side_peek_action(side)
            if peek_act:
                self._play_temp(peek_act, total=self._perch_action_duration(peek_act, default=4.0))

    def _perch_slot_info(self) -> tuple[int, int, list]:
        """返回 (本宠序号, 趴窗宠物总数, 趴窗宠物列表)；最近手动摆好的宠物优先占优不被推走。"""
        raw = [
            p for p in (getattr(self.app, "pets", None) or [])
            if p is not None and p.isVisible() and getattr(p, "perch_enabled", lambda: False)()
        ]
        peers = [
            p for _ts, _idx, p in sorted(
                ((-float(getattr(p, "_perch_manual_ts", 0.0)), i, p) for i, p in enumerate(raw)),
                key=lambda item: (item[0], item[1]),
            )
        ]
        if self in peers:
            return peers.index(self), len(peers), peers
        return 0, 1, peers

    def _perch_side_peek_action(self, side: str) -> str:
        """返回贴在左/右侧窗外时的专属扒窗探头动作（本机无帧则跳过）。"""
        act = "edge_peek_right" if side == "left" else ("edge_peek_left" if side == "right" else "")
        has_frames = getattr(self, "_frame_list", None)
        if act and callable(has_frames) and has_frames(act):
            return act
        return ""

    @staticmethod
    def _perch_action_duration(act: str, default: float = 4.0) -> float:
        """按动作真实配置时长（夹取 2.5~5.0s），避免短动作在末帧定格僵住。"""
        try:
            from petcore import consts as _C
            raw = (_C.ACTIONS.get(act) or {}).get("duration", default)
            if isinstance(raw, (list, tuple)) and len(raw) == 2:
                raw = (float(raw[0]) + float(raw[1])) * 0.5
            return max(2.5, min(5.0, float(raw)))
        except Exception:
            return default

    def pos_locked(self) -> bool:
        try:
            pet_cfg = getattr(self, "pet", None)
            return bool(pet_cfg.get("pos_locked", False)) if isinstance(pet_cfg, dict) else False
        except Exception:
            return False

    def set_pos_locked(self, on: bool):
        on = bool(on)
        pet_cfg = getattr(self, "pet", None)
        if isinstance(pet_cfg, dict):
            pet_cfg["pos_locked"] = on
        if hasattr(self.app, "save_pet_changes") and getattr(self, "pet_id", None):
            self.app.save_pet_changes(self.pet_id, {"pos_locked": on})
        if on:
            self._glide_target = None
            self.say("好哒，我乖乖待在这里不动啦～")
        else:
            self.say("位置解锁啦，挡到你时我会自己让开哦～")
        self.sync_avoid_tooltip()

    def mark_manual_placed(self, grace_sec: float = 20.0):
        """记录用户手动摆放时间，保护期内不自动避让挪走它。"""
        import time as _time
        self._manual_place_until = _time.monotonic() + max(0.0, float(grace_sec))
        self.sync_avoid_tooltip()

    def can_auto_avoid(self, now: float | None = None) -> bool:
        if getattr(self, "dragging", False) or self.pos_locked():
            return False
        import time as _time
        t = _time.monotonic() if now is None else float(now)
        return t >= float(getattr(self, "_manual_place_until", 0.0))

    def avoid_status_label(self, now: float | None = None) -> str:
        """返回当前避让/停靠状态短标签，供设置页与悬停提示直观展示。"""
        if self.pos_locked():
            return "已锁定位置"
        if self.perch_enabled() and getattr(self, "_perch_active", False) and getattr(self, "_perch_side", "corner") != "corner":
            return "趴窗停靠"
        import time as _time
        t = _time.monotonic() if now is None else float(now)
        rem = float(getattr(self, "_manual_place_until", 0.0)) - t
        if rem > 0.5 and hasattr(getattr(self, "app", None), "screen_avoid_enabled") and self.app.screen_avoid_enabled():
            return "手动保护(%ds)" % int(math.ceil(rem))
        if getattr(self, "_avoid_on_dense", False):
            return "礼貌半透明"
        if hasattr(getattr(self, "app", None), "screen_avoid_enabled") and self.app.screen_avoid_enabled():
            return "空白驻留"
        return ""

    def sync_avoid_tooltip(self):
        """仅在锁定、礼貌半透明或手动保护态显示简短 Tooltip，常态留空不打扰。"""
        if not hasattr(self, "setToolTip"):
            return
        lbl = self.avoid_status_label()
        tip = ""
        if lbl == "已锁定位置":
            tip = "位置已锁定（右键或设置页可解锁）"
        elif lbl == "礼貌半透明":
            tip = "当前界面较满，已自动礼貌半透明（悬停 1.2s 可让位）"
        elif lbl.startswith("手动保护"):
            tip = "%s，期间不会自动避让" % lbl
        try:
            if self.toolTip() != tip:
                self.setToolTip(tip)
        except Exception:
            pass

    def set_avoid_rest_opacity(self, opacity: float):
        """设置看屏避让驻留不透明度（纯空白区 1.0，满屏密集界面礼貌半透明 0.38）。"""
        val = max(0.25, min(1.0, float(opacity)))
        self._avoid_rest_opacity = val
        if not getattr(self, "_glide_subtle", False) and hasattr(self, "setWindowOpacity"):
            try:
                if abs(float(self.windowOpacity()) - val) > 0.02:
                    self.setWindowOpacity(val)
            except Exception:
                self.setWindowOpacity(val)
        self.sync_avoid_tooltip()

    def glide_to(self, tx: int, ty: int, *, subtle: bool = True, rest_opacity: float | None = None):
        """启动 60 FPS 平滑滑行到 (tx, ty)；subtle=True 时途中半透明轻盈退让不晃眼。"""
        if rest_opacity is not None:
            self._avoid_rest_opacity = max(0.25, min(1.0, float(rest_opacity)))
        self._glide_target = (int(tx), int(ty))
        self._glide_fx = float(self.x())
        self._glide_fy = float(self.y())
        self._glide_subtle = bool(subtle)
        if subtle and hasattr(self, "setWindowOpacity"):
            rest = float(getattr(self, "_avoid_rest_opacity", 1.0))
            self.setWindowOpacity(min(0.45, rest))
        dx = float(tx) - self._glide_fx
        if abs(dx) > 24 and getattr(self, "mode", "wander") != "still" and hasattr(self, "_set_dir"):
            self._set_dir("right" if dx > 0 else "left", 1 if dx > 0 else -1, animate=False)

    def _finish_glide_opacity(self):
        rest = float(getattr(self, "_avoid_rest_opacity", 1.0))
        if getattr(self, "_glide_subtle", False) and hasattr(self, "setWindowOpacity"):
            self._glide_subtle = False
            self.setWindowOpacity(rest)

    def _step_glide_motion(self, dt: float):
        """在主渲染循环中以 60 FPS 指数缓动平滑让位，到达后恢复不透明并保存坐标。"""
        target = getattr(self, "_glide_target", None)
        if target is None:
            return
        if getattr(self, "dragging", False) or self._is_physics_busy(getattr(self, "body", None)):
            self._glide_target = None
            self._finish_glide_opacity()
            return
        tx, ty = float(target[0]), float(target[1])
        fx = float(getattr(self, "_glide_fx", self.x()))
        fy = float(getattr(self, "_glide_fy", self.y()))
        dx, dy = tx - fx, ty - fy
        dist = math.hypot(dx, dy)
        if dist <= 1.5:
            self._glide_target = None
            self._finish_glide_opacity()
            self.set_position(int(round(tx)), int(round(ty)))
            if getattr(self, "mode", "wander") != "still" and hasattr(self, "_set_dir"):
                self._set_dir("down", 1, animate=False)
            return
        alpha = 1.0 - math.exp(-13.0 * max(0.004, min(0.05, float(dt))))
        fx += dx * alpha
        fy += dy * alpha
        self._glide_fx, self._glide_fy = fx, fy
        nx, ny = int(round(fx)), int(round(fy))
        if nx != self.x() or ny != self.y():
            self.move(nx, ny)
            self._body_state()

    def _step_perch_motion(self, dt: float):
        """在主渲染循环中以 60 FPS 指数缓动平滑追随 _perch_target，消除 350ms 跳帧卡顿。"""
        target = getattr(self, "_perch_target", None)
        if target is None or not self.perch_enabled() or getattr(self, "dragging", False):
            return
        if self._is_physics_busy(getattr(self, "body", None)):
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
