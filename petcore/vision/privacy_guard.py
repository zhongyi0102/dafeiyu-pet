# -*- coding: utf-8 -*-
"""privacy_guard.py — 隐私避嫌双阈值滞后状态机与截屏瞬态隐身（纯逻辑，零 Qt）。

核心能力：
1. `check_private_window(title, proc, ...)`: 复用 `call_screen.is_private_window`，
   支持用户自定义扩展标题/进程黑名单关键词。
2. `PrivacyHysteresisGuard(enter_hits=2, exit_hits=3)`:
   - 连续命中隐私窗口 2 次 -> 切为 `PRIVATE`，返回 `enter_private` 事件（触发桌宠捂眼避嫌 + 暂停采样）；
   - 连续非隐私 3 次 -> 切为 `NORMAL`，返回 `exit_private` 事件（静默切回待机，不弹打扰气泡）。
3. `transient_capture_hide(hwnd)` / `exclude_window_from_capture(hwnd)`:
   Windows `SetWindowDisplayAffinity` 瞬态隐身封装，非 Windows / `DFY_TEST_MODE=1` / `hwnd<=0` 时安全 no-op。
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from contextlib import contextmanager
from dataclasses import dataclass
import os
import sys
import threading
from typing import Iterable, Iterator, Tuple

from petcore.vision.call_screen import is_private_window

STATE_NORMAL = "NORMAL"
STATE_PRIVATE = "PRIVATE"

EVENT_ENTER_PRIVATE = "enter_private"
EVENT_EXIT_PRIVATE = "exit_private"

WDA_NONE = 0x00
WDA_EXCLUDEFROMCAPTURE = 0x11

_GLOBAL_LOCK = threading.Lock()
_GLOBAL_PRIVACY_BLOCKED = False


def _norm_keywords(items: Iterable[str]) -> Tuple[str, ...]:
    seen: list[str] = []
    for raw in items or ():
        s = str(raw or "").strip().lower()
        if s and s not in seen:
            seen.append(s)
    return tuple(seen)


def check_private_window(
    title: object,
    proc: object = "",
    *,
    extra_title_keywords: Iterable[str] = (),
    extra_proc_keywords: Iterable[str] = (),
) -> bool:
    """判断窗口是否涉及敏感隐私（内置规则 + 用户自定义扩展黑名单）。"""
    if is_private_window(title, proc):
        return True
    t = str(title or "").strip().lower()
    p = str(proc or "").strip().lower()
    if p and extra_proc_keywords:
        if any(k in p for k in _norm_keywords(extra_proc_keywords)):
            return True
    if t and extra_title_keywords:
        if any(k in t for k in _norm_keywords(extra_title_keywords)):
            return True
    return False


@dataclass(frozen=True)
class PrivacyTransition:
    """单次窗口采样后的隐私避嫌状态转移结果。"""

    state: str
    event: str | None
    is_private: bool
    enter_streak: int
    exit_streak: int
    should_notify: bool = False
    pet_emotion: str = ""
    pause_capture: bool = False


class PrivacyHysteresisGuard:
    """双阈值滞后隐私避嫌状态机（默认连续 2 次进入，连续 3 次静默退出）。"""

    def __init__(
        self,
        enter_hits: int = 2,
        exit_hits: int = 3,
        *,
        extra_title_keywords: Iterable[str] = (),
        extra_proc_keywords: Iterable[str] = (),
        sync_global: bool = False,
    ) -> None:
        self.enter_hits = max(1, int(enter_hits))
        self.exit_hits = max(1, int(exit_hits))
        self._extra_title: Tuple[str, ...] = _norm_keywords(extra_title_keywords)
        self._extra_proc: Tuple[str, ...] = _norm_keywords(extra_proc_keywords)
        self._sync_global = bool(sync_global)
        self._state: str = STATE_NORMAL
        self._enter_streak: int = 0
        self._exit_streak: int = 0
        self._lock = threading.Lock()

    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    @property
    def is_private(self) -> bool:
        return self.state == STATE_PRIVATE

    def add_keywords(
        self,
        *,
        title_keywords: Iterable[str] = (),
        proc_keywords: Iterable[str] = (),
    ) -> None:
        with self._lock:
            self._extra_title = _norm_keywords((*self._extra_title, *title_keywords))
            self._extra_proc = _norm_keywords((*self._extra_proc, *proc_keywords))

    def reset(self) -> None:
        with self._lock:
            self._state = STATE_NORMAL
            self._enter_streak = 0
            self._exit_streak = 0
        if self._sync_global:
            set_global_privacy_state(False)

    def update(self, title: object, proc: object = "") -> PrivacyTransition:
        """输入当前前台窗口信息，推进滞后状态机并返回转移事件。"""
        with self._lock:
            hit = check_private_window(
                title,
                proc,
                extra_title_keywords=self._extra_title,
                extra_proc_keywords=self._extra_proc,
            )
            event: str | None = None
            pet_emotion = ""

            if self._state == STATE_NORMAL:
                self._exit_streak = 0
                if hit:
                    self._enter_streak += 1
                    if self._enter_streak >= self.enter_hits:
                        self._state = STATE_PRIVATE
                        self._enter_streak = 0
                        event = EVENT_ENTER_PRIVATE
                        pet_emotion = "blush_shy"
                else:
                    self._enter_streak = 0
            else:
                self._enter_streak = 0
                if hit:
                    self._exit_streak = 0
                else:
                    self._exit_streak += 1
                    if self._exit_streak >= self.exit_hits:
                        self._state = STATE_NORMAL
                        self._exit_streak = 0
                        event = EVENT_EXIT_PRIVATE
                        pet_emotion = "idle"

            is_priv = self._state == STATE_PRIVATE
            result = PrivacyTransition(
                state=self._state,
                event=event,
                is_private=is_priv,
                enter_streak=self._enter_streak,
                exit_streak=self._exit_streak,
                should_notify=False,
                pet_emotion=pet_emotion,
                pause_capture=is_priv,
            )

        if self._sync_global and event is not None:
            set_global_privacy_state(result.is_private)
        return result


def is_privacy_blocked_now() -> bool:
    """读取进程级当前是否处于隐私避嫌阻塞态。"""
    with _GLOBAL_LOCK:
        return _GLOBAL_PRIVACY_BLOCKED


def set_global_privacy_state(is_private: bool) -> None:
    """更新进程级隐私避嫌阻塞态（供视觉时间线与 Block C 门控共享）。"""
    global _GLOBAL_PRIVACY_BLOCKED
    with _GLOBAL_LOCK:
        _GLOBAL_PRIVACY_BLOCKED = bool(is_private)


def resolve_widget_hwnd(widget: object) -> int:
    """安全提取任意窗口对象的整数 HWND（零 Qt 导入，失败返回 0）。"""
    if widget is None:
        return 0
    try:
        win_id = getattr(widget, "winId", None)
        if callable(win_id):
            val = int(win_id())
            return val if val > 0 else 0
    except Exception:
        return 0
    return 0


def set_window_display_affinity(
    hwnd: int,
    affinity: int,
    *,
    allow_in_test_mode: bool = False,
) -> bool:
    """封装 Windows SetWindowDisplayAffinity；非 Windows / 测试模式 / 无效 hwnd 安全 no-op。"""
    try:
        hwnd_int = int(hwnd or 0)
    except (TypeError, ValueError):
        return False
    if hwnd_int <= 0:
        return False
    if sys.platform != "win32":
        return False
    if os.environ.get("DFY_TEST_MODE") == "1" and not allow_in_test_mode:
        return False
    try:
        user32 = ctypes.windll.user32
        ok = user32.SetWindowDisplayAffinity(
            wintypes.HWND(hwnd_int),
            wintypes.DWORD(int(affinity)),
        )
        return bool(ok)
    except Exception:
        return False


def exclude_window_from_capture(
    hwnd: int,
    *,
    allow_in_test_mode: bool = False,
) -> bool:
    """将指定窗口设为截屏不可见（WDA_EXCLUDEFROMCAPTURE），适用于 HUD 浮层。"""
    return set_window_display_affinity(
        hwnd,
        WDA_EXCLUDEFROMCAPTURE,
        allow_in_test_mode=allow_in_test_mode,
    )


@contextmanager
def transient_capture_hide(
    hwnd: int,
    *,
    allow_in_test_mode: bool = False,
) -> Iterator[bool]:
    """截屏瞬态隐身上下文：进入时设 WDA_EXCLUDEFROMCAPTURE，退出/异常时立即恢复 WDA_NONE。"""
    applied = set_window_display_affinity(
        hwnd,
        WDA_EXCLUDEFROMCAPTURE,
        allow_in_test_mode=allow_in_test_mode,
    )
    try:
        yield applied
    finally:
        if applied:
            set_window_display_affinity(
                hwnd,
                WDA_NONE,
                allow_in_test_mode=allow_in_test_mode,
            )
