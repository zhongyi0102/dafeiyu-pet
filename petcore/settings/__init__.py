# -*- coding: utf-8 -*-
"""petcore.settings — 设置窗口与声明式配置表单领域子包。

通过 PEP 562 延迟转发 window.py 符号，既保证 `from petcore.settings import SettingsWindow`
100% 兼容，又避免导入纯逻辑子模块（schema/data）时提前加载 Qt 窗口层。
"""
import importlib

_SUBMODULES = frozenset({
    "chat", "chat_service_mgr", "chat_tester", "context", "core_pages",
    "data", "general", "nav", "ocr_island", "partner", "persona",
    "pet_motion", "proactive", "proactive_test", "proactive_watch",
    "reminder", "schema", "schema_binder", "services", "vision",
    "vision_service_mgr", "vision_test", "voice", "voice_expressive", "wardrobe", "widgets",
    "window",
})


def __getattr__(name):
    if name.startswith("__") and name.endswith("__"):
        raise AttributeError(name)
    if name in _SUBMODULES:
        return importlib.import_module("petcore.settings." + name)
    _w = importlib.import_module("petcore.settings.window")
    if hasattr(_w, name):
        return getattr(_w, name)
    raise AttributeError(f"module 'petcore.settings' has no attribute {name!r}")
