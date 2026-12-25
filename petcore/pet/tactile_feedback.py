# -*- coding: utf-8 -*-
"""tactile_feedback.py — 桌宠触觉亲密记忆、分部位反应、物理手感与换装仪式感（纯 Python、零 Qt）。"""

from __future__ import annotations

import logging
import os
import random
import time
from typing import Any

from petcore import json_store
from petcore.dialogue.text_polish import clean_pet_text

LOG = logging.getLogger(__name__)

AFFINITY_REL_PATH = os.path.join("data", "memory", "tactile_affinity.json")
STAGE_GUARDED = "guarded"
STAGE_WARMING = "warming"
STAGE_CLOSE = "close"
VALID_STAGES: tuple[str, ...] = (STAGE_GUARDED, STAGE_WARMING, STAGE_CLOSE)

RAPID_POKE_WINDOW_SEC = 3.0
RAPID_POKE_THRESHOLD = 4
WALL_HIT_SPEED_THRESHOLD = 480.0
WALL_HIT_COOLDOWN_SEC = 2.8
OUTFIT_CEREMONY_COOLDOWN_SEC = 2.5

_HEAD_LINES: dict[str, tuple[str, ...]] = {
    STAGE_GUARDED: (
        "干嘛突然摸头，头发都要乱了",
        "手别乱放，也就给你顺这一会儿",
        "行了行了，摸两下差不多得了",
    ),
    STAGE_WARMING: (
        "嗯，力道还行，再多顺两下也行",
        "手倒是挺暖和的，随便你摸吧",
        "嘴上不说，其实被你摸头还挺解乏的",
    ),
    STAGE_CLOSE: (
        "往这边靠了点，正好方便你摸",
        "今天心情不错，头借你多揉一会儿",
        "呼，手别停，刚舒服起来呢",
    ),
}

_CHEEK_LINES: dict[str, tuple[str, ...]] = {
    STAGE_GUARDED: (
        "戳我脸干嘛，当橡皮泥捏呢",
        "别戳了，脸上又没藏开关",
        "干嘛呀，手欠是不是",
    ),
    STAGE_WARMING: (
        "别总戳脸啦，一会儿脸都红了",
        "哎呀轻轻的，戳一下还不够啊",
        "就知道逗我，脸都被你戳软了",
    ),
    STAGE_CLOSE: (
        "哼，故意戳我脸刷存在感对吧",
        "脸借你戳一下，下次得换我戳回来",
        "靠这么近戳我，当心我顺手蹭你一手",
    ),
}

_RAPID_POKE_LINES: dict[str, tuple[str, ...]] = {
    STAGE_GUARDED: (
        "停手，连戳这么多次真当没脾气啊",
        "再戳我要抱胸不理你了，说真的",
        "够了啊，鼠标快被你点冒烟了",
    ),
    STAGE_WARMING: (
        "喂喂停一下，脸都要被你戳扁了",
        "连点这么快干嘛，手不酸我都晕了",
        "好啦好啦听见了，别一直戳个不停",
    ),
    STAGE_CLOSE: (
        "哎呀别连着戳了，抱胸抗议三秒钟",
        "再戳一下我真把脸转过去了哦",
        "欺负上瘾了是吧，赶紧停手哄我",
    ),
}

_WALL_HIT_LINES: tuple[str, ...] = (
    "哎哟，撞到边上了",
    "咚一下，差点转晕",
    "轻点甩呀，边边挺硬的",
)

_OUTFIT_ADULT_LINES: tuple[str, ...] = (
    "换上「{label}」了，大号形态气场是不是稳多了",
    "这套「{label}」剪裁挺合身，站桌面上显精神",
    "切回成人版穿「{label}」，别光顾着看，夸一句",
)

_OUTFIT_CHIBI_LINES: tuple[str, ...] = (
    "套上「{label}」啦，小小一只缩在桌角刚好",
    "Q版配「{label}」挺利索，待会儿走动都不碍事",
    "换好「{label}」了，小团子模式看着顺眼吧",
)


def stage_for_score(score: float) -> str:
    """按亲密分值划分 3 档：guarded(<15) / warming(15-49) / close(>=50)。"""
    try:
        val = float(score)
    except (TypeError, ValueError):
        val = 0.0
    if val >= 50.0:
        return STAGE_CLOSE
    if val >= 15.0:
        return STAGE_WARMING
    return STAGE_GUARDED


