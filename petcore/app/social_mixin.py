# -*- coding: utf-8 -*-
"""多宠社交互动、全员程序化动作与本地看屏自动避让 Mixin（从 app_controls.py 拆出）。"""
import time


class SocialAvoidMixin:
    """挂接在 ControlsDomain 上，承载多宠社交微剧场与看屏防遮挡能力。"""

    @staticmethod
    def _avoid_win_event_policy(event: int) -> tuple[int, bool] | None:
        """返回需要触发避让的 WinEvent 及其防抖时长、是否为真正的前台切换。"""
        return {
            0x0003: (380, True),   # EVENT_SYSTEM_FOREGROUND
            0x000B: (260, False),  # EVENT_SYSTEM_MOVESIZEEND
            0x0013: (260, False),  # EVENT_SYSTEM_SCROLLINGEND
            0x0017: (260, False),  # EVENT_SYSTEM_MINIMIZEEND
        }.get(int(event))

    def _social_cooldown(self):
        cd = getattr(self, "_pet_social_cd", None)
        if cd is None:
            from petcore.pet.social import SocialCooldown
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
        else:
            for p in (self.pets or []):
                if p is not None:
                    p._avoid_on_dense = False
                    if hasattr(p, "set_avoid_rest_opacity"):
                        p.set_avoid_rest_opacity(1.0)
        return True

    def _install_win_event_hooks(self):
        """注册需要的系统事件：前台切换、窗口移动缩放结束和滚动结束。"""
        if getattr(self, "_avoid_win_hooks", None):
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
                if self.screen_avoid_enabled():
                    policy = self._avoid_win_event_policy(event)
                    if policy is None:
                        return
                    delay_ms, is_window_switch = policy
                    self._schedule_avoid_settle(
                        delay_ms, window_switch=is_window_switch, reset=is_window_switch,
                    )

            self._avoid_winevent_proc = proc_t(_cb)
            flags = 0x0002  # WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS
            events = (0x0003, 0x000B, 0x0013, 0x0017)
            self._avoid_win_hooks = [
                h for event in events
                if (h := u32.SetWinEventHook(event, event, 0, self._avoid_winevent_proc, 0, 0, flags))
            ]
        except Exception:
            self._avoid_win_hooks = []

    def _uninstall_win_event_hooks(self):
        hooks = getattr(self, "_avoid_win_hooks", None) or []
        if hooks:
            try:
                import ctypes
                for h in hooks:
                    ctypes.windll.user32.UnhookWinEvent(h)
            except Exception:
                pass
        self._avoid_win_hooks = []
        self._avoid_winevent_proc = None

    def _schedule_avoid_settle(self, delay_ms: int = 320, *, window_switch: bool = False, reset: bool = False):
        if window_switch:
            self._avoid_pending_win_switch = True
        dtmr = getattr(self, "_avoid_debounce_timer", None)
        if dtmr is not None and (reset or not dtmr.isActive()):
            dtmr.start(max(120, int(delay_ms)))

    def _on_avoid_debounce_fire(self):
        if self._avoid_motion_in_progress():
            # Keep the coalesced event until all avoidance glides have finished.
            self._schedule_avoid_settle(260)
            return
        sw_chg = bool(getattr(self, "_avoid_pending_win_switch", False))
        self._avoid_pending_win_switch = False
        self.avoid_screen_content(force=False, on_window_change=sw_chg)

    def _avoid_motion_in_progress(self) -> bool:
        return any(
            p is not None and p.isVisible() and getattr(p, "_glide_target", None) is not None
            for p in (self.pets or [])
        )

    def _sync_avoid_watcher(self):
        """开启看屏自动避让时启用 WinEventHook + 600ms 位置监控（场景切换 + 局部 ROI）；关闭零开销卸载。"""
        from PySide6.QtCore import QTimer as _QT
        if self._app_runtime.get("TEST_MODE"):
            return
        tmr = getattr(self, "_avoid_watch_timer", None)
        if self.screen_avoid_enabled():
            if tmr is None:
                tmr = _QT()
                tmr.setInterval(600)
                tmr.timeout.connect(self._on_avoid_watch_tick)
                self._avoid_watch_timer = tmr
                self._avoid_debounce_timer = _QT()
                self._avoid_debounce_timer.setSingleShot(True)
                self._avoid_debounce_timer.setInterval(360)
                self._avoid_debounce_timer.timeout.connect(self._on_avoid_debounce_fire)
                self._last_avoid_hwnd = 0
                self._last_avoid_wrect = None
                self._last_avoid_run_ts = 0.0
                self._last_avoid_scene_fps = {}
                self._last_avoid_roi_fps = {}
                self._avoid_pending_win_switch = False
                self._last_grace_ids = set()
                self._hover_avoid_pet = None
                self._hover_avoid_ticks = 0
            self._install_win_event_hooks()
            if not tmr.isActive():
                tmr.start()
        else:
            self.shutdown_screen_avoid()

    def shutdown_screen_avoid(self):
        """退出或关闭避让时彻底卸载 Win32 钩子并停止监控定时器，杜绝退出瞬间野回调。"""
        self._uninstall_win_event_hooks()
        for name in ("_avoid_watch_timer", "_avoid_debounce_timer"):
            tmr = getattr(self, name, None)
            if tmr is not None and tmr.isActive():
                try:
                    tmr.stop()
                except Exception:
                    pass

    @staticmethod
    def _group_pets_by_screen(vis: list):
        from PySide6.QtWidgets import QApplication
        groups = {}
        for p in vis:
            scr = p.screen() or QApplication.primaryScreen()
            if scr is None:
                continue
            groups.setdefault(id(scr), [scr, []])[1].append(p)
        return list(groups.values())

    def _pet_avoid_state(self, pet) -> dict:
        st = getattr(pet, "_avoid_calm_state", None)
        if not isinstance(st, dict):
            st = {"settle_until": 0.0, "quiet_until": 0.0, "recent_moves": [], "deferred": False}
            pet._avoid_calm_state = st
        return st

    def _check_screen_dirty_tick(self, vis: list):
        """600ms 多屏轻量监控心跳：Qt C++ 侧缩至 192w (~60KB) 判场景切换/局部 ROI，零大图带宽浪费。"""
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
        prev_grace = getattr(self, "_last_grace_ids", set())
        self._last_grace_ids = cur_grace
        grace_released = bool(prev_grace - cur_grace)

        deferred_ready = any(
            self._pet_avoid_state(p).get("deferred")
            and now >= max(float(self._pet_avoid_state(p).get("settle_until", 0.0)),
                           float(self._pet_avoid_state(p).get("quiet_until", 0.0)))
            for p in vis
        )
        scene_map = getattr(self, "_last_avoid_scene_fps", None)
        if not isinstance(scene_map, dict):
            scene_map = {}
            self._last_avoid_scene_fps = scene_map
        roi_map = getattr(self, "_last_avoid_roi_fps", None)
        if not isinstance(roi_map, dict):
            roi_map = {}
            self._last_avoid_roi_fps = roi_map

        need_roi_check = False
        for scr, grp in self._group_pets_by_screen(vis):
            if self._is_fullscreen_media_active(scr):
                continue
            img = self._grab_screen_pil(scr, max_w=192)
            if img is None:
                continue
            sid = id(scr)
            geo = scr.availableGeometry()
            srect = (geo.left(), geo.top(), geo.width(), geo.height())
            scene_fp = screen_fingerprint(img, srect, [(p.x(), p.y(), p.width(), p.height()) for p in grp])
            if scene_changed_ratio(scene_map.get(sid), scene_fp) >= _SCENE_CUT_RATIO:
                scene_map[sid] = scene_fp
                self._schedule_avoid_settle(380)
                return
            specs = [{
                "id": p.pet_id, "w": p.width(), "h": p.height(),
                "bubble_h": int(p._bubble_area_h()) if hasattr(p, "_bubble_area_h") else 0,
                "x": p.x(), "y": p.y(),
            } for p in grp]
            cur_fps = pet_roi_fingerprints(img, srect, specs)
            if roi_fingerprints_changed(roi_map.get(sid), cur_fps):
                roi_map[sid] = cur_fps
                need_roi_check = True

        dtmr = getattr(self, "_avoid_debounce_timer", None)
        if dtmr is not None and dtmr.isActive():
            return
        if need_roi_check or grace_released or deferred_ready:
            self._schedule_avoid_settle(260, window_switch=False)

    def _on_avoid_watch_tick(self):
        """实时监控主心跳：① UIPI 兜底切窗检测；② 满屏密集区鼠标悬停礼让；③ 64x36 掩膜帧差分监控。"""
        if not self.screen_avoid_enabled():
            return
        if getattr(self, "_look_request", None) is not None or getattr(self, "_region_selector", None) is not None:
            return
        try:
            import ctypes, ctypes.wintypes as _wt, os
            from PySide6.QtCore import Qt
            from PySide6.QtGui import QCursor
            from PySide6.QtWidgets import QApplication
            if (QApplication.mouseButtons() != Qt.MouseButton.NoButton
                    or (QApplication.keyboardModifiers() & Qt.KeyboardModifier.AltModifier)):
                self._hover_avoid_pet = None
                self._hover_avoid_ticks = 0
                return
            vis = [p for p in (self.pets or []) if p is not None and p.isVisible() and not getattr(p, "dragging", False)]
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
                    prev_hwnd = getattr(self, "_last_avoid_hwnd", 0)
                    prev_rect = getattr(self, "_last_avoid_wrect", None)
                    rect_moved = (
                        wrect is not None and prev_rect is not None
                        and any(abs(wrect[i] - prev_rect[i]) >= 40 for i in range(4))
                    )
                    if hwnd != prev_hwnd or rect_moved:
                        self._last_avoid_hwnd = hwnd
                        self._last_avoid_wrect = wrect
                        switched = hwnd != prev_hwnd
                        self._schedule_avoid_settle(
                            380 if switched else 260,
                            window_switch=switched,
                            reset=switched,
                        )
            # 仅当宠物不得已停在密集内容上 (_avoid_on_dense=True) 时，鼠标悬停 1.5s 自动让位；纯空白区不躲鼠标方便点击互动
            pt = QCursor.pos()
            hit = None
            for p in vis:
                if not p.can_auto_avoid() or not getattr(p, "_avoid_on_dense", False):
                    continue
                bh = int(p._bubble_area_h()) if hasattr(p, "_bubble_area_h") else 0
                if p.x() <= pt.x() <= p.x() + p.width() and p.y() + bh <= pt.y() <= p.y() + p.height():
                    hit = p
                    break
            if hit is not None and hit is getattr(self, "_hover_avoid_pet", None):
                self._hover_avoid_ticks = int(getattr(self, "_hover_avoid_ticks", 0)) + 1
                if self._hover_avoid_ticks >= 2:
                    self._hover_avoid_pet = None
                    self._hover_avoid_ticks = 0
                    self.avoid_single_pet(hit, (pt.x(), pt.y()))
                    return
            else:
                self._hover_avoid_pet = hit
                self._hover_avoid_ticks = 0
            self._check_screen_dirty_tick(vis)
        except Exception:
            pass

    def avoid_single_pet(self, pet, cursor_xy=None) -> bool:
        """鼠标悬停挡住身后密集卡片时，仅把这一只宠物平滑挪到附近低干扰位，并给 6s 防回弹保护。"""
        from PySide6.QtWidgets import QApplication
        from petcore.island.screen_avoid import pet_roi_fingerprints, plan_screen_avoid
        if pet is None or not pet.isVisible() or not pet.can_auto_avoid():
            return False
        scr = pet.screen() or QApplication.primaryScreen()
        if scr is None or self._is_fullscreen_media_active(scr):
            return False
        img = self._grab_screen_pil(scr, max_w=960)
        if img is None:
            return False
        geo = scr.availableGeometry()
        srect = (geo.left(), geo.top(), geo.width(), geo.height())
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
        fg_rect = self._active_external_fg_rect(scr)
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
                roi_map = getattr(self, "_last_avoid_roi_fps", None)
                if isinstance(roi_map, dict):
                    moved_spec = [dict(spec[0], x=xy[0], y=xy[1])]
                    roi_map[id(scr)] = pet_roi_fingerprints(img, srect, moved_spec)
                return True
        return False

    def _grab_screen_pil(self, screen, max_w: int = 960):
        """在 Qt C++ 侧先按 DPI 裁剪至 availableGeometry 再缩至 max_w，避免 2K/4K 屏高带宽整图拷贝。"""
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

    def _active_external_fg_rect(self, screen):
        """获取当前外部前台活动窗口的逻辑坐标矩形 (wl, wt, wr, wb)，供浮动小窗场景优先退到桌面背景。"""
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

    def _is_fullscreen_media_active(self, screen) -> bool:
        """检测外部前台窗口是否覆盖整块物理屏（全屏看视频/游戏），自动暂停避让不抢注意力。"""
        fg = self._active_external_fg_rect(screen)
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
        if not force and self._is_fullscreen_media_active(scr):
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
        scene_map = getattr(self, "_last_avoid_scene_fps", None)
        if not isinstance(scene_map, dict):
            scene_map = {}
            self._last_avoid_scene_fps = scene_map
        roi_map = getattr(self, "_last_avoid_roi_fps", None)
        if not isinstance(roi_map, dict):
            roi_map = {}
            self._last_avoid_roi_fps = roi_map
        scene_map[sid] = screen_fingerprint(img, srect, [(p.x(), p.y(), p.width(), p.height()) for p in grp])
        roi_map[sid] = pet_roi_fingerprints(img, srect, all_specs)
        fg_rect = self._active_external_fg_rect(scr)
        # 正在非最大化窗口外侧边趴窗、或刚在当前同窗内手动微调过趴窗位置的宠物，不与看屏避让互抢坐标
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
        mask_self = not self.is_enabled("capture_hide") if hasattr(self, "is_enabled") else True
        plan = plan_screen_avoid(
            img, srect, pet_specs,
            force_move=force, mask_self=mask_self, fixed_rects=fixed, fg_rect=fg_rect,
        )
        return self._apply_avoid_plan(movable, plan, now, force=force, on_window_change=on_window_change)

    def avoid_screen_content(self, *, force: bool = False, on_window_change: bool = False) -> bool:
        """多屏独立增量避让（0 token）：按显示器分组各自截屏排位，与外侧趴窗和平共处。"""
        if getattr(self, "_look_request", None) is not None or getattr(self, "_region_selector", None) is not None:
            return False
        if self._avoid_motion_in_progress():
            return False
        now = time.monotonic()
        min_gap = 0.45 if on_window_change else 1.2
        if not force and (now - float(getattr(self, "_last_avoid_run_ts", 0.0))) < min_gap:
            return False
        vis = [
            p for p in (self.pets or [])
            if p is not None and p.isVisible() and not getattr(p, "dragging", False)
        ]
        if not vis:
            return False
        self._last_avoid_run_ts = now
        moved = 0
        for scr, grp in self._group_pets_by_screen(vis):
            moved += self._avoid_screen_group(scr, grp, now, force=force, on_window_change=on_window_change)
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
        """周期性检查偶遇的多只可见宠物，满足冷却且非免打扰/非全屏媒体时自动面对面小对话。"""
        if not self.auto_social_enabled():
            return False
        if hasattr(self, "_in_dnd") and self._in_dnd():
            return False
        vis = [
            p for p in (self.pets or [])
            if p is not None and p.isVisible()
            and not getattr(p, "dragging", False)
            and getattr(p, "_idle_stage", "normal") != "sleep"
        ]
        if len(vis) < 2:
            return False
        from PySide6.QtWidgets import QApplication
        scr = vis[0].screen() or QApplication.primaryScreen()
        if scr is not None and self._is_fullscreen_media_active(scr):
            return False
        for p in vis:
            if self.trigger_pet_social(p, manual=False, force=False):
                return True
        if self.maybe_late_night_care(vis):
            return True
        return self._try_pet_visit(vis)

    def _try_pet_visit(self, vis: list) -> bool:
        """空闲宠物低频主动串门：同屏随机挑两只贴贴蹭蹭+聊两句，4.5s 后若未被手动拖拽/锁定则回位。"""
        if self.screen_avoid_enabled():
            return False
        import random
        from PySide6.QtCore import QTimer as _QT
        from petcore.pet import outfits as _OF
        from petcore.pet import social as _PS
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
        # 仅在同一显示器上的空闲宠物间随机配对，避免跨屏串门或永远只挑前两只
        same_scr_groups = [grp for _scr, grp in self._group_pets_by_screen(free) if len(grp) >= 2]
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
            ra, rb, self.pet_name(visitor.pet_id), self.pet_name(host.pet_id),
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
        """连续宠爱同一只宠物（摸头/戳脸/喂食）时，旁边另一只气鼓鼓跺脚吃醋。"""
        from PySide6.QtCore import QTimer as _QT
        from petcore.pet import outfits as _OF
        from petcore.pet import social as _PS
        if fav_pet is None or not self.auto_social_enabled():
            return False
        tr = getattr(self, "_jealousy_tracker", None)
        if tr is None:
            tr = _PS.JealousyTracker()
            self._jealousy_tracker = tr
        if not tr.record_and_check(fav_pet.pet_id, time.monotonic()):
            return False
        peer = self._nearest_peer(fav_pet)
        if peer is None or getattr(peer, "_idle_stage", "normal") == "sleep" or getattr(peer, "dragging", False):
            return False
        line = _PS.pick_jealous_line(_OF.outfit_role(peer.current_outfit_id()), self.pet_name(fav_pet.pet_id))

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
        """喂食一只宠物时，附近清醒的同伴转头围观并冒馋嘴台词（尊重自动聊天开关与冷却防刷屏）。"""
        from PySide6.QtCore import QTimer as _QT
        from petcore.pet import outfits as _OF
        from petcore.pet import social as _PS
        if fed_pet is None or not self.auto_social_enabled():
            return False
        peer = self._nearest_peer(fed_pet, max_dist=900)
        if peer is None or getattr(peer, "_idle_stage", "normal") == "sleep" or getattr(peer, "dragging", False):
            return False
        now = time.monotonic()
        cd = self._social_cooldown()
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

    def _awake_visible_pets(self):
        return [
            p for p in (self.pets or [])
            if p is not None and p.isVisible()
            and not getattr(p, "dragging", False)
            and getattr(p, "_idle_stage", "normal") != "sleep"
        ]

    def _can_ambient_react(self, vis: list) -> bool:
        if self._app_runtime.get("TEST_MODE") or not vis:
            return False
        if hasattr(self, "_in_dnd") and self._in_dnd():
            return False
        from PySide6.QtWidgets import QApplication
        scr = vis[0].screen() or QApplication.primaryScreen()
        return not (scr is not None and self._is_fullscreen_media_active(scr))

    def notify_reminder_delivered(self, kind: str = ""):
        """提醒送达时，其余清醒伙伴向主宠转头并轻点头附和（0 token、不抢气泡、不移动坐标）。"""
        vis = self._awake_visible_pets()
        if not self._can_ambient_react(vis) or len(vis) < 2:
            return
        anchor = self.main_pet if (self.main_pet in vis) else vis[0]
        from PySide6.QtCore import QTimer as _QT
        peers = [p for p in vis if p is not anchor]
        for idx, p in enumerate(peers):
            self._face_each_other(p, anchor)
            _QT.singleShot(120 * (idx + 1), lambda _p=p: (
                _p.play_proc_action("greet_nod", particle="star")
                if (_p is not None and _p.isVisible() and not getattr(_p, "dragging", False)) else None
            ))

    def notify_todo_celebrate(self, kind: str = "todo"):
        """待办完成或确认提醒时，全员波浪开心蹦跶 + 1 只伙伴送上一句 0 token 庆祝短句（15s 冷却）。"""
        import random
        from petcore.pet import outfits as _OF
        from petcore.pet import social as _PS
        vis = self._awake_visible_pets()
        if not self._can_ambient_react(vis):
            return
        now = time.monotonic()
        if (now - float(getattr(self, "_last_celebrate_ts", -1e9))) < 15.0:
            return
        self._last_celebrate_ts = now
        self.trigger_group_proc_action("joy_bounce", wave_ms=85)
        if not self.auto_social_enabled():
            return
        cands = [p for p in vis if p is not self.main_pet] or vis
        speaker = random.choice(cands)
        speaker.say(_PS.pick_celebrate_line(_OF.outfit_role(speaker.current_outfit_id())))

    def notify_music_changed(self, title: str):
        """灵动岛放歌/切歌时全员原地节拍摇摆（兼容看屏避让），暂停时立刻停止摇摆。"""
        import random
        from petcore.pet import outfits as _OF
        from petcore.pet import social as _PS
        vis = self._awake_visible_pets()
        if not title:
            for p in (self.pets or []):
                if p is not None and getattr(p, "_proc_action", None) == "sway_dance":
                    p._proc_action = None
                    p._proc_elapsed = 0.0
                    p._proc_dur = 0.0
            return
        if not self._can_ambient_react(vis):
            return
        self.trigger_group_proc_action("sway_dance", wave_ms=110)
        now = time.monotonic()
        if not self.auto_social_enabled() or (now - float(getattr(self, "_last_music_react_ts", -1e9))) < 45.0:
            return
        self._last_music_react_ts = now
        speaker = random.choice(vis)
        speaker.say(_PS.pick_music_react_line(_OF.outfit_role(speaker.current_outfit_id()), title))

    def notify_weather_updated(self, weather_state: dict):
        """天气进入雨/雪/高低温时，由 1 只清醒伙伴给一句 0 token 关心（同类天气 4 小时内仅 1 次）。"""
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
        if sig == getattr(self, "_last_weather_care_sig", None) and (now - float(getattr(self, "_last_weather_care_ts", -1e9))) < 14400.0:
            return
        self._last_weather_care_sig = sig
        self._last_weather_care_ts = now
        act, line = res
        speaker.play_proc_action(act)
        speaker.say(line)

    def maybe_late_night_care(self, vis: list) -> bool:
        """深夜（23:00~04:59）每 90 分钟轻播一次角色打瞌睡 + 护眼早睡关心（0 token）。"""
        import datetime, random
        from petcore.pet import outfits as _OF
        from petcore.pet import social as _PS
        if not self._can_ambient_react(vis):
            return False
        now = time.monotonic()
        if (now - float(getattr(self, "_last_late_night_ts", -1e9))) < 5400.0:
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
