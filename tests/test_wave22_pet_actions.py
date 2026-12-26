# -*- coding: utf-8 -*-
"""Wave 22：全皮肤解锁 90+ 帧动画、修复帧动画权重反写 Bug 与活泼待机冷却单测。"""
from __future__ import annotations

import random
import time
from types import SimpleNamespace

from petcore import consts as CA
from petcore.pet.action_scheduler import ActionScheduler
from petcore.pet.frame_turn import PetFrameTurnController


def test_non_default_outfit_can_load_frame_animations(monkeypatch):
    """非默认皮肤（如 chibi_winter）不再被 frame_list() 屏蔽，直接放开全部 90+ 帧动画。"""
    fake_frames = ["f1", "f2"]
    called = []

    def fake_get(action, spec, h):
        called.append((action, h))
        return fake_frames, ""

    monkeypatch.setattr("petcore.pet.frame_turn._FRAME_CACHE.get", fake_get)
    monkeypatch.setattr("petcore.pet.frame_turn.frame_anim_spec", lambda act: {"dir": act, "fps": 12})

    win = SimpleNamespace(
        app=SimpleNamespace(cfg={"frame_anim": {"enabled": True}}),
        cur_h=180,
        current_outfit_id=lambda: "chibi_winter",
    )
    ctrl = PetFrameTurnController(win)
    got = ctrl.frame_list("happy_jump")
    assert got == fake_frames
    assert called == [("happy_jump", 180)]


def test_framed_actions_are_prioritized_over_code_only_actions():
    """修复反向权重 Bug：有帧动画的动作应显著高于纯代码变形动作，不再被打 4 折。"""
    class _Host(ActionScheduler):
        def __init__(self):
            self.app = SimpleNamespace(cfg={}, pets=[], state=None, _island=None)
            self.pet_id = "main"
            self.mode = "still"
            self.chain_action = "idle_breath"
            self.t = 1000
            self.last_interact = time.time()
            self._idle_stage = "normal"
            self._action_last = {}
            self._tier_last = {}
            self._action_history = []
            self._perch_active = True
            self._pet_runtime = {
                "ACTION_CATEGORY_WEIGHTS": {"idle": 10.0},
                "ANIMATION_TIERS_DEFAULT": {"small": 1.0, "medium": 0.0, "large": 0.0},
                "VALID_TIERS": ("small", "medium", "large"),
                "TIER_COOLDOWN": {"small": 0.0, "medium": 12.0, "large": 45.0},
                "TIER_GLOBAL_GAP": {"small": 0.0, "medium": 6.0, "large": 20.0},
                "FRAME_CODE_WEIGHT": 0.40,
                "TICK": 50,
                "ACTIONS": {
                    "framed_act": {"category": "idle", "tier": "small", "weight": 1.0},
                    "code_only_act": {"category": "idle", "tier": "small", "weight": 1.0},
                },
                "COMBOS": {},
                "action_has_frames": lambda name: name == "framed_act",
                "time_matches": lambda _tod: True,
                "time": time,
                "random": random.Random(42),
            }

        def perch_enabled(self):
            return True

        def pos_locked(self):
            return False

    host = _Host()
    picks = [host._pick_next_action() for _ in range(200)]
    framed_cnt = picks.count("framed_act")
    code_cnt = picks.count("code_only_act")
    # 2.2 vs 0.40 权重比约 5.5:1，有帧动画应占绝对优势
    assert framed_cnt > code_cnt * 3


def test_proc_action_does_not_interrupt_active_frame_anim_on_custom_outfit():
    """非默认皮肤帧动画播放中，环境程序化动作不得掐断正在播放的帧动画。"""
    from petcore.pet.interactions import PetInteractionMixin

    class _Host(PetInteractionMixin):
        def __init__(self):
            self._proc_action = None
            self._proc_ambient_cd = 0.0
            self._idle_stage = "normal"
            self.dragging = False
            self.body = None
            self.remind_text = ""
            self.chain_action = "idle_breath"
            self.anim_active = True
            self.proc_calls = []

        def current_outfit_id(self):
            return "chibi_winter"

        def _frame_anim_active(self):
            return self.anim_active

        def _is_music_playing(self):
            return False

        def play_proc_action(self, *args, **kwargs):
            self.proc_calls.append((args, kwargs))
            return True

    host = _Host()
    host._step_proc_action(0.1)
    assert host.proc_calls == []
    assert host._proc_ambient_cd == 0.0

    # 帧动画结束后才允许环境程序化动作注入
    host.anim_active = False
    host._step_proc_action(0.1)
    assert len(host.proc_calls) == 1


def test_lively_tier_defaults_and_gaps():
    """验证待机分级与冷却已调优为生动活泼档。"""
    assert CA.TIER_GLOBAL_GAP["medium"] <= 8.0
    assert CA.TIER_GLOBAL_GAP["large"] <= 25.0
    assert CA.ANIMATION_TIERS_DEFAULT["medium"] >= 0.30
    assert CA.ANIMATION_TIERS_DEFAULT["large"] >= 0.15
