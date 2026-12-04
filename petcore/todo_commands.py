# -*- coding: utf-8 -*-
"""待办和旧定时提醒的编辑命令；不负责界面、准入、送达或确认动作。

读取原配置，由PetApp保存、发布状态及检查正在显示的提醒；保留原数据
格式、校验与失败回滚。各编辑器继续通过PetApp兼容入口调用。
"""
import copy
import datetime
import math
import re
import time

from petcore import todo_events as TE
from petcore.consts import TODO_MAX, log


class TodoCommands:
    def __init__(self, app):
        self.app = app

    def _next_due(self, hhmm, repeat, now=None):
        """算下一次到期时间戳（每天/工作日）。"""
        try:
            h, m = [int(x) for x in hhmm.split(":")]
        except Exception:
            h, m = 12, 0
        now = datetime.datetime.fromtimestamp(time.time() if now is None else now)
        cand = now.replace(hour=h, minute=m, second=0, microsecond=0)
        while True:
            if cand <= now:
                cand += datetime.timedelta(days=1)
                continue
            if repeat == "workday" and cand.weekday() >= 5:
                cand += datetime.timedelta(days=1)
                continue
            break
        return cand.timestamp()

    def add_todo(self, text, due_ts, repeat="once", at="12:00", *, notify="sound"):
        """添加待办（最多 TODO_MAX 条）。"""
        if notify not in ("text", "sound"):
            return None
        ex = self.app._rem_extras()
        todos = ex.get("todos") or []
        if len(todos) >= TODO_MAX:
            return None
        import uuid
        tid = "t" + uuid.uuid4().hex[:20]
        todos.append({"id": tid, "text": (text or "")[:100], "enabled": True,
                      "repeat": repeat, "at": at, "due": float(due_ts),
                      "notify": notify,
                      "done": False, "notified_at": 0.0, "completed_at": 0.0})
        ex["todos"] = todos
        try:
            saved = self.app.save_cfg()
        except Exception:
            saved = False
        if not saved:
            todos.pop()
            return None
        log("[提醒] 添加待办 %s @ %s" % (tid, at))
        self.app.reminder_state_changed.emit()
        return tid

    def add_event_todo(self, text, event, alarms, repeat="once", *, notify="sound"):
        """桌宠编辑器的数据入口；无独立定时器，保存成功后加入原队列。"""
        text = (text or "").strip()
        if not text or len(text) > 100 or notify not in ("text", "sound"):
            return None
        fields = TE.build(event, alarms, repeat)
        ex = self.app._rem_extras()
        previous = ex.get("todos")
        todos = list(previous or [])
        if len(todos) >= TODO_MAX:
            return None
        import uuid
        tid = "t" + uuid.uuid4().hex[:20]
        item = dict(fields, id=tid, text=text, enabled=True, done=False,
                    repeat=repeat, notify=notify, notified_at=0.0, completed_at=0.0,
                    at=datetime.datetime.fromtimestamp(event["start"]).strftime("%H:%M"))
        item["due"] = TE.next_deadline(item)
        todos.append(item)
        ex["todos"] = todos
        try:
            saved = self.app.save_cfg()
        except Exception:
            saved = False
        if not saved:
            if previous is None:
                ex.pop("todos", None)
            else:
                ex["todos"] = previous
            return None
        self.app.reminder_state_changed.emit()
        return tid

    def edit_event_todo(self, todo_id, text, *, event=None, alarms=None, repeat=None, notify=None):
        """只改内容不重排；事件移动时相对提醒跟随、独立日期不变。"""
        item = next((row for row in self.app._rem_extras().get("todos") or []
                     if row.get("id") == todo_id), None)
        text = (text or "").strip()
        if (item is None or not text or len(text) > 100
                or notify is not None and notify not in ("text", "sound")):
            return False
        upgrading = not TE.is_event(item)
        if upgrading and (event is None or alarms is None):
            return False
        previous = copy.deepcopy(item)
        changes = {}
        if event is not None or alarms is not None or repeat is not None:
            if self.app.todo_is_presenting(todo_id):
                return False
            new_repeat = repeat if repeat is not None else item.get("repeat", "once")
            if upgrading:
                changes = TE.build(event, alarms, new_repeat)
                changes["legacy_todo"] = copy.deepcopy(item)
            else:
                changes = TE.reschedule(item, event if event is not None else item["event"],
                                        alarms if alarms is not None else item["alarms"],
                                        new_repeat, time.time())
            changes.update(repeat=new_repeat)
            if changes["event_revision"] != item.get("event_revision"):
                changes["done"] = False
        item.update(changes, text=text)
        if changes:
            item.pop("event_error", None)
            item.pop("snoozed_until", None)
            due = TE.next_deadline(item)
            item["due"] = due if math.isfinite(due) else 0.0
        if notify is not None:
            item["notify"] = notify
        try:
            saved = self.app.save_cfg()
        except Exception:
            saved = False
        if not saved:
            item.clear()
            item.update(previous)
            return False
        self.app.reminder_state_changed.emit()
        return True

    def complete_event_todo(self, todo_id, *, cycle=None):
        """完成事件独立于知道了；重复事件仅结束明确指定的本次。"""
        item = next((row for row in self.app._rem_extras().get("todos") or []
                     if row.get("id") == todo_id), None)
        if item is None or not TE.is_event(item) or self.app.todo_is_presenting(todo_id):
            return False
        previous = copy.deepcopy(item)
        try:
            if not TE.complete(item, cycle, time.time()):
                return False
            saved = self.app.save_cfg()
        except Exception:
            saved = False
        if not saved:
            item.clear()
            item.update(previous)
            return False
        self.app.reminder_state_changed.emit()
        return True

    def remove_todo(self, todo_id):
        ex = self.app._rem_extras()
        previous = ex.get("todos") or []
        ex["todos"] = [t for t in previous if t.get("id") != todo_id]
        try:
            saved = self.app.save_cfg()
        except Exception:
            saved = False
        if not saved:
            ex["todos"] = previous
            return False
        # 删掉待办后，若它正在弹提醒，必须一并撤掉——
        # 否则用户会看到「该做某事了」，但列表里已经没有这一项。
        try:
            self._dismiss_reminder_for(todo_id)
        except Exception as ex2:
            try:
                self.app._app_runtime['log'](
                    "[待办] 撤销已删待办的提醒失败: %s: %s"
                    % (type(ex2).__name__, ex2),
                    self.app._app_runtime['logging'].WARNING)
            except Exception:
                pass
        self.app.reminder_state_changed.emit()
        return True

    def _dismiss_reminder_for(self, todo_id):
        """把正在显示的某个待办提醒撤掉（岛 / 宠物气泡 / 待发队列）。

        三处都要清，任一处漏掉用户就还会看到幽灵提醒。
        """
        if not todo_id:
            return
        app = self.app

        # ① 灵动岛正在显示这条待办
        try:
            island = getattr(app, "_island", None)
            win = getattr(island, "window", None)
            cur = getattr(win, "reminder", None) if win is not None else None
            if isinstance(cur, dict) and cur.get("todo_id") == todo_id:
                win.clear_reminder()
        except Exception:
            pass

        # ② 宠物气泡正在显示这条待办
        try:
            pet = getattr(app, "main_pet", None)
            if pet is not None and getattr(pet, "remind_todo_id", None) == todo_id:
                pet.hide_remind_bubble()
                pet.remind_text = ""
                pet.remind_todo_id = None
        except Exception:
            pass

        # ③ 待发队列里挂着这条待办（已触发但还没真正上屏）
        try:
            pending = getattr(app, "_remind_pending", None)
            if isinstance(pending, dict) and pending.get("todo_id") == todo_id:
                app._remind_pending = None
                app._remind_firing = False
        except Exception:
            pass

    def toggle_todo(self, todo_id, enabled=None):
        for t in (self.app._rem_extras().get("todos") or []):
            if t.get("id") == todo_id:
                if TE.is_event(t) and t.get("event_error"):
                    return False  # 坏/未知版本只能修复保存，不能直接重新启用。
                previous = t.get("enabled", True)
                t["enabled"] = (not t.get("enabled", True)) if enabled is None else bool(enabled)
                try:
                    saved = self.app.save_cfg()
                except Exception:
                    saved = False
                if not saved:
                    t["enabled"] = previous
                    return False
                self.app.reminder_state_changed.emit()
                return True
        return False

    def edit_todo(self, todo_id, text, *, due_ts=None, repeat=None, at=None, notify=None):
        """内容/通知选择不重排；显式时间才原子重排，不改完成/确认规则。"""
        if notify is not None and notify not in ("text", "sound"):
            return False
        text = (text or "").strip()
        if not text or len(text) > 100:
            return False
        if due_ts is not None:
            try:
                due_ts = float(due_ts)
                if not math.isfinite(due_ts) or due_ts <= 0 or repeat not in ("once", "daily", "workday"):
                    return False
                if not isinstance(at, str) or len(at) != 5:
                    return False
                datetime.datetime.strptime(at, "%H:%M")
            except (TypeError, ValueError, OverflowError):
                return False
            if self.app.todo_is_presenting(todo_id):
                return False
        for item in self.app._rem_extras().get("todos") or []:
            if item.get("id") == todo_id:
                if TE.is_event(item) and due_ts is not None:
                    return False  # 原单due表单不能意外覆盖多提醒计划。
                previous = dict(item)
                item["text"] = text
                if notify is not None:
                    item["notify"] = notify
                if due_ts is not None:
                    item.update(due=due_ts, repeat=repeat, at=at, done=False,
                                notified_at=0.0, completed_at=0.0)
                    item.pop("snoozed_until", None)
                try:
                    saved = self.app.save_cfg()
                except Exception:
                    saved = False
                if not saved:
                    item.clear()
                    item.update(previous)
                    return False
                self.app.reminder_state_changed.emit()
                return True
        return False

    @staticmethod
    def _valid_schedule_edit(name, at, repeat, line, due_ts=None):
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 40:
            return False
        if not isinstance(line, str) or len(line) > 120:
            return False
        if at is not None:
            try:
                if (repeat not in ("once", "daily", "workday")
                        or not re.fullmatch(r"[0-9]{2}:[0-9]{2}", at)):
                    return False
                datetime.datetime.strptime(at, "%H:%M")
                if due_ts is not None and (not math.isfinite(float(due_ts)) or float(due_ts) <= 0):
                    return False
            except (TypeError, ValueError, OverflowError):
                return False
        return True

    def add_schedule(self, name, at, repeat="daily", line="", *, due_ts=None):
        if at is None or not self.app._valid_schedule_edit(name, at, repeat, line, due_ts):
            return None
        ex = self.app._rem_extras()
        previous = ex.get("schedules")
        sch = list(previous or [])
        if len(sch) >= TODO_MAX:
            return None
        import uuid
        sid = "s" + uuid.uuid4().hex[:20]
        sch.append({"id": sid, "name": name.strip(), "enabled": True,
                    "repeat": repeat, "at": at, "line": line, "done": False,
                    "next_due": float(due_ts) if due_ts is not None else self.app._next_due(at, repeat)})
        ex["schedules"] = sch
        try:
            saved = self.app.save_cfg()
        except Exception:
            saved = False
        if not saved:
            if previous is None:
                ex.pop("schedules", None)
            else:
                ex["schedules"] = previous
            return None
        self.app.reminder_state_changed.emit()
        return sid

    def edit_schedule(self, sid, name, line, *, due_ts=None, at=None, repeat=None):
        """共用编辑入口，不迁移日程；仅改名称/台词时保留原周期和稍后。"""
        if (due_ts is None and (at is not None or repeat is not None)) or (
                due_ts is not None and at is None):
            return False
        if not self.app._valid_schedule_edit(name, at, repeat, line, due_ts):
            return False
        if due_ts is not None and self.app.schedule_is_presenting(sid):
            return False
        for item in self.app._rem_extras().get("schedules") or []:
            if item.get("id") != sid:
                continue
            previous = dict(item)
            item.update(name=name.strip(), line=line)
            if due_ts is not None:
                item.update(next_due=float(due_ts), at=at, repeat=repeat, done=False)
                item.pop("snoozed_until", None)
            try:
                saved = self.app.save_cfg()
            except Exception:
                saved = False
            if not saved:
                item.clear()
                item.update(previous)
                return False
            self.app.reminder_state_changed.emit()
            return True
        return False

    def remove_schedule(self, sid):
        ex = self.app._rem_extras()
        previous = ex.get("schedules") or []
        if not any(x.get("id") == sid for x in previous):
            return False
        ex["schedules"] = [x for x in previous if x.get("id") != sid]
        try:
            saved = self.app.save_cfg()
        except Exception:
            saved = False
        if not saved:
            ex["schedules"] = previous
            return False
        # 同 remove_todo：删掉日程后，正在显示的提醒要一并撤掉
        try:
            self._dismiss_schedule_reminder_for(sid)
        except Exception as ex2:
            try:
                self.app._app_runtime['log'](
                    "[待办] 撤销已删日程的提醒失败: %s: %s"
                    % (type(ex2).__name__, ex2),
                    self.app._app_runtime['logging'].WARNING)
            except Exception:
                pass
        self.app.reminder_state_changed.emit()
        return True

    def _dismiss_schedule_reminder_for(self, sid):
        """撤掉某个日程正在显示的提醒（与 _dismiss_reminder_for 同构）。"""
        if not sid:
            return
        app = self.app
        try:
            island = getattr(app, "_island", None)
            win = getattr(island, "window", None)
            cur = getattr(win, "reminder", None) if win is not None else None
            if isinstance(cur, dict) and cur.get("schedule_id") == sid:
                win.clear_reminder()
        except Exception:
            pass
        try:
            pet = getattr(app, "main_pet", None)
            if pet is not None and getattr(pet, "remind_schedule_id", None) == sid:
                pet.hide_remind_bubble()
                pet.remind_text = ""
                pet.remind_schedule_id = None
        except Exception:
            pass
        try:
            pending = getattr(app, "_remind_pending", None)
            if isinstance(pending, dict) and pending.get("schedule_id") == sid:
                app._remind_pending = None
                app._remind_firing = False
        except Exception:
            pass

    def toggle_schedule(self, sid, enabled=None):
        for it in (self.app._rem_extras().get("schedules") or []):
            if it.get("id") == sid:
                previous = dict(it)
                it["enabled"] = (not it.get("enabled", True)) if enabled is None else bool(enabled)
                try:
                    saved = self.app.save_cfg()
                except Exception:
                    saved = False
                if not saved:
                    it.clear()
                    it.update(previous)
                    return False
                self.app.reminder_state_changed.emit()
                return True
        return False
