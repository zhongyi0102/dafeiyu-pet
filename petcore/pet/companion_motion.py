# -*- coding: utf-8 -*-
"""companion_motion.py — 文字 × 桌宠本体动作 + 粒子双层联动（纯 Python、零 Qt）。

1. 事件瞬间动作 + 粒子联动：将主动陪伴能力事件映射为真实动作与轻量粒子特效。
2. 常态生活线情绪权重微调：按 DailyLivingEngine.weather_season_mood 温和调节待机动作权重。
"""

from __future__ import annotations

from datetime import datetime
import logging
import os
from typing import Any

LOG = logging.getLogger(__name__)

VALID_PARTICLE_KINDS: frozenset[str] = frozenset({"heart", "star", "note", "zzz"})

# 经 assets/data/actions.json 校验的真实动作名子集（供无 _pet_runtime 的测试宿主兜底）
REAL_ACTION_NAMES: frozenset[str] = frozenset({
    "blush_shy", "hop", "idle_360", "idle_balloon", "idle_breath", "idle_bubble",
    "idle_cat", "idle_dance", "idle_gift", "idle_hum", "idle_kite", "idle_lie",
    "idle_look", "idle_music", "idle_play", "idle_record", "idle_rubeye",
    "idle_shy2", "idle_sleep", "idle_snack", "idle_stretch", "idle_wake",
    "idle_yawn", "listen_headphones", "play_handheld", "walk", "work_think",
})

# 会打断趴窗姿态的移动/大幅度动作
PERCH_DISRUPTIVE_ACTIONS: frozenset[str] = frozenset({
    "hop", "walk", "idle_run", "idle_dance", "idle_play", "idle_360",
    "idle_kick", "idle_juggle", "idle_swing", "idle_lie", "idle_sleep",
    "idle_squat", "idle_stretch",
})

# 主动陪伴能力 / 事件 → 候选真实动作 + 轻量粒子 + 持续时长（1.0–2.2s）
COMPANION_MOTION_MAP: dict[str, dict[str, Any]] = {
    "morning_ritual": {
        "actions": ("idle_wake", "idle_stretch", "hop", "idle_breath"),
        "particle": "star",
        "count": 3,
        "duration": 1.8,
    },
    "night_ritual": {
        "actions": ("idle_yawn", "idle_rubeye", "idle_sleep", "idle_lie"),
        "particle": "zzz",
        "count": 2,
        "duration": 2.0,
    },
    "care_followup": {
        "actions": ("blush_shy", "idle_shy2", "idle_look", "idle_breath"),
        "particle": "heart",
        "count": 3,
        "duration": 1.6,
    },
    "milestone_greeting": {
        "actions": ("hop", "idle_dance", "idle_play", "idle_360"),
        "particle": "star",
        "count": 4,
        "duration": 2.0,
    },
    "time_capsule": {
        "actions": ("idle_gift", "idle_record", "blush_shy", "idle_look"),
        "particle": "star",
        "count": 3,
        "duration": 1.9,
    },
    "know_me_quiz": {
        "actions": ("idle_look", "work_think", "idle_play", "idle_breath"),
        "particle": "star",
        "count": 2,
        "duration": 1.5,
    },
    "watch_along:music": {
        "actions": ("listen_headphones", "idle_music", "idle_hum", "idle_dance"),
        "particle": "note",
        "count": 3,
        "duration": 2.0,
    },
    "watch_along:video": {
        "actions": ("idle_look", "idle_snack", "play_handheld", "idle_breath"),
        "particle": "star",
        "count": 2,
        "duration": 1.6,
    },
    "watch_along:reading": {
        "actions": ("work_think", "idle_look", "idle_breath"),
        "particle": "star",
        "count": 2,
        "duration": 1.5,
    },
    "watch_along": {
        "actions": ("idle_look", "idle_hum", "idle_breath"),
        "particle": "star",
        "count": 2,
        "duration": 1.6,
    },
    "topic_rescue": {
        "actions": ("idle_look", "hop", "idle_play", "idle_breath"),
        "particle": "heart",
        "count": 2,
        "duration": 1.4,
    },
    "music_changed": {
        "actions": ("listen_headphones", "idle_music", "idle_hum", "idle_dance"),
        "particle": "note",
        "count": 3,
        "duration": 1.8,
    },
}

_LAZY_ACTIONS: tuple[str, ...] = (
    "idle_yawn", "idle_rubeye", "idle_sleep", "idle_lie",
    "idle_breath", "idle_hum", "listen_headphones", "idle_cat",
)
_LIVELY_ACTIONS: tuple[str, ...] = (
    "hop", "walk", "idle_play", "idle_dance", "idle_stretch",
    "idle_wake", "idle_bubble", "idle_balloon", "idle_kite", "idle_music",
)

_BIAS_MIN = 0.85
_BIAS_MAX = 1.25
_MAX_CACHE_SIZE = 64
_MOOD_BIAS_CACHE: dict[tuple[str, str, str, int], dict[str, float]] = {}


