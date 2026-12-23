# -*- coding: utf-8 -*-
"""Phase 2 隔离单测：Windows GSMTC 零开销媒体观察器 + 防剧透守卫 + 防打扰冷却锁。"""
from __future__ import annotations

from petcore.events import EVT_MUSIC_TRACK_CHANGED, PetEventBus
from petcore.life.companion_trigger import (
    SPOILER_GUARD_DIRECTIVE,
    MediaCompanionTrigger,
    SpoilerGuard,
    format_timecode,
)
from petcore.life.media_observer import (
    GSMTCMediaObserver,
    MediaSnapshot,
    detect_media_platform,
    read_windows_gsmtc_snapshot,
)
from petcore.proactive.interruptibility import InterruptibilityInput


def _make_snap(
    title: str = "晴天",
    artist: str = "周杰伦",
    platform: str = "netease",
    app_id: str = "cloudmusic.exe",
    position_sec: float = 45.0,
    duration_sec: float = 269.0,
    status: str = "playing",
    captured_at: float = 1000.0,
) -> MediaSnapshot:
    return MediaSnapshot(
        app_id=app_id,
        platform=platform,
        title=title,
        artist=artist,
        position_sec=position_sec,
        duration_sec=duration_sec,
        status=status,
        captured_at=captured_at,
    )


def test_platform_detection_covers_major_apps_and_browsers():
    assert detect_media_platform("bilibili.exe") == "bilibili"
    assert detect_media_platform("msedge.exe", title="【4K】进击的巨人 - 哔哩哔哩") == "bilibili"
    assert detect_media_platform("chrome.exe", title="Lofi Girl - YouTube") == "youtube"
    assert detect_media_platform("cloudmusic.exe") == "netease"
    assert detect_media_platform("QQMusic.exe") == "qqmusic"
    assert detect_media_platform("Spotify.exe") == "spotify"
    assert detect_media_platform("PotPlayerMini64.exe") == "potplayer"
    assert detect_media_platform("unknown_player.exe", title="Local Clip") == "other"


def test_gsmtc_graceful_degradation_in_test_mode(monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    assert read_windows_gsmtc_snapshot() is None


def test_media_observer_publishes_track_changed_event():
    bus = PetEventBus()
    received = []
    bus.subscribe(EVT_MUSIC_TRACK_CHANGED, lambda ev: received.append(ev))

    queue = [
        _make_snap(title="晴天", artist="周杰伦", position_sec=10.0),
        _make_snap(title="晴天", artist="周杰伦", position_sec=25.0),  # 同一首歌不重复发
        _make_snap(title="夜曲", artist="周杰伦", position_sec=5.0),   # 切歌触发事件
    ]
    it = iter(queue)
    obs = GSMTCMediaObserver(provider=lambda: next(it, None), event_bus=bus)

    s1 = obs.poll()
    s2 = obs.poll()
    s3 = obs.poll()
    assert s1 is not None and s2 is not None and s3 is not None
    assert len(received) == 2
    assert received[0].payload["title"] == "晴天"
    assert received[1].payload["title"] == "夜曲"


def test_spoiler_guard_locks_position_and_injects_directive():
    guard = SpoilerGuard()
    snap = _make_snap(
        title="葬送的芙莉莲 第10集",
        artist="B站番剧",
        platform="bilibili",
        app_id="msedge.exe",
        position_sec=754.0,
        duration_sec=1440.0,
    )
    assert format_timecode(754.0) == "12:34"
    assert guard.is_timestamp_allowed(700.0, snap) is True
    assert guard.is_timestamp_allowed(754.0, snap) is True
    assert guard.is_timestamp_allowed(755.0, snap) is False

    ctx = guard.build_companion_context(snap, extra_note="画面切到战斗场景")
    assert SPOILER_GUARD_DIRECTIVE in ctx
    assert "12:34/24:00" in ctx
    assert "葬送的芙莉莲" in ctx


def test_companion_trigger_cooldown_pause_ending_and_fullscreen_veto():
    trig = MediaCompanionTrigger(min_interval_sec=120.0)
    casual = InterruptibilityInput(window_category="video", fullscreen=False, dnd=False)

    # 1) 切歌/新片 -> 允许轻浮气泡
    d1 = trig.evaluate(_make_snap(title="番剧EP01", position_sec=10.0, duration_sec=1440.0), signals=casual, now=1000.0)
    assert d1.should_trigger is True
    assert d1.event_kind == "track_changed"
    assert SPOILER_GUARD_DIRECTIVE in d1.companion_context

    # 2) 播放中 40 秒 -> 默认静默陪伴
    d2 = trig.evaluate(_make_snap(title="番剧EP01", position_sec=50.0, duration_sec=1440.0), signals=casual, now=1040.0)
    assert d2.should_trigger is False
    assert d2.reason == "silent_accompany_cooldown"

    # 3) 用户暂停 -> 允许轻气泡
    d3 = trig.evaluate(
        _make_snap(title="番剧EP01", position_sec=60.0, duration_sec=1440.0, status="paused"),
        signals=casual,
        now=1050.0,
    )
    assert d3.should_trigger is True
    assert d3.event_kind == "paused"

    # 4) 恢复播放并等待 >=120s -> 允许一次伴随气泡
    d4 = trig.evaluate(
        _make_snap(title="番剧EP01", position_sec=200.0, duration_sec=1440.0, status="playing"),
        signals=casual,
        now=1190.0,
    )
    assert d4.should_trigger is True
    assert d4.event_kind == "playing_steady"

    # 5) 片尾（>=92%）-> 允许片尾吐槽
    d5 = trig.evaluate(
        _make_snap(title="番剧EP01", position_sec=1360.0, duration_sec=1440.0, status="playing"),
        signals=casual,
        now=1250.0,
    )
    assert d5.should_trigger is True
    assert d5.event_kind == "ending"

    # 6) 全屏免打扰 -> 即使切新片也一票否决
    fullscreen_sig = InterruptibilityInput(window_category="video", fullscreen=True)
    d6 = trig.evaluate(
        _make_snap(title="番剧EP02", position_sec=5.0, duration_sec=1440.0, status="playing"),
        signals=fullscreen_sig,
        now=1300.0,
    )
    assert d6.should_trigger is False
    assert d6.delivery_level == "silent"
    assert "fullscreen_veto" in d6.reason
