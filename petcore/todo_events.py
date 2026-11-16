"""事件待办的兼容入口、数据加载和计划重排。

时间模型与重复计算在 todo_schedule；提醒送达与确认在 todo_delivery；
任务身份和展示投影在 todo_model。这里保持原函数入口和 version=2 格式。

设计参考 PyCalendar/icalendar 的 DTSTART/DTEND、相对/绝对 VALARM 与
独立确认语义（BSD-2-Clause）；自写实现，不复制代码或引入依赖。
旧单 due 待办不自动升级，不从正文推断事件时间。
"""
import copy
import datetime as dt
import math
import uuid

from petcore.todo_schedule import (EventInterval, RepeatRule, AlarmRule, timestamp,
                                   cycle_event as _cycle_event, instance as _instance)
from petcore.todo_delivery import (is_event, pending, deadline, next_deadline,
                                   prepare, valid_batch, advance as _advance,
                                   mark_shown, delivered, acknowledge, snooze,
                                   snoozed_until, complete, ReminderInstance)


VERSION = 2


def _stamp(value):
    return timestamp(value) if value else 0.0


def build(event, alarms, repeat="once", *, now=None):
    """显式新建/重排；完整校验后才返回，不能静默删掉非法计划。"""
    now = dt.datetime.now().timestamp() if now is None else now
    repetition = RepeatRule(repeat)
    interval = EventInterval.from_data(event)
    repetition.validate_start(interval)
    event = interval.to_data()
    first_day = dt.datetime.fromtimestamp(event["start"]).date()
    if not isinstance(alarms, list) or not alarms:
        raise ValueError("至少设置一次提醒")
    rules, instances, ids = [], [], set()
    for raw in alarms:
        alarm_id = raw.get("id") or uuid.uuid4().hex[:24]
        if not isinstance(alarm_id, str) or not 1 <= len(alarm_id) <= 24 or alarm_id in ids:
            raise ValueError("提醒标识无效或重复")
        ids.add(alarm_id)
        rule = AlarmRule.from_data(raw, alarm_id)
        alarm = rule.to_data()
        occurrence = rule.instantiate(interval, first_day.isoformat())
        if occurrence["due"] <= now:
            raise ValueError("新提醒的时间已经过去，请修改；不会自动顺延")
        rules.append(alarm)
        instances.append(occurrence)
    return {"todo_version": VERSION, "event": event, "alarms": rules,
            "alarm_instances": instances, "completed_cycles": [],
            "event_revision": uuid.uuid4().hex}


