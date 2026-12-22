# -*- coding: utf-8 -*-
"""call_voice_controls.py — 语音通话口头控制与睡前每日复盘（纯 Python，零 Qt）。"""
from __future__ import annotations

import datetime
import re
import time

DEFAULT_VOLUME = 80
MIN_VOLUME = 15
MAX_VOLUME = 100
VOLUME_STEP = 15

DEFAULT_SPEED = 0.96
MIN_SPEED = 0.85
MAX_SPEED = 1.10
SPEED_STEP = 0.08

MAX_CONTROL_TEXT_LEN = 40
MAX_RECAP_HIGHLIGHTS = 6
MAX_SNIPPET_LEN = 40
MAX_RECAP_CONTEXT_LEN = 450

_SPACE_RE = re.compile(r"\s+")

_VOLUME_UP_PHRASES = (
    "大声一点", "声音大点", "声音大一点", "调大音量", "音量调大", "大声点",
)
_VOLUME_DOWN_PHRASES = (
    "小声一点", "声音小点", "声音小一点", "调小音量", "轻一点", "音量调小", "小声点",
)
_SPEED_UP_PHRASES = (
    "说快一点", "语速快点", "语速快一点", "说快点", "调快语速",
)
_SPEED_DOWN_PHRASES = (
    "说慢一点", "语速慢点", "语速慢一点", "说慢点", "调慢语速",
)
_OUTFIT_WINTER_PHRASES = ("穿冬装", "换冬装", "换上冬装")
_OUTFIT_DEFAULT_PHRASES = ("穿默认", "换回默认", "换默认", "穿回默认", "换回女仆装")
_OUTFIT_NEXT_PHRASES = ("换件衣服", "换装", "换皮肤", "换身衣服", "换套衣服")

_DAILY_RECAP_PHRASES = (
    "总结一下今天", "今天复盘", "回顾一下今天", "晚安复盘", "聊聊今天",
    "总结今天", "回顾今天", "复盘一下今天", "睡前复盘",
)

_OUTFIT_TARGET_IDS = {
    "winter": "chibi_winter",
    "default": "default",
}


def _clean_text(text: str) -> str:
    return _SPACE_RE.sub(" ", str(text or "").strip())


def _trim_snippet(text: str, max_len: int = MAX_SNIPPET_LEN) -> str:
    cleaned = _clean_text(text)
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max(1, max_len - 1)] + "…"


def _contains_any(text: str, phrases: tuple[str, ...]) -> bool:
    return any(p in text for p in phrases)


def parse_voice_control_cmd(text: str) -> dict | None:
    """解析音量/语速/换装口头指令；普通聊天返回 None。"""
    cleaned = _clean_text(text)
    if not cleaned or len(cleaned) > MAX_CONTROL_TEXT_LEN:
        return None
    compact = cleaned.replace(" ", "")

    if _contains_any(compact, _VOLUME_UP_PHRASES):
        return {"kind": "volume", "delta": VOLUME_STEP}
    if _contains_any(compact, _VOLUME_DOWN_PHRASES):
        return {"kind": "volume", "delta": -VOLUME_STEP}
    if _contains_any(compact, _SPEED_UP_PHRASES):
        return {"kind": "speed", "delta": SPEED_STEP}
    if _contains_any(compact, _SPEED_DOWN_PHRASES):
        return {"kind": "speed", "delta": -SPEED_STEP}
    # 具体服装优先于通用换装，防止「换冬装」「换回默认」误落到 next
    if _contains_any(compact, _OUTFIT_WINTER_PHRASES):
        return {"kind": "outfit", "target": "winter"}
    if _contains_any(compact, _OUTFIT_DEFAULT_PHRASES):
        return {"kind": "outfit", "target": "default"}
    if _contains_any(compact, _OUTFIT_NEXT_PHRASES):
        return {"kind": "outfit", "target": "next"}
    return None


def _get_voice_cfg(pet) -> dict:
    if pet is None:
        return {}
    fn = getattr(pet, "voice_cfg", None)
    if callable(fn):
        try:
            cfg = fn()
            if isinstance(cfg, dict):
                return cfg
        except Exception:
            pass
    raw = getattr(pet, "cfg", None)
    if isinstance(raw, dict) and isinstance(raw.get("voice"), dict):
        return raw["voice"]
    return {}


