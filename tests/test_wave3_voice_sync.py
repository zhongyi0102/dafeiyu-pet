# -*- coding: utf-8 -*-
"""test_wave3_voice_sync.py — Wave 3 主音色档案/电平包络/声画微同步隔离单测。"""
import math
import struct
from types import SimpleNamespace

import pytest

from petcore.voice.voice_profile import (
    SpeechEnvelopeTracker,
    build_fallback_notice,
    compute_speech_motion,
    resolve_voice_profile,
)


def test_resolve_voice_profile_normal_and_fallback():
    cfg = {"engine": "fish", "enabled": True, "volume": 75}
    normal = resolve_voice_profile(cfg)
    assert normal.is_fallback is False
    assert normal.engine == "fish"
    assert normal.engine_label == "Fish Audio"
    assert normal.voice_label == "Fish Audio"
    assert normal.fallback_notice == ""
    assert normal.volume == 75 and normal.enabled is True

    fb = resolve_voice_profile(
        cfg, fallback_engine="yin1", fallback_ts=1000.0, now_ts=1100.0, fallback_ttl_sec=600.0,
    )
    assert fb.is_fallback is True
    assert fb.fallback_engine == "yin1"
    assert fb.fallback_label == "本地李诗雅"
    assert fb.voice_label == "本地李诗雅（降级）"
    assert "Fish Audio" in fb.fallback_notice
    assert "本地李诗雅" in fb.fallback_notice

    expired = resolve_voice_profile(
        cfg, fallback_engine="yin1", fallback_ts=1000.0, now_ts=2000.0, fallback_ttl_sec=600.0,
    )
    assert expired.is_fallback is False
    assert expired.voice_label == "Fish Audio"
    assert expired.fallback_notice == ""


def test_build_fallback_notice_variants():
    assert "已自动切到本地李诗雅" in build_fallback_notice("fish", "yin1")
    assert build_fallback_notice("fish", "fish") == ""
    assert build_fallback_notice("fish", "") == ""
    text_notice = build_fallback_notice("fish", "", "network timeout " * 10)
    assert text_notice.startswith("语音合成暂不可用，已转为文字显示（")
    assert len(text_notice) < 80
    assert "\n" not in text_notice


def test_speech_envelope_rise_fall_and_pcm():
    tr = SpeechEnvelopeTracker(clock=lambda: 0.0)
    up = tr.set_level(1.0, now_ts=1.0)
    assert math.isclose(up, 0.55, rel_tol=1e-6)
    down = tr.set_level(0.0, now_ts=1.1)
    assert down < up and down > 0.0
    assert math.isclose(down, up * (1.0 - 0.22), rel_tol=1e-6)
    rise_delta = tr.set_level(1.0, now_ts=1.2) - down
    assert rise_delta > (up - down)

    pcm = struct.pack("<%dh" % 320, *([12000, -12000] * 160))
    tr2 = SpeechEnvelopeTracker(clock=lambda: 0.0)
    lvl = tr2.feed_pcm16(pcm, now_ts=0.0)
    assert lvl > 0.0
    assert tr2.feed_pcm16(b"", now_ts=0.1) >= 0.0

    tr.reset()
    assert tr.current_level(now_ts=2.0) == 0.0


def test_speech_envelope_stale_decay_never_stuck():
    tr = SpeechEnvelopeTracker(clock=lambda: 0.0, stale_sec=0.35, stale_zero_sec=0.8)
    tr.set_level(1.0, now_ts=0.0)
    assert tr.current_level(now_ts=0.2) > 0.5
    mid = tr.current_level(now_ts=0.45)
    assert 0.0 < mid < 0.55
    assert tr.current_level(now_ts=0.9) == 0.0


def test_voice_profile_chat_voice_autoplay_key():
    on = resolve_voice_profile({"enabled": True, "engine": "yin1", "chat_voice_autoplay": True})
    assert on.autoplay is True
    off = resolve_voice_profile({"enabled": True, "engine": "yin1", "chat_voice_autoplay": False})
    assert off.autoplay is False


def test_speech_envelope_stale_zero_resets_before_rise():
    tr = SpeechEnvelopeTracker(clock=lambda: 0.0, stale_sec=0.35, stale_zero_sec=0.8)
    tr.set_level(0.9, now_ts=1.0)
    lvl = tr.set_level(0.1, now_ts=3.0)
    assert lvl <= 0.1


def test_compute_speech_motion_bounds_and_zero_cases():
    assert compute_speech_motion(0.0, 1.0) == (0.0, 0.0, 0.0, 0.0)
    assert compute_speech_motion(0.02, 1.0) == (0.0, 0.0, 0.0, 0.0)
    assert compute_speech_motion(0.8, 1.0, enabled=False) == (0.0, 0.0, 0.0, 0.0)
    assert compute_speech_motion(float("nan"), 1.0) == (0.0, 0.0, 0.0, 0.0)
    assert compute_speech_motion("bad", 1.0) == (0.0, 0.0, 0.0, 0.0)

    nonzero = False
    for i in range(40):
        t = i * 0.13
        rot, sx, sy, dy = compute_speech_motion(0.9, t)
        assert abs(rot) <= 2.5
        assert abs(sy) <= 0.04
        assert -2.0 <= dy <= 0.0
        assert abs(sx) <= 0.04
        if any(abs(v) > 1e-6 for v in (rot, sx, sy, dy)):
            nonzero = True
    assert nonzero


