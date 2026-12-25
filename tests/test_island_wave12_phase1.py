# -*- coding: utf-8 -*-
"""Wave 12 阶段 1 灵动岛重塑单测：底色 Bug 修复、三层主题、悬停状态机、4 分段与兼容映射。"""
from __future__ import annotations

import os
import sys

os.environ.setdefault("DFY_TEST_MODE", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from petcore.island.gesture_paint import _base_fill_color
from petcore.island.hover_state import (
    COLLAPSED,
    HOVER_DELAY_S,
    HOVER_PREVIEW,
    LEAVE_DELAY_S,
    PINNED,
    HoverStateMachine,
)
from petcore.island.seg_bar import (
    DEFAULT_SEGMENT,
    SEGMENT_KEYS,
    resolve_segment,
    segment_index,
)
from petcore.island.theme import DEFAULT_THEME, THEMES, theme_key, theme_stylesheet


class TestMinimalFillFix:
    """验证 gesture_paint 的 minimal() 修复：非 minimal 时绝不把 muted 当背景。"""

    def test_non_minimal_uses_surface_not_muted(self):
        for key, theme in THEMES.items():
            assert _base_fill_color(theme, False) == theme.surface, key
            assert _base_fill_color(theme, False) != theme.muted, key
            assert _base_fill_color(theme, True) == theme.muted, key


class TestThemesThreeLayerPalette:
    """验证 5 套主题三层色阶字段完整与样式表生成。"""

    def test_all_five_themes_have_three_layer_fields(self):
        assert set(THEMES.keys()) == {"obsidian", "classic", "apricot", "mint", "sakura"}
        assert DEFAULT_THEME == "obsidian"
        assert theme_key("unknown") == DEFAULT_THEME
        for key, theme in THEMES.items():
            assert theme.surface.startswith("#"), key
            assert theme.card.startswith("#"), key
            assert theme.card_border.startswith("#"), key
            assert theme.highlight.startswith("#"), key
            assert theme.badge.startswith("#"), key
            assert 200 <= theme.surface_alpha <= 255, key
            assert theme.surface.lower() != theme.text.lower(), key
            qss = theme_stylesheet(theme, "Microsoft YaHei")
            assert "IslandCard" in qss
            assert "IslandSegBar" in qss
            assert "IslandWakeBadge" in qss


class TestHoverStateMachine:
    """验证悬停预览 / 点击锁定 / 移出收回 / Esc / 提醒保护状态机。"""

    def test_hover_preview_and_leave_collapse(self):
        sm = HoverStateMachine()
        assert sm.state == COLLAPSED
        assert not sm.expanded

        sm.hover_enter(1.0)
        assert sm.tick(1.0 + HOVER_DELAY_S * 0.5) == COLLAPSED
        assert sm.tick(1.0 + HOVER_DELAY_S) == HOVER_PREVIEW
        assert sm.expanded and sm.in_preview and not sm.pinned

        # 移出后 350ms 内重新移入则不收回
        sm.hover_leave(2.0)
        assert sm.tick(2.0 + LEAVE_DELAY_S * 0.5) == HOVER_PREVIEW
        sm.hover_enter(2.1)
        assert sm.tick(2.0 + LEAVE_DELAY_S + 0.5) == HOVER_PREVIEW

        # 真正移出满 350ms 后收回
        sm.hover_leave(3.0)
        assert sm.tick(3.0 + LEAVE_DELAY_S) == COLLAPSED
        assert not sm.expanded

    def test_click_pins_and_outside_or_escape_collapses(self):
        sm = HoverStateMachine()
        assert sm.click() is True
        assert sm.state == PINNED and sm.pinned

        # 锁定态移出不会自动收回
        sm.hover_leave(1.0)
        assert sm.tick(10.0) == PINNED

        # 岛外点击收回
        assert sm.click(outside=True) is True
        assert sm.state == COLLAPSED

        # 悬停预览下点击 → 锁定，Esc → 收回
        sm.enter_preview()
        assert sm.click() is True
        assert sm.state == PINNED
        assert sm.escape() is True
        assert sm.state == COLLAPSED

    def test_reminder_protects_from_auto_collapse_and_escape(self):
        sm = HoverStateMachine()
        assert sm.set_reminder(True) == PINNED
        assert sm.escape() is False
        assert sm.click(outside=True) is False
        assert sm.click(collapse_button=True) is False
        sm.hover_leave(1.0)
        assert sm.tick(99.0) == PINNED
        assert sm.set_reminder(False) == COLLAPSED


class TestSegmentedBarMapping:
    """验证 4 分段与旧版 5 个 tab 名称的向后兼容映射。"""

    def test_legacy_aliases_map_to_four_segments(self):
        assert SEGMENT_KEYS == ("overview", "daily", "music", "status")
        assert DEFAULT_SEGMENT == "overview"
        assert resolve_segment(None) == "overview"
        assert resolve_segment("overview") == "overview"
        assert resolve_segment("todo") == "daily"
        assert resolve_segment("health") == "daily"
        assert resolve_segment("待办") == "daily"
        assert resolve_segment("健康") == "daily"
        assert resolve_segment("music") == "music"
        assert resolve_segment("歌单") == "music"
        assert resolve_segment("weather") == "status"
        assert resolve_segment("bluetooth") == "status"
        assert resolve_segment("天气") == "status"
        assert resolve_segment("蓝牙") == "status"
        assert segment_index("todo") == 1
        assert segment_index("music") == 2
        assert segment_index("bluetooth") == 3

    def test_segmented_bar_widget_switches_cleanly(self):
        from PySide6.QtWidgets import QApplication

        from petcore.island.seg_bar import SegmentedBar

        app = QApplication.instance() or QApplication(sys.argv[:1])
        assert app is not None
        bar = SegmentedBar()
        seen: list[str] = []
        bar.changed.connect(seen.append)
        assert bar.current() == "overview"
        bar.set_current("todo", emit=True)
        assert bar.current() == "daily"
        assert seen == ["daily"]
        bar.set_current("bluetooth", emit=True)
        assert bar.current() == "status"
        assert seen == ["daily", "status"]
        bar.deleteLater()

    def test_island_window_instantiates_and_switches_themes_and_segments(self):
        from types import SimpleNamespace
        from PySide6.QtWidgets import QApplication

        from petcore.island.layout import DEFAULT_DISPLAY
        from petcore.island.widget import IslandWindow

        app = QApplication.instance() or QApplication(sys.argv[:1])
        assert app is not None
        owner = SimpleNamespace(
            app=SimpleNamespace(_app_runtime={"TEST_MODE": True}),
            state=SimpleNamespace(data={"theme": "obsidian", "display": dict(DEFAULT_DISPLAY)}),
            animations_on=lambda: False,
            target_screen=lambda: app.primaryScreen(),
            set_display_options=lambda _changes: None,
            on_capsule_control=lambda _action: None,
            control_folia=lambda _action: None,
            handle_header_click=lambda: None,
            add_todo=lambda: None,
            edit_todo=lambda *_args: None,
            open_todo_manager=lambda: None,
            respond=lambda _choice: None,
            weather_action=lambda: None,
            open_weather_settings=lambda: None,
            query_bluetooth=lambda: None,
            open_bluetooth_settings=lambda: None,
            sync_bluetooth=lambda: None,
            open_settings=lambda *_args: None,
            refresh=lambda: None,
        )
        win = IslandWindow(owner)
        try:
            for key in THEMES:
                owner.state.data["theme"] = key
                win.apply_theme()
                assert win.theme is THEMES[key]
            for seg in ("overview", "daily", "music", "status", "todo", "bluetooth"):
                win.select_segment(seg)
            win.set_expanded(True)
            assert win.expanded is True
            win.set_expanded(False)
            assert win.expanded is False
        finally:
            win.close()
            win.deleteLater()
