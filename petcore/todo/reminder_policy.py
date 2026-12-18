# -*- coding: utf-8 -*-
"""reminder_policy.py — 提醒确认/稍后持久化、门禁节流与待办/日程到期判定（零 Qt，从 app_reminder_delivery.py 拆出）。"""

def acknowledge_reminder(self, kind, todo_id=None, schedule_id=None, *, todo_delivery=None):
    """点「知道了」：计入今日完成数 + 清零忽略计数 + 播回应动作 + 回位。

    节奏：短回话 → 回应动作（没有素材则轻微蹦跳）→ 动作结束再回位。
    rest_until 在回位完成后才解除（见 _return_pet_after_remind）。

    防重入：同一次提醒的确认只处理一次（防 Enter 自动重复 / 按钮与键盘同时触发）。
    """
    if self._close_test_reminder(kind, todo_id, schedule_id):
        return True
    # 防重入：本轮提醒已确认过就直接返回
    try:
        if getattr(self, "_ack_inflight", False):
            self._app_runtime['log']("[提醒] 忽略重复确认（%s）" % kind)
            return False
        self._ack_inflight = True
    except Exception:
        pass
    try:
        return self._do_acknowledge(kind, todo_id, schedule_id, todo_delivery=todo_delivery)
    except Exception:
        self._ack_inflight = False
        raise

def _persist_reminder_ack(self, kind, todo_id=None, schedule_id=None, *, todo_delivery=None):
    """条目确认和今日次数一次保存；失败原对象回滚，允许用户重试。"""
    ex = self._rem_extras()
    previous_counts = ex.get("done_today")
    counts = dict(previous_counts or {})
    today = self._app_runtime['datetime'].date.today().isoformat()
    if counts.get("date") != today:
        counts = {"date": today, "water": 0, "stand": 0, "eyes": 0, "todo": 0}
    key = kind if kind in ("water", "stand", "eyes") else "todo"
    counts[key] = int(counts.get(key, 0)) + 1
    ex["done_today"] = counts
    item = None
    entries = ex.get("todos" if todo_id else "schedules") or []
    entry_id = todo_id or schedule_id
    if entry_id:
        item = next((it for it in entries if it.get("id") == entry_id), None)
    if todo_delivery and item is None:
        if previous_counts is None:
            ex.pop("done_today", None)
        else:
            ex["done_today"] = previous_counts
        self._ack_inflight = False
        return False
    previous_item = self._app_runtime['copy'].deepcopy(item) if item is not None else None
    if item is not None:
        if todo_id and self._app_runtime['TE'].is_event(item):
            if not self._app_runtime['TE'].acknowledge(item, todo_delivery, self._app_runtime['time'].time()):
                if previous_counts is None:
                    ex.pop("done_today", None)
                else:
                    ex["done_today"] = previous_counts
                self._ack_inflight = False
                return False
        elif todo_id:
            item["done"] = item.get("repeat") == "once"
            item["completed_at"] = self._app_runtime['time'].time()
            item.pop("snoozed_until", None)
        elif item.get("repeat") == "once":
            item["done"] = True
            item.pop("snoozed_until", None)
    try:
        saved = self.save_cfg()
    except Exception:
        saved = False
    if saved:
        return True
    if previous_counts is None:
        ex.pop("done_today", None)
    else:
        ex["done_today"] = previous_counts
    if item is not None:
        item.clear()
        item.update(previous_item)
    self._ack_inflight = False
    return False

def snooze_reminder(self, kind, todo_id=None, schedule_id=None, *, todo_delivery=None):
    """点「稍后再提醒」：按条目保存本次到期时间，不改原有重复时刻。

    防重入：同一次提醒只处理一次（防 Enter 重复 / 按钮与键盘同时触发）。
    """
    if self._close_test_reminder(kind, todo_id, schedule_id):
        return True
    try:
        if getattr(self, "_ack_inflight", False):
            self._app_runtime['log']("[提醒] 忽略重复延后（%s）" % kind)
            return False
        self._ack_inflight = True
    except Exception:
        pass
    mins = self.reminder_snooze_minutes()
    now = self._app_runtime['time'].time()
    deadline = now + mins * 60
    entries = (self._rem_extras().get("todos") or []) if kind == "todo" else (
        (self._rem_extras().get("schedules") or []) if kind == "schedule" else [])
    entry_id = todo_id if kind == "todo" else schedule_id
    if kind == "todo" and todo_delivery and not any(item.get("id") == entry_id for item in entries):
        self._ack_inflight = False
        return False
    for item in entries:
        if item.get("id") == entry_id:
            previous = self._app_runtime['copy'].deepcopy(item)
            if kind == "todo" and self._app_runtime['TE'].is_event(item):
                if not self._app_runtime['TE'].snooze(item, todo_delivery, deadline):
                    self._ack_inflight = False
                    return False
            else:
                item["snoozed_until"] = deadline
                item["done"] = False
                if kind == "todo":
                    item["completed_at"] = 0.0
            try:
                saved = self.save_cfg()
            except Exception:
                saved = False
            if not saved:
                item.clear()
                item.update(previous)
                self._ack_inflight = False
                return False
            break
    # 关心类：持久化显式延后，不改 last_fire 和每日次数。
    try:
        if self._care is not None and kind in self._app_runtime['CARE_KINDS']:
            if not self._care.snooze_kind(kind, seconds=mins * 60, now=now):
                self._ack_inflight = False
                return False
    except Exception as ex:
        self._app_runtime['log']("[关心] 延后记录失败: %s: %s"
            % (type(ex).__name__, ex), self._app_runtime['logging'].DEBUG)
        self._ack_inflight = False
        return False
    if kind in self._rem_next:
        self._rem_next[kind] = deadline
    self._care_last_acked = True     # 已处理，不算忽略
    if self.main_pet is not None:
        self.main_pet.hide_remind_bubble()
    self._return_pet_after_remind()
    self._say_short(self._remind_reply(self._app_runtime['REMIND_SNOOZE_LINES'], "snooze"))
    self._app_runtime['log']("[提醒] %s 延后 %d 分钟" % (kind, mins))
    self.reminder_state_changed.emit()
    return True

