# -*- coding: utf-8 -*-
"""Wave 7 阶段 2：灵动岛 × 主动留痕 & 陪我听歌双向打通隔离单测（零 Qt）。"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

import pytest

from petcore.island.companion_sync import (
    GROWTH_UNREAD_SUMMARY,
    PROACTIVE_UNREAD_SUMMARY,
    compute_island_companion_notice,
    handle_island_companion_click,
    refresh_island_companion_header,
    sync_island_music_state,
)
from petcore.proactive.companion_tick import (
    _collect_watch_along_signals,
    clear_pet_proactive_unread,
    deliver_companion_item,
)


class _FakeParticles:
    def __init__(self, sink: list[tuple[str, int]]) -> None:
        self._sink = sink

    def emit(self, kind: str, _x: float, _y: float, count: int = 1) -> None:
        self._sink.append((kind, int(count)))


class _FakePet:
    def __init__(self) -> None:
        self.proactive_unread_count = 0
        self.dragging = False
        self._perch_active = False
        self.played: list[tuple[str, float]] = []
        self.particles: list[tuple[str, int]] = []
        self._particles = _FakeParticles(self.particles)

    def _anim_enabled(self) -> bool:
        return True

    def width(self) -> int:
        return 200

    def _play_temp(self, action: str, total: float = 1.8) -> None:
        self.played.append((action, float(total)))

    def mark_proactive_unread(self) -> None:
        self.proactive_unread_count += 1

    def clear_proactive_unread(self) -> None:
        self.proactive_unread_count = 0


class _FakeQuickChipsBar:
    def __init__(self) -> None:
        self.chips: list[str] = []

    def set_chips(self, opts: list[str]) -> None:
        self.chips = list(opts)


class _FakeChatWindow:
    def __init__(self) -> None:
        self.quick_chips_bar = _FakeQuickChipsBar()


class _FakeProState:
    def __init__(self) -> None:
        self.clicked = 0
        self.adopted = 0

    def mark_clicked(self) -> None:
        self.clicked += 1

    def mark_adopted(self) -> None:
        self.adopted += 1


class _FakeIslandWindow:
    def __init__(self) -> None:
        self.summary = ""
        self.expanded = False
        self.reminder = None

    def set_header_summary(self, text: str) -> None:
        self.summary = text


class _FakeIsland:
    def __init__(self, app: Any) -> None:
        self.app = app
        self.window = _FakeIslandWindow()
        self.refresh_calls = 0

    def _refresh_header_and_place(self, todo_changed: bool = False, health_changed: bool = False) -> None:
        self.refresh_calls += 1
        notice = compute_island_companion_notice(self.app)
        if notice and not self.window.reminder:
            self.window.set_header_summary(notice["summary"])
        else:
            self.window.set_header_summary("大肥鱼 · 待办 0 · 健康提醒")


class _FakeHost:
    def __init__(self, app_dir: Path, *, with_island: bool = True) -> None:
        self._app_runtime = {
            "APP_DIR": str(app_dir),
            "log": lambda *_a, **_kw: None,
            "logging": logging,
        }
        self.cfg: dict[str, Any] = {"companion_polish_async": False}
        self.main_pet = _FakePet()
        self.chat_window = _FakeChatWindow()
        self._pro_state = _FakeProState()
        self._pro_pending: dict[str, Any] | None = None
        self._growth_journal_unread = False
        self.media_title = ""
        self.chat_opened = 0
        self.journal_opened = 0
        self.said: list[tuple[str, bool]] = []
        self._island = _FakeIsland(self) if with_island else None

    def _in_dnd(self) -> bool:
        return False

    def _open_chat(self) -> None:
        self.chat_opened += 1

    def open_growth_journal(self) -> None:
        self._growth_journal_unread = False
        self.journal_opened += 1
        refresh_island_companion_header(self)

    def _on_proactive_say(self, msg: str, welcome: bool) -> None:
        self.said.append((msg, welcome))
        self.main_pet.mark_proactive_unread()
        self._pro_pending = {"text": msg, "info": {"proc": "chrome.exe"}}


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    app_dir = tmp_path / "dfy-island-sync"
    app_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DFY_APP_DIR", str(app_dir))
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    assert os.environ["DFY_APP_DIR"] == str(app_dir)
    return app_dir


def test_sync_island_music_state_play_change_and_pause(isolated_env: Path) -> None:
    host = _FakeHost(isolated_env)

    # 1. 开始播歌：写入缓存、更新 media_title、触发桌宠 music_changed 动作与音符粒子
    st1 = sync_island_music_state(host, title="晴天", artist="周杰伦", playing=True)
    assert st1["playing"] is True
    assert st1["title"] == "晴天"
    assert st1["artist"] == "周杰伦"
    assert host._island_music_state["title"] == "晴天"
    assert host.media_title == "晴天"
    assert len(host.main_pet.played) == 1
    assert host.main_pet.played[0][0] in {"listen_headphones", "idle_music", "idle_hum", "idle_dance"}
    assert host.main_pet.particles[-1][0] == "note"

    # 2. 同一首歌重复同步：不重复触发动作
    sync_island_music_state(host, title="晴天", artist="周杰伦", playing=True)
    assert len(host.main_pet.played) == 1

    # 3. 切到新歌：再次触发动作，且 companion_tick 优先读取灵动岛曲目与歌手
    sync_island_music_state(host, title="稻香", artist="周杰伦", playing=True)
    assert len(host.main_pet.played) == 2
    sig_playing = _collect_watch_along_signals(host, {})
    assert sig_playing.get("music_title") == "稻香"
    assert sig_playing.get("music_artist") == "周杰伦"

    # 4. 暂停/停止：清空播放态与 media_title，companion_tick 不再误触发「陪我听歌」
    st_stop = sync_island_music_state(host, title="", artist="", playing=False)
    assert st_stop["playing"] is False
    assert st_stop["title"] == ""
    assert host.media_title == ""
    assert len(host.main_pet.played) == 2
    sig_paused = _collect_watch_along_signals(host, {})
    assert "music_title" not in sig_paused
    assert "music_artist" not in sig_paused


def test_compute_island_companion_notice_priority(isolated_env: Path) -> None:
    host = _FakeHost(isolated_env)

    # 无未读返回 None
    assert compute_island_companion_notice(host) is None

    # 仅成长日志未读
    host._growth_journal_unread = True
    n_growth = compute_island_companion_notice(host)
    assert n_growth == {
        "kind": "growth_unread",
        "summary": GROWTH_UNREAD_SUMMARY,
        "count": 1,
    }

    # 主动未读优先级高于成长日志未读
    host.main_pet.proactive_unread_count = 2
    n_pro = compute_island_companion_notice(host)
    assert n_pro == {
        "kind": "proactive_unread",
        "summary": PROACTIVE_UNREAD_SUMMARY,
        "count": 2,
    }


def test_handle_island_companion_click_proactive_growth_and_noop(isolated_env: Path) -> None:
    host = _FakeHost(isolated_env)

    # 1. 无未读：返回 False，不拦截灵动岛原展开逻辑
    assert handle_island_companion_click(host) is False
    assert host.chat_opened == 0
    assert host.journal_opened == 0

    # 2. 命中主动未读：打开聊天窗 + 双端消痕 + 带出 quick_options
    host.main_pet.proactive_unread_count = 1
    host._pro_pending = {
        "text": "刚才在忙什么呀？",
        "quick_options": ["刚忙完", "在摸鱼"],
        "info": {"proc": "code.exe"},
    }
    host._island._refresh_header_and_place()
    assert host._island.window.summary == PROACTIVE_UNREAD_SUMMARY

    assert handle_island_companion_click(host) is True
    assert host.chat_opened == 1
    assert host.main_pet.proactive_unread_count == 0
    assert host.chat_window.quick_chips_bar.chips == ["刚忙完", "在摸鱼"]
    assert host._pro_state.clicked == 0
    assert host._pro_state.adopted == 1
    assert host._island.window.summary == "大肥鱼 · 待办 0 · 健康提醒"

    # 3. 命中成长日志新复盘：打开成长日志 + 双端消痕
    host._growth_journal_unread = True
    host._island._refresh_header_and_place()
    assert host._island.window.summary == GROWTH_UNREAD_SUMMARY

    assert handle_island_companion_click(host) is True
    assert host.journal_opened == 1
    assert host._growth_journal_unread is False
    assert host._island.window.summary == "大肥鱼 · 待办 0 · 健康提醒"


def test_deliver_and_clear_proactive_sync_island_header(isolated_env: Path) -> None:
    host = _FakeHost(isolated_env)
    host._companion_polish_fn = lambda _p, _t: "先歇会儿喝口温水呀"

    ok = deliver_companion_item(
        host,
        {
            "capability": "care_followup",
            "message": "记得喝口水歇一歇呀",
            "quick_options": ["喝啦", "马上喝"],
        },
    )
    assert ok is True
    assert host.main_pet.proactive_unread_count == 1
    assert host._island.refresh_calls >= 1
    assert host._island.window.summary == PROACTIVE_UNREAD_SUMMARY

    before = host._island.refresh_calls
    clear_pet_proactive_unread(host)
    assert host.main_pet.proactive_unread_count == 0
    assert host._island.refresh_calls > before
    assert host._island.window.summary == "大肥鱼 · 待办 0 · 健康提醒"


def test_no_island_or_none_host_is_exception_free(isolated_env: Path) -> None:
    host = _FakeHost(isolated_env, with_island=False)
    host._companion_polish_fn = lambda _p, _t: "刚突然想起一件有意思的小事"

    assert refresh_island_companion_header(None) is False
    assert refresh_island_companion_header(host) is False
    assert compute_island_companion_notice(None) is None
    assert handle_island_companion_click(None) is False

    st = sync_island_music_state(host, title="夜曲", artist="周杰伦", playing=True)
    assert st["playing"] is True
    assert deliver_companion_item(
        host,
        {"capability": "topic_rescue", "message": "突然想起一件事", "quick_options": ["说来听听"]},
    ) is True
    assert handle_island_companion_click(host) is True
    assert host.main_pet.proactive_unread_count == 0
    clear_pet_proactive_unread(host)
