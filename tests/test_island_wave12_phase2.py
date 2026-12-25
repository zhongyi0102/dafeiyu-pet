# -*- coding: utf-8 -*-
"""Wave 12 阶段 2 灵动岛单测：待办卡片直操、健康打卡卡、封面氛围色与离屏冒烟。"""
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

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from petcore.island import actions  # noqa: E402
from petcore.island.cover_color import pick_ambient_rgb  # noqa: E402
from petcore.island.health_cards import HealthCards  # noqa: E402
from petcore.island.layout import DEFAULT_DISPLAY  # noqa: E402
from petcore.island.theme import THEMES  # noqa: E402
from petcore.island.todo_cards import IslandTodoCardList  # noqa: E402


def _qt_app():
    return QApplication.instance() or QApplication(sys.argv[:1])


def _fields(text, reminder="20:00 今天", event="未设置"):
    return {
        "text": text, "event_time": event, "reminder_time": reminder,
        "event_full": event, "reminder_full": reminder, "state": "未到时间",
        "repeat": "仅一次", "notify": "声音",
    }


class _TodoOwner:
    def __init__(self):
        self.completed = []
        self.added = []
        self.edited = []

    def quick_add_todo(self, text):
        self.added.append(text)
        return True

    def complete_todo(self, todo_id):
        self.completed.append(todo_id)
        return True

    def edit_todo(self, entry):
        self.edited.append(entry)
        return True


class TestTodoCardList:
    def test_fill_render_and_direct_actions(self):
        from PySide6.QtTest import QTest

        app = _qt_app()
        owner = _TodoOwner()
        cards = IslandTodoCardList(THEMES["obsidian"], owner)
        try:
            cards.fill([("t1", _fields("买牛奶")), ("t2", _fields("交房租"))])
            app.processEvents()
            assert len(cards._cards) == 2
            first = cards._cards[0]
            assert first.todo_id == "t1"
            assert first.title_label.text() == "买牛奶"
            assert "提醒" in first.sub_label.text()
            assert first.check_btn.cursor().shape() == Qt.CursorShape.PointingHandCursor
            assert cards.add_btn.cursor().shape() == Qt.CursorShape.PointingHandCursor
            assert cards.input.placeholderText() == "输入待办，回车快速添加..."

            # 勾选圆圈：直接完成，不触发编辑
            first.check_btn.click()
            assert owner.completed == ["t1"]
            assert owner.edited == []

            # 点击条目主体：触发编辑并成为 currentItem
            QTest.mouseClick(first, Qt.MouseButton.LeftButton)
            assert owner.edited == ["t1"]
            assert cards.currentItem() is first
            assert cards.currentItem().data(Qt.ItemDataRole.UserRole) == "t1"

            # 快捷新建：回车与 + 按钮
            cards.input.setText("  写周报  ")
            cards.input.returnPressed.emit()
            assert owner.added == ["写周报"]
            assert cards.input.text() == ""
            cards.input.setText("订机票")
            cards.add_btn.click()
            assert owner.added == ["写周报", "订机票"]
            assert cards.input.text() == ""
            # 空输入不触发
            cards.input.setText("   ")
            cards.input.returnPressed.emit()
            assert owner.added == ["写周报", "订机票"]

            # 空列表 / 主题切换 / fit 兼容
            cards.fill([])
            assert cards.currentItem() is None
            cards.set_theme(THEMES["mint"])
            assert cards.theme is THEMES["mint"]
            cards.fill([("t3", _fields("给花浇水"))])
            cards.fit(420)
            assert cards.currentItem() is None
        finally:
            cards.deleteLater()

    def test_theme_set_theme_keeps_scale_attribute(self):
        _qt_app()
        cards = IslandTodoCardList(THEMES["obsidian"], _TodoOwner())
        try:
            cards.delegate.scale = 1.2
            assert cards.scale == 1.2
        finally:
            cards.deleteLater()


class _HealthOwner:
    def __init__(self):
        self.checked = []

    def checkin_health(self, kind):
        self.checked.append(kind)
        return True