def _clamp_score(value: Any) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return 0.0
    return round(max(0.0, min(100.0, num)), 2)


def _safe_int(value: Any) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _default_app_dir(pet: Any = None) -> str:
    if pet is not None:
        app = getattr(pet, "app", None)
        for attr in ("app_dir", "APP_DIR"):
            cand = getattr(app, attr, "") if app is not None else ""
            if isinstance(cand, str) and cand.strip():
                return cand.strip()
        cand = getattr(pet, "app_dir", "")
        if isinstance(cand, str) and cand.strip():
            return cand.strip()
    env_dir = (os.environ.get("DFY_APP_DIR") or "").strip()
    if env_dir:
        return env_dir
    try:
        from petcore import consts as _consts
        return str(getattr(_consts, "APP_DIR", "") or ".")
    except Exception as exc:
        LOG.debug("[tactile_feedback] 读取默认 APP_DIR 失败: %s", exc)
        return "."


class TactileAffinityStore:
    """互动亲密记忆持久化存储（<app_dir>/data/memory/tactile_affinity.json，原子写）。"""

    def __init__(self, app_dir: str | None = None):
        base = (app_dir or "").strip() or _default_app_dir()
        self.app_dir = os.path.abspath(base)
        self.path = os.path.join(self.app_dir, AFFINITY_REL_PATH)
        self._state: dict[str, Any] = self._default_state()
        self.load()

    @staticmethod
    def _default_state() -> dict[str, Any]:
        return {
            "pat_count": 0,
            "poke_count": 0,
            "rapid_poke_count": 0,
            "outfit_switches": 0,
            "last_ts": 0.0,
            "affinity_score": 0.0,
        }

    def load(self) -> dict[str, Any]:
        """从磁盘加载并清洗字段，坏文件时安全回落默认值。"""
        raw = json_store.load(self.path, None)
        state = self._default_state()
        if isinstance(raw, dict):
            state["pat_count"] = _safe_int(raw.get("pat_count", 0))
            state["poke_count"] = _safe_int(raw.get("poke_count", 0))
            state["rapid_poke_count"] = _safe_int(raw.get("rapid_poke_count", 0))
            state["outfit_switches"] = _safe_int(raw.get("outfit_switches", 0))
            state["last_ts"] = max(0.0, _safe_float(raw.get("last_ts", 0.0), 0.0))
            state["affinity_score"] = _clamp_score(raw.get("affinity_score", 0.0))
        self._state = state
        return self.snapshot()

    def save(self) -> bool:
        """原子写回磁盘，失败仅记日志不抛异常。"""
        ok = json_store.save(self.path, dict(self._state), indent=2)
        if not ok:
            LOG.warning("[tactile_feedback] 写入亲密记忆失败: %s", self.path)
        return ok

    @property
    def affinity_score(self) -> float:
        return float(self._state["affinity_score"])

    @property
    def stage(self) -> str:
        return stage_for_score(self._state["affinity_score"])

    def snapshot(self) -> dict[str, Any]:
        data = dict(self._state)
        data["stage"] = self.stage
        return data

    def record_pat(self, delta: float = 2.0, now: float | None = None) -> dict[str, Any]:
        ts = _safe_float(now, time.time()) if now is not None else time.time()
        self._state["pat_count"] = _safe_int(self._state.get("pat_count", 0)) + 1
        self._state["affinity_score"] = _clamp_score(self._state["affinity_score"] + max(0.0, float(delta)))
        self._state["last_ts"] = ts
        self.save()
        return self.snapshot()

    def record_poke(self, delta: float = 1.0, now: float | None = None) -> dict[str, Any]:
        ts = _safe_float(now, time.time()) if now is not None else time.time()
        self._state["poke_count"] = _safe_int(self._state.get("poke_count", 0)) + 1
        self._state["affinity_score"] = _clamp_score(self._state["affinity_score"] + max(0.0, float(delta)))
        self._state["last_ts"] = ts
        self.save()
        return self.snapshot()

    def record_rapid_poke(self, now: float | None = None) -> dict[str, Any]:
        """连点惹毛不扣分，但记录抗议次数。"""
        ts = _safe_float(now, time.time()) if now is not None else time.time()
        self._state["rapid_poke_count"] = _safe_int(self._state.get("rapid_poke_count", 0)) + 1
        self._state["last_ts"] = ts
        self.save()
        return self.snapshot()

    def record_outfit_switch(self, delta: float = 0.5, now: float | None = None) -> dict[str, Any]:
        ts = _safe_float(now, time.time()) if now is not None else time.time()
        self._state["outfit_switches"] = _safe_int(self._state.get("outfit_switches", 0)) + 1
        self._state["affinity_score"] = _clamp_score(self._state["affinity_score"] + max(0.0, float(delta)))
        self._state["last_ts"] = ts
        self.save()
        return self.snapshot()


