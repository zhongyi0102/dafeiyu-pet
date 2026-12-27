"""companion_bridge_state.py — CompanionProactiveBridge 状态持久化与执行记账（零 Qt）。"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from petcore import json_store
from petcore.memory import curiosity_engine

LOG = logging.getLogger(__name__)
CARE_FOLLOWUP_COOLDOWN_SEC = 24.0 * 3600.0


def clean_str_list(value: Any, limit: int) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    out: list[str] = []
    for item in value:
        text = str(item or "").strip()
        if text and text not in out:
            out.append(text)
    return out[-limit:]


def load_bridge_state(bridge: Any) -> None:
    if not bridge._state_path:
        return
    data = json_store.load(bridge._state_path, {})
    if not isinstance(data, Mapping):
        return
    bridge.last_morning_date = str(data.get("last_morning_date") or "").strip()
    bridge.last_night_date = str(data.get("last_night_date") or "").strip()
    bridge._recent_rescue_day = str(data.get("recent_rescue_day") or "").strip()
    bridge._recent_rescue_topics = clean_str_list(data.get("recent_rescue_topics"), 10)
    bridge._recent_watch_titles = clean_str_list(data.get("recent_watch_titles"), 16)
    bridge._reminded_capsules_day = str(data.get("reminded_capsules_day") or "").strip()
    bridge._reminded_capsules = clean_str_list(data.get("reminded_capsules"), 50)
    raw_cd = data.get("care_followup_cooldowns")
    if isinstance(raw_cd, Mapping):
        cooldowns: dict[str, float] = {}
        for key, value in raw_cd.items():
            k = str(key or "").strip()
            if not k:
                continue
            try:
                expire = float(value)
            except (TypeError, ValueError):
                continue
            if expire > 0.0:
                cooldowns[k] = expire
        bridge._care_followup_cooldowns = cooldowns


def save_bridge_state(bridge: Any) -> None:
    if not bridge._state_path:
        return
    payload = {
        "last_morning_date": bridge.last_morning_date,
        "last_night_date": bridge.last_night_date,
        "recent_rescue_day": bridge._recent_rescue_day,
        "recent_rescue_topics": list(bridge._recent_rescue_topics),
        "recent_watch_titles": list(bridge._recent_watch_titles),
        "reminded_capsules_day": bridge._reminded_capsules_day,
        "reminded_capsules": list(bridge._reminded_capsules),
        "care_followup_cooldowns": dict(bridge._care_followup_cooldowns),
    }
    if not json_store.save(bridge._state_path, payload):
        LOG.debug("[companion_bridge] 持久化桥接状态失败: %s", bridge._state_path)


def record_executed_capability(
    bridge: Any,
    cap_name: str,
    params: Mapping[str, Any],
    result: Any,
    today_str: str,
    ts: float,
    care_item_key_fn: Any,
) -> None:
    if cap_name == "morning_ritual":
        bridge.last_morning_date = today_str
        bridge._save_state()
    elif cap_name == "night_ritual":
        bridge.last_night_date = today_str
        bridge._save_state()
    elif cap_name == "time_capsule":
        cid = str(result.get("capsule_id") or "").strip() if isinstance(result, Mapping) else ""
        if not cid:
            for key in ("id", "capsule_id", "title"):
                cid = str(params.get(key) or "").strip()
                if cid:
                    break
        if cid and cid not in bridge._reminded_capsules:
            bridge._reminded_capsules = (bridge._reminded_capsules + [cid])[-50:]
        bridge._save_state()
    elif cap_name == "care_followup":
        key = care_item_key_fn(params)
        if key:
            bridge._care_followup_cooldowns[key] = ts + CARE_FOLLOWUP_COOLDOWN_SEC
        bridge._care_followup_cooldowns = {
            k: v for k, v in bridge._care_followup_cooldowns.items() if v > ts
        }
        bridge._save_state()
    elif cap_name == "know_me_quiz":
        qid = str(params.get("id") or "")
        if isinstance(result, Mapping):
            qid = str(result.get("question_id") or qid)
        curiosity_engine.record_nudge_triggered(bridge.app_dir, slot_id=qid, now=ts)
    elif cap_name == "watch_along" and isinstance(result, Mapping):
        w_title = str(result.get("title") or "").strip()
        if w_title:
            bridge._recent_watch_titles = (bridge._recent_watch_titles + [w_title])[-16:]
            bridge._save_state()
    elif cap_name == "topic_rescue" and isinstance(result, Mapping):
        t_key = str(result.get("topic_key") or "").strip()
        if t_key:
            bridge._recent_rescue_topics = (bridge._recent_rescue_topics + [t_key])[-10:]
            bridge._save_state()
