# -*- coding: utf-8 -*-
"""多宠社交互动与环境联动协调器（组合注入，替代原 SocialAvoidMixin 的社交部分）。"""
import time


class SocialCoordinator:
    """持有 PetApp 引用，负责多宠微剧场、吃醋/互撞/喂食围观、环境联动与全员动作。"""

    def __init__(self, app):
        self._app = app
        self._social_cd = None
        self._jealousy_tracker = None
        self._last_celebrate_ts = -1e9
        self._last_music_react_ts = -1e9
        self._last_weather_care_sig = None
        self._last_weather_care_ts = -1e9
        self._last_late_night_ts = -1e9

    def _cooldown(self):
        if self._social_cd is None:
            from petcore.pet.social import SocialCooldown
            self._social_cd = SocialCooldown()
        return self._social_cd

    def _nearest_peer(self, pet_a, max_dist: float | None = None):
        ax = pet_a.x() + pet_a.width() * 0.5
        ay = pet_a.y() + pet_a.height() * 0.5
        best, best_d = None, 1e9
        for p in (self._app.pets or []):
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

    def auto_social_enabled(self) -> bool:
        try:
            return bool(self._app.cfg.get("pet_auto_social", True))
        except Exception:
            return True

    def set_auto_social_enabled(self, on: bool):
        self._app.cfg["pet_auto_social"] = bool(on)
        self._app.save_cfg()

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

    def _awake_visible_pets(self):
        return [
            p for p in (self._app.pets or [])
            if p is not None and p.isVisible()
            and not getattr(p, "dragging", False)
            and getattr(p, "_idle_stage", "normal") != "sleep"
        ]

    def _can_ambient_react(self, vis: list) -> bool:
        app = self._app
        if app._app_runtime.get("TEST_MODE") or not vis:
            return False
        if hasattr(app, "_in_dnd") and app._in_dnd():
            return False
        from PySide6.QtWidgets import QApplication
        scr = vis[0].screen() or QApplication.primaryScreen()
        return not (scr is not None and app._avoid_monitor.is_fullscreen_media_active(scr))

    def tick_auto_pet_social(self) -> bool:
        """周期性检查偶遇的多只可见宠物，满足冷却且非免打扰/非全屏媒体时自动小对话。"""
        app = self._app
        if not self.auto_social_enabled():
            return False
        if hasattr(app, "_in_dnd") and app._in_dnd():
            return False
        vis = self._awake_visible_pets()
        if len(vis) < 2:
            return False
        from PySide6.QtWidgets import QApplication
        scr = vis[0].screen() or QApplication.primaryScreen()
        if scr is not None and app._avoid_monitor.is_fullscreen_media_active(scr):
            return False
        for p in vis:
            if self.trigger_pet_social(p, manual=False, force=False):
                return True
        if self.maybe_late_night_care(vis):
            return True
        return self._try_pet_visit(vis)

    def _try_pet_visit(self, vis: list) -> bool:
        """空闲宠物低频主动串门：同屏随机挑两只贴贴蹭蹭+聊两句，4.5s 后回位。"""
        app = self._app
        if app.screen_avoid_enabled():
            return False
        import random
        from PySide6.QtCore import QTimer as _QT
        from petcore.pet import outfits as _OF
        from petcore.pet import social as _PS
        now = time.monotonic()
        cd = self._cooldown()
        if not cd.can_visit(now):
            return False
        free = [
            p for p in vis
            if (not hasattr(p, "pos_locked") or not p.pos_locked())
            and (not hasattr(p, "perch_enabled") or not p.perch_enabled())
            and hasattr(p, "glide_to")
        ]
        same_scr_groups = [
            grp for _scr, grp in app._avoid_monitor.group_pets_by_screen(free) if len(grp) >= 2
        ]
        if not same_scr_groups:
            return False
        visitor, host = random.sample(random.choice(same_scr_groups), 2)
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
            ra, rb, app.pet_name(visitor.pet_id), app.pet_name(host.pet_id),
        )

        def _return_visitor():
            if not visitor.isVisible() or getattr(visitor, "dragging", False):
                return
            if hasattr(visitor, "pos_locked") and visitor.pos_locked():
                return
            if float(getattr(visitor, "_manual_place_until", 0.0)) > now:
                return
            visitor.glide_to(orig_xy[0], orig_xy[1])

        def _hug():
            if not (visitor.isVisible() and host.isVisible()) or getattr(visitor, "dragging", False):
                return
            self._face_each_other(visitor, host)
            visitor.play_proc_action("hug_lean", dir_sign=sign_v)
            visitor.say(la)
            _QT.singleShot(1400, lambda: (
                host.play_proc_action("hug_lean", dir_sign=-sign_v), host.say(lb)
            ) if host.isVisible() else None)
            _QT.singleShot(4400, _return_visitor)

        _QT.singleShot(950, _hug)
        return True

    def notify_pet_pampered(self, fav_pet) -> bool:
        """连续宠爱同一只宠物时，旁边另一只气鼓鼓跺脚吃醋。"""
        from PySide6.QtCore import QTimer as _QT
        from petcore.pet import outfits as _OF
        from petcore.pet import social as _PS
        if fav_pet is None or not self.auto_social_enabled():
            return False
        if self._jealousy_tracker is None:
            self._jealousy_tracker = _PS.JealousyTracker()
        if not self._jealousy_tracker.record_and_check(fav_pet.pet_id, time.monotonic()):
            return False
        peer = self._nearest_peer(fav_pet)
        if peer is None or getattr(peer, "_idle_stage", "normal") == "sleep" or getattr(peer, "dragging", False):
            return False
        line = _PS.pick_jealous_line(
            _OF.outfit_role(peer.current_outfit_id()), self._app.pet_name(fav_pet.pet_id),
        )

        def _pout(_p=peer, _l=line):
            if (_p is not None and _p.isVisible() and not getattr(_p, "dragging", False)
                    and getattr(_p, "_idle_stage", "normal") != "sleep"):
                _p.play_proc_action("angry_stomp")
                _p.say(_l)

        _QT.singleShot(1100, _pout)
        return True

    def notify_pet_bumped(self, pet_a, pet_b) -> bool:
        """两只宠物物理互撞弹开时，触发短平快斗嘴与和好彩蛋（12s 冷却）。"""
        from PySide6.QtCore import QTimer as _QT
        from petcore.pet import social as _PS
        if pet_a is None or pet_b is None or not self.auto_social_enabled():
            return False
        now = time.monotonic()
        cd = self._cooldown()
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
        """触发两只可见宠物的双人微剧场互动。"""
        from PySide6.QtCore import QTimer as _QT
        from petcore.pet import outfits as _OF
        from petcore.pet import social as _PS
        if pet_a is None or not pet_a.isVisible():
            return False
        if not force and not manual and not self.auto_social_enabled():
            return False
        limit = None if force else (max(pet_a.width(), 200) + (160 if manual else 140))
        peer = pet_b or self._nearest_peer(pet_a, max_dist=limit)
        if peer is None or peer is pet_a:
            return False
        now = time.monotonic()
        cd = self._cooldown()
        if not force and not cd.can_interact(pet_a.pet_id, peer.pet_id, now, manual=manual):
            return False
        cd.mark_interacted(pet_a.pet_id, peer.pet_id, now)
        self._face_each_other(pet_a, peer)
        ra = _OF.outfit_role(pet_a.current_outfit_id())
        rb = _OF.outfit_role(peer.current_outfit_id())
        la, lb, aa, ab, pkind = _PS.pick_pair_dialogue(
            ra, rb, self._app.pet_name(pet_a.pet_id), self._app.pet_name(peer.pet_id),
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
        """喂食一只宠物时，附近清醒的同伴转头围观并冒馋嘴台词。"""
        from PySide6.QtCore import QTimer as _QT
        from petcore.pet import outfits as _OF
        from petcore.pet import social as _PS
        if fed_pet is None or not self.auto_social_enabled():
            return False
        peer = self._nearest_peer(fed_pet, max_dist=900)
        if peer is None or getattr(peer, "_idle_stage", "normal") == "sleep" or getattr(peer, "dragging", False):
            return False
        now = time.monotonic()
        cd = self._cooldown()
        if not cd.can_feed_envy(now):
            return False
        cd.mark_feed_envy(now)
        line = _PS.pick_feed_envy_line(_OF.outfit_role(peer.current_outfit_id()), food_label)

        def _envy(_p=peer, _line=line):
            if (_p is not None and _p.isVisible() and not getattr(_p, "dragging", False)
                    and getattr(_p, "_idle_stage", "normal") != "sleep"):
                _p.play_proc_action("greet_nod", particle="heart")
                _p.say(_line)

        _QT.singleShot(1100, _envy)
        return True

    def notify_reminder_delivered(self, kind: str = ""):
        """提醒送达时，其余清醒伙伴向主宠转头并轻点头附和。"""
        vis = self._awake_visible_pets()
        if not self._can_ambient_react(vis) or len(vis) < 2:
            return
        anchor = self._app.main_pet if (self._app.main_pet in vis) else vis[0]
        from PySide6.QtCore import QTimer as _QT
        peers = [p for p in vis if p is not anchor]
        for idx, p in enumerate(peers):
            self._face_each_other(p, anchor)
            _QT.singleShot(120 * (idx + 1), lambda _p=p: (
                _p.play_proc_action("greet_nod", particle="star")
                if (_p is not None and _p.isVisible() and not getattr(_p, "dragging", False)) else None
            ))

    def notify_todo_celebrate(self, kind: str = "todo"):
        """待办完成或确认提醒时，全员波浪开心蹦跶 + 1 只伙伴送上庆祝短句（15s 冷却）。"""
        import random
        from petcore.pet import outfits as _OF
        from petcore.pet import social as _PS
        vis = self._awake_visible_pets()
        if not self._can_ambient_react(vis):
            return
        now = time.monotonic()
        if (now - self._last_celebrate_ts) < 15.0:
            return
        self._last_celebrate_ts = now
        self.trigger_group_proc_action("joy_bounce", wave_ms=85)
        if not self.auto_social_enabled():
            return
        cands = [p for p in vis if p is not self._app.main_pet] or vis
        speaker = random.choice(cands)
        speaker.say(_PS.pick_celebrate_line(_OF.outfit_role(speaker.current_outfit_id())))

    def notify_music_changed(self, title: str):
        """灵动岛放歌/切歌时全员原地节拍摇摆，暂停时立刻停止摇摆。"""
        import random
        from petcore.pet import outfits as _OF
        from petcore.pet import social as _PS
        vis = self._awake_visible_pets()
        if not title:
            for p in (self._app.pets or []):
                if p is not None and getattr(p, "_proc_action", None) == "sway_dance":
                    p._proc_action = None
                    p._proc_elapsed = 0.0
                    p._proc_dur = 0.0
            return
        if not self._can_ambient_react(vis):
            return
        self.trigger_group_proc_action("sway_dance", wave_ms=110)
        now = time.monotonic()
        if not self.auto_social_enabled() or (now - self._last_music_react_ts) < 45.0:
            return
        self._last_music_react_ts = now
        speaker = random.choice(vis)
        speaker.say(_PS.pick_music_react_line(_OF.outfit_role(speaker.current_outfit_id()), title))

    def notify_weather_updated(self, weather_state: dict):
        """天气进入雨/雪/高低温时，由 1 只清醒伙伴给一句 0 token 关心（4 小时冷却）。"""
        import random
        from petcore.pet import outfits as _OF
        from petcore.pet import social as _PS
        if not isinstance(weather_state, dict) or not self.auto_social_enabled():
            return
        vis = self._awake_visible_pets()
        if not self._can_ambient_react(vis):
            return
        wtext = str(weather_state.get("weather") or weather_state.get("text") or weather_state.get("summary") or "")
        temp_raw = weather_state.get("temp_c") if "temp_c" in weather_state else weather_state.get("temp")
        try:
            temp_c = float(temp_raw) if temp_raw is not None and str(temp_raw).strip() != "" else None
        except Exception:
            temp_c = None
        speaker = random.choice(vis)
        res = _PS.pick_weather_care_line(_OF.outfit_role(speaker.current_outfit_id()), wtext, temp_c)
        if res is None:
            return
        now = time.monotonic()
        sig = (wtext[:6], int(temp_c) // 10 if temp_c is not None else 0)
        if sig == self._last_weather_care_sig and (now - self._last_weather_care_ts) < 14400.0:
            return
        self._last_weather_care_sig = sig
        self._last_weather_care_ts = now
        act, line = res
        speaker.play_proc_action(act)
        speaker.say(line)

    def maybe_late_night_care(self, vis: list) -> bool:
        """深夜（23:00~04:59）每 90 分钟轻播一次角色打瞌睡 + 护眼早睡关心。"""
        import datetime, random
        from petcore.pet import outfits as _OF
        from petcore.pet import social as _PS
        if not self._can_ambient_react(vis):
            return False
        now = time.monotonic()
        if (now - self._last_late_night_ts) < 5400.0:
            return False
        hour = datetime.datetime.now().hour
        speaker = random.choice(vis)
        res = _PS.pick_late_night_line(_OF.outfit_role(speaker.current_outfit_id()), hour)
        if res is None:
            return False
        self._last_late_night_ts = now
        act, line = res
        speaker.play_proc_action(act)
        speaker.say(line)
        return True

    def trigger_group_proc_action(self, action_name: str, wave_ms: int = 90):
        """让屏幕上所有可见宠物按波浪错峰一起播放程序化动作。"""
        from PySide6.QtCore import QTimer as _QT
        vis = [p for p in (self._app.pets or []) if p is not None and p.isVisible()]
        if not vis:
            vis = [p for p in (self._app.pets or []) if p is not None]
        for idx, p in enumerate(vis):
            if not hasattr(p, "play_proc_action"):
                continue
            delay = idx * max(0, int(wave_ms))
            if delay <= 0:
                p.play_proc_action(action_name)
            else:
                _QT.singleShot(delay, lambda _p=p, _a=action_name: _p.play_proc_action(_a))

    def build_group_interact_menu(self, menu, pet):
        """右键「全员互动」子菜单：只留最常用的 5 个一键动作。"""
        try:
            gm = menu.addMenu("全员互动")
            chat_act = gm.addAction("让她们聊两句", lambda p=pet: self.trigger_pet_social(p, force=True))
            vis_cnt = sum(1 for p in (self._app.pets or []) if p is not None and p.isVisible())
            chat_act.setEnabled(vis_cnt >= 2)
            gm.addAction("立刻找空位", lambda: self._app.avoid_screen_content(force=True))
            gm.addSeparator()
            gm.addAction("全员 · 转圈圈", lambda: self.trigger_group_proc_action("spin_360"))
            gm.addAction("全员 · 节拍摇摆", lambda: self.trigger_group_proc_action("sway_dance"))
            gm.addAction("全员 · 开心蹦跶", lambda: self.trigger_group_proc_action("joy_bounce"))
        except Exception:
            pass
