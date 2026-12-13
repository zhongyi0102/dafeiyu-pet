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
        self._sync_avoid_watcher()
        if on:
            self.avoid_screen_content(force=True)
        return True

    def _sync_avoid_watcher(self):
        """开启看屏自动避让时启动 800ms 轻量前台窗/鼠标监听，关闭时停止零开销。"""
        from PySide6.QtCore import QTimer as _QT
        if self._app_runtime.get("TEST_MODE"):
            return
        tmr = getattr(self, "_avoid_watch_timer", None)
        if self.screen_avoid_enabled():
            if tmr is None:
                tmr = _QT()
                tmr.setInterval(800)
                tmr.timeout.connect(self._on_avoid_watch_tick)
                self._avoid_watch_timer = tmr
                self._avoid_debounce_timer = _QT()
                self._avoid_debounce_timer.setSingleShot(True)
                self._avoid_debounce_timer.setInterval(800)
                self._avoid_debounce_timer.timeout.connect(
                    lambda: self.avoid_screen_content(force=False, on_window_change=True)
                )
                self._last_avoid_hwnd = 0
                self._last_avoid_wrect = None
                self._last_avoid_run_ts = 0.0
                self._hover_avoid_pet = None
                self._hover_avoid_ticks = 0
            if not tmr.isActive():
                tmr.start()
        elif tmr is not None and tmr.isActive():
            tmr.stop()
            dtmr = getattr(self, "_avoid_debounce_timer", None)
            if dtmr is not None and dtmr.isActive():
                dtmr.stop()

    def _on_avoid_watch_tick(self):
        """① 切换外部软件/窗口或窗口尺寸位置大幅变化时，停稳 0.8s 立即避让；② 鼠标连续悬停 1.6s 单宠让位。"""
        if not self.screen_avoid_enabled():
            return
        try:
            import ctypes, ctypes.wintypes as _wt, os
            from PySide6.QtCore import Qt
            from PySide6.QtGui import QCursor
            from PySide6.QtWidgets import QApplication
            u32 = ctypes.windll.user32
            hwnd = u32.GetForegroundWindow()
            if hwnd and u32.IsWindowVisible(hwnd):
                pid = ctypes.c_ulong(0)
                u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value != os.getpid():
                    rect = _wt.RECT()
                    wrect = (rect.left, rect.top, rect.right, rect.bottom) if u32.GetWindowRect(hwnd, ctypes.byref(rect)) else None
                    prev_hwnd = getattr(self, "_last_avoid_hwnd", 0)
                    prev_rect = getattr(self, "_last_avoid_wrect", None)
                    rect_moved = (
                        wrect is not None and prev_rect is not None
                        and any(abs(wrect[i] - prev_rect[i]) >= 80 for i in range(4))
                    )
                    if hwnd != prev_hwnd or rect_moved:
                        self._last_avoid_hwnd = hwnd
                        self._last_avoid_wrect = wrect
                        dtmr = getattr(self, "_avoid_debounce_timer", None)
                        if dtmr is not None:
                            dtmr.start(800)
            # 鼠标靠近单宠让位：按住 Alt 或任意鼠标键时不打扰拖拽/点击
            if (QApplication.mouseButtons() != Qt.MouseButton.NoButton
                    or (QApplication.keyboardModifiers() & Qt.KeyboardModifier.AltModifier)):
                self._hover_avoid_pet = None
                self._hover_avoid_ticks = 0
                return
            pt = QCursor.pos()
            hit = None
            for p in (self.pets or []):
                if p is None or not p.isVisible() or not p.can_auto_avoid():
                    continue
                bh = int(p._bubble_area_h()) if hasattr(p, "_bubble_area_h") else 0
                if p.x() <= pt.x() <= p.x() + p.width() and p.y() + bh <= pt.y() <= p.y() + p.height():
                    hit = p
                    break
            if hit is not None and hit is getattr(self, "_hover_avoid_pet", None):
                self._hover_avoid_ticks = int(getattr(self, "_hover_avoid_ticks", 0)) + 1
                if self._hover_avoid_ticks >= 2:  # 连续悬停 >= 1.6s 才轻轻让开
                    self._hover_avoid_pet = None
                    self._hover_avoid_ticks = 0
                    self.avoid_single_pet(hit, (pt.x(), pt.y()))
            else:
                self._hover_avoid_pet = hit
                self._hover_avoid_ticks = 0
        except Exception:
            pass

    def avoid_single_pet(self, pet, cursor_xy=None) -> bool:
        """鼠标悬停挡住身后内容时，仅把这一只宠物平滑挪到附近空位（避开鼠标与其他宠物）。"""
        from PySide6.QtWidgets import QApplication
        from petcore.screen_avoid import find_empty_spots
        if pet is None or not pet.isVisible() or not pet.can_auto_avoid():
            return False
        scr = pet.screen() or QApplication.primaryScreen()
        if scr is None or self._is_fullscreen_media_active(scr):
            return False
        img = self._grab_screen_pil(scr)
        if img is None:
            return False
        geo = scr.availableGeometry()
        fixed = []
        for other in (self.pets or []):
            if other is None or other is pet or not other.isVisible():
                continue
            obh = int(other._bubble_area_h()) if hasattr(other, "_bubble_area_h") else 0
            fixed.append((other.x(), other.y() + obh, other.width(), max(60, other.height() - obh)))
        if cursor_xy is not None:
            fixed.append((int(cursor_xy[0]) - 90, int(cursor_xy[1]) - 90, 180, 180))
        spec = [{
            "id": pet.pet_id, "w": pet.width(), "h": pet.height(),
            "bubble_h": int(pet._bubble_area_h()) if hasattr(pet, "_bubble_area_h") else 0,
            "x": pet.x(), "y": pet.y(),
        }]
        mask_self = not self.is_enabled("capture_hide") if hasattr(self, "is_enabled") else True
        spots = find_empty_spots(
            img, (geo.left(), geo.top(), geo.width(), geo.height()),
            spec, force_move=True, mask_self=mask_self, fixed_rects=fixed,
        )
        xy = spots.get(pet.pet_id)
        if xy and (abs(xy[0] - pet.x()) > 20 or abs(xy[1] - pet.y()) > 20):
            pet.glide_to(xy[0], xy[1])
            return True
        return False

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

    def avoid_screen_content(self, *, force: bool = False, on_window_change: bool = False) -> bool:
        """本地毫秒级看屏找空位（0 token）：与「看看屏幕」互斥礼让，就近半透明退入空白框不晃眼。"""
        from PySide6.QtWidgets import QApplication
        from petcore.screen_avoid import find_empty_spots
        # 用户正在使用「看看屏幕」框选或等待看屏结果时绝不抢截屏或挪动打扰
        if getattr(self, "_look_request", None) is not None or getattr(self, "_region_selector", None) is not None:
            return False
        now = time.monotonic()
        min_gap = 2.0 if on_window_change else 12.0
        if not force and (now - float(getattr(self, "_last_avoid_run_ts", 0.0))) < min_gap:
            return False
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
        self._last_avoid_run_ts = now
        img = self._grab_screen_pil(scr)
        if img is None:
            return False
        geo = scr.availableGeometry()
        movable = [p for p in vis if force or (hasattr(p, "can_auto_avoid") and p.can_auto_avoid())]
        if not movable:
            return False
        fixed = []
        for p in vis:
            if p not in movable:
                pbh = int(p._bubble_area_h()) if hasattr(p, "_bubble_area_h") else 0
                fixed.append((p.x(), p.y() + pbh, p.width(), max(60, p.height() - pbh)))
        pet_specs = [{
            "id": p.pet_id,
            "w": p.width(),
            "h": p.height(),
            "bubble_h": int(p._bubble_area_h()) if hasattr(p, "_bubble_area_h") else 0,
            "x": p.x(),
            "y": p.y(),
        } for p in movable]
        mask_self = not self.is_enabled("capture_hide") if hasattr(self, "is_enabled") else True
        spots = find_empty_spots(
            img, (geo.left(), geo.top(), geo.width(), geo.height()),
            pet_specs, force_move=force, mask_self=mask_self, fixed_rects=fixed,
        )
        moved = 0
        for p in movable:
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
        return self._try_pet_visit(vis)

    def _try_pet_visit(self, vis: list) -> bool:
        """空闲宠物低频主动串门：平滑滑到同伴旁贴贴蹭蹭+聊两句，4.5s 后平滑回位。"""
        from PySide6.QtCore import QTimer as _QT
        from petcore import outfits as _OF, pet_social as _PS
        now = time.monotonic()
        cd = self._social_cooldown()
        if not cd.can_visit(now):
            return False
        free = [
            p for p in vis
            if (not hasattr(p, "pos_locked") or not p.pos_locked())
            and (not hasattr(p, "perch_enabled") or not p.perch_enabled())
            and hasattr(p, "glide_to")
        ]
        if len(free) < 2:
            return False
        visitor, host = free[0], free[1]
        orig_xy = (visitor.x(), visitor.y())
        geo = host._work_area()
        cand_l = host.x() - visitor.width() - 16
        cand_r = host.x() + host.width() + 16
        tx = cand_l if cand_l >= geo.left() + 10 else min(geo.right() - visitor.width() - 10, cand_r)
        ty = max(geo.top(), min(geo.bottom() - visitor.height(), host.y() + host.height() - visitor.height()))
        if abs(tx - host.x()) < min(visitor.width(), host.width()):
            return False
        cd.mark_visit(now)
        cd.mark_interacted(visitor.pet_id, host.pet_id, now)
        visitor.glide_to(tx, ty)
        sign_v = 1 if host.x() >= tx else -1
        ra = _OF.outfit_role(visitor.current_outfit_id())
        rb = _OF.outfit_role(host.current_outfit_id())
        la, lb, _aa, _ab, _pk = _PS.pick_pair_dialogue(
            ra, rb, self.pet_name(visitor.pet_id), self.pet_name(host.pet_id),
        )

        def _hug():
            if not (visitor.isVisible() and host.isVisible()) or getattr(visitor, "dragging", False):
                return
            self._face_each_other(visitor, host)
            visitor.play_proc_action("hug_lean", dir_sign=sign_v)
            visitor.say(la)
            _QT.singleShot(1400, lambda: (
                host.play_proc_action("hug_lean", dir_sign=-sign_v), host.say(lb)
            ) if host.isVisible() else None)
            _QT.singleShot(4400, lambda: visitor.glide_to(orig_xy[0], orig_xy[1])
                          if (visitor.isVisible() and not getattr(visitor, "dragging", False)) else None)

        _QT.singleShot(950, _hug)
        return True

    def notify_pet_pampered(self, fav_pet) -> bool:
        """连续宠爱同一只宠物（摸头/戳脸/喂食）时，旁边另一只气鼓鼓跺脚吃醋。"""
        from PySide6.QtCore import QTimer as _QT
        from petcore import outfits as _OF, pet_social as _PS
        if fav_pet is None or not self.auto_social_enabled():
            return False
        tr = getattr(self, "_jealousy_tracker", None)
        if tr is None:
            tr = _PS.JealousyTracker()
            self._jealousy_tracker = tr
        if not tr.record_and_check(fav_pet.pet_id, time.monotonic()):
            return False
        peer = self._nearest_peer(fav_pet)
        if peer is None:
            return False
        line = _PS.pick_jealous_line(_OF.outfit_role(peer.current_outfit_id()), self.pet_name(fav_pet.pet_id))

        def _pout(_p=peer, _l=line):
            if _p is not None and _p.isVisible() and not getattr(_p, "dragging", False):
                _p.play_proc_action("angry_stomp")
                _p.say(_l)

        _QT.singleShot(1100, _pout)
        return True

    def notify_pet_bumped(self, pet_a, pet_b) -> bool:
        """两只宠物物理互撞弹开时，触发短平快斗嘴与和好彩蛋（12s 冷却）。"""
        from PySide6.QtCore import QTimer as _QT
        from petcore import pet_social as _PS
        if pet_a is None or pet_b is None or not self.auto_social_enabled():
            return False
        now = time.monotonic()
        cd = self._social_cooldown()
        if not cd.can_bump(now):
            return False
        cd.mark_bump(now)
        la, lb = _PS.pick_bump_banter()
        pet_a.play_proc_action("angry_stomp")
        pet_a.say(la)
        _QT.singleShot(1300, lambda: (
            pet_b.play_proc_action("shy_shrink"), pet_b.say(lb)
        ) if pet_b.isVisible() else None)
        return True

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
        """右键「全员互动」子菜单：只留最常用的 5 个一键动作，低频开关统一放设置页。"""
        try:
            gm = menu.addMenu("全员互动")
            chat_act = gm.addAction("让她们聊两句", lambda p=pet: self.trigger_pet_social(p, force=True))
            vis_cnt = sum(1 for p in (self.pets or []) if p is not None and p.isVisible())
            chat_act.setEnabled(vis_cnt >= 2)
            gm.addAction("立刻找空位", lambda: self.avoid_screen_content(force=True))
            gm.addSeparator()
            gm.addAction("全员 · 转圈圈", lambda: self.trigger_group_proc_action("spin_360"))
            gm.addAction("全员 · 节拍摇摆", lambda: self.trigger_group_proc_action("sway_dance"))
            gm.addAction("全员 · 开心蹦跶", lambda: self.trigger_group_proc_action("joy_bounce"))
        except Exception:
            pass