def _save_voice_patch(win, patch: dict) -> bool:
    pet = getattr(win, "pet", None)
    saver = getattr(pet, "save_voice_cfg", None)
    if not callable(saver):
        return False
    try:
        res = saver(patch)
    except Exception:
        return False
    sync_fn = getattr(win, "sync_voice_ui", None)
    if callable(sync_fn):
        try:
            sync_fn()
        except Exception:
            pass
    return res is not False


def _apply_volume_cmd(win, delta: int) -> str:
    cfg = _get_voice_cfg(getattr(win, "pet", None))
    try:
        cur = int(round(float(cfg.get("volume", DEFAULT_VOLUME))))
    except (TypeError, ValueError):
        cur = DEFAULT_VOLUME
    new_vol = max(MIN_VOLUME, min(MAX_VOLUME, cur + int(delta)))
    _save_voice_patch(win, {"volume": new_vol})
    if delta > 0:
        if cur >= MAX_VOLUME:
            return "已经是最大音量 %d%% 啦，这样能听清楚吗？" % new_vol
        return "调大声啦，现在音量 %d%%，这样听着清楚吗？" % new_vol
    if cur <= MIN_VOLUME:
        return "已经是最小音量 %d%% 啦，我再轻声一点陪你～" % new_vol
    return "调小声啦，现在音量 %d%%，这样听着合适吗？" % new_vol


def _apply_speed_cmd(win, delta: float) -> str:
    cfg = _get_voice_cfg(getattr(win, "pet", None))
    try:
        cur = float(cfg.get("speed", DEFAULT_SPEED))
    except (TypeError, ValueError):
        cur = DEFAULT_SPEED
    new_spd = round(max(MIN_SPEED, min(MAX_SPEED, cur + float(delta))), 2)
    _save_voice_patch(win, {"speed": new_spd})
    if delta > 0:
        if cur >= MAX_SPEED:
            return "已经是最快语速 %.2f 倍啦，再快我就咬舌头了～" % new_spd
        return "语速调快一点啦，现在 %.2f 倍速，这样听着舒服吗？" % new_spd
    if cur <= MIN_SPEED:
        return "已经是最慢语速 %.2f 倍啦，我慢慢跟你说～" % new_spd
    return "好呀，我说慢一点，现在语速 %.2f 倍，慢慢跟你聊～" % new_spd


def _pick_next_outfit_id(target_obj) -> str:
    try:
        from petcore import consts as _C
        from petcore.pet import outfits as _OF

        items = _OF.list_outfits(_C.SPRITE_DIR)
        ids = [it["id"] for it in items if isinstance(it, dict) and it.get("id")]
        if len(ids) >= 2:
            cur_fn = getattr(target_obj, "current_outfit_id", None)
            cur = cur_fn() if callable(cur_fn) else ""
            if cur in ids:
                return ids[(ids.index(cur) + 1) % len(ids)]
            return ids[1]
    except Exception:
        pass
    return "chibi_winter"


def _apply_outfit_cmd(win, target: str) -> str:
    pet = getattr(win, "pet", None)
    candidates = [obj for obj in (pet, getattr(pet, "main_pet", None)) if obj is not None]

    if target == "next":
        for obj in candidates:
            cycler = getattr(obj, "cycle_outfit", None)
            if callable(cycler):
                try:
                    cycler()
                    return "好呀，给你换了一身新衣服，好看吗？"
                except Exception:
                    break
        for obj in candidates:
            setter = getattr(obj, "set_outfit", None)
            if callable(setter):
                try:
                    next_id = _pick_next_outfit_id(obj)
                    setter(next_id)
                    return "好呀，给你换了一身新衣服，好看吗？"
                except Exception:
                    break
        return "衣橱这会儿打不开呢，等下再帮你换装好不好？"

    outfit_id = _OUTFIT_TARGET_IDS.get(target, target)
    for obj in candidates:
        setter = getattr(obj, "set_outfit", None)
        if callable(setter):
            try:
                setter(outfit_id)
                if target == "winter":
                    return "好呀，换上暖暖的冬装啦，看着是不是很暖和？"
                if target == "default":
                    return "换回经典默认女仆装啦，还是这身最顺眼吧～"
                return "衣服换好啦，怎么样？"
            except Exception:
                break
    return "这会儿换装不太顺手，等下再帮你换好不好？"


