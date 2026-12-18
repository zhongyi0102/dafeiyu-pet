"""进程内只读运行状态。

业务模块仍负责保存和修改数据；这里仅发布不可变快照，让设置、灵动岛等
消费者按领域订阅，避免一个通用信号触发所有页面重算。
"""
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from PySide6.QtCore import QObject, Signal


DOMAINS = ("reminder", "todo", "weather", "bluetooth", "pet")


def freeze(value):
    """递归转成只读值；发布后调用方再修改原对象不会污染快照。"""
    if isinstance(value, Mapping):
        return MappingProxyType({key: freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(freeze(item) for item in value)
    if isinstance(value, (set, frozenset)):
        return frozenset(freeze(item) for item in value)
    return value


@dataclass(frozen=True)
class StateSnapshot:
    domain: str
    revision: int
    data: object


class AppState(QObject):
    """五个领域各自通知；相同内容不增加版本，也不重复发信号。"""
    changed = Signal(object)
    reminder_changed = Signal(object)
    todo_changed = Signal(object)
    weather_changed = Signal(object)
    bluetooth_changed = Signal(object)
    pet_changed = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        empty = MappingProxyType({})
        self._snapshots = {
            domain: StateSnapshot(domain, 0, empty) for domain in DOMAINS
        }

    def snapshot(self, domain):
        if domain not in self._snapshots:
            raise KeyError("未知状态领域：%s" % domain)
        return self._snapshots[domain]

    def data(self, domain):
        return self.snapshot(domain).data

    def publish(self, domain, data):
        current = self.snapshot(domain)
        value = freeze(data)
        if current.data == value:
            return current
        snapshot = StateSnapshot(domain, current.revision + 1, value)
        self._snapshots[domain] = snapshot
        getattr(self, domain + "_changed").emit(snapshot)
        self.changed.emit(snapshot)
        return snapshot
