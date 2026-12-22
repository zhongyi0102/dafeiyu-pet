# -*- coding: utf-8 -*-
"""petcore/pet/voice_motion.py — 语音通话/TTS 桌宠肢体与表情联动。

将全双工语音通话状态（listening / hearing / thinking / speaking / muted / idle）
与实时音量电平（0.0 ~ 1.0）映射为轻量、非侵入的桌宠身体反应：
  - 不打断用户拖拽（pet.dragging / pet._dragging_physics）
  - DFY_TEST_MODE == "1" 时默认静默跳过（显式开启 allow_in_test_mode 除外）
  - 仅在自己改动过 work_state 时才于退出/待机时恢复 idle，避免覆盖其它业务状态
"""
from __future__ import annotations

import logging
import math
import os
import time
from typing import Any, Callable

_LOG = logging.getLogger(__name__)

VALID_VOICE_STATES = frozenset({
    "listening",
    "hearing",
    "thinking",
    "speaking",
    "muted",
    "idle",
})

DEFAULT_BOUNCE_THRESHOLD = 0.45
DEFAULT_BOUNCE_COOLDOWN_S = 0.6
DEFAULT_BOUNCE_JUMP = 0.18


def _clamp_level(level: Any) -> float:
    try:
        val = float(level)
    except (TypeError, ValueError):
        return 0.0
    if math.isnan(val) or math.isinf(val):
        return 0.0
    return max(0.0, min(1.0, val))


def _safe_update(pet: Any) -> None:
    update_fn = getattr(pet, "update", None)
    if callable(update_fn):
        try:
            update_fn()
        except Exception as ex:
            _LOG.debug("[voice_motion] pet.update() 失败: %s: %s", type(ex).__name__, ex)


