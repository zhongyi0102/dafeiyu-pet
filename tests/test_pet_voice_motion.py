# -*- coding: utf-8 -*-
"""tests/test_pet_voice_motion.py — PetVoiceMotionSync 单元测试。"""
from __future__ import annotations

import pytest

from petcore.pet.voice_motion import (
    DEFAULT_BOUNCE_COOLDOWN_S,
    DEFAULT_BOUNCE_JUMP,
    DEFAULT_BOUNCE_THRESHOLD,
    PetVoiceMotionSync,
    attach_pet_motion_sync,
)


class _FakeSignal:
    """最小同步信号桩，无需 Qt 事件循环即可测试 connect/disconnect/emit。"""

    def __init__(self):
        self._slots = []

    def connect(self, fn):
        if fn not in self._slots:
            self._slots.append(fn)

    def disconnect(self, fn):
        if fn not in self._slots:
            raise RuntimeError("not connected")
        self._slots.remove(fn)

    def emit(self, *args):
        for fn in list(self._slots):
            fn(*args)


class _DummyPet:
    def __init__(self):
        self.dragging = False
        self._dragging_physics = False
        self.jump_t = 0.0
        self._voice_level = 0.0
        self._voice_motion_state = "idle"
        self.interact_count = 0
        self.update_count = 0

    def mark_interact(self):
        self.interact_count += 1

    def update(self):
        self.update_count += 1


class _DummyApp:
    def __init__(self, pet=None):
        self.main_pet = pet
        self.work_states = []

    def set_work_state(self, state):
        self.work_states.append(state)


class _DummyCallEngine:
    def __init__(self):
        self.state_changed = _FakeSignal()
        self.level_changed = _FakeSignal()


class _FakeClock:
    def __init__(self, start=10.0):
        self.t = float(start)

    def __call__(self):
        return self.t

    def advance(self, dt):
        self.t += float(dt)


@pytest.fixture(autouse=True)
def _clear_test_mode_env(monkeypatch):
    monkeypatch.delenv("DFY_TEST_MODE", raising=False)


def test_state_transitions_hearing_thinking_speaking_idle():
    pet = _DummyPet()
    app = _DummyApp(pet)
    sync = PetVoiceMotionSync(app)

    # 1. hearing: marks interact, attentive state, no work_state change
    assert sync.on_state_changed("hearing", "听到你在说…") is True
    assert pet.interact_count == 1
    assert pet._voice_motion_state == "hearing"
    assert app.work_states == []

    # 2. thinking -> app.set_work_state("thinking")
    assert sync.on_state_changed("thinking", "思考中…") is True
    assert pet._voice_motion_state == "thinking"
    assert app.work_states == ["thinking"]
    assert sync.owned_work_state is True

    # 3. speaking -> app.set_work_state("working")
    assert sync.on_state_changed("speaking", "正在说") is True
    assert pet._voice_motion_state == "speaking"
    assert app.work_states == ["thinking", "working"]
    assert sync.owned_work_state is True

    # 4. speaking level updates pet._voice_level
    assert sync.on_level_changed(0.30) is True
    assert pet._voice_level == pytest.approx(0.30)

    # 5. idle -> restores set_work_state("idle") and resets _voice_level
    assert sync.on_state_changed("idle", "") is True
    assert app.work_states == ["thinking", "working", "idle"]
    assert sync.owned_work_state is False
    assert pet._voice_level == 0.0
    assert pet._voice_motion_state == "idle"


def test_idle_or_listening_does_not_override_unowned_work_state():
    pet = _DummyPet()
    app = _DummyApp(pet)
    sync = PetVoiceMotionSync(app)

    assert sync.on_state_changed("listening", "聆听中") is True
    assert sync.on_state_changed("idle", "") is True
    assert sync.on_state_changed("muted", "已静音") is True
    assert app.work_states == []
    assert pet._voice_level == 0.0


