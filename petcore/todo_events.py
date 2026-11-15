"""事件区间和独立提醒实例；纯数据，不提供第二套定时器或界面。

设计参考 PyCalendar/icalendar 的 DTSTART/DTEND、相对/绝对 VALARM 与
独立确认语义（BSD-2-Clause）；自写实现，不复制代码或引入依赖。
旧单 due 待办不自动升级，不从正文推断事件时间。
"""
import copy
import datetime as dt
import hashlib
import math
import uuid


VERSION = 2


def is_event(item):
    # 未知新版本也不能回落到旧due调度。
    return "todo_version" in item


def timestamp(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("时间必须是有效时间戳")
    value = float(value)
    if not math.isfinite(value) or value <= 0:
        raise ValueError("时间必须是有效时间戳")
    dt.datetime.fromtimestamp(value)
    return value


def _stamp(value):
    return timestamp(value) if value else 0.0


def _cycle_event(event, cycle):
    start = dt.datetime.fromtimestamp(event["start"])
    end = dt.datetime.fromtimestamp(event["end"])
    day = dt.date.fromisoformat(cycle)
    delta = dt.timedelta(days=(day - start.date()).days)
    # 按各自日期的本地时间计算，不用固定86400秒跨越夏令时。
    return (start + delta).timestamp(), (end + delta).timestamp()


def _instance(event, alarm, cycle):
    start, end = _cycle_event(event, cycle)
    due = alarm["at"] if alarm["kind"] == "absolute" else (
        (start if alarm["kind"] == "start" else end) + alarm["offset_min"] * 60)
    timestamp(due)
    digest = hashlib.sha256((alarm["id"] + "/" + cycle).encode()).hexdigest()[:24]
    return {"id": digest, "alarm_id": alarm["id"], "cycle": cycle, "due": due,
            "notified_at": 0.0, "acknowledged_at": 0.0,
            "snoozed_until": 0.0, "delivery": "", "snoozed_from": ""}


def build(event, alarms, repeat="once", *, now=None):
    """显式新建/重排；完整校验后才返回，不能静默删掉非法计划。"""
    now = dt.datetime.now().timestamp() if now is None else now
    if repeat not in ("once", "daily", "workday"):
        raise ValueError("重复规则无效")
    event = {"start": timestamp(event["start"]), "end": timestamp(event["end"])}
    if event["end"] <= event["start"]:
        raise ValueError("事件结束必须晚于开始")
    first_day = dt.datetime.fromtimestamp(event["start"]).date()
    if repeat == "workday" and first_day.weekday() >= 5:
        raise ValueError("工作日重复的开始日期必须是工作日，不会自动改日期")
    if not isinstance(alarms, list) or not alarms:
        raise ValueError("至少设置一次提醒")
    rules, instances, ids = [], [], set()
    for raw in alarms:
        alarm_id = raw.get("id") or uuid.uuid4().hex[:24]
        if not isinstance(alarm_id, str) or not 1 <= len(alarm_id) <= 24 or alarm_id in ids:
            raise ValueError("提醒标识无效或重复")
        ids.add(alarm_id)
        kind = raw.get("kind")
        alarm = {"id": alarm_id, "kind": kind}
        if kind == "absolute":
            alarm["at"] = timestamp(raw.get("at"))
        elif kind in ("start", "end"):
            offset = raw.get("offset_min", 0)
            if isinstance(offset, bool) or not isinstance(offset, int):
                raise ValueError("提前/延后分钟数必须为整数")
            alarm["offset_min"] = offset
        else:
            raise ValueError("提醒应关联事件开始、结束或指定日期时刻")
        occurrence = _instance(event, alarm, first_day.isoformat())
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


def pending(item):
    if not is_event(item) or not item.get("enabled", True) or item.get("done"):
        return []
    completed = set(item.get("completed_cycles") or [])
    return sorted((occurrence for occurrence in item["alarm_instances"]
                   if occurrence["cycle"] not in completed
                   and not occurrence["acknowledged_at"]
                   and (not occurrence["notified_at"] or occurrence["snoozed_until"])),
                  key=lambda occurrence: (deadline(occurrence), occurrence["id"]))


def deadline(occurrence):
    return occurrence["snoozed_until"] or occurrence["due"]


def next_deadline(item):
    rows = pending(item)
    return deadline(rows[0]) if rows else float("inf")


def prepare(item, now):
    """同一事件同一分钟合并。只读取；拒绝送达不消耗任何计划。"""
    rows = pending(item)
    if not rows or deadline(rows[0]) > now:
        return None
    minute = math.floor(deadline(rows[0]) / 60)
    batch = [row for row in rows if math.floor(deadline(row) / 60) == minute]
    if any(deadline(row) > now for row in batch):
        return None  # 不提前触发，等同一分钟的所有计划均到期后合并。
    return {"todo_id": item["id"], "revision": item["event_revision"],
            "delivery": uuid.uuid4().hex, "due": deadline(rows[0]),
            "instances": [(row["id"], deadline(row)) for row in batch]}


def valid_batch(item, batch):
    if (not is_event(item) or batch["todo_id"] != item.get("id")
            or batch["revision"] != item["event_revision"]):
        return False
    current = {row["id"]: deadline(row) for row in pending(item)}
    return all(current.get(key) == due for key, due in batch["instances"])


def _advance(item, occurrence, now):
    rule = next(rule for rule in item["alarms"] if rule["id"] == occurrence["alarm_id"])
    if item.get("repeat", "once") == "once" or rule["kind"] == "absolute":
        return
    cycle = dt.date.fromisoformat(occurrence["cycle"])
    # 从现在附近开始查找，避免多年休眠逐日循环；仍按事件日期判断工作日。
    cycle = max(cycle + dt.timedelta(days=1),
                cycle + dt.timedelta(days=max(1, int((now - occurrence["due"]) // 86400) - 2)))
    while True:
        if item["repeat"] != "workday" or cycle.weekday() < 5:
            candidate = _instance(item["event"], rule, cycle.isoformat())
            if candidate["due"] > now and candidate["cycle"] not in item["completed_cycles"]:
                if not any(row["id"] == candidate["id"] for row in item["alarm_instances"]):
                    item["alarm_instances"].append(candidate)
                return
        cycle += dt.timedelta(days=1)


def mark_shown(item, batch, now):
    if not valid_batch(item, batch):
        return False
    ids = {key for key, _due in batch["instances"]}
    for occurrence in list(item["alarm_instances"]):
        if occurrence["id"] not in ids:
            continue
        first_delivery = not occurrence["notified_at"]
        occurrence.update(notified_at=now, acknowledged_at=0.0, snoozed_until=0.0,
                          delivery=batch["delivery"], snoozed_from="")
        if first_delivery:
            _advance(item, occurrence, now)
    next_due = next_deadline(item)
    item.update(notified_at=now, completed_at=0.0,
                due=next_due if math.isfinite(next_due) else 0.0)
    # 未确认的实例不能被下一次周期覆盖；已确认记录只保留最近的一批。
    acknowledged = [row for row in item["alarm_instances"] if row["acknowledged_at"]]
    keep = {row["id"] for row in sorted(acknowledged,
             key=lambda row: row["acknowledged_at"], reverse=True)[:len(item["alarms"]) * 2]}
    item["alarm_instances"] = [row for row in item["alarm_instances"]
                                if not row["acknowledged_at"] or row["id"] in keep]
    return True


def delivered(item, token):
    if not is_event(item) or not token or item.get("done") or not item.get("enabled", True):
        return []
    return [row for row in item["alarm_instances"] if row["delivery"] == token
            and row["notified_at"] and not row["acknowledged_at"]
            and not row["snoozed_until"] and row["cycle"] not in item["completed_cycles"]]


def acknowledge(item, token, now):
    rows = delivered(item, token)
    if not rows:
        return False
    for row in rows:
        row["acknowledged_at"] = now
    item["completed_at"] = now  # 兼容只读统计；不代表事件已完成。
    return True


def snooze(item, token, until):
    rows = delivered(item, token)
    if not rows:
        return False
    for row in rows:
        row.update(snoozed_until=until, delivery="", snoozed_from=token)
    next_due = next_deadline(item)
    item["due"] = next_due if math.isfinite(next_due) else 0.0
    return True


def snoozed_until(item, token):
    return max((row["snoozed_until"] for row in item.get("alarm_instances") or []
                if row["snoozed_from"] == token), default=0.0)


def complete(item, cycle, now):
    """一次性完成整件事件；重复事件必须显式指定本次日期。"""
    if not is_event(item) or item.get("done") or item.get("event_error"):
        return False
    if item.get("repeat", "once") == "once":
        item.update(done=True, completed_at=now)
        return True
    dt.date.fromisoformat(cycle)
    if cycle in item["completed_cycles"]:
        return False
    rows = [row for row in item["alarm_instances"] if row["cycle"] == cycle]
    if not rows:
        return False
    item["completed_cycles"].append(cycle)
    for row in rows:
        if not row["notified_at"]:
            _advance(item, row, now)
    next_due = next_deadline(item)
    item.update(completed_at=now, due=next_due if math.isfinite(next_due) else 0.0)
    return True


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
    completed = (item.get("completed_cycles") or []) if not item.get("event_error") else []
    for index, row in enumerate(fields["alarm_instances"]):
        previous = old.get(row["id"])
        if previous and previous["due"] == row["due"] and previous["notified_at"]:
            fields["alarm_instances"][index] = copy.deepcopy(previous)
        elif row["due"] <= now:
            rule = next(rule for rule in fields["alarms"] if rule["id"] == row["alarm_id"])
            old_rule = next((rule for rule in item.get("alarms") or []
                             if isinstance(rule, dict) and rule.get("id") == row["alarm_id"]), None)
            # 已运行的重复规则以保存过的下一实例为准，不从第一天重新安排。
            if (not item.get("event_error") and repeat != "once"
                    and repeat == item.get("repeat") and fields["event"] == item["event"]
                    and rule == old_rule and rule["kind"] != "absolute"):
                active = [previous for previous in old.values()
                          if previous["alarm_id"] == row["alarm_id"]
                          and not previous["acknowledged_at"] and previous["cycle"] not in completed]
                if active:
                    fields["alarm_instances"][index] = copy.deepcopy(min(active, key=deadline))
                    continue
            raise ValueError("新提醒的时间已经过去，请修改；不会自动顺延")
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
        if row["notified_at"]:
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
