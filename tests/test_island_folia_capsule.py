# -*- coding: utf-8 -*-
"""Wave 11 阶段 2：灵动岛折叠态双任务胶囊 + 展开态 Folia 媒体卡 + 双源切换隔离单测。"""

from __future__ import annotations

import os
import time
import types

os.environ["DFY_TEST_MODE"] = "1"

from PySide6.QtCore import QObject, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from petcore.island import controller as ctrl_mod  # noqa: E402
from petcore.island import panels as panels_mod  # noqa: E402
from petcore.island.capsule_state import (  # noqa: E402
    CAPSULE_TEXT_MAX_LEN,
    compute_capsule_state,
    format_media_progress,
    hit_test_capsule_control,
)
from petcore.island.companion_sync import (  # noqa: E402
    GROWTH_UNREAD_SUMMARY,
    PROACTIVE_UNREAD_SUMMARY,
)
from petcore.island.folia_bridge import FoliaBridge, FoliaNowPlaying  # noqa: E402
from petcore.island.folia_card import OFFLINE_HINT, FoliaMediaCard  # noqa: E402


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_fake_app():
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


class _FakeFoliaClient:
    def __init__(self, playing: bool = True, title: str = "晴天", artist: str = "周杰伦"):
        self.playing = playing
        self.title = title
        self.artist = artist
        self.controls: list[str] = []

    def _request(self, method, path, payload=None, timeout=None):
        return {
            "ok": True,
            "data": {
                "playerState": "PLAYING" if self.playing else "PAUSED",
                "positionMs": 83000,
                "current": {
                    "title": self.title,
                    "artist": self.artist,
                    "album": "叶惠美",
                    "durationMs": 269000,
                },
            },
        }

    def control(self, action, value=None):
        self.controls.append(action)
        if action == "pause":
            self.playing = False
        elif action == "play":
            self.playing = True
        elif action == "next":
            self.title = "七里香"
            self.playing = True
        return {"ok": True, "action": action}


# ---- 1. compute_capsule_state 三档优先级 + 截断 + 降级 ----

def test_compute_capsule_state_priorities_and_truncation():
    playing_snap = FoliaNowPlaying(
        active=True, playing=True, title="晴天", artist="周杰伦"
    )
    paused_snap = FoliaNowPlaying(
        active=True, playing=False, title="夜曲", artist="周杰伦"
    )
    offline_snap = FoliaNowPlaying(active=False, playing=False, title="")

    # 优先级 1：未读主动搭话压过 Folia 播放
    app_proactive = types.SimpleNamespace(
        main_pet=types.SimpleNamespace(proactive_unread_count=2),
        _growth_journal_unread=True,
    )
    st1 = compute_capsule_state(app_proactive, playing_snap)
    assert st1["mode"] == "notice"
    assert st1["notice_kind"] == "proactive_unread"
    assert st1["left_text"] == PROACTIVE_UNREAD_SUMMARY
    assert st1["controls"] == []

    # 优先级 1：成长日志未读同样压过 Folia 播放
    app_growth = types.SimpleNamespace(
        main_pet=types.SimpleNamespace(proactive_unread_count=0),
        _growth_journal_unread=True,
    )
    st1b = compute_capsule_state(app_growth, playing_snap)
    assert st1b["mode"] == "notice"
    assert st1b["notice_kind"] == "growth_unread"
    assert st1b["left_text"] == GROWTH_UNREAD_SUMMARY
    assert st1b["controls"] == []

    # 优先级 2：Folia 播放中
    app_clean = types.SimpleNamespace(
        main_pet=types.SimpleNamespace(proactive_unread_count=0),
        _growth_journal_unread=False,
    )
    st2 = compute_capsule_state(app_clean, playing_snap)
    assert st2["mode"] == "media"
    assert st2["playing"] is True
    assert st2["left_text"] == "🎵 晴天 · 周杰伦"
    assert st2["controls"] == ["pause_toggle", "next"]

    # 优先级 2：Folia 暂停中
    st2_paused = compute_capsule_state(app_clean, paused_snap)
    assert st2_paused["mode"] == "media"
    assert st2_paused["playing"] is False
    assert st2_paused["left_text"] == "⏸ 夜曲"
    assert st2_paused["controls"] == ["pause_toggle", "next"]

    # 超长歌名优雅截断 <= 20 字
    long_snap = FoliaNowPlaying(
        active=True,
        playing=True,
        title="这是一首非常非常非常长而且超过二十个字的歌名测试",
        artist="超长歌手名",
    )
    st_long = compute_capsule_state(app_clean, long_snap)
    assert st_long["mode"] == "media"
    assert len(st_long["left_text"]) <= CAPSULE_TEXT_MAX_LEN
    assert st_long["left_text"].endswith("…")

    # 优先级 3：离线/空闲降级为 normal
    assert compute_capsule_state(app_clean, offline_snap) == {
        "mode": "normal",
        "left_text": "",
        "controls": [],
    }
    assert compute_capsule_state(app_clean, None)["mode"] == "normal"


# ---- 2. hit_test_capsule_control 几何命中 ----

