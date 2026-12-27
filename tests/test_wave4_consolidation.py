# -*- coding: utf-8 -*-
"""test_wave4_consolidation.py — Wave 4A/4B/4C 全量隔离单元测试。

覆盖：共时陪伴信号归一化与单一冷却锁、自我关怀唯一写入真源与只读快照、
梦境静默保护、三档陪伴预设、ControlsDomain 拆瘦兼容、设置窗预设 UI 冒烟。
所有用例强制 DFY_TEST_MODE=1 + tmp_path 隔离，绝不触碰真实数据/弹窗/外网。
"""
from __future__ import annotations

import json
import logging
import os
import time

import pytest

from petcore.app.controls import ControlsDomain
from petcore.app.dream import DreamDomain
from petcore.life.companion_trigger import (
    MediaCompanionTrigger,
    evaluate_watch_along_trigger,
    normalize_watch_along_signals,
)
from petcore.life.media_observer import MediaSnapshot
from petcore.memory import self_care_hub as HUB
from petcore.memory.dream_engine import DreamConsolidationEngine
from petcore.memory.store import MemoryStore
from petcore.proactive.companion_bridge import CAP_WATCH_ALONG, CompanionProactiveBridge
from petcore.settings import presets as PRESETS


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path / "app"))
    os.makedirs(str(tmp_path / "app"), exist_ok=True)
    return tmp_path


def _music_snapshot(**over):
    data = dict(
        app_id="CloudMusic.exe",
        platform="netease",
        title="晴天",
        artist="周杰伦",
        position_sec=30.0,
        duration_sec=269.0,
        status="playing",
        captured_at=1_700_000_000.0,
    )
    data.update(over)
    return MediaSnapshot(**data)


class _Sig:
    def __init__(self):
        self.slots = []

    def connect(self, fn):
        self.slots.append(fn)

    def emit(self, *a):
        for fn in list(self.slots):
            fn(*a)


class _State:
    def __init__(self):
        self.pet_changed = _Sig()
        self.reminder_changed = _Sig()

    def publish(self, *a, **k):
        pass


# ---------- 4A ----------


def test_4a_normalize_watch_along_signals() -> None:
    assert os.environ.get("DFY_TEST_MODE") == "1"
    snap = _music_snapshot()
    out = normalize_watch_along_signals(
        {
            "window_title": " 视频 - Chrome ",
            "app_name": "chrome.exe",
            "dwell_sec": "150",
            "vision_allowed": 1,
            "visual_hint": " 画面切到雪山 ",
            "gaming": True,
        },
        island_music={"playing": True, "title": "晴天", "artist": "周杰伦"},
        media_snap=snap,
        player_title="不该覆盖",
        cfg={
            "watch_along_mode": "hybrid",
            "watch_along_vision_allowed": False,
            "watch_along_enabled": False,
        },
    )
    assert out["window_title"] == "视频 - Chrome"
    assert out["app_name"] == "chrome.exe"
    assert out["dwell_sec"] == 150.0
    assert out["vision_allowed"] is True
    assert out["visual_hint"] == "画面切到雪山"
    assert out["is_gaming"] is True
    assert out["music_title"] == "晴天"
    assert out["music_artist"] == "周杰伦"
    assert out["media_info"] is snap
    assert out["watch_along_mode"] == "hybrid"
    assert out["watch_along_enabled"] is False

    # 空输入 / 非映射输入安全兜底
    assert normalize_watch_along_signals(None) == {}
    assert normalize_watch_along_signals("bad", island_music="bad") == {}

    # 异常字段不传播异常；dwell_sec 转换失败时该字段被安全丢弃
    bad = normalize_watch_along_signals({"window_title": "X", "dwell_sec": "abc"})
    assert bad.get("window_title") == "X"
    assert "dwell_sec" not in bad

    # 音乐来源优先级：island_music(playing) > direct_title > player_title
    assert normalize_watch_along_signals(
        None, island_music={"playing": False, "title": "x"}, direct_title=" 电台 "
    )["music_title"] == "电台"
    pl = normalize_watch_along_signals(None, player_title="歌", player_artist="人")
    assert pl["music_title"] == "歌" and pl["music_artist"] == "人"


