# -*- coding: utf-8 -*-
"""companion_bridge.py — 存量主动陪伴链路桥接（纯 Python，零 Qt）。

早晚仪式 / 情绪惦记 / 里程碑 / 共时陪伴统一接入 CapabilityRouter + AdaptivePacer：
Tier 1 轻量关怀、硬门禁 + 冷却 + 每日上限、单次 tick 至多 1 条，异常严格隔离。
"""
from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Collection, Mapping
from typing import Any

from petcore.dialogue.topic_rescuer import build_rescue_topic, detect_awkward_silence
from petcore.life.companion_trigger import MediaCompanionTrigger, evaluate_watch_along_trigger
from petcore.memory import curiosity_engine
from petcore.proactive.adaptive_pacer import AdaptivePacer
from petcore.proactive.capability_router import (
    GUARD_KEYS,
    STATUS_EXECUTED,
    TIER_DIRECT,
    CapabilityRouter,
    CapabilitySpec,
)
from petcore.proactive.ritual_prompts import (
    CAP_KNOW_ME_QUIZ,
    CAP_TIME_CAPSULE,
    build_know_me_quiz_message,
    build_time_capsule_message,
    pick_due_capsule,
    pick_quiz_candidate,
)
from petcore.proactive.scene_automation import (
    build_morning_greeting,
    build_night_greeting,
    should_trigger_ritual,
)
from petcore.proactive.watch_along_companion import (
    CAP_WATCH_ALONG,
    build_watch_along_message,
)

LOG = logging.getLogger(__name__)

CAP_MORNING_RITUAL = "morning_ritual"
CAP_NIGHT_RITUAL = "night_ritual"
CAP_CARE_FOLLOWUP = "care_followup"
CAP_MILESTONE_GREETING = "milestone_greeting"
CAP_TOPIC_RESCUE = "topic_rescue"

RITUAL_CAPABILITIES = frozenset(
    {
        CAP_MORNING_RITUAL,
        CAP_NIGHT_RITUAL,
        CAP_MILESTONE_GREETING,
        CAP_TIME_CAPSULE,
    }
)

_OPEN_CARE_STATUSES = frozenset(("", "open", "pending", "active"))
_CARE_FOLLOWUP_COOLDOWN_SEC = 24 * 3600.0
_CARE_CATEGORY_PRIORITY = {"health": 0, "work": 1, "event": 2, "mood": 3}
_QUIZ_BLOCK_KEYS = (
    "quiet", "fullscreen", "is_fullscreen", "privacy_blocked", "boot_guard",
    "in_dnd", "dnd", "is_focus_mode", "focus_mode", "is_voice_call",
    "voice_call", "is_gaming", "gaming", "locked", "screen_locked",
    "is_locked", "user_typing",
)


def _quiz_guards_blocked(signals: Mapping[str, Any]) -> bool:
    return any(bool(signals.get(key)) for key in _QUIZ_BLOCK_KEYS)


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


def _care_item_key(item: Mapping[str, Any] | None) -> str:
    if not isinstance(item, Mapping):
        return ""
    raw_id = str(item.get("id") or "").strip()
    if raw_id:
        return f"id:{raw_id}"
    topic = " ".join(str(item.get("topic") or "").split())
    if not topic:
        return ""
    category = str(item.get("category") or "").strip().lower()
    return f"topic:{category}:{topic}"


