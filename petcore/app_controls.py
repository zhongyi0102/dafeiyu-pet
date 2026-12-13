# -*- coding: utf-8 -*-
"""现有PetApp领域方法；配置/窗口/运行状态仍由宿主持有。

原模块全局通过宿主引用读取，保留主题更新与测试替换入口；不反向导入宿主。
"""


class ControlsDomain:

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
        self.state.publish("weather", service.state(city))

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
                from petcore.scene_automation import detect_quiet_app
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



    def _do_acknowledge(self, kind, todo_id=None, schedule_id=None, *, todo_delivery=None):
        """acknowledge_reminder 的实际执行体。"""
        if not self._persist_reminder_ack(kind, todo_id, schedule_id, todo_delivery=todo_delivery):
            return False
        self._care_last_acked = True     # 已处理，不算忽略
        # 关心类：清零连续忽略计数 + 好感 +2（待办/日程不参与）
        try:
            if self._care is not None and kind in self._app_runtime['CARE_KINDS']:
                self._care.note_acknowledged(kind)
                self._care.note_acknowledged_aff()
        except Exception as ex:
            self._app_runtime['log']("[关心] 记录确认失败: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].DEBUG)
        pet = self.main_pet
        if pet is not None:
            pet.hide_remind_bubble()
        # 1.5 秒短回话
        pool = self._app_runtime['REMIND_ACK_LINES'].get(kind) or self._app_runtime['REMIND_ACK_LINES']["water"]
        self._say_short(self._remind_reply(pool, kind))
        # 回应动作播完再回位；没素材就轻微蹦跳
        self._ack_action_then_return(pet)
        self._app_runtime['log']("[提醒] 已确认 %s" % kind)
        self.reminder_state_changed.emit()
        return True

    def _ack_action_then_return(self, pet):
        """点「知道了」后的回应动作，结束后再回位。

        用户在此期间拖动或再次点击 → 取消回位，以用户操作为准。
        """
        if pet is None:
            self._return_pet_after_remind()
            return
        # 清掉上一轮的计时器，但**不要**置 cancelled（那是打断标记）
        try:
            t = getattr(self, "_ack_return_timer", None)
            if t is not None and t.isActive():
                t.stop()
        except Exception:
            pass
        self._ack_return_cancelled = False   # 新一轮，重置打断标记
        # 先停掉提醒动作（女仆舞循环）
        try:
            pet._stop_frame_anim()
            pet._frame_loop = False
        except Exception:
            pass
        # 回应动作：优先 happy_jump 帧动作，没有就轻微蹦跳
        played = False
        try:
            if pet._start_frame_anim("happy_jump"):
                played = True
                pet._frame_loop = False
                pet._frame_hold = False
        except Exception:
            played = False
        if not played:
            try:
                pet.jump_t = 0.42          # 轻微蹦跳
                pet._play_temp("happy", total=0.42)
            except Exception:
                pass
        # 动作时长：帧动作按帧数/帧率估算，否则 0.45 秒
        delay_ms = 450
        try:
            act = getattr(pet, "_frame_action", None) if played else None
            if act:
                frames = pet._frame_list(act) or []
                spec = self._app_runtime['action_spec'](act) or {}
                fps = float(spec.get("fps") or 12.0)
                if frames:
                    delay_ms = int(min(1200, max(300,
                                                len(frames) / max(1.0, fps) * 1000)))
        except Exception:
            pass

        def _done():
            # 期间被用户打断（拖动/再次点击）→ 不回位
            if getattr(self, "_ack_return_cancelled", False):
                self._ack_return_cancelled = False
                self._release_remind_rest(pet)
                return
            try:
                self._return_pet_after_remind()
            except Exception as ex:
                self._app_runtime['log']("[提醒] 回应动作后回位失败: %s" % ex, self._app_runtime['logging'].WARNING)

        try:
            self._ack_return_timer = self._app_runtime['QTimer'](self)
            self._ack_return_timer.setSingleShot(True)
            self._ack_return_timer.timeout.connect(_done)
            self._ack_return_timer.start(delay_ms)
        except Exception:
            _done()

    def _cancel_pending_return(self):
        """取消还没执行的回位（用户拖动或再次操作时调用）。"""
        try:
            t = getattr(self, "_ack_return_timer", None)
            if t is not None and t.isActive():
                t.stop()
            self._ack_return_cancelled = True
        except Exception:
            pass

    def _event_delivery_valid(self, batch):
        if batch is None:
            return True
        item = next((row for row in self._rem_extras().get("todos") or []
                     if row.get("id") == batch["todo_id"]), None)
        return item is not None and self._app_runtime['TE'].valid_batch(item, batch)

    def _aff_pick(self, kind):
        """按好感度区间取台词池：人设缓存 → 中性池 → 内置傲娇池。"""
        try:
            from petcore import persona_lines as PL
            from petcore.consts import persona_from_cfg
            v = self._care.affection if self._care is not None else 50
            tier = ("cold" if v <= 30 else ("normal" if v <= 60 else "clingy"))
            lines = PL.get_affection_pool(
                kind, persona_from_cfg(self.cfg), tier, self._app_runtime['APP_DIR'])
            if lines:
                return lines
            return self._app_runtime['affection_lines'](kind, v)
        except Exception:
            return self._app_runtime['affection_lines'](kind, 50)

    def _persona_pool(self, pool_name, fallback=None):
        """按池名取当前该用的台词池：人设缓存 → 中性池 → fallback。

        pool_name 为空时直接用 fallback（旧调用方式）。
        """
        if not pool_name:
            return list(fallback or [])
        try:
            from petcore import persona_lines as PL
            from petcore.consts import persona_from_cfg
            lines = PL.get_pool(pool_name, persona_from_cfg(self.cfg), self._app_runtime['APP_DIR'])
            if lines:
                return lines
        except Exception as ex:
            self._app_runtime['log']("[台词] 取池 %s 失败: %s: %s"
                % (pool_name, type(ex).__name__, ex), self._app_runtime['logging'].DEBUG)
        return list(fallback or [])

    def _pick_line(self, pool, key, pool_name=""):
        """随机取台词，避开上一句（气泡显示的上一句 + 同类上一次）。

        pool_name 非空时优先用「人设缓存 → 中性池」的结果，
        pool 作为最终兜底。
        """
        use = pool
        if pool_name:
            alt = self._persona_pool(pool_name, pool)
            if alt:
                use = alt
        if not use:
            return ""
        last = self._last_pick.get(key, "")
        last_line = self.main_pet.last_line if self.main_pet is not None else ""
        cands = [x for x in use if x != last_line and x != last]
        if not cands:
            cands = [x for x in use if x != last_line] or list(use)
        pick = self._app_runtime['random'].choice(cands)
        self._last_pick[key] = pick
        return pick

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

    def add_pet(self):
        """添加一只新宠物（自动分配 id，错开位置）。"""
        used = {p.get("id") for p in (self.cfg.get("pets") or [])}
        n = 1
        while ("pet%d" % n) in used:
            n += 1
        pid = "pet%d" % n
        base = self.main_pet
        x, y = 300, 300
        if base is not None:
            geo = base._work_area()
            step = max(200, int(base.width()) + 24)
            occupied = [(p.x(), p.y()) for p in (self.pets or []) if p is not None]
            # 优先向左或向右寻找不与现有宠物重叠的空位，避免靠右边缘时叠在主宠身上
            cands = []
            for k in range(1, 8):
                cands.append((base.x() - step * k, base.y()))
                cands.append((base.x() + step * k, base.y()))
            chosen = None
            for cx, cy in cands:
                cx = max(geo.left() + 20, min(geo.right() - 260, cx))
                cy = max(geo.top() + 20, min(geo.bottom() - 340, cy))
                if all(abs(cx - ox) >= 140 or abs(cy - oy) >= 140 for ox, oy in occupied):
                    chosen = (cx, cy)
                    break
            x, y = chosen if chosen is not None else (
                max(geo.left() + 20, min(geo.right() - 260, base.x() - step)),
                max(geo.top() + 20, min(geo.bottom() - 340, base.y())),
            )
        pet_cfg = {"id": pid, "name": self._app_runtime['default_pet_name'](len(self.cfg.get("pets") or [])),
                   "size": 0.7, "x": int(x), "y": int(y),
                   "mode": "wander", "display": True, "outfit": ""}
        # 构造时不显示，只有成功落盘才加入正在运行的宠物列表。
        try:
            w = self._app_runtime['PetWindow'](self, pet_cfg, initially_hidden=True)
        except Exception as ex:
            self._app_runtime['log']("[宠物] 创建失败: %s" % self._app_runtime['mask_secrets'](str(ex)), self._app_runtime['logging'].ERROR)
            return False
        pet_cfg["x"], pet_cfg["y"] = w.x(), w.y()
        pets = self._pets_config_snapshot()
        pets.append(pet_cfg)
        if not self._save_pets_config(pets):
            w.set_animation_visible(False)
            w.food_panel.deleteLater()
            w.deleteLater()
            return False
        self.pets.append(w)
        if not self._app_runtime['TEST_MODE']:
            w.show()
        self._publish_pet_state(pid, self.get_pet_state(pid), "add")
        self.say_main("新伙伴 %s 来啦" % pid)
        self._app_runtime['log']("[宠物] 添加 %s" % pid)
        if self.settings_window is not None and self.settings_window.isVisible():
            self.settings_window.reload()
        return w

    def rename_pet(self, pet_id, new_name):
        """修改指定宠物的显示名称并持久化。"""
        nm = str(new_name or "").strip()[:24]
        if not nm:
            return False
        ok = self.save_pet_changes(pet_id, {"name": nm})
        if ok:
            w = self.get_pet(pet_id)
            if w is not None and isinstance(getattr(w, "pet", None), dict):
                w.pet["name"] = nm
            self._app_runtime['log']("[宠物] 重命名 %s -> %s" % (pet_id, nm))
        return ok

    def deoverlap_initial_pets(self):
        """启动时检测旧配置中重合的宠物坐标，自动横向错开防止叠在一起。"""
        placed = []
        for p in (self.pets or []):
            if p is None:
                continue
            cx, cy = p.x(), p.y()
            if any(abs(cx - ox) < 130 and abs(cy - oy) < 130 for ox, oy in placed):
                geo = p._work_area()
                step = max(180, p.width() + 24)
                chosen = None
                for k in range(1, 8):
                    for tx in (cx - step * k, cx + step * k):
                        tx = max(geo.left() + 16, min(geo.right() - p.width() - 16, tx))
                        if all(abs(tx - ox) >= 130 or abs(cy - oy) >= 130 for ox, oy in placed):
                            chosen = (tx, cy)
                            break
                    if chosen is not None:
                        break
                if chosen is not None:
                    p.set_position(int(chosen[0]), int(chosen[1]))
                    cx, cy = p.x(), p.y()
            placed.append((cx, cy))

    def spread_pets(self):
        """一键散开：将所有可见宠物在当前屏幕横向整齐排开，避免互相重叠。"""
        vis = [p for p in (self.pets or []) if p is not None and p.isVisible()]
        if not vis:
            vis = [p for p in (self.pets or []) if p is not None]
        if not vis:
            return False
        geo = vis[0]._work_area()
        gap = 28
        total_w = sum(p.width() for p in vis) + gap * max(0, len(vis) - 1)
        cur_x = max(geo.left() + 24, geo.right() - 24 - total_w)
        if total_w > geo.width() - 48:
            cur_x = geo.left() + 24
            step_x = max(120, (geo.width() - 48 - vis[-1].width()) // max(1, len(vis) - 1))
        else:
            step_x = None
        for idx, p in enumerate(vis):
            ty = max(geo.top() + 20, geo.bottom() - p.height() - 12)
            tx = cur_x if step_x is None else (geo.left() + 24 + idx * step_x)
            p.set_position(int(tx), int(ty))
            if step_x is None:
                cur_x += p.width() + gap
        return True

    def remove_pet(self, pet_id):
        """删除一只宠物；main 不可删，且至少保留一只。"""
        if pet_id == "main":
            return False
        if self.get_pet(pet_id) is self.main_pet:
            return False
        if len(self.cfg.get("pets") or []) <= 1:
            return False
        pets = self._pets_config_snapshot()
        remaining = [p for p in pets if p.get("id") != pet_id]
        if len(remaining) == len(pets) or not self._save_pets_config(remaining):
            return False
        w = self.get_pet(pet_id)
        if w is not None:
            try:
                w.set_animation_visible(False)
                w.hide()
                w.food_panel.deleteLater()
                w.deleteLater()
            except Exception:
                pass
            self.pets = [p for p in self.pets if p is not w]
        self._publish_pet_state(pet_id, "removed", "remove")
        self._app_runtime['log']("[宠物] 删除 %s" % pet_id)
        if self.settings_window is not None and self.settings_window.isVisible():
            self.settings_window.reload()
        return True

    def is_enabled(self, key):
        """功能是否开启（未登记的 key 视为开启，避免误关新功能）。"""
        if key not in self._app_runtime['FEATURES']:
            return True
        f = self.cfg.get("features")
        if not isinstance(f, dict):
            return bool(self._app_runtime['FEATURES'][key]["default"])
        v = f.get(key)
        if isinstance(v, bool):
            return v
        return bool(self._app_runtime['FEATURES'][key]["default"])

    def set_feature(self, key, on):
        if key not in self._app_runtime['FEATURES']:
            return False
        if key in ("reminders", "remind_todo", "remind_schedule", "remind_dnd"):
            if key == "remind_dnd":
                return self.set_reminder_dnd("enabled", on)
            features = dict(self.cfg.get("features") or {})
            features[key] = bool(on)
            if not self._save_reminder_changes({"features": features}):
                return False
            self._apply_feature_side_effects(key, bool(on))
            self.say_main("%s：%s" % (self._app_runtime['FEATURES'][key]["name"], "开" if on else "关"))
            self.reminder_state_changed.emit()
            return True
        current = self.cfg.get("features")
        f = dict(current) if isinstance(current, dict) else {}
        f[key] = bool(on)
        if not self.save_settings_changes({"features": f}):
            return False
        self._apply_feature_side_effects(key, bool(on))
        # 自动记忆：开启时在聊天窗口提示一次（不入会话历史）
        if key == "auto_memory" and on:
            try:
                if self.chat_window is not None:
                    self.chat_window.notify_auto_memory_enabled()
            except Exception as ex:
                self._app_runtime['log']("[记忆] 开启提示失败: %s: %s"
                    % (type(ex).__name__, ex), self._app_runtime['logging'].DEBUG)
        # 关闭时停掉空闲计时器
        if key == "auto_memory" and not on:
            try:
                if self.chat_window is not None:
                    self.chat_window._mem_stop_idle_timer()
                    self.chat_window._mem_pending = 0
            except Exception as ex:
                self._app_runtime['log']("[记忆] 停止计时器失败: %s: %s"
                    % (type(ex).__name__, ex), self._app_runtime['logging'].DEBUG)
        spec = self._app_runtime['FEATURES'][key]
        msg = "%s：%s" % (spec["name"], "开" if on else "关")
        if spec.get("needs_restart"):
            msg += "（重启生效）"
        self.say_main(msg)
        self._app_runtime['log']("[功能] %s -> %s" % (key, on))
        return True

    def _apply_feature_side_effects(self, key, on):
        """开关变化后立刻做的联动：停/起定时器、恢复显示等。"""
        try:
            if key == "auto_memory":
                # 关闭时立刻停计时器；开启不补历史，只处理新消息
                if not on and self.chat_window is not None:
                    self.chat_window._mem_stop_idle_timer()
                    self.chat_window._mem_pending = 0
                return
            if key == "capture_hide":
                self.apply_capture_exclude()
                if not on and self._capture_hidden:
                    self._capture_hidden = False
                    for w in self.pets:
                        if w.pet.get("display", True):
                            self.set_visible(w.pet_id, True, "capture")
                if not on and getattr(self, "_island", None) is not None:
                    self._island.sync_todo_capture(False)
            elif key == "seasonal_fx":
                if on:
                    if not self._fx_timer.isActive():
                        self._fx_timer.start(10 * 60 * 1000)
                else:
                    self._fx_timer.stop()
                    self.stop_fx()
            elif key == "reminders":
                if on:
                    self._reset_reminder_clock()
                    if not self._rem_timer.isActive():
                        self._rem_timer.start(1000)
                else:
                    self._rem_timer.stop()
            elif key == "festival_lines":
                if on:
                    if not self._festival_timer.isActive():
                        self._festival_timer.start(20000)
                else:
                    self._festival_timer.stop()
            elif key == "capture_hide":
                if on:
                    if not self._capture_timer.isActive():
                        self._capture_timer.start(450)
                else:
                    self._capture_timer.stop()
        except Exception as ex:
            self._app_runtime['log']("应用功能开关失败(%s): %s" % (key, ex), self._app_runtime['logging'].WARNING)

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

    def _open_chat(self):
        if self.chat_window is None:
            self.chat_window = self._app_runtime['ChatWindow'](self)
        self.chat_window.show_window()
        # 打开聊天窗口 = 在等用户说话
        if self._work_state in ("idle", "success", "error"):
            self.set_work_state("waiting")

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
        """宠物右键菜单：只保留常用项，其余全部进「设置…」。

        保持：模式 / 聊天 / 动作 / 看看屏幕 / 查看天气 / 查看余额 /
             时节特效 / 设置… / 退出
        """
        pet = pet or self.main_pet
        m = self._app_runtime['QMenu'](pet)
        try:
            from petcore import ui_style as _US
            from petcore.consts import apply_theme_mode
            t = apply_theme_mode(self.cfg.get("ui_theme", "auto"))
            m.setStyleSheet(_US.menu_qss(t))
        except Exception:
            pass

        mode_menu = m.addMenu("模式")
        for label, key in [("自由散步", "wander"), ("跟随鼠标", "follow"), ("原地待着", "still")]:
            a = mode_menu.addAction(label)
            a.setCheckable(True)
            a.setChecked(pet.mode == key)
            a.triggered.connect(lambda _, k=key, p=pet: p.set_mode(k))
        mode_menu.addSeparator()
        a_perch = mode_menu.addAction("趴在窗口上")
        a_perch.setCheckable(True)
        a_perch.setChecked(bool(getattr(pet, "perch_enabled", lambda: False)()))
        a_perch.triggered.connect(lambda on, p=pet: p.set_perch_enabled(on))

        side_menu = mode_menu.addMenu("趴窗方位")
        cur_side = pet.perch_side() if hasattr(pet, "perch_side") else "auto"
        for slabel, skey in (("自动（默认）", "auto"), ("上方", "top"), ("右侧", "right"), ("左侧", "left"), ("下方", "bottom")):
            sa = side_menu.addAction(slabel)
            sa.setCheckable(True)
            sa.setChecked(cur_side == skey)
            sa.triggered.connect(lambda _=False, s=skey, p=pet: p.set_perch_side(s))
        side_menu.addSeparator()
        side_menu.addAction("重置沿边位置", lambda p=pet: p.reset_perch_position())

        m.addAction("聊天", self._open_chat)
        self._build_action_menu(m, pet)
        self._build_outfit_menu(m, pet)
        self._build_group_interact_menu(m, pet)

        if self._look_request is not None:
            action = m.addAction("正在结束看屏…" if self._look_request["cancel"].is_set() else "取消看看屏幕",
                                 lambda: self.cancel_look_screen())
            action.setEnabled(not self._look_request["cancel"].is_set())
            action.setToolTip(self._look_status)
        else:
            m.addAction("看看屏幕", lambda: self._begin_region_select(pet))

        m.addSeparator()
        m.addAction("设置…", lambda: self.open_settings())
        m.addAction("退出", self.quit_app)
        return m

    def _build_outfit_menu(self, menu, pet):
        """右键「换装与形态」子菜单：一键切换 Q 版↔成人版，按形态分组展示衣橱套装。"""
        try:
            from petcore import consts as _C, outfits as _OF
            om = menu.addMenu("换装与形态")
            cur = pet.current_outfit_id() if hasattr(pet, "current_outfit_id") else _OF.DEFAULT_OUTFIT_ID
            cur_form = pet.current_form() if hasattr(pet, "current_form") else _OF.FORM_CHIBI
            items = _OF.list_outfits(_C.SPRITE_DIR)
            has_other = any(it["form"] != cur_form for it in items)
            toggle_lbl = "切换回 Q 版形态" if cur_form == _OF.FORM_ADULT else "切换为成人形态"
            tact = om.addAction(toggle_lbl, lambda p=pet: p.toggle_form())
            tact.setEnabled(has_other)
            for fkey in (_OF.FORM_CHIBI, _OF.FORM_ADULT):
                group = [it for it in items if it["form"] == fkey]
                if not group:
                    continue
                om.addSeparator()
                hdr = om.addAction("── %s ──" % _OF.FORM_LABELS[fkey])
                hdr.setEnabled(False)
                for item in group:
                    act = om.addAction(item["label"])
                    act.setCheckable(True)
                    act.setChecked(item["id"] == cur)
                    act.triggered.connect(lambda _=False, oid=item["id"], p=pet: p.set_outfit(oid))
            om.addSeparator()
            om.addAction("打开衣橱目录", lambda p=pet: p.open_outfits_dir())
        except Exception:
            pass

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
        import time as _time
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
        now = _time.monotonic()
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
        import time as _time
        from PySide6.QtCore import QTimer as _QT
        from petcore import outfits as _OF, pet_social as _PS
        if fed_pet is None:
            return False
        peer = self._nearest_peer(fed_pet, max_dist=900)
        if peer is None:
            return False
        now = _time.monotonic()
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
        """右键「全员互动」子菜单：双人聊天微剧场 + 全皮肤通用程序化动作。"""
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
            gm.addSeparator()
            for akey in ("spin_360", "sway_dance", "joy_bounce", "greet_nod", "shy_shrink"):
                lbl = _PA.PROC_ACTIONS[akey]["label"]
                gm.addAction("全员 · %s" % lbl, lambda _=False, a=akey: self.trigger_group_proc_action(a))
            gm.addSeparator()
            gm.addAction("仅这只 · 转圈圈", lambda p=pet: p.play_proc_action("spin_360"))
            gm.addAction("仅这只 · 开心蹦跶", lambda p=pet: p.play_proc_action("joy_bounce"))
        except Exception:
            pass

    def _add_tray_ocr_action(self, menu):
        """托盘里显示本地取字状态，点它直接取字。

        为什么要放托盘：OCR 就绪状态原先只有设置页能看到，
        用户每次都得进设置确认「F2 到底能不能用」。放到托盘后
        右键一眼就知道，而且能直接点它取字。

        菜单项文字随状态变：
          开关关着        → 「本地取字（已关闭）」
          已就绪          → 「本地取字（F2）」        点击 → 直接取字
          启动中/重启中   → 「本地取字（启动中…）」
          出错            → 「本地取字（失败，点此重试）」
        """
        try:
            svc = getattr(self, "_ocr_service", None)
            if svc is None:
                return
            key = "F2"
            try:
                key = (svc.config() or {}).get("hotkey", "f2").upper()
            except Exception:
                pass
            if not svc.enabled:
                label, tip, enabled = "本地取字（已关闭）", "到 设置 →「本地取字」里开启", False
            elif svc.ready:
                label, tip, enabled = ("本地取字（%s）" % key,
                                       "按 %s 框选取字；点这里也可以" % key, True)
            elif svc.phase in ("starting", "pending"):
                label, tip, enabled = ("本地取字（启动中…）",
                                       "取字服务正在启动，稍等就好", False)
            elif svc.phase == "error":
                label, tip, enabled = ("本地取字（失败，点此重试）",
                                       svc.status or "取字服务异常", True)
            elif svc.phase == "blocked":
                label, tip, enabled = ("本地取字（被占用）",
                                       svc.status or "原 F2 工具仍在运行", False)
            else:
                # idle 但没 ready：可能刚好在退避重启
                label, tip, enabled = ("本地取字（未就绪，点此启动）",
                                       svc.status or "取字服务未启动", True)

            act = menu.addAction(label, self.open_local_ocr)
            act.setEnabled(enabled)
            if tip:
                act.setToolTip(tip)
        except Exception as ex:
            # 托盘菜单不能因为这一项失败就整个建不出来
            try:
                self._app_runtime['log'](
                    "[取字] 托盘状态项构建失败: %s: %s"
                    % (type(ex).__name__, ex),
                    self._app_runtime['logging'].WARNING)
            except Exception:
                pass

    def build_tray_menu(self):
        """托盘菜单：显示/隐藏、本地取字、回到屏幕内、设置…、退出。"""
        pet = self.main_pet
        m = self._app_runtime['QMenu'](pet)
        m.addAction("显示/隐藏", lambda: self.toggle_visible(self.main_pet))
        # 本地取字：一眼看到状态，点它直接取字（不用先进设置页确认）
        self._add_tray_ocr_action(m)
        m.addAction("回到屏幕内", lambda: pet.snap_into_screen())
        m.addSeparator()
        # 「别吵我」：全局静默，不影响待办/日程（那是约定）
        _mute_left = 0
        try:
            if self._care is not None:
                _mute_left = int(self._care.global_muted_left() // 60)
        except Exception:
            pass
        if _mute_left > 0:
            m.addAction("取消静默（还剩 %d 分钟）" % _mute_left,
                         self._clear_care_mute)
        else:
            m.addAction("别吵我（4 小时）", lambda: self.mute_care_all(4))
        m.addSeparator()
        m.addAction("设置…", lambda: self.open_settings())
        # 「重启」：重新加载代码，调试时免去手动开关
        m.addAction("重启", self.restart_app)
        m.addAction("退出", self.quit_app)
        return m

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

    def get_pet_state(self, pet_id):
        """返回该宠物当前状态：VISIBLE / HIDDEN / TEMP_HIDDEN。

        判定顺序（以 PetWindow 真实可见性为准）：
          1. 窗口真实可见 → VISIBLE
          2. 不可见且被截屏守卫临时隐藏 → TEMP_HIDDEN
          3. 其余不可见 → HIDDEN（配置里 display=false）
        """
        w = self.get_pet(pet_id)
        if w is None:
            return self._app_runtime['PET_HIDDEN']
        # 1) 真实可见就是 VISIBLE（无论配置怎么写）
        try:
            if w.isVisible():
                return self._app_runtime['PET_VISIBLE']
        except Exception:
            pass
        # 2) 不可见：区分临时隐藏与手动隐藏
        if self._capture_hidden:
            return self._app_runtime['PET_TEMP_HIDDEN']
        return self._app_runtime['PET_HIDDEN']

    def pet_mode_text(self, pet_id):
        """模式 → 中文文字。"""
        w = self.get_pet(pet_id)
        mode = (w.mode if w is not None else
                (self._pet_cfg(pet_id) or {}).get("mode", "wander"))
        return self._app_runtime['PET_MODE_TEXT'].get(mode, self._app_runtime['PET_MODE_TEXT']["wander"])

    def pet_name(self, pet_id):
        """宠物名字（缺省时按序号补）。"""
        cfg = self._pet_cfg(pet_id) or {}
        name = (cfg.get("name") or "").strip()
        if name:
            return name
        ids = [x.get("id") for x in (self.cfg.get("pets") or [])]
        try:
            return self._app_runtime['default_pet_name'](ids.index(pet_id))
        except ValueError:
            return pet_id

    def _pet_cfg(self, pet_id):
        for x in (self.cfg.get("pets") or []):
            if x.get("id") == pet_id:
                return x
        return None

    def set_visible(self, pet_id, visible, reason="manual"):
        """所有显示/隐藏操作的唯一入口。

        visible=True  → 显示（并写入 display=true）
        visible=False → 隐藏；reason 决定是否写配置：
                        manual / tray / settings → 写 display=false（HIDDEN）
                        capture                  → 不写配置（TEMP_HIDDEN）
        """
        w = self.get_pet(pet_id)
        if w is None:
            return False
        temp = reason == "capture"
        if not temp and not self.save_pet_changes(pet_id, {"display": bool(visible)}):
            return False
        # 临时隐藏要打上"当前处于临时隐藏"的标记，get_pet_state 靠它区分
        if temp:
            self._capture_hidden = not visible
        if visible:
            if not self._app_runtime['TEST_MODE']:
                try:
                    w.show()
                    w.raise_()
                except Exception:
                    pass
            w.set_animation_visible(True)
        else:
            try:
                w.hide()
            except Exception:
                pass
            w.set_animation_visible(False)
        state = self.get_pet_state(pet_id)
        self._app_runtime['log']("[显示] %s -> %s（%s）" % (pet_id, state, reason))
        self.pet_state_changed.emit(pet_id, state, reason)
        return True

    def toggle_visible(self, pet=None):
        """按当前状态取反（不改文字、不自己算状态）。"""
        pet = pet or self.main_pet
        if pet is None:
            return
        pid = pet.pet_id
        cur = self.get_pet_state(pid)
        if cur == self._app_runtime['PET_VISIBLE']:
            self.set_visible(pid, False, "tray")
        else:
            # HIDDEN 或 TEMP_HIDDEN 都走"显示"
            self.set_visible(pid, True, "tray")

    def restart_app(self):
        """先确认允许退出，再启动新进程并清理旧进程。

        新进程带 --restart 参数，会轮询等待本进程释放单实例 Mutex，
        因此不会因「已有实例」而启动失败。
        源码启动器、直接运行源码和独立打包版均使用各自入口。
        """
        if getattr(self, "_exit_pending", False):
            return False
        self._exit_pending = True
        if not self._can_exit_app():
            self._exit_pending = False
            return False
        try:
            exe, args = self._app_runtime['desktop_launch_command'](restart=True)
            flags = getattr(self._app_runtime['subprocess'], "CREATE_NO_WINDOW", 0)
            self._app_runtime['subprocess'].Popen([exe] + args, cwd=self._app_runtime['APP_DIR'], creationflags=flags,
                             close_fds=True)
            self._app_runtime['log']("[重启] 已启动新进程：%s %s" % (exe, " ".join(args)))
            try:
                self.say_main("重启中…")
            except Exception:
                pass
        except Exception as ex:
            self._exit_pending = False
            self._app_runtime['log']("[重启] 启动新进程失败: %s: %s"
                % (type(ex).__name__, self._app_runtime['mask_secrets'](str(ex))), self._app_runtime['logging'].ERROR)
            try:
                if not self._app_runtime['TEST_MODE']:
                    self._app_runtime['QMessageBox'].warning(self.main_pet, "重启失败",
                                        "无法启动新进程。当前桌宠与未保存输入仍保留，请稍后重试。")
            except Exception:
                pass
            return False
        # 新进程已有 --restart 的 Mutex 等待；不再延迟后重复询问草稿，
        # 避免等待期间又发生编辑或再次点击重启。
        self._finish_app_exit()
        return True

    def quit_app(self):
        """退出被取消时不停止任何服务；确认后才进行清理。"""
        if getattr(self, "_exit_pending", False):
            return False
        self._exit_pending = True
        if not self._can_exit_app():
            self._exit_pending = False
            return False
        self._finish_app_exit()
        return True

    def _can_exit_app(self):
        """复用待办草稿确认，不先清空输入、不先停止服务。"""
        island = getattr(self, "_island", None)
        manager = getattr(island, "todo_manager", None)
        try:
            if manager is not None:
                if manager.form.dirty and self._capture_hidden:
                    self._app_runtime['log']("[退出] 截图隐藏中存在待办草稿，本次取消；恢复后保存或确认放弃。")
                    return False
                if not manager.can_leave():
                    self._app_runtime['log']("[退出] 用户保留待办草稿，本次取消；服务仍运行。")
                    return False
            return True
        except Exception as ex:
            self._app_runtime['log']("[退出] 草稿检查失败，本次取消: %s" % self._app_runtime['mask_secrets'](str(ex)), self._app_runtime['logging'].WARNING)
            return False

    def _finish_app_exit(self):
        """仅在退出已批准后调用；保存清理后直接结束事件循环。"""
        self._app_runtime['log']("[退出] 已批准，开始保存与服务清理。")
        self.cancel_look_screen(notify=False)
        island = getattr(self, "_island", None)
        manager = getattr(island, "todo_manager", None)
        if manager is not None:
            manager._quit()  # 保留输入直到进程退出，避免 closeEvent 再次否决。
        for name in ("_island", "_weather_service", "_ocr_service"):
            service = getattr(self, name, None)
            if service is not None:
                try:
                    service.stop()
                except Exception as ex:
                    self._app_runtime['log']("退出服务清理失败: %s: %s" % (name, self._app_runtime['mask_secrets'](str(ex))), self._app_runtime['logging'].WARNING)
        try:
            if self.settings_window is not None:
                self.settings_window.close()
                self.settings_window = None
        except Exception as ex:
            self._app_runtime['log']("退出设置清理失败: %s" % self._app_runtime['mask_secrets'](str(ex)), self._app_runtime['logging'].WARNING)
        try:
            if self.chat_window is not None:
                try:
                    self.chat_window.shutdown()
                finally:
                    self.chat_window.hide()  # 聊天 closeEvent 也会 ignore，退出时先隐藏。
        except Exception as ex:
            self._app_runtime['log']("退出聊天清理失败: %s" % self._app_runtime['mask_secrets'](str(ex)), self._app_runtime['logging'].WARNING)
        self.save_cfg()
        if self.tray is not None:
            self.tray.hide()
        # QApplication.quit() 会再向所有顶层窗口发送 Close 事件；任意
        # ignore() 都能让已停服务的旧实例继续占锁。草稿已在 _can_exit_app
        # 确认，配置/聊天亦已显式保存，不能再次走可否决的关闭流程。
        self._app_runtime['log']("[退出] 保存与服务清理完成，结束事件循环。")
        self._app_runtime['QApplication'].exit(0)