def execute_voice_control_cmd(win, cmd: dict) -> str:
    """执行解析后的语音/桌宠控制指令，返回自然口头确认语。"""
    if not isinstance(cmd, dict):
        return ""
    kind = str(cmd.get("kind") or "").strip().lower()
    if kind == "volume":
        return _apply_volume_cmd(win, int(cmd.get("delta", 0)))
    if kind == "speed":
        return _apply_speed_cmd(win, float(cmd.get("delta", 0.0)))
    if kind == "outfit":
        return _apply_outfit_cmd(win, str(cmd.get("target") or "next").strip().lower())
    return ""


def is_daily_recap_request(text: str) -> bool:
    """判断是否为主动发起的睡前每日复盘请求。"""
    cleaned = _clean_text(text)
    if not cleaned:
        return False
    compact = cleaned.replace(" ", "")
    return _contains_any(compact, _DAILY_RECAP_PHRASES)


def _extract_last_call_mood(win) -> str:
    pet = getattr(win, "pet", None)
    if pet is None:
        return ""
    mood = None
    st = getattr(pet, "state", None)
    if isinstance(st, dict) and isinstance(st.get("last_call_mood"), dict):
        mood = st.get("last_call_mood")
    elif isinstance(getattr(pet, "_last_call_mood", None), dict):
        mood = getattr(pet, "_last_call_mood", None)
    if not mood:
        return ""
    emotion = _clean_text(mood.get("emotion") or "")
    snippet = _trim_snippet(mood.get("snippet") or "", 24)
    if emotion and snippet:
        return "语气偏%s（提到「%s」）" % (emotion, snippet)
    if emotion:
        return "语气偏%s" % emotion
    if snippet:
        return "提到「%s」" % snippet
    return ""


def _collect_today_highlights(win, *, now: float | None = None) -> list[str]:
    messages = getattr(win, "messages", None)
    if not isinstance(messages, (list, tuple)):
        return []
    now_ts = time.time() if now is None else float(now)
    today = datetime.datetime.fromtimestamp(now_ts).date()

    items: list[str] = []
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role") or "").strip().lower()
        if role not in ("user", "assistant"):
            continue
        ts_val = msg.get("ts")
        if ts_val is not None:
            try:
                ts_f = float(ts_val)
            except (TypeError, ValueError):
                ts_f = 0.0
            if ts_f > 0.0 and datetime.datetime.fromtimestamp(ts_f).date() != today:
                continue
        content = _clean_text(msg.get("content") or "")
        if not content:
            continue
        if role == "user" and is_daily_recap_request(content):
            continue
        prefix = "用户" if role == "user" else "你"
        items.append("%s: %s" % (prefix, _trim_snippet(content, MAX_SNIPPET_LEN)))
    return items[-MAX_RECAP_HIGHLIGHTS:]


def build_daily_recap_context(win, *, now: float | None = None) -> str:
    """构建 <= 450 字的睡前 20 秒语音复盘动态 user 侧上下文块。"""
    header = (
        "[睡前复盘上下文] 请用温柔、轻缓的口吻给用户做一段约20秒的睡前语音总结"
        "（80-120字，不要列表或分点，最后轻声道晚安）。"
    )
    mood_text = _extract_last_call_mood(win)
    highlights = _collect_today_highlights(win, now=now)

    parts = [header]
    if mood_text:
        parts.append("最近通话状态：%s。" % mood_text)

    if highlights:
        # 逐条拼接并严格控制在 MAX_RECAP_CONTEXT_LEN 以内
        base = "\n".join(parts) + "\n今日片段："
        kept: list[str] = []
        for item in highlights:
            cand = base + "；".join(kept + [item])
            if len(cand) <= MAX_RECAP_CONTEXT_LEN:
                kept.append(item)
            else:
                remaining = MAX_RECAP_CONTEXT_LEN - len(base + "；".join(kept)) - (1 if kept else 0)
                if remaining >= 10:
                    kept.append(_trim_snippet(item, remaining))
                break
        result = base + "；".join(kept) if kept else "\n".join(parts)
    else:
        tail = "今天聊得不多，请轻柔关心对方今天过得怎么样并哄睡晚安。"
        result = "\n".join(parts + [tail])

    if len(result) > MAX_RECAP_CONTEXT_LEN:
        result = _trim_snippet(result, MAX_RECAP_CONTEXT_LEN)
    return result
