# -*- coding: utf-8 -*-
"""capture_guard.py — 截屏自动隐藏、防截屏排除与物理/动画开关同步（从 app/controls.py 拆出）。"""

def apply_capture_exclude(self, pet=None):
    """截屏时隐藏：让系统截图/录屏 API 直接拍不到窗口；关掉开关则恢复可拍"""
    targets = [pet] if pet is not None else list(self.pets)
    island = getattr(self, "_island", None)
    if pet is None and island is not None:
        targets.append(island.window)
        if island.todo_manager is not None:
            targets.append(island.todo_manager)
    enabled = bool(self.is_enabled("capture_hide"))
    aff = 0x11 if enabled else 0x0  # WDA_EXCLUDEFROMCAPTURE / WDA_NONE
    for w in targets:
        try:
            hwnd = int(w.winId())
            self._app_runtime['ctypes'].windll.kernel32.SetLastError(0)
            ok = bool(self._app_runtime['ctypes'].windll.user32.SetWindowDisplayAffinity(hwnd, aff))
            if ok:
                self._app_runtime['log']("[截屏] 排除截屏: %s" % ("开" if enabled else "关"))
            else:
                self._app_runtime['log']("[截屏] 排除截屏设置失败, err=%s" % self._app_runtime['ctypes'].get_last_error(), self._app_runtime['logging'].WARNING)
        except Exception as ex:
            self._app_runtime['log']("[截屏] 排除截屏异常: %s" % ex, self._app_runtime['logging'].ERROR)

def set_animation_mode(self, mode):
    """动画效果：auto 跟随系统「显示动画」，on 总开，off 总关（跳过挤压与淡入）"""
    if mode not in ("auto", "on", "off"):
        return False
    if not self.save_settings_changes({"animation_mode": mode}):
        return False
    for w in self.pets:
        w._sys_anim_cache = None
        if not w._anim_enabled():
            w.cross_t = 0.0
            w.squash_t = 0.0
            w._clear_action_transition()
        w.update()
    label = dict((k, l) for l, k in self._app_runtime['ANIMATION_MODE_CHOICES']).get(mode, mode)
    self.say_main("动画效果：" + label)
    return True

def _physics_cfg(self):
    cfg, _bad = self._app_runtime['sanitize_physics'](self.cfg.get("physics"), self._app_runtime['DEFAULT_PHYSICS'])
    return cfg

def set_physics(self, key, value):
    """修改 physics 字段并落盘（设置页在第 5 批做，先给菜单入口）"""
    ph = self._physics_cfg()
    ph[key] = value
    if not self.save_settings_changes({"physics": ph}):
        return False
    for w in self.pets:
        w._body_state()
        w.update()
    label = {"top_bounce": "顶部反弹", "pet_collision": "宠物互撞"}.get(key, key)
    self.say_main("%s：%s" % (label, "开" if value else "关" if isinstance(value, bool) else value))
    return True

def _capture_guard_tick(self):
    island = getattr(self, "_island", None)
    if not self.is_enabled("capture_hide"):
        # 关掉「截屏时隐藏」：不做任何隐藏/排除，随便拍
        if self._capture_hidden:
            self._capture_hidden = False
            for w in self.pets:
                if w.pet.get("display", True):
                    w.show()
                    w.raise_()
        if island is not None:
            island.sync_todo_capture(False)
        return
    try:
        # 聊天窗口打开时不按“全屏覆盖层”隐藏，保证聊天时桌宠一直在
        chat_open = self.chat_window is not None and self.chat_window.isVisible()
        active = self._capture_overlay_active(allow_generic=not chat_open)
    except Exception:
        active = False
    if active:
        if not self._capture_hidden:
            self._capture_hidden = True
            for w in self.pets:
                w.hide()
    elif self._capture_hidden:
        self._capture_hidden = False
        for w in self.pets:
            if w.pet.get("display", True):
                w.show()
                w.raise_()
    if island is not None:
        island.sync_todo_capture(self._capture_hidden)

