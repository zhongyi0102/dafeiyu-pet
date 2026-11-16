"""待办身份与只读状态投影；支持原字典与全局不可变快照。

任务内容/完成、事件区间、提醒规则、实际提醒各有独立对象；保存和送达仍
由原 PetApp 接口调用。展示端共用此处的状态解释，不各自判断确认标记。
"""
import math
import time
from dataclasses import dataclass

from petcore.todo_delivery import ReminderInstance
from petcore.todo_schedule import EventInterval, RepeatRule, AlarmRule


@dataclass(frozen=True)
class TaskDefinition:
    id: str
    text: str
    enabled: bool
    done: bool
    notify: str

    @classmethod
    def from_data(cls, item):
        return cls(item.get("id", ""), item.get("text", ""),
                   item.get("enabled", True), item.get("done", False),
                   item.get("notify", "sound"))


@dataclass(frozen=True)
class EventTask:
    task: TaskDefinition
    interval: EventInterval
    repeat: RepeatRule
    alarms: tuple
    instances: tuple
    completed_cycles: frozenset
    revision: str

    @classmethod
    def from_data(cls, item):
        return cls(TaskDefinition.from_data(item), EventInterval.from_data(item["event"]),
                   RepeatRule(item.get("repeat", "once")),
                   tuple(AlarmRule.from_data(rule, rule["id"]) for rule in item["alarms"]),
                   tuple(ReminderInstance.from_data(row) for row in item["alarm_instances"]),
                   frozenset(item.get("completed_cycles") or ()), item["event_revision"])


def group(item):
    if not item.get("enabled", True):
        return "paused"
    if item.get("done"):
        if item.get("_record_kind") == "schedule":
            return "history"
        if item.get("notified_at") and not item.get("completed_at"):
            return "pending"
        return "history"
    return "pending"


def legacy_deadline(item):
    try:
        value = float(item.get("snoozed_until") or item.get("due") or 0)
        return value if math.isfinite(value) and value > 0 else float("inf")
    except (TypeError, ValueError, OverflowError):
        return float("inf")


def reminder_entries(item):
    """展示中的实际提醒和标记；待确认不冒充下一次，旧重复仍读原due。"""
    if "todo_version" in item:
        from petcore.todo_events import VERSION
        if item.get("todo_version") != VERSION or item.get("event_error") or not item.get("alarm_instances"):
            raise ValueError("无效事件版本")
        task = EventTask.from_data(item)
        entries = [(row.deadline, "已延后" if row.snoozed_until else
                    "待确认" if row.notified_at else "") for row in task.instances
                   if row.cycle not in task.completed_cycles and not row.acknowledged_at
                   and not task.task.done]
    else:
        due = legacy_deadline(item)
        notified = item.get("notified_at", 0)
        unconfirmed = (notified > item.get("completed_at", 0)
                       and (item.get("repeat", "once") == "once" or notified >= due))
        entries = [(due, "已延后" if item.get("snoozed_until") else
                    "待确认" if unconfirmed else "")]
    return sorted(entries, key=lambda entry: (entry[1] == "待确认", entry[0]))


def state(item, now=None):
    current = time.time() if now is None else float(now)
    if "todo_version" in item:
        if item.get("event_error"):
            return item["event_error"]
        if item.get("done"):
            return "事件已完成"
        from petcore.todo_delivery import pending, deadline
        rows = pending(item)
        unack = sum(ReminderInstance.from_data(row).awaiting_confirmation
                    and row["cycle"] not in item["completed_cycles"]
                    for row in item["alarm_instances"])
        text = ("%d次提醒待确认" % unack if unack else
                "已到提醒时间" if rows and deadline(rows[0]) <= current else
                "还有%d次提醒" % len(rows) if rows else "提醒已处理 · 事件未完成")
        return text if item.get("enabled", True) else "已停用 · " + text
    due = legacy_deadline(item)
    reached = math.isfinite(due) and due <= current
    if item.get("done"):
        text = ("已完成" if item.get("completed_at") else "已提醒 · 未确认完成"
                if item.get("notified_at") else "旧记录：已提醒/完成")
    elif item.get("snoozed_until"):
        text = "延后已到时间，等待提醒" if reached else "已延后，未到时间"
    elif item.get("repeat", "once") == "once" and item.get("notified_at", 0) > item.get("completed_at", 0):
        text = "已提醒 · 未确认完成"
    elif reached:
        text = "已到时间，等待提醒"
    elif item.get("notified_at", 0) > item.get("completed_at", 0):
        text = "本次已提醒 · 未确认完成"
    else:
        text = "未到时间" if math.isfinite(due) else "未设有效时间"
    return text if item.get("enabled", True) else "已停用 · " + text
