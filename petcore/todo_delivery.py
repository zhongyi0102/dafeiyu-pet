"""提醒实例和送达生命周期；只处理已有计划，不持有定时器或配置文件。"""
import datetime as dt
import math
import uuid
from dataclasses import dataclass

from petcore.todo_schedule import next_instance


@dataclass(frozen=True)
class ReminderInstance:
    """待办事件中的实际一次提醒，独立于提醒规则和事件是否完成。"""
    id: str
    alarm_id: str
    cycle: str
    due: float
    notified_at: float = 0.0
    acknowledged_at: float = 0.0
    snoozed_until: float = 0.0
    delivery: str = ""
    snoozed_from: str = ""

    @classmethod
    def from_data(cls, row):
        return cls(**{name: row[name] for name in cls.__dataclass_fields__ if name in row})

    def to_data(self):
        return {name: getattr(self, name) for name in self.__dataclass_fields__}

    @property
    def deadline(self):
        return self.snoozed_until or self.due

    @property
    def awaiting_confirmation(self):
        return bool(self.notified_at and not self.acknowledged_at and not self.snoozed_until)


def is_event(item):
    # 未知新版本也不能回落到旧due调度。
    return "todo_version" in item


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
    """同事件同分钟合并；拒绝送达不消耗计划，也不提前触发。"""
    rows = pending(item)
    if not rows or deadline(rows[0]) > now:
        return None
    minute = math.floor(deadline(rows[0]) / 60)
    batch = [row for row in rows if math.floor(deadline(row) / 60) == minute]
    if any(deadline(row) > now for row in batch):
        return None
    return {"todo_id": item["id"], "revision": item["event_revision"],
            "delivery": uuid.uuid4().hex, "due": deadline(rows[0]),
            "instances": [(row["id"], deadline(row)) for row in batch]}


def valid_batch(item, batch):
    if (not is_event(item) or batch["todo_id"] != item.get("id")
            or batch["revision"] != item["event_revision"]):
        return False
    current = {row["id"]: deadline(row) for row in pending(item)}
    return all(current.get(key) == due for key, due in batch["instances"])


def advance(item, occurrence, now):
    candidate = next_instance(item, occurrence, now)
    if candidate is not None and not any(row["id"] == candidate["id"] for row in item["alarm_instances"]):
        item["alarm_instances"].append(candidate)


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
            advance(item, occurrence, now)
    next_due = next_deadline(item)
    item.update(notified_at=now, completed_at=0.0,
                due=next_due if math.isfinite(next_due) else 0.0)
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
    item["completed_at"] = now  # 兼容统计；事件完成由complete显式执行。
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
            advance(item, row, now)
    next_due = next_deadline(item)
    item.update(completed_at=now, due=next_due if math.isfinite(next_due) else 0.0)
    return True
