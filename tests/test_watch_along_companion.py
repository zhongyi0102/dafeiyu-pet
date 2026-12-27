# -*- coding: utf-8 -*-
"""Wave 6 阶段 3（「陪我看 / 陪我听」共时陪伴，纯 Python 零 Qt）隔离单测。"""
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from petcore.dialogue.text_polish import clean_pet_text, has_ai_cliche
from petcore.life.media_observer import MediaSnapshot
from petcore.proactive.capability_router import STATUS_EXECUTED
from petcore.proactive.companion_bridge import (
    CAP_CARE_FOLLOWUP,
    CAP_KNOW_ME_QUIZ,
    CAP_TOPIC_RESCUE,
    CAP_WATCH_ALONG,
    CompanionProactiveBridge,
)
from petcore.proactive.companion_tick import build_companion_signals, run_companion_tick
from petcore.proactive.watch_along_companion import (
    MODE_HYBRID,
    MODE_LIGHT,
    MODE_MUSIC_ONLY,
    build_watch_along_message,
    detect_watch_along_candidate,
)


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    return tmp_path


def test_modes_music_only_light_hybrid_and_sensitive_filter() -> None:
    """验证 music_only / light / hybrid 三档行为及敏感标题过滤。"""
    assert os.environ.get("DFY_TEST_MODE") == "1"

    video_signals: dict[str, Any] = {
        "window_title": "黑神话悟空全剧情解析 - 哔哩哔哩_bilibili - Google Chrome",
        "app_name": "chrome.exe",
        "dwell_sec": 150.0,
        "vision_allowed": True,
        "visual_hint": "画面切到了雪山Boss战",
    }
    music_signals: dict[str, Any] = {
        "media_info": MediaSnapshot(
            app_id="CloudMusic.exe",
            platform="netease",
            title="晴天",
            artist="周杰伦",
            position_sec=30.0,
            duration_sec=269.0,
            status="playing",
            captured_at=1_700_000_000.0,
        )
    }

    # 1. music_only：仅监听音乐，忽略视频页
    assert detect_watch_along_candidate(video_signals, mode=MODE_MUSIC_ONLY) is None
    m_cand = detect_watch_along_candidate(music_signals, mode=MODE_MUSIC_ONLY)
    assert m_cand is not None
    assert m_cand["media_kind"] == "music"
    assert m_cand["title"] == "晴天"
    assert m_cand["artist"] == "周杰伦"
    assert m_cand["suggest_vision_boost"] is False
    assert m_cand["visual_hint"] == ""

    # 2. light（默认）：识别视频标题，不建议视觉增强、不携带截图摘要
    v_light = detect_watch_along_candidate(video_signals, mode=MODE_LIGHT)
    assert v_light is not None
    assert v_light["media_kind"] == "video"
    assert v_light["title"] == "黑神话悟空全剧情解析"
    assert v_light["suggest_vision_boost"] is False
    assert v_light["visual_hint"] == ""

    # 3. hybrid：停留 >= 120s 且 vision_allowed=True 时才标记 suggest_vision_boost=True
    v_hybrid_short = detect_watch_along_candidate(
        {**video_signals, "dwell_sec": 60.0},
        mode=MODE_HYBRID,
    )
    assert v_hybrid_short is not None
    assert v_hybrid_short["suggest_vision_boost"] is False

    v_hybrid_denied = detect_watch_along_candidate(
        {**video_signals, "vision_allowed": False},
        mode=MODE_HYBRID,
    )
    assert v_hybrid_denied is not None
    assert v_hybrid_denied["suggest_vision_boost"] is False
    assert v_hybrid_denied["visual_hint"] == ""

    v_hybrid_ok = detect_watch_along_candidate(video_signals, mode=MODE_HYBRID)
    assert v_hybrid_ok is not None
    assert v_hybrid_ok["suggest_vision_boost"] is True
    assert "雪山" in v_hybrid_ok["visual_hint"]

    # 4. 敏感标题过滤（银行/密码/隐私/验证码/密钥/邮箱）
    for bad_title in (
        "招商银行网上银行登录 - Chrome",
        "账号安全验证码校验 - 哔哩哔哩",
        "1Password 密码库",
        "无痕浏览 - YouTube",
        "sk-1234567890abcdef 测试视频 - YouTube",
        "user@example.com 账单 - Chrome",
    ):
        assert (
            detect_watch_along_candidate(
                {"window_title": bad_title, "app_name": "chrome.exe"},
                mode=MODE_LIGHT,
            )
            is None
        )


