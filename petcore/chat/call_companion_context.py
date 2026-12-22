# -*- coding: utf-8 -*-
"""call_companion_context.py — 真人伴侣全维动态上下文编排（纯 Python，零 Qt）。

将 15A~16C 六大伴侣能力安全编排进语音通话的「每轮动态用户侧提示」与「挂断沉淀」：
  - 15A user_portrait（活体懂你档案）
  - 15B care_threads（惦记清单：捕获新悬念 + 首轮自然顺嘴关心一次）
  - 15C call_memory_recall（毫秒级本地往事回忆）
  - 16A call_empathy_router（共情模式 vs 出主意模式自动切换）
  - 16B relationship_milestones（共同里程碑、专属称呼与共同梗）
  - 16C living_rhythm（伴侣自身 2 小时连贯生活呼吸感）

全部仅拼入用户侧动态上下文，绝不污染静态 system 提示词前缀缓存，绝不触碰宪法层。
"""
from __future__ import annotations

import logging
import os
import time

from petcore.consts import APP_DIR, log

_WHAT_DOING_CUES = ("干嘛", "干啥", "忙啥", "忙什么", "做什么", "在干什么", "在做什么")


def _resolve_app_dir(win) -> str:
    """优先从宿主对象读取 app_dir（方便测试隔离），缺省走 DFY_APP_DIR / APP_DIR。"""
    if win is not None:
        pet = getattr(win, "pet", None)
        for obj in (win, pet):
            if obj is not None:
                d = getattr(obj, "app_dir", None)
                if isinstance(d, str) and d.strip():
                    return d.strip()
    return os.environ.get("DFY_APP_DIR") or APP_DIR


def _is_night_hour(now: float | None = None) -> bool:
    lt = time.localtime(time.time() if now is None else float(now))
    return lt.tm_hour >= 22 or lt.tm_hour < 6


def _extract_comfort_style(app_dir: str) -> str:
    """从 15A 活体档案提取情绪安抚偏好（缺失安全返回空串）。"""
    try:
        from petcore.memory.user_portrait import load_portrait
        data = load_portrait(app_dir)
        dims = data.get("dimensions") if isinstance(data, dict) else None
        items = (dims or {}).get("comfort_style") if isinstance(dims, dict) else None
        if isinstance(items, list) and items:
            return "；".join(str(x).strip() for x in items[:2] if str(x).strip())
    except Exception as ex:
        log("[伴侣上下文] 读取安抚偏好失败: %s" % ex, logging.DEBUG)
    return ""


def _read_weather_and_action(win) -> tuple[str, str]:
    """安全读取本地天气摘要与桌宠当前动作（缺失均返回空串）。"""
    weather = ""
    action = ""
    pet = getattr(win, "pet", None) if win is not None else None
    if pet is None:
        return weather, action
    try:
        w = getattr(pet, "_weather_text", "") or getattr(pet, "weather_text", "")
        if not w and isinstance(getattr(pet, "state", None), dict):
            w = pet.state.get("weather_text") or ""
        weather = str(w or "").strip()
    except Exception:
        weather = ""
    try:
        act = getattr(pet, "_current_action", "") or getattr(pet, "state_name", "")
        action = str(act or "").strip()
    except Exception:
        action = ""
    return weather, action