def clear_daily_living_bias_cache() -> None:
    """清空生活线情绪权重缓存（测试或手动刷新使用）。"""
    _MOOD_BIAS_CACHE.clear()


def _resolve_motion_spec(kind: str, media_kind: str = "") -> tuple[str, dict[str, Any] | None]:
    norm_kind = str(kind or "").strip().lower()
    norm_media = str(media_kind or "").strip().lower()
    if norm_kind == "watch_along" and norm_media:
        sub_key = f"watch_along:{norm_media}"
        if sub_key in COMPANION_MOTION_MAP:
            return sub_key, COMPANION_MOTION_MAP[sub_key]
    return norm_kind, COMPANION_MOTION_MAP.get(norm_kind)


def _supported_actions_of(pet: Any) -> tuple[set[str], dict[str, Any]]:
    rt = getattr(pet, "_pet_runtime", None)
    if isinstance(rt, dict) and isinstance(rt.get("ACTIONS"), dict):
        actions_map = rt["ACTIONS"]
        return set(actions_map.keys()), actions_map
    raw_actions = getattr(pet, "actions", None)
    if isinstance(raw_actions, dict):
        return set(raw_actions.keys()), raw_actions
    if isinstance(raw_actions, (set, frozenset, list, tuple)):
        return {str(x) for x in raw_actions}, {}
    return set(REAL_ACTION_NAMES), {}


def _is_perch_disruptive(action_name: str, actions_map: dict[str, Any]) -> bool:
    if action_name in PERCH_DISRUPTIVE_ACTIONS:
        return True
    spec = actions_map.get(action_name)
    if isinstance(spec, dict) and spec.get("moves"):
        return True
    return False


def _emit_pet_particles(pet: Any, particle: str, count: int) -> bool:
    if particle not in VALID_PARTICLE_KINDS or count <= 0:
        return False
    try:
        emit_fn = getattr(pet, "emit_emotion_particles", None)
        if callable(emit_fn):
            emit_fn(particle, count=count)
            return True
        spawn_fn = getattr(pet, "spawn_particles", None)
        if callable(spawn_fn):
            spawn_fn(particle, count=count)
            return True
        add_fn = getattr(pet, "add_particle", None)
        if callable(add_fn):
            for _ in range(count):
                add_fn(particle)
            return True
        ps = getattr(pet, "_particles", None)
        if ps is not None and callable(getattr(ps, "emit", None)):
            width_fn = getattr(pet, "width", None)
            cx = float(width_fn()) * 0.5 if callable(width_fn) else 100.0
            cy = 80.0
            ps.emit(particle, cx, cy, count=count)
            return True
    except Exception as exc:
        LOG.debug("[companion_motion] 触发轻量粒子失败: %s", exc)
    return False


def trigger_companion_motion(
    pet: Any,
    kind: str,
    *,
    media_kind: str = "",
    in_dnd: bool = False,
) -> dict[str, Any]:
    """根据主动陪伴事件类型安全触发桌宠临时动作与轻量粒子特效。"""
    if pet is None:
        return {"played": False, "reason": "no_pet"}
    if in_dnd:
        return {"played": False, "reason": "in_dnd"}
    if bool(getattr(pet, "dragging", False)):
        return {"played": False, "reason": "dragging"}
    anim_fn = getattr(pet, "_anim_enabled", None)
    if callable(anim_fn):
        try:
            if not anim_fn():
                return {"played": False, "reason": "anim_disabled"}
        except Exception as exc:
            LOG.debug("[companion_motion] 检查 _anim_enabled 失败: %s", exc)
            return {"played": False, "reason": "anim_check_error"}

    resolved_key, spec = _resolve_motion_spec(kind, media_kind)
    if spec is None:
        return {"played": False, "reason": "unknown_kind", "kind": resolved_key}

    supported, actions_map = _supported_actions_of(pet)
    perch_active = bool(getattr(pet, "_perch_active", False))
    still_perch = False
    try:
        from petcore.pet.perch_still import is_still_perch_active
        still_perch = is_still_perch_active(pet)
    except Exception as exc:
        LOG.debug("[companion_motion] 检查协同静陪态失败: %s", exc)

    filter_perch = perch_active and not still_perch

    chosen = ""
    blocked_by_perch = False
    for cand in spec.get("actions") or ():
        if cand not in supported:
            continue
        if filter_perch and _is_perch_disruptive(cand, actions_map):
            blocked_by_perch = True
            continue
        chosen = cand
        break

    if not chosen:
        if filter_perch and blocked_by_perch:
            return {"played": False, "reason": "perch_active", "kind": resolved_key}
        if "idle_breath" in supported and not filter_perch:
            chosen = "idle_breath"
        else:
            return {"played": False, "reason": "no_supported_action", "kind": resolved_key}

    duration = max(1.0, min(2.2, float(spec.get("duration", 1.6))))
    play_temp = getattr(pet, "_play_temp", None)
    if not callable(play_temp):
        return {"played": False, "reason": "no_play_temp", "kind": resolved_key}
    if bool(getattr(pet, "_still_perch_ghost", False)):
        try:
            from petcore.pet.perch_still import restore_still_perch_opacity
            restore_still_perch_opacity(pet)
        except Exception as exc:
            LOG.debug("[companion_motion] 恢复静陪不透明度失败: %s", exc)
    try:
        play_temp(chosen, total=duration)
    except Exception as exc:
        LOG.debug("[companion_motion] 调用 _play_temp(%s) 失败: %s", chosen, exc)
        return {"played": False, "reason": "play_error", "kind": resolved_key}

    particle = str(spec.get("particle") or "")
    count = max(0, min(4, int(spec.get("count", 0))))
    emitted = _emit_pet_particles(pet, particle, count)
    return {
        "played": True,
        "reason": "ok",
        "kind": resolved_key,
        "action": chosen,
        "duration": duration,
        "particle": particle if emitted else "",
        "particle_count": count if emitted else 0,
    }