def load_fields(raw):
    """加载已经保存的计划（允许过去时间）；坏计划停用，绝不降级误播due。"""
    if not is_event(raw):
        return {}
    try:
        if raw.get("todo_version") != VERSION:
            raise ValueError("不支持的事件数据版本")
        fields = build(raw["event"], raw["alarms"], raw.get("repeat", "once"), now=0)
        rules = {rule["id"]: rule for rule in fields["alarms"]}
        seen, occurrences = set(), []
        for saved in raw["alarm_instances"]:
            cycle = saved["cycle"]
            cycle_day = dt.date.fromisoformat(cycle)
            first_day = dt.datetime.fromtimestamp(fields["event"]["start"]).date()
            if (cycle_day < first_day or raw.get("repeat", "once") == "once" and cycle_day != first_day
                    or raw.get("repeat") == "workday" and cycle_day.weekday() >= 5):
                raise ValueError("提醒实例日期不符")
            if rules[saved["alarm_id"]]["kind"] == "absolute" and cycle_day != first_day:
                raise ValueError("独立日期提醒不能按周期复制")
            expected = _instance(fields["event"], rules[saved["alarm_id"]], cycle)
            if saved["id"] != expected["id"] or expected["id"] in seen:
                raise ValueError("提醒实例标识无效")
            if timestamp(saved["due"]) != expected["due"]:
                raise ValueError("提醒实例时间不符")
            for key in ("notified_at", "acknowledged_at", "snoozed_until"):
                expected[key] = _stamp(saved.get(key))
            for key in ("delivery", "snoozed_from"):
                value = saved.get(key) or ""
                if not isinstance(value, str) or len(value) > 32:
                    raise ValueError("提醒送达标识无效")
                expected[key] = value
            if expected["delivery"] and not expected["notified_at"]:
                raise ValueError("提醒尚未送达")
            if expected["acknowledged_at"] and not expected["notified_at"]:
                raise ValueError("提醒尚未送达")
            if (expected["snoozed_until"] or expected["snoozed_from"]) and not expected["notified_at"]:
                raise ValueError("未送达提醒不能延后")
            seen.add(expected["id"])
            occurrences.append(expected)
        if set(rules) != {row["alarm_id"] for row in occurrences}:
            raise ValueError("提醒实例缺失")
        completed = list(dict.fromkeys(raw.get("completed_cycles") or []))
        for cycle in completed:
            cycle_day = dt.date.fromisoformat(cycle)
            if cycle_day < first_day or raw.get("repeat") == "workday" and cycle_day.weekday() >= 5:
                raise ValueError("完成事件日期无效")
        revision = raw.get("event_revision")
        if not isinstance(revision, str) or not revision or len(revision) > 32:
            raise ValueError("事件版本无效")
        fields.update(alarm_instances=occurrences, completed_cycles=completed,
                      event_revision=revision)
        if isinstance(raw.get("legacy_todo"), dict):
            fields["legacy_todo"] = copy.deepcopy(raw["legacy_todo"])
        return fields
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError, OSError):
        fields = {key: copy.deepcopy(raw.get(key)) for key in (
            "todo_version", "event", "alarms", "alarm_instances", "completed_cycles", "event_revision")}
        if isinstance(raw.get("legacy_todo"), dict):
            fields["legacy_todo"] = copy.deepcopy(raw["legacy_todo"])
        fields.update(enabled=False,
                      event_error="事件或提醒数据无效，已停用；请检查后重新保存")
        return fields


def reminder_text(item, batch):
    """核心时间/内容完全由程序拼接，不能让模型改写。"""
    ids = {key for key, _due in batch["instances"]}
    rows = [row for row in item["alarm_instances"] if row["id"] in ids]
    cycles = list(dict.fromkeys(row["cycle"] for row in rows))
    ranges = []
    for cycle in cycles:
        start, end = _cycle_event(item["event"], cycle)
        ranges.append(dt.datetime.fromtimestamp(start).strftime("%Y-%m-%d %H:%M")
                      + " → " + dt.datetime.fromtimestamp(end).strftime("%Y-%m-%d %H:%M"))
    return (item["text"] + "\n事件：" + "；".join(ranges)
            + "\n本次提醒：" + dt.datetime.fromtimestamp(batch["due"]).strftime("%Y-%m-%d %H:%M"))


