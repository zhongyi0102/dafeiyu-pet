# -*- coding: utf-8 -*-
"""gate.py — 事件总线统一防打扰与防循环门控（纯 Python，零 Qt）。

职责：
  1. 防循环：depth > max_depth（默认 2）或同 (trace_id, type) 重复触发直接阻断；
  2. 一票否决：全屏 / 免打扰 / 隐私黑名单命中的事件立即拦截；
  3. 防抖（debounce）：短窗口内重复事件合并丢弃；
  4. 同类冷却（cooldown）：同类事件在冷却窗口内不重复放行。
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, Tuple

from petcore.events.schema import PetEvent

DEFAULT_PRIVACY_KEYWORDS: Tuple[str, ...] = (
    "1password",
    "keepass",
    "bitwarden",
    "lastpass",
    "dashlane",
    "alipay",
    "支付宝",
    "网银",
    "银行",
    "支付",
    "收银台",
    "inprivate",
    "incognito",
    "无痕",
    "隐私窗口",
    "微信",
    "wechat",
    "qq",
    "telegram",
    "signal",
)


@dataclass(frozen=True)
class GateDecision:
    allowed: bool
    reason: str = "ok"


def is_privacy_sensitive(
    text: str = "",
    *,
    app_name: str = "",
    window_title: str = "",
    extra_keywords: Iterable[str] = (),
) -> bool:
    """检查应用名、窗口标题或文本是否命中隐私黑名单。"""
    haystack = " ".join(
        p.strip().lower() for p in (text, app_name, window_title) if p and str(p).strip()
    )
    if not haystack:
        return False
    for kw in DEFAULT_PRIVACY_KEYWORDS:
        if kw in haystack:
            return True
    for kw in extra_keywords:
        k = str(kw or "").strip().lower()
        if k and k in haystack:
            return True
    return False


class EventGate:
    """线程安全的统一事件门控器。"""

    def __init__(
        self,
        *,
        max_depth: int = 2,
        trace_ttl_sec: float = 30.0,
        default_debounce_sec: float = 0.0,
        default_cooldown_sec: float = 0.0,
        state_provider: Callable[[], Dict[str, Any]] | None = None,
        privacy_keywords: Iterable[str] = (),
    ) -> None:
        self._lock = threading.Lock()
        self.max_depth = max(0, int(max_depth))
        self.trace_ttl_sec = max(1.0, float(trace_ttl_sec))
        self.default_debounce_sec = max(0.0, float(default_debounce_sec))
        self.default_cooldown_sec = max(0.0, float(default_cooldown_sec))
        self._state_provider = state_provider
        self._extra_privacy = tuple(
            str(k).strip().lower() for k in privacy_keywords if str(k).strip()
        )
        self._debounce_rules: Dict[str, float] = {}
        self._cooldown_rules: Dict[str, float] = {}
        self._trace_seen: Dict[Tuple[str, str], float] = {}
        self._last_debounce: Dict[Tuple[str, str], float] = {}
        self._last_cooldown: Dict[str, float] = {}

    def set_debounce(self, event_type: str, seconds: float) -> None:
        with self._lock:
            self._debounce_rules[str(event_type).strip()] = max(0.0, float(seconds))

    def set_cooldown(self, event_type: str, seconds: float) -> None:
        with self._lock:
            self._cooldown_rules[str(event_type).strip()] = max(0.0, float(seconds))

    def set_state_provider(self, provider: Callable[[], Dict[str, Any]] | None) -> None:
        with self._lock:
            self._state_provider = provider

    def reset(self) -> None:
        with self._lock:
            self._trace_seen.clear()
            self._last_debounce.clear()
            self._last_cooldown.clear()

    def _merge_context(self, context: Dict[str, Any] | None) -> Dict[str, Any]:
        merged: Dict[str, Any] = {}
        provider = self._state_provider
        if provider is not None:
            try:
                provided = provider()
                if isinstance(provided, dict):
                    merged.update(provided)
            except Exception:
                pass
        if isinstance(context, dict):
            merged.update(context)
        return merged

    def _check_veto(self, event: PetEvent, ctx: Dict[str, Any]) -> str:
        if bool(ctx.get("fullscreen")):
            return "fullscreen_veto"
        if bool(ctx.get("dnd")):
            return "dnd_veto"
        if bool(ctx.get("privacy_blocked")):
            return "privacy_veto"
        app_name = str(ctx.get("app_name") or event.payload.get("app_name") or "")
        win_title = str(ctx.get("window_title") or event.payload.get("window_title") or "")
        if is_privacy_sensitive(
            app_name=app_name,
            window_title=win_title,
            extra_keywords=self._extra_privacy,
        ):
            return "privacy_veto"
        return ""

    def _prune_traces(self, now: float) -> None:
        cutoff = now - self.trace_ttl_sec
        stale = [k for k, ts in self._trace_seen.items() if ts < cutoff]
        for k in stale:
            self._trace_seen.pop(k, None)

    def evaluate(
        self,
        event: PetEvent,
        *,
        context: Dict[str, Any] | None = None,
        now_ts: float | None = None,
    ) -> GateDecision:
        """评估事件是否允许放行；放行时自动登记防循环、防抖与冷却状态。"""
        now = float(time.time() if now_ts is None else now_ts)
        if event.depth > self.max_depth:
            return GateDecision(False, "max_depth_exceeded")

        ctx = self._merge_context(context)
        veto = self._check_veto(event, ctx)
        if veto:
            return GateDecision(False, veto)

        with self._lock:
            self._prune_traces(now)
            trace_key = (event.trace_id, event.type)
            if trace_key in self._trace_seen:
                return GateDecision(False, "loop_detected")

            deb_sec = self._debounce_rules.get(event.type, self.default_debounce_sec)
            deb_key = (event.type, event.source)
            if deb_sec > 0.0:
                prev = self._last_debounce.get(deb_key)
                if prev is not None and (now - prev) < deb_sec:
                    return GateDecision(False, "debounced")

            cd_sec = self._cooldown_rules.get(event.type, self.default_cooldown_sec)
            if cd_sec > 0.0:
                prev_cd = self._last_cooldown.get(event.type)
                if prev_cd is not None and (now - prev_cd) < cd_sec:
                    return GateDecision(False, "cooldown_active")

            self._trace_seen[trace_key] = now
            self._last_debounce[deb_key] = now
            self._last_cooldown[event.type] = now
            return GateDecision(True, "ok")