def test_4a_single_cooldown_lock_and_spoiler_guard() -> None:
    assert os.environ.get("DFY_TEST_MODE") == "1"
    snap = _music_snapshot()
    signals = {"media_info": snap}
    trigger = MediaCompanionTrigger()

    first = evaluate_watch_along_trigger(signals, mode="light", trigger=trigger, now=1000.0)
    assert first is not None
    assert first["media_kind"] == "music"
    assert "[严格防剧透" in first["spoiler_safe_context"]
    assert first["spoiler_safe_context"].startswith("[一起听/看]")

    # 同一稳态播放快照 10 秒后再次触发 → 被统一冷却锁拦截
    second = evaluate_watch_along_trigger(signals, mode="light", trigger=trigger, now=1010.0)
    assert second is None

    # 超过最小间隔（120s）后稳态播放可再次放行
    third = evaluate_watch_along_trigger(signals, mode="light", trigger=trigger, now=1200.0)
    assert third is not None
    assert "[严格防剧透" in third["spoiler_safe_context"]


def test_4a_companion_bridge_uses_media_trigger(tmp_path) -> None:
    assert os.environ.get("DFY_TEST_MODE") == "1"
    bridge = CompanionProactiveBridge(str(tmp_path / "app"))
    assert isinstance(bridge._media_trigger, MediaCompanionTrigger)

    snap = _music_snapshot()
    signals = {"media_info": snap, "watch_along_mode": "light"}
    cands = bridge._build_candidates(signals, 1_700_000_100.0)
    watch = [c for c in cands if c[0] == CAP_WATCH_ALONG]
    assert len(watch) == 1
    assert "[严格防剧透" in watch[0][1]["spoiler_safe_context"]

    # 第二次稳态心跳走同一 _media_trigger → 被冷却锁过滤，不再产出 watch 候选
    cands2 = bridge._build_candidates(signals, 1_700_000_110.0)
    assert [c for c in cands2 if c[0] == CAP_WATCH_ALONG] == []


# ---------- 4B ----------


