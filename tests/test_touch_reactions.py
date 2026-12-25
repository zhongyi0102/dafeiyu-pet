# -*- coding: utf-8 -*-
"""test_touch_reactions.py — 桌宠触摸瞬响微反应调度器单测。"""
import os

from petcore.voice.touch_reactions import (
    CLEAN_TOUCH_CLIPS,
    TouchReactionPlayer,
    default_pool_dir,
)


class _FakePlayer:
    def __init__(self, playing=False):
        self._playing = playing
        self.played = []

    def is_playing(self):
        return self._playing

    def play_file(self, path, volume=80):
        self.played.append((path, volume))


class _FakeApp:
    def __init__(self, *, enabled=True, touch_sound=True, dnd=False, paused=False, playing=False, volume=80):
        self._enabled = enabled
        self._touch_sound = touch_sound
        self._dnd = dnd
        self._paused = paused
        self._volume = volume
        self._voice_player = _FakePlayer(playing=playing)

    def voice_cfg(self):
        return {
            "enabled": self._enabled,
            "touch_sound_enabled": self._touch_sound,
            "volume": self._volume,
        }

    def _in_dnd(self):
        return self._dnd

    def _notification_paused(self):
        return self._paused


def test_白名单素材全部存在且不含播客残句():
    pool = default_pool_dir()
    banned = {"laugh_youxie.wav", "ack_xiangdui.wav", "ack_mashang.wav", "surprise_ei.wav"}
    for kind, names in CLEAN_TOUCH_CLIPS.items():
        assert names, kind
        for n in names:
            assert n not in banned
            assert os.path.isfile(os.path.join(pool, n)), f"missing {n}"


def test_冷却与防连播门控(monkeypatch):
    monkeypatch.delenv("DFY_TEST_MODE", raising=False)
    t = [10.0]
    tr = TouchReactionPlayer(cooldown_sec=3.5, clock=lambda: t[0])
    app = _FakeApp(volume=80)

    first = tr.trigger(app, "head_pat")
    assert first and len(app._voice_player.played) == 1
    assert app._voice_player.played[0][1] == 68  # 80 * 0.85

    # 冷却期内不重复触发
    t[0] = 12.0
    assert tr.trigger(app, "head_pat") == ""
    assert len(app._voice_player.played) == 1

    # 过冷却后正常触发且不连续重复同一条
    t[0] = 14.0
    second = tr.trigger(app, "head_pat")
    assert second and second != first
    assert len(app._voice_player.played) == 2


def test_免打扰_会议静默_语音关闭_播音中均跳过(monkeypatch):
    monkeypatch.delenv("DFY_TEST_MODE", raising=False)
    tr = TouchReactionPlayer(cooldown_sec=0.0)
    assert tr.trigger(_FakeApp(enabled=False), "poke") == ""
    assert tr.trigger(_FakeApp(touch_sound=False), "poke") == ""
    assert tr.trigger(_FakeApp(dnd=True), "poke") == ""
    assert tr.trigger(_FakeApp(paused=True), "poke") == ""
    assert tr.trigger(_FakeApp(playing=True), "poke") == ""


def test_测试模式环境变量绝不触达声卡(monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    tr = TouchReactionPlayer(cooldown_sec=0.0)
    app = _FakeApp()
    assert tr.trigger(app, "feed") == ""
    assert app._voice_player.played == []