def test_speaking_bounce_threshold_and_rate_limiting():
    pet = _DummyPet()
    app = _DummyApp(pet)
    clock = _FakeClock(start=0.0)
    sync = PetVoiceMotionSync(app, clock=clock)

    sync.on_state_changed("speaking", "")
    updates_before = pet.update_count

    # Below threshold: updates level & repaints, no bounce
    assert sync.on_level_changed(DEFAULT_BOUNCE_THRESHOLD - 0.05) is True
    assert pet.jump_t == 0.0
    assert pet.update_count == updates_before + 1

    # Spike >= 0.45: triggers micro-bounce (>= 0.18)
    assert sync.on_level_changed(0.60) is True
    assert pet.jump_t == pytest.approx(DEFAULT_BOUNCE_JUMP)
    assert pet._voice_level == pytest.approx(0.60)

    # Simulate jump decay; another spike within 0.6s is rate-limited
    pet.jump_t = 0.0
    clock.advance(DEFAULT_BOUNCE_COOLDOWN_S - 0.1)
    assert sync.on_level_changed(0.85) is True
    assert pet.jump_t == 0.0
    assert pet._voice_level == pytest.approx(0.85)

    # After cooldown >= 0.6s, spike triggers bounce again
    clock.advance(0.15)
    assert sync.on_level_changed(0.75) is True
    assert pet.jump_t == pytest.approx(DEFAULT_BOUNCE_JUMP)

    # Preserves larger existing jump_t (never shrinks it)
    pet.jump_t = 0.55
    clock.advance(1.0)
    assert sync.on_level_changed(0.90) is True
    assert pet.jump_t == pytest.approx(0.55)


def test_level_ignored_when_not_speaking():
    pet = _DummyPet()
    app = _DummyApp(pet)
    sync = PetVoiceMotionSync(app)

    sync.on_state_changed("listening", "")
    assert sync.on_level_changed(0.95) is False
    assert pet.jump_t == 0.0
    assert pet._voice_level == 0.0


def test_drag_safety_guard_blocks_all_motion():
    pet = _DummyPet()
    pet.dragging = True
    app = _DummyApp(pet)
    sync = PetVoiceMotionSync(app)

    assert sync.on_state_changed("hearing", "") is False
    assert sync.on_state_changed("speaking", "") is False
    assert sync.on_level_changed(0.95) is False
    assert pet.interact_count == 0
    assert pet.jump_t == 0.0
    assert pet._voice_level == 0.0
    assert app.work_states == []

    # Release drag -> motion resumes normally
    pet.dragging = False
    assert sync.on_state_changed("speaking", "") is True
    assert sync.on_level_changed(0.70) is True
    assert pet.jump_t == pytest.approx(DEFAULT_BOUNCE_JUMP)
    assert app.work_states == ["working"]


def test_dfy_test_mode_guard_and_explicit_override(monkeypatch):
    pet = _DummyPet()
    app = _DummyApp(pet)
    monkeypatch.setenv("DFY_TEST_MODE", "1")

    guarded = PetVoiceMotionSync(app)
    assert guarded.on_state_changed("speaking", "") is False
    assert guarded.on_level_changed(0.80) is False
    assert app.work_states == []
    assert pet.jump_t == 0.0

    explicit = PetVoiceMotionSync(app, allow_in_test_mode=True)
    assert explicit.on_state_changed("speaking", "") is True
    assert explicit.on_level_changed(0.80) is True
    assert app.work_states == ["working"]
    assert pet.jump_t == pytest.approx(DEFAULT_BOUNCE_JUMP)


def test_attach_pet_motion_sync_graceful_noop_and_signal_wiring():
    engine = _DummyCallEngine()

    # Missing app or main_pet -> graceful no-op
    assert attach_pet_motion_sync(None, engine) is None
    assert attach_pet_motion_sync(_DummyApp(pet=None), engine) is None
    assert attach_pet_motion_sync(_DummyApp(pet=_DummyPet()), None) is None

    # Valid wiring
    pet = _DummyPet()
    app = _DummyApp(pet)
    clock = _FakeClock(start=1.0)
    sync = attach_pet_motion_sync(app, engine, clock=clock)
    assert isinstance(sync, PetVoiceMotionSync)

    engine.state_changed.emit("speaking", "大肥鱼正在说")
    engine.level_changed.emit(0.72)
    assert app.work_states == ["working"]
    assert pet.jump_t == pytest.approx(DEFAULT_BOUNCE_JUMP)
    assert pet._voice_level == pytest.approx(0.72)

    engine.state_changed.emit("listening", "聆听中")
    assert app.work_states == ["working", "idle"]
    assert pet._voice_level == 0.0

    # Detach cleanly disconnects signals
    sync.detach()
    engine.state_changed.emit("thinking", "")
    assert app.work_states == ["working", "idle"]