def _extract_weather_text(weather_snap: Any) -> str:
    if isinstance(weather_snap, str):
        return weather_snap.strip()
    if not isinstance(weather_snap, dict):
        return ""
    snap = weather_snap.get("snapshot") if isinstance(weather_snap.get("snapshot"), dict) else weather_snap
    parts = [
        str(snap.get(k) or "").strip()
        for k in ("description", "weather", "text", "condition")
    ]
    text = " ".join(p for p in parts if p)
    temp = snap.get("temp") if snap.get("temp") is not None else snap.get("temperature")
    if temp is not None and str(temp).strip():
        text = f"{text} {temp}°C".strip()
    return text


def _clamp_bias(value: float) -> float:
    return round(max(_BIAS_MIN, min(_BIAS_MAX, float(value))), 3)


def _mood_text_to_bias(mood_text: str, weather_text: str, hour: int) -> dict[str, float]:
    combined = f"{mood_text} {weather_text}"
    lazy_mul = 1.0
    lively_mul = 1.0

    is_rainy_or_cozy = any(
        k in combined
        for k in ("雨", "雷", "雪", "灰蒙蒙", "没睡醒", "犯困", "疲惫", "缩在屋里", "夜深", "放轻", "发懵")
    )
    is_sunny_or_festive = any(
        k in combined
        for k in ("晴", "太阳", "阳光", "暖烘烘", "春节", "红灯笼", "热闹", "新年", "圣诞", "六一", "甜味", "舒服", "长假")
    )

    if is_rainy_or_cozy or hour >= 23 or hour < 5:
        lazy_mul *= 1.20
        lively_mul *= 0.90
    elif is_sunny_or_festive:
        lively_mul *= 1.20
        lazy_mul *= 0.92
    elif 6 <= hour <= 10:
        lively_mul *= 1.15
        lazy_mul *= 0.95

    out: dict[str, float] = {}
    if lazy_mul != 1.0:
        val = _clamp_bias(lazy_mul)
        for act in _LAZY_ACTIONS:
            out[act] = val
    if lively_mul != 1.0:
        val = _clamp_bias(lively_mul)
        for act in _LIVELY_ACTIONS:
            out[act] = val
    return out


def daily_living_action_bias(
    app_dir: str,
    *,
    weather_snap: Any = None,
    date_str: str = "",
    hour: int | None = None,
) -> dict[str, float]:
    """读取生活线天气/时节情绪，返回温和动作倍率微调表（范围 [0.85, 1.25]，带内存缓存）。"""
    now = datetime.now()
    day = (date_str or "").strip()[:10] or now.strftime("%Y-%m-%d")
    resolved_hour = now.hour if hour is None else max(0, min(23, int(hour)))
    weather_text = _extract_weather_text(weather_snap)
    norm_dir = os.path.abspath(app_dir) if app_dir else ""
    cache_key = (norm_dir, weather_text, day, resolved_hour)

    cached = _MOOD_BIAS_CACHE.get(cache_key)
    if cached is not None:
        return dict(cached)

    mood_text = ""
    try:
        from petcore.life.daily_living import DailyLivingEngine
        engine = DailyLivingEngine(norm_dir or os.getcwd())
        mood_text = str(
            engine.weather_season_mood(
                weather_text=weather_text,
                date_str=day,
                hour=resolved_hour,
            )
            or ""
        )
    except Exception as exc:
        LOG.debug("[companion_motion] 读取 DailyLivingEngine 情绪失败: %s", exc)
        return {}

    bias = _mood_text_to_bias(mood_text, weather_text, resolved_hour)
    if len(_MOOD_BIAS_CACHE) >= _MAX_CACHE_SIZE:
        _MOOD_BIAS_CACHE.clear()
    _MOOD_BIAS_CACHE[cache_key] = dict(bias)
    return bias