def _reset_reminder_clock(self):
    """启动/唤醒后重新计时（错过的提醒不堆叠）。"""
    now = self._app_runtime['time'].time()
    self._prepare_schedule_due(now)
    for kind in self._app_runtime['REMINDERS']:
        snoozed = self._care.snoozed_until.get(kind, 0) if self._care is not None else 0
        self._rem_next[kind] = snoozed or (now + self._rem_minutes(kind) * 60)

def _reminder_spacing_blocked(self):
    """按真实气泡结束留空档；悬停延长也有效，不依赖系统时钟。"""
    previous_pet = self._remind_spacing_pet
    if previous_pet is not None:
        if getattr(previous_pet, "remind_text", ""):
            return True
        self._remind_spacing_pet = None
        self._remind_gap_until = self._app_runtime['time'].monotonic() + self._app_runtime['REMIND_QUEUE_GAP_SEC']
    return self._app_runtime['time'].monotonic() < self._remind_gap_until

def _due_reminder_entries(self, now, kinds=("todo", "schedule")):
    """共同排序：实际到期时间、同时间待办优先、同类原列表顺序。"""
    if "schedule" in kinds and self.is_enabled("remind_schedule"):
        self._prepare_schedule_due(now)
    entries = []
    ex = self._rem_extras()
    for priority, kind in enumerate(("todo", "schedule")):
        if kind not in kinds or not self.is_enabled("remind_" + kind):
            continue
        for index, item in enumerate(ex.get(kind + "s") or []):
            if not item.get("enabled", True) or item.get("done"):
                continue
            field = "due" if kind == "todo" else "next_due"
            due = self._app_runtime['TE'].next_deadline(item) if kind == "todo" and self._app_runtime['TE'].is_event(item) else (
                item.get("snoozed_until") or item.get(field) or 0)
            if not self._app_runtime['_is_number'](due) or not self._app_runtime['math'].isfinite(due) or due <= 0 or now < due:
                continue
            entries.append((float(due), priority, index, kind, item))
    return sorted(entries, key=lambda entry: entry[:3])

def _check_reminders(self):
    """每秒检查：按到期时间取最早的一条，空闲时才调度日常关心。"""
    if not self.is_enabled("reminders"):
        return
    now = self._app_runtime['time'].time()
    blocked, _why = self._remind_blocked()

    # 已到期但被拒绝的约定仍占优先级；不让日常关心抢走空档。
    self._care_check_ignored(now)
    entries = self._due_reminder_entries(now)
    if self._remind_firing or self._reminder_spacing_blocked():
        return
    if entries:
        # 最早条目被拒绝也不越过它；下个检查周期再评估实时队列。
        if entries[0][3] == "todo":
            self._check_todos(blocked, now)
        else:
            self._check_schedules(blocked, now)
        return
    self._care_tick(now, blocked)

