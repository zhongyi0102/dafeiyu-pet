# -*- coding: utf-8 -*-
"""提醒投递、宠物走近/气泡/音效、确认与稍后 Mixin（从 app_reminders.py 拆出）。"""
from petcore.consts import REMIND_ACK_HOLD
from petcore.todo import delivery_channels, reminder_policy


class ReminderDeliveryMixin:

    def reminder_sound_enabled(self, kind, todo_id=None):
        """旧记录沿用提示音；每条待办的通知选择不改变原提醒准入规则。"""
        if kind == "todo" and todo_id:
            item = next((row for row in self._rem_extras().get("todos") or []
                         if row.get("id") == todo_id), None)
            return (item or {}).get("notify", "sound") != "text"
        return True

    def _fire_reminder(self, kind, text=None, title=None, icon=None, todo_id=None,
                       schedule_id=None, on_shown=None, test=False, on_result=None,
                       todo_delivery=None, todo_batch=None):
        """开始提醒流程；True 只表示已接收，记账由气泡成功后的 on_shown 完成。

        流程分四段：调用栈诊断 → 门控 → 台词准备 → 灵动岛承接 → 宠物气泡。
        """
        self._fire_reminder_diag(kind)
        if not self._fire_gate(kind):
            return False
        self._remind_firing = True
        self._app_runtime['log']("[诊断] %s 通过防叠加检查，_remind_firing 置 True" % kind)

        try:
            text, icon = self._fire_prepare_line(kind, text, icon, test)
        except Exception as ex:
            self._remind_firing = False
            self._app_runtime['log']("[提醒] 台词准备失败: %s" % ex,
                                     self._app_runtime['logging'].WARNING)
            return False

        if not text:
            # 生活关心实时生成未成功：静默跳过，不弹气泡也不回落固定台词。
            self._remind_firing = False
            try:
                self._app_runtime['log']("[提醒] %s 台词为空，静默跳过" % kind,
                                         self._app_runtime['logging'].DEBUG)
            except Exception:
                pass
            return False

        # 内置岛只承接已选种类；不移动宠物、不同时显示第二份气泡。
        # 仍在原队列里记账，失败不能消耗 due / 冷却 / 每日次数。
        island = getattr(self, "_island", None)
        if island is not None and not self._app_runtime['TEST_MODE'] and kind in ("todo", "water", "stand", "eyes"):
            handled, delivered = self._fire_via_island(
                island, kind, text, icon, todo_id, schedule_id,
                todo_delivery, todo_batch, on_shown, test, on_result)
            if handled:
                if delivered:
                    self._maybe_speak_reminder(kind, text)
                    if hasattr(self, "notify_reminder_delivered"):
                        self.notify_reminder_delivered(kind)
                return delivered
            # 岛已关闭：解除接收锁，继续下方原宠物气泡流程。

        ok = self._fire_via_pet(
            kind, text, icon, todo_id, schedule_id, todo_delivery,
            todo_batch, on_shown, test, on_result)
        if ok:
            self._maybe_speak_reminder(kind, text)
            if hasattr(self, "notify_reminder_delivered"):
                self.notify_reminder_delivered(kind)
        return ok

    def _maybe_speak_reminder(self, kind, text):
        """提醒已触达后可选轻声语音播报（严格受免打扰/语音开关/翻唱互斥保护）。"""
        if not text or self._app_runtime.get("TEST_MODE"):
            return
        try:
            if self._in_dnd():
                return
            vcfg = self.voice_cfg()
            if not (vcfg.get("enabled") and vcfg.get("remind_voice", True)):
                return
            cw = getattr(self, "chat_win", None)
            if cw is not None and getattr(cw, "_cover_session_id", None):
                return
            self.speak_voice(text)
        except Exception as ex:
            self._app_runtime['log']("[提醒] 语音轻播报跳过(%s): %s" % (kind, ex),
                                     self._app_runtime['logging'].DEBUG)

    def _fire_reminder_diag(self, kind):
        """记录调用栈（定位重复触发来源）。"""
        try:
            import traceback as _tb
            _st = _tb.extract_stack()
            # 只取本项目内的帧，跳过 Qt 内部
            _frames = []
            for _f in _st[:-1]:
                if "dafeiyu-pet" in (_f.filename or ""):
                    _frames.append("%s:%d %s" % (
                        self._app_runtime['os'].path.basename(_f.filename),
                        _f.lineno, _f.name))
            self._app_runtime['log']("[诊断] _fire_reminder(%s) 调用栈: %s"
                % (kind, " <- ".join(reversed(_frames[-6:])) or "(空)"))
        except Exception:
            pass

    def _fire_gate(self, kind):
        """门控：功能开关 / 免打扰 / 间隔 / 防叠加。返回 True 表示可以发。"""
        if not self.is_enabled("reminders"):
            self._app_runtime['log']("[提醒] %s 被跳过（功能关闭）" % kind)
            return False
        if self._in_dnd():
            self._app_runtime['log']("[提醒] %s 被跳过（免打扰时段）" % kind)
            return False
        if self._reminder_spacing_blocked():
            return False
        # 已有提醒气泡在显示，或正在触发流程中 → 不叠加
        # 注意：气泡是延迟 200ms 才显示的（_begin_remind_at_pet 里 _show），
        # 所以必须用独立的「触发中」标志，不能只看 remind_text。
        try:
            pet0 = self.main_pet
            if getattr(self, "_remind_firing", False):
                self._app_runtime['log']("[诊断] %s 被拦：_remind_firing=True" % kind)
                return False
            if pet0 is not None and getattr(pet0, "remind_text", ""):
                self._app_runtime['log']("[诊断] %s 被拦：remind_text=%r"
                    % (kind, pet0.remind_text[:20]))
                return False
        except Exception:
            pass
        return True

    def _fire_prepare_line(self, kind, text, icon, test):
        """准备台词与图标。返回 (text, icon)。

        四层红线：
          - 待办/日程/外部已给 text：原样使用，绝不漏提醒；
          - 生活关心（water/stand/eyes）+ 非测试 + 开启实时生成：
            生成失败返回空串，由调用方静默跳过，不回落固定台词；
          - 测试按钮（test=True）或未开启实时生成：沿用固定台词池。
        """
        icon = icon or self._app_runtime['REMIND_ICONS'].get(
            kind, self._app_runtime['REMIND_ICON_CLOCK'])
        if text is None:
            care_kinds = ("water", "stand", "eyes")
            if kind in care_kinds and not test:
                if self.is_enabled("care_live_generate"):
                    text = self._care_live_line(kind) or ""
                    if not text:
                        self._app_runtime['log'](
                            "[提醒] %s 实时生成未成功，静默跳过（不发固定台词）" % kind,
                            self._app_runtime['logging'].INFO)
                        return "", icon
                else:
                    pool = self._app_runtime['REMIND_LINES'].get(kind) or ["该休息一下了。"]
                    text = self._pick_line(pool, "remind_" + kind,
                                           pool_name="%s_LINES" % kind.upper())
            else:
                # 待办/日程/测试/其他类型：固定台词兜底，必须送达。
                pool = self._app_runtime['REMIND_LINES'].get(kind) or ["该休息一下了。"]
                text = self._pick_line(pool, "remind_" + kind,
                                       pool_name="%s_LINES" % kind.upper())
        self._app_runtime['log']("[提醒] %s -> %s"
            % (self._app_runtime['REMINDERS'].get(kind, kind), text))
        return text, icon

    def _fire_via_island(self, island, kind, text, icon, todo_id, schedule_id, todo_delivery, todo_batch, on_shown, test, on_result):
        return delivery_channels._fire_via_island(self, island, kind, text, icon, todo_id, schedule_id, todo_delivery, todo_batch, on_shown, test, on_result)

    def _fire_via_pet(self, kind, text, icon, todo_id, schedule_id, todo_delivery, todo_batch, on_shown, test, on_result):
        return delivery_channels._fire_via_pet(self, kind, text, icon, todo_id, schedule_id, todo_delivery, todo_batch, on_shown, test, on_result)

    def _finish_reminder_delivery(self, ctx, shown=False):
        return delivery_channels._finish_reminder_delivery(self, ctx, shown)

    def _begin_remind_at_pet(self, pet, ctx, animate=True):
        return delivery_channels._begin_remind_at_pet(self, pet, ctx, animate)

    def _show_remind_bubble(self, pet, text, icon, kind, todo_id=None, schedule_id=None):
        return delivery_channels._show_remind_bubble(self, pet, text, icon, kind, todo_id, schedule_id)

    def _return_pet_after_remind(self):
        return delivery_channels._return_pet_after_remind(self)

    def _release_remind_rest(self, pet):
        """解除提醒期间的休息锁（回位完成后调用）。"""
        try:
            # 回位完成 → 解除防重入锁，允许下次提醒确认
            self._ack_inflight = False
        except Exception:
            pass
        try:
            if pet is None:
                return
            # 睡觉状态（rest 远大于现在）不要误清
            now_ms = pet.t * self._app_runtime['TICK']
            if getattr(pet, "_idle_stage", "normal") == "sleep":
                return
            if pet.rest_until > now_ms + 30000:
                return
            pet.rest_until = 0
            pet.update()
        except Exception as ex:
            self._app_runtime['log']("[提醒] 解除休息失败: %s" % ex, self._app_runtime['logging'].DEBUG)

    def _remind_reply(self, pool, key):
        """提醒回话：随机取一条，避免连续重复。"""
        try:
            return self._pick_line(pool, "remind_reply_" + key)
        except Exception:
            return pool[0] if pool else ""

    def _close_test_reminder(self, kind, todo_id=None, schedule_id=None):
        island = getattr(self, "_island", None)
        ctx = island.window.reminder if island is not None else None
        if (ctx and ctx.get("test") and ctx["kind"] == kind
                and ctx.get("todo_id") == todo_id and ctx.get("schedule_id") == schedule_id):
            return True  # 岛由 respond 清理，保持原页面与焦点恢复逻辑。
        pet = self.main_pet
        if (pet is not None and getattr(pet, "remind_test", False)
                and pet.remind_text and pet.remind_kind == kind
                and pet.remind_todo_id == todo_id and pet.remind_schedule_id == schedule_id):
            pet.hide_remind_bubble()
            self._return_pet_after_remind()
            return True
        return False

    def acknowledge_reminder(self, kind, todo_id=None, schedule_id=None, *, todo_delivery=None):
        return reminder_policy.acknowledge_reminder(self, kind, todo_id, schedule_id, todo_delivery=todo_delivery)

    def _persist_reminder_ack(self, kind, todo_id=None, schedule_id=None, *, todo_delivery=None):
        return reminder_policy._persist_reminder_ack(self, kind, todo_id, schedule_id, todo_delivery=todo_delivery)

    def snooze_reminder(self, kind, todo_id=None, schedule_id=None, *, todo_delivery=None):
        return reminder_policy.snooze_reminder(self, kind, todo_id, schedule_id, todo_delivery=todo_delivery)

    def _reset_reminder_clock(self):
        return reminder_policy._reset_reminder_clock(self)

    def _reminder_spacing_blocked(self):
        return reminder_policy._reminder_spacing_blocked(self)

    def _due_reminder_entries(self, now, kinds=('todo', 'schedule')):
        return reminder_policy._due_reminder_entries(self, now, kinds)

    def _check_reminders(self):
        return reminder_policy._check_reminders(self)

    def _check_todos(self, blocked, now):
        return reminder_policy._check_todos(self, blocked, now)

    def todo_is_presenting(self, todo_id):
        return reminder_policy.todo_is_presenting(self, todo_id)

    def complete_notified_todo(self, todo_id):
        return reminder_policy.complete_notified_todo(self, todo_id)

    def _prepare_schedule_due(self, now):
        return reminder_policy._prepare_schedule_due(self, now)

    def _check_schedules(self, blocked, now):
        return reminder_policy._check_schedules(self, blocked, now)

    def schedule_is_presenting(self, sid):
        pending = getattr(self, "_remind_pending", None)
        if pending and pending.get("schedule_id") == sid:
            return True
        pet = self.main_pet
        return bool(pet and pet.remind_text and pet.remind_schedule_id == sid)

    def handle_remind_chat(self, text):
        """聊天发送前调用：命中就加一条待办并回执，返回 True 表示已处理。"""
        if not self.is_enabled("remind_todo"):
            return False
        parsed = self.parse_remind_command(text)
        if not parsed:
            return False
        secs, body = parsed
        due = self._app_runtime['time'].time() + secs
        when = self._app_runtime['datetime'].datetime.fromtimestamp(due)
        tid = self.add_todo(body, due, repeat="once",
                            at=when.strftime("%H:%M"))
        if tid is None:
            return False
        mins = secs // 60
        self.say_main("记下了：%d 分钟后提醒你「%s」" % (mins, body))
        return True

    def _done_today(self):
        """取今日计数；跨天自动清零。"""
        ex = self._rem_extras()
        dt = ex.get("done_today")
        if not isinstance(dt, dict):
            dt = {"date": "", "water": 0, "stand": 0, "eyes": 0, "todo": 0}
            ex["done_today"] = dt
        today = self._app_runtime['datetime'].date.today().strftime("%Y-%m-%d")
        if dt.get("date") != today:
            dt["date"] = today
            for k in ("water", "stand", "eyes", "todo"):
                dt[k] = 0
            self.save_cfg()
        return dt

    def _say_short(self, text, hold=REMIND_ACK_HOLD):
        """宠物冒一句短气泡（默认 1.5 秒）。"""
        pet = self.main_pet
        if pet is None or not text:
            return
        try:
            pet.bubble_inner = False
            pet.bubble_text = text
            pet.bubble_until = pet.t * self._app_runtime['TICK'] / 1000.0 + max(0.6, float(hold))
            pet.last_line = text
            # 锁定这段时间：其他来源（转身/动作链/点击回应）不许覆盖这句
            pet._short_line_lock_until = pet.bubble_until
            pet.update()
        except Exception as ex:
            self._app_runtime['log']("[提醒] 短气泡失败: %s" % ex, self._app_runtime['logging'].DEBUG)

    def _check_daily_ritual(self, now=None):
        """早安（06:00~11:30）与晚安（23:30~01:59）每日轻问候，每天各最多一次。

        遵守免打扰、会议/全屏静默，且天气与待办条数由程序确定性拼接。
        """
        try:
            if not self.cfg.get("daily_ritual_enabled", True):
                return ""
            if self._in_dnd() or self._notification_paused():
                return ""
            from petcore.proactive import scene_automation as SA
            cur = now or self._app_runtime['datetime'].datetime.now()
            today = cur.strftime("%Y-%m-%d")
            st = self.cfg.get("daily_ritual_state")
            if not isinstance(st, dict):
                st = {}
                self.cfg["daily_ritual_state"] = st

            # 统计未完成待办条数
            todo_data = (self.state.data("todo") or {}) if hasattr(self, "state") else {}
            todos = todo_data.get("todos") if isinstance(todo_data, dict) else []
            pending = sum(1 for t in (todos or []) if isinstance(t, dict) and not t.get("done"))

            msg = ""
            if SA.should_trigger_ritual("morning", st.get("morning_date", ""), today, cur.hour, cur.minute):
                wdata = (self.state.data("weather") or {}) if hasattr(self, "state") else {}
                snap = wdata.get("snapshot") if isinstance(wdata, dict) else None
                msg = SA.build_morning_greeting(
                    city=str(self.cfg.get("city") or ""), weather_snap=snap, todo_count=pending)
                st["morning_date"] = today
            elif SA.should_trigger_ritual("night", st.get("night_date", ""), today, cur.hour, cur.minute):
                msg = SA.build_night_greeting(todo_undone=pending)
                st["night_date"] = today
            if not msg:
                return ""
            self.save_cfg()
            self.say_main(msg)
            vcfg = self.voice_cfg() if hasattr(self, "voice_cfg") else {}
            if vcfg.get("enabled") and vcfg.get("remind_voice", True):
                self.speak_voice(msg, emotion="温柔")
            self._app_runtime['log']("[情景] 每日问候已触发：%s" % msg)
            return msg
        except Exception as ex:
            self._app_runtime['log']("[情景] 每日问候异常: %s" % ex, self._app_runtime['logging'].DEBUG)
            return ""
