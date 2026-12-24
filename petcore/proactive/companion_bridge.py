# -*- coding: utf-8 -*-
"""companion_bridge.py — 存量主动陪伴链路桥接（纯 Python，零 Qt）。

将早晚仪式（scene_automation）、情绪惦记跟进（care_threads.json）、
里程碑祝贺统一接入 CapabilityRouter + AdaptivePacer：
- 全部注册为 Tier 1 轻量主动关怀，统一过硬门禁 / 冷却 / 每日上限；
- 单次 tick 按优先级（里程碑 > 早晚仪式 > 情绪关怀）至多触发 1 条防刷屏；
- 所有外部数据与异常分支严格隔离，仅记录 debug 日志，绝不向上抛。
"""
from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Mapping
from typing import Any

from petcore.proactive.adaptive_pacer import AdaptivePacer
from petcore.proactive.capability_router import (
    GUARD_KEYS,
    STATUS_EXECUTED,
    TIER_DIRECT,
    CapabilityRouter,
    CapabilitySpec,
)
from petcore.proactive.scene_automation import (
    build_morning_greeting,
    build_night_greeting,
    should_trigger_ritual,
)

LOG = logging.getLogger(__name__)

CAP_MORNING_RITUAL = "morning_ritual"
CAP_NIGHT_RITUAL = "night_ritual"
CAP_CARE_FOLLOWUP = "care_followup"
CAP_MILESTONE_GREETING = "milestone_greeting"

_OPEN_CARE_STATUSES = frozenset(("", "open", "pending", "active"))
_CARE_CATEGORY_PRIORITY = {"health": 0, "work": 1, "event": 2, "mood": 3}


def _resolve_now(now: float | None) -> float:
    if now is None:
        return time.time()
    try:
        return float(now)
    except (TypeError, ValueError):
        LOG.debug("[companion_bridge] 非法 now 参数，回退当前时间: %r", now)
        return time.time()


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _resolve_time_fields(signals: Mapping[str, Any], ts: float) -> tuple[str, int, int]:
    """从 signals 或当前时间戳解析 (today_str, hour, minute)。"""
    local = time.localtime(ts)
    today_raw = signals.get("today_str")
    today_str = str(today_raw).strip() if today_raw else time.strftime("%Y-%m-%d", local)
    if signals.get("hour") is not None:
        hour = _safe_int(signals.get("hour"), local.tm_hour)
        minute = _safe_int(signals.get("minute"), 0)
    else:
        hour = local.tm_hour
        minute = _safe_int(signals.get("minute"), local.tm_min)
    return today_str, hour, minute


def _has_active_guard(signals: Mapping[str, Any]) -> str:
    """返回首个命中的硬门禁字段名；未命中返回空串。"""
    for key in GUARD_KEYS:
        if signals.get(key):
            return key
    return ""


