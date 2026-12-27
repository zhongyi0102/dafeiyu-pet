# -*- coding: utf-8 -*-
"""feature_controls.py — 功能开关、提醒回位与台词抽取协作。

从 controls.py 拆出，全部接收 app 实例（self），通过 EXPORT 绑定回 ControlsDomain。
行为、日志格式、异常兜底与原 controls.py 逐行等价。
"""
from __future__ import annotations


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
    if hasattr(self, "notify_todo_celebrate"):
        self.notify_todo_celebrate("ack")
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


EXPORT = {
    "is_enabled": is_enabled,
    "set_feature": set_feature,
    "_apply_feature_side_effects": _apply_feature_side_effects,
    "_do_acknowledge": _do_acknowledge,
    "_ack_action_then_return": _ack_action_then_return,
    "_cancel_pending_return": _cancel_pending_return,
    "_event_delivery_valid": _event_delivery_valid,
    "_aff_pick": _aff_pick,
    "_persona_pool": _persona_pool,
    "_pick_line": _pick_line,
}
