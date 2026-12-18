# -*- coding: utf-8 -*-
"""本地看屏自动避让实时监控组件（组合注入，替代原 SocialAvoidMixin 的避让部分）。"""
import time


class ScreenAvoidMonitor:
    """持有 PetApp 引用，负责 WinEventHook、600ms 多屏轻量心跳与避让排位执行。"""

    def __init__(self, app):
        self._app = app
        self._win_hooks = []
        self._winevent_proc = None
        self._watch_timer = None
        self._debounce_timer = None
        self._last_hwnd = 0
        self._last_wrect = None
        self._last_run_ts = 0.0
        self._last_scene_fps = {}
        self._last_roi_fps = {}
        self._pending_win_switch = False
        self._last_grace_ids = set()
        self._hover_pet = None
        self._hover_ticks = 0

    @staticmethod
    def win_event_policy(event: int) -> tuple[int, bool] | None:
        """返回需要触发避让的 WinEvent 及其防抖时长、是否为真正的前台切换。"""
        return {
            0x0003: (380, True),   # EVENT_SYSTEM_FOREGROUND
            0x000B: (260, False),  # EVENT_SYSTEM_MOVESIZEEND
            0x0013: (260, False),  # EVENT_SYSTEM_SCROLLINGEND
            0x0017: (260, False),  # EVENT_SYSTEM_MINIMIZEEND
        }.get(int(event))

    def enabled(self) -> bool:
        try:
            return bool(self._app.cfg.get("pet_screen_avoid", False))
        except Exception:
            return False

    def set_enabled(self, on: bool):
        app = self._app
        app.cfg["pet_screen_avoid"] = bool(on)
        app.save_cfg()
        self.sync_watcher()
        if on:
            self.avoid_screen_content(force=True)
        else:
            for p in (app.pets or []):
                if p is not None:
                    p._avoid_on_dense = False
                    if hasattr(p, "set_avoid_rest_opacity"):
                        p.set_avoid_rest_opacity(1.0)
        return True

    def _install_win_event_hooks(self):
        """注册需要的系统事件：前台切换、窗口移动缩放结束和滚动结束。"""
        if self._win_hooks:
            return
        try:
            import ctypes
            from ctypes import wintypes as _wt
            u32 = ctypes.windll.user32
            proc_t = ctypes.WINFUNCTYPE(
                None, _wt.HANDLE, _wt.DWORD, _wt.HWND,
                _wt.LONG, _wt.LONG, _wt.DWORD, _wt.DWORD,
            )

            def _cb(_hk, event, hwnd, id_obj, _id_child, _thr, _ts):
                if not hwnd or id_obj != 0:
                    return
                if self.enabled():
                    policy = self.win_event_policy(event)
                    if policy is None:
                        return
                    delay_ms, is_window_switch = policy
                    self._schedule_settle(
                        delay_ms, window_switch=is_window_switch, reset=is_window_switch,
                    )

            self._winevent_proc = proc_t(_cb)
            flags = 0x0002  # WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS
            events = (0x0003, 0x000B, 0x0013, 0x0017)
            self._win_hooks = [
                h for event in events
                if (h := u32.SetWinEventHook(event, event, 0, self._winevent_proc, 0, 0, flags))
            ]
        except Exception:
            self._win_hooks = []

    def _uninstall_win_event_hooks(self):
        if self._win_hooks:
            try:
                import ctypes
                for h in self._win_hooks:
                    ctypes.windll.user32.UnhookWinEvent(h)
            except Exception:
                pass
        self._win_hooks = []
        self._winevent_proc = None

    def _schedule_settle(self, delay_ms: int = 320, *, window_switch: bool = False, reset: bool = False):
        if window_switch:
            self._pending_win_switch = True
        dtmr = self._debounce_timer
        if dtmr is not None and (reset or not dtmr.isActive()):
            dtmr.start(max(120, int(delay_ms)))

    def on_debounce_fire(self):
        if self._motion_in_progress():
            self._schedule_settle(260)
            return
        sw_chg = bool(self._pending_win_switch)
        self._pending_win_switch = False
        self.avoid_screen_content(force=False, on_window_change=sw_chg)

    def _motion_in_progress(self) -> bool:
        return any(
            p is not None and p.isVisible() and getattr(p, "_glide_target", None) is not None
            for p in (self._app.pets or [])
        )

    def sync_watcher(self):
        """开启看屏自动避让时启用 WinEventHook + 600ms 位置监控；关闭零开销卸载。"""
        from PySide6.QtCore import QTimer as _QT
        if self._app._app_runtime.get("TEST_MODE"):
            return
        if self.enabled():
            if self._watch_timer is None:
                tmr = _QT()
                tmr.setInterval(600)
                tmr.timeout.connect(self._on_watch_tick)
                self._watch_timer = tmr
                self._debounce_timer = _QT()
                self._debounce_timer.setSingleShot(True)
                self._debounce_timer.setInterval(360)
                self._debounce_timer.timeout.connect(self.on_debounce_fire)
            self._install_win_event_hooks()
            if not self._watch_timer.isActive():
                self._watch_timer.start()
        else:
            self.shutdown()

    def shutdown(self):
        """退出或关闭避让时彻底卸载 Win32 钩子并停止监控定时器。"""
        self._uninstall_win_event_hooks()
        for tmr in (self._watch_timer, self._debounce_timer):
            if tmr is not None and tmr.isActive():
                try:
                    tmr.stop()
                except Exception:
                    pass

    @staticmethod
    def group_pets_by_screen(vis: list):
        from PySide6.QtWidgets import QApplication
        groups = {}
        for p in vis:
            scr = p.screen() or QApplication.primaryScreen()
            if scr is None:
                continue
            groups.setdefault(id(scr), [scr, []])[1].append(p)
        return list(groups.values())

    @staticmethod
    def _pet_avoid_state(pet) -> dict:
        st = getattr(pet, "_avoid_calm_state", None)
        if not isinstance(st, dict):
            st = {"settle_until": 0.0, "quiet_until": 0.0, "recent_moves": [], "deferred": False}
            pet._avoid_calm_state = st
        return st

    def _check_screen_dirty_tick(self, vis: list):
        """600ms 多屏轻量监控心跳：Qt C++ 侧缩至 192w 判场景切换/局部 ROI。"""
        from petcore.island.screen_avoid import (
            _SCENE_CUT_RATIO,
            pet_roi_fingerprints,
            roi_fingerprints_changed,
            scene_changed_ratio,
            screen_fingerprint,
        )
        if any(getattr(p, "_glide_target", None) is not None for p in vis):
            return
        for p in vis:
            if not getattr(p, "_avoid_on_dense", False) and hasattr(p, "set_avoid_rest_opacity"):
                p.set_avoid_rest_opacity(1.0)
        now = time.monotonic()
        cur_grace = {p.pet_id for p in vis if hasattr(p, "can_auto_avoid") and not p.can_auto_avoid()}
        grace_released = bool(self._last_grace_ids - cur_grace)
        self._last_grace_ids = cur_grace

        deferred_ready = any(
            self._pet_avoid_state(p).get("deferred")
            and now >= max(float(self._pet_avoid_state(p).get("settle_until", 0.0)),
                           float(self._pet_avoid_state(p).get("quiet_until", 0.0)))
            for p in vis
        )

        need_roi_check = False
        for scr, grp in self.group_pets_by_screen(vis):
            if self.is_fullscreen_media_active(scr):
                continue
            img = self._grab_screen_pil(scr, max_w=192)
            if img is None:
                continue
            sid = id(scr)
            geo = scr.availableGeometry()
            srect = (geo.left(), geo.top(), geo.width(), geo.height())
            scene_fp = screen_fingerprint(img, srect, [(p.x(), p.y(), p.width(), p.height()) for p in grp])
            if scene_changed_ratio(self._last_scene_fps.get(sid), scene_fp) >= _SCENE_CUT_RATIO:
                self._last_scene_fps[sid] = scene_fp
                self._schedule_settle(380)
                return
            specs = [{
                "id": p.pet_id, "w": p.width(), "h": p.height(),
                "bubble_h": int(p._bubble_area_h()) if hasattr(p, "_bubble_area_h") else 0,
                "x": p.x(), "y": p.y(),
            } for p in grp]
            cur_fps = pet_roi_fingerprints(img, srect, specs)
            if roi_fingerprints_changed(self._last_roi_fps.get(sid), cur_fps):
                self._last_roi_fps[sid] = cur_fps
                need_roi_check = True

        if self._debounce_timer is not None and self._debounce_timer.isActive():
            return
        if need_roi_check or grace_released or deferred_ready:
            self._schedule_settle(260, window_switch=False)

    def _on_watch_tick(self):
        """实时监控主心跳：UIPI 兜底切窗检测 + 密集区鼠标悬停礼让 + 掩膜帧差分。"""
        app = self._app
        if not self.enabled():
            return
        if getattr(app, "_look_request", None) is not None or getattr(app, "_region_selector", None) is not None:
            return
        try:
            import ctypes, ctypes.wintypes as _wt, os
            from PySide6.QtCore import Qt
            from PySide6.QtGui import QCursor
            from PySide6.QtWidgets import QApplication
            if (QApplication.mouseButtons() != Qt.MouseButton.NoButton
                    or (QApplication.keyboardModifiers() & Qt.KeyboardModifier.AltModifier)):
                self._hover_pet = None
                self._hover_ticks = 0
                return
            vis = [p for p in (app.pets or []) if p is not None and p.isVisible() and not getattr(p, "dragging", False)]
            if not vis:
                return
            u32 = ctypes.windll.user32
            hwnd = u32.GetForegroundWindow()
            if hwnd and u32.IsWindowVisible(hwnd):
                pid = ctypes.c_ulong(0)
                u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value != os.getpid():
                    rect = _wt.RECT()
                    wrect = (rect.left, rect.top, rect.right, rect.bottom) if u32.GetWindowRect(hwnd, ctypes.byref(rect)) else None
                    rect_moved = (
                        wrect is not None and self._last_wrect is not None
                        and any(abs(wrect[i] - self._last_wrect[i]) >= 40 for i in range(4))
                    )
                    if hwnd != self._last_hwnd or rect_moved:
                        switched = hwnd != self._last_hwnd
                        self._last_hwnd = hwnd
                        self._last_wrect = wrect
                        self._schedule_settle(
                            380 if switched else 260,
                            window_switch=switched,
                            reset=switched,
                        )
            pt = QCursor.pos()
            hit = None
            for p in vis:
                if not p.can_auto_avoid() or not getattr(p, "_avoid_on_dense", False):
                    continue
                bh = int(p._bubble_area_h()) if hasattr(p, "_bubble_area_h") else 0
                if p.x() <= pt.x() <= p.x() + p.width() and p.y() + bh <= pt.y() <= p.y() + p.height():
                    hit = p
                    break
            if hit is not None and hit is self._hover_pet:
                self._hover_ticks += 1
                if self._hover_ticks >= 2:
                    self._hover_pet = None
                    self._hover_ticks = 0
                    self.avoid_single_pet(hit, (pt.x(), pt.y()))
                    return
            else:
                self._hover_pet = hit
                self._hover_ticks = 0
            self._check_screen_dirty_tick(vis)
        except Exception:
            pass

    def avoid_single_pet(self, pet, cursor_xy=None) -> bool:
        """鼠标悬停挡住密集卡片时，仅把这一只宠物平滑挪到附近低干扰位。"""
        from PySide6.QtWidgets import QApplication
        from petcore.island.screen_avoid import pet_roi_fingerprints, plan_screen_avoid
        app = self._app
        if pet is None or not pet.isVisible() or not pet.can_auto_avoid():
            return False
        scr = pet.screen() or QApplication.primaryScreen()
        if scr is None or self.is_fullscreen_media_active(scr):
            return False
        img = self._grab_screen_pil(scr, max_w=960)
        if img is None:
            return False
        geo = scr.availableGeometry()
        srect = (geo.left(), geo.top(), geo.width(), geo.height())
        fixed = []
        for other in (app.pets or []):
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
        mask_self = not app.is_enabled("capture_hide") if hasattr(app, "is_enabled") else True
        fg_rect = self.active_external_fg_rect(scr)
        plan = plan_screen_avoid(
            img, srect, spec, force_move=True, mask_self=mask_self, fixed_rects=fixed, fg_rect=fg_rect,
        )
        info = plan.get(pet.pet_id)
        if info:
            xy = info["xy"]
            rest_op = 0.38 if info["dense"] else 1.0
            pet._avoid_on_dense = bool(info["dense"])
            if abs(xy[0] - pet.x()) > 16 or abs(xy[1] - pet.y()) > 16:
                pet.glide_to(xy[0], xy[1], rest_opacity=rest_op)
                now = time.monotonic()
                self._pet_avoid_state(pet)["settle_until"] = now + 8.0
                if hasattr(pet, "mark_manual_placed"):
                    pet.mark_manual_placed(6.0)
                moved_spec = [dict(spec[0], x=xy[0], y=xy[1])]
                self._last_roi_fps[id(scr)] = pet_roi_fingerprints(img, srect, moved_spec)
                return True
        return False

    @staticmethod
    def _grab_screen_pil(screen, max_w: int = 960):
        """在 Qt C++ 侧先按 DPI 裁剪至 availableGeometry 再缩至 max_w。"""
        from PIL import Image
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QImage
        pix = screen.grabWindow(0)
        if pix.isNull():
            return None
        full = screen.geometry()
        avail = screen.availableGeometry()
        pw, ph = pix.width(), pix.height()
        if full.width() > 0 and full.height() > 0 and avail != full:
            rx, ry = pw / float(full.width()), ph / float(full.height())
            x0 = max(0, min(pw - 1, int(round((avail.left() - full.left()) * rx))))
            y0 = max(0, min(ph - 1, int(round((avail.top() - full.top()) * ry))))
            cw = max(1, min(pw - x0, int(round(avail.width() * rx))))
            ch = max(1, min(ph - y0, int(round(avail.height() * ry))))
            if (x0, y0, cw, ch) != (0, 0, pw, ph):
                pix = pix.copy(x0, y0, cw, ch)
        if max_w > 0 and pix.width() > max_w:
            pix = pix.scaledToWidth(int(max_w), Qt.TransformationMode.FastTransformation)
        qimg = pix.toImage().convertToFormat(QImage.Format.Format_RGB888)
        iw, ih, bpl = qimg.width(), qimg.height(), qimg.bytesPerLine()
        return Image.frombytes("RGB", (iw, ih), bytes(qimg.constBits()), "raw", "RGB", bpl)

    @staticmethod
    def active_external_fg_rect(screen):
        """获取当前外部前台活动窗口的逻辑坐标矩形 (wl, wt, wr, wb)。"""
        try:
            import ctypes, ctypes.wintypes as _wt, os
            u32 = ctypes.windll.user32
            hwnd = u32.GetForegroundWindow()
            if not hwnd or not u32.IsWindowVisible(hwnd) or u32.IsIconic(hwnd):
                return None
            pid = ctypes.c_ulong(0)
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == os.getpid():
                return None
            rect = _wt.RECT()
            if not u32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return None
            dpr = max(1.0, float(screen.devicePixelRatio() if screen is not None else 1.0))
            return (
                int(round(rect.left / dpr)), int(round(rect.top / dpr)),
                int(round(rect.right / dpr)), int(round(rect.bottom / dpr)),
            )
        except Exception:
            return None

    def is_fullscreen_media_active(self, screen) -> bool:
        """检测外部前台窗口是否覆盖整块物理屏（全屏看视频/游戏）。"""
        fg = self.active_external_fg_rect(screen)
        if not fg or screen is None:
            return False
        full = screen.geometry()
        wl, wt, wr, wb = fg
        return (wl <= full.left() + 2 and wt <= full.top() + 2
                and wr >= full.right() - 2 and wb >= full.bottom() - 2)

    def _apply_avoid_plan(self, movable: list, plan: dict, now: float, *, force: bool, on_window_change: bool) -> int:
        from petcore.island.screen_avoid import decide_pet_avoid_action
        moved = 0
        for p in movable:
            info = plan.get(p.pet_id)
            if not info:
                continue
            tx, ty = info["xy"]
            st = self._pet_avoid_state(p)
            action, rest_op, _deferred = decide_pet_avoid_action(
                info, st, now, force=force, window_switch=on_window_change,
            )
            p._avoid_on_dense = (rest_op < 0.99)
            if action == "move":
                if hasattr(p, "glide_to"):
                    p.glide_to(tx, ty, rest_opacity=rest_op)
                else:
                    p.set_position(tx, ty)
                if hasattr(p, "perch_enabled") and p.perch_enabled():
                    wrect = getattr(p, "_last_ext_wrect", None)
                    p._perch_manual_hold_rect = wrect or ()
                    p._perch_target = None
                moved += 1
            elif hasattr(p, "set_avoid_rest_opacity"):
                p.set_avoid_rest_opacity(rest_op)
        return moved

    def _avoid_screen_group(self, scr, grp: list, now: float, *, force: bool, on_window_change: bool) -> int:
        from petcore.island.screen_avoid import pet_roi_fingerprints, plan_screen_avoid, screen_fingerprint
        app = self._app
        if not force and self.is_fullscreen_media_active(scr):
            return 0
        img = self._grab_screen_pil(scr, max_w=960)
        if img is None:
            return 0
        sid = id(scr)
        geo = scr.availableGeometry()
        srect = (geo.left(), geo.top(), geo.width(), geo.height())
        all_specs = [{
            "id": p.pet_id, "w": p.width(), "h": p.height(),
            "bubble_h": int(p._bubble_area_h()) if hasattr(p, "_bubble_area_h") else 0,
            "x": p.x(), "y": p.y(),
        } for p in grp]
        self._last_scene_fps[sid] = screen_fingerprint(img, srect, [(p.x(), p.y(), p.width(), p.height()) for p in grp])
        self._last_roi_fps[sid] = pet_roi_fingerprints(img, srect, all_specs)
        fg_rect = self.active_external_fg_rect(scr)
        movable = []
        for p in grp:
            hold_fg = getattr(p, "_avoid_hold_fg_rect", None)
            if hold_fg is not None:
                if fg_rect and len(hold_fg) == 4 and all(abs(fg_rect[i] - hold_fg[i]) <= 8 for i in range(4)):
                    if not force:
                        continue
                else:
                    p._avoid_hold_fg_rect = None
            if not (force or (hasattr(p, "can_auto_avoid") and p.can_auto_avoid())):
                continue
            if (not force and hasattr(p, "perch_enabled") and p.perch_enabled()
                    and getattr(p, "_perch_active", False)
                    and getattr(p, "_perch_side", "corner") != "corner"):
                continue
            movable.append(p)
        if not movable:
            return 0
        fixed = []
        for p in grp:
            if p not in movable:
                pbh = int(p._bubble_area_h()) if hasattr(p, "_bubble_area_h") else 0
                fixed.append((p.x(), p.y() + pbh, p.width(), max(60, p.height() - pbh)))
        mov_ids = {p.pet_id for p in movable}
        pet_specs = [sp for sp in all_specs if sp["id"] in mov_ids]
        mask_self = not app.is_enabled("capture_hide") if hasattr(app, "is_enabled") else True
        plan = plan_screen_avoid(
            img, srect, pet_specs,
            force_move=force, mask_self=mask_self, fixed_rects=fixed, fg_rect=fg_rect,
        )
        return self._apply_avoid_plan(movable, plan, now, force=force, on_window_change=on_window_change)

    def avoid_screen_content(self, *, force: bool = False, on_window_change: bool = False) -> bool:
        """多屏独立增量避让（0 token）：按显示器分组各自截屏排位。"""
        app = self._app
        if getattr(app, "_look_request", None) is not None or getattr(app, "_region_selector", None) is not None:
            return False
        if self._motion_in_progress():
            return False
        now = time.monotonic()
        min_gap = 0.45 if on_window_change else 1.2
        if not force and (now - self._last_run_ts) < min_gap:
            return False
        vis = [
            p for p in (app.pets or [])
            if p is not None and p.isVisible() and not getattr(p, "dragging", False)
        ]
        if not vis:
            return False
        self._last_run_ts = now
        moved = 0
        for scr, grp in self.group_pets_by_screen(vis):
            moved += self._avoid_screen_group(scr, grp, now, force=force, on_window_change=on_window_change)
        if force and moved > 0 and app.main_pet is not None:
            app.main_pet.say("看了一眼屏幕，大家先挪到空白处不挡你啦～")
        return moved > 0

    def tick(self) -> bool:
        if not self.enabled():
            return False
        return self.avoid_screen_content(force=False)
