# -*- coding: utf-8 -*-
"""Wave 14 Slice 2 灵动岛单测：自由拖拽调尺寸、分段记忆、精简/标准态切换与右键菜单。"""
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

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from petcore.island import dock_menu, resize_grip  # noqa: E402
from petcore.island.layout import (  # noqa: E402
    DEFAULT_DISPLAY,
    display_options,
    placement,
)

AREA = (0, 0, 1920, 1080)


def _qt_app():
    return QApplication.instance() or QApplication(sys.argv[:1])


def _make_owner(app):
    calls: list[dict] = []

    def set_display(changes):
        calls.append(dict(changes))
        owner.state.data["display"].update(changes)
        return True

    owner = SimpleNamespace(
        app=SimpleNamespace(_app_runtime={"TEST_MODE": True},
                            open_settings=lambda *_a: None),
        state=SimpleNamespace(data={"theme": "obsidian", "display": dict(DEFAULT_DISPLAY)}),
        animations_on=lambda: False,
        target_screen=lambda: app.primaryScreen(),
        set_display_options=set_display,
        open_settings=lambda page: None,
        on_capsule_control=lambda _action: None,
        control_folia=lambda _action: None,
        handle_header_click=lambda: False,
        add_todo=lambda: None,
        quick_add_todo=lambda text: True,
        complete_todo=lambda todo_id: True,
        checkin_health=lambda kind: True,
        edit_todo=lambda *_args: None,
        open_todo_manager=lambda *_a, **_kw: None,
        respond=lambda choice: None,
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
    return owner


class TestLayoutDisplayOptions:
    def test_defaults_and_backward_compatible_fields(self):
        defaults = display_options(None)
        assert defaults["custom_width"] == 0
        assert defaults["custom_height"] == 0
        assert defaults["compact_mode"] is False
        assert defaults["last_segment"] == "overview"
        legacy = display_options({"dock": "left", "size": 110, "offset": 20})
        assert legacy["dock"] == "left" and legacy["custom_width"] == 0
        assert legacy["compact_mode"] is False and legacy["last_segment"] == "overview"

    def test_custom_size_clamps_and_ignores_bad_types(self):
        assert display_options({"custom_width": 0})["custom_width"] == 0
        assert display_options({"custom_width": 100})["custom_width"] == 360
        assert display_options({"custom_width": 9999})["custom_width"] == 680
        assert display_options({"custom_width": 500})["custom_width"] == 500
        assert display_options({"custom_width": True})["custom_width"] == 0
        assert display_options({"custom_width": "500"})["custom_width"] == 0
        assert display_options({"custom_height": 0})["custom_height"] == 0
        assert display_options({"custom_height": 50})["custom_height"] == 220
        assert display_options({"custom_height": 9999})["custom_height"] == 620
        assert display_options({"custom_height": 400})["custom_height"] == 400
        assert display_options({"custom_height": False})["custom_height"] == 0

    def test_compact_and_last_segment_validation(self):
        assert display_options({"compact_mode": True})["compact_mode"] is True
        assert display_options({"compact_mode": 1})["compact_mode"] is False
        for key in ("overview", "daily", "music", "status"):
            assert display_options({"last_segment": key})["last_segment"] == key
        assert display_options({"last_segment": "bogus"})["last_segment"] == "overview"
        assert display_options({"last_segment": 3})["last_segment"] == "overview"


class TestLayoutPlacement:
    def test_custom_width_and_height_replace_defaults(self):
        x, y, w, h = placement(AREA, {"custom_width": 520, "custom_height": 300}, expanded=True)
        assert (w, h) == (520, 300)
        assert x >= 0 and y >= 0
        # 缩放与可用空间约束仍然生效
        _, _, w2, h2 = placement(AREA, {"custom_width": 500, "custom_height": 300, "size": 120},
                                 expanded=True)
        assert (w2, h2) == (600, 360)
        _, _, w3, h3 = placement((0, 0, 400, 300), {"custom_width": 680, "custom_height": 620},
                                 expanded=True)
        assert w3 <= 384 and h3 <= 284

    def test_content_width_and_height_bounds_with_custom(self):
        _, _, w, h = placement(AREA, {"custom_width": 500}, expanded=True, content_width=650)
        assert w == 650
        _, _, w2, _h2 = placement(AREA, {"custom_width": 500}, expanded=True, content_width=300)
        assert w2 == 500
        _, _, _w3, h3 = placement(AREA, {"custom_height": 300}, expanded=True, content_height=500)
        assert h3 == 300
        _, _, _w4, h4 = placement(AREA, {"custom_height": 300}, expanded=True, content_height=180)
        assert h4 == 180

    def test_compact_mode_narrows_width_and_ignores_custom_height(self):
        _, _, w, h = placement(AREA, {"compact_mode": True}, expanded=True)
        assert w == 360 and h < 410
        _, _, w2, h2 = placement(AREA, {"compact_mode": True, "custom_width": 600,
                                        "custom_height": 600}, expanded=True)
        assert w2 == 380 and h2 == 320
        _, _, w3, h3 = placement(AREA, {"compact_mode": True, "size": 120}, expanded=True)
        assert w3 == 432 and h3 == 384
        # 折叠态与提醒态不受 custom/compact 影响
        _, _, wc, _hc = placement(AREA, {"custom_width": 600, "compact_mode": True}, expanded=False)
        assert wc == 280
        _, _, wr, hr = placement(AREA, {"compact_width": 400, "custom_height": 600,
                                        "compact_mode": True}, expanded=True, reminder=True)
        assert wr == 460 and hr == 540


class TestIslandWindowWave14:
    def test_remember_and_restore_last_segment(self):
        from petcore.island.widget import IslandWindow

        app = _qt_app()
        owner = _make_owner(app)
        win = IslandWindow(owner)
        try:
            win.select_segment("music")
            assert owner.state.data["display"]["last_segment"] == "music"
            win.set_expanded(True)
            assert win.tabs.currentIndex() == 2
            win.set_expanded(False)
            # 模拟下次展开：状态记住 daily，但当前页被重置到 overview
            win.tabs.blockSignals(True)
            win.tabs.setCurrentIndex(0)
            win.tabs.blockSignals(False)
            owner.state.data["display"]["last_segment"] = "daily"
            win.set_expanded(True)
            assert win.tabs.currentIndex() == 1
            assert win.seg_bar.current() == "daily"
        finally:
            win.close()
            win.deleteLater()

    def test_compact_toggle_button_and_menu(self):
        from petcore.island.widget import IslandWindow

        app = _qt_app()
        owner = _make_owner(app)
        win = IslandWindow(owner)
        try:
            win.show()
            win.set_expanded(True)
            app.processEvents()
            assert win.compact_btn.objectName() == "IslandCompactBtn"
            assert win.compact_btn.text() in ("▤", "▫")
            assert win.compact_btn.toolTip() == "切换精简/标准展开"
            assert win.compact_btn.cursor().shape() == Qt.CursorShape.PointingHandCursor
            assert win.compact_btn.size().width() == 28 and win.compact_btn.size().height() == 28
            assert win.width() == 460
            win.compact_btn.click()
            app.processEvents()
            assert owner.state.data["display"]["compact_mode"] is True
            assert win.compact_btn.text() == "▫"
            assert win.width() <= 380
            win.compact_btn.click()
            app.processEvents()
            assert owner.state.data["display"]["compact_mode"] is False
            assert win.compact_btn.text() == "▤"
            assert win.width() == 460

            menu = dock_menu.build_dock_menu(win)
            try:
                labels = {a.text(): a for a in menu.actions() if a.text()}
                assert "切换精简/标准态" in labels
                assert "恢复默认尺寸" in labels
                owner.state.data["display"].update({"custom_width": 520, "custom_height": 380})
                labels["恢复默认尺寸"].trigger()
                assert owner.calls[-1] == {"custom_width": 0, "custom_height": 0}
                assert owner.state.data["display"]["custom_width"] == 0
                labels["切换精简/标准态"].trigger()
                assert owner.state.data["display"]["compact_mode"] is True
            finally:
                menu.deleteLater()
        finally:
            win.close()
            win.deleteLater()

    def test_resize_grip_visibility_drag_and_double_click_reset(self):
        from petcore.island.widget import IslandWindow

        app = _qt_app()
        owner = _make_owner(app)
        win = IslandWindow(owner)
        try:
            win.show()
            app.processEvents()
            assert win.resize_grip.size().width() == 14
            assert win.resize_grip.size().height() == 14
            assert win.resize_grip.isHidden() is True
            win.set_expanded(True)
            app.processEvents()
            assert win.resize_grip.isHidden() is False
            grip = win.resize_grip
            # 悬停光标与淡弧线重绘
            app.sendEvent(grip, QEvent(QEvent.Type.Enter))
            assert grip.cursor().shape() == Qt.CursorShape.SizeFDiagCursor
            grip.grab()
            app.sendEvent(grip, QEvent(QEvent.Type.Leave))

            # 拖拽放大：限制在 360..680 × 220..620，松手持久化
            base_w, base_h = win.width(), win.height()
            start = grip.mapToGlobal(QPoint(5, 5))
            press = QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(5, 5), QPointF(start),
                                Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                                Qt.KeyboardModifier.NoModifier)
            app.sendEvent(grip, press)
            move = QMouseEvent(QEvent.Type.MouseMove, QPointF(5, 5),
                               QPointF(start + QPoint(120, 90)),
                               Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
                               Qt.KeyboardModifier.NoModifier)
            app.sendEvent(grip, move)
            assert win.width() == base_w + 120 and win.height() == base_h + 90
            release = QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(5, 5),
                                  QPointF(start + QPoint(120, 90)),
                                  Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
                                  Qt.KeyboardModifier.NoModifier)
            app.sendEvent(grip, release)
            assert owner.calls[-1] == {"custom_width": base_w + 120, "custom_height": base_h + 90}
            assert owner.state.data["display"]["custom_width"] == base_w + 120

            # 超界拖拽被夹紧
            start = grip.mapToGlobal(QPoint(5, 5))
            app.sendEvent(grip, QMouseEvent(
                QEvent.Type.MouseButtonPress, QPointF(5, 5), QPointF(start),
                Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier))
            app.sendEvent(grip, QMouseEvent(
                QEvent.Type.MouseMove, QPointF(5, 5), QPointF(start + QPoint(2000, 2000)),
                Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier))
            assert win.width() == 680 and win.height() == 620
            app.sendEvent(grip, QMouseEvent(
                QEvent.Type.MouseButtonRelease, QPointF(5, 5), QPointF(start + QPoint(2000, 2000)),
                Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier))

            # 双击复位 custom_width/custom_height=0
            dbl = QMouseEvent(QEvent.Type.MouseButtonDblClick, QPointF(5, 5),
                              QPointF(grip.mapToGlobal(QPoint(5, 5))),
                              Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                              Qt.KeyboardModifier.NoModifier)
            app.sendEvent(grip, dbl)
            app.processEvents()
            assert owner.calls[-1] == {"custom_width": 0, "custom_height": 0}
            assert owner.state.data["display"]["custom_width"] == 0
            assert owner.state.data["display"]["custom_height"] == 0
            assert win.width() == 460

            # 折叠态隐藏角标
            win.set_expanded(False)
            app.processEvents()
            assert win.resize_grip.isHidden() is True
            assert resize_grip.compact_width({"custom_width": 600}) == 380
        finally:
            win.close()
            win.deleteLater()
