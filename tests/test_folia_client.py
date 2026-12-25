# -*- coding: utf-8 -*-
"""test_folia_client.py — Wave 10 阶段 1：Folia Stage API 客户端、自动拉起与 Token 脱敏绑定隔离单测。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from petcore.chat.growth_reply import maybe_handle_folia_admin_command, maybe_handle_local_reply
from petcore.life.folia_client import (
    DEFAULT_FOLIA_BASE_URL,
    FoliaStageClient,
    folia_config_path,
    handle_folia_admin_command,
    is_allowed_base_url,
    load_folia_config,
    mask_token,
    parse_folia_admin_command,
    save_folia_config,
)


class _FakeChatWin:
    def __init__(self, app_dir: str, *, sid: str = "s_normal", title: str = "日常闲聊") -> None:
        self._chat_runtime = {"APP_DIR": app_dir}
        self._session: dict[str, Any] = {"id": sid, "title": title, "messages": []}
        self.messages = self._session["messages"]
        self.appended: list[tuple[str, str, str]] = []
        self.busy_finished = False
        self.saved_count = 0
        self._turn_user_text = ""

    def _current_session(self) -> dict[str, Any]:
        return self._session

    def append_external_to_session(self, sid: str, role: str, text: str) -> None:
        self.appended.append((sid, role, text))
        self._session["messages"].append({"role": role, "content": text})

    def save_history(self) -> None:
        self.saved_count += 1

    def _finish_busy(self) -> None:
        self.busy_finished = True


def test_config_atomic_rw_and_mask_token(tmp_path: Path, monkeypatch) -> None:
    app_dir = str(tmp_path)
    monkeypatch.setenv("DFY_APP_DIR", app_dir)
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    assert os.environ["DFY_APP_DIR"] == app_dir

    # 默认值 + 兼容 cfg["folia_cfg"]
    cfg_default = load_folia_config(app_dir, cfg={"folia_cfg": {"base_url": "http://127.0.0.1:39999/"}})
    assert cfg_default["base_url"] == "http://127.0.0.1:39999"
    assert cfg_default["token"] == ""
    assert cfg_default["auto_launch"] is True
    assert cfg_default["enabled"] is True

    # 原子写盘 & 读取优先 folia_config.json
    secret = "folia_live_secret_987654321"
    saved = save_folia_config(app_dir, {"base_url": "http://127.0.0.1:32107/", "token": secret})
    assert saved["base_url"] == DEFAULT_FOLIA_BASE_URL
    assert saved["token"] == secret

    cfg_file = Path(folia_config_path(app_dir))
    assert cfg_file.is_file()
    raw = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert raw["token"] == secret

    # mask_token 全程脱敏
    assert mask_token("") == ""
    assert mask_token("abc") == "***"
    masked = mask_token(secret)
    assert "***" in masked
    assert secret not in masked
    assert masked == "fo***"

    # URL 白名单：仅本机回环或局域网
    assert is_allowed_base_url("http://127.0.0.1:32107") is True
    assert is_allowed_base_url("http://localhost:32107") is True
    assert is_allowed_base_url("http://[::1]:32107") is True
    assert is_allowed_base_url("http://192.168.1.25:32107") is True
    assert is_allowed_base_url("https://evil.example.com/stage") is False


def test_stage_api_methods_and_error_degradation(monkeypatch) -> None:
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    secret = "tok_super_secret_xyz"
    calls: list[tuple[str, str, Any, dict[str, str]]] = []

    def fake_transport(method: str, url: str, payload: Any, headers: dict[str, str], _timeout: float) -> dict[str, Any]:
        calls.append((method, url, payload, dict(headers)))
        if url.endswith("/stage/health"):
            return {"ok": True, "status_code": 200, "data": {"status": "ok", "version": "1.2.0"}}
        if url.endswith("/stage/player/status"):
            return {
                "ok": True,
                "status_code": 200,
                "data": {
                    "data": {
                        "isPlaying": True,
                        "volume": 65,
                        "currentTrack": {
                            "trackId": "t-1",
                            "name": "晴天",
                            "artists": [{"name": "周杰伦"}],
                            "album": {"name": "叶惠美"},
                        },
                    }
                },
            }
        if url.endswith("/stage/player/search"):
            return {
                "ok": True,
                "status_code": 200,
                "data": {
                    "results": [
                        {"id": "s1", "title": "稻香", "artist": "周杰伦", "album": "魔杰座", "source": "netease"},
                        {"id": "s2", "title": "七里香", "artist": "周杰伦", "album": "七里香", "source": "qq"},
                    ]
                },
            }
        if url.endswith("/stage/player/play"):
            return {"ok": True, "status_code": 200, "data": {"queued": bool((payload or {}).get("appendToQueue"))}}
        if url.endswith("/stage/player/control"):
            return {"ok": True, "status_code": 200, "data": {"applied": (payload or {}).get("action")}}
        if url.endswith("/stage/player/queue"):
            return {"ok": True, "status_code": 200, "data": {"queue": [{"id": "s1", "title": "稻香", "artist": "周杰伦"}]}}
        return {"ok": False, "status_code": 404, "error": "not found"}

    client = FoliaStageClient(DEFAULT_FOLIA_BASE_URL, secret, transport=fake_transport)

    h = client.health()
    assert h["ok"] is True
    assert calls[-1][3]["Authorization"] == f"Bearer {secret}"

    st = client.player_status()
    assert st["ok"] is True
    assert st["playing"] is True
    assert st["title"] == "晴天"
    assert st["artist"] == "周杰伦"
    assert st["album"] == "叶惠美"
    assert st["volume"] == 65

    sr = client.search("周杰伦", limit=5)
    assert sr["ok"] is True
    assert len(sr["tracks"]) == 2
    assert sr["tracks"][0]["title"] == "稻香"
    assert sr["tracks"][0]["source"] == "netease"

    pl = client.play(sr["tracks"][0], append_to_queue=True)
    assert pl["ok"] is True
    assert calls[-1][2]["appendToQueue"] is True
    assert calls[-1][2]["id"] == "s1"

    ctl = client.control("volume", value=80)
    assert ctl["ok"] is True
    assert calls[-1][2] == {"action": "volume", "value": 80}

    bad_ctl = client.control("destroy_all")
    assert bad_ctl["ok"] is False

    q = client.get_queue()
    assert q["ok"] is True
    assert len(q["tracks"]) == 1
    assert q["tracks"][0]["title"] == "稻香"

    # 错误降级 + 报错脱敏（绝不泄露 token）
    def failing_transport(*_args: Any) -> dict[str, Any]:
        raise RuntimeError(f"auth failed with token={secret}")

    err_client = FoliaStageClient(DEFAULT_FOLIA_BASE_URL, secret, transport=failing_transport)
    err_res = err_client.health()
    assert err_res["ok"] is False
    assert secret not in err_res["error"]
    assert "***" in err_res["error"]

    # 测试模式下未注入 transport 绝不发起真实外部连接
    no_transport_client = FoliaStageClient(DEFAULT_FOLIA_BASE_URL, secret)
    blocked = no_transport_client.health()
    assert blocked["ok"] is False
    assert "测试模式" in blocked["error"]


def test_ensure_running_auto_launches_and_polls(monkeypatch) -> None:
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    state = {"health_calls": 0, "launched_paths": [], "sleeps": []}

    def fake_transport(method: str, url: str, *_args: Any) -> dict[str, Any]:
        assert method == "GET" and url.endswith("/stage/health")
        state["health_calls"] += 1
        if state["health_calls"] < 3:
            return {"ok": False, "status_code": 0, "error": "connection refused"}
        return {"ok": True, "status_code": 200, "data": {"status": "ok"}}

    def fake_launcher(exe_path: str) -> None:
        state["launched_paths"].append(exe_path)

    client = FoliaStageClient(
        DEFAULT_FOLIA_BASE_URL,
        "tok_123456",
        exe_path=r"D:\Program Files\folia\Folia.exe",
        transport=fake_transport,
        launcher=fake_launcher,
        sleep_fn=lambda s: state["sleeps"].append(s),
    )
    res = client.ensure_running(wait_sec=3.0)
    assert res == {"ok": True, "launched": True, "error": ""}
    assert state["launched_paths"] == [r"D:\Program Files\folia\Folia.exe"]
    assert state["health_calls"] == 3
    assert len(state["sleeps"]) == 1

    # 已就绪时不再重复拉起
    res2 = client.ensure_running(wait_sec=3.0)
    assert res2 == {"ok": True, "launched": False, "error": ""}
    assert len(state["launched_paths"]) == 1


def test_folia_bind_redacts_token_in_chat_and_saves_config(tmp_path: Path, monkeypatch) -> None:
    app_dir = str(tmp_path)
    monkeypatch.setenv("DFY_APP_DIR", app_dir)
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    secret = "folia_secret_token_998877"

    win = _FakeChatWin(app_dir)

    def ok_factory(cfg: dict[str, Any]) -> FoliaStageClient:
        return FoliaStageClient(
            cfg["base_url"],
            cfg["token"],
            transport=lambda *_a: {"ok": True, "status_code": 200, "data": {"status": "ok"}},
        )

    handled = maybe_handle_folia_admin_command(
        win, f"/folia 绑定 http://127.0.0.1:32107 {secret}", client_factory=ok_factory
    )
    assert handled is True
    assert win.busy_finished is True
    assert len(win.appended) == 2

    # 用户气泡和助手回复中都绝不出现明文 Token
    user_entry = win.appended[0]
    bot_entry = win.appended[1]
    assert user_entry[1] == "user"
    assert user_entry[2] == "/folia 绑定 http://127.0.0.1:32107 ***"
    assert secret not in user_entry[2]
    assert bot_entry[1] == "assistant"
    assert secret not in bot_entry[2]
    assert "***" in bot_entry[2]
    assert "接口已连通" in bot_entry[2]

    # 磁盘配置确实保存了真实 Token
    saved = load_folia_config(app_dir)
    assert saved["token"] == secret
    assert saved["base_url"] == "http://127.0.0.1:32107"

    # 若外部已先写入明文用户消息再调 maybe_handle_local_reply，也会原地脱敏并保存
    win2 = _FakeChatWin(app_dir)
    raw_cmd = f"/folia 绑定 {secret}"
    win2.messages.append({"role": "user", "content": raw_cmd})
    win2._turn_user_text = raw_cmd
    assert maybe_handle_local_reply(win2, raw_cmd) is True
    assert win2.messages[0]["content"] == "/folia 绑定 ***"
    assert secret not in win2.messages[0]["content"]
    assert secret not in win2.messages[-1]["content"]
    assert win2.saved_count >= 1


def test_folia_status_unbind_and_normal_chat_passthrough(tmp_path: Path, monkeypatch) -> None:
    app_dir = str(tmp_path)
    monkeypatch.setenv("DFY_APP_DIR", app_dir)
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    secret = "tok_status_secret_5566"
    save_folia_config(app_dir, {"token": secret})

    def status_factory(cfg: dict[str, Any]) -> FoliaStageClient:
        def _tr(_m: str, url: str, *_a: Any) -> dict[str, Any]:
            if url.endswith("/stage/health"):
                return {"ok": True, "status_code": 200, "data": {"status": "ok"}}
            return {
                "ok": True,
                "status_code": 200,
                "data": {"playing": True, "title": "夜曲", "artist": "周杰伦"},
            }

        return FoliaStageClient(cfg["base_url"], cfg["token"], transport=_tr)

    st_res = handle_folia_admin_command(app_dir, "/folia 测试", client_factory=status_factory)
    assert st_res["handled"] is True
    assert st_res["ok"] is True
    assert "已连通" in st_res["reply"]
    assert "夜曲" in st_res["reply"]
    assert secret not in st_res["reply"]

    ub_res = handle_folia_admin_command(app_dir, "/folia 解绑")
    assert ub_res["handled"] is True
    assert ub_res["ok"] is True
    assert load_folia_config(app_dir)["token"] == ""

    # 普通聊天消息不误触发
    assert parse_folia_admin_command("帮我放一首周杰伦的歌") is None
    assert parse_folia_admin_command("/folia") is None
    win = _FakeChatWin(app_dir)
    assert maybe_handle_local_reply(win, "今天天气不错呀") is False
    assert win.appended == []


def test_parse_folia_bind_with_newline() -> None:
    raw_tok = "tok_multiline_secret_12345"
    for text in (
        f"/folia 绑定\n{raw_tok}",
        f"/folia 绑定{raw_tok}",
        f"/folia 绑定：{raw_tok}",
    ):
        parsed = parse_folia_admin_command(text)
        assert parsed is not None
        assert parsed["action"] == "bind"
        assert parsed["token"] == raw_tok
        assert raw_tok not in parsed["safe_user_text"]
        assert "***" in parsed["safe_user_text"]


def test_control_maps_play_to_resume_and_preserves_prev() -> None:
    seen: list[str] = []

    def fake_transport(method, url, payload, headers, timeout):
        seen.append(str((payload or {}).get("action") or ""))
        return {"ok": True, "status_code": 200, "data": {"applied": seen[-1]}}

    client = FoliaStageClient(DEFAULT_FOLIA_BASE_URL, "tok_test_wire", transport=fake_transport)
    assert client.control("play")["ok"] is True
    assert client.control("pause")["ok"] is True
    assert client.control("prev")["ok"] is True
    assert client.control("previous")["ok"] is True
    assert client.control("next")["ok"] is True
    assert seen == ["resume", "pause", "prev", "prev", "next"]
