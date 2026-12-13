# -*- coding: utf-8 -*-
"""多宠社交互动、全员程序化动作与本地看屏自动避让 Mixin（从 app_controls.py 拆出）。"""
import time


class SocialAvoidMixin:
    """挂接在 ControlsDomain 上，承载多宠社交微剧场与看屏防遮挡能力。"""

    def _social_cooldown(self):
        cd = getattr(self, "_pet_social_cd", None)
        if cd is None:
            from petcore.pet_social import SocialCooldown
            cd = SocialCooldown()
            self._pet_social_cd = cd
        return cd

    def _nearest_peer(self, pet_a, max_dist: float | None = None):
        ax = pet_a.x() + pet_a.width() * 0.5
        ay = pet_a.y() + pet_a.height() * 0.5
        best, best_d = None, 1e9
        for p in (self.pets or []):
            if p is None or p is pet_a or not p.isVisible():
                continue
            bx = p.x() + p.width() * 0.5
            by = p.y() + p.height() * 0.5
            d = ((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5
            if d < best_d:
                best, best_d = p, d
        if best is None:
            return None
        if max_dist is not None and best_d > max_dist:
            return None
        return best

    def screen_avoid_enabled(self) -> bool:
        try:
            return bool(self.cfg.get("pet_screen_avoid", False))
        except Exception:
            return False

    def set_screen_avoid_enabled(self, on: bool):
        self.cfg["pet_screen_avoid"] = bool(on)
        self.save_cfg()
        if on:
            self.avoid_screen_content(force=True)
        return True

    def _grab_screen_pil(self, screen):
        """使用 Qt 原生截屏抓取当前屏并返回 PIL.Image（零外部依赖）。"""
        from PIL import Image
        from PySide6.QtGui import QImage
        pix = screen.grabWindow(0)
        if pix.isNull():
            return None
        qimg = pix.toImage().convertToFormat(QImage.Format.Format_RGB888)
        w, h, bpl = qimg.width(), qimg.height(), qimg.bytesPerLine()
        buf = bytes(qimg.constBits())
        return Image.frombytes("RGB", (w, h), buf, "raw", "RGB", bpl)

    def _is_fullscreen_media_active(self, screen) -> bool:
        """检测外部前台窗口是否覆盖整块屏幕（全屏看视频/游戏），自动暂停避让不抢注意力。"""
        try:
            import ctypes
            import os
            u32 = ctypes.windll.user32
            hwnd = u32.GetForegroundWindow()
            if not hwnd or not u32.IsWindowVisible(hwnd):
                return False
            pid = ctypes.c_ulong(0)
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == os.getpid():
                return False
            import ctypes.wintypes as _wt
            rect = _wt.RECT()
            if not u32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return False
            dpr = max(1.0, float(screen.devicePixelRatio() if screen is not None else 1.0))
            full = screen.geometry()
            wl, wt, wr, wb = rect.left / dpr, rect.top / dpr, rect.right / dpr, rect.bottom / dpr
            # 只有真正铺满整个物理屏（连任务栏都盖住）才算全屏视频/游戏
            return (wl <= full.left() + 2 and wt <= full.top() + 2
                    and wr >= full.right() - 2 and wb >= full.bottom() - 2)
        except Exception:
            return False

    def avoid_screen_content(self, *, force: bool = False) -> bool:
        """本地毫秒级看屏找空位（0 token）：平滑滑行把可见宠物挪到不挡文字/按钮的空白区。"""
        from PySide6.QtWidgets import QApplication
        from petcore.screen_avoid import find_empty_spots
        vis = [
            p for p in (self.pets or [])
            if p is not None and p.isVisible() and not getattr(p, "dragging", False)
        ]
        if not vis:
            return False
        scr = vis[0].screen() or QApplication.primaryScreen()
        if scr is None:
            return False
        if not force and self._is_fullscreen_media_active(scr):
            return False
        img = self._grab_screen_pil(scr)
        if img is None:
            return False
        geo = scr.availableGeometry()
        pet_specs = [{
            "id": p.pet_id,
            "w": p.width(),
            "h": p.height(),
            "bubble_h": int(p._bubble_area_h()) if hasattr(p, "_bubble_area_h") else 0,
            "x": p.x(),
            "y": p.y(),
        } for p in vis]
        mask_self = not self.is_enabled("capture_hide") if hasattr(self, "is_enabled") else True
        spots = find_empty_spots(
            img, (geo.left(), geo.top(), geo.width(), geo.height()),
            pet_specs, force_move=force, mask_self=mask_self,
        )
        moved = 0
        for p in vis:
            xy = spots.get(p.pet_id)
            if not xy:
                continue
            tx, ty = xy
            if abs(tx - p.x()) > 20 or abs(ty - p.y()) > 20:
                if hasattr(p, "glide_to"):
                    p.glide_to(tx, ty)
                else:
                    p.set_position(tx, ty)
                # 若该宠开启了趴窗，锁定当前前景窗暂留新空位，避免 200ms 后被趴窗拉回重叠
                if hasattr(p, "perch_enabled") and p.perch_enabled():
                    wrect = getattr(p, "_last_ext_wrect", None)
                    p._perch_manual_hold_rect = wrect or ()
                    p._perch_target = None
                moved += 1
        if force and moved > 0 and self.main_pet is not None:
            self.main_pet.say("看了一眼屏幕，大家先挪到空白处不挡你啦～")
        return moved > 0

    def tick_screen_avoid(self) -> bool:
        if not self.screen_avoid_enabled():
            return False
        return self.avoid_screen_content(force=False)

    def auto_social_enabled(self) -> bool:
        try:
            return bool(self.cfg.get("pet_auto_social", True))
        except Exception:
            return True

    def set_auto_social_enabled(self, on: bool):
        self.cfg["pet_auto_social"] = bool(on)
        self.save_cfg()

    @staticmethod
    def _face_each_other(pet_a, pet_b):
        """互动时让两只非 still 宠物互相转向面对对方，3.5 秒后自然回正。"""
        from PySide6.QtCore import QTimer as _QT
        ax, bx = pet_a.x() + pet_a.width() * 0.5, pet_b.x() + pet_b.width() * 0.5
        a_right = bx >= ax
        for p, to_right in ((pet_a, a_right), (pet_b, not a_right)):
            if getattr(p, "mode", "wander") == "still" or not hasattr(p, "_set_dir"):
                continue
            p._set_dir("right" if to_right else "left", 1 if to_right else -1, animate=False)
            _QT.singleShot(3500, lambda _p=p: (
                _p._set_dir("down", 1, animate=False)
                if (_p is not None and not getattr(_p, "dragging", False) and getattr(_p, "target", None) is None)
                else None
            ))

    def tick_auto_pet_social(self) -> bool:
        """周期性检查偶遇的多只可见宠物，满足冷却时自动来一段面对面小对话。"""
        if not self.auto_social_enabled():
            return False
        vis = [
            p for p in (self.pets or [])
            if p is not None and p.isVisible()
            and not getattr(p, "dragging", False)
            and getattr(p, "_idle_stage", "normal") != "sleep"
        ]
        if len(vis) < 2:
            return False
        for p in vis:
            if self.trigger_pet_social(p, manual=False, force=False):
                return True
        return False

    def trigger_pet_social(self, pet_a, pet_b=None, *, manual: bool = False, force: bool = False) -> bool:
        """触发两只可见宠物的双人微剧场互动（面对面转向 + 角色专属接力台词 + 通用动作 + 粒子）。"""
        from PySide6.QtCore import QTimer as _QT
        from petcore import outfits as _OF, pet_social as _PS
        if pet_a is None or not pet_a.isVisible():
            return False
        if not force and not manual and not self.auto_social_enabled():
            return False
        limit = None if force else (max(pet_a.width(), 200) + (160 if manual else 140))
        peer = pet_b or self._nearest_peer(pet_a, max_dist=limit)
        if peer is None or peer is pet_a:
            return False
        now = time.monotonic()
        cd = self._social_cooldown()
        if not force and not cd.can_interact(pet_a.pet_id, peer.pet_id, now, manual=manual):
            return False
        cd.mark_interacted(pet_a.pet_id, peer.pet_id, now)
        self._face_each_other(pet_a, peer)
        ra = _OF.outfit_role(pet_a.current_outfit_id())
        rb = _OF.outfit_role(peer.current_outfit_id())
        la, lb, aa, ab, pkind = _PS.pick_pair_dialogue(
            ra, rb, self.pet_name(pet_a.pet_id), self.pet_name(peer.pet_id),
        )
        pet_a.play_proc_action(aa, particle=pkind)
        pet_a.say(la)

        def _reply(_p=peer, _line=lb, _act=ab, _pk=pkind):
            if _p is not None and _p.isVisible():
                _p.play_proc_action(_act, particle=_pk)
                _p.say(_line)

        _QT.singleShot(1600, _reply)
        return True

    def notify_pet_fed(self, fed_pet, food_label: str) -> bool:
        """喂食一只宠物时，附近另一只宠物转头围观并冒馋嘴台词（带冷却防刷屏）。"""
        from PySide6.QtCore import QTimer as _QT
        from petcore import outfits as _OF, pet_social as _PS
        if fed_pet is None:
            return False
        peer = self._nearest_peer(fed_pet, max_dist=900)
        if peer is None:
            return False
        now = time.monotonic()
        cd = self._social_cooldown()
        if not cd.can_feed_envy(now):
            return False
        cd.mark_feed_envy(now)
        line = _PS.pick_feed_envy_line(_OF.outfit_role(peer.current_outfit_id()), food_label)

        def _envy(_p=peer, _line=line):
            if _p is not None and _p.isVisible():
                _p.play_proc_action("greet_nod", particle="heart")
                _p.say(_line)

        _QT.singleShot(1100, _envy)
        return True

    def trigger_group_proc_action(self, action_name: str, wave_ms: int = 90):
        """让屏幕上所有可见宠物按波浪错峰一起播放程序化动作。"""
        from PySide6.QtCore import QTimer as _QT
        vis = [p for p in (self.pets or []) if p is not None and p.isVisible()]
        if not vis:
            vis = [p for p in (self.pets or []) if p is not None]
        for idx, p in enumerate(vis):
            if not hasattr(p, "play_proc_action"):
                continue
            delay = idx * max(0, int(wave_ms))
            if delay <= 0:
                p.play_proc_action(action_name)
            else:
                _QT.singleShot(delay, lambda _p=p, _a=action_name: _p.play_proc_action(_a))

    def _build_group_interact_menu(self, menu, pet):
        """右键「全员互动」子菜单：双人微剧场 + 看屏防遮挡 + 全皮肤通用程序化动作。"""
        try:
            from petcore import proc_actions as _PA
            gm = menu.addMenu("全员互动")
            chat_act = gm.addAction("让她们聊两句", lambda p=pet: self.trigger_pet_social(p, force=True))
            vis_cnt = sum(1 for p in (self.pets or []) if p is not None and p.isVisible())
            chat_act.setEnabled(vis_cnt >= 2)
            auto_act = gm.addAction("多宠自动聊天")
            auto_act.setCheckable(True)
            auto_act.setChecked(self.auto_social_enabled())
            auto_act.triggered.connect(lambda checked: self.set_auto_social_enabled(checked))
            gm.addAction("立刻找屏幕空位（防遮挡）", lambda: self.avoid_screen_content(force=True))
            avoid_act = gm.addAction("看屏自动避让（0 token）")
            avoid_act.setCheckable(True)
            avoid_act.setChecked(self.screen_avoid_enabled())
            avoid_act.triggered.connect(lambda checked: self.set_screen_avoid_enabled(checked))
            gm.addSeparator()
            for akey in ("spin_360", "sway_dance", "joy_bounce", "greet_nod", "shy_shrink"):
                lbl = _PA.PROC_ACTIONS[akey]["label"]
                gm.addAction("全员 · %s" % lbl, lambda _=False, a=akey: self.trigger_group_proc_action(a))
            gm.addSeparator()
            gm.addAction("仅这只 · 转圈圈", lambda p=pet: p.play_proc_action("spin_360"))
            gm.addAction("仅这只 · 开心蹦跶", lambda p=pet: p.play_proc_action("joy_bounce"))
        except Exception:
            pass