def _capture_overlay_active(self, allow_generic=True):
    """检测截图工具/全屏覆盖层：命中时自动隐藏桌宠，免得被拍进图里"""
    user32 = self._app_runtime['ctypes'].windll.user32
    sw = user32.GetSystemMetrics(0)
    sh = user32.GetSystemMetrics(1)
    own = self._app_runtime['os'].getpid()
    found = [False]

    def class_of(h):
        buf = self._app_runtime['ctypes'].create_unicode_buffer(256)
        user32.GetClassNameW(h, buf, 256)
        return buf.value.lower()

    def title_of(h):
        buf = self._app_runtime['ctypes'].create_unicode_buffer(256)
        user32.GetWindowTextW(h, buf, 256)
        return buf.value.strip().lower()

    def covers(h):
        r = self._app_runtime['_RECT']()
        if not user32.GetWindowRect(h, self._app_runtime['ctypes'].byref(r)):
            return False
        # 必须是真正铺满整屏（最大化 UWP 窗口会因阴影比屏幕还大一点，用 99% 排除）
        return (r.right - r.left) >= sw * 0.99 and (r.bottom - r.top) >= sh * 0.99

    def big(h):
        r = self._app_runtime['_RECT']()
        if not user32.GetWindowRect(h, self._app_runtime['ctypes'].byref(r)):
            return False
        return (r.right - r.left) >= sw * 0.5 and (r.bottom - r.top) >= sh * 0.5

    def cb(h, lp):
        if not user32.IsWindowVisible(h):
            return True
        pid = self._app_runtime['ctypes'].c_ulong()
        user32.GetWindowThreadProcessId(h, self._app_runtime['ctypes'].byref(pid))
        if pid.value == own:
            return True
        cls = class_of(h)
        if cls in self._app_runtime['SHELL_CLASSES']:
            return True
        if cls in self._app_runtime['SCREENSHOT_CLASSES']:
            found[0] = True
            return False
        pname = self._proc_name_of_pid(pid.value)
        if pname in self._app_runtime['SCREENSHOT_PROCS'] and big(h):
            found[0] = True
            return False
        title = title_of(h)
        if any(k in title for k in self._app_runtime['SCREENSHOT_TITLE_HINTS']):
            found[0] = True
            return False
        if allow_generic and covers(h):
            if cls in ("applicationframewindow", "windows.ui.core.corewindow"):
                return True
            ex = user32.GetWindowLongPtrW(h, -20)
            if ex & 0x8:  # WS_EX_TOPMOST：全屏置顶覆盖层（截图/游戏/视频）
                found[0] = True
                return False
        return True

    # 先看前台窗口：Windows 自带截图（ms-screenclip:）是 CoreWindow + 标题「屏幕截图」，
    # 盖满整屏但并不带 WS_EX_TOPMOST，所以要单独判一次
    try:
        fg = user32.GetForegroundWindow()
        if fg:
            pid = self._app_runtime['ctypes'].c_ulong()
            user32.GetWindowThreadProcessId(fg, self._app_runtime['ctypes'].byref(pid))
            if pid.value != own:
                cls = class_of(fg)
                if cls not in self._app_runtime['SHELL_CLASSES']:
                    if any(k in title_of(fg) for k in self._app_runtime['SCREENSHOT_TITLE_HINTS']):
                        return True
                    if self._proc_name_of_pid(pid.value) in self._app_runtime['SCREENSHOT_PROCS'] and big(fg):
                        return True
                    if allow_generic and covers(fg):
                        return True
    except Exception:
        pass

    try:
        cb_t = self._app_runtime['ctypes'].WINFUNCTYPE(self._app_runtime['ctypes'].c_bool, self._app_runtime['ctypes'].c_void_p, self._app_runtime['ctypes'].c_void_p)(cb)
        user32.EnumWindows(cb_t, 0)
    except Exception:
        pass
    return found[0]

