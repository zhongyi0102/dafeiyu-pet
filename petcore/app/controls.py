from petcore.app import (
    attention_controls, capture_guard, feature_controls, menus,
    pet_lifecycle_controls,
)
# -*- coding: utf-8 -*-
"""现有PetApp领域方法；配置/窗口/运行状态仍由宿主持有。

原模块全局通过宿主引用读取，保留主题更新与测试替换入口；不反向导入宿主。
"""


from petcore.app.avoid_monitor import ScreenAvoidMonitor
from petcore.app.social_coordinator import SocialCoordinator


class ControlsDomain:

    @property
    def _avoid_monitor(self) -> ScreenAvoidMonitor:
        mon = self.__dict__.get("_avoid_monitor_inst")
        if mon is None:
            mon = ScreenAvoidMonitor(self)
            self.__dict__["_avoid_monitor_inst"] = mon
        return mon

    @property
    def _social_coordinator(self) -> SocialCoordinator:
        coord = self.__dict__.get("_social_coordinator_inst")
        if coord is None:
            coord = SocialCoordinator(self)
            self.__dict__["_social_coordinator_inst"] = coord
        return coord

    def open_local_ocr(self):
        started = self._ocr_service.start(capture=True)
        if not started and not self._app_runtime['TEST_MODE'] and not self._ocr_service.busy:
            self.say_main(self._ocr_service.status)
        return started

    def get_pet(self, pet_id):
        for p in self.pets:
            if p.pet_id == pet_id:
                return p
        return None

    def say_main(self, text, inner=False, voice=False):
        """聊天/提醒/节日/系统播报只由 main 显示。

        语音默认**关闭**（日常一律文字气泡）。只有显式 voice=True
        （叫它唱歌/念出来）时才走语音链路。
        """
        if self.main_pet is not None:
            self.main_pet.say(text, inner=inner)
        if voice and not inner:
            try:
                self.speak_voice(text)
            except Exception:
                pass

    def _publish_weather_state(self):
        service = getattr(self, "_weather_service", None)
        if service is None:
            return
        city = str(self.cfg.get("city") or "").strip()
        st = service.state(city)
        self.state.publish("weather", st)
        if hasattr(self, "notify_weather_updated"):
            self.notify_weather_updated(st)

    def _publish_pet_state(self, pet_id="", pet_state="", reason=""):
        rows = []
        for config in self.cfg.get("pets") or ():
            pid = config.get("id")
            window = self.get_pet(pid)
            rows.append({
                "id": pid,
                "state": self.get_pet_state(pid) if window is not None else "missing",
                "mode": getattr(window, "mode", config.get("mode", "idle")),
                "configured_visible": bool(config.get("display", True)),
            })
        self.state.publish("pet", {
            "pets": rows,
            "last_changed": {"id": pet_id, "state": pet_state, "reason": reason},
        })

    def eventFilter(self, obj, event):
        """应用级过滤：只在提醒气泡期间截获 Enter / Esc。"""
        try:
            island = getattr(self, "_island", None)
            if island is not None and isinstance(obj, self._app_runtime['QWidget']):
                manager = island.todo_manager
                if ((manager is not None and (obj is manager or manager.isAncestorOf(obj)))
                        or obj is island.window.todos):
                    return False  # 表单保存/草稿保护、岛列表进入编辑，不能误确认/延后宠物气泡。
            if event.type() == self._app_runtime['QEvent'].Type.KeyPress and self._remind_key_active():
                key = event.key()
                # 输入框里的组合键放行（Shift/Ctrl/Alt + Enter 不拦）
                mods = event.modifiers()
                if mods & (self._app_runtime['Qt'].KeyboardModifier.ShiftModifier
                           | self._app_runtime['Qt'].KeyboardModifier.ControlModifier
                           | self._app_runtime['Qt'].KeyboardModifier.AltModifier):
                    return False
                if key in (self._app_runtime['Qt'].Key.Key_Return, self._app_runtime['Qt'].Key.Key_Enter):
                    self._ack_via_global_key("know")
                    return True          # 吞掉，不再传给聊天输入框
                if key == self._app_runtime['Qt'].Key.Key_Escape:
                    self._ack_via_global_key("snooze")
                    return True
        except Exception as ex:
            self._app_runtime['log']("[提醒] 全局键盘处理失败: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].DEBUG)
        return False

    def _ack_via_global_key(self, which):
        """全局 Enter/Esc：与点按钮等价。"""
        try:
            pet = self.main_pet
            if pet is None:
                return
            kind = pet.remind_kind
            if not kind:
                return
            if which == "know":
                self.acknowledge_reminder(kind, pet.remind_todo_id,
                                          pet.remind_schedule_id,
                                          todo_delivery=getattr(pet, "remind_todo_delivery", None))
            else:
                self.snooze_reminder(kind, pet.remind_todo_id,
                                     pet.remind_schedule_id,
                                     todo_delivery=getattr(pet, "remind_todo_delivery", None))
        except Exception as ex:
            self._app_runtime['log']("[提醒] 全局键盘确认失败: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].WARNING)

    def add_usage(self, usage):
        """把本次 usage 累加进 config.json（缓存命中/未命中/回复/合计/次数）"""
        try:
            u = self.cfg.setdefault("usage", self._app_runtime['_default_usage']())
            for k in ("prompt_cache_hit_tokens", "prompt_cache_miss_tokens",
                      "completion_tokens", "total_tokens"):
                u[k] = int(u.get(k, 0)) + int(usage.get(k) or 0)
            u["requests"] = int(u.get("requests", 0)) + 1
            self.save_cfg()
        except Exception as ex:
            self._app_runtime['log']("累计用量失败: %s" % ex, self._app_runtime['logging'].ERROR)

    def _rem_extras(self):
        """取 remind_extras（缺失时补默认，保证旧配置也能用）。"""
        ex = self.cfg.get("remind_extras")
        if not isinstance(ex, dict):
            ex = self._app_runtime['_default_remind_extras']()
            self.cfg["remind_extras"] = ex
        return ex

    def _in_dnd(self, now=None):
        """当前是否处于免打扰时段（支持跨午夜，如 22:00~08:00）。

        features.remind_dnd 与 remind_extras.dnd.enabled 任一关闭都不启用；
        勾选框（_set_dnd）会同时写两处，保持一致。
        """
        if not self.is_enabled("remind_dnd"):
            return False
        dnd = self._rem_extras().get("dnd") or {}
        if not dnd.get("enabled", True):
            return False
        try:
            cur = now or self._app_runtime['datetime'].datetime.now()
            nowm = cur.hour * 60 + cur.minute
            sh, sm = [int(x) for x in (dnd.get("start") or "22:00").split(":")]
            eh, em = [int(x) for x in (dnd.get("end") or "08:00").split(":")]
            start, end = sh * 60 + sm, eh * 60 + em
        except Exception:
            return False
        if start == end:
            return False
        if start < end:
            return start <= nowm < end
        return nowm >= start or nowm < end      # 跨午夜

    def _notification_paused(self):
        """系统忙碌 / 全屏 / 演示保护 + 会议/游戏自动静默（独立于用户免打扰时段）。"""
        try:
            # QUNS_BUSY(2) / QUNS_RUNNING_D3D_FULL_SCREEN(3) / QUNS_PRESENTATION_MODE(4)
            state = self._app_runtime['ctypes'].c_int(0)
            hr = self._app_runtime['ctypes'].windll.shell32.SHQueryUserNotificationState(self._app_runtime['ctypes'].byref(state))
            if hr == 0 and state.value in (2, 3, 4):
                return True
        except Exception:
            pass
        # 会议 / 游戏自动静默（腾讯会议 / Zoom / 钉钉 / 飞书 / 常见游戏）
        try:
            if self.cfg.get("meeting_auto_quiet", True) and not self._app_runtime.get("TEST_MODE"):
                from petcore.proactive.scene_automation import detect_quiet_app
                ct = self._app_runtime['ctypes']
                u32 = ct.windll.user32
                hwnd = u32.GetForegroundWindow()
                if hwnd:
                    buf = ct.create_unicode_buffer(256)
                    u32.GetWindowTextW(hwnd, buf, 256)
                    hit, _reason = detect_quiet_app(buf.value or "")
                    if hit:
                        return True
        except Exception:
            pass
        return False

    def _most_recent_session_id(self):
        """找最近活跃的会话 id。"""
        try:
            cw = self.chat_window
            if cw is not None:
                best = self._pick_recent_session(cw.sessions or [])
                if best is not None:
                    return best.get("id")
        except Exception:
            pass
        # 退化为读 chats.json
        try:
            import json as _json
            with open(self._app_runtime['CHAT_PATH'], "r", encoding="utf-8") as f:
                d = _json.load(f)
            best = self._pick_recent_session(d.get("sessions") or [])
            if best is not None:
                return best.get("id")
        except Exception:
            pass
        return None



    def open_settings(self, page=None):
        if self.settings_window is None:
            self.settings_window = self._app_runtime['SettingsWindow'](self)
        self.settings_window.show_page(page)

    def open_weather_settings(self):
        """岛的快捷入口只打开桌宠已有城市对话框，不重复实现城市编辑。"""
        if getattr(self, "_weather_settings_open", False):
            return False
        self._weather_settings_open = True
        try:
            self.open_settings("general")
            self.settings_window._open_city_dialog()
            return True
        except Exception as ex:
            self._app_runtime['log']("[天气] 打开城市设置失败: %s" % type(ex).__name__, self._app_runtime['logging'].WARNING)
            self.say_main("无法打开城市设置，请从桌宠设置 → 通用 → 设置城市进入。")
            return False
        finally:
            self._weather_settings_open = False

    def apply_capture_exclude(self, pet=None):
        return capture_guard.apply_capture_exclude(self, pet)

    def set_animation_mode(self, mode):
        return capture_guard.set_animation_mode(self, mode)

    def _physics_cfg(self):
        return capture_guard._physics_cfg(self)

    def set_physics(self, key, value):
        return capture_guard.set_physics(self, key, value)

    def _capture_guard_tick(self):
        return capture_guard._capture_guard_tick(self)

    def _capture_overlay_active(self, allow_generic=True):
        return capture_guard._capture_overlay_active(self, allow_generic)

    def _open_chat(self):
        cw = self.chat_window or self._app_runtime['ChatWindow'](self)
        self.chat_window = cw
        cw.show_window()
        if self._work_state in ("idle", "success", "error"):
            self.set_work_state("waiting")
        if fn := getattr(self, "_on_chat_open", 0):
            fn()

    def refresh_memory_dialog(self):
        """记忆内容变化后刷新对话框（若已打开）。"""
        try:
            if self.memory_dialog is not None:
                self.memory_dialog.reload()
        except Exception as ex:
            self._app_runtime['log']("[记忆] 刷新对话框失败: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].DEBUG)

    def _open_memory(self):
        if self.memory_dialog is None:
            self.memory_dialog = self._app_runtime['MemoryDialog'](self)
        self.memory_dialog.reload()
        self.memory_dialog.show()
        self.memory_dialog.raise_()
        self.memory_dialog.activateWindow()

    def _restore_after_select(self):
        """框选结束后恢复桌宠显示。"""
        for w in getattr(self, "_look_was_visible", []) or []:
            try:
                self.set_visible(w.pet_id, True, "capture")
            except Exception as ex:
                self._app_runtime['log']("[%s] %s 失败: %s: %s"
                    % (__name__, "_restore_after_select", type(ex).__name__, ex),
                    self._app_runtime['logging'].WARNING)
        self._look_was_visible = []

    def _on_weather_done(self, text, rid):
        """主线程：显示天气结果（丢弃过期的旧请求）。"""
        callback = getattr(self, "_weather_callbacks", {}).pop(rid, None)
        if callable(callback):
            callback(text)
            return
        if rid != getattr(self, "_weather_req_id", 0):
            return
        if text:
            self.say_main(text)

    def build_menu(self, pet=None):
        return menus.build_menu(self, pet)

    def _build_outfit_menu(self, menu, pet):
        return menus._build_outfit_menu(self, menu, pet)

    def _add_tray_ocr_action(self, menu):
        return menus._add_tray_ocr_action(self, menu)

    def build_tray_menu(self):
        return menus.build_tray_menu(self)

    def open_growth_journal(self):
        return menus.open_growth_journal(self)

    def set_passthrough(self, on):
        if not self.save_settings_changes({"passthrough": bool(on)}):
            return False
        for w in self.pets:
            w._apply_passthrough(bool(on))
        if on:
            self.say_main("我隐身了！右键托盘图标解除～")
        return True

    def set_topmost(self, on):
        if not self.save_settings_changes({"topmost": bool(on)}):
            return False
        for w in self.pets:
            w.setWindowFlag(self._app_runtime['Qt'].WindowType.WindowStaysOnTopHint, bool(on))
            # 只重绘可见的，不改变显示状态
            if w.isVisible():
                w.show()
        return True

    def set_autostart(self, on):
        saved, error = self._app_runtime['update_autostart'](on, self._app_runtime['APP_DIR'],
            lambda: self.save_settings_changes({"autostart": bool(on)}))
        self._autostart_error = error
        if not saved:
            if self.settings_window is not None:
                self.settings_window._setting_feedback(False, error)
            return False
        self.say_main("已开机自启，明天见～" if on else "已取消开机自启")
        return True

    # ---------- 看屏避让与多宠社交组合委托 ----------
    _DELEGATE_MAP = {
        "screen_avoid_enabled": ("_avoid_monitor", "enabled"),
        "set_screen_avoid_enabled": ("_avoid_monitor", "set_enabled"),
        "_sync_avoid_watcher": ("_avoid_monitor", "sync_watcher"),
        "shutdown_screen_avoid": ("_avoid_monitor", "shutdown"),
        "avoid_single_pet": ("_avoid_monitor", "avoid_single_pet"),
        "avoid_screen_content": ("_avoid_monitor", "avoid_screen_content"),
        "tick_screen_avoid": ("_avoid_monitor", "tick"),
        "auto_social_enabled": ("_social_coordinator", "auto_social_enabled"),
        "set_auto_social_enabled": ("_social_coordinator", "set_auto_social_enabled"),
        "tick_auto_pet_social": ("_social_coordinator", "tick_auto_pet_social"),
        "notify_pet_pampered": ("_social_coordinator", "notify_pet_pampered"),
        "notify_pet_bumped": ("_social_coordinator", "notify_pet_bumped"),
        "trigger_pet_social": ("_social_coordinator", "trigger_pet_social"),
        "notify_pet_fed": ("_social_coordinator", "notify_pet_fed"),
        "notify_reminder_delivered": ("_social_coordinator", "notify_reminder_delivered"),
        "notify_todo_celebrate": ("_social_coordinator", "notify_todo_celebrate"),
        "notify_music_changed": ("_social_coordinator", "notify_music_changed"),
        "notify_weather_updated": ("_social_coordinator", "notify_weather_updated"),
        "maybe_late_night_care": ("_social_coordinator", "maybe_late_night_care"),
        "trigger_group_proc_action": ("_social_coordinator", "trigger_group_proc_action"),
        "_build_group_interact_menu": ("_social_coordinator", "build_group_interact_menu"),
    }

    def __getattr__(self, name: str):
        target = self._DELEGATE_MAP.get(name)
        if target is not None:
            return getattr(getattr(self, target[0]), target[1])
        raise AttributeError(name)


for _name, _fn in attention_controls.EXPORT.items():
    setattr(ControlsDomain, _name, _fn)

for _name, _fn in feature_controls.EXPORT.items():
    setattr(ControlsDomain, _name, _fn)
for _name, _fn in pet_lifecycle_controls.EXPORT.items():
    setattr(ControlsDomain, _name, _fn)