class TestHealthCards:
    def test_three_cards_progress_and_checkin(self):
        _qt_app()
        owner = _HealthOwner()
        cards = HealthCards(THEMES["sakura"], owner)
        try:
            assert set(cards.health_labels) == {"water", "stand", "eyes"}
            assert set(cards.health_intervals) == {"water", "stand", "eyes"}
            assert set(cards.progress_bars) == {"water", "stand", "eyes"}
            for kind in ("water", "stand", "eyes"):
                bar = cards.progress_bars[kind]
                assert bar.height() == 4 and not bar.isTextVisible()
                assert cards.buttons[kind].cursor().shape() == Qt.CursorShape.PointingHandCursor
                assert cards.buttons[kind].text() == "打卡 ✓"

            cards.update_progress("water", {"confirmed": 2, "cap": 4})
            bar = cards.progress_bars["water"]
            assert (bar.minimum(), bar.maximum(), bar.value()) == (0, 4, 2)
            cards.update_progress("stand", {"confirmed": 5, "cap": 0})
            assert cards.progress_bars["stand"].maximum() == 1
            assert cards.progress_bars["stand"].value() == 1
            cards.update_progress("eyes", {"confirmed": 1, "cap": 3})
            assert cards.progress_bars["eyes"].value() == 1

            cards.buttons["water"].click()
            assert owner.checked == ["water"]
            assert cards.buttons["water"].text() == "已打卡 ✓"
            cards._reset_button("water")
            assert cards.buttons["water"].text() == "打卡 ✓"
            cards.set_theme(THEMES["obsidian"])
            assert cards.theme is THEMES["obsidian"]
        finally:
            cards.deleteLater()


class TestCoverColor:
    def test_vivid_color_picked(self):
        assert pick_ambient_rgb([(230, 70, 90)]) == (230, 70, 90)
        assert pick_ambient_rgb([(40, 120, 220), (240, 200, 80)]) in {
            (40, 120, 220), (240, 200, 80)
        }

    def test_black_white_gray_filtered(self):
        assert pick_ambient_rgb([(0, 0, 0), (255, 255, 255), (128, 128, 128)]) is None
        assert pick_ambient_rgb([(255, 255, 255)]) is None
        assert pick_ambient_rgb([(0, 0, 0)]) is None
        assert pick_ambient_rgb([(240, 240, 240), (10, 10, 10)]) is None

    def test_empty_and_invalid(self):
        assert pick_ambient_rgb([]) is None
        assert pick_ambient_rgb(None) is None
        assert pick_ambient_rgb([(1, 2), ("x", 1, 2), None]) is None

    def test_mixed_prefers_saturated_mid_color(self):
        picked = pick_ambient_rgb([(0, 0, 0), (255, 255, 255), (128, 128, 128), (200, 60, 70)])
        assert picked == (200, 60, 70)


