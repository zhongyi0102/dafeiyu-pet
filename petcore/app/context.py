# -*- coding: utf-8 -*-
"""petcore.app.context — PetApp 显式运行期依赖上下文。

`AppContext` 继承 `dict`，与旧的 `self._app_runtime = globals()` 下标访问
100% 兼容（`isinstance(..., dict)`、`ctx["KEY"]`、`ctx.get("KEY")` 均可用），
同时为新增代码提供显式只读属性（`ctx.app_dir` / `ctx.log` / `ctx.sv` 等）。

`build_app_context(overrides=...)` 显式声明并组装全部运行期依赖，替代
隐式 globals() 注入；所有键集中在此处声明，便于审计与单测。
"""
from __future__ import annotations

import copy
import ctypes
import datetime
import io
import logging
import math
import os
import random
import subprocess
import threading
import time
from typing import Any

import requests

from petcore import consts as _consts
from petcore.api_errors import http_error_message as _http_error_message
from petcore.pet.physics import DEFAULT_PHYSICS, sanitize_physics
from petcore.proactive import engine as _PRO
from petcore.proactive import screen as _PS
from petcore.source_launcher import desktop_launch_command, update_autostart
from petcore.todo import events as _TE
from petcore.vision import screen_vision as _SV

# 由 petcore.consts 显式注入的全部常量/纯函数键（一个都不能少）
_CONST_KEYS = (
    "ACTIONS", "ACTION_CATEGORY_LABELS", "ACTION_LABELS",
    "ANIMATION_MODE_CHOICES", "APP_DIR", "BIRTHDAY_LINES", "BUNDLE_DIR",
    "CARE_KINDS", "CHAT_PATH", "CONFIG_PATH", "DATA_STATE_DIR",
    "DEFAULT_REMIND_MIN_BY_KIND", "DND_DEFAULT", "DS_BASE_URL", "DS_MODEL",
    "FEATURES", "FESTIVAL_LINES", "FESTIVAL_MD", "LOOK_SCREEN_COOLDOWN",
    "LOOK_SCREEN_MIN_SELECTION", "LOOK_SCREEN_QUALITY_DEFAULT",
    "LOOK_SCREEN_QUALITY_MAX", "LOOK_SCREEN_QUALITY_MIN",
    "LOOK_SCREEN_SIDE_DEFAULT", "LOOK_SCREEN_SIDE_MAX", "LOOK_SCREEN_SIDE_MIN",
    "LOOK_SCREEN_TIMEOUT_DEFAULT", "LOOK_SCREEN_TIMEOUT_MAX",
    "LOOK_SCREEN_TIMEOUT_MIN", "LUNAR_FESTIVAL_DATES", "MAX_TOKENS_DEFAULT",
    "MOOD_ACTIONS", "MOOD_COOLDOWN_DEFAULT", "PET_HIDDEN", "PET_MODE_TEXT",
    "PET_TEMP_HIDDEN", "PET_VISIBLE", "REMINDERS", "REMIND_ACK_LINES",
    "REMIND_BUBBLE_HOLD", "REMIND_ICONS", "REMIND_ICON_CLOCK", "REMIND_LINES",
    "REMIND_QUEUE_GAP_SEC", "REMIND_SNOOZE_LINES", "REVISIT_TODAY_LINES",
    "REVISIT_YESTERDAY_LINES", "SCREENSHOT_CLASSES", "SCREENSHOT_PROCS",
    "SCREENSHOT_TITLE_HINTS", "SEASONAL_ACTIONS", "SEASONAL_AUTO_COOLDOWN",
    "SEASONAL_DEFAULT_ON", "SEASONAL_EFFECTS", "SHELL_CLASSES", "TEST_MODE",
    "TICK", "TODO_LINES", "TODO_MAX", "VISION_STYLE_DEFAULT",
    "VISION_SYSTEM_DEFAULT", "VISION_TOKENS_DEFAULT", "VISION_TOKENS_MAX",
    "VISION_TOKENS_MIN", "WORK_RESULT_HOLD", "WORK_STATES", "_FRAME_CACHE",
    "_RECT", "_default_remind_extras", "_default_usage", "_is_number",
    "_valid_hhmm", "action_has_frames", "action_spec", "affection_lines",
    "build_system_prompt", "calc_daily_max", "default_pet_name",
    "is_default_vision_system", "log", "mask_secrets", "persona_from_cfg",
    "vision_join", "vision_style_suffix",
)

