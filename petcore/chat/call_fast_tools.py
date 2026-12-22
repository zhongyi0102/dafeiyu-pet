# -*- coding: utf-8 -*-
"""call_fast_tools.py — 语音通话 <1ms 本地快工具路由（纯 Python，无 Qt 依赖）。

职责：
  1. 提醒/待办在语音通话或语音回复模式下立即口头确认（严格播报程序拼接内容）；
  2. 识别 20 秒高潮片段快唱请求，提取干净歌名并直连翻唱快唱模式。
"""
from __future__ import annotations

import inspect
import os
import re

from petcore.voice.quick_sing import is_quick_sing_request

_BOOK_TITLE_RE = re.compile(r"《([^《》]+)》")
_EDGE_PUNCT = " \t\r\n，,。.!！?？:：;；~～、\"'「」『』()（）"
_LEAD_PREFIX_RE = re.compile(
    r"^(?:请你?|麻烦你?|帮我|给我|能不能|可不可以|可以|能|想听你?|我想听|我要听)+"
)
_TRAIL_PARTICLE_RE = re.compile(
    r"(?:好不好|可以吗|好吗|行不行|行吗|听听|[吧呀啊呢嘛哦喔啦吗])+$"
)

# 按长度降序剥离触发词与客套短语，避免误伤歌名中的单字（如「后来」「听妈妈的话」）
_STRIP_PHRASES = (
    "给我清唱两句", "帮我清唱两句", "给我清唱一段", "帮我清唱一段",
    "高潮部分", "高潮片段", "副歌部分", "副歌片段", "副歌高潮", "高潮副歌",
    "唱一下高潮", "唱一下副歌", "唱个高潮", "唱个副歌", "唱段高潮", "唱段副歌",
    "清唱两句", "清唱几句", "清唱一段", "清唱一下", "清唱一首", "清唱首",
    "快唱一首", "快唱一段", "快唱两句", "快唱几句", "快唱一下", "快唱首", "快唱版",
    "唱一段", "唱两句", "唱几句", "唱一首", "唱一曲", "唱一下", "唱个", "唱首", "唱段",
    "来一段", "来两句", "来几句", "来一首", "来一曲", "来首", "来个",
    "哼几句", "哼两句", "哼一段", "哼一下", "哼一首", "哼个",
    "清唱", "快唱", "高潮", "副歌", "片段", "部分", "给我听", "听听",
    "给我", "帮我", "一下", "一首", "一曲", "一段", "两句", "几句",
)


def _is_test_mode() -> bool:
    return str(os.environ.get("DFY_TEST_MODE", "")).strip().lower() in ("1", "true", "yes")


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


def _is_voice_call_active(win) -> bool:
    engine = getattr(win, "call_engine", None)
    return bool(getattr(engine, "active", False))


def _is_voice_mode_or_call(win) -> bool:
    if _is_voice_call_active(win):
        return True
    cfg = _get_voice_cfg(getattr(win, "pet", None))
    if "chat_voice_reply" in cfg:
        return bool(cfg.get("chat_voice_reply"))
    fn = getattr(win, "_is_voice_reply_mode", None)
    if callable(fn):
        try:
            return bool(fn())
        except Exception:
            return False
    return False


def _can_speak_voice(pet) -> bool:
    if _is_test_mode():
        return False
    if pet is None or not callable(getattr(pet, "speak_voice", None)):
        return False
    cfg = _get_voice_cfg(pet)
    if not cfg.get("enabled", False):
        return False
    in_dnd = getattr(pet, "_in_dnd", None)
    if callable(in_dnd):
        try:
            if in_dnd():
                return False
        except Exception:
            return False
    paused = getattr(pet, "_notification_paused", None)
    if callable(paused):
        try:
            if paused():
                return False
        except Exception:
            return False
    return True