def _load_care_threads_file(app_dir: str) -> list[Any]:
    """安全读取 <app_dir>/data/memory/care_threads.json；失败返回空列表。"""
    path = os.path.join(app_dir, "data", "memory", "care_threads.json")
    if not os.path.isfile(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as fp:
            data = json.load(fp)
    except Exception as exc:
        LOG.debug("[companion_bridge] 读取 care_threads.json 失败: %s", exc)
        return []
    if isinstance(data, list):
        return data
    if isinstance(data, Mapping):
        for key in ("threads", "items"):
            val = data.get(key)
            if isinstance(val, list):
                return val
    return []


def _extract_care_candidate(raw: Any, ts: float) -> tuple[int, dict[str, Any]] | None:
    """将单条情绪关怀线索规整为 (priority, item)；不可用则返回 None。"""
    if isinstance(raw, str):
        topic = raw.strip()
        return (4, {"topic": topic, "category": ""}) if topic else None
    if not isinstance(raw, Mapping):
        return None
    status = str(raw.get("status") or "").strip().lower()
    if status not in _OPEN_CARE_STATUSES:
        return None
    due_after = _safe_float(raw.get("due_after_ts"), 0.0)
    if due_after > 0.0 and ts < due_after:
        return None
    expires = _safe_float(raw.get("expires_ts"), 0.0)
    if expires > 0.0 and ts > expires:
        return None
    topic = ""
    for key in ("topic", "text", "title", "summary"):
        val = str(raw.get(key) or "").strip()
        if val:
            topic = val
            break
    if not topic:
        return None
    category = str(raw.get("category") or "").strip().lower()
    prio = _CARE_CATEGORY_PRIORITY.get(category, 4)
    return prio, {"id": str(raw.get("id") or ""), "topic": topic, "category": category}


def _pick_care_item(
    signals: Mapping[str, Any],
    app_dir: str,
    ts: float,
) -> dict[str, Any] | None:
    """从 signals['care_items'] 或 care_threads.json 选出优先级最高的一条待跟进项。"""
    if "care_items" in signals and signals.get("care_items") is not None:
        raw_items = signals.get("care_items")
        items = list(raw_items) if isinstance(raw_items, (list, tuple)) else []
    else:
        items = _load_care_threads_file(app_dir)
    best: tuple[int, int, dict[str, Any]] | None = None
    for idx, raw in enumerate(items):
        cand = _extract_care_candidate(raw, ts)
        if cand is None:
            continue
        prio, item = cand
        if best is None or (prio, idx) < (best[0], best[1]):
            best = (prio, idx, item)
    return best[2] if best is not None else None


def _build_care_message(params: Mapping[str, Any]) -> dict[str, Any]:
    """根据待跟进情绪线索生成一句温柔问候，绝不抛异常。"""
    try:
        topic = str(params.get("topic") or "").strip()
        category = str(params.get("category") or "").strip().lower()
        if not topic:
            msg = "最近过得怎么样呀？有空记得好好照顾自己哦～"
        elif category == "health":
            msg = f"顺嘴关心一下，之前提到的「{topic}」现在好点了吗？记得多休息哦～"
        elif category == "mood":
            msg = f"一直惦记着你之前说的「{topic}」，现在心情有轻松一点吗？我都在的～"
        else:
            msg = f"顺嘴问一句，之前提到的「{topic}」现在进展怎么样啦？别太累着自己哦～"
        return {"kind": CAP_CARE_FOLLOWUP, "message": msg, "topic": topic, "category": category}
    except Exception as exc:
        LOG.debug("[companion_bridge] 生成情绪关怀文案异常: %s", exc)
        return {"kind": CAP_CARE_FOLLOWUP, "message": "最近还好吗？记得照顾好自己哦～"}


def _build_milestone_message(params: Mapping[str, Any]) -> dict[str, Any]:
    """根据 milestone_hit 生成祝贺文案，绝不抛异常。"""
    try:
        hit = params.get("milestone_hit")
        if isinstance(hit, str):
            title = hit.strip()
            msg = f"祝贺呀！今天是「{title}」纪念日，谢谢你一直陪在身边～" if title else "纪念日快乐呀！"
            return {"kind": CAP_MILESTONE_GREETING, "message": msg, "title": title}
        if isinstance(hit, Mapping):
            preset = str(hit.get("message") or hit.get("greeting") or "").strip()
            title = ""
            for key in ("title", "name", "label", "event"):
                val = str(hit.get(key) or "").strip()
                if val:
                    title = val
                    break
            if preset:
                return {"kind": CAP_MILESTONE_GREETING, "message": preset, "title": title}
            days = hit.get("days") if hit.get("days") is not None else hit.get("count")
            if title and days not in (None, ""):
                msg = f"祝贺呀！{title}（第 {days} 天），感谢一路相伴～"
            elif title:
                msg = f"祝贺呀！今天迎来了「{title}」，感谢一路相伴～"
            else:
                msg = "今天是个值得庆祝的小纪念日，谢谢你一直都在～"
            return {"kind": CAP_MILESTONE_GREETING, "message": msg, "title": title}
        return {"kind": CAP_MILESTONE_GREETING, "message": "今天是个值得庆祝的小纪念日～", "title": ""}
    except Exception as exc:
        LOG.debug("[companion_bridge] 生成里程碑祝贺文案异常: %s", exc)
        return {"kind": CAP_MILESTONE_GREETING, "message": "纪念日快乐呀！", "title": ""}


def _morning_handler(params: Mapping[str, Any]) -> dict[str, Any]:
    weather = params.get("weather_snap")
    msg = build_morning_greeting(
        city=str(params.get("city") or ""),
        weather_snap=dict(weather) if isinstance(weather, Mapping) else None,
        todo_count=_safe_int(params.get("todo_count"), 0),
    )
    return {"kind": CAP_MORNING_RITUAL, "message": msg}


def _night_handler(params: Mapping[str, Any]) -> dict[str, Any]:
    msg = build_night_greeting(todo_undone=_safe_int(params.get("todo_undone"), 0))
    return {"kind": CAP_NIGHT_RITUAL, "message": msg}


class CompanionProactiveBridge:
    """盘活存量主动陪伴模块的统一桥接器（Tier 1 门禁 + 节流 + 防刷屏）。"""

    def __init__(
        self,
        app_dir: str,
        *,
        router: CapabilityRouter | None = None,
        pacer: AdaptivePacer | None = None,
    ) -> None:
        self.app_dir = os.fspath(app_dir) if app_dir is not None else ""
        if pacer is not None:
            self.pacer = pacer
        elif router is not None and getattr(router, "pacer", None) is not None:
            self.pacer = router.pacer
        else:
            pacer_path = os.path.join(self.app_dir, "data", "memory", "adaptive_pacer.json")
            self.pacer = AdaptivePacer(pacer_path)
        self.router = router if router is not None else CapabilityRouter(pacer=self.pacer)
        self.last_morning_date: str = ""
        self.last_night_date: str = ""
        self._register_capabilities()

    def _register_capabilities(self) -> None:
        """注册 4 个 Tier 1 主动陪伴能力（不覆盖调用方已预注册的同名自定义能力）。"""
        specs = (
            CapabilitySpec(
                name=CAP_MORNING_RITUAL,
                tier=TIER_DIRECT,
                description="早安仪式问候",
                handler=_morning_handler,
                daily_limit=1,
                cooldown_sec=3600.0,
            ),
            CapabilitySpec(
                name=CAP_NIGHT_RITUAL,
                tier=TIER_DIRECT,
                description="深夜晚安轻提醒",
                handler=_night_handler,
                daily_limit=1,
                cooldown_sec=3600.0,
            ),
            CapabilitySpec(
                name=CAP_CARE_FOLLOWUP,
                tier=TIER_DIRECT,
                description="情绪与生活惦记温柔跟进",
                handler=_build_care_message,
                daily_limit=3,
                cooldown_sec=1800.0,
            ),
            CapabilitySpec(
                name=CAP_MILESTONE_GREETING,
                tier=TIER_DIRECT,
                description="纪念日与里程碑祝贺",
                handler=_build_milestone_message,
                daily_limit=3,
                cooldown_sec=300.0,
            ),
        )
        for spec in specs:
            if self.router.get(spec.name) is None:
                self.router.register(spec)

    def _build_candidates(
        self,
        signals: Mapping[str, Any],
        ts: float,
    ) -> list[tuple[str, dict[str, Any], str]]:
        """按优先级（里程碑 > 早晚仪式 > 情绪关怀）构建本轮候选调用列表。"""
        candidates: list[tuple[str, dict[str, Any], str]] = []
        today_str, hour, minute = _resolve_time_fields(signals, ts)

        milestone_hit = signals.get("milestone_hit")
        if milestone_hit:
            candidates.append((CAP_MILESTONE_GREETING, {"milestone_hit": milestone_hit}, today_str))

        if should_trigger_ritual("morning", self.last_morning_date, today_str, hour, minute):
            candidates.append(
                (
                    CAP_MORNING_RITUAL,
                    {
                        "city": signals.get("city", ""),
                        "weather_snap": signals.get("weather_snap"),
                        "todo_count": signals.get("todo_count", 0),
                    },
                    today_str,
                )
            )
        if should_trigger_ritual("night", self.last_night_date, today_str, hour, minute):
            candidates.append(
                (
                    CAP_NIGHT_RITUAL,
                    {"todo_undone": signals.get("todo_undone", 0)},
                    today_str,
                )
            )

        care_item = _pick_care_item(signals, self.app_dir, ts)
        if care_item is not None:
            candidates.append((CAP_CARE_FOLLOWUP, care_item, today_str))
        return candidates

    def evaluate_proactive_tick(
        self,
        signals: dict[str, Any],
        *,
        now: float | None = None,
    ) -> list[dict[str, Any]]:
        """评估一次主动心跳，过硬门禁后按优先级至多触发 1 条主动消息。"""
        if not isinstance(signals, Mapping):
            LOG.debug("[companion_bridge] signals 非字典类型，跳过本次 tick: %r", type(signals).__name__)
            return []
        guard = _has_active_guard(signals)
        if guard:
            LOG.debug("[companion_bridge] 命中硬门禁 %s，跳过主动触发", guard)
            return []

        ts = _resolve_now(now)
        context = {key: bool(signals.get(key)) for key in GUARD_KEYS}
        try:
            candidates = self._build_candidates(signals, ts)
        except Exception as exc:
            LOG.debug("[companion_bridge] 构建候选主动任务失败: %s", exc)
            return []

        for cap_name, params, today_str in candidates:
            try:
                decision = self.router.request_invoke(
                    cap_name,
                    params,
                    context=context,
                    now=ts,
                )
            except Exception as exc:
                LOG.debug("[companion_bridge] 调用能力 %s 异常: %s", cap_name, exc)
                continue
            if decision.status == STATUS_EXECUTED:
                if cap_name == CAP_MORNING_RITUAL:
                    self.last_morning_date = today_str
                elif cap_name == CAP_NIGHT_RITUAL:
                    self.last_night_date = today_str
                item = decision.to_dict()
                if isinstance(decision.result, Mapping) and "message" in decision.result:
                    item["message"] = decision.result["message"]
                return [item]
        return []

    def record_user_reaction(self, engaged: bool) -> float:
        """透传用户互动/忽略反馈给 AdaptivePacer。"""
        try:
            if engaged:
                return float(self.pacer.record_engaged())
            return float(self.pacer.record_ignored())
        except Exception as exc:
            LOG.debug("[companion_bridge] 记录用户反馈失败: %s", exc)
            return float(getattr(self.pacer, "cooldown_multiplier", 1.0))
