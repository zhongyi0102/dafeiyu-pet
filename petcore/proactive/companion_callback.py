"""companion_callback.py — 主动来电回拨触发与门禁检查。"""

from __future__ import annotations

import importlib
import logging
import os
from typing import Any

LOG = logging.getLogger(__name__)


def _callback_outcome(pet: Any, sched: Any, outcome: str, trigger: bool = False) -> None:
    try:
        sched.record_outcome(outcome)
    except Exception as exc:
        LOG.debug("callback outcome err: %s", exc)
    fn = getattr(pet, "start_voice_call", None) or getattr(pet, "_start_voice_call", None)
    if trigger and callable(fn):
        try:
            fn()
        except Exception as exc:
            LOG.debug("callback trigger err: %s", exc)


def _pop_incoming_callback_card(pet: Any, sched: Any) -> None:
    try:
        core = importlib.import_module("PySide6.QtCore")
        widgets = importlib.import_module("PySide6.QtWidgets")
        if widgets.QApplication.instance() is None:
            return
        card_cls = importlib.import_module("petcore.chat.incoming_call_card").IncomingCallCard
    except Exception as exc:
        LOG.debug("load card failed: %s", exc)
        return

    def _show() -> None:
        try:
            card = card_cls()
            card.accepted.connect(lambda: _callback_outcome(pet, sched, "accepted", True))
            card.declined.connect(lambda: _callback_outcome(pet, sched, "declined"))
            card.missed.connect(lambda: _callback_outcome(pet, sched, "timeout"))
            card.show()
        except Exception as exc:
            LOG.debug("show card failed: %s", exc)

    core.QTimer.singleShot(0, _show)


def maybe_trigger_companion_callback(
    pet: Any,
    now: float | None = None,
    *,
    force_allow_test: bool = False,
    resolve_app_dir_fn: Any = None,
) -> bool:
    if not force_allow_test and os.environ.get("DFY_TEST_MODE") == "1":
        return False
    if getattr(pet, "_voice_call_active", False):
        return False
    try:
        from petcore.proactive.engine import screen_locked

        if screen_locked():
            return False
    except Exception as exc:
        LOG.debug("screen_locked err: %s", exc)
    info = getattr(pet, "_pro_last_info", None)
    if isinstance(info, dict) and info.get("fullscreen"):
        return False
    if getattr(pet, "chat_paused", False):
        return False
    st = getattr(pet, "_pro_state", None)
    if st is not None:
        try:
            ar = getattr(st, "awaiting_reply", None)
            if callable(ar) and ar(max_unanswered=None):
                return False
        except Exception as exc:
            LOG.debug("awaiting_reply err: %s", exc)
    dnd_fn = getattr(pet, "_in_dnd", None)
    try:
        in_dnd = bool(dnd_fn()) if callable(dnd_fn) else False
    except Exception as exc:
        LOG.debug("read dnd err: %s", exc)
        in_dnd = False
    try:
        sched_cls = importlib.import_module("petcore.chat.call_diary").CallBackScheduler
        app_dir = resolve_app_dir_fn(pet) if callable(resolve_app_dir_fn) else ""
        sched = sched_cls(app_dir)
        ok, _reason = sched.can_callback(now_ts=now, in_dnd=in_dnd)
        if not ok:
            return False
        sched.record_attempt("companion_callback", now_ts=now)
    except Exception as exc:
        LOG.debug("callback failed: %s", exc)
        return False
    hook = getattr(pet, "show_incoming_callback_card", None)
    if callable(hook):
        try:
            hook()
        except Exception as exc:
            LOG.debug("callback hook err: %s", exc)
        return True
    _pop_incoming_callback_card(pet, sched)
    return True


def casual_gate_open(host: Any, cfg: Any) -> tuple[bool, str]:
    """随缘搭话共享总门禁：跨天归零 + 全局冷却 + 共享日限 + 严格未回应刹车。"""
    st = getattr(host, "_pro_state", None)
    if st is not None:
        try:
            roll = getattr(st, "roll_day", None)
            if callable(roll):
                roll()
        except Exception as exc:
            LOG.debug("[companion_tick] roll_day 失败: %s", exc)
    try:
        cd_fn = getattr(host, "_proactive_cooldown_left", None)
        cd = float(cd_fn(cfg) or 0.0) if callable(cd_fn) else 0.0
    except Exception:
        cd = 0.0
    if cd > 0:
        return False, "cooldown"
    daily_max = int((cfg or {}).get("daily_max") or 6) if isinstance(cfg, dict) else 6
    if st is not None:
        try:
            if int(getattr(st, "used", 0) or 0) >= daily_max:
                return False, "daily_max"
        except Exception:
            pass
    care = getattr(host, "_care", None)
    if care is not None:
        try:
            used_fn = getattr(care, "used_today", None)
            if callable(used_fn) and int(used_fn("chat") or 0) >= daily_max:
                return False, "care_daily_max"
        except Exception:
            pass
    if st is not None:
        try:
            ar = getattr(st, "awaiting_reply", None)
            if callable(ar) and ar(max_unanswered=None):
                return False, "awaiting_reply"
        except Exception:
            pass
    return True, ""
