# -*- coding: utf-8 -*-
"""dock_menu.py — 灵动岛右键快捷菜单：停靠边切换 / 位置居中 / 打开设置。"""
from __future__ import annotations

from PySide6.QtWidgets import QMenu

from petcore.island import resize_grip

DOCK_CHOICES = (("top", "停靠到顶部"), ("left", "停靠到左侧"), ("right", "停靠到右侧"))
COMPACT_LABEL = "切换精简/标准态"
RESET_SIZE_LABEL = "恢复默认尺寸"
CENTER_LABEL = "位置居中"
SETTINGS_LABEL = "打开灵动岛设置"
_MENU_QSS = """
QMenu#IslandDockMenu { background: %(control)s; color: %(text)s; border: 1px solid %(card_border)s;
    border-radius: 10px; padding: 6px; }
QMenu#IslandDockMenu::item { padding: 5px 18px; border-radius: 6px; }
QMenu#IslandDockMenu::item:selected { background: %(hover)s; }
QMenu#IslandDockMenu::separator { height: 1px; background: %(border)s; margin: 4px 6px; }
"""


def menu_stylesheet(theme):
    return _MENU_QSS % {
        "control": theme.control, "text": theme.text, "card_border": theme.card_border,
        "hover": theme.hover, "border": theme.border,
    }


def apply_display_changes(window, changes):
    """保存显示偏好并平滑贴边；保存失败恢复原位置。返回是否成功。"""
    window._pending_snap_anim = True
    ok = window.owner.set_display_options(changes)
    if ok is False:
        window._pending_snap_anim = False
        window.place()
        return False
    if getattr(window, "_pending_snap_anim", False):
        window._pending_snap_anim = False
        window.place(animate=True)
    return True


def open_island_settings(window):
    """优先 owner.open_settings("island")，否则退回 owner.app.open_settings()。"""
    owner = getattr(window, "owner", None)
    callback = getattr(owner, "open_settings", None)
    if callable(callback):
        callback("island")
        return True
    app = getattr(owner, "app", None)
    callback = getattr(app, "open_settings", None)
    if callable(callback):
        callback()
        return True
    return False


def _add_island_quiet_menu(menu, window):
    """灵动岛右键菜单的「安静模式」子菜单；宿主 app 未实现时静默跳过。"""
    app = getattr(getattr(window, "owner", None), "app", None)
    if not callable(getattr(app, "set_quiet_hours", None)):
        return
    if not callable(getattr(app, "set_quiet_until_tomorrow", None)):
        return
    if not callable(getattr(app, "clear_quiet_mode", None)):
        return
    sub = menu.addMenu("安静模式")
    a1 = sub.addAction("安静 1 小时（只动不冒泡）")
    a1.triggered.connect(lambda: app.set_quiet_hours(1.0))
    a2 = sub.addAction("安静到明天（08:00）")
    a2.triggered.connect(lambda: app.set_quiet_until_tomorrow())
    a3 = sub.addAction("恢复主动陪伴")
    a3.triggered.connect(lambda: app.clear_quiet_mode())
    return sub


def build_dock_menu(window):
    """构造右键快捷菜单（不弹出，供事件处理与单测复用）。"""
    menu = QMenu(window)
    menu.setObjectName("IslandDockMenu")
    theme = getattr(window, "theme", None)
    if theme is not None:
        menu.setStyleSheet(menu_stylesheet(theme))
    display = window.owner.state.data.get("display") or {}
    current = display.get("dock", "top")
    for key, label in DOCK_CHOICES:
        action = menu.addAction(label)
        action.setCheckable(True)
        action.setChecked(current == key)
        action.triggered.connect(lambda _checked=False, k=key: apply_display_changes(window, {"dock": k}))
    menu.addSeparator()
    compact = menu.addAction(COMPACT_LABEL)
    compact.triggered.connect(lambda _checked=False: resize_grip.toggle_compact_mode(window))
    reset_size = menu.addAction(RESET_SIZE_LABEL)
    reset_size.triggered.connect(
        lambda _checked=False: apply_display_changes(window, {"custom_width": 0, "custom_height": 0}))
    center = menu.addAction(CENTER_LABEL)
    center.triggered.connect(lambda _checked=False: apply_display_changes(window, {"offset": 0}))
    if _add_island_quiet_menu(menu, window) is not None:
        menu.addSeparator()
    settings = menu.addAction(SETTINGS_LABEL)
    settings.triggered.connect(lambda _checked=False: open_island_settings(window))
    return menu


def show_dock_menu(window, global_pos):
    """在指定全局坐标弹出菜单；弹出期间屏蔽失焦自动收起。"""
    menu = build_dock_menu(window)
    window._menu_open = True
    try:
        menu.exec(global_pos)
    finally:
        window._menu_open = False
        menu.deleteLater()
