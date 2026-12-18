# -*- coding: utf-8 -*-
"""petcore.island — 灵动岛、屏幕避让与歌词领域子包。

通过 PEP 562 延迟转发 widget.py 符号，既保证
`from petcore.island import IslandWindow, IslandController` 100% 兼容，
又避免导入纯逻辑子模块（state/avoidance/lyrics）时提前加载 Qt 窗口层。
"""


import importlib

_SUBMODULES = frozenset({
    "avoidance", "controller", "gesture_paint", "layout", "lyrics", "music",
    "panels", "screen_avoid", "state", "theme", "todo_table", "widget",
})


def __getattr__(name):
    if name.startswith("__") and name.endswith("__"):
        raise AttributeError(name)
    if name in _SUBMODULES:
        return importlib.import_module("petcore.island." + name)
    _w = importlib.import_module("petcore.island.widget")
    if hasattr(_w, name):
        return getattr(_w, name)
    raise AttributeError(f"module 'petcore.island' has no attribute {name!r}")
