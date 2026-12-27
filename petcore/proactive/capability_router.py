# -*- coding: utf-8 -*-
"""capability_router.py — 主动能力总线 + 分级授权（纯 Python，零 Qt）。

Tier1 只读/轻量能力直执；Tier2 重操作必须先经用户确认。
统一硬门禁（静默/全屏/隐私/启动保护）、每日上限、自适应冷却与确认闭环。
所有 handler 异常均被捕获并记日志，返回 status="error"，绝不向上抛。
"""
from __future__ import annotations

import logging
import math
import os
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from petcore import json_store
from petcore.proactive.adaptive_pacer import AdaptivePacer

LOG = logging.getLogger(__name__)

TIER_DIRECT = 1
TIER_CONFIRM = 2

GUARD_KEYS = ("quiet", "fullscreen", "privacy_blocked", "boot_guard")

STATUS_BLOCKED_GUARD = "blocked_guard"
STATUS_COOLDOWN = "cooldown"
STATUS_DAILY_LIMIT = "daily_limit"
STATUS_EXECUTED = "executed"
STATUS_NEEDS_CONFIRM = "needs_confirm"
STATUS_REJECTED = "rejected"
STATUS_ERROR = "error"

DEFAULT_MIN_HARD_SEC = 60.0

# (name, tier, description, daily_limit, cooldown_sec)
_DEFAULT_CAPABILITIES: tuple[tuple[str, int, str, int | None, float], ...] = (
    ("get_weather", TIER_DIRECT, "查一下当前天气", None, 300.0),
    ("query_todos", TIER_DIRECT, "看看你的待办事项", None, 30.0),
    ("recall_memory", TIER_DIRECT, "回忆一下之前的记忆", None, 60.0),
    ("web_search", TIER_DIRECT, "上网搜索一下", 50, 60.0),
    ("play_cached_song", TIER_DIRECT, "播放缓存里的歌", None, 30.0),
    ("care_bubble", TIER_DIRECT, "冒个泡关心你一下", 30, 60.0),
    ("look_screen", TIER_CONFIRM, "看一下你现在的屏幕内容", 10, 120.0),
    ("new_cover_song", TIER_CONFIRM, "生成一首新的翻唱歌曲", 3, 1800.0),
    ("voice_call_invite", TIER_CONFIRM, "发起一次语音通话邀请", 2, 14400.0),
    ("create_todo", TIER_CONFIRM, "帮你新建一条待办事项", 20, 10.0),
)


@dataclass
class CapabilitySpec:
    """能力元信息与执行回调。"""

    name: str
    tier: int
    description: str = ""
    handler: Callable[[dict[str, Any]], Any] | None = None
    daily_limit: int | None = None
    cooldown_sec: float = 60.0


@dataclass
class InvokeDecision:
    """一次能力调用的决策结果。"""

    status: str
    name: str = ""
    tier: int = 0
    result: Any = None
    pending_id: str | None = None
    confirm_prompt: str = ""
    reason: str = ""
    error: str = ""
    retry_after: float = 0.0
    daily_used: int = 0
    daily_limit: int | None = None

    @property
    def ok(self) -> bool:
        return self.status in (STATUS_EXECUTED, STATUS_NEEDS_CONFIRM)

    @property
    def capability(self) -> str:
        return self.name

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "name": self.name,
            "tier": self.tier,
            "result": self.result,
            "pending_id": self.pending_id,
            "confirm_prompt": self.confirm_prompt,
            "reason": self.reason,
            "error": self.error,
            "retry_after": self.retry_after,
            "daily_used": self.daily_used,
            "daily_limit": self.daily_limit,
        }


def _resolve_now(now: float | None) -> float:
    if now is None:
        return time.time()
    try:
        value = float(now)
    except (TypeError, ValueError):
        return time.time()
    if not math.isfinite(value):
        return time.time()
    return value


