# -*- coding: utf-8 -*-
"""bus.py — 线程安全内存发布/订阅事件总线（纯 Python，零 Qt）。

特性：
  - 订阅器按优先级降序执行，支持精确事件名与 `"*"` 通配订阅；
  - 单订阅器异常完全隔离，不中断其他订阅器也不崩总线；
  - 内置最近 200 条环形事件日志 `recent_events()` 供排障；
  - 内置 `EventGate` 统一防循环、防抖、冷却及全屏/免打扰/隐私一票否决。
"""
from __future__ import annotations

import threading
import uuid
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable, Deque, Dict, List

from petcore.events.gate import EventGate
from petcore.events.schema import PetEvent

EventHandler = Callable[[PetEvent], Any]


@dataclass(frozen=True)
class _Subscription:
    sub_id: str
    event_type: str
    handler: EventHandler
    priority: int
    order: int


class PetEventBus:
    """线程安全内存事件总线。"""

    def __init__(
        self,
        *,
        gate: EventGate | None = None,
        history_size: int = 200,
    ) -> None:
        self._lock = threading.RLock()
        self.gate = gate if gate is not None else EventGate()
        self._subs: Dict[str, List[_Subscription]] = {}
        self._sub_index: Dict[str, str] = {}
        self._order_seq = 0
        self._history: Deque[Dict[str, Any]] = deque(maxlen=max(10, int(history_size)))

    def subscribe(
        self,
        event_type: str,
        handler: EventHandler,
        *,
        priority: int = 50,
    ) -> str:
        ev_type = str(event_type or "").strip()
        if not ev_type:
            raise ValueError("event_type 不能为空")
        if not callable(handler):
            raise TypeError("handler 必须可调用")
        sub_id = uuid.uuid4().hex[:12]
        with self._lock:
            self._order_seq += 1
            sub = _Subscription(
                sub_id=sub_id,
                event_type=ev_type,
                handler=handler,
                priority=max(0, min(100, int(priority))),
                order=self._order_seq,
            )
            bucket = self._subs.setdefault(ev_type, [])
            bucket.append(sub)
            bucket.sort(key=lambda s: (-s.priority, s.order))
            self._sub_index[sub_id] = ev_type
        return sub_id

    def unsubscribe(self, sub_id: str) -> bool:
        with self._lock:
            ev_type = self._sub_index.pop(sub_id, None)
            if ev_type is None:
                return False
            bucket = self._subs.get(ev_type, [])
            self._subs[ev_type] = [s for s in bucket if s.sub_id != sub_id]
            if not self._subs[ev_type]:
                self._subs.pop(ev_type, None)
            return True

    def clear_subscribers(self) -> None:
        with self._lock:
            self._subs.clear()
            self._sub_index.clear()

    def _snapshot_handlers(self, event_type: str) -> List[_Subscription]:
        with self._lock:
            exact = list(self._subs.get(event_type, ()))
            wildcard = list(self._subs.get("*", ())) if event_type != "*" else []
        merged = exact + wildcard
        merged.sort(key=lambda s: (-s.priority, s.order))
        return merged

    def publish(
        self,
        event: PetEvent,
        *,
        context: Dict[str, Any] | None = None,
        now_ts: float | None = None,
        bypass_gate: bool = False,
    ) -> Dict[str, Any]:
        """发布事件并同步派发给匹配订阅器，返回执行摘要。"""
        if not bypass_gate and self.gate is not None:
            decision = self.gate.evaluate(event, context=context, now_ts=now_ts)
            if not decision.allowed:
                record = {
                    "event": event.to_dict(),
                    "accepted": False,
                    "reason": decision.reason,
                    "delivered": 0,
                    "errors": [],
                }
                with self._lock:
                    self._history.append(record)
                return {
                    "accepted": False,
                    "reason": decision.reason,
                    "delivered": 0,
                    "errors": [],
                }

        handlers = self._snapshot_handlers(event.type)
        delivered = 0
        errors: List[str] = []
        for sub in handlers:
            try:
                sub.handler(event)
                delivered += 1
            except Exception as ex:
                errors.append(f"{sub.sub_id}: {type(ex).__name__}: {ex}")

        record = {
            "event": event.to_dict(),
            "accepted": True,
            "reason": "ok",
            "delivered": delivered,
            "errors": list(errors),
        }
        with self._lock:
            self._history.append(record)
        return {
            "accepted": True,
            "reason": "ok",
            "delivered": delivered,
            "errors": errors,
        }

    def recent_events(
        self,
        *,
        limit: int = 50,
        event_type: str = "",
        include_blocked: bool = True,
    ) -> List[Dict[str, Any]]:
        """返回最近事件环形日志（按时间升序，最多 limit 条）。"""
        lim = max(1, min(200, int(limit)))
        ev_filter = str(event_type or "").strip()
        with self._lock:
            items = list(self._history)
        out: List[Dict[str, Any]] = []
        for it in items:
            if not include_blocked and not it.get("accepted"):
                continue
            if ev_filter and it.get("event", {}).get("type") != ev_filter:
                continue
            out.append(it)
        return out[-lim:]


_BUS_LOCK = threading.Lock()
_DEFAULT_BUS: PetEventBus | None = None


def get_event_bus() -> PetEventBus:
    """获取进程级默认事件总线单例。"""
    global _DEFAULT_BUS
    with _BUS_LOCK:
        if _DEFAULT_BUS is None:
            _DEFAULT_BUS = PetEventBus()
        return _DEFAULT_BUS


def reset_event_bus() -> PetEventBus:
    """重置默认事件总线单例（供测试隔离使用）。"""
    global _DEFAULT_BUS
    with _BUS_LOCK:
        _DEFAULT_BUS = PetEventBus()
        return _DEFAULT_BUS
