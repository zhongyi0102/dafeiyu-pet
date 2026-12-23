# -*- coding: utf-8 -*-
"""Phase 3 隔离单测：按需低频 pHash 抽帧「一起看」+ 灵动岛轻标签/微光角标桥接。"""
from __future__ import annotations

import os
import pytest

from petcore.life.companion_trigger import SPOILER_GUARD_DIRECTIVE
from petcore.life.life_ledger import DEFAULT_BOOK_ID, LifeLedger
from petcore.life.media_observer import MediaSnapshot
from petcore.life.watch_along_sampler import (
    WatchAlongSampler,
    build_island_life_badge,
    compute_dhash_64,
    hamming_distance,
    is_low_contrast_or_dark,
)


def _gradient_left_to_right() -> list[list[int]]:
    return [[int(c * 28) for c in range(9)] for _ in range(8)]


def _gradient_right_to_left() -> list[list[int]]:
    return [[int((8 - c) * 28) for c in range(9)] for _ in range(8)]


def _checker_pattern() -> list[list[int]]:
    return [[220 if (r + c) % 2 == 0 else 20 for c in range(9)] for r in range(8)]


def _black_frame() -> list[list[int]]:
    return [[2 for _ in range(9)] for _ in range(8)]


@pytest.fixture
def isolated_app_dir(tmp_path, monkeypatch):
    app_dir = str(tmp_path / "app")
    os.makedirs(app_dir, exist_ok=True)
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    monkeypatch.setenv("DFY_APP_DIR", app_dir)
    return app_dir


def test_dhash_64_and_hamming_distance_and_dark_filter():
    f_lr = _gradient_left_to_right()
    f_rl = _gradient_right_to_left()
    h1 = compute_dhash_64(f_lr)
    h2 = compute_dhash_64(f_rl)
    assert hamming_distance(h1, h1) == 0
    assert hamming_distance(h1, h2) == 64  # 左右梯度完全反转
    assert is_low_contrast_or_dark(_black_frame()) is True
    assert is_low_contrast_or_dark(f_lr) is False


def test_watch_along_sampler_gates_and_cooldowns():
    sampler = WatchAlongSampler(
        enabled=False,
        min_sample_interval_sec=25.0,
        min_comment_cooldown_sec=90.0,
        scene_change_threshold=12,
    )
    media = MediaSnapshot(
        app_id="msedge.exe",
        platform="bilibili",
        title="鬼灭之刃 柱训练篇",
        artist="B站",
        position_sec=320.0,
        duration_sec=1440.0,
        status="playing",
        captured_at=1000.0,
    )

    # 1) 未开启一起看 -> 严禁采样
    d0 = sampler.evaluate_frame(_gradient_left_to_right(), media_snap=media, now=1000.0)
    assert d0.should_emit is False
    assert d0.reason == "watch_along_disabled"

    # 2) 开启一起看 -> 首帧记录基线
    sampler.set_enabled(True)
    d1 = sampler.evaluate_frame(_gradient_left_to_right(), media_snap=media, now=1000.0)
    assert d1.should_emit is False
    assert d1.reason == "baseline_captured"

    # 3) 10 秒后（<25s 采样间隔）-> 拒绝
    d2 = sampler.evaluate_frame(_gradient_right_to_left(), media_snap=media, now=1010.0)
    assert d2.should_emit is False
    assert d2.reason == "sample_interval_cooldown"

    # 4) 30 秒后但黑屏 -> 过滤
    d3 = sampler.evaluate_frame(_black_frame(), media_snap=media, now=1030.0)
    assert d3.should_emit is False
    assert d3.reason == "dark_or_flat_frame"

    # 5) 60 秒后画面几乎静止 -> 过滤静态对话
    d4 = sampler.evaluate_frame(_gradient_left_to_right(), media_snap=media, now=1060.0)
    assert d4.should_emit is False
    assert d4.reason == "static_scene_filtered"

    # 6) 90 秒后场景大幅突变 -> 放行并注入防剧透上下文
    d5 = sampler.evaluate_frame(_gradient_right_to_left(), media_snap=media, now=1090.0)
    assert d5.should_emit is True
    assert d5.reason == "scene_shift_accepted"
    assert d5.hamming_dist >= 12
    assert SPOILER_GUARD_DIRECTIVE in d5.spoiler_safe_context

    # 7) 30 秒后再次剧烈切场景，但仍在 90s 硬吐槽冷却锁内 -> 拦截
    d6 = sampler.evaluate_frame(_checker_pattern(), media_snap=media, now=1120.0)
    assert d6.should_emit is False
    assert d6.reason == "comment_cooldown_locked"

    # 8) 95 秒后（距上次吐槽 >=90s）再次突变 -> 放行
    d7 = sampler.evaluate_frame(_gradient_left_to_right(), media_snap=media, now=1185.0)
    assert d7.should_emit is True
    assert d7.reason == "scene_shift_accepted"


def test_island_life_badge_priority_and_read_clear(isolated_app_dir):
    ledger = LifeLedger(isolated_app_dir)
    try:
        # 1) 翻书状态 -> 翻书·《...》
        ledger.advance_reading(DEFAULT_BOOK_ID, now=1000.0)
        b_read = build_island_life_badge(isolated_app_dir)
        assert b_read.text.startswith("翻书·《")
        assert b_read.has_glow is False

        # 2) 正在听歌 -> 🎧 晴天
        song = MediaSnapshot(
            app_id="cloudmusic.exe",
            platform="netease",
            title="晴天",
            artist="周杰伦",
            position_sec=30.0,
            duration_sec=269.0,
            status="playing",
            captured_at=1100.0,
        )
        b_song = build_island_life_badge(isolated_app_dir, media_snap=song)
        assert b_song.text == "🎧 晴天"

        # 3) 有未读梦境日记 -> ✦ 新梦境日记（带微光角标）
        entry = ledger.create_journal_entry(
            "dream", "清晨梦", "梦见一起看海", ["阅读:《逍遥游》", "天气:小雨"], now=1200.0
        )
        b_dream = build_island_life_badge(isolated_app_dir, media_snap=song)
        assert b_dream.text == "✦ 新梦境日记"
        assert b_dream.has_glow is True
        assert b_dream.unread_count == 1

        # 4) 开启一起看 -> 🎬 一起看中 最高优先
        b_watch = build_island_life_badge(isolated_app_dir, media_snap=song, watch_along_enabled=True)
        assert b_watch.text == "🎬 一起看中"
        assert b_watch.has_glow is True

        # 5) 标记日记已读 -> 微光角标消隐，回到听歌标签
        assert ledger.mark_read(entry.id) is True
        b_after = build_island_life_badge(isolated_app_dir, media_snap=song)
        assert b_after.text == "🎧 晴天"
        assert b_after.has_glow is False
    finally:
        ledger.close()
