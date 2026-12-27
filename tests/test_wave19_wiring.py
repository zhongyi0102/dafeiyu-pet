"""Wave 19 wiring tests: fast first-sentence splitter + companion callback."""

from __future__ import annotations

import json
from pathlib import Path

from petcore.proactive.companion_tick import (
    maybe_trigger_companion_callback,
    run_companion_tick,
)
from petcore.voice.fast_splitter import FastFirstSentenceSplitter
from petcore.voice.live_dialogue import StreamingSentenceSplitter
from petcore.voice.live_voice_bridge import LiveVoiceBridge, LiveVoiceSession


def test_live_voice_bridge_fast_first_sentence_default() -> None:
    from petcore.voice.speech_chunker import IncrementalSpeechChunker

    session = LiveVoiceBridge(play_fn=lambda _item: None)
    assert isinstance(session, LiveVoiceSession)
    assert isinstance(session._splitter, IncrementalSpeechChunker)
    assert session.fast_first_sentence is True
    legacy = LiveVoiceBridge(play_fn=lambda _item: None, fast_first_chunk=False)
    assert isinstance(legacy._splitter, FastFirstSentenceSplitter)

    turn = session.begin_turn(False)
    first = session.on_stream_chunk(turn, "今天真的特别好开心，")
    assert first == ["今天真的特别好开心，"]
    assert session._first_sentence is True
    assert session.on_stream_chunk(turn, "我们晚点再聊") == []
    assert session.finish_turn(turn) == ["我们晚点再聊"]

    # begin_turn 必须 reset 分句器，新一轮仍能首句抢跑
    turn2 = session.begin_turn(False)
    assert session.on_stream_chunk(turn2, "今天天气真是太好啦，") == ["今天天气真是太好啦，"]
    session.close()
    legacy.close()


def test_live_voice_bridge_legacy_splitter_when_disabled() -> None:
    session = LiveVoiceSession(
        play_fn=lambda _item: None, fast_first_sentence=False)
    assert isinstance(session._splitter, StreamingSentenceSplitter)
    turn = session.begin_turn(False)
    assert session.on_stream_chunk(turn, "今天好开心，") == []
    assert session.finish_turn(turn) == ["今天好开心，"]
    session.close()


class _FakePet:
    def __init__(self, app_dir: str) -> None:
        self.app_dir = app_dir
        self._voice_call_active = False
        self.card_calls = 0

    def show_incoming_callback_card(self) -> None:
        self.card_calls += 1


def _state_file(tmp_path: Path) -> Path:
    return tmp_path / "data" / "state" / "callback_state.json"


def test_callback_blocked_in_test_mode(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    pet = _FakePet(str(tmp_path))
    assert maybe_trigger_companion_callback(pet) is False
    assert pet.card_calls == 0
    assert not _state_file(tmp_path).exists()


def test_callback_trigger_and_cooldown(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    pet = _FakePet(str(tmp_path))
    base_ts = 1_760_000_000.0

    assert maybe_trigger_companion_callback(
        pet, now=base_ts, force_allow_test=True) is True
    assert pet.card_calls == 1
    state = json.loads(_state_file(tmp_path).read_text(encoding="utf-8"))
    assert state["daily_count"] == 1
    assert state["last_reason"] == "companion_callback"
    assert state["last_attempt_ts"] == base_ts

    # 冷却/最小间隔内不得再次回拨
    assert maybe_trigger_companion_callback(
        pet, now=base_ts + 60, force_allow_test=True) is False
    assert pet.card_calls == 1

    # 通话中直接拦截
    pet._voice_call_active = True
    assert maybe_trigger_companion_callback(
        pet, now=base_ts + 4 * 3600, force_allow_test=True) is False
    pet._voice_call_active = False


def test_callback_dnd_and_tick_isolation(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    pet = _FakePet(str(tmp_path))
    pet._in_dnd = lambda: True
    base_ts = 1_760_000_000.0
    assert maybe_trigger_companion_callback(
        pet, now=base_ts, force_allow_test=True) is False
    pet._in_dnd = lambda: False

    # 原 tick 入口在回调异常/关闭时仍安全返回
    assert run_companion_tick(
        pet, {"companion_bridge_enabled": False}) is False
    assert pet.card_calls == 0
