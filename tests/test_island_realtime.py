# -*- coding: utf-8 -*-
"""Wave 15 Slice A：灵动岛全事件概览刷新、展开蓝牙鲜活、Folia 动态节流/乐观播控/歌单联动。"""

from __future__ import annotations

import os
import threading
import time
import types
from types import SimpleNamespace

os.environ["DFY_TEST_MODE"] = "1"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# 注意：petcore 相关模块延迟到测试函数内导入，避免在收集阶段早于其他测试固定 APP_DIR。


class _FakeThread:
    started: list[str] = []

    def __init__(self, target=None, daemon=None, name=None):
        self.target = target
        self.name = name
        _FakeThread.started.append(name)

    def start(self):
        return None


def _ensure_qapp():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_fake_app():
    from PySide6.QtCore import QObject, Signal

    class _FakeState(QObject):
        reminder_changed = Signal(object)
        todo_changed = Signal(object)
        weather_changed = Signal(object)
        bluetooth_changed = Signal(object)

        def data(self, domain: str):
            if domain == "todo":
                return {"todos": []}
            if domain == "weather":
                return {"city": "", "snapshot": None}
            if domain == "bluetooth":
                return {"devices": [], "status": "尚未读取"}
            if domain == "reminder":
                item = {
                    "enabled": True, "paused": False, "reason": "",
                    "minutes": 45, "shown": 0, "cap": 8, "confirmed": 0,
                    "snoozed_until": 0,
                }
                return {
                    "enabled": True,
                    "todo_on": True,
                    "pause_reason": "",
                    "snooze_minutes": 10,
                    "health": {"water": dict(item), "stand": dict(item), "eyes": dict(item)},
                }
            return {}

        def snapshot(self, domain: str):
            return types.SimpleNamespace(data=self.data(domain))

        def publish(self, _domain: str, _data: object):
            return None

    class _FakeApp(QObject):
        def __init__(self):
            super().__init__()
            self.state = _FakeState(self)
            self.main_pet = None
            self._capture_hidden = False
            self._growth_journal_unread = False
            self.media_title = ""

        def reminder_snooze_minutes(self):
            return 10

        def _notification_paused(self):
            return False

        def apply_capture_exclude(self, _win):
            return None

    return _FakeApp()


# ---- 1. 四类事件均触发 window._refresh_overview() ----

def test_state_events_refresh_overview(tmp_path, monkeypatch):
    _ensure_qapp()
    from petcore.island import controller as ctrl_mod
    from petcore.island import panels as panels_mod

    app_dir = str(tmp_path)
    monkeypatch.setenv("DFY_APP_DIR", app_dir)
    monkeypatch.setattr(ctrl_mod, "APP_DIR", app_dir)
    monkeypatch.setattr(panels_mod, "APP_DIR", app_dir)

    ctrl = ctrl_mod.IslandController(_make_fake_app())
    try:
        calls = []
        ctrl.window._refresh_overview = lambda: calls.append(1)

        ctrl._on_todo_state_changed(None)
        assert len(calls) >= 1, "待办变化应刷新概览"
        before = len(calls)

        ctrl._on_reminder_state_changed(None)
        assert len(calls) > before, "提醒变化应刷新概览"
        before = len(calls)

        ctrl._on_weather_state_changed(types.SimpleNamespace(data={"snapshot": None}))
        assert len(calls) > before, "天气变化应刷新概览"
        before = len(calls)

        ctrl._on_bluetooth_state_changed(types.SimpleNamespace(data={"devices": []}))
        assert len(calls) > before, "蓝牙变化应刷新概览"
    finally:
        ctrl.stop()
        ctrl.window.close()


# ---- 2. 展开且位于概览/状态页时蓝牙可见，折叠态为 False ----

def test_bluetooth_visible_expanded_overview_and_collapsed():
    from petcore.island import controller as ctrl_mod

    overview_page = object()
    bluetooth_page = object()
    music_page = object()

    def make_window(visible, expanded, current):
        return SimpleNamespace(
            isVisible=lambda: visible,
            expanded=expanded,
            tabs=SimpleNamespace(currentWidget=lambda: current),
            bluetooth_page=bluetooth_page,
            overview_page=overview_page,
            music_page=music_page,
        )

    def visible_of(win):
        return ctrl_mod.IslandController._bluetooth_visible(SimpleNamespace(window=win))

    assert visible_of(make_window(True, True, overview_page)) is True
    assert visible_of(make_window(True, True, bluetooth_page)) is True
    assert visible_of(make_window(True, True, music_page)) is False
    assert visible_of(make_window(True, False, overview_page)) is False
    assert visible_of(make_window(False, True, overview_page)) is False


# ---- 3. maybe_poll_folia 展开 1.0s / 折叠 3.0s 动态节流 ----

