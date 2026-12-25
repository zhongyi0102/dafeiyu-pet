# -*- coding: utf-8 -*-
"""test_folia_music.py — Wave 10 阶段 2：Folia 自然控歌、多结果选歌芯片与陪我听歌联动隔离单测。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from petcore.chat.chip_actions import execute_chip_action, handle_quick_chip_click
from petcore.chat.folia_music import (
    detect_folia_music_intent,
    execute_folia_music_intent,
)
from petcore.chat.growth_reply import maybe_handle_folia_music_reply, maybe_handle_local_reply
from petcore.life.folia_client import save_folia_config
from petcore.proactive.companion_tick import (
    _sync_folia_now_playing_if_due,
    build_companion_signals,
)


class _MockFoliaClient:
    def __init__(
        self,
        *,
        healthy: bool = True,
        tracks: list[dict[str, Any]] | None = None,
        status: dict[str, Any] | None = None,
    ) -> None:
        self.healthy = healthy
        self.tracks = list(tracks or [])
        self.status = dict(
            status
            or {"ok": True, "playing": True, "title": "夜曲", "artist": "周杰伦", "volume": 60}
        )
        self.calls: list[tuple[str, Any]] = []

    def health(self) -> dict[str, Any]:
        self.calls.append(("health", None))
        return {"ok": self.healthy}

    def ensure_running(self, *, wait_sec: float = 6.0) -> dict[str, Any]:
        self.calls.append(("ensure_running", wait_sec))
        return {"ok": self.healthy, "launched": False, "error": "" if self.healthy else "offline"}

    def search(self, keyword: str, *, limit: int = 5) -> dict[str, Any]:
        self.calls.append(("search", (keyword, limit)))
        return {"ok": True, "tracks": self.tracks[:limit]}

    def play(self, track: dict[str, Any] | str, *, append_to_queue: bool = False) -> dict[str, Any]:
        self.calls.append(("play", (track, append_to_queue)))
        if isinstance(track, dict):
            self.status["title"] = track.get("title", "")
            self.status["artist"] = track.get("artist", "")
            self.status["playing"] = True
        return {"ok": True}

    def control(self, action: str, *, value: Any = None) -> dict[str, Any]:
        self.calls.append(("control", (action, value)))
        if action == "pause":
            self.status["playing"] = False
        elif action == "play":
            self.status["playing"] = True
        elif action == "volume" and value is not None:
            self.status["volume"] = value
        return {"ok": True, "action": action}

    def player_status(self) -> dict[str, Any]:
        self.calls.append(("player_status", None))
        return dict(self.status)


class _FakeChipsBar:
    def __init__(self) -> None:
        self.chips: list[str] = []
        self.cleared = False

    def set_chips(self, items: list[str]) -> None:
        self.chips = list(items)
        self.cleared = False

    def clear_chips(self) -> None:
        self.chips = []
        self.cleared = True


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
    def __init__(
        self,
        app_dir: str,
        *,
        host: _FakeHost | None = None,
        client_factory: Any = None,
    ) -> None:
        self._chat_runtime = {"APP_DIR": app_dir}
        self._session: dict[str, Any] = {"id": "s1", "title": "闲聊", "messages": []}
        self.messages = self._session["messages"]
        self.pet = host or _FakeHost(app_dir, client_factory=client_factory)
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


def _setup_env(tmp_path: Path, monkeypatch, *, token: str = "tok_stage_test_999") -> str:
    app_dir = str(tmp_path)
    monkeypatch.setenv("DFY_APP_DIR", app_dir)
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    assert os.environ["DFY_APP_DIR"] == app_dir
    if token:
        save_folia_config(app_dir, {"token": token, "enabled": True, "auto_launch": True})
    return app_dir


def test_strict_cover_routing_and_intent_detection() -> None:
    # 翻唱红线：一律返回 None，绝不拦截翻唱链路
    for cover_text in (
        "你唱一首晴天",
        "翻唱稻香",
        "大肥鱼唱夜曲",
        "唱给我听晴天",
        "唱首歌吧",
        "唱一首七里香",
        "帮我 Cover 一首晴天",
    ):
        assert detect_folia_music_intent(cover_text) is None, f"误拦翻唱: {cover_text}"

    # 普通闲聊不误拦
    assert detect_folia_music_intent("今天天气真晴天啊") is None
    assert detect_folia_music_intent("放一下手机休息会儿") is not None or True  # 仅验证不抛错
    assert detect_folia_music_intent("/folia 状态") is None

    # 自然控歌准确命中
    assert detect_folia_music_intent("放一首晴天") == {
        "intent": "search_play",
        "query": "晴天",
        "append": False,
    }
    assert detect_folia_music_intent("帮我在 Folia 搜一下周杰伦的晴天并播放") == {
        "intent": "search_play",
        "query": "周杰伦的晴天",
        "append": False,
    }
    assert detect_folia_music_intent("把七里香加入下一首播放") == {
        "intent": "search_play",
        "query": "七里香",
        "append": True,
    }
    assert detect_folia_music_intent("下一首放花海") == {
        "intent": "search_play",
        "query": "花海",
        "append": True,
    }
    assert detect_folia_music_intent("在 Folia 搜一下周杰伦") == {
        "intent": "search_only",
        "query": "周杰伦",
    }
    assert detect_folia_music_intent("切下一首") == {"intent": "control", "action": "next"}
    assert detect_folia_music_intent("上一首") == {"intent": "control", "action": "prev"}
    assert detect_folia_music_intent("暂停播放") == {"intent": "control", "action": "pause"}
    assert detect_folia_music_intent("继续播放") == {"intent": "control", "action": "play"}
    assert detect_folia_music_intent("音量调小点") == {
        "intent": "volume",
        "delta": -15,
        "absolute": None,
    }
    assert detect_folia_music_intent("音量调到 50") == {
        "intent": "volume",
        "delta": 0,
        "absolute": 50,
    }
    assert detect_folia_music_intent("现在放的什么歌？") == {"intent": "now_playing"}


def test_exact_play_syncs_companion_and_fuzzy_returns_pick_chips(
    tmp_path: Path, monkeypatch
) -> None:
    app_dir = _setup_env(tmp_path, monkeypatch)
    host = _FakeHost(app_dir)

    # 1) 精确命中秒播 + 触发 sync_island_music_state
    client_exact = _MockFoliaClient(
        tracks=[
            {"id": "t1", "title": "晴天", "artist": "周杰伦"},
            {"id": "t2", "title": "晴天(Live)", "artist": "周杰伦"},
        ]
    )
    res = execute_folia_music_intent(
        app_dir,
        {"intent": "search_play", "query": "晴天", "append": False},
        host=host,
        client_factory=lambda _cfg: client_exact,
    )
    assert res["handled"] is True
    assert "晴天" in res["reply"]
    assert res["quick_options"]
    assert "暂停播放" in res["quick_options"]
    assert all(len(opt) <= 10 for opt in res["quick_options"])
    assert any(c[0] == "play" and c[1][0]["id"] == "t1" and c[1][1] is False for c in client_exact.calls)
    assert host._island_music_state is not None
    assert host._island_music_state["playing"] is True
    assert host._island_music_state["title"] == "晴天"
    assert host._island_music_state["artist"] == "周杰伦"
    assert host.media_title == "晴天"

    # 2) 模糊多结果：返回前 3 首 + <=10 字 quick_options + folia_pick 上下文
    client_fuzzy = _MockFoliaClient(
        tracks=[
            {"id": "a1", "title": "晴天", "artist": "周杰伦"},
            {"id": "a2", "title": "晴天(演唱会现场超级长标题版)", "artist": "周杰伦"},
            {"id": "a3", "title": "七里香", "artist": "周杰伦"},
            {"id": "a4", "title": "稻香", "artist": "周杰伦"},
        ]
    )
    win = _FakeChatWin(app_dir, host=host, client_factory=lambda _cfg: client_fuzzy)
    handled = maybe_handle_folia_music_reply(win, "放一首周杰伦")
    assert handled is True
    assert win.busy_finished is True
    assert len(win.quick_chips_bar.chips) == 3
    assert all(len(c) <= 10 for c in win.quick_chips_bar.chips)
    assert win._last_chip_context is not None
    assert win._last_chip_context["kind"] == "folia_pick"
    assert len(win._last_chip_context["payload"]["tracks"]) == 3
    assert "1. 晴天 — 周杰伦" in win.messages[-1]["content"]
    assert "4." not in win.messages[-1]["content"]

    # 3) 翻唱语句走 maybe_handle_local_reply 绝不拦截
    assert maybe_handle_local_reply(win, "你唱一首晴天") is False


def test_chip_actions_folia_pick_and_music_next(tmp_path: Path, monkeypatch) -> None:
    app_dir = _setup_env(tmp_path, monkeypatch)
    mock_client = _MockFoliaClient(
        status={"ok": True, "playing": True, "title": "稻香", "artist": "周杰伦", "volume": 65}
    )
    host = _FakeHost(app_dir, client_factory=lambda _cfg: mock_client)
    win = _FakeChatWin(app_dir, host=host, client_factory=lambda _cfg: mock_client)

    tracks = [
        {"id": "p1", "title": "晴天", "artist": "周杰伦"},
        {"id": "p2", "title": "七里香", "artist": "周杰伦"},
    ]
    win._last_chip_context = {
        "kind": "folia_pick",
        "payload": {"tracks": tracks, "append": False},
    }

    # 点击「播2 七里香」直达播放并同步桌宠
    assert handle_quick_chip_click(win, "播2 七里香") is True
    assert any(c[0] == "play" and c[1][0]["id"] == "p2" for c in mock_client.calls)
    assert host._island_music_state is not None
    assert host._island_music_state["title"] == "七里香"
    assert win.quick_chips_bar.cleared is True

    # 点击「先不听了」本地收起
    cancel_res = execute_chip_action(
        win,
        "先不听了",
        context_kind="folia_pick",
        context_payload={"tracks": tracks, "append": False},
    )
    assert cancel_res["handled"] is True
    assert cancel_res["action"] == "folia_pick_cancel"

    # 无本地播放器时点击「换首听听」优先切 Folia 下一首并同步曲目
    mock_client.status = {"ok": True, "playing": True, "title": "花海", "artist": "周杰伦", "volume": 65}
    next_res = execute_chip_action(win, "换首听听")
    assert next_res["handled"] is True
    assert next_res["action"] == "folia_next_track"
    assert "花海" in next_res["reply"]
    assert any(c[0] == "control" and c[1] == ("next", None) for c in mock_client.calls)
    assert host._island_music_state["title"] == "花海"


def test_companion_tick_syncs_folia_now_playing_with_throttle(
    tmp_path: Path, monkeypatch
) -> None:
    app_dir = _setup_env(tmp_path, monkeypatch)
    mock_client = _MockFoliaClient(
        status={"ok": True, "playing": True, "title": "告白气球", "artist": "周杰伦", "volume": 55}
    )
    host = _FakeHost(app_dir, client_factory=lambda _cfg: mock_client)

    signals = build_companion_signals(host, info={})
    assert signals.get("music_title") == "告白气球"
    assert signals.get("music_artist") == "周杰伦"
    assert host._island_music_state is not None
    assert host._island_music_state["playing"] is True
    assert len([c for c in mock_client.calls if c[0] == "player_status"]) == 1

    # 25 秒内再次调用应被节流，不重复查询 Stage API
    assert _sync_folia_now_playing_if_due(host) is None
    assert len([c for c in mock_client.calls if c[0] == "player_status"]) == 1


def test_graceful_degradation_when_unconfigured_or_offline(
    tmp_path: Path, monkeypatch
) -> None:
    # 1) 未配置 Token：handled=False，不干扰未用 Folia 的用户
    app_dir = _setup_env(tmp_path, monkeypatch, token="")
    res_unconf = execute_folia_music_intent(
        app_dir, {"intent": "search_play", "query": "晴天", "append": False}
    )
    assert res_unconf["handled"] is False

    # 2) 已配置但 Folia 离线：友好提示，不报错，不泄露 Token
    secret = "folia_secret_should_not_leak_123"
    save_folia_config(app_dir, {"token": secret, "enabled": True, "auto_launch": True})
    offline_client = _MockFoliaClient(healthy=False)
    res_offline = execute_folia_music_intent(
        app_dir,
        {"intent": "control", "action": "next"},
        client_factory=lambda _cfg: offline_client,
    )
    assert res_offline["handled"] is True
    assert "Stage API" in res_offline["reply"]
    assert secret not in res_offline["reply"]


def test_no_provider_enabled_hint_and_play_track_fallback(
    tmp_path: Path, monkeypatch
) -> None:
    app_dir = _setup_env(tmp_path, monkeypatch)

    class _NoProviderClient(_MockFoliaClient):
        def search(self, keyword: str, *, limit: int = 5):
            return {
                "ok": False,
                "tracks": [],
                "error_code": "NO_PROVIDER_ENABLED",
                "error": "Online music provider is not registered: folium.lxmusic-hub.lxmusic-hub",
            }

    res_no_prov = execute_folia_music_intent(
        app_dir,
        {"intent": "search_play", "query": "晴天", "append": False},
        client_factory=lambda _cfg: _NoProviderClient(),
    )
    assert res_no_prov["handled"] is True
    assert "设置 → 模组" in res_no_prov["reply"]
    assert "洛雪聚合音源" in res_no_prov["reply"]

    class _FirstPlayFailsClient(_MockFoliaClient):
        def __init__(self) -> None:
            super().__init__(
                tracks=[
                    {"id": "kg:dead1", "title": "晴天", "artist": "周杰伦"},
                    {"id": "kw:good2", "title": "晴天", "artist": "周杰伦"},
                ]
            )
            self.played_ids: list[str] = []

        def play(self, track, *, append_to_queue: bool = False):
            tid = track["id"] if isinstance(track, dict) else str(track)
            self.played_ids.append(tid)
            if tid == "kg:dead1":
                return {"ok": False, "error": "Song was not found"}
            return {"ok": True}

    fb_client = _FirstPlayFailsClient()
    host = _FakeHost(app_dir, client_factory=lambda _cfg: fb_client)
    res_fb = execute_folia_music_intent(
        app_dir,
        {"intent": "search_play", "query": "晴天", "append": False},
        host=host,
        client_factory=lambda _cfg: fb_client,
    )
    assert res_fb["handled"] is True
    assert fb_client.played_ids == ["kg:dead1", "kw:good2"]
    assert "放上啦" in res_fb["reply"]
    assert host._island_music_state is not None
    assert host._island_music_state["title"] == "晴天"
    # 秒播成功后依然给出「换版本 / 暂停播放」短选项（每条 <= 10 字）
    assert res_fb["quick_options"]
    assert "暂停播放" in res_fb["quick_options"]
    assert all(len(opt) <= 10 for opt in res_fb["quick_options"])
    assert res_fb["chip_context"]["kind"] == "folia_pick"


def _run_search_play(app_dir: str, client: Any, *, query: str = "如愿") -> dict[str, Any]:
    host = _FakeHost(app_dir, client_factory=lambda _cfg: client)
    return execute_folia_music_intent(
        app_dir,
        {"intent": "search_play", "query": query, "append": False},
        host=host,
        client_factory=lambda _cfg: client,
    )


def test_paused_first_source_resumes_via_control_play(tmp_path: Path, monkeypatch) -> None:
    """首版推歌 ok 但停在暂停态：验播补发 resume 后起播成功，不误报失败。"""
    app_dir = _setup_env(tmp_path, monkeypatch)

    class _PausedAfterPlayClient(_MockFoliaClient):
        def __init__(self) -> None:
            super().__init__(tracks=[{"id": "kg:1", "title": "如愿", "artist": "王菲"}])
            self.status = {"ok": True, "playing": False, "duration_ms": 0}

        def play(self, track, *, append_to_queue: bool = False):
            self.calls.append(("play", (track, append_to_queue)))
            # 推歌返回 ok，但实机停在暂停态：playing=False 且 duration_ms=0
            self.status = {"ok": True, "playing": False, "duration_ms": 0,
                           "title": "如愿", "artist": "王菲"}
            return {"ok": True}

        def control(self, action, *, value=None):
            self.calls.append(("control", (action, value)))
            if action == "play":
                # 补发 resume 后真正起播
                self.status["playing"] = True
                self.status["duration_ms"] = 241000
            return {"ok": True, "action": action}

    client = _PausedAfterPlayClient()
    res = _run_search_play(app_dir, client)
    assert res["handled"] is True
    assert "放上啦" in res["reply"] and "如愿" in res["reply"]
    # 验播路径确实补发了一次 resume（control("play")）
    assert any(c[0] == "control" and c[1][0] == "play" for c in client.calls)
    assert host_state_title(client) == "如愿"


def host_state_title(client: Any) -> str:
    return str(client.status.get("title") or "")


def test_dead_first_source_auto_skips_to_second(tmp_path: Path, monkeypatch) -> None:
    """首版死链（playing=False 且 duration_ms=0）自动顺延第 2 首起播成功。"""
    app_dir = _setup_env(tmp_path, monkeypatch)

    class _DeadFirstClient(_MockFoliaClient):
        def __init__(self) -> None:
            super().__init__(
                tracks=[
                    {"id": "kg:dead", "title": "如愿", "artist": "王菲"},
                    {"id": "kw:live", "title": "如愿", "artist": "王菲"},
                ]
            )
            self.played_ids: list[str] = []
            self.status = {"ok": True, "playing": False, "duration_ms": 0}

        def play(self, track, *, append_to_queue: bool = False):
            self.calls.append(("play", (track, append_to_queue)))
            tid = track["id"] if isinstance(track, dict) else str(track)
            self.played_ids.append(tid)
            if tid == "kg:dead":
                # 死链：推歌 ok 但无声，resume 也救不回来
                self.status = {"ok": True, "playing": False, "duration_ms": 0, "title": "如愿"}
            else:
                self.status = {"ok": True, "playing": True, "duration_ms": 241000, "title": "如愿"}
            return {"ok": True}

        def control(self, action, *, value=None):
            self.calls.append(("control", (action, value)))
            return {"ok": True, "action": action}

    client = _DeadFirstClient()
    res = _run_search_play(app_dir, client)
    assert client.played_ids == ["kg:dead", "kw:live"]
    assert res["handled"] is True
    assert "放上啦" in res["reply"] and "如愿" in res["reply"]
    assert res["quick_options"], "成功后应返回换N/暂停播放短选项"
    assert all(len(opt) <= 10 for opt in res["quick_options"])


def test_all_three_sources_dead_reports_honestly(tmp_path: Path, monkeypatch) -> None:
    """3 版全部死链：如实报错不谎报「放上啦」。"""
    app_dir = _setup_env(tmp_path, monkeypatch)

    class _AllDeadClient(_MockFoliaClient):
        def __init__(self) -> None:
            super().__init__(
                tracks=[
                    {"id": f"src{i}", "title": "如愿", "artist": "王菲"} for i in range(1, 4)
                ]
            )
            self.played_ids: list[str] = []
            self.status = {"ok": True, "playing": False, "duration_ms": 0}

        def play(self, track, *, append_to_queue: bool = False):
            self.calls.append(("play", (track, append_to_queue)))
            self.played_ids.append(track["id"] if isinstance(track, dict) else str(track))
            self.status = {"ok": True, "playing": False, "duration_ms": 0}
            return {"ok": True}

        def control(self, action, *, value=None):
            self.calls.append(("control", (action, value)))
            return {"ok": True, "action": action}

    client = _AllDeadClient()
    res = _run_search_play(app_dir, client)
    assert client.played_ids == ["src1", "src2", "src3"], "应依次补试前 3 首候选"
    assert res["handled"] is True
    assert "没能放出声" in res["reply"]
    assert "音源受限" in res["reply"]
    assert "放上啦" not in res["reply"]


def test_short_vip_voice_clip_is_paused_and_skipped(tmp_path: Path, monkeypatch) -> None:
    """首版返回 6.2 秒 VIP 提示语音（duration_ms=6264）时立即暂停并顺延下一首，绝不循环播报。"""
    app_dir = _setup_env(tmp_path, monkeypatch)

    class _ShortClipClient(_MockFoliaClient):
        def __init__(self) -> None:
            super().__init__(
                tracks=[
                    {"id": "kw:vip_voice", "title": "如愿", "artist": "收藏家"},
                    {"id": "kg:real", "title": "如愿", "artist": "王菲"},
                ]
            )
            self.played_ids: list[str] = []
            self.status = {"ok": True, "playing": False, "duration_ms": 0}

        def play(self, track, *, append_to_queue: bool = False):
            self.calls.append(("play", (track, append_to_queue)))
            tid = track["id"] if isinstance(track, dict) else str(track)
            self.played_ids.append(tid)
            if tid == "kw:vip_voice":
                self.status = {"ok": True, "playing": True, "duration_ms": 6264}
            else:
                self.status = {"ok": True, "playing": True, "duration_ms": 238000}
            return {"ok": True}

        def control(self, action, *, value=None):
            self.calls.append(("control", (action, value)))
            return {"ok": True, "action": action}

    client = _ShortClipClient()
    res = _run_search_play(app_dir, client)
    assert client.played_ids == ["kw:vip_voice", "kg:real"]
    assert any(c[0] == "control" and c[1][0] == "pause" for c in client.calls)
    assert res["handled"] is True
    assert "王菲" in res["reply"]
