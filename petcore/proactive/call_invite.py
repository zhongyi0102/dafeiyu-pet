# -*- coding: utf-8 -*-
"""call_invite.py — 主动语音通话邀请的纯逻辑门禁与话术生成（零 Qt 依赖）。

原则：
  - 绝不自动打开麦克风，仅决定「此刻是否值得弹出一条可点击的轻柔邀请」。
  - 严格遵守免打扰、通话中、深夜静默、用户离开、冷却、好感区间、想念阈值与 care 保护。
"""

from __future__ import annotations

import logging
import time

INVITE_MISS_THRESHOLD = 0.78
INVITE_COOLDOWN_SEC = 4 * 3600
INVITE_ALLOWED_TIERS = ("normal", "clingy")

_logger = logging.getLogger("dafeiyu.call_invite")


def _extract_miss(needs_engine) -> float:
    """安全读取冲动引擎的 miss 值，失败时回落为 0.0。"""
    if needs_engine is None:
        return 0.0
    raw = getattr(needs_engine, "miss", 0.0)
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(1.0, val))


def _extract_tier(care_mgr) -> str:
    """安全读取好感度区间名（cold / normal / clingy），缺失时回落为 cold。"""
    if care_mgr is None:
        return "cold"
    tier_attr = getattr(care_mgr, "affection_tier", None)
    try:
        tier = tier_attr() if callable(tier_attr) else tier_attr
    except Exception as ex:
        _logger.debug("读取 affection_tier 失败: %s", ex)
        return "cold"
    return str(tier or "cold").strip().lower()


def _care_guard_blocked(care_mgr, cur: float) -> bool:
    """检查 care_mgr 的每日上限或今日静音/全局静音保护。"""
    if care_mgr is None:
        return False
    for method_name in ("daily_limit_reached", "is_muted_today"):
        fn = getattr(care_mgr, method_name, None)
        if callable(fn):
            try:
                if bool(fn()):
                    return True
            except Exception as ex:
                _logger.debug("调用 %s 失败: %s", method_name, ex)
    muted_left_fn = getattr(care_mgr, "global_muted_left", None)
    if callable(muted_left_fn):
        try:
            left = muted_left_fn(cur)
            if left is not None and float(left) > 0.0:
                return True
        except Exception as ex:
            _logger.debug("调用 global_muted_left 失败: %s", ex)
    return False


def should_invite_voice_call(
    needs_engine,
    care_mgr,
    *,
    in_dnd: bool = False,
    in_call: bool = False,
    is_night: bool = False,
    user_active: bool = True,
    last_invite_ts: float = 0.0,
    now: float | None = None,
) -> tuple[bool, str]:
    """判定此刻是否应弹出一条可点击的语音通话邀请。

    绝不自动开麦；仅返回 `(是否展示邀请, 原因码)`。
    """
    cur = time.time() if now is None else float(now)

    if in_dnd:
        return (False, "dnd")
    if in_call:
        return (False, "already_in_call")
    if is_night:
        return (False, "quiet_night")
    if not user_active:
        return (False, "user_away")
    if last_invite_ts > 0 and (cur - float(last_invite_ts)) < INVITE_COOLDOWN_SEC:
        return (False, "cooldown")

    tier = _extract_tier(care_mgr)
    if tier not in INVITE_ALLOWED_TIERS:
        return (False, "tier_cold")

    miss = _extract_miss(needs_engine)
    if miss < INVITE_MISS_THRESHOLD:
        return (False, "low_miss")

    if _care_guard_blocked(care_mgr, cur):
        return (False, "care_guard")

    return (True, "ready")


def build_call_invite_line(tier: str, *, custom_nickname: str = "") -> str:
    """生成一条轻柔、不催促的单行语音通话邀请文案。"""
    nick = (custom_nickname or "").strip()
    norm_tier = (tier or "normal").strip().lower()
    if norm_tier == "clingy":
        body = "刚刚突然有点想听你声音啦，方便的话点一下咱们通个短语音？"
    else:
        body = "有点想听你声音啦，方便的话点一下咱们通个短语音？"
    if nick:
        return f"{nick}，{body}"
    return body