def _check_todos(self, blocked, now):
    for due, _priority, _index, _kind, t in self._due_reminder_entries(now, ("todo",)):
        if self._app_runtime['TE'].is_event(t):
            if blocked:
                return True
            batch = self._app_runtime['TE'].prepare(t, now)
            if batch is None:
                return False

            def event_shown(item=t, expected=batch):
                if not any(row is item for row in self._rem_extras().get("todos") or []):
                    return
                previous = self._app_runtime['copy'].deepcopy(item)
                if not self._app_runtime['TE'].mark_shown(item, expected, self._app_runtime['time'].time()):
                    return
                try:
                    saved = self.save_cfg()
                except Exception:
                    saved = False
                if not saved:
                    item.clear()
                    item.update(previous)
                    self._app_runtime['log']("[提醒] 事件送达记录保存失败，原计划保留", self._app_runtime['logging'].WARNING)
                self.reminder_state_changed.emit()

            self._fire_reminder("todo", text=self._app_runtime['TE'].reminder_text(t, batch),
                                icon=self._app_runtime['REMIND_ICONS']["todo"], todo_id=t["id"],
                                todo_delivery=batch["delivery"], todo_batch=batch,
                                on_shown=event_shown)
            return True
        snoozed = float(t.get("snoozed_until") or 0)
        if blocked:
            return True
        body = (t.get("text") or "待办时间到").strip()
        # 待办用固定模板 + 内容替换，保证语气统一
        tmpl = self._pick_line(self._app_runtime['TODO_LINES'], "remind_todo",
                               pool_name="TODO_LINES")

        def _on_shown(item=t, expected_due=due, was_snoozed=bool(snoozed)):
            # 走动/延迟期间删除或修改的条目不能被旧回调写回。
            if not any(x is item for x in (self._rem_extras().get("todos") or [])):
                return
            current_due = float(item.get("snoozed_until") or item.get("due") or 0)
            if (not item.get("enabled", True) or item.get("done")
                    or current_due != expected_due):
                return
            item.pop("snoozed_until", None)
            item["notified_at"] = self._app_runtime['time'].time()
            item["completed_at"] = 0.0
            if item.get("repeat") == "once":
                item["done"] = True
            elif not was_snoozed or float(item.get("due") or 0) <= self._app_runtime['time'].time():
                item["due"] = self._next_due(item.get("at") or "12:00", item.get("repeat"))
            self.save_cfg()
            self.reminder_state_changed.emit()

        self._fire_reminder("todo", text=tmpl.replace("{content}", body),
                            icon=self._app_runtime['REMIND_ICONS']["todo"], todo_id=t.get("id"),
                            on_shown=_on_shown)
        return True  # 有到期项；只有显示成功回调才消耗，不越过被拒绝项。
    return False

def todo_is_presenting(self, todo_id):
    """正在送达/显示的待办不能被重新安排，避免旧提醒确认写入新周期。"""
    pending = getattr(self, "_remind_pending", None)
    if pending and pending.get("todo_id") == todo_id:
        return True
    island = getattr(self, "_island", None)
    if island and island.window.reminder and island.window.reminder.get("todo_id") == todo_id:
        return True
    pet = self.main_pet
    return bool(pet and pet.remind_text and pet.remind_todo_id == todo_id)

def complete_notified_todo(self, todo_id):
    """补确认已送达的待办，不播放确认动作、不消耗重复待办下一周期。"""
    if self.todo_is_presenting(todo_id):
        return False  # 当前提醒由原确认按钮处理，避免两处重复确认。
    item = next((row for row in self._rem_extras().get("todos") or []
                 if row.get("id") == todo_id), None)
    if item is not None and self._app_runtime['TE'].is_event(item):
        return False  # 新编辑器使用明确的确认实例或完成事件入口。
    if item is None or not item.get("notified_at") or (
            item.get("completed_at", 0) >= item["notified_at"]):
        return False
    if not self._persist_reminder_ack("todo", todo_id=todo_id):
        return False
    self.reminder_state_changed.emit()
    if hasattr(self, "notify_todo_celebrate"):
        self.notify_todo_celebrate("todo")
    return True

def _prepare_schedule_due(self, now):
    """旧日程首次适配：从当前分钟起安排，不追发此前的历史约定。"""
    changed = False
    minute_start = self._app_runtime['datetime'].datetime.fromtimestamp(now).replace(
        second=0, microsecond=0).timestamp()
    for item in (self._rem_extras().get("schedules") or []):
        if item.get("done") or float(item.get("next_due") or 0) > 0:
            continue
        item["next_due"] = self._next_due(
            item.get("at") or "12:00", item.get("repeat"), now=minute_start - 0.001)
        changed = True
    if changed:
        self.save_cfg()

def _check_schedules(self, blocked, now):
    for due, _priority, _index, _kind, it in self._due_reminder_entries(now, ("schedule",)):
        snoozed = float(it.get("snoozed_until") or 0)
        if blocked:
            return True
        line = (it.get("line") or "").strip() or ("%s 时间到啦！" % it.get("name", "定时提醒"))

        def _on_shown(item=it, expected_due=due, expected_snooze=snoozed,
                      expected_rule=(it.get("at"), it.get("repeat"))):
            if not any(x is item for x in (self._rem_extras().get("schedules") or [])):
                return
            if (not item.get("enabled", True) or item.get("done")
                    or float(item.get("snoozed_until") or 0) != expected_snooze
                    or float(item.get("snoozed_until") or item.get("next_due") or 0) != expected_due
                    or (item.get("at"), item.get("repeat")) != expected_rule):
                return
            item.pop("snoozed_until", None)
            if item.get("repeat") == "once":
                item["done"] = True
            else:
                shown_at = self._app_runtime['time'].time()
                # 错过多天只补一次；稍后重播不消耗尚未到期的下一周期。
                if not expected_snooze or float(item.get("next_due") or 0) <= shown_at:
                    item["next_due"] = self._next_due(
                        item.get("at") or "12:00", item.get("repeat"), now=shown_at)
            # 每次成功都落盘；重启同一分钟也不会再次播普通日程。
            self.save_cfg()

        self._fire_reminder("schedule", text=line, icon=self._app_runtime['REMIND_ICON_CLOCK'],
                            schedule_id=it.get("id"), on_shown=_on_shown)
        return True
    return False