def _day_key(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


def _normalize_params(params: Any) -> dict[str, Any]:
    if params is None:
        return {}
    if isinstance(params, Mapping):
        return dict(params)
    return {"value": params}


def _first_guard(context: Any) -> str:
    """返回命中的第一个硬门禁名；未命中返回空串。"""
    if not isinstance(context, Mapping):
        return ""
    for key in GUARD_KEYS:
        if context.get(key):
            return key
    return ""


def _spec_tier(spec: CapabilitySpec | None) -> int:
    if spec is None:
        return 0
    try:
        return TIER_DIRECT if int(spec.tier) == TIER_DIRECT else TIER_CONFIRM
    except (TypeError, ValueError):
        return TIER_CONFIRM


def _spec_daily_limit(spec: CapabilitySpec) -> int | None:
    if spec.daily_limit is None:
        return None
    try:
        return max(0, int(spec.daily_limit))
    except (TypeError, ValueError):
        LOG.debug("[capability_router] 非法 daily_limit，按无上限处理: %r", spec.daily_limit)
        return None


def _spec_cooldown(spec: CapabilitySpec) -> float:
    try:
        value = float(spec.cooldown_sec)
    except (TypeError, ValueError):
        return 60.0
    if not math.isfinite(value):
        return 60.0
    return max(0.0, value)


def _coerce_min_hard(value: Any) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return DEFAULT_MIN_HARD_SEC
    if not math.isfinite(num) or num < 0:
        return DEFAULT_MIN_HARD_SEC
    return num


def _make_stub_handler(name: str) -> Callable[[dict[str, Any]], dict[str, Any]]:
    def _stub(params: dict[str, Any]) -> dict[str, Any]:
        return {"capability": name, "params": dict(params or {}), "stub": True}

    return _stub


class CapabilityRouter:
    """主动能力总线：分级授权、硬门禁、节流与确认闭环。"""

    def __init__(
        self,
        pacer: Any = None,
        *,
        state_path: str | os.PathLike[str] | None = None,
        specs: Iterable[CapabilitySpec] | Mapping[str, CapabilitySpec] | None = None,
        min_hard_sec: float = DEFAULT_MIN_HARD_SEC,
    ) -> None:
        self.pacer = self._build_pacer(pacer, state_path)
        self._state_path = os.fspath(state_path) if state_path else ""
        self.min_hard_sec = _coerce_min_hard(min_hard_sec)
        self._lock = threading.RLock()
        self._specs: dict[str, CapabilitySpec] = {}
        self._daily: dict[str, dict[str, Any]] = {}
        self._last_at: dict[str, float] = {}
        self._pending: dict[str, dict[str, Any]] = {}
        self._load_state()
        if specs is not None:
            values = specs.values() if isinstance(specs, Mapping) else specs
            for spec in values:
                self.register(spec)

    @staticmethod
    def _build_pacer(pacer: Any, state_path: str | os.PathLike[str] | None) -> Any:
        if isinstance(pacer, AdaptivePacer):
            return pacer
        if pacer is not None and not isinstance(pacer, (str, bytes, os.PathLike)):
            if callable(getattr(pacer, "effective_cooldown", None)):
                return pacer
        if pacer is not None:
            return AdaptivePacer(pacer)
        if state_path is not None:
            return AdaptivePacer(state_path)
        return AdaptivePacer(None)

    def _load_state(self) -> None:
        """安全加载持久化状态（每日计数与最近执行时间），坏文件不抛异常。"""
        if not self._state_path:
            return
        raw = json_store.load(self._state_path, {})
        if not isinstance(raw, Mapping):
            return
        daily = raw.get("daily")
        if isinstance(daily, Mapping):
            for name, entry in daily.items():
                if not isinstance(entry, Mapping):
                    continue
                day = str(entry.get("day") or "").strip()
                if not day:
                    continue
                self._daily[str(name)] = {
                    "day": day,
                    "count": _safe_int(entry.get("count"), 0),
                }
        last_at = raw.get("last_at")
        if isinstance(last_at, Mapping):
            for name, value in last_at.items():
                try:
                    num = float(value)
                except (TypeError, ValueError):
                    continue
                if math.isfinite(num) and num > 0.0:
                    self._last_at[str(name)] = num

    def _save_state_locked(self) -> None:
        """原子写回每日计数与最近执行时间；失败仅记日志。"""
        if not self._state_path:
            return
        payload = {
            "daily": self._daily,
            "last_at": self._last_at,
        }
        if not json_store.save(self._state_path, payload):
            LOG.debug("[capability_router] 持久化状态失败: %s", self._state_path)

    def register(self, spec: CapabilitySpec) -> bool:
        """注册或替换一个能力。"""
        if not isinstance(spec, CapabilitySpec):
            LOG.warning("[capability_router] 拒绝注册非 CapabilitySpec: %s", type(spec).__name__)
            return False
        name = str(spec.name or "").strip()
        if not name:
            LOG.warning("[capability_router] 拒绝注册空名称能力")
            return False
        spec.name = name
        with self._lock:
            self._specs[name] = spec
        return True

    def unregister(self, name: str) -> bool:
        with self._lock:
            return self._specs.pop(str(name or "").strip(), None) is not None

    def get(self, name: str) -> CapabilitySpec | None:
        with self._lock:
            return self._specs.get(str(name or "").strip())

    def set_handler(
        self,
        name: str,
        handler: Callable[[dict[str, Any]], Any] | None,
    ) -> bool:
        """替换已注册能力的 handler 回调。"""
        with self._lock:
            spec = self._specs.get(str(name or "").strip())
            if spec is None:
                LOG.debug("[capability_router] set_handler 找不到能力: %s", name)
                return False
            spec.handler = handler
            return True

    @property
    def specs(self) -> dict[str, CapabilitySpec]:
        with self._lock:
            return dict(self._specs)

    def list_specs(self) -> list[CapabilitySpec]:
        with self._lock:
            return list(self._specs.values())

    def request_invoke(
        self,
        name: str,
        params: dict[str, Any] | None = None,
        *,
        context: dict[str, Any] | None = None,
        now: float | None = None,
    ) -> InvokeDecision:
        """请求调用能力：先过硬门禁 / 每日上限 / 冷却，再按分级直执或转确认。"""
        ts = _resolve_now(now)
        cap_name = str(name or "").strip()
        with self._lock:
            spec = self._specs.get(cap_name)
            tier = _spec_tier(spec)
            guard = _first_guard(context)
            if guard:
                return InvokeDecision(
                    status=STATUS_BLOCKED_GUARD,
                    name=cap_name,
                    tier=tier,
                    reason="guard:%s" % guard,
                )
            if spec is None:
                LOG.debug("[capability_router] 未注册能力: %s", cap_name)
                return InvokeDecision(
                    status=STATUS_ERROR,
                    name=cap_name,
                    tier=0,
                    reason="unknown_capability",
                    error="unknown capability: %s" % cap_name,
                )
            daily_limit = _spec_daily_limit(spec)
            daily_used = self._daily_used_locked(cap_name, ts)
            if daily_limit is not None and daily_used >= daily_limit:
                return InvokeDecision(
                    status=STATUS_DAILY_LIMIT,
                    name=cap_name,
                    tier=tier,
                    reason="daily_limit",
                    daily_used=daily_used,
                    daily_limit=daily_limit,
                )
            blocked = self._cooldown_decision_locked(
                cap_name, tier, self._cooldown_for(spec), ts, daily_used, daily_limit
            )
            if blocked is not None:
                return blocked
            normalized = _normalize_params(params)
            if tier == TIER_DIRECT:
                return self._execute_locked(
                    spec, normalized, ts, daily_used, daily_limit, pending_id=None
                )
            return self._create_pending_locked(
                spec, normalized, context, ts, daily_used, daily_limit
            )

    def confirm_pending(
        self,
        pending_id: str,
        approved: bool,
        now: float | None = None,
    ) -> InvokeDecision:
        """处理 Tier2 确认：同意则执行并反馈 accepted，拒绝则反馈 rejected。"""
        ts = _resolve_now(now)
        pid = str(pending_id or "").strip()
        with self._lock:
            pending = self._pending.pop(pid, None)
            if pending is None:
                LOG.debug("[capability_router] 未知或已处理的 pending_id: %s", pid)
                return InvokeDecision(
                    status=STATUS_ERROR,
                    pending_id=pid,
                    reason="unknown_pending",
                    error="unknown pending id",
                )
            name = str(pending.get("name") or "")
            spec = self._specs.get(name)
            tier = _spec_tier(spec)
            if not approved:
                self._pacer_feedback("record_rejected")
                return InvokeDecision(
                    status=STATUS_REJECTED,
                    name=name,
                    tier=tier,
                    pending_id=pid,
                    reason="rejected_by_user",
                )
            guard = _first_guard(pending.get("context"))
            if guard:
                return InvokeDecision(
                    status=STATUS_BLOCKED_GUARD,
                    name=name,
                    tier=tier,
                    pending_id=pid,
                    reason="guard:%s" % guard,
                )
            if spec is None:
                LOG.warning("[capability_router] pending 对应的能力已不存在: %s", name)
                return InvokeDecision(
                    status=STATUS_ERROR,
                    name=name,
                    tier=tier,
                    pending_id=pid,
                    reason="unknown_capability",
                    error="capability removed",
                )
            daily_limit = _spec_daily_limit(spec)
            daily_used = self._daily_used_locked(name, ts)
            if daily_limit is not None and daily_used >= daily_limit:
                return InvokeDecision(
                    status=STATUS_DAILY_LIMIT,
                    name=name,
                    tier=tier,
                    pending_id=pid,
                    reason="daily_limit",
                    daily_used=daily_used,
                    daily_limit=daily_limit,
                )
            self._pacer_feedback("record_accepted")
            params = _normalize_params(pending.get("params"))
            return self._execute_locked(
                spec, params, ts, daily_used, daily_limit, pending_id=pid
            )

    def _cooldown_for(self, spec: CapabilitySpec) -> float:
        """经 AdaptivePacer 调节后的冷却；能力自带更短冷却时按其声明值设下限。"""
        base = _spec_cooldown(spec)
        if base <= 0:
            return 0.0
        floor = min(self.min_hard_sec, base)
        try:
            value = float(self.pacer.effective_cooldown(base, min_hard_sec=floor))
        except Exception as ex:
            LOG.debug(
                "[capability_router] pacer.effective_cooldown 失败，回落硬下限: %s: %s",
                type(ex).__name__, ex,
            )
            return max(floor, base)
        if not math.isfinite(value) or value < 0:
            return max(floor, base)
        return value

    def _cooldown_decision_locked(
        self,
        name: str,
        tier: int,
        cooldown: float,
        ts: float,
        daily_used: int,
        daily_limit: int | None,
    ) -> InvokeDecision | None:
        if cooldown <= 0:
            return None
        last = self._last_at.get(name)
        if last is None:
            return None
        elapsed = ts - last
        if elapsed >= cooldown:
            return None
        return InvokeDecision(
            status=STATUS_COOLDOWN,
            name=name,
            tier=tier,
            reason="cooldown",
            retry_after=round(max(0.0, cooldown - elapsed), 4),
            daily_used=daily_used,
            daily_limit=daily_limit,
        )

    def _execute_locked(
        self,
        spec: CapabilitySpec,
        params: dict[str, Any],
        ts: float,
        daily_used: int,
        daily_limit: int | None,
        pending_id: str | None,
    ) -> InvokeDecision:
        tier = _spec_tier(spec)
        handler = spec.handler
        if not callable(handler):
            LOG.warning("[capability_router] 能力 %s 未绑定可调用 handler", spec.name)
            return InvokeDecision(
                status=STATUS_ERROR,
                name=spec.name,
                tier=tier,
                pending_id=pending_id,
                reason="no_handler",
                error="handler is not callable",
                daily_used=daily_used,
                daily_limit=daily_limit,
            )
        try:
            result = handler(params)
        except Exception as ex:
            LOG.warning(
                "[capability_router] 能力 %s 执行异常: %s: %s",
                spec.name, type(ex).__name__, ex,
            )
            return InvokeDecision(
                status=STATUS_ERROR,
                name=spec.name,
                tier=tier,
                pending_id=pending_id,
                reason="handler_exception",
                error=("%s: %s" % (type(ex).__name__, ex))[:200],
                daily_used=daily_used,
                daily_limit=daily_limit,
            )
        self._record_execution_locked(spec.name, ts)
        return InvokeDecision(
            status=STATUS_EXECUTED,
            name=spec.name,
            tier=tier,
            result=result,
            pending_id=pending_id,
            daily_used=daily_used + 1,
            daily_limit=daily_limit,
        )

    def _create_pending_locked(
        self,
        spec: CapabilitySpec,
        params: dict[str, Any],
        context: Any,
        ts: float,
        daily_used: int,
        daily_limit: int | None,
    ) -> InvokeDecision:
        pending_id = uuid.uuid4().hex
        label = str(spec.description or spec.name).strip() or spec.name
        prompt = "要我现在%s吗？" % label
        ctx = dict(context) if isinstance(context, Mapping) else {}
        self._pending[pending_id] = {
            "id": pending_id,
            "name": spec.name,
            "params": dict(params),
            "context": ctx,
            "created_at": ts,
        }
        return InvokeDecision(
            status=STATUS_NEEDS_CONFIRM,
            name=spec.name,
            tier=_spec_tier(spec),
            pending_id=pending_id,
            confirm_prompt=prompt,
            daily_used=daily_used,
            daily_limit=daily_limit,
        )

    def _daily_used_locked(self, name: str, ts: float) -> int:
        entry = self._daily.get(name)
        if not isinstance(entry, dict):
            return 0
        if entry.get("day") != _day_key(ts):
            return 0
        return _safe_int(entry.get("count"), 0)

    def _record_execution_locked(self, name: str, ts: float) -> None:
        day = _day_key(ts)
        entry = self._daily.get(name)
        count = 0
        if isinstance(entry, dict) and entry.get("day") == day:
            count = _safe_int(entry.get("count"), 0)
        self._daily[name] = {"day": day, "count": count + 1}
        self._last_at[name] = ts
        self._save_state_locked()

    def _pacer_feedback(self, method: str) -> None:
        fn = getattr(self.pacer, method, None)
        if not callable(fn):
            LOG.debug("[capability_router] pacer 不支持 %s", method)
            return
        try:
            fn()
        except Exception as ex:
            LOG.debug(
                "[capability_router] pacer.%s 调用失败: %s: %s",
                method, type(ex).__name__, ex,
            )


def register_default_specs(
    router: CapabilityRouter,
    handlers: Mapping[str, Callable[[dict[str, Any]], Any]] | None = None,
) -> CapabilityRouter:
    """注册默认能力元信息；handler 可传映射覆盖，也可事后 set_handler 替换。"""
    override = handlers if isinstance(handlers, Mapping) else {}
    known = {item[0] for item in _DEFAULT_CAPABILITIES}
    for name in override:
        if name not in known:
            LOG.debug("[capability_router] 忽略未知能力的自定义 handler: %s", name)
    for name, tier, description, daily_limit, cooldown_sec in _DEFAULT_CAPABILITIES:
        custom = override.get(name)
        handler = custom if callable(custom) else _make_stub_handler(name)
        router.register(
            CapabilitySpec(
                name=name,
                tier=tier,
                description=description,
                handler=handler,
                daily_limit=daily_limit,
                cooldown_sec=cooldown_sec,
            )
        )
    return router