def reschedule(item, event, alarms, repeat, now):
    """重排未处理计划；不重新发送时间没变的已处理实例。"""
    fields = build(event, alarms, repeat, now=0)
    if (not item.get("event_error") and fields["event"] == item["event"]
            and fields["alarms"] == item["alarms"] and repeat == item.get("repeat", "once")):
        return {key: copy.deepcopy(item[key]) for key in fields}
    old = {} if item.get("event_error") else {
        row["id"]: row for row in item.get("alarm_instances") or []}
    preserved, preserved_ids = [], set()
    same_schedule = (not item.get("event_error") and fields["event"] == item["event"]
                     and repeat == item.get("repeat", "once"))
    for index, row in enumerate(fields["alarm_instances"]):
        rule = next(rule for rule in fields["alarms"] if rule["id"] == row["alarm_id"])
        old_rule = next((rule for rule in item.get("alarms") or []
                         if isinstance(rule, dict) and rule.get("id") == row["alarm_id"]), None)
        if same_schedule and rule == old_rule:
            # 编辑另一规则不能从第一实例重建本规则，再按现在推进周期。
            # 逾期但尚未显示的下一实例仍由原队列处理，确认/延后亦原样保留。
            saved = [value for value in old.values() if value["alarm_id"] == row["alarm_id"]]
            if saved:
                fields["alarm_instances"][index] = copy.deepcopy(saved[0])
                preserved.extend(copy.deepcopy(saved[1:]))
                preserved_ids.update(value["id"] for value in saved)
                continue
        previous = old.get(row["id"])
        if previous and previous["due"] == row["due"] and previous["notified_at"]:
            fields["alarm_instances"][index] = copy.deepcopy(previous)
        elif row["due"] <= now:
            raise ValueError("新提醒的时间已经过去，请修改；不会自动顺延")
    fields["alarm_instances"].extend(preserved)
    # 保留同一规则、同一事件日期的已处理历史，不能让原确认指向新实例。
    rules = {rule["id"]: rule for rule in fields["alarms"]}
    ids = {row["id"] for row in fields["alarm_instances"]}
    for previous in old.values():
        if previous["notified_at"] and previous["id"] not in ids and previous["alarm_id"] in rules:
            try:
                expected = _instance(fields["event"], rules[previous["alarm_id"]], previous["cycle"])
                if (expected["due"] == previous["due"]
                        and previous["cycle"] >= dt.datetime.fromtimestamp(fields["event"]["start"]).date().isoformat()
                        and (repeat != "once" or previous["cycle"] == dt.datetime.fromtimestamp(fields["event"]["start"]).date().isoformat())
                        and (repeat != "workday" or dt.date.fromisoformat(previous["cycle"]).weekday() < 5)
                        and (rules[previous["alarm_id"]]["kind"] != "absolute"
                             or previous["cycle"] == dt.datetime.fromtimestamp(fields["event"]["start"]).date().isoformat())):
                    fields["alarm_instances"].append(copy.deepcopy(previous))
            except (ValueError, OverflowError, OSError):
                pass
    # 事件区间和重复规则没变时，完成本次仍有效，不能重新开启已完成周期。
    if fields["event"] == item["event"] and repeat == item.get("repeat", "once"):
        fields["completed_cycles"] = list(item.get("completed_cycles") or [])
    result = dict(item, **fields, repeat=repeat)
    # 已展示的相对规则仍应有下一周期；不复制独立日期提醒。
    for row in list(result["alarm_instances"]):
        if row["notified_at"] and row["id"] not in preserved_ids:
            _advance(result, row, now)
    fields["alarm_instances"] = result["alarm_instances"]
    return fields


def calendar_ranges(item):
    """只投影保存过的事件实例；不猜正文、不无限展开重复规则。"""
    if not is_event(item) or not item.get("event") or item.get("event_error"):
        return []
    completed = set(item.get("completed_cycles") or [])
    if item.get("done"):
        cycles = [dt.datetime.fromtimestamp(item["event"]["start"]).date().isoformat()]
    else:
        cycles = sorted({row["cycle"] for row in item["alarm_instances"]
                         if row["cycle"] not in completed
                         and not row["acknowledged_at"]})
        if not cycles and item.get("repeat", "once") == "once":
            cycles = [dt.datetime.fromtimestamp(item["event"]["start"]).date().isoformat()]
    return [(cycle, *_cycle_event(item["event"], cycle)) for cycle in cycles]


def cycle_on_day(item, day):
    selected = dt.date.fromisoformat(day)
    for cycle, start, end in calendar_ranges(item):
        if dt.datetime.fromtimestamp(start).date() <= selected <= dt.datetime.fromtimestamp(end - .001).date():
            return cycle
    return None


def event_range_text(item):
    ranges = calendar_ranges(item)
    if not ranges:
        return "事件时间未设置" if not item.get("event_error") else item["event_error"]
    _cycle, start, end = ranges[0]
    return (dt.datetime.fromtimestamp(start).strftime("%Y-%m-%d %H:%M") + " → "
            + dt.datetime.fromtimestamp(end).strftime("%Y-%m-%d %H:%M"))