def test_recent_titles_dedup_prevents_spam(tmp_path: Path) -> None:
    """同一歌名/视频名去重不刷屏（含标点与平台后缀归一化）。"""
    assert (
        detect_watch_along_candidate(
            {"music_title": "《晴天》 - 网易云音乐"},
            mode=MODE_LIGHT,
            recent_titles=("晴天",),
        )
        is None
    )

    bridge = CompanionProactiveBridge(str(tmp_path))
    first = bridge.evaluate_proactive_tick(
        {"today_str": "2026-12-25", "hour": 14, "music_title": "稻香", "music_artist": "周杰伦"},
        now=1_700_000_000.0,
    )
    assert len(first) == 1
    assert first[0]["name"] == CAP_WATCH_ALONG

    # 冷却期过后，同一首歌仍被去重拦截
    same_song = bridge.evaluate_proactive_tick(
        {"today_str": "2026-12-25", "hour": 15, "music_title": "稻香", "music_artist": "周杰伦"},
        now=1_700_003_000.0,
    )
    assert same_song == []

    # 换一首歌后正常触发
    next_song = bridge.evaluate_proactive_tick(
        {"today_str": "2026-12-25", "hour": 15, "music_title": "夜曲", "music_artist": "周杰伦"},
        now=1_700_003_000.0,
    )
    assert len(next_song) == 1
    assert next_song[0]["name"] == CAP_WATCH_ALONG
    assert "夜曲" in next_song[0]["message"]


def test_watch_along_message_style_clean_and_short_options() -> None:
    """文案经 clean_pet_text 清洗、无 AI 套话，quick_options 均 <= 10 字。"""
    cases = (
        {"media_kind": "music", "title": "七里香", "artist": "周杰伦", "mode": MODE_LIGHT},
        {"media_kind": "music", "title": "夜的第七章", "artist": "", "mode": MODE_MUSIC_ONLY},
        {
            "media_kind": "video",
            "title": "猫猫拆家合集",
            "mode": MODE_HYBRID,
            "visual_hint": "那只橘猫把纸箱咬烂了",
            "suggest_vision_boost": True,
        },
        {"media_kind": "reading", "title": "三体", "mode": MODE_LIGHT},
    )
    for params in cases:
        res = build_watch_along_message(params)
        msg = res["message"]
        assert msg
        assert msg == clean_pet_text(msg, max_chars=96)
        assert not has_ai_cliche(msg)
        opts = res["quick_options"]
        assert 2 <= len(opts) <= 3
        assert all(isinstance(o, str) and 1 <= len(o) <= 10 for o in opts)
        if params.get("visual_hint"):
            assert "橘猫" in msg