def resolve_reminder_reply(win, text: str = "") -> str:
    """获取程序拼接的提醒回执（不经大模型改写时间与内容）。"""
    pet = getattr(win, "pet", None)
    main_pet = getattr(pet, "main_pet", None)
    for attr in ("last_line", "bubble_text"):
        val = str(getattr(main_pet, attr, "") or "").strip()
        if val:
            return val
    parser = getattr(pet, "parse_remind_command", None)
    if text and callable(parser):
        try:
            parsed = parser(text)
            if parsed:
                secs, body = parsed
                return "记下了：%d 分钟后提醒你「%s」" % (int(secs) // 60, body)
        except Exception:
            pass
    return "好呀，提醒已经帮你记下啦"


def handle_call_reminder_voice(win, reply_text: str) -> bool:
    """提醒/待办命中后，在语音通话或语音回复模式下播报程序拼接的确认语。"""
    spoken = str(reply_text or "").strip()
    if not spoken or not _is_voice_mode_or_call(win):
        return False
    pet = getattr(win, "pet", None)
    if not _can_speak_voice(pet):
        return False
    try:
        res = pet.speak_voice(spoken)
        return True if res is None else bool(res)
    except Exception:
        return False


def extract_quick_sing_query(text: str) -> str:
    """识别 20 秒高潮片段快唱请求，并提取干净歌名；未命中或无歌名返回空串。"""
    raw = str(text or "").strip()
    if not raw or not is_quick_sing_request(raw):
        return ""
    quoted = [m.strip(_EDGE_PUNCT) for m in _BOOK_TITLE_RE.findall(raw)]
    quoted = [m for m in quoted if m]
    if quoted:
        return " ".join(quoted)

    q = raw
    for phrase in _STRIP_PHRASES:
        q = q.replace(phrase, " ")

    for _ in range(3):
        prev = q
        q = " ".join(q.split()).strip(_EDGE_PUNCT)
        q = _LEAD_PREFIX_RE.sub("", q).strip(_EDGE_PUNCT)
        q = _TRAIL_PARTICLE_RE.sub("", q).strip(_EDGE_PUNCT)
        if q.startswith("的"):
            q = q[1:].strip(_EDGE_PUNCT)
        if q.endswith("的"):
            q = q[:-1].strip(_EDGE_PUNCT)
        if q == prev:
            break
    return " ".join(q.split()).strip()


def maybe_start_quick_sing(win, text: str) -> bool:
    """若命中快唱意图且提取出歌名，直接启动 20 秒高潮翻唱任务。"""
    query = extract_quick_sing_query(text)
    if not query:
        return False
    start_fn = getattr(win, "_start_cover_task", None)
    if not callable(start_fn):
        return False
    win._cover_quick_mode = True
    try:
        sig = inspect.signature(start_fn)
        accepts_quick = "quick" in sig.parameters or any(
            p.kind == inspect.Parameter.VAR_KEYWORD
            for p in sig.parameters.values()
        )
    except (TypeError, ValueError):
        accepts_quick = False
    if accepts_quick:
        start_fn(query, quick=True)
    else:
        start_fn(query)
    if _is_voice_call_active(win):
        pet = getattr(win, "pet", None)
        if _can_speak_voice(pet):
            try:
                pet.speak_voice("好呀，马上给你清唱《%s》高潮片段~" % query)
            except Exception:
                pass
    return True


def maybe_handle_voice_control(win, text: str) -> bool:
    """<1ms 处理语音随口控设置（音量/语速/换装），命中即生效并口头确认。"""
    try:
        from petcore.chat.call_voice_controls import (
            execute_voice_control_cmd,
            parse_voice_control_cmd,
        )
        cmd = parse_voice_control_cmd(text)
        if not cmd:
            return False
        reply = execute_voice_control_cmd(win, cmd)
        if not reply:
            return False
        if hasattr(win, "append_external"):
            try:
                win.append_external("assistant", reply)
            except Exception:
                pass
        handle_call_reminder_voice(win, reply)
        return True
    except Exception:
        return False


def enrich_call_turn_context(win, text: str, base_hint: str = "") -> str:
    """串联通话联网速查与睡前今日复盘上下文（仅追加到用户侧单轮提示，不动 system 前缀）。"""
    parts = [p for p in (str(base_hint or "").strip(),) if p]
    try:
        from petcore.chat.call_voice_controls import (
            build_daily_recap_context,
            is_daily_recap_request,
        )
        if is_daily_recap_request(text):
            recap = build_daily_recap_context(win)
            if recap:
                parts.append(recap)
    except Exception:
        pass
    try:
        from petcore.chat.call_web_search import quick_web_search_context
        web_ctx = quick_web_search_context(text)
        if web_ctx:
            parts.append(web_ctx)
    except Exception:
        pass
    return "\n".join(parts)
