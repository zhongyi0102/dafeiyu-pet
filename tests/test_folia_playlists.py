# -*- coding: utf-8 -*-
"""test_folia_playlists.py — Wave 14 Slice 1：Folia 持久化歌单存储与聊天自然语言控歌单/队列/音量单测。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from petcore.chat.growth_reply import maybe_handle_folia_music_reply, maybe_handle_local_reply
from petcore.life.folia_client import save_folia_config
from petcore.life.folia_playlists import (
    DEFAULT_PLAYLIST,
    add_track_to_playlist,
    folia_playlists_path,
    get_playlist,
    handle_playlist_chat_command,
    is_track_saved,
    list_playlist_names,
    load_playlists,
    play_playlist_on_folia,
    remove_track_from_playlist,
    save_playlists,
)


class _MockFoliaClient:
    def __init__(
        self,
        *,
        status: dict[str, Any] | None = None,
        queue: list[dict[str, Any]] | None = None,
    ) -> None:
        self.status = dict(
            status
            or {
                "ok": True,
                "playing": True,
                "title": "夜曲",
                "artist": "周杰伦",
                "album": "十一月的萧邦",
                "source": "netease",
                "id": "t-night",
                "cover_url": "https://img.example/night.jpg",
                "volume": 60,
            }
        )
        self.queue = list(queue or [])
        self.calls: list[tuple[str, Any]] = []

    def health(self) -> dict[str, Any]:
        self.calls.append(("health", None))
        return {"ok": True}

    def ensure_running(self, *, wait_sec: float = 6.0) -> dict[str, Any]:
        self.calls.append(("ensure_running", wait_sec))
        return {"ok": True, "launched": False, "error": ""}

    def player_status(self) -> dict[str, Any]:
        self.calls.append(("player_status", None))
        return dict(self.status)

    def play(self, track: dict[str, Any] | str, *, append_to_queue: bool = False) -> dict[str, Any]:
        self.calls.append(("play", (track, append_to_queue)))
        if isinstance(track, dict):
            self.status["title"] = track.get("title", "")
            self.status["artist"] = track.get("artist", "")
            self.status["playing"] = True
        return {"ok": True}

    def control(self, action: str, *, value: Any = None) -> dict[str, Any]:
        self.calls.append(("control", (action, value)))
        if action == "volume" and value is not None:
            self.status["volume"] = value
        return {"ok": True, "action": action}

    def get_queue(self) -> dict[str, Any]:
        self.calls.append(("get_queue", None))
        return {"ok": True, "tracks": [dict(t) for t in self.queue]}


class _FakeChipsBar:
    def __init__(self) -> None:
        self.chips: list[str] = []

    def set_chips(self, items: list[str]) -> None:
        self.chips = list(items)

    def clear_chips(self) -> None:
        self.chips = []


class _FakeHost:
    def __init__(self, app_dir: str, *, client_factory: Any = None) -> None:
        self.app_dir = app_dir
        self._app_runtime = {"APP_DIR": app_dir}
        self.cfg: dict[str, Any] = {}
        self.media_title = ""
        self._island_music_state: dict[str, Any] | None = None
        self.main_pet = None
        if client_factory is not None:
            self._folia_client_factory = client_factory


class _FakeChatWin:
    def __init__(self, app_dir: str, *, client_factory: Any = None) -> None:
        self._chat_runtime = {"APP_DIR": app_dir}
        self._session: dict[str, Any] = {"id": "s1", "title": "闲聊", "messages": []}
        self.messages = self._session["messages"]
        self.pet = _FakeHost(app_dir, client_factory=client_factory)
        self.quick_chips_bar = _FakeChipsBar()
        self._last_chip_context: dict[str, Any] | None = None
        self.busy_finished = False
        self.sent_to_llm = False
        if client_factory is not None:
            self._folia_client_factory = client_factory

    def _current_session(self) -> dict[str, Any]:
        return self._session

    def append_external_to_session(self, sid: str, role: str, text: str) -> None:
        self._session["messages"].append({"role": role, "content": text})

    def append_external(self, role: str, text: str, ts: float | None = None) -> bool:
        self._session["messages"].append({"role": role, "content": text})
        return True

    def _finish_busy(self) -> None:
        self.busy_finished = True

    def send_message(self) -> None:
        self.sent_to_llm = True


def _setup_env(tmp_path: Path, monkeypatch) -> str:
    app_dir = str(tmp_path)
    monkeypatch.setenv("DFY_APP_DIR", app_dir)
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    assert os.environ["DFY_APP_DIR"] == app_dir
    save_folia_config(app_dir, {"token": "tok_playlist_test_999", "enabled": True, "auto_launch": True})
    return app_dir


def _track(tid: str, title: str, artist: str = "周杰伦") -> dict[str, Any]:
    return {
        "id": tid,
        "title": title,
        "artist": artist,
        "album": "专辑",
        "source": "netease",
        "cover_url": f"https://img.example/{tid}.jpg",
    }


def test_playlist_persistence_dedupe_remove_and_custom_auto_create(tmp_path: Path, monkeypatch) -> None:
    app_dir = _setup_env(tmp_path, monkeypatch)

    # 默认内置「我喜欢的」歌单
    assert list_playlist_names(app_dir) == [DEFAULT_PLAYLIST]
    assert get_playlist(app_dir) == []
    assert load_playlists(app_dir)["playlists"][0]["name"] == DEFAULT_PLAYLIST

    # 原始读写与原子落盘
    assert save_playlists(app_dir, {"playlists": [{"name": "测试单", "tracks": []}]}) is True
    path = Path(folia_playlists_path(app_dir))
    assert path.is_file()
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert any(p["name"] == "测试单" for p in raw["playlists"])
    assert DEFAULT_PLAYLIST in list_playlist_names(app_dir)

    # 收藏默认歌单
    added, msg = add_track_to_playlist(app_dir, _track("t1", "夜曲"))
    assert added is True
    assert "夜曲" in msg and DEFAULT_PLAYLIST in msg
    saved = get_playlist(app_dir)
    assert len(saved) == 1
    assert set(saved[0].keys()) == {
        "id", "title", "artist", "album", "source", "cover_url", "added_at"
    }
    assert saved[0]["cover_url"] == "https://img.example/t1.jpg"
    assert saved[0]["added_at"] > 0
    assert is_track_saved(app_dir, _track("t1", "夜曲")) is True

    # 按 id 去重
    dup_id, dup_msg = add_track_to_playlist(app_dir, {"id": "t1", "title": "夜曲(重制)", "artist": "别人"})
    assert dup_id is False
    assert "已经在" in dup_msg

    # 按 (title, artist) 去重
    dup_name, _ = add_track_to_playlist(app_dir, {"id": "other-id", "title": "夜曲", "artist": "周杰伦"})
    assert dup_name is False
    assert len(get_playlist(app_dir)) == 1

    # 自定义歌单不存在自动创建
    custom_added, _ = add_track_to_playlist(app_dir, _track("t2", "七里香"), "轻音乐")
    assert custom_added is True
    assert "轻音乐" in list_playlist_names(app_dir)
    assert len(get_playlist(app_dir, "轻音乐")) == 1
    assert is_track_saved(app_dir, _track("t2", "七里香"), "轻音乐") is True
    assert is_track_saved(app_dir, _track("t2", "七里香")) is False

    # 移除：按 id 和按标题
    assert remove_track_from_playlist(app_dir, "t1") is True
    assert get_playlist(app_dir) == []
    assert remove_track_from_playlist(app_dir, "t1") is False
    assert remove_track_from_playlist(app_dir, "七里香", "轻音乐") is True
    assert get_playlist(app_dir, "轻音乐") == []
    assert remove_track_from_playlist(app_dir, "不存在", "没有的歌单") is False


def test_play_playlist_empty_prompt_and_sequential_queue_push(tmp_path: Path, monkeypatch) -> None:
    app_dir = _setup_env(tmp_path, monkeypatch)

    # 空歌单友好提示
    empty_res = play_playlist_on_folia(app_dir, _MockFoliaClient())
    assert empty_res["ok"] is False
    assert "还没有歌" in empty_res["reply"]
    assert DEFAULT_PLAYLIST in empty_res["reply"]
    assert "收藏这首歌" in empty_res["reply"]

    # 多首歌：第一首 append_to_queue=False，后续依次 True
    for idx, title in enumerate(("夜曲", "七里香", "稻香"), start=1):
        ok, _ = add_track_to_playlist(app_dir, _track(f"q{idx}", title))
        assert ok is True
    client = _MockFoliaClient()
    res = play_playlist_on_folia(app_dir, client, DEFAULT_PLAYLIST)
    assert res["ok"] is True
    assert res["count"] == 3
    assert res["first"]["id"] == "q1"
    assert "共 3 首" in res["reply"]
    assert "夜曲" in res["reply"]
    plays = [c[1] for c in client.calls if c[0] == "play"]
    assert [p[1] for p in plays] == [False, True, True]
    assert [p[0]["id"] for p in plays] == ["q1", "q2", "q3"]

    # 超过 20 首时最多推 20 首（首曲 + 19 首队列）
    for idx in range(4, 26):
        add_track_to_playlist(app_dir, _track(f"q{idx}", f"歌曲{idx}"), "大歌单")
    big_client = _MockFoliaClient()
    big_res = play_playlist_on_folia(app_dir, big_client, "大歌单")
    assert big_res["ok"] is True
    assert big_res["count"] == 20
    big_plays = [c[1] for c in big_client.calls if c[0] == "play"]
    assert len(big_plays) == 20
    assert big_plays[0][1] is False
    assert all(p[1] is True for p in big_plays[1:])


def test_chat_natural_language_full_chain(tmp_path: Path, monkeypatch) -> None:
    app_dir = _setup_env(tmp_path, monkeypatch)
    client = _MockFoliaClient(
        queue=[
            {"id": "u1", "title": "晴天", "artist": "周杰伦"},
            {"id": "u2", "title": "花海", "artist": "周杰伦"},
        ]
    )
    factory = lambda _cfg: client  # noqa: E731
    win = _FakeChatWin(app_dir, client_factory=factory)

    # 未命中歌单指令返回 None，翻唱语句不被拦截
    assert handle_playlist_chat_command(app_dir, "今天天气不错", client_factory=factory) is None
    assert handle_playlist_chat_command(app_dir, "你唱一首晴天", client_factory=factory) is None
    assert maybe_handle_local_reply(win, "你唱一首晴天") is False

    # 1) 收藏这首歌（全链路）
    assert maybe_handle_folia_music_reply(win, "收藏这首歌") is True
    assert win.busy_finished is True
    assert "夜曲" in win.messages[-1]["content"]
    assert [t["title"] for t in get_playlist(app_dir)] == ["夜曲"]
    assert any(c[0] == "player_status" for c in client.calls)

    # 喜欢这首重复收藏不重复入库
    assert maybe_handle_folia_music_reply(win, "喜欢这首") is True
    assert len(get_playlist(app_dir)) == 1
    assert "已经在" in win.messages[-1]["content"]

    # 把这首歌加到自定义歌单
    client.status.update({"title": "七里香", "artist": "周杰伦", "id": "t-love"})
    assert maybe_handle_folia_music_reply(win, "把这首歌加到轻音乐歌单") is True
    assert [t["title"] for t in get_playlist(app_dir, "轻音乐")] == ["七里香"]

    # 2) 看看我的歌单
    client.calls.clear()
    assert maybe_handle_folia_music_reply(win, "看看我的歌单") is True
    list_reply = win.messages[-1]["content"]
    assert DEFAULT_PLAYLIST in list_reply and "轻音乐" in list_reply
    assert "1 首" in list_reply
    assert not any(c[0] in ("play", "control") for c in client.calls)

    # 3) 放我的歌单（默认「我喜欢的」）
    client.calls.clear()
    assert maybe_handle_folia_music_reply(win, "放我的歌单") is True
    play_reply = win.messages[-1]["content"]
    assert "开始播" in play_reply and "夜曲" in play_reply
    plays = [c[1] for c in client.calls if c[0] == "play"]
    assert plays and plays[0][0]["title"] == "夜曲" and plays[0][1] is False

    # 4) 看看播放队列
    client.calls.clear()
    assert maybe_handle_folia_music_reply(win, "看看播放队列") is True
    queue_reply = win.messages[-1]["content"]
    assert "晴天" in queue_reply and "花海" in queue_reply
    assert "2 首" in queue_reply
    assert any(c[0] == "get_queue" for c in client.calls)

    # 5) 音量调到 40
    client.calls.clear()
    assert maybe_handle_folia_music_reply(win, "音量调到 40") is True
    assert "40%" in win.messages[-1]["content"]
    assert ("control", ("volume", 40)) in client.calls
    assert client.status["volume"] == 40

    # 6) 声音小点：相对 -15，下限 0
    client.calls.clear()
    assert maybe_handle_folia_music_reply(win, "声音小点") is True
    assert "25%" in win.messages[-1]["content"]
    assert ("control", ("volume", 25)) in client.calls
    client.status["volume"] = 5
    assert maybe_handle_folia_music_reply(win, "声音小点") is True
    assert ("control", ("volume", 0)) in client.calls
    client.status["volume"] = 95
    assert handle_playlist_chat_command(app_dir, "声音大点", client_factory=factory) is not None
    assert ("control", ("volume", 100)) in client.calls
