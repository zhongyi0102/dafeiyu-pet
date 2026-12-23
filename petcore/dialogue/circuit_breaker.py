# -*- coding: utf-8 -*-
"""circuit_breaker.py — 外部工具轻量熔断器（零 Qt）。

连续 failure_threshold（默认 2）次失败或超时后，自动熔断 cooldown_sec（默认 60s），
期间直接返回结构化降级标记 `{"status": "network_unavailable", ...}`，不拖慢主对话。
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict


class CircuitBreaker:
    """按外部源键名隔离的线程安全熔断器。"""

    def __init__(
        self,
        *,
        failure_threshold: int = 2,
        cooldown_sec: float = 60.0,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._threshold = max(1, int(failure_threshold))
        self._cooldown = max(1.0, float(cooldown_sec))
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._failures: Dict[str, int] = {}
        self._open_until: Dict[str, float] = {}

    def is_open(self, key: str) -> bool:
        now = self._clock()
        with self._lock:
            until = self._open_until.get(key, 0.0)
            if until > now:
                return True
            if until > 0.0:
                self._open_until.pop(key, None)
                self._failures.pop(key, None)
            return False

    def remaining_cooldown(self, key: str) -> float:
        now = self._clock()
        with self._lock:
            until = self._open_until.get(key, 0.0)
            return max(0.0, until - now)

    def record_success(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)
            self._open_until.pop(key, None)

    def record_failure(self, key: str) -> bool:
        """记录一次失败；若触发熔断返回 True。"""
        now = self._clock()
        with self._lock:
            cnt = self._failures.get(key, 0) + 1
            self._failures[key] = cnt
            if cnt >= self._threshold:
                self._open_until[key] = now + self._cooldown
                return True
            return False

    def reset(self, key: str | None = None) -> None:
        with self._lock:
            if key is None:
                self._failures.clear()
                self._open_until.clear()
            else:
                self._failures.pop(key, None)
                self._open_until.pop(key, None)

    def unavailable_payload(self, key: str, *, reason: str = "") -> Dict[str, Any]:
        return {
            "status": "network_unavailable",
            "source": key,
            "reason": reason or "circuit_open",
            "retry_after_sec": round(self.remaining_cooldown(key), 1),
        }


_DEFAULT_BREAKER = CircuitBreaker()


def get_default_breaker() -> CircuitBreaker:
    return _DEFAULT_BREAKER