class TestActions:
    def _make(self):
        calls = {"add": [], "ack": [], "saved": [], "open": []}

        class FakeState:
            def __init__(self):
                self._data = {"todo": {"todos": []}}

            def data(self, name):
                return self._data.get(name)

        app = SimpleNamespace(
            state=FakeState(),
            reminder_state_changed=SimpleNamespace(emit=lambda: calls["saved"].append("emit")),
            _next_due=lambda at, repeat: 1234.0,
        )

        def add_todo(text, due, repeat="once", at="12:00"):
            calls["add"].append((text, due, repeat, at))
            app.state._data["todo"]["todos"].append({"id": "new1", "text": text, "due": due})
            return "new1"

        def persist(kind, todo_id=None, **kw):
            calls["ack"].append((kind, todo_id))
            for item in app.state._data["todo"]["todos"]:
                if item.get("id") == todo_id:
                    item["done"] = True
            return True

        app.add_todo = add_todo
        app._persist_reminder_ack = persist
        app.acknowledge_reminder = lambda kind: calls["ack"].append(("health", kind)) or True

        window = SimpleNamespace(
            reminder=None,
            _refresh_overview=lambda: calls["saved"].append("overview"),
        )
        controller = SimpleNamespace(
            app=app,
            window=window,
            _refresh_todo_domain=lambda: calls["saved"].append("todo"),
            _refresh_health_domain=lambda: (True, False),
            _refresh_header_and_place=lambda *a: calls["saved"].append("header"),
            open_todo_manager=lambda tid=None, **kw: calls["open"].append(tid),
            selected_todo=lambda: None,
        )
        return app, controller, calls

    def test_quick_add_complete_edit_checkin(self):
        app, controller, calls = self._make()
        assert actions.quick_add_todo(controller, "  买牛奶 ") is True
        assert calls["add"] == [("买牛奶", 1234.0, "once", "12:00")]
        assert "todo" in calls["saved"] and "overview" in calls["saved"]
        assert actions.quick_add_todo(controller, "   ") is False

        assert actions.complete_todo(controller, "new1") is True
        assert calls["ack"] == [("todo", "new1")]
        assert actions.complete_todo(controller, "missing") is False

        assert actions.edit_todo(controller, "new1") == "new1" or calls["open"] == ["new1"]
        assert calls["open"] == ["new1"]

        assert actions.checkin_health(controller, "water") is True
        assert ("health", "water") in calls["ack"]
        assert actions.checkin_health(controller, "bogus") is False


def _make_owner(app):
    owner = SimpleNamespace(
        app=SimpleNamespace(_app_runtime={"TEST_MODE": True},
                            open_settings=lambda *_a: None),
        state=SimpleNamespace(data={"theme": "obsidian", "display": dict(DEFAULT_DISPLAY)}),
        animations_on=lambda: False,
        target_screen=lambda: app.primaryScreen(),
        set_display_options=lambda changes: True,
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
    return owner


class TestIslandWindowSmoke:
    def test_window_themes_segments_and_ambient(self):
        app = _qt_app()
        owner = _make_owner(app)
        from petcore.island.widget import IslandWindow

        win = IslandWindow(owner)
        try:
            for key in THEMES:
                owner.state.data["theme"] = key
                win.apply_theme()
                assert win.theme is THEMES[key]
            for seg in ("overview", "daily", "music", "status"):
                win.select_segment(seg)
                assert win.seg_bar.current() == seg
            assert hasattr(win.todos, "fill") and hasattr(win.todos, "currentItem")
            assert set(win.health_progress) == {"water", "stand", "eyes"}
            assert win.health_progress["water"].height() == 4
            assert hasattr(win.folia_card, "ambient_color_changed")
            for btn in (win.weather_button, win.weather_settings,
                        win.bluetooth_button, win.bluetooth_settings):
                assert btn.cursor().shape() == Qt.CursorShape.PointingHandCursor

            # 封面主色 → 窗口氛围微光；停止播放清除
            path = os.path.join(TESTDIR, "cover.png")
            img = QImage(16, 16, QImage.Format.Format_RGB32)
            img.fill(QColor(230, 70, 90))
            assert img.save(path)
            win.folia_card._apply_cover_file(win.folia_card._cover_req_id, path)
            assert win._ambient_color is not None and win._ambient_color.isValid()
            assert win._ambient_color.red() == 230
            win.folia_card.update_snapshot(None)
            assert win._ambient_color is None

            # 蓝牙低电量高亮属性
            win.show_bluetooth({"snapshot": {
                "devices": [{"name": "耳机", "battery": 15}],
                "partial": False, "unknown_count": 0, "fetched_at": 1.0,
            }, "pending": False, "message": ""})
            battery = win.bluetooth_rows[0][3]
            assert battery.property("islandLowBattery") is True
            win.show_bluetooth({"snapshot": {
                "devices": [{"name": "耳机", "battery": 80}],
                "partial": False, "unknown_count": 0, "fetched_at": 1.0,
            }, "pending": False, "message": ""})
            assert win.bluetooth_rows[0][3].property("islandLowBattery") is False
        finally:
            win.close()
            win.deleteLater()
