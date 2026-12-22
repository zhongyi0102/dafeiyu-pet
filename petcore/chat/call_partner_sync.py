# -*- coding: utf-8 -*-
"""call_partner_sync.py — Partner ↔ 语音通话双向同步层（纯 Python，零 Qt 依赖）。

职责：
  1. 通话前/中：按当前好感度区间（cold / normal / clingy）生成自然的开场副标题与
     用户侧动态风格提示（绝不触碰静态 system 提示词前缀缓存）。
  2. 通话挂断后：将通话轮次与时长温和同步回 Partner 体系——
     - 好感度（turns >= 3）：调用 care.note_interaction / note_acknowledged_aff（严守每日上限）；
     - 冲动引擎（turns >= 1）：通知 on_user_spoke / on_self_spoke，长通话（>=3 轮）进一步缓释
       miss / social，避免刚挂电话就弹出主动搭话；
     - 自我反思（turns >= 4）：仅在 features.self_reflect 开启、非测试态（或显式允许）、
       后台无运行中反思且满足冷却间隔时触发 pet._self_start_reflect()（遵循 A18，永不触碰宪法）；
     - 纪要落盘：将 13C 生成的「📞 通话纪要」静默写入聊天时间线（不触发 TTS）。
"""
from __future__ import annotations

import logging
import os
import time

from petcore.consts import log

VALID_TIERS = ("cold", "normal", "clingy")
CALL_REFLECT_MIN_GAP = 3600

_LOW_MOOD_KEYWORDS = ("低落", "难过", "疲惫", "累", "焦虑", "委屈", "郁闷", "sad", "tired", "anxious")
_HIGH_MOOD_KEYWORDS = ("开心", "兴奋", "轻快", "惊喜", "高兴", "happy", "excited", "playful")

_GREETINGS_DAY = {
    "cold": "我在听，有事直接说就好",
    "normal": "喂，我在呢，随时开口聊",
    "clingy": "终于打给我啦，我在听呢~",
}

_GREETINGS_NIGHT = {
    "cold": "夜深了，有事慢慢说，我在听",
    "normal": "这么晚还没睡呀，随时跟我说",
    "clingy": "夜深啦，我就守在耳边陪你聊",
}

_GREETINGS_LOW_MOOD = {
    "cold": "听起来有点累，慢慢说就好",
    "normal": "别硬撑啦，我在听，想说啥都行",
    "clingy": "刚听你有点累，靠过来慢慢跟我说",
}

_GREETINGS_HIGH_MOOD = {
    "cold": "听起来心情不错，有啥想聊的",
    "normal": "心情不错呀，快跟我说说",
    "clingy": "听你这么开心我也跟着乐，快说~",
}

_TURN_HINTS = {
    "cold": "[当前关系温度: 偏生疏，说话保持温和克制、自然礼貌，不过度黏人越界]",
    "normal": "[当前关系温度: 熟悉，说话自然亲近，像熟人轻松闲聊]",
    "clingy": "[当前关系温度: 很亲密，说话亲昵黏人，带点自然撒娇和默契]",
}


def _normalize_tier(tier: str) -> str:
    t = str(tier or "").strip().lower()
    return t if t in VALID_TIERS else "normal"


def get_affection_tier(win) -> str:
    """安全读取 win.pet._care.affection_tier()，缺失或异常时回落 'normal'。"""
    if win is None:
        return "normal"
    try:
        pet = getattr(win, "pet", None)
        care = getattr(pet, "_care", None) if pet is not None else None
        fn = getattr(care, "affection_tier", None) if care is not None else None
        if callable(fn):
            return _normalize_tier(fn())
    except Exception as ex:
        log("[通话同步] 读取好感度区间失败: %s" % ex, logging.DEBUG)
    return "normal"