def test_4b_self_care_hub_write_paths(tmp_path) -> None:
    assert os.environ.get("DFY_TEST_MODE") == "1"
    app_dir = str(tmp_path / "app")

    # collect_recent_chat_episodes
    chat_path = tmp_path / "app" / "data" / "chat" / "chats.json"
    chat_path.parent.mkdir(parents=True, exist_ok=True)
    chat_path.write_text(
        json.dumps(
            {
                "sessions": [
                    {"messages": [{"content": " 你好 "}, {"content": ""}, {"content": "在吗"}]},
                    {"messages": [{"content": "晚安"}]},
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    assert HUB.collect_recent_chat_episodes(app_dir) == ["你好", "在吗", "晚安"]
    assert HUB.collect_recent_chat_episodes(app_dir, limit=2) == ["在吗", "晚安"]
    assert HUB.collect_recent_chat_episodes(str(tmp_path / "missing")) == []

    # rebuild_memory_digests
    items = [
        {"id": 1, "text": "去公园散步", "time": "2026-12-21 10:00:00"},
        {"id": 2, "text": "吃了火锅", "time": "2026-12-21 19:00:00"},
        {"id": 3, "text": "读了本书", "time": "2026-12-22 09:00:00"},
    ]
    counts = HUB.rebuild_memory_digests(app_dir, items)
    assert counts["day"] == 2
    assert counts["week"] == 1
    assert counts["month"] == 1
    digest_path = tmp_path / "app" / "data" / "memory" / "memory_digest.json"
    assert digest_path.is_file()
    saved = json.loads(digest_path.read_text(encoding="utf-8"))
    assert saved["day"]["2026-12-21"]["text"].count("\n") == 1
    assert "去公园散步" in saved["day"]["2026-12-21"]["text"]

    # apply_dream_consolidation：解析并应用动作
    store = MemoryStore(os.path.join(app_dir, "memory.json"))
    store.add("今天去了公园", source="auto")
    mid = store.items[-1]["id"]
    raw = json.dumps([{"type": "promote", "memory_id": mid}])
    res = HUB.apply_dream_consolidation(store, raw, app_dir=app_dir)
    assert res["ok"] is True
    assert res["actions_count"] == 1
    assert res["stats"]["promoted"] == 1
    assert store.get(mid).get("pinned") is True
    assert HUB.apply_dream_consolidation(store, "not-json", app_dir=app_dir)["ok"] is False

    # apply_self_reflection：同一条观察第二次才采信
    cands = ["我喜欢安静地看书"]
    first = HUB.apply_self_reflection(app_dir, cands)
    assert first["adopted"] == []
    assert first["rendered_text"] == ""
    second = HUB.apply_self_reflection(app_dir, cands)
    assert len(second["adopted"]) == 1
    assert "我喜欢安静地看书" in second["rendered_text"]


def test_4b_readonly_snapshots_create_no_files(tmp_path) -> None:
    assert os.environ.get("DFY_TEST_MODE") == "1"
    empty = tmp_path / "empty_app"
    empty.mkdir()
    snap = HUB.get_self_care_readonly_snapshot(str(empty))
    assert snap["dream_diary_count"] == 0
    assert snap["growth_last_date"] == ""
    assert snap["portrait_confirmed_count"] == 0
    assert snap["self_model_count"] == 0
    assert list(empty.iterdir()) == []

    eng = DreamConsolidationEngine(str(empty))
    assert eng.get_readonly_summary() == {
        "diary_count": 0,
        "latest_date": "",
        "latest_title": "",
    }
    assert list(empty.iterdir()) == []

    # 存在数据文件时准确汇总
    pop = tmp_path / "pop_app"
    (pop / "memory").mkdir(parents=True)
    (pop / "data" / "state").mkdir(parents=True)
    (pop / "data" / "memory").mkdir(parents=True)
    (pop / "memory" / "dream_diary.json").write_text(
        json.dumps(
            {
                "entries": [
                    {"date": "2026-12-01", "title": "旧梦", "created_at": 1},
                    {"date": "2026-12-20", "title": "新梦", "created_at": 2},
                    {"date": "2026-12-10", "title": "中梦", "created_at": 3},
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (pop / "data" / "state" / "growth_catchup.json").write_text(
        json.dumps({"last_date": "2026-12-20", "last_ts": 123.5}),
        encoding="utf-8",
    )
    (pop / "data" / "memory" / "user_portrait.json").write_text(
        json.dumps({"dimensions": {"a": ["x", "y"], "b": ["z"]}}),
        encoding="utf-8",
    )
    (pop / "data" / "memory" / "self_model.json").write_text(
        json.dumps({"items": ["认识一", "", "   ", "认识二"]}, ensure_ascii=False),
        encoding="utf-8",
    )
    snap2 = HUB.get_self_care_readonly_snapshot(str(pop))
    assert snap2["growth_last_date"] == "2026-12-20"
    assert snap2["growth_last_ts"] == 123.5
    assert snap2["dream_diary_count"] == 3
    assert snap2["dream_latest_date"] == "2026-12-20"
    assert snap2["dream_latest_title"] == "新梦"
    assert snap2["portrait_confirmed_count"] == 3
    assert snap2["self_model_count"] == 2
    summary = DreamConsolidationEngine(str(pop)).get_readonly_summary()
    assert summary == {"diary_count": 3, "latest_date": "2026-12-20", "latest_title": "新梦"}


class _DreamHost(ControlsDomain, DreamDomain):
    def __init__(self, tmp_path):
        state_dir = tmp_path / "state"
        state_dir.mkdir(parents=True, exist_ok=True)
        self._app_runtime = {
            "APP_DIR": str(tmp_path / "app"),
            "DATA_STATE_DIR": str(state_dir),
            "TEST_MODE": False,
            "logging": logging,
            "log": lambda *a, **k: None,
        }
        self.cfg = {}
        self.spoken = []
        self.said = []
        self.chat_window = None
        self._in_dnd = lambda: False
        self._notification_paused = lambda: False
        self.voice_cfg = lambda: {"enabled": True, "chat_voice_autoplay": True}
        self.speak_voice = lambda msg: self.spoken.append(msg)
        self.say_main = lambda text, inner=False, voice=False: self.said.append(text)


def test_4b_dream_silent_in_manual_quiet(tmp_path) -> None:
    assert os.environ.get("DFY_TEST_MODE") == "1"
    host = _DreamHost(tmp_path)
    host.set_quiet_hours(1.0)
    assert host.is_quiet_mode() is True
    host._maybe_speak_dream("睡醒了，记住了一些事")
    assert host.spoken == []

    host.clear_quiet_mode()
    assert host.is_quiet_mode() is False
    host._maybe_speak_dream("睡醒了，记住了一些事")
    assert host.spoken == ["睡醒了，记住了一些事"]


# ---------- 4C ----------


class _PresetStubApp:
    def __init__(self):
        self.cfg = {
            "chat": {"api_key": "sk-test", "model": "demo"},
            "voice": {"gpt_url": "https://voice.local", "volume": 0.7},
            "city": "上海",
            "birthday": "1999-01-01",
            "features": {"auto_memory": True},
            "proactive_ai": {"idle_min": 45, "drives": {"care": 1}},
        }
        self.saved = 0

    def set_feature(self, key, on):
        self.cfg.setdefault("features", {})[key] = bool(on)
        return True

    def save_settings_changes(self, patch):
        self.cfg.update(patch)
        self.saved += 1
        return True

    def save_cfg(self):
        self.saved += 1
        return True


def test_4c_presets_switch_detect_and_preserve_personal_cfg() -> None:
    assert os.environ.get("DFY_TEST_MODE") == "1"
    app = _PresetStubApp()
    expect = {
        "quiet_idle": (False, False, False, False),
        "warm_companion": (True, True, False, True),
        "full_voice": (True, True, True, True),
    }
    for pid in ("quiet_idle", "warm_companion", "full_voice"):
        ok, msg = PRESETS.apply_preset_to_app(app, pid)
        assert ok is True and msg
        assert PRESETS.detect_active_preset(app.cfg) == pid
        idle_talk, pai_enabled, voice_enabled, bridge = expect[pid]
        assert app.cfg["features"]["idle_talk"] is idle_talk
        assert app.cfg["features"]["care_live_generate"] is False
        assert app.cfg["features"]["self_reflect"] is (pid != "quiet_idle")
        assert app.cfg["proactive_ai"]["enabled"] is pai_enabled
        # 用户自定义的 proactive_ai 字段必须保留
        assert app.cfg["proactive_ai"]["idle_min"] == 45
        assert app.cfg["proactive_ai"]["drives"] == {"care": 1}
        assert app.cfg["companion_bridge_enabled"] is bridge
        assert bool(app.cfg["voice"].get("enabled", False)) is voice_enabled
        assert app.cfg["chat"]["api_key"] == "sk-test"
        assert app.cfg["voice"]["gpt_url"] == "https://voice.local"
        assert app.cfg["voice"]["volume"] == 0.7
        assert app.cfg["city"] == "上海"
        assert app.cfg["birthday"] == "1999-01-01"

    # 安静挂机：主动搭话、待机碎碎念、语音自动播全部关闭
    PRESETS.apply_preset_to_app(app, "quiet_idle")
    assert app.cfg["proactive_ai"]["enabled"] is False
    assert app.cfg["features"]["idle_talk"] is False
    assert app.cfg["companion_bridge_enabled"] is False
    assert app.cfg["voice"]["enabled"] is False
    assert app.cfg["voice"]["chat_voice_autoplay"] is False

    assert PRESETS.detect_active_preset(None) == "custom"
    assert PRESETS.detect_active_preset({"features": {"idle_talk": False}}) == "custom"
    assert PRESETS.detect_active_preset(
        {"features": {"idle_talk": False, "care_live_generate": False, "self_reflect": False},
         "proactive_ai": {"enabled": False}, "companion_bridge_enabled": False,
         "voice": {"enabled": False, "chat_voice_reply": False, "chat_voice_autoplay": False},
         "unrelated": 1}) == "quiet_idle"
    with pytest.raises(ValueError):
        PRESETS.build_preset_patch("no_such_preset", app.cfg)
    ok, msg = PRESETS.apply_preset_to_app(app, "no_such_preset")
    assert ok is False and "未知预设" in msg


class _ControlsHost(ControlsDomain):
    def __init__(self, tmp_path):
        self._app_runtime = {
            "TEST_MODE": True,
            "APP_DIR": str(tmp_path / "app"),
            "logging": logging,
            "log": lambda *a, **k: None,
            "FEATURES": {
                "auto_memory": {"name": "自动记忆", "default": True},
                "proactive_chat": {"name": "主动搭话", "default": False},
            },
            "PET_VISIBLE": "VISIBLE",
            "PET_HIDDEN": "HIDDEN",
            "PET_TEMP_HIDDEN": "TEMP_HIDDEN",
            "PET_MODE_TEXT": {"wander": "闲逛", "stay": "停留"},
            "default_pet_name": lambda idx: "小宠%d" % idx,
        }
        self.cfg = {
            "pets": [
                {"id": "main", "name": "大肥鱼", "mode": "wander", "display": True},
                {"id": "pet1", "mode": "stay", "display": True},
            ]
        }
        self.pets = []
        self.main_pet = None
        self._capture_hidden = False


def test_4c_controls_domain_split_compat(tmp_path) -> None:
    assert os.environ.get("DFY_TEST_MODE") == "1"
    host = _ControlsHost(tmp_path)
    names = [
        "add_pet", "rename_pet", "deoverlap_initial_pets", "spread_pets", "remove_pet",
        "get_pet_state", "pet_mode_text", "pet_name", "_pet_cfg",
        "set_visible", "toggle_visible", "restart_app", "quit_app",
        "_can_exit_app", "_finish_app_exit",
        "is_enabled", "set_feature", "_apply_feature_side_effects",
        "_do_acknowledge", "_ack_action_then_return", "_cancel_pending_return",
        "_event_delivery_valid", "_aff_pick", "_persona_pool", "_pick_line",
    ]
    for name in names:
        assert callable(getattr(ControlsDomain, name)), name
        assert callable(getattr(host, name)), name

    assert host.is_enabled("unknown_feature") is True
    assert host.is_enabled("auto_memory") is True
    assert host.is_enabled("proactive_chat") is False
    host.cfg["features"] = {"auto_memory": False, "proactive_chat": True}
    assert host.is_enabled("auto_memory") is False
    assert host.is_enabled("proactive_chat") is True

    assert host.pet_name("main") == "大肥鱼"
    assert host.pet_name("pet1") == "小宠1"
    assert host.pet_mode_text("main") == "闲逛"
    assert host.pet_mode_text("pet1") == "停留"
    assert host.get_pet_state("missing") == "HIDDEN"
    assert host.remove_pet("main") is False


def test_4c_settings_window_preset_ui_smoke(tmp_path) -> None:
    assert os.environ.get("DFY_TEST_MODE") == "1"
    from tests.conftest import get_qapp

    get_qapp()
    from petcore.settings.window import SettingsWindow

    class _StubApp:
        def __init__(self):
            self.cfg = {
                "pets": [{"id": "main", "name": "大肥鱼", "display": True, "mode": "wander"}],
                "features": {},
                "proactive_ai": {},
                "voice": {},
                "chat": {"api_key": "sk-test", "gpt_url": "https://chat.local"},
                "city": "上海",
                "birthday": "0101",
                "ui_theme": "auto",
            }
            self.main_pet = None
            self.pets = []
            self.state = _State()
            self.chat_window = None
            self.settings_window = None
            self._app_runtime = {"TEST_MODE": True, "APP_DIR": str(tmp_path / "app")}

        def is_enabled(self, key):
            return bool((self.cfg.get("features") or {}).get(key, True))

        def set_feature(self, key, on):
            self.cfg.setdefault("features", {})[key] = bool(on)
            return True

        def save_settings_changes(self, patch):
            self.cfg.update(patch)
            return True

        def save_cfg(self):
            return True

        def say_main(self, *a, **k):
            pass

    app = _StubApp()
    win = SettingsWindow(app)
    try:
        buttons = win._preset_buttons
        assert set(buttons.keys()) == {"quiet_idle", "warm_companion", "full_voice"}
        for pid in ("quiet_idle", "warm_companion", "full_voice"):
            assert buttons[pid].minimumHeight() >= 32
            buttons[pid].click()
            assert PRESETS.detect_active_preset(app.cfg) == pid
            assert app.cfg["chat"]["api_key"] == "sk-test"
            assert app.cfg["city"] == "上海"
            assert app.cfg["birthday"] == "0101"
        assert "当前：" in win._preset_status_lab.text()

        # 折叠卡片搜索展开：默认收起的「实时台词」卡片应通过内部 QLabel（非标题）被搜索展开且不抛 TypeError
        cards = list(getattr(win, "_collapsible_cards", []))
        target = [c for c in cards if "实时台词" in c[0].text()]
        assert target
        assert target[0][0].text().startswith("▸")
        win.show()
        get_qapp().processEvents()
        win._expand_cards_for_search("耗 token")
        assert target[0][0].text().startswith("▾")
    finally:
        win.close()
        win.deleteLater()
        time.sleep(0)
