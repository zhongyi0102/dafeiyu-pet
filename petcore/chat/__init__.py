# -*- coding: utf-8 -*-
"""petcore.chat — 聊天窗口、流式请求、会话、附件与气泡渲染领域子包。

通过 PEP 562 延迟转发 window.py 符号，既保证 `from petcore.chat import ChatWindow, LinesDialog`
100% 兼容，又避免导入纯逻辑子模块（attach/format/history）时提前加载 Qt 窗口层。
"""
import importlib

_SUBMODULES = frozenset({
    "agent_brain", "attach", "attachments", "audio", "audio_arbiter",
    "call_diary", "call_fast_tools", "composer_tools", "cover_cancel", "dialogs",
    "format", "growth_reply", "history", "incoming_call_card", "layout_ui",
    "memory", "message_view", "model_picker", "music_card", "music_player",
    "prompt_builder", "qss", "requests", "scroll_theme", "search_export",
    "sessions", "sing_dialog", "song_library_view", "stream_handler", "task_hub",
    "topbar", "voice_card", "widgets", "window", "workers",
})


def __getattr__(name):
    if name.startswith("__") and name.endswith("__"):
        raise AttributeError(name)
    if name in _SUBMODULES:
        return importlib.import_module("petcore.chat." + name)
    _w = importlib.import_module("petcore.chat.window")
    if hasattr(_w, name):
        return getattr(_w, name)
    raise AttributeError(f"module 'petcore.chat' has no attribute {name!r}")