def build_partner_call_greeting(
    tier: str,
    *,
    is_night: bool = False,
    recent_mood: str = "",
) -> str:
    """按好感度区间、时段与近期情绪生成自然口语化的通话副标题。"""
    t = _normalize_tier(tier)
    mood = str(recent_mood or "").strip()
    if mood:
        low = mood.lower()
        if any(k in low for k in _LOW_MOOD_KEYWORDS):
            return _GREETINGS_LOW_MOOD[t]
        if any(k in low for k in _HIGH_MOOD_KEYWORDS):
            return _GREETINGS_HIGH_MOOD[t]
    if is_night:
        return _GREETINGS_NIGHT[t]
    return _GREETINGS_DAY[t]


def build_partner_turn_hint(tier: str, *, turns: int = 0) -> str:
    """生成 1 行用户侧关系温度提示，拼入 build_call_turn_hint（不改 system 前缀）。"""
    t = _normalize_tier(tier)
    base = _TURN_HINTS[t]
    if int(turns or 0) >= 6:
        return base[:-1] + "，已聊多轮可顺着上下文自然接话]"
    return base


def _resolve_needs_engine(pet):
    """安全解析宿主上的 NeedsEngine（兼容 _pro_needs_engine / _needs / _needs_engine / _pro_needs()）。"""
    if pet is None:
        return None
    for attr in ("_pro_needs_engine", "_needs", "_needs_engine"):
        eng = getattr(pet, attr, None)
        if eng is not None:
            return eng
    getter = getattr(pet, "_pro_needs", None)
    if callable(getter):
        try:
            return getter()
        except Exception as ex:
            log("[通话同步] 获取冲动引擎失败: %s" % ex, logging.DEBUG)
    return None


def _sync_affection(pet, now: float) -> bool:
    """长通话（>=3 轮）温和记录互动与关怀回应好感，严守每日上限。"""
    care = getattr(pet, "_care", None) if pet is not None else None
    if care is None:
        return False
    updated = False
    try:
        before = getattr(care, "affection", None)
        has_cap = hasattr(care, "aff_gain_today") and hasattr(care, "AFF_GAIN_CHAT_DAILY_MAX")
        under_cap = (
            int(getattr(care, "aff_gain_today", 0)) < int(getattr(care, "AFF_GAIN_CHAT_DAILY_MAX", 10))
            if has_cap else True
        )
        note_fn = getattr(care, "note_interaction", None)
        if callable(note_fn):
            note_fn(now)
            updated = True
        ack_fn = getattr(care, "note_acknowledged_aff", None)
        if callable(ack_fn) and under_cap:
            ack_fn(now)
            updated = True
        if has_cap and not under_cap and before == getattr(care, "affection", before):
            return False
    except Exception as ex:
        log("[通话同步] 同步好感度失败: %s" % ex, logging.DEBUG)
        return False
    return updated


def _sync_needs(pet, turns: int, now: float) -> bool:
    """通知冲动引擎本轮通话互动，长通话（>=3 轮）进一步缓释 miss/social。"""
    needs = _resolve_needs_engine(pet)
    if needs is None:
        return False
    try:
        user_fn = getattr(needs, "on_user_spoke", None)
        if callable(user_fn):
            user_fn(now)
        self_fn = getattr(needs, "on_self_spoke", None)
        if callable(self_fn):
            self_fn(now)
        if turns >= 3:
            for attr in ("miss", "social"):
                if hasattr(needs, attr):
                    val = float(getattr(needs, attr, 0.0) or 0.0)
                    setattr(needs, attr, max(0.0, min(1.0, val * 0.3)))
        cfg = getattr(pet, "cfg", None)
        snap_fn = getattr(needs, "snapshot", None)
        if isinstance(cfg, dict) and callable(snap_fn):
            cfg["proactive_needs"] = snap_fn()
        return True
    except Exception as ex:
        log("[通话同步] 同步冲动引擎失败: %s" % ex, logging.DEBUG)
        return False