def test_hit_test_capsule_control_geometry():
    controls = ["pause_toggle", "next"]
    # width=280, right_pad=10, btn_w=24 => right_edge=270, start_x=222
    # [222, 246) -> pause_toggle, [246, 270) -> next
    assert hit_test_capsule_control(0, 280, controls) is None
    assert hit_test_capsule_control(120, 280, controls) is None
    assert hit_test_capsule_control(221.9, 280, controls) is None
    assert hit_test_capsule_control(222.0, 280, controls) == "pause_toggle"
    assert hit_test_capsule_control(245.9, 280, controls) == "pause_toggle"
    assert hit_test_capsule_control(246.0, 280, controls) == "next"
    assert hit_test_capsule_control(269.9, 280, controls) == "next"
    assert hit_test_capsule_control(270.0, 280, controls) is None
    assert hit_test_capsule_control(279.0, 280, controls) is None
    assert hit_test_capsule_control(250.0, 280, []) is None
    assert hit_test_capsule_control(-5.0, 280, controls) is None


# ---- 3. format_media_progress 正常/边界/0 时长 ----

def test_format_media_progress_cases():
    assert format_media_progress(83000, 269000) == ("01:23", "04:29", 309)
    assert format_media_progress(0, 0) == ("00:00", "00:00", 0)
    assert format_media_progress(5000, 0) == ("00:05", "00:00", 0)
    assert format_media_progress(-1000, 100000) == ("00:00", "01:40", 0)
    assert format_media_progress(999999, 120000) == ("02:00", "02:00", 1000)


# ---- 4. FoliaMediaCard 与 controller 双源切换 & 折叠态播控不展开 ----

def test_folia_card_offline_and_active_updates(tmp_path):
    _ensure_qapp()
    actions: list[str] = []
    fake_ctrl = types.SimpleNamespace(control_folia=lambda act: actions.append(act))
    card = FoliaMediaCard(controller=fake_ctrl, app_dir=str(tmp_path))

    # 默认离线空态
    assert card.empty_label.text() == OFFLINE_HINT
    assert not card.empty_label.isHidden()
    assert card.active_box.isHidden()

    # 切到活跃态（无歌词自动隐藏）
    snap = FoliaNowPlaying(
        active=True,
        playing=True,
        title="晴天",
        artist="周杰伦",
        album="叶惠美",
        position_ms=83000,
        duration_ms=269000,
        lyric_line="",
    )
    card.update_snapshot(snap)
    assert card.empty_label.isHidden()
    assert not card.active_box.isHidden()
    assert card.title_label.text() == "晴天"
    assert card.meta_label.text() == "周杰伦 · 叶惠美"
    assert card.time_label.text() == "01:23 / 04:29"
    assert card.progress_bar.value() == 309
    assert card.play_btn.text() == "⏸"
    assert card.lyric_label.isHidden()

    # 点击播控按钮路由到 controller.control_folia
    card.prev_btn.click()
    card.play_btn.click()
    card.next_btn.click()
    assert actions == ["prev", "pause_toggle", "next"]

    # 切回离线态
    card.update_snapshot(FoliaNowPlaying())
    assert not card.empty_label.isHidden()
    assert card.active_box.isHidden()
    card.close()


def test_controller_dual_source_and_capsule_controls(tmp_path, monkeypatch):
    qapp = _ensure_qapp()
    app_dir = str(tmp_path)
    monkeypatch.setenv("DFY_APP_DIR", app_dir)
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    monkeypatch.setattr(ctrl_mod, "APP_DIR", app_dir)
    monkeypatch.setattr(panels_mod, "APP_DIR", app_dir)

    fake_app = _make_fake_app()
    ctrl = ctrl_mod.IslandController(fake_app)
    try:
        # 完整保留 self.music_page 兼容
        assert hasattr(ctrl.window, "music_page")
        assert hasattr(ctrl.window, "folia_card")
        # 离线默认切到大肥鱼翻唱歌单（index 1）
        assert ctrl.window.music_stack.currentIndex() == 1
        assert ctrl.window.capsule_controls.isHidden()

        # 注入 FakeFoliaClient 并应用活跃快照
        fake_client = _FakeFoliaClient(playing=True, title="晴天", artist="周杰伦")
        ctrl._folia_bridge = FoliaBridge(app_dir, client_factory=lambda: fake_client, min_interval=0)
        snap = ctrl._folia_bridge.snapshot(force=True)
        ctrl._apply_folia_snapshot(snap)

        # 自动切到 Folia 正在播（index 0），顶栏展示媒体胶囊并显示极简播控按钮
        assert ctrl.window.music_stack.currentIndex() == 0
        assert ctrl.window.header.text() == "🎵 晴天 · 周杰伦"
        assert not ctrl.window.capsule_controls.isHidden()
        assert ctrl.window.capsule_pause_btn.text() == "⏸"

        # 点击折叠态极简播控按钮：触发后台控制且绝不触发展开面板
        assert ctrl.window.expanded is False
        ctrl.window.capsule_pause_btn.click()
        deadline = time.monotonic() + 2.0
        while not fake_client.controls and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.02)
        qapp.processEvents()
        assert fake_client.controls == ["pause"]
        assert ctrl.window.expanded is False

        # 用户手动切换到翻唱歌单后，后续离线/活跃快照不强行覆盖用户选择
        ctrl.window.music_src_cover_btn.click()
        assert ctrl.window.music_stack.currentIndex() == 1
        ctrl._apply_folia_snapshot(FoliaNowPlaying(active=True, playing=True, title="稻香", artist="周杰伦"))
        assert ctrl.window.music_stack.currentIndex() == 1
    finally:
        ctrl.stop()
        ctrl.window.close()
