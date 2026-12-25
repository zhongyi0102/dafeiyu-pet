# -*- coding: utf-8 -*-
"""Wave 12 阶段 1.5 灵动岛单测：零误触交互、三态状态机、三边吸附、失焦收回、右键菜单与离屏冒烟。"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from types import SimpleNamespace

TESTDIR = os.path.join(tempfile.gettempdir(), "dfy-island-wave12")
shutil.rmtree(TESTDIR, ignore_errors=True)
os.makedirs(TESTDIR, exist_ok=True)
os.environ["DFY_APP_DIR"] = TESTDIR
os.environ["DFY_TEST_MODE"] = "1"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import petcore.consts as consts  # noqa: E402

assert consts.APP_DIR == TESTDIR

from petcore.island import dock_menu, gesture_paint  # noqa: E402
from petcore.island.gesture_paint import _base_fill_color  # noqa: E402
from petcore.island.hover_state import (  # noqa: E402
    COLLAPSED,
    HOVER_PREVIEW,
    OPEN,
    PINNED,
    STATES,
    HoverStateMachine,
)
from petcore.island.layout import DEFAULT_DISPLAY, snap_edge_for_point  # noqa: E402
from petcore.island.seg_bar import (  # noqa: E402
    DEFAULT_SEGMENT,
    SEGMENT_KEYS,
    resolve_segment,
    segment_index,
)
from petcore.island.theme import DEFAULT_THEME, THEMES, theme_key, theme_stylesheet  # noqa: E402


class TestMinimalFillFix:
    """验证 gesture_paint 的 minimal() 修复：非 minimal 时绝不把 muted 当背景。"""

    def test_non_minimal_uses_surface_not_muted(self):
        for key, theme in THEMES.items():
            assert _base_fill_color(theme, False) == theme.surface, key
            assert _base_fill_color(theme, False) != theme.muted, key
            assert _base_fill_color(theme, True) == theme.muted, key


class TestThemesThreeLayerPalette:
    """验证 5 套主题三层色阶字段完整、样式表与悬停/热区规则生成。"""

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
            assert "IslandPinBtn" in qss
            assert "IslandCollapseBtn" in qss
            assert 'QFrame#IslandCard[clickable="true"]:hover' in qss
            assert 'QFrame#IslandOverviewHero[clickable="true"]:hover' in qss
            assert "min-height: 28px" in qss and "font-size: 13px" in qss
            assert "IslandDockMenu" in dock_menu.menu_stylesheet(theme)


class TestHoverStateMachine:
    """验证无自动悬停展开、点击展开 / 钉住 / 失焦收回 / 提醒保护。"""

    def test_hover_never_auto_expands(self):
        assert HOVER_PREVIEW == OPEN
        assert STATES == (COLLAPSED, OPEN, PINNED)
        sm = HoverStateMachine()
        assert sm.state == COLLAPSED and not sm.expanded
        assert sm.hover_enter(1.0) is False
        assert sm.tick(1.0 + 99.0) == COLLAPSED
        assert sm.next_delay_ms(1.0) is None
        assert sm.hover_leave(2.0) is False
        assert sm.tick(999.0) == COLLAPSED

    def test_click_open_and_deactivate_or_outside_collapses(self):
        sm = HoverStateMachine()
        assert sm.click() is True
        assert sm.state == OPEN and sm.expanded and not sm.pinned and sm.in_preview
        assert sm.click() is False  # 已展开时重复点击不改变状态
        assert sm.deactivate() is True
        assert sm.state == COLLAPSED

        sm.click()
        assert sm.click(outside=True) is True
        assert sm.state == COLLAPSED

        sm.click()
        assert sm.escape() is True
        assert sm.state == COLLAPSED
        assert sm.click(collapse_button=True) is False

    def test_pin_persists_on_deactivate_until_unpin_or_close(self):
        sm = HoverStateMachine()
        assert sm.click() is True and sm.state == OPEN
        assert sm.toggle_pin() is True
        assert sm.state == PINNED and sm.pinned
        # 钉住后失焦与点岛外都不收回
        assert sm.deactivate() is False
        assert sm.click(outside=True) is False
        assert sm.state == PINNED
        # 取消钉住回到 open，随后失焦才收回
        assert sm.toggle_pin() is True
        assert sm.state == OPEN
        assert sm.deactivate() is True
        assert sm.state == COLLAPSED

        sm.click()
        sm.toggle_pin()
        assert sm.escape() is True and sm.state == COLLAPSED

        sm.click()
        sm.toggle_pin()
        assert sm.click(collapse_button=True) is True
        assert sm.state == COLLAPSED

    def test_reminder_protects_from_deactivate_escape_and_close(self):
        sm = HoverStateMachine()
        assert sm.set_reminder(True) == PINNED
        assert sm.deactivate() is False
        assert sm.escape() is False
        assert sm.click(outside=True) is False
        assert sm.click(collapse_button=True) is False
        assert sm.collapse() is False
        assert sm.toggle_pin() is False
        assert sm.state == PINNED
        assert sm.set_reminder(False) == COLLAPSED

        # 从 open 进入提醒，结束后回到 open
        sm2 = HoverStateMachine()
        sm2.click()
        assert sm2.set_reminder(True) == PINNED
        assert sm2.set_reminder(False) == OPEN


class TestSnapEdgeForPoint:
    """验证顶 / 左 / 右三边吸附与 offset 范围换算。"""

    AREA = (0, 0, 1920, 1080)

    def test_top_center_and_offset_direction(self):
        result = snap_edge_for_point(self.AREA, (960, 10), DEFAULT_DISPLAY)
        assert result == {"dock": "top", "offset": 0}
        left = snap_edge_for_point(self.AREA, (100, 10), DEFAULT_DISPLAY)
        right = snap_edge_for_point(self.AREA, (1820, 10), DEFAULT_DISPLAY)
        assert left["dock"] == "top" and right["dock"] == "top"
        assert left["offset"] < 0 < right["offset"]
        assert -100 <= left["offset"] <= 100
        assert -100 <= right["offset"] <= 100

    def test_left_and_right_edges_snap(self):
        left = snap_edge_for_point(self.AREA, (5, 500), DEFAULT_DISPLAY)
        assert left["dock"] == "left"
        assert isinstance(left["offset"], int) and -100 <= left["offset"] <= 100
        right = snap_edge_for_point(self.AREA, (1915, 500), DEFAULT_DISPLAY)
        assert right["dock"] == "right"
        assert isinstance(right["offset"], int) and -100 <= right["offset"] <= 100
        low = snap_edge_for_point(self.AREA, (0, 0), DEFAULT_DISPLAY)
        high = snap_edge_for_point(self.AREA, (1919, 1079), DEFAULT_DISPLAY)
        assert low["offset"] == -100 and high["offset"] == 100

    def test_top_band_and_closer_edge_rules(self):
        # 顶部 90px 贴顶带内，距顶更近 → 顶部
        top_band = snap_edge_for_point(self.AREA, (100, 50), DEFAULT_DISPLAY)
        assert top_band["dock"] == "top"
        # 不在贴顶带内、靠左 → 左侧
        below_band = snap_edge_for_point(self.AREA, (100, 200), DEFAULT_DISPLAY)
        assert below_band["dock"] == "left"
        # 距顶缘比左右缘更近 → 顶部（即使不在贴顶带内）
        near_top = snap_edge_for_point(self.AREA, (60, 40), DEFAULT_DISPLAY)
        assert near_top["dock"] == "top"
        # 离三边都远 → 顶部
        middle = snap_edge_for_point(self.AREA, (960, 540), DEFAULT_DISPLAY)
        assert middle == {"dock": "top", "offset": 0}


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
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication

        from petcore.island.seg_bar import SegmentedBar

        app = QApplication.instance() or QApplication(sys.argv[:1])
        assert app is not None
        bar = SegmentedBar()
        seen: list[str] = []
        bar.changed.connect(seen.append)
        assert bar.current() == "overview"
        for key in SEGMENT_KEYS:
            assert bar.button(key).cursor().shape() == Qt.CursorShape.PointingHandCursor
        bar.set_current("todo", emit=True)
        assert bar.current() == "daily"
        assert seen == ["daily"]
        bar.set_current("bluetooth", emit=True)
        assert bar.current() == "status"
        assert seen == ["daily", "status"]
        bar.deleteLater()


def _make_owner(app):
    calls: list[dict] = []
    settings_calls: list[str] = []
    responses: list[str] = []

    def set_display(changes):
        calls.append(dict(changes))
        owner.state.data["display"].update(changes)
        return True

    owner = SimpleNamespace(
        app=SimpleNamespace(_app_runtime={"TEST_MODE": True},
                            open_settings=lambda: settings_calls.append("app")),
        state=SimpleNamespace(data={"theme": "obsidian", "display": dict(DEFAULT_DISPLAY)}),
        animations_on=lambda: False,
        target_screen=lambda: app.primaryScreen(),
        set_display_options=set_display,
        open_settings=lambda page: settings_calls.append(page),
        on_capsule_control=lambda _action: None,
        control_folia=lambda _action: None,
        handle_header_click=lambda: False,
        add_todo=lambda: None,
        edit_todo=lambda *_args: None,
        open_todo_manager=lambda: None,
        respond=lambda choice: responses.append(choice),
        weather_action=lambda: None,
        open_weather_settings=lambda: None,
        query_bluetooth=lambda: None,
        open_bluetooth_settings=lambda: None,
        sync_bluetooth=lambda *_args, **_kw: None,
        refresh=lambda: None,
        _refresh_health_status=lambda: None,
        play_reminder_sound=lambda *_args: None,
        _editing=False,
        signals=SimpleNamespace(display_changed=SimpleNamespace(emit=lambda: None)),
    )
    owner.calls = calls
    owner.settings_calls = settings_calls
    owner.responses = responses
    return owner


def _send_deactivate(app, win):
    from PySide6.QtCore import QEvent

    app.sendEvent(win, QEvent(QEvent.Type.WindowDeactivate))


class TestIslandWindowInteractions:
    """离屏冒烟：5 主题、4 分段、悬停不展开、点击展开、失焦/钉住/提醒、右键菜单与拖动吸附。"""

    def test_themes_segments_hover_and_deactivate(self):
        from PySide6.QtCore import QEvent, QPointF
        from PySide6.QtGui import QEnterEvent
        from PySide6.QtWidgets import QApplication

        from petcore.island.widget import IslandWindow

        app = QApplication.instance() or QApplication(sys.argv[:1])
        owner = _make_owner(app)
        win = IslandWindow(owner)
        try:
            for key in THEMES:
                owner.state.data["theme"] = key
                win.apply_theme()
                assert win.theme is THEMES[key]
            for seg in ("overview", "daily", "music", "status", "todo", "bluetooth"):
                win.select_segment(seg)
            for seg in SEGMENT_KEYS:
                win.select_segment(seg)
                assert win.seg_bar.current() == seg

            # 悬停只提亮，不自动展开
            app.sendEvent(win, QEnterEvent(QPointF(5, 5), QPointF(5, 5), QPointF(5, 5)))
            assert win._hovered is True
            assert win.expanded is False
            win.grab()  # 触发 paintEvent 悬停描边分支
            app.sendEvent(win, QEvent(QEvent.Type.Leave))
            assert win._hovered is False

            # 点击展开 → 失焦自动收回
            win.toggle()
            assert win.expanded is True
            assert win._hover_machine.state == OPEN
            _send_deactivate(app, win)
            assert win.expanded is False
            assert win._hover_machine.state == COLLAPSED

            win.set_expanded(True)
            assert win.expanded is True
            win.collapse_btn.click()
            assert win.expanded is False
        finally:
            win.close()
            win.deleteLater()

    def test_pin_toggle_and_reminder_protection(self):
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent
        from PySide6.QtWidgets import QApplication

        from petcore.island.widget import IslandWindow

        app = QApplication.instance() or QApplication(sys.argv[:1])
        owner = _make_owner(app)
        win = IslandWindow(owner)
        try:
            win.toggle()
            assert win.expanded and win._hover_machine.state == OPEN
            win.pin_btn.click()
            assert win._hover_machine.state == PINNED and win.pin_btn.isChecked()
            _send_deactivate(app, win)
            assert win.expanded is True  # 钉住后失焦不收回
            win.pin_btn.click()
            assert win._hover_machine.state == OPEN and not win.pin_btn.isChecked()
            esc = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
            app.sendEvent(win, esc)
            assert win.expanded is False and win._hover_machine.state == COLLAPSED

            win.set_expanded(True)
            win.pin_btn.click()
            win.collapse_btn.click()
            assert win.expanded is False

            # 提醒期间失焦与 Esc 都不误收回
            win.set_expanded(True)
            win.reminder = {"kind": "water", "text": "该喝水了"}
            win._hover_machine.set_reminder(True)
            _send_deactivate(app, win)
            assert win.expanded is True
            app.sendEvent(win, esc)
            assert win.expanded is True
            assert owner.responses == ["snooze"]
            win.reminder = None
            win._hover_machine.set_reminder(False)
            win.set_expanded(False)
            assert win.expanded is False
        finally:
            win.close()
            win.deleteLater()

    def test_expanded_bar_buttons_and_cursors(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication

        from petcore.island.widget import IslandWindow

        app = QApplication.instance() or QApplication(sys.argv[:1])
        owner = _make_owner(app)
        win = IslandWindow(owner)
        try:
            hand = Qt.CursorShape.PointingHandCursor
            assert win.wake_btn.text() == "🐟" and win.wake_btn.size().width() == 30
            assert win.pin_btn.text() == "📌" and win.pin_btn.size().width() == 30
            assert win.collapse_btn.text() == "✕" and win.collapse_btn.size().width() == 28
            for button in (win.wake_btn, win.pin_btn, win.collapse_btn):
                assert button.cursor().shape() == hand
            assert win.wake_btn.height() == 30 and win.pin_btn.height() == 30
            assert win.collapse_btn.height() == 28
            win.set_expanded(True)
            assert win.expanded_bar.isHidden() is False
            assert win.overview_hero.cursor().shape() == hand
            assert win.overview_hero.property("clickable") is True
        finally:
            win.close()
            win.deleteLater()

    def test_right_click_menu_construction_and_actions(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtGui import QContextMenuEvent
        from PySide6.QtWidgets import QApplication

        from petcore.island.widget import IslandWindow

        app = QApplication.instance() or QApplication(sys.argv[:1])
        owner = _make_owner(app)
        win = IslandWindow(owner)
        try:
            menu = dock_menu.build_dock_menu(win)
            try:
                labels = {a.text(): a for a in menu.actions() if a.text()}
                assert set(labels) == {"停靠到顶部", "停靠到左侧", "停靠到右侧", "位置居中",
                                       "打开灵动岛设置", "切换精简/标准态", "恢复默认尺寸"}
                assert labels["停靠到顶部"].isCheckable() and labels["停靠到顶部"].isChecked()
                assert not labels["停靠到左侧"].isChecked()
                labels["停靠到左侧"].trigger()
                assert owner.calls[-1] == {"dock": "left"}
                assert owner.state.data["display"]["dock"] == "left"
                labels["位置居中"].trigger()
                assert owner.calls[-1] == {"offset": 0}
                labels["打开灵动岛设置"].trigger()
                assert owner.settings_calls == ["island"]
            finally:
                menu.deleteLater()

            # 右键事件路由到快捷菜单（替身避免阻塞 exec）
            seen: list[QPoint] = []
            original = dock_menu.show_dock_menu
            dock_menu.show_dock_menu = lambda _w, pos: seen.append(pos)
            try:
                event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(4, 4), QPoint(120, 40))
                app.sendEvent(win.header, event)
            finally:
                dock_menu.show_dock_menu = original
            assert seen == [QPoint(120, 40)]
        finally:
            win.close()
            win.deleteLater()

    def test_follow_drag_snaps_to_left_then_right(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QApplication

        from petcore.island.layout import snap_edge_for_point
        from petcore.island.widget import IslandWindow

        app = QApplication.instance() or QApplication(sys.argv[:1])
        owner = _make_owner(app)
        win = IslandWindow(owner)
        try:
            win.show()
            app.processEvents()
            assert win.isVisible()
            area = win._screen.availableGeometry()
            start = win.pos() + QPoint(win.width() // 2, win.height() // 2)
            win._begin_position_gesture(start)
            assert win._position_gesture is not None and not win._position_gesture["armed"]
            pos0 = win.pos()
            # 移动超过 6px 立即跟手拖动，无需等待 500ms
            moved = start + QPoint(10, 0)
            win._move_position_gesture(moved)
            assert win._position_gesture["armed"] is True
            assert win.pos() == pos0 + QPoint(10, 0)
            target = QPoint(area.left() + 3, area.top() + area.height() // 2)
            win._finish_position_gesture(target)
            assert win._position_gesture is None
            assert owner.calls[-1]["dock"] == "left"
            assert -100 <= owner.calls[-1]["offset"] <= 100
            assert owner.state.data["display"]["dock"] == "left"

            # 展开态顶栏拖动（toggle=False）松手吸附右侧
            win.set_expanded(True)
            assert win.expanded
            bar_start = win.pos() + QPoint(win.width() // 2, 10)
            gesture_paint._begin_position_gesture(win, bar_start, toggle=False)
            win._move_position_gesture(bar_start + QPoint(0, 12))
            right_point = QPoint(area.right() - 3, area.top() + area.height() // 2)
            win._finish_position_gesture(right_point)
            assert owner.calls[-1]["dock"] == "right"
            assert win.expanded is True  # 拖动不误触收起/展开切换
            expected = snap_edge_for_point((area.x(), area.y(), area.width(), area.height()),
                                           (right_point.x(), right_point.y()),
                                           owner.state.data["display"])
            assert expected["dock"] == "right"
        finally:
            win.close()
            win.deleteLater()

    def test_qwindow_mouse_press_does_not_collapse_and_seg_clicks_switch_pages(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication

        from petcore.island.widget import IslandWindow

        app = QApplication.instance() or QApplication(sys.argv[:1])
        win = IslandWindow(_make_owner(app))
        try:
            win.show()
            win.set_expanded(True)
            app.processEvents()
            assert win.expanded is True
            assert win._hover_machine.state == OPEN
            wh = win.windowHandle()
            if wh is not None:
                ev = QMouseEvent(
                    QMouseEvent.Type.MouseButtonPress, QPoint(120, 20), QPoint(120, 20),
                    Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                    Qt.KeyboardModifier.NoModifier,
                )
                app.sendEvent(wh, ev)
                app.processEvents()
            assert win.expanded is True
            for key, idx in (("daily", 1), ("music", 2), ("status", 3), ("overview", 0)):
                QTest.mouseClick(win.seg_bar.button(key), Qt.MouseButton.LeftButton)
                app.processEvents()
                assert win.tabs.currentIndex() == idx
                assert win.seg_bar.current() == key
                assert win.expanded is True
        finally:
            win.close()
            win.deleteLater()