def test_live_player_observers_independent(monkeypatch):
    from petcore.voice.live_playback import LiveAudioPlayer

    monkeypatch.setenv("DFY_TEST_MODE", "1")
    player = LiveAudioPlayer(volume_getter=lambda: 80)
    pcm_calls = []
    level_calls = []
    player.set_pcm_observer(lambda pcm, sr: pcm_calls.append((pcm, sr)))
    player.set_level_observer(lambda lvl: level_calls.append(lvl))

    player._notify_pcm_observer(b"\x01\x00" * 8, 16000)
    player._notify_level_observer(0.42)
    assert len(pcm_calls) == 1 and pcm_calls[0][1] == 16000
    assert level_calls == [0.42]

    player.set_level_observer(lambda lvl: level_calls.append(lvl * 2))
    player._notify_pcm_observer(b"\x02\x00" * 8, 24000)
    assert len(pcm_calls) == 2
    player._notify_level_observer(0.5)
    assert level_calls[-1] == 1.0

    player.set_pcm_observer(None)
    player._notify_level_observer(0.25)
    assert level_calls[-1] == 0.5
    assert len(pcm_calls) == 2


def _make_coordinator(monkeypatch, voice_cfg=None):
    from petcore.voice.coordinator import VoiceCoordinator

    monkeypatch.setenv("DFY_TEST_MODE", "1")
    vcfg = dict(voice_cfg or {"engine": "fish", "enabled": True, "volume": 80})
    voice_mod = SimpleNamespace(
        normalize_voice_cfg=lambda c: dict(c or vcfg),
        DEFAULT_VOICE_CFG={"engine": "edge"},
    )
    app = SimpleNamespace(cfg={"voice": vcfg}, _voice_player=None)
    return VoiceCoordinator(app, lambda: voice_mod, ".")


def test_coordinator_profile_notice_level_and_stop(monkeypatch):
    vc = _make_coordinator(monkeypatch)
    prof = vc.voice_profile()
    assert prof["engine"] == "fish"
    assert prof["is_fallback"] is False
    assert vc.fallback_notice() == ""

    vc.last_fallback_engine = "yin1"
    vc.last_fallback_ts = 0.0
    fb_prof = vc.voice_profile()
    assert fb_prof["is_fallback"] is True
    assert "本地李诗雅" in fb_prof["fallback_notice"]
    assert "本地李诗雅" in vc.fallback_notice()

    lvl = vc.push_speech_level(0.8)
    assert lvl > 0.0
    assert vc.speech_level() > 0.0
    vc._live_stop()
    assert vc.speech_level() == 0.0


def _fake_pet_window(level, *, dragging=False, chain_action=None):
    app = SimpleNamespace(
        _voice_coordinator=SimpleNamespace(speech_level=lambda: level),
        chat_window=None,
    )
    ft = SimpleNamespace(
        action_strength=lambda: 0.0,
        turn_scale=lambda: (1.0, 1.0, 0.0),
        turn_shade=lambda: 0.0,
    )
    w = SimpleNamespace(
        app=app,
        _frame_turn=ft,
        t=50,
        width=lambda: 160,
        target=None,
        dragging=dragging,
        jump_t=0.0,
        action=None,
        action_t=0.0,
        chain_action=chain_action,
        chain_elapsed=0.0,
        chain_dur=1.0,
        squash_t=0.0,
        wobble=SimpleNamespace(value=0.0),
        _anim_enabled=lambda: True,
        _speech_level=None,
    )
    if chain_action is not None:
        w.action = chain_action
        w.action_t = 0.5
    return w


def test_renderer_character_transform_speech_motion(monkeypatch):
    from petcore.pet.renderer import PetRenderer

    monkeypatch.setenv("DFY_TEST_MODE", "1")
    calm = PetRenderer(_fake_pet_window(0.0)).character_transform_ctx()
    talk = PetRenderer(_fake_pet_window(0.7)).character_transform_ctx()
    assert calm["speech_level"] == 0.0
    assert talk["speech_level"] == 0.7
    assert abs(talk["act_rot"]) > 1e-6
    assert any(
        abs(talk[k] - calm[k]) > 1e-6
        for k in ("act_rot", "sx", "sy", "act_dy")
    )

    drag_zero = PetRenderer(_fake_pet_window(0.0, dragging=True)).character_transform_ctx()
    drag_talk = PetRenderer(_fake_pet_window(0.7, dragging=True)).character_transform_ctx()
    assert drag_talk["speech_level"] == 0.0
    for k in ("act_rot", "act_dx", "act_dy", "sx", "sy"):
        assert drag_talk[k] == drag_zero[k]

    sleep_zero = PetRenderer(
        _fake_pet_window(0.0, chain_action="idle_sleep")
    ).character_transform_ctx()
    sleep_talk = PetRenderer(
        _fake_pet_window(0.7, chain_action="idle_sleep")
    ).character_transform_ctx()
    assert sleep_talk["speech_level"] == 0.0
    for k in ("act_rot", "act_dx", "act_dy", "sx", "sy"):
        assert sleep_talk[k] == sleep_zero[k]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