def build_real_partner_turn_context(
    win,
    utterance: str,
    *,
    emotion_label: str = "",
    screen_on: bool = False,
    turns: int = 1,
    app_dir: str | None = None,
    now: float | None = None,
) -> str:
    """为本轮语音通话拼装真人伴侣动态提示（纯用户侧，零网络阻塞）。"""
    text = str(utterance or "").strip()
    if not text:
        return ""
    base_dir = app_dir or _resolve_app_dir(win)
    cur = time.time() if now is None else float(now)
    is_night = _is_night_hour(cur)
    turn_no = max(1, int(turns or 1))
    parts: list[str] = []

    # 1. 15B 静默捕获本句中的生活悬念，并在首轮检查是否有到期「惦记事项」
    try:
        from petcore.memory.care_threads import (
            build_followup_hint,
            mark_thread_asked,
            pick_due_thread,
            record_utterance_threads,
        )
        if turn_no == 1:
            due = pick_due_thread(base_dir, now=cur)
            if due:
                fh = build_followup_hint(due)
                if fh:
                    parts.append(fh)
                    mark_thread_asked(base_dir, str(due.get("id") or ""), now=cur)
        record_utterance_threads(base_dir, text, now=cur)
    except Exception as ex:
        log("[伴侣上下文] 惦记清单处理失败: %s" % ex, logging.DEBUG)

    # 2. 16A 共情 vs 出主意模式自动路由（融合 15A 情绪安抚偏好）
    try:
        from petcore.chat.call_empathy_router import (
            build_empathy_directive,
            classify_call_mode,
        )
        mode = classify_call_mode(
            text, emotion_label=emotion_label, screen_on=screen_on, is_night=is_night,
        )
        comfort = _extract_comfort_style(base_dir) if mode == "empathy" else ""
        emp = build_empathy_directive(mode, comfort_style=comfort, is_night=is_night)
        if emp:
            parts.append(emp)
    except Exception as ex:
        log("[伴侣上下文] 共情路由失败: %s" % ex, logging.DEBUG)

    # 3. 15C 通话即时回忆（本地毫秒级往事召回）
    try:
        from petcore.chat.call_memory_recall import build_live_recall_hint
        rec = build_live_recall_hint(base_dir, text, limit=2, max_chars=180)
        if rec:
            parts.append(rec)
    except Exception as ex:
        log("[伴侣上下文] 即时回忆失败: %s" % ex, logging.DEBUG)

    # 4. 首轮注入 15A 懂你档案 + 16B 里程碑/专属称呼
    if turn_no == 1:
        try:
            from petcore.memory.user_portrait import render_portrait_context
            pc = render_portrait_context(base_dir, max_chars=180)
            if pc:
                parts.append(pc)
        except Exception as ex:
            log("[伴侣上下文] 懂你档案渲染失败: %s" % ex, logging.DEBUG)
        try:
            from petcore.memory.relationship_milestones import build_milestone_hint
            mh = build_milestone_hint(base_dir, now=cur, mark_celebrated=True)
            if mh:
                parts.append(mh)
        except Exception as ex:
            log("[伴侣上下文] 里程碑提示失败: %s" % ex, logging.DEBUG)

    # 5. 16C 伴侣生活呼吸感（首轮或用户问"你在干嘛"时注入）
    if turn_no == 1 or any(k in text for k in _WHAT_DOING_CUES):
        try:
            from petcore.proactive.living_rhythm import build_living_rhythm_hint
            weather, action = _read_weather_and_action(win)
            rh = build_living_rhythm_hint(now=cur, weather=weather, pet_action=action)
            if rh:
                parts.append(rh)
        except Exception as ex:
            log("[伴侣上下文] 生活呼吸感生成失败: %s" % ex, logging.DEBUG)

    return " ".join(p.strip() for p in parts if p and p.strip())


def record_call_hangup_milestones(
    win,
    *,
    duration_sec: float,
    app_dir: str | None = None,
    now: float | None = None,
) -> list[str]:
    """通话挂断时安全写入 16B 共同里程碑，返回本次新解锁的里程碑标签列表。"""
    if float(duration_sec or 0.0) <= 0.0:
        return []
    base_dir = app_dir or _resolve_app_dir(win)
    cur = time.time() if now is None else float(now)
    try:
        from petcore.memory.relationship_milestones import record_call_milestone
        return record_call_milestone(
            base_dir, float(duration_sec), is_night=_is_night_hour(cur), now=cur,
        )
    except Exception as ex:
        log("[伴侣上下文] 记录通话里程碑失败: %s" % ex, logging.DEBUG)
        return []