# 可由 overrides 传入的 UI 窗口/特效类
_UI_KEYS = (
    "PetWindow", "ChatWindow", "SettingsWindow", "MemoryDialog",
    "SeasonalEffect",
)


class AppContext(dict):
    """PetApp 运行期依赖容器（dict 子类，兼容旧下标访问）。"""

    def declared_keys(self) -> frozenset[str]:
        """当前上下文声明的全部键。"""
        return frozenset(self.keys())

    def with_overrides(self, overrides: dict[str, Any] | None) -> "AppContext":
        """原地更新非 None 覆盖项并返回自身（便于链式调用）。"""
        if overrides:
            for key, value in overrides.items():
                if value is not None:
                    self[key] = value
        return self

    @property
    def app_dir(self):
        return self["APP_DIR"]

    @property
    def bundle_dir(self):
        return self["BUNDLE_DIR"]

    @property
    def test_mode(self):
        return self["TEST_MODE"]

    @property
    def config_path(self):
        return self["CONFIG_PATH"]

    @property
    def chat_path(self):
        return self["CHAT_PATH"]

    @property
    def data_state_dir(self):
        return self["DATA_STATE_DIR"]

    @property
    def log(self):
        return self["log"]

    @property
    def consts(self):
        return self["consts"]

    @property
    def pro(self):
        return self["PRO"]

    @property
    def ps(self):
        return self["PS"]

    @property
    def sv(self):
        return self["SV"]

    @property
    def te(self):
        return self["TE"]


def _stdlib_deps() -> dict[str, Any]:
    """标准库与三方库依赖。"""
    return {
        "copy": copy, "ctypes": ctypes, "datetime": datetime, "io": io,
        "logging": logging, "math": math, "os": os, "random": random,
        "requests": requests, "subprocess": subprocess,
        "threading": threading, "time": time,
    }


def _qt_deps() -> dict[str, Any]:
    """Qt 组件依赖（按需导入，避免纯逻辑层误触）。"""
    from PySide6.QtCore import (QBuffer, QEvent, QIODevice, QObject, QRect,
                                QTimer, Qt)
    from PySide6.QtGui import QCursor
    from PySide6.QtWidgets import (QApplication, QMenu, QMessageBox, QWidget)
    return {
        "QApplication": QApplication, "QBuffer": QBuffer, "QCursor": QCursor,
        "QEvent": QEvent, "QIODevice": QIODevice, "QMenu": QMenu,
        "QMessageBox": QMessageBox, "QObject": QObject, "QRect": QRect,
        "QTimer": QTimer, "QWidget": QWidget, "Qt": Qt,
    }


def _domain_deps() -> dict[str, Any]:
    """领域模块与服务。"""
    return {
        "consts": _consts, "P": _PRO, "PRO": _PRO, "PS": _PS,
        "SV": _SV, "TE": _TE,
        "desktop_launch_command": desktop_launch_command,
        "update_autostart": update_autostart,
        "sanitize_physics": sanitize_physics,
        "DEFAULT_PHYSICS": DEFAULT_PHYSICS,
        "_http_error_message": _http_error_message,
    }


def _const_deps() -> dict[str, Any]:
    """petcore.consts 显式常量/纯函数键。"""
    return {name: getattr(_consts, name) for name in _CONST_KEYS}


def _ui_deps(overrides: dict[str, Any]) -> dict[str, Any]:
    """UI 窗口/特效类：未由 overrides 传入时按需导入。"""
    out: dict[str, Any] = {}
    if overrides.get("PetWindow") is None:
        from petcore.pet.window import PetWindow
        out["PetWindow"] = PetWindow
    if overrides.get("ChatWindow") is None or overrides.get("MemoryDialog") is None:
        from petcore.chat import ChatWindow, MemoryDialog
        out.setdefault("ChatWindow", ChatWindow)
        out.setdefault("MemoryDialog", MemoryDialog)
    if overrides.get("SettingsWindow") is None:
        from petcore.settings import SettingsWindow
        out["SettingsWindow"] = SettingsWindow
    return out


def build_app_context(*, overrides: dict[str, Any] | None = None) -> AppContext:
    """显式组装 PetApp 运行期依赖上下文。"""
    ov = dict(overrides or {})
    data: dict[str, Any] = {}
    data.update(_stdlib_deps())
    data.update(_qt_deps())
    data.update(_domain_deps())
    data.update(_const_deps())
    data.update(_ui_deps(ov))
    ctx = AppContext(data)
    ctx.with_overrides(ov)
    return ctx