def _maybe_trigger_reflect(pet, now: float, allow_reflect: bool | None) -> bool:
    """深度通话（>=4 轮）后按开关、空载与冷却门禁触发 A18 自我反思（永不改宪法）。"""
    if pet is None:
        return False
    allow = (
        bool(allow_reflect)
        if allow_reflect is not None
        else (os.environ.get("DFY_TEST_MODE") != "1")
    )
    if not allow:
        return False
    try:
        cfg = getattr(pet, "cfg", None) or {}
        if not bool((cfg.get("features") or {}).get("self_reflect")):
            return False
        if getattr(pet, "_self_worker", None) is not None:
            return False
        last_ts = float(getattr(pet, "_self_last_ts", 0.0) or 0.0)
        if last_ts > 0.0 and (now - last_ts) < CALL_REFLECT_MIN_GAP:
            return False
        start_fn = getattr(pet, "_self_start_reflect", None)
        if not callable(start_fn):
            return False
        try:
            pet._self_last_ts = now
        except Exception:
            pass
        start_fn()
        return True
    except Exception as ex:
        log("[通话同步] 触发自我反思失败: %s" % ex, logging.DEBUG)
        return False


def _collect_recent_call_lines(win, max_lines: int = 12) -> list[str]:
    """从通话窗口的聊天记录中提取最近若干条文本行，供后台画像提取使用。"""
    if win is None:
        return []
    raw_msgs = getattr(win, "messages", None)
    if not raw_msgs:
        return []
    lines: list[str] = []
    for item in list(raw_msgs)[-max_lines:]:
        if isinstance(item, dict):
            txt = str(item.get("content") or "").strip()
            if not txt:
                continue
            who = "主人" if item.get("role") == "user" else "我"
            lines.append("%s：%s" % (who, txt[:120]))
        else:
            txt = str(item or "").strip()
            if txt:
                lines.append(txt[:120])
    return lines


def _maybe_trigger_portrait(win, pet, now: float, allow_reflect: bool | None) -> bool:
    """深度通话（>=4 轮）后按 A18 门禁触发后台主人画像提取（惰性导入，保持本模块零 Qt）。"""
    if pet is None:
        return False
    recent_lines = _collect_recent_call_lines(win, max_lines=12)
    if not recent_lines:
        return False
    try:
        from petcore.app.portrait_reflect import maybe_trigger_portrait_reflect

        return bool(
            maybe_trigger_portrait_reflect(
                pet, recent_lines, allow_reflect=allow_reflect, now=now,
            )
        )
    except Exception as ex:
        log("[通话同步] 触发主人画像提取失败: %s" % ex, logging.DEBUG)
        return False


def _post_summary_card(win, summary_card: str) -> bool:
    """静默将通话纪要卡写入聊天时间线（仅走 notice/system 渠道，绝不触发 TTS）。"""
    card = str(summary_card or "").strip()
    if not card or win is None:
        return False
    for attr in ("_add_notice", "add_system_msg"):
        fn = getattr(win, attr, None)
        if callable(fn):
            try:
                fn(card)
                return True
            except Exception as ex:
                log("[通话同步] 写入通话纪要卡失败: %s" % ex, logging.DEBUG)
                return False
    return False


def sync_call_hangup_to_partner(
    win,
    *,
    turns: int,
    duration_sec: float,
    summary_card: str = "",
    allow_reflect: bool | None = None,
    now: float | None = None,
) -> dict:
    """通话挂断时将互动结果同步回 Partner（好感/冲动引擎/A18反思与画像/通话纪要卡）。"""
    _ = duration_sec
    res = {
        "affection_updated": False,
        "needs_updated": False,
        "reflect_triggered": False,
        "portrait_triggered": False,
        "summary_posted": False,
    }
    t_count = max(0, int(turns or 0))
    cur = time.time() if now is None else float(now)
    pet = getattr(win, "pet", None) if win is not None else None

    if t_count >= 1:
        res["needs_updated"] = _sync_needs(pet, t_count, cur)
    if t_count >= 3:
        res["affection_updated"] = _sync_affection(pet, cur)
    if t_count >= 4:
        res["reflect_triggered"] = _maybe_trigger_reflect(pet, cur, allow_reflect)
        res["portrait_triggered"] = _maybe_trigger_portrait(win, pet, cur, allow_reflect)
    if summary_card:
        res["summary_posted"] = _post_summary_card(win, summary_card)
    return res