def test_maybe_poll_folia_dynamic_interval(tmp_path, monkeypatch):
    from petcore.island import folia_sync
    from petcore.island.folia_bridge import FoliaNowPlaying

    _FakeThread.started = []
    monkeypatch.setattr(folia_sync, "threading", SimpleNamespace(Thread=_FakeThread))

    class _Bridge:
        def __init__(self):
            self._factory = lambda: object()
            self.min_interval = 0.0

        def snapshot(self):
            return FoliaNowPlaying()

    ctrl = SimpleNamespace(
        window=SimpleNamespace(expanded=True),
        _folia_bridge=_Bridge(),
        _folia_last_poll_ts=0.0,
        _folia_poll_interval=1.5,
        _folia_poll_lock=threading.Lock(),
        _folia_now_playing=FoliaNowPlaying(),
    )
    bridge = ctrl._folia_bridge

    # 展开态：0.5s 内不轮询，超过 1.0s 轮询，min_interval=1.0
    ctrl.window.expanded = True
    ctrl._folia_last_poll_ts = time.monotonic() - 0.5
    folia_sync.maybe_poll_folia(ctrl, str(tmp_path))
    assert bridge.min_interval == 1.0
    assert _FakeThread.started == []

    ctrl._folia_last_poll_ts = time.monotonic() - 1.2
    folia_sync.maybe_poll_folia(ctrl, str(tmp_path))
    assert len(_FakeThread.started) == 1
    ctrl._folia_poll_lock.release()

    # 折叠态：1.2s 不轮询，超过 3.0s 才轮询，min_interval=3.0
    ctrl.window.expanded = False
    ctrl._folia_last_poll_ts = time.monotonic() - 1.2
    folia_sync.maybe_poll_folia(ctrl, str(tmp_path))
    assert bridge.min_interval == 3.0
    assert len(_FakeThread.started) == 1

    ctrl._folia_last_poll_ts = time.monotonic() - 3.2
    folia_sync.maybe_poll_folia(ctrl, str(tmp_path))
    assert len(_FakeThread.started) == 2
    ctrl._folia_poll_lock.release()


# ---- 4. control_folia("pause_toggle") 立即乐观翻转 playing ----

def test_control_folia_optimistic_pause_toggle(tmp_path, monkeypatch):
    from petcore.island import folia_sync
    from petcore.island.folia_bridge import FoliaNowPlaying

    _FakeThread.started = []
    monkeypatch.setattr(folia_sync, "threading", SimpleNamespace(Thread=_FakeThread))

    updated = []
    snap = FoliaNowPlaying(active=True, playing=True, title="晴天", artist="周杰伦")
    bridge = SimpleNamespace(
        _factory=lambda: object(),
        control=lambda *a, **k: {"ok": False},
        snapshot=lambda *a, **k: snap,
    )
    ctrl = SimpleNamespace(
        window=SimpleNamespace(update_folia_media=updated.append),
        _folia_bridge=bridge,
        _folia_now_playing=snap,
        _folia_synced_active=False,
        app=None,
        _refresh_header_and_place=lambda: None,
    )

    ok = folia_sync.control_folia(ctrl, str(tmp_path), "pause_toggle")
    assert ok is True
    assert ctrl._folia_now_playing.playing is False
    assert ctrl._folia_now_playing is not snap
    assert updated and updated[-1].playing is False


# ---- 5. 歌单版本递增 + apply_folia_snapshot 联动刷新抽屉 ----

def test_playlists_version_and_apply_snapshot_refreshes_panel(tmp_path):
    from petcore.island import folia_sync
    from petcore.island.folia_bridge import FoliaNowPlaying
    from petcore.life import folia_playlists

    app_dir = str(tmp_path)
    before = folia_playlists.playlists_version()
    data = folia_playlists.load_playlists(app_dir)
    assert folia_playlists.save_playlists(app_dir, data) is True
    after = folia_playlists.playlists_version()
    assert after == before + 1

    calls = {"refresh": 0, "snaps": []}

    class _Panel:
        def refresh_playlists(self):
            calls["refresh"] += 1

        def sync_snapshot(self, snap):
            calls["snaps"].append(snap)

    panel = _Panel()
    ctrl = SimpleNamespace(
        window=SimpleNamespace(
            folia_card=SimpleNamespace(extras_panel=panel),
            update_folia_media=lambda _snap: None,
        ),
        _folia_now_playing=FoliaNowPlaying(),
        _folia_synced_active=False,
        _folia_playlists_version=after,
        app=None,
        _refresh_header_and_place=lambda: None,
        _refresh_overview_safe=lambda: None,
    )

    snap = FoliaNowPlaying(active=True, playing=True, title="晴天", artist="周杰伦")
    folia_sync.apply_folia_snapshot(ctrl, snap)
    assert calls["refresh"] == 0

    assert folia_playlists.save_playlists(app_dir, data) is True
    folia_sync.apply_folia_snapshot(ctrl, snap)
    assert calls["refresh"] == 1
    assert calls["snaps"] and calls["snaps"][-1] is snap

    # 版本未再变化时不重复刷新
    folia_sync.apply_folia_snapshot(ctrl, snap)
    assert calls["refresh"] == 1


def test_overview_reads_mapping_proxy_state():
    """回归：AppState.data(...) 返回 MappingProxyType，概览天气/健康/蓝牙必须正常解析。"""
    from types import MappingProxyType
    from petcore.island.overview_card import _bluetooth_line, _health_line, _weather_line

    store = {
        "weather": MappingProxyType({
            "city": "重庆",
            "snapshot": MappingProxyType({"city": "重庆", "temperature": 8, "description": "附近有零星小雨"}),
        }),
        "reminder": MappingProxyType({
            "health": MappingProxyType({
                "water": MappingProxyType({"on": True, "minutes": 45, "snoozed_until": 0}),
                "stand": MappingProxyType({"on": False, "minutes": 60, "snoozed_until": 0}),
                "eyes": MappingProxyType({"on": False, "minutes": 30, "snoozed_until": 0}),
            }),
        }),
        "bluetooth": MappingProxyType({
            "snapshot": MappingProxyType({"devices": (MappingProxyType({"name": "AirPods Pro", "battery": 85}),)}),
        }),
    }
    fake_app = SimpleNamespace(state=SimpleNamespace(data=lambda k: store[k]))
    assert "重庆" in _weather_line(fake_app) and "8°C" in _weather_line(fake_app)
    assert "喝水" in _health_line(fake_app) and "45" in _health_line(fake_app)
    assert "AirPods Pro" in _bluetooth_line(fake_app)
