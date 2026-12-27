# -*- coding: utf-8 -*-
"""attention_controls.py — 宿主注意力门禁协作（无状态，全部接收 app 实例）。

把「一键安静 / 门禁裁决 / 触发记录」从 controls.py 拆出，避免体积棘轮超限。
"""
from __future__ import annotations

import os

from petcore.proactive.attention_gate import (
    URGENT_SOURCES,
    AttentionDecision,
    AttentionGate,
)


def _is_fullscreen_focus(app) -> bool:
    """系统忙碌/全屏/会议静默，或（非测试模式）前台全屏应用。"""
    try:
        if app._notification_paused():
            return True
    except Exception:
        pass
    try:
        rt = getattr(app, "_app_runtime", None) or {}
        if not rt.get("TEST_MODE"):
            from petcore.proactive.engine import is_fullscreen_foreground
            return bool(is_fullscreen_foreground())
    except Exception:
        pass
    return False


def get_attention_gate(app) -> AttentionGate:
    """懒创建并缓存到 app._attention_gate。"""
    gate = getattr(app, "_attention_gate", None)
    if gate is not None:
        return gate
    state_path = ""
    try:
        rt = getattr(app, "_app_runtime", None) or {}
        state_dir = rt.get("DATA_STATE_DIR") or ""
        if state_dir:
            state_path = os.path.join(state_dir, "attention_gate.json")
    except Exception:
        state_path = ""
    gate = AttentionGate(
        state_path,
        cfg_getter=lambda: getattr(app, "cfg", None) or {},
        is_dnd_fn=lambda: app._in_dnd(),
        is_fullscreen_fn=lambda: _is_fullscreen_focus(app),
    )
    app._attention_gate = gate
    return gate


def _say(app, text: str) -> None:
    try:
        app.say_main(text)
    except Exception:
        pass


def set_quiet_hours(app, hours: float = 1.0) -> float:
    """手动一键安静若干小时，返回截止时间戳。"""
    until = get_attention_gate(app).set_quiet_for(hours)
    _say(app, "好的，安静 %s 小时，期间只动不冒泡～" % ("%g" % float(hours)))
    return until


def set_quiet_until_tomorrow(app, wake_hour: int = 8) -> float:
    """安静到明天 wake_hour 点，返回截止时间戳。"""
    until = get_attention_gate(app).set_quiet_until_tomorrow(wake_hour)
    _say(app, "好的，安静到明天 %d 点，期间只动不冒泡～" % int(wake_hour))
    return until


def clear_quiet_mode(app) -> None:
    """解除手动安静，恢复主动陪伴。"""
    get_attention_gate(app).clear_quiet()
    _say(app, "已恢复主动陪伴～")


def is_quiet_mode(app) -> bool:
    return bool(get_attention_gate(app).is_quiet())


def quiet_mode_label(app) -> str:
    return get_attention_gate(app).quiet_label()


def allow_proactive_attention(app, source: str, *, urgent: bool = False) -> AttentionDecision:
    """裁决此刻是否允许 source 发起主动触达。"""
    return get_attention_gate(app).allow(source, urgent=urgent)


def record_proactive_attention(app, source: str) -> None:
    """记录一次非紧急主动触达；紧急来源不占用非紧急配额。

    手动安静只能由 clear_quiet_mode() 或自然到期解除，此处绝不清除。
    """
    if source in URGENT_SOURCES:
        return
    get_attention_gate(app).record_fire(source)


EXPORT = {
    "attention_gate": get_attention_gate,
    "set_quiet_hours": set_quiet_hours,
    "set_quiet_until_tomorrow": set_quiet_until_tomorrow,
    "clear_quiet_mode": clear_quiet_mode,
    "is_quiet_mode": is_quiet_mode,
    "quiet_mode_label": quiet_mode_label,
    "allow_proactive_attention": allow_proactive_attention,
    "record_proactive_attention": record_proactive_attention,
}