def _pick_care_item(
    signals: Mapping[str, Any],
    app_dir: str,
    ts: float,
    cooldowns: Mapping[str, float] | None = None,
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
        key = _care_item_key(item)
        if cooldowns and key:
            try:
                until = float(cooldowns.get(key, 0.0) or 0.0)
            except (TypeError, ValueError):
                until = 0.0
            if until > ts:
                continue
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
            msg = f"顺嘴关心一下，之前提到的{topic}现在好点了吗？记得多休息哦～"
        elif category == "mood":
            msg = f"一直惦记着你之前说的{topic}，现在心情有轻松一点吗？我都在的～"
        else:
            msg = f"顺嘴问一句，之前提到的{topic}现在进展怎么样啦？别太累着自己哦～"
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
            msg = f"祝贺呀！今天是{title}纪念日，谢谢你一直陪在身边～" if title else "纪念日快乐呀！"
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
                msg = f"祝贺呀！今天迎来了{title}，感谢一路相伴～"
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
        self._state_path = (
            os.path.join(self.app_dir, "data", "state", "companion_bridge_state.json")
            if self.app_dir
            else ""
        )
        if pacer is not None:
            self.pacer = pacer
        elif router is not None and getattr(router, "pacer", None) is not None:
            self.pacer = router.pacer
        else:
            pacer_path = os.path.join(self.app_dir, "data", "memory", "adaptive_pacer.json")
            self.pacer = AdaptivePacer(pacer_path)
        if router is not None:
            self.router = router
        elif self.app_dir:
            router_state_path = os.path.join(
                self.app_dir, "data", "state", "capability_router_state.json"
            )
            self.router = CapabilityRouter(pacer=self.pacer, state_path=router_state_path)
        else:
            self.router = CapabilityRouter(pacer=self.pacer)
        self.last_morning_date: str = ""
        self.last_night_date: str = ""
        self._recent_rescue_day: str = ""
        self._recent_rescue_topics: list[str] = []
        self._recent_watch_titles: list[str] = []
        self._reminded_capsules_day: str = ""
        self._reminded_capsules: list[str] = []
        self._care_followup_cooldowns: dict[str, float] = {}
        self._media_trigger = MediaCompanionTrigger()
        self._load_state()
        self._register_capabilities()

    @staticmethod
    def _clean_str_list(value: Any, limit: int) -> list[str]:
        from petcore.proactive.companion_bridge_state import clean_str_list

        return clean_str_list(value, limit)

    def _load_state(self) -> None:
        from petcore.proactive.companion_bridge_state import load_bridge_state

        load_bridge_state(self)

    def _save_state(self) -> None:
        from petcore.proactive.companion_bridge_state import save_bridge_state

        save_bridge_state(self)

    def _sync_day(self, today_str: str) -> None:
        if not today_str:
            return
        changed = False
        if self._recent_rescue_day != today_str:
            self._recent_rescue_day = today_str
            self._recent_rescue_topics = []
            changed = True
        if self._reminded_capsules_day != today_str:
            self._reminded_capsules_day = today_str
            self._reminded_capsules = []
            changed = True
        if changed:
            self._save_state()

    def _build_rescue_topic_for_params(
        self,
        params: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        recent = list(self._recent_rescue_topics)
        extra_recent = params.get("recent_topics")
        if isinstance(extra_recent, (list, tuple)):
            recent.extend(str(x) for x in extra_recent if x)
        weather = params.get("weather_snap")
        signals = params.get("signals")
        return build_rescue_topic(
            self.app_dir,
            weather_snap=weather if isinstance(weather, Mapping) else None,
            signals=signals if isinstance(signals, Mapping) else None,
            recent_topics=recent,
            date_str=str(params.get("today_str") or ""),
            hour=params.get("hour") if isinstance(params.get("hour"), int) else None,
            allow_repeat=False,
        )

    def _topic_rescue_handler(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """生成冷场救场轻话题及 2–3 个短点击选项，绝不抛异常。"""
        try:
            topic = self._build_rescue_topic_for_params(params)
            if topic is None:
                return {"kind": CAP_TOPIC_RESCUE, "message": "", "skip": True}
            return {
                "kind": CAP_TOPIC_RESCUE,
                "message": topic["prompt_line"],
                "quick_options": list(topic["quick_options"]),
                "source": topic["source"],
                "topic_key": topic["topic_key"],
                "raw_fact": str(topic.get("raw_fact") or ""),
            }
        except Exception as exc:
            LOG.debug("[companion_bridge] 生成冷场救场话题异常: %s", exc)
            return {
                "kind": CAP_TOPIC_RESCUE,
                "message": "安安静静待着也挺舒服的，想聊点什么轻松的随时叫我呀～",
                "quick_options": ["随便聊聊", "听首歌吧", "先歇会儿"],
            }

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
            CapabilitySpec(
                name=CAP_TIME_CAPSULE,
                tier=TIER_DIRECT,
                description="到期时光胶囊轻提醒",
                handler=build_time_capsule_message,
                daily_limit=1,
                cooldown_sec=3600.0,
            ),
            CapabilitySpec(
                name=CAP_KNOW_ME_QUIZ,
                tier=TIER_DIRECT,
                description="了解你小问答轻互动",
                handler=build_know_me_quiz_message,
                daily_limit=curiosity_engine.MAX_DAILY_NUDGES,
                cooldown_sec=float(curiosity_engine.MIN_NUDGE_GAP_SEC),
            ),
            CapabilitySpec(
                name=CAP_WATCH_ALONG,
                tier=TIER_DIRECT,
                description="陪我看听共时轻陪伴",
                handler=build_watch_along_message,
                daily_limit=3,
                cooldown_sec=1800.0,
            ),
            CapabilitySpec(
                name=CAP_TOPIC_RESCUE,
                tier=TIER_DIRECT,
                description="冷场救场与轻话题带节奏",
                handler=self._topic_rescue_handler,
                daily_limit=3,
                cooldown_sec=1800.0,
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
        self._sync_day(today_str)

        milestone_hit = signals.get("milestone_hit")
        if milestone_hit:
            candidates.append((CAP_MILESTONE_GREETING, {"milestone_hit": milestone_hit}, today_str))

        due_capsule = pick_due_capsule(
            signals,
            self.app_dir,
            ts,
            skip_ids=set(self._reminded_capsules),
        )
        if due_capsule is not None:
            candidates.append((CAP_TIME_CAPSULE, due_capsule, today_str))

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

        care_item = _pick_care_item(
            signals,
            self.app_dir,
            ts,
            cooldowns=self._care_followup_cooldowns,
        )
        if care_item is not None:
            candidates.append((CAP_CARE_FOLLOWUP, care_item, today_str))

        if not _quiz_guards_blocked(signals) and curiosity_engine.can_trigger_nudge(
            self.app_dir, now=ts
        ):
            quiz_item = pick_quiz_candidate(signals, self.app_dir)
            if quiz_item is not None:
                candidates.append((CAP_KNOW_ME_QUIZ, quiz_item, today_str))

        watch_item = evaluate_watch_along_trigger(
            signals,
            mode=str(signals.get("watch_along_mode") or "light"),
            recent_titles=self._recent_watch_titles,
            trigger=self._media_trigger,
            now=ts,
        )
        if watch_item is not None:
            candidates.append((CAP_WATCH_ALONG, watch_item, today_str))

        if any(k in signals for k in ("recent_messages", "idle_sec", "proactive_ignored")):
            rescue_check = detect_awkward_silence(
                signals.get("recent_messages"),
                idle_sec=_safe_float(signals.get("idle_sec"), 0.0),
                idle_threshold_sec=_safe_float(signals.get("idle_threshold_sec"), 180.0),
                proactive_ignored=bool(signals.get("proactive_ignored", False)),
            )
            if rescue_check.get("needed"):
                rescue_params = {
                    "today_str": today_str,
                    "hour": hour,
                    "weather_snap": signals.get("weather_snap"),
                    "signals": signals,
                    "recent_topics": signals.get("recent_topics"),
                    "rescue_reason": rescue_check.get("reason", ""),
                }
                try:
                    prefetched = self._build_rescue_topic_for_params(rescue_params)
                except Exception as exc:
                    LOG.debug("[companion_bridge] 预检冷场救场话题异常: %s", exc)
                    prefetched = None
                if prefetched is not None:
                    candidates.append((CAP_TOPIC_RESCUE, rescue_params, today_str))
        return candidates

    def evaluate_proactive_tick(
        self,
        signals: dict[str, Any],
        *,
        now: float | None = None,
        allowed_capabilities: Collection[str] | None = None,
    ) -> list[dict[str, Any]]:
        """评估一次主动心跳，过硬门禁后按优先级至多触发 1 条主动消息。"""
        if not isinstance(signals, Mapping):
            LOG.debug("[companion_bridge] signals 非字典类型，跳过本次 tick: %r", type(signals).__name__)
            return []
        guard = _has_active_guard(signals)
        if guard:
            LOG.debug("[companion_bridge] 命中硬门禁 %s，跳过主动触发", guard)
            return []

        allowed: set[str] | None = None
        if allowed_capabilities is not None:
            allowed = {
                str(name).strip()
                for name in allowed_capabilities
                if str(name or "").strip()
            }

        ts = _resolve_now(now)
        context = {key: bool(signals.get(key)) for key in GUARD_KEYS}
        try:
            candidates = self._build_candidates(signals, ts)
        except Exception as exc:
            LOG.debug("[companion_bridge] 构建候选主动任务失败: %s", exc)
            return []
        if allowed is not None:
            candidates = [cand for cand in candidates if cand[0] in allowed]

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
            if decision.status != STATUS_EXECUTED:
                continue
            result = decision.result
            if isinstance(result, Mapping):
                if result.get("skip") is True:
                    continue
                if "message" in result and not str(result.get("message") or "").strip():
                    continue
            from petcore.proactive.companion_bridge_state import record_executed_capability

            record_executed_capability(
                self, cap_name, params, result, today_str, ts, _care_item_key
            )
            item = decision.to_dict()
            if isinstance(result, Mapping):
                if "message" in result:
                    item["message"] = result["message"]
                if "quick_options" in result:
                    item["quick_options"] = list(result["quick_options"])
                if "raw_fact" in result:
                    item["raw_fact"] = result["raw_fact"]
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
