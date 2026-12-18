"""事件区间、重复规则和提醒计划；只计算时间，不修改送达状态。

兼容现有 version=2 字典存储。领域对象用于校验和计算，序列化字段保持
start/end、kind/offset_min/at 和 once/daily/workday。
"""
import datetime as dt
import hashlib
import math
from dataclasses import dataclass


def timestamp(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("时间必须是有效时间戳")
    value = float(value)
    if not math.isfinite(value) or value <= 0:
        raise ValueError("时间必须是有效时间戳")
    dt.datetime.fromtimestamp(value)
    return value


@dataclass(frozen=True)
class EventInterval:
    start: float
    end: float

    @classmethod
    def from_data(cls, data):
        start, end = timestamp(data["start"]), timestamp(data["end"])
        if end <= start:
            raise ValueError("事件结束必须晚于开始")
        return cls(start, end)

    def to_data(self):
        return {"start": self.start, "end": self.end}

    def on_cycle(self, cycle):
        start = dt.datetime.fromtimestamp(self.start)
        end = dt.datetime.fromtimestamp(self.end)
        day = dt.date.fromisoformat(cycle)
        delta = dt.timedelta(days=(day - start.date()).days)
        # 按各自日期的本地时间计算，不用固定86400秒跨越夏令时。
        return (start + delta).timestamp(), (end + delta).timestamp()


@dataclass(frozen=True)
class RepeatRule:
    kind: str

    def __post_init__(self):
        if self.kind not in ("once", "daily", "workday"):
            raise ValueError("重复规则无效")

    def validate_start(self, interval):
        day = dt.datetime.fromtimestamp(interval.start).date()
        if self.kind == "workday" and day.weekday() >= 5:
            raise ValueError("工作日重复的开始日期必须是工作日，不会自动改日期")


@dataclass(frozen=True)
class AlarmRule:
    id: str
    kind: str
    at: float = 0.0
    offset_min: int = 0

    @classmethod
    def from_data(cls, raw, identity):
        if not isinstance(identity, str) or not 1 <= len(identity) <= 24:
            raise ValueError("提醒标识无效或重复")
        kind = raw.get("kind")
        if kind == "absolute":
            return cls(identity, kind, at=timestamp(raw.get("at")))
        if kind in ("start", "end"):
            offset = raw.get("offset_min", 0)
            if isinstance(offset, bool) or not isinstance(offset, int):
                raise ValueError("提前/延后分钟数必须为整数")
            return cls(identity, kind, offset_min=offset)
        raise ValueError("提醒应关联事件开始、结束或指定日期时刻")

    def to_data(self):
        result = {"id": self.id, "kind": self.kind}
        result.update({"at": self.at} if self.kind == "absolute" else
                      {"offset_min": self.offset_min})
        return result

    def instantiate(self, interval, cycle):
        start, end = interval.on_cycle(cycle)
        due = self.at if self.kind == "absolute" else (
            (start if self.kind == "start" else end) + self.offset_min * 60)
        timestamp(due)
        digest = hashlib.sha256((self.id + "/" + cycle).encode()).hexdigest()[:24]
        return {"id": digest, "alarm_id": self.id, "cycle": cycle, "due": due,
                "notified_at": 0.0, "acknowledged_at": 0.0,
                "snoozed_until": 0.0, "delivery": "", "snoozed_from": ""}


def cycle_event(event, cycle):
    return EventInterval.from_data(event).on_cycle(cycle)


def instance(event, alarm, cycle):
    return AlarmRule.from_data(alarm, alarm["id"]).instantiate(
        EventInterval.from_data(event), cycle)


def next_instance(item, occurrence, now):
    """返回下一周期候选；写入与去重由送达模块负责。"""
    rule = next(rule for rule in item["alarms"] if rule["id"] == occurrence["alarm_id"])
    if item.get("repeat", "once") == "once" or rule["kind"] == "absolute":
        return None
    cycle = dt.date.fromisoformat(occurrence["cycle"])
    # 保持原长休眠搜索范围，避免逐日遍历多年历史。
    cycle = max(cycle + dt.timedelta(days=1),
                cycle + dt.timedelta(days=max(1, int((now - occurrence["due"]) // 86400) - 2)))
    while True:
        if item["repeat"] != "workday" or cycle.weekday() < 5:
            candidate = instance(item["event"], rule, cycle.isoformat())
            if candidate["due"] > now and candidate["cycle"] not in item["completed_cycles"]:
                return candidate
        cycle += dt.timedelta(days=1)