class PetVoiceMotionSync:
    """语音通话状态与实时音频电平 → 桌宠肢体/表情联动控制器。"""

    def __init__(
        self,
        app: Any = None,
        *,
        pet: Any = None,
        clock: Callable[[], float] = time.monotonic,
        bounce_threshold: float = DEFAULT_BOUNCE_THRESHOLD,
        bounce_cooldown_s: float = DEFAULT_BOUNCE_COOLDOWN_S,
        bounce_jump: float = DEFAULT_BOUNCE_JUMP,
        allow_in_test_mode: bool = False,
    ) -> None:
        self._app = app
        self._explicit_pet = pet
        self._clock = clock
        self._bounce_threshold = float(bounce_threshold)
        self._bounce_cooldown_s = max(0.0, float(bounce_cooldown_s))
        self._bounce_jump = max(0.0, float(bounce_jump))
        self._allow_in_test_mode = bool(allow_in_test_mode)

        self._state: str = "idle"
        self._owned_work_state: bool = False
        self._last_bounce_ts: float = float("-inf")
        self._connected_engine: Any = None

    @property
    def state(self) -> str:
        return self._state

    @property
    def owned_work_state(self) -> bool:
        return self._owned_work_state

    def _resolve_pet(self) -> Any:
        if self._explicit_pet is not None:
            return self._explicit_pet
        if self._app is None:
            return None
        return getattr(self._app, "main_pet", None)

    def _is_blocked(self, pet: Any) -> bool:
        if pet is None:
            return True
        if not self._allow_in_test_mode and os.environ.get("DFY_TEST_MODE") == "1":
            return True
        if getattr(pet, "dragging", False) or getattr(pet, "_dragging_physics", False):
            return True
        return False

    def _set_work_state(self, state: str) -> None:
        setter = getattr(self._app, "set_work_state", None)
        if not callable(setter):
            return
        try:
            setter(state)
            self._owned_work_state = (state != "idle")
        except Exception as ex:
            _LOG.warning(
                "[voice_motion] set_work_state(%r) 失败: %s: %s",
                state, type(ex).__name__, ex,
            )

    def _restore_idle_if_owned(self) -> None:
        if not self._owned_work_state:
            return
        self._set_work_state("idle")

    def on_state_changed(self, state: str, label: str = "") -> bool:
        """响应语音通话状态变化（兼容 Signal(str, str)）。"""
        del label
        st = str(state or "idle").strip().lower()
        if st not in VALID_VOICE_STATES:
            st = "idle"

        pet = self._resolve_pet()
        if self._is_blocked(pet):
            return False

        self._state = st
        pet._voice_motion_state = st

        if st == "hearing":
            self._restore_idle_if_owned()
            pet._voice_level = 0.0
            mark_fn = getattr(pet, "mark_interact", None)
            if callable(mark_fn):
                try:
                    mark_fn()
                except Exception as ex:
                    _LOG.debug("[voice_motion] mark_interact 失败: %s: %s", type(ex).__name__, ex)
            _safe_update(pet)
            return True

        if st == "thinking":
            pet._voice_level = 0.0
            self._set_work_state("thinking")
            return True

        if st == "speaking":
            self._set_work_state("working")
            return True

        # "idle" / "listening" / "muted"
        self._restore_idle_if_owned()
        prev_lvl = float(getattr(pet, "_voice_level", 0.0) or 0.0)
        pet._voice_level = 0.0
        if prev_lvl > 0.0:
            _safe_update(pet)
        return True

    def on_level_changed(self, level: float) -> bool:
        """响应实时音频电平变化（0.0 ~ 1.0），在 speaking 状态驱动轻微呼吸/微弹。"""
        lvl = _clamp_level(level)
        pet = self._resolve_pet()
        if self._is_blocked(pet):
            return False

        if self._state != "speaking":
            if float(getattr(pet, "_voice_level", 0.0) or 0.0) != 0.0:
                pet._voice_level = 0.0
                _safe_update(pet)
            return False

        pet._voice_level = lvl
        if lvl >= self._bounce_threshold:
            now = float(self._clock())
            if (now - self._last_bounce_ts) >= self._bounce_cooldown_s:
                self._last_bounce_ts = now
                cur_jump = float(getattr(pet, "jump_t", 0.0) or 0.0)
                pet.jump_t = max(cur_jump, self._bounce_jump)

        _safe_update(pet)
        return True

    def reset(self) -> None:
        """强制清理本地联动状态并按需恢复 idle。"""
        self._state = "idle"
        self._restore_idle_if_owned()
        pet = self._resolve_pet()
        if pet is not None:
            pet._voice_motion_state = "idle"
            pet._voice_level = 0.0
            _safe_update(pet)

    def detach(self) -> None:
        """断开已连接的 call_engine 信号并清理状态。"""
        engine = self._connected_engine
        self._connected_engine = None
        if engine is not None:
            for sig_name, slot in (
                ("state_changed", self.on_state_changed),
                ("level_changed", self.on_level_changed),
            ):
                sig = getattr(engine, sig_name, None)
                disconnect = getattr(sig, "disconnect", None)
                if callable(disconnect):
                    try:
                        disconnect(slot)
                    except (TypeError, RuntimeError) as ex:
                        _LOG.debug("[voice_motion] disconnect %s 跳过: %s", sig_name, ex)
            if getattr(engine, "_pet_motion_sync", None) is self:
                engine._pet_motion_sync = None
        self.reset()


def attach_pet_motion_sync(
    app: Any,
    call_engine: Any,
    *,
    clock: Callable[[], float] = time.monotonic,
    allow_in_test_mode: bool = False,
) -> PetVoiceMotionSync | None:
    """将 PetVoiceMotionSync 绑定到 call_engine 的 state_changed / level_changed 信号。

    若 app、app.main_pet 或 call_engine 缺失，则安全无操作返回 None。
    """
    if app is None or call_engine is None:
        return None
    if getattr(app, "main_pet", None) is None:
        return None

    prev = getattr(call_engine, "_pet_motion_sync", None)
    if isinstance(prev, PetVoiceMotionSync):
        prev.detach()

    sync = PetVoiceMotionSync(
        app,
        clock=clock,
        allow_in_test_mode=allow_in_test_mode,
    )

    state_sig = getattr(call_engine, "state_changed", None)
    level_sig = getattr(call_engine, "level_changed", None)
    if callable(getattr(state_sig, "connect", None)):
        state_sig.connect(sync.on_state_changed)
    if callable(getattr(level_sig, "connect", None)):
        level_sig.connect(sync.on_level_changed)

    sync._connected_engine = call_engine
    call_engine._pet_motion_sync = sync
    return sync


__all__ = [
    "DEFAULT_BOUNCE_COOLDOWN_S",
    "DEFAULT_BOUNCE_JUMP",
    "DEFAULT_BOUNCE_THRESHOLD",
    "PetVoiceMotionSync",
    "VALID_VOICE_STATES",
    "attach_pet_motion_sync",
]