def test_bridge_priority_hard_guards_and_cooldown(tmp_path: Path) -> None:
    """优先级：情绪关怀 > 了解你问答 > 陪我看听 > 冷场救场；受硬门禁与 1800s 冷却约束。"""
    bridge = CompanionProactiveBridge(str(tmp_path))
    spec = bridge.router.get(CAP_WATCH_ALONG)
    assert spec is not None
    assert spec.daily_limit == 3
    assert spec.cooldown_sec == 1800.0

    # 1. 全屏/免打扰/游戏/专注/语音通话硬门禁全部拦截
    for guard_key in ("fullscreen", "is_fullscreen", "quiet", "in_dnd", "is_gaming", "is_focus_mode", "is_voice_call"):
        blocked = bridge.evaluate_proactive_tick(
            {
                guard_key: True,
                "today_str": "2026-12-25",
                "hour": 14,
                "music_title": "晴天",
            },
            now=1_700_000_000.0,
        )
        assert blocked == [], f"硬门禁 {guard_key} 未拦截 watch_along"

    # 2. 优先级：情绪关怀 > 陪我看听
    care_first = bridge.evaluate_proactive_tick(
        {
            "today_str": "2026-12-25",
            "hour": 14,
            "care_items": [{"topic": "胃不舒服", "category": "health", "status": "open"}],
            "music_title": "晴天",
            "idle_sec": 400.0,
        },
        now=1_700_000_010.0,
    )
    assert len(care_first) == 1
    assert care_first[0]["name"] == CAP_CARE_FOLLOWUP

    # 3. 优先级：了解你问答 > 陪我看听
    quiz_first = bridge.evaluate_proactive_tick(
        {
            "today_str": "2026-12-25",
            "hour": 14,
            "quiz_prompt": {"id": "music_taste", "question": "平时写东西时喜欢听什么歌？"},
            "music_title": "晴天",
            "idle_sec": 400.0,
        },
        now=1_700_000_020.0,
    )
    assert len(quiz_first) == 1
    assert quiz_first[0]["name"] == CAP_KNOW_ME_QUIZ

    # 4. 优先级：陪我看听 > 冷场救场
    watch_first = bridge.evaluate_proactive_tick(
        {
            "today_str": "2026-12-25",
            "hour": 14,
            "music_title": "晴天",
            "idle_sec": 400.0,
            "recent_messages": [{"role": "user", "content": "嗯"}],
        },
        now=1_700_000_030.0,
    )
    assert len(watch_first) == 1
    assert watch_first[0]["status"] == STATUS_EXECUTED
    assert watch_first[0]["name"] == CAP_WATCH_ALONG

    # 5. 冷却期内（<1800s）即使换歌也被冷却拦截，让位给冷场救场
    in_cooldown = bridge.evaluate_proactive_tick(
        {
            "today_str": "2026-12-25",
            "hour": 14,
            "music_title": "简单爱",
            "idle_sec": 400.0,
            "recent_messages": [{"role": "user", "content": "嗯"}],
        },
        now=1_700_000_500.0,
    )
    assert len(in_cooldown) == 1
    assert in_cooldown[0]["name"] == CAP_TOPIC_RESCUE


def test_companion_tick_collects_media_and_delivers(tmp_path: Path) -> None:
    """companion_tick 轻量采集宿主媒体/窗口信息并完整投递短句与短选项。"""
    spoken: list[tuple[str, bool]] = []
    chips: list[list[str]] = []

    class _FakeBar:
        def set_chips(self, opts: list[str]) -> None:
            chips.append(list(opts))

    class _FakeHost:
        def __init__(self) -> None:
            self.app_dir = str(tmp_path)
            self.cfg = {"watch_along_mode": "light", "companion_polish_async": False}
            self.chat_paused = False
            self.music_player = SimpleNamespace(
                is_playing=True,
                current_title="反方向的钟",
                current_artist="周杰伦",
            )
            self._pro_last_info = {
                "fullscreen": False,
                "title": "普通工作窗口",
                "proc": "notepad.exe",
            }
            self._pro_pending: dict[str, Any] = {}
            self.chat_window = SimpleNamespace(
                messages=[],
                call_engine=SimpleNamespace(active=False),
                quick_chips_bar=_FakeBar(),
            )
            self._companion_polish_async = False
            self._companion_polish_fn = lambda _p, _t: "你在听反方向的钟呀，这首前奏一响就很有感觉"

        def _in_dnd(self) -> bool:
            return False

        def _on_proactive_say(self, text: str, welcome: bool) -> None:
            spoken.append((text, welcome))

    host = _FakeHost()
    sigs = build_companion_signals(host, host.cfg)
    assert sigs["music_title"] == "反方向的钟"
    assert sigs["music_artist"] == "周杰伦"
    assert sigs["watch_along_mode"] == "light"

    # 强制使用独立时间窗口避免命早/晚安仪式
    host._companion_bridge = CompanionProactiveBridge(str(tmp_path))
    host._app_runtime = {
        "APP_DIR": str(tmp_path),
        "time": SimpleNamespace(localtime=lambda: SimpleNamespace(tm_hour=15, tm_min=10)),
    }

    assert run_companion_tick(host, host.cfg) is True
    assert len(spoken) == 1
    assert "反方向的钟" in spoken[0][0]
    assert spoken[0][1] is False
    assert len(chips) == 1
    assert 2 <= len(chips[0]) <= 3
    assert all(len(c) <= 10 for c in chips[0])