def _normalize_part(part: str, rapid_count: int = 0) -> str:
    raw = str(part or "").strip().lower()
    if raw == "rapid_poke" or int(rapid_count or 0) >= RAPID_POKE_THRESHOLD:
        return "rapid_poke"
    if raw in ("head", "pat"):
        return "head"
    return "cheek"


def _normalize_stage(stage: str) -> str:
    s = str(stage or "").strip().lower()
    return s if s in VALID_STAGES else STAGE_WARMING


def _pick_clean_line(lines: tuple[str, ...], rng: random.Random | None = None) -> str:
    chooser = rng if rng is not None else random
    raw = chooser.choice(lines) if lines else ""
    return clean_pet_text(raw, max_chars=48)


def build_tactile_reaction(
    part: str,
    *,
    affinity_stage: str = STAGE_WARMING,
    rapid_count: int = 0,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """构建分部位触觉反应：返回 {action, particle, count, duration, line, squash}。"""
    norm_part = _normalize_part(part, rapid_count=rapid_count)
    stage = _normalize_stage(affinity_stage)

    if norm_part == "head":
        count_map = {STAGE_GUARDED: 3, STAGE_WARMING: 4, STAGE_CLOSE: 5}
        dur_map = {STAGE_GUARDED: 1.6, STAGE_WARMING: 1.9, STAGE_CLOSE: 2.2}
        return {
            "action": "pat",
            "particle": "heart",
            "count": count_map[stage],
            "duration": dur_map[stage],
            "line": _pick_clean_line(_HEAD_LINES[stage], rng=rng),
            "squash": True,
        }

    if norm_part == "rapid_poke":
        return {
            "action": "poke",
            "particle": "star",
            "count": 3,
            "duration": 1.6,
            "line": _pick_clean_line(_RAPID_POKE_LINES[stage], rng=rng),
            "squash": False,
        }

    # cheek
    action = "idle_shy2" if stage == STAGE_GUARDED else "blush_shy"
    particle = "star" if stage == STAGE_GUARDED else "heart"
    count = 2 if stage == STAGE_GUARDED else (3 if stage == STAGE_WARMING else 4)
    return {
        "action": action,
        "particle": particle,
        "count": count,
        "duration": 1.5 if stage == STAGE_GUARDED else 1.8,
        "line": _pick_clean_line(_CHEEK_LINES[stage], rng=rng),
        "squash": True,
    }


def _emit_particles(pet: Any, kind: str, count: int) -> bool:
    if not kind or count <= 0 or pet is None:
        return False
    try:
        emit_fn = getattr(pet, "emit_emotion_particles", None)
        if callable(emit_fn):
            emit_fn(kind, count=count)
            return True
        ps = getattr(pet, "_particles", None)
        if ps is not None and callable(getattr(ps, "emit", None)):
            w_fn = getattr(pet, "width", None)
            cx = float(w_fn()) * 0.5 if callable(w_fn) else 100.0
            ps.emit(kind, cx, 80.0, count=count)
            return True
    except Exception as exc:
        LOG.debug("[tactile_feedback] 发射粒子失败(%s): %s", kind, exc)
    return False


def _say_safe(pet: Any, line: str) -> bool:
    if not line or pet is None:
        return False
    try:
        say_fn = getattr(pet, "say", None)
        if callable(say_fn):
            say_fn(line)
            return True
    except Exception as exc:
        LOG.debug("[tactile_feedback] 播报气泡失败: %s", exc)
    return False


def _get_pet_store(pet: Any, app_dir: str | None = None) -> TactileAffinityStore:
    target_dir = (app_dir or "").strip() or _default_app_dir(pet)
    target_abs = os.path.abspath(target_dir)
    if pet is not None:
        cached = getattr(pet, "_tactile_affinity_store", None)
        if isinstance(cached, TactileAffinityStore) and cached.app_dir == target_abs:
            return cached
    store = TactileAffinityStore(target_abs)
    if pet is not None:
        try:
            pet._tactile_affinity_store = store
        except Exception as exc:
            LOG.debug("[tactile_feedback] 缓存 store 失败: %s", exc)
    return store


def track_rapid_poke(
    pet: Any,
    *,
    window_sec: float = RAPID_POKE_WINDOW_SEC,
    now: float | None = None,
) -> int:
    """记录一次戳击时间戳并返回窗口内的累计连点次数。"""
    if pet is None:
        return 0
    ts = _safe_float(now, time.time()) if now is not None else time.time()
    win = max(0.5, float(window_sec))
    try:
        raw = getattr(pet, "_tactile_poke_ts", None)
        stamps = [float(t) for t in raw if ts - float(t) <= win] if isinstance(raw, list) else []
        stamps.append(ts)
        pet._tactile_poke_ts = stamps
        return len(stamps)
    except Exception as exc:
        LOG.debug("[tactile_feedback] 记录连点计数失败: %s", exc)
        return 1


def handle_pet_tactile(
    pet: Any,
    *,
    part: str,
    rapid_count: int = 0,
    app_dir: str | None = None,
    override_line: str = "",
    now: float | None = None,
) -> dict[str, Any]:
    """统一执行分部位触摸反应：更新亲密记忆、播放动作与粒子并输出活人短句。"""
    if pet is None:
        return {"handled": False, "reason": "no_pet"}
    try:
        norm_part = _normalize_part(part, rapid_count=rapid_count)
        store = _get_pet_store(pet, app_dir=app_dir)
        if norm_part == "rapid_poke":
            snap = store.record_rapid_poke(now=now)
        elif norm_part == "head":
            snap = store.record_pat(now=now)
        else:
            snap = store.record_poke(now=now)

        reaction = build_tactile_reaction(
            norm_part,
            affinity_stage=snap["stage"],
            rapid_count=rapid_count,
        )
        play_temp = getattr(pet, "_play_temp", None)
        if callable(play_temp):
            try:
                play_temp(
                    reaction["action"],
                    total=reaction["duration"],
                    squash=reaction["squash"],
                )
            except TypeError:
                play_temp(reaction["action"], total=reaction["duration"])
            except Exception as exc:
                LOG.debug("[tactile_feedback] 播放触摸动作失败: %s", exc)

        emitted = _emit_particles(pet, reaction["particle"], int(reaction["count"]))
        final_line = clean_pet_text(override_line, max_chars=48) if override_line else reaction["line"]
        spoken = _say_safe(pet, final_line)
        return {
            "handled": True,
            "part": norm_part,
            "stage": snap["stage"],
            "affinity_score": snap["affinity_score"],
            "reaction": reaction,
            "particle_emitted": emitted,
            "spoken": spoken,
            "line": final_line,
        }
    except Exception as exc:
        LOG.warning("[tactile_feedback] 处理触摸反馈异常: %s", exc)
        return {"handled": False, "reason": "error"}


def apply_physics_feel(
    pet: Any,
    event: str,
    *,
    speed: float = 0.0,
    now: float | None = None,
) -> dict[str, Any]:
    """拖拽/落地/撞边物理手感增强（纯附加视觉参数，不改核心物理方程）。"""
    if pet is None:
        return {"applied": False, "event": str(event or ""), "reason": "no_pet"}
    ev = str(event or "").strip().lower()
    ts = _safe_float(now, time.time()) if now is not None else time.time()
    spd = abs(_safe_float(speed, 0.0))

    try:
        if ev == "lift":
            sway = {
                "active": True,
                "started_at": ts,
                "phase": 0.0,
                "amp_deg": 4.5,
                "freq": 5.2,
            }
            pet._lift_sway = sway
            return {"applied": True, "event": "lift", "sway": dict(sway)}

        if ev == "land":
            strength = min(1.0, max(0.18, spd / 1400.0)) if spd > 0.0 else 0.22
            squash_x = round(0.18 * strength, 4)
            squash_y = round(-0.22 * strength, 4)
            squash_t = round(min(1.0, 0.35 + 0.65 * strength), 4)
            pet._squash = (squash_x, squash_y)
            pet._squash_t = squash_t
            lift = getattr(pet, "_lift_sway", None)
            if isinstance(lift, dict):
                lift["active"] = False
            anim_fn = getattr(pet, "_anim_enabled", None)
            anim_ok = True if not callable(anim_fn) else bool(anim_fn())
            if anim_ok and hasattr(pet, "squash_t"):
                cur_sq = _safe_float(getattr(pet, "squash_t", 0.0), 0.0)
                pet.squash_t = max(cur_sq, round(squash_t * 2.0, 3))
            return {
                "applied": True,
                "event": "land",
                "speed": spd,
                "squash_x": squash_x,
                "squash_y": squash_y,
                "squash_t": squash_t,
            }

        if ev == "wall_hit":
            if spd < WALL_HIT_SPEED_THRESHOLD:
                return {"applied": False, "event": "wall_hit", "reason": "below_threshold"}
            last_ts = _safe_float(getattr(pet, "_wall_hit_last_ts", 0.0), 0.0)
            if last_ts > 0.0 and (ts - last_ts) < WALL_HIT_COOLDOWN_SEC:
                return {"applied": False, "event": "wall_hit", "reason": "cooldown"}
            pet._wall_hit_last_ts = ts
            emitted = _emit_particles(pet, "star", 3)
            line = _pick_clean_line(_WALL_HIT_LINES)
            spoken = _say_safe(pet, line)
            return {
                "applied": True,
                "event": "wall_hit",
                "speed": spd,
                "particle": "star" if emitted else "",
                "count": 3 if emitted else 0,
                "line": line,
                "spoken": spoken,
            }

        return {"applied": False, "event": ev, "reason": "unknown_event"}
    except Exception as exc:
        LOG.warning("[tactile_feedback] 物理手感反馈异常(%s): %s", ev, exc)
        return {"applied": False, "event": ev, "reason": "error"}


def trigger_outfit_ceremony(
    pet: Any,
    outfit_id: str,
    *,
    form: str = "",
    label: str = "",
    app_dir: str | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """换装 / 切形态仪式感：闪光粒子 + 贴合形态与套装名的活人短句 + 冷却防刷屏。"""
    if pet is None:
        return {"triggered": False, "reason": "no_pet"}
    oid = str(outfit_id or "").strip() or "default"
    raw_form = str(form or "").strip().lower()
    norm_form = "adult" if (raw_form == "adult" or oid.lower().startswith("adult")) else "chibi"
    display_label = str(label or "").strip() or oid
    ts = _safe_float(now, time.time()) if now is not None else time.time()

    try:
        last_ts = _safe_float(getattr(pet, "_outfit_ceremony_last_ts", 0.0), 0.0)
        if last_ts > 0.0 and (ts - last_ts) < OUTFIT_CEREMONY_COOLDOWN_SEC:
            return {
                "triggered": False,
                "reason": "cooldown",
                "outfit_id": oid,
                "form": norm_form,
            }
        pet._outfit_ceremony_last_ts = ts
        emitted = _emit_particles(pet, "star", 4)
        pool = _OUTFIT_ADULT_LINES if norm_form == "adult" else _OUTFIT_CHIBI_LINES
        line = clean_pet_text(random.choice(pool).format(label=display_label), max_chars=52)
        spoken = _say_safe(pet, line)
        switches = 0
        try:
            store = _get_pet_store(pet, app_dir=app_dir)
            snap = store.record_outfit_switch(now=ts)
            switches = int(snap.get("outfit_switches", 0))
        except Exception as exc:
            LOG.debug("[tactile_feedback] 记录换装次数失败: %s", exc)
        return {
            "triggered": True,
            "outfit_id": oid,
            "form": norm_form,
            "label": display_label,
            "particle": "star" if emitted else "",
            "count": 4 if emitted else 0,
            "line": line,
            "spoken": spoken,
            "outfit_switches": switches,
        }
    except Exception as exc:
        LOG.warning("[tactile_feedback] 换装仪式感异常: %s", exc)
        return {"triggered": False, "reason": "error", "outfit_id": oid, "form": norm_form}
