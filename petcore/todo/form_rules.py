# -*- coding: utf-8 -*-
"""form_rules.py — 待办表单纯逻辑规则（时间解析、截止计算、摘要与行分组，零 Qt 依赖）。"""
import datetime
import math
import re
import time

from petcore.todo import events as todo_events
from petcore.todo import text as todo_text
from petcore.todo.model import group as todo_group, legacy_deadline, state as todo_state

def todo_deadline(item):
    if todo_events.is_event(item):
        return todo_events.next_deadline(item)
    return legacy_deadline(item)


def todo_stamp(value):
    """真源在 todo_text.stamp；保留本名供既有调用点使用。"""
    return todo_text.stamp(value)


def todo_day(item):
    """日历只投影真实截止时间（稍后优先），不生成未保存的重复周期。"""
    if todo_events.is_event(item):
        ranges = todo_events.calendar_ranges(item)
        return todo_text.day(ranges[0][1]) if ranges else None
    return todo_text.day(todo_deadline(item))


def absolute_due(day, clock, now=None):
    """指定日期必须精确且未过期；不能偷偷顺延一天或一年。"""
    value = datetime.datetime.strptime(day + " " + clock, "%Y-%m-%d %H:%M")
    if value.strftime("%Y-%m-%d %H:%M") != day + " " + clock:
        raise ValueError("日期或时刻格式无效")
    timestamp = value.timestamp()
    if timestamp <= (time.time() if now is None else now):
        raise ValueError("所选日期或时刻已经过去，请修改后保存；不会自动顺延。")
    return timestamp


def normalize_clock(text):
    """接受完整24小时时刻，不补缺失分钟、不纠正超范围数字。"""
    match = re.fullmatch(r"([0-9]{1,2})[:：]([0-9]{2})", text.strip())
    if match is None or int(match[1]) > 23 or int(match[2]) > 59:
        raise ValueError("请填写有效的24小时时刻，例如09:00或18:30；小时0–23，分钟00–59。")
    return "%02d:%02d" % (int(match[1]), int(match[2]))


def todo_summary(item, now=None):
    if todo_events.is_event(item):
        return "%s · %s · %s" % (todo_events.event_range_text(item),
            todo_text.repeat_label(item.get("repeat")), todo_state(item, now))
    if item.get("_record_kind") == "schedule":
        current = time.time() if now is None else now
        deadline = todo_deadline(item)
        state = ("已提醒" if item.get("done") else "未设有效时间" if not math.isfinite(deadline)
                 else "已到时间，等待提醒" if deadline <= current else "未到时间")
        if item.get("snoozed_until") and not item.get("done"):
            state = "已延后 · " + state
        if not item.get("enabled", True):
            state = "已停用 · " + state
    else:
        state = todo_state(item, now)
    repeat = todo_text.repeat_label(item.get("repeat"))
    stamp = todo_stamp(todo_deadline(item))
    if item.get("repeat") != "once" and item.get("notified_at") and not item.get("snoozed_until"):
        stamp = "下次 " + stamp
    return "%s · %s · %s" % (stamp, repeat, state)


def todo_rows(items, group="all"):
    """仅排序展示副本，不调整真实提醒队列或列表顺序。"""
    rows = [item for item in items if group == "all" or todo_group(item) == group]
    return sorted(rows, key=lambda item: (todo_deadline(item), str(item.get("id", ""))))

