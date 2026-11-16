# -*- coding: utf-8 -*-
"""提醒的只读状态与原因解释，不决策、不保存、不查询系统。

沿用PetApp原状态读取逻辑；从原配置、关心引擎和最近忙碌快照投影，
设置与灵动岛仍经PetApp兼容入口读取，实际准入/送达由控制器负责。
"""
import datetime
import time

from petcore import todo_events as TE
from petcore.consts import REMINDERS, REMIND_SNOOZE_MIN, calc_daily_max


class ReminderStatusReader:
    def __init__(self, app):
        self.app = app

    def reminder_status(self):
        """设置和岛共用只读快照，不清零、不保存、不改变调度。"""
        now = time.time()
        pause_reason = self.app._reminder_pause_reason()
        today = datetime.date.fromtimestamp(now).isoformat()
        extras = self.app.cfg.get("remind_extras") or {}
        counts = extras.get("done_today") or {}
        dnd = extras.get("dnd") or {}
        care = getattr(self.app, "_care", None)
        used = care.used if care is not None and care.day == today else {}
        health = {}
        for kind in REMINDERS:
            mins = self.app._rem_minutes(kind)
            health[kind] = {
                "on": self.app._rem_on(kind), "minutes": mins,
                "shown": int(used.get(kind) or 0),
                "confirmed": int(counts.get(kind) or 0) if counts.get("date") == today else 0,
                "snoozed_until": float(care.snoozed_until.get(kind) or 0) if care is not None else 0.0,
                # 与 _care_candidates 的动态上限保持同一口径。
                "cap": calc_daily_max(kind, mins, dnd, bool(dnd.get("enabled", True))),
            }
            health[kind]["reason"] = self.app._health_reminder_reason(kind, health[kind], now, extras, pause_reason)
        return {"health": health, "enabled": self.app.is_enabled("reminders"),
                "todo_on": self.app.is_enabled("remind_todo"),
                "now": now,
                "pause_reason": pause_reason,
                "dnd": self.app.is_enabled("remind_dnd") and bool(dnd.get("enabled", True))}

    def _health_reminder_reason(self, kind, value, now, extras, pause_reason=""):
        """只解释现有规则，不调用决策/跨天写入，也不为界面扫描系统。"""
        if not self.app.is_enabled("reminders"):
            return "提醒总开关关闭"
        if not value["on"]:
            return "本类提醒关闭"
        dnd = extras.get("dnd") or {}
        if (self.app.is_enabled("remind_dnd") and dnd.get("enabled", True)
                and self.app._in_time_window(datetime.datetime.fromtimestamp(now),
                                         dnd.get("start") or "22:00", dnd.get("end") or "08:00")):
            return "免打扰时段中"
        if pause_reason:
            return pause_reason
        care = getattr(self.app, "_care", None)
        if care is not None:
            if care.global_muted_left(now) > 0:
                return "全局静默中"
            if care.global_left(now) > 0:
                return "等待当前提醒间隔结束"
            if care.startup_grace_left(now) > 0:
                return "启动保护中"
            if care.is_kind_muted_today(kind, now):
                return "本类今日已静默"
            if care.day == datetime.date.fromtimestamp(now).isoformat() and care.is_streak_blocked(kind):
                return "本类今日暂停提醒"
        if value["cap"] > 0 and value["shown"] >= value["cap"]:
            return "今日已达提醒上限"
        if value["snoozed_until"] > now:
            return "本次延后尚未到时"
        if care is not None:
            if care.cooldown_left(kind, now, max(60, value["minutes"] * 60)) > 0:
                return "提醒间隔尚未到时"
            if care.day == datetime.date.fromtimestamp(now).isoformat() and care.defer_left(kind, now) > 0:
                return "等待原队列重试"
        return ""  # 到时还需系统静默、原队列等二次检查，不承诺准确触发时间。

    def reminder_snooze_minutes(self):
        """按钮文案和实际延后共用原配置校验，不维护第二份默认值。"""
        try:
            return max(1, min(120, int((self.app.cfg.get("remind_extras") or {}).get("snooze_min")
                                     or REMIND_SNOOZE_MIN)))
        except (TypeError, ValueError, OverflowError):
            return REMIND_SNOOZE_MIN

    def reminder_snoozed_until(self, kind, todo_id=None, schedule_id=None, *, todo_delivery=None):
        """只读实际保存的延后时间，供操作成功后的显示使用。"""
        if kind in REMINDERS:
            care = getattr(self.app, "_care", None)
            return float(care.snoozed_until.get(kind) or 0) if care is not None else 0.0
        entries = (self.app.cfg.get("remind_extras") or {}).get(
            "todos" if kind == "todo" else "schedules") or []
        entry_id = todo_id if kind == "todo" else schedule_id
        item = next((item for item in entries if item.get("id") == entry_id), {})
        if TE.is_event(item):
            return TE.snoozed_until(item, todo_delivery)
        return float(item.get("snoozed_until") or 0)

    def _reminder_pause_reason(self):
        """读最近系统检查与即时本地交互；过期结果不冒充当前状态。"""
        if self.app._capture_hidden:
            return "截图期间暂停显示"
        snapshot = getattr(self.app, "_reminder_busy_snapshot", None)
        if snapshot is not None and 0 <= time.monotonic() - snapshot[0] <= 2.5:
            if snapshot[1] and snapshot[2] in ("锁屏", "空闲/离开", "全屏/演示模式"):
                return snapshot[2]
        dnd = (self.app.cfg.get("remind_extras") or {}).get("dnd") or {}
        if (self.app.is_enabled("remind_dnd") and dnd.get("enabled", True)
                and self.app._in_time_window(datetime.datetime.fromtimestamp(time.time()),
                                         dnd.get("start") or "22:00", dnd.get("end") or "08:00")):
            return "免打扰时段中"
        blocked, reason = self.app._reminder_interaction_busy()
        return reason if blocked else ""
