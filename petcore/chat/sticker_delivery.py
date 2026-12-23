# -*- coding: utf-8 -*-
"""sticker_delivery.py — 三端联动（桌宠情绪动作 / 语音语气 / 动态贴纸）与拟人延迟投递。"""
from __future__ import annotations

import random
from typing import Any

from PySide6.QtCore import QTimer

from petcore.chat.sticker_gate import pick_reply_sticker

DELAY_MIN_MS = 450
DELAY_MAX_MS = 850

# 情绪标签 / ESM 状态 -> 桌宠本体动作名映射
_EMO_TO_PET_ACTION: dict[str, str] = {
    "happy": "happy_jump",
    "excited": "idle_dance",
    "shy": "blush_shy",
    "playful": "tsundere",
    "angry": "idle_mad",
    "sleepy": "idle_yawn",
    "tired": "idle_yawn",
    "affection": "idle_cat",
    "surprised": "idle_scare",
    "greeting": "wave",
    "cozy": "idle_bubble",
}


def read_window_esm_state(win) -> str:
    """从主窗体/桌宠读取当前 ESM 情绪状态名。"""
    try:
        esm = getattr(getattr(win, "pet", None), "_esm_state", None)
        if isinstance(esm, str):
            return esm.strip().lower()
        if hasattr(esm, "state"):
            return str(esm.state).strip().lower()
    except Exception:
        pass
    return ""


def sync_pet_emotion_action(win, emotion: str = "", esm_state: str = "") -> str:
    """将回复情绪同步到桌宠本体动作（安全防御，不打断工作/睡眠态）。"""
    pet = getattr(win, "pet", None)
    if pet is None:
        return ""
    try:
        if getattr(pet, "_work_state", "idle") in ("thinking", "working"):
            return ""
        main_pet = getattr(pet, "main_pet", None)
        if main_pet is None:
            return ""
        if getattr(main_pet, "_idle_stage", "normal") == "sleep":
            return ""
        key = (emotion or "").strip().lower() or (esm_state or "").strip().lower()
        act = _EMO_TO_PET_ACTION.get(key, "")
        if not act:
            return ""
        actions = getattr(pet, "_app_runtime", {}).get("ACTIONS") or {}
        if actions and act not in actions:
            return ""
        starter = getattr(main_pet, "_start_chain_action", None)
        if callable(starter):
            starter(act)
            return act
    except Exception:
        return ""
    return ""


def _apply_sticker_to_bubble(win, bubble, msg_ref: dict[str, Any] | None, spec: dict[str, Any]) -> bool:
    """把贴纸挂载到 AI 气泡并写回历史记录持久化。"""
    if not spec:
        return False
    if isinstance(msg_ref, dict):
        msg_ref["sticker"] = dict(spec)
    applied = False
    if bubble is not None:
        try:
            import shiboken6 as _sb
            if _sb.isValid(bubble):
                bubble.set_sticker(spec)
                applied = True
        except Exception:
            try:
                bubble.set_sticker(spec)
                applied = True
            except Exception:
                pass
    try:
        if hasattr(win, "save_history"):
            win.save_history()
        if applied and hasattr(win, "_scroll_bottom_if_follow"):
            win._scroll_bottom_if_follow()
    except Exception:
        pass
    return applied


def dispatch_tri_sync_and_sticker(
    win,
    user_text: str,
    reply_text: str,
    *,
    emotion: str = "",
    msg_ref: dict[str, Any] | None = None,
    bubble=None,
    delay_ms: int | None = None,
    force_prob: float | None = None,
) -> dict[str, Any] | None:
    """回复渲染完成后：同步驱动桌宠情绪动作 + 本地门控选图 + 450–850ms 拟人延迟投递。"""
    esm_state = read_window_esm_state(win)
    sync_pet_emotion_action(win, emotion=emotion, esm_state=esm_state)

    # 若气泡/消息已经显式带了贴纸（如 [sticker:xxx] 标签），不再重复叠加
    if isinstance(msg_ref, dict) and msg_ref.get("sticker"):
        return None

    sid = str(getattr(win, "cur_sid", "") or "default")
    app_dir = str(getattr(win, "_chat_runtime", {}).get("APP_DIR", "") or "")
    if not app_dir:
        try:
            from petcore.consts import APP_DIR
            app_dir = APP_DIR
        except Exception:
            app_dir = ""

    spec = pick_reply_sticker(
        user_text or "",
        reply_text or "",
        emotion=emotion or "",
        esm_state=esm_state,
        session_id=sid,
        app_dir=app_dir,
        force_prob=force_prob,
    )
    if not spec:
        return None

    wait_ms = (
        int(delay_ms)
        if delay_ms is not None
        else random.randint(DELAY_MIN_MS, DELAY_MAX_MS)
    )
    if wait_ms <= 0:
        _apply_sticker_to_bubble(win, bubble, msg_ref, spec)
    else:
        QTimer.singleShot(
            wait_ms,
            lambda w=win, b=bubble, m=msg_ref, s=spec: _apply_sticker_to_bubble(w, b, m, s),
        )
    return spec
