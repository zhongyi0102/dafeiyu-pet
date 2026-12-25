# -*- coding: utf-8 -*-
"""Wave 8 阶段 2：窗边全动作解放 + 场景感知静陪联动隔离单测（纯 Python 零 Qt）。"""

from __future__ import annotations

import json
import os
import random
import time
from pathlib import Path
from typing import Any

import pytest

from petcore.pet.action_scheduler import ActionScheduler
from petcore.pet.companion_motion import (
    clear_daily_living_bias_cache,
    trigger_companion_motion,
)
from petcore.pet.perch_still import still_perch_scene_bias


def _load_real_actions() -> dict[str, Any]:
    root = Path(__file__).resolve().parent.parent
    data = json.loads((root / "assets" / "data" / "actions.json").read_text(encoding="utf-8"))
    return dict(data["ACTIONS"])


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    app_dir = str(tmp_path / "app")
    os.makedirs(app_dir, exist_ok=True)
    monkeypatch.setenv("DFY_APP_DIR", app_dir)
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    assert os.environ["DFY_APP_DIR"] == app_dir
    assert os.environ["DFY_TEST_MODE"] == "1"
    clear_daily_living_bias_cache()
    return Path(app_dir)


class _DummyApp:
    def __init__(self, app_dir: str) -> None:
        self.app_dir = app_dir
        self.cfg: dict[str, Any] = {}
        self.pets: list[Any] = []
        self.state = None
        self._island = None
        self._island_music_state: dict[str, Any] | None = None

    def screen_avoid_enabled(self) -> bool:
        return False


class _StillPerchPet:
    def __init__(
        self,
        *,
        mode: str = "still",
        perch_on: bool = True,
        perch_active: bool = True,
        actions: dict[str, Any] | None = None,
        ghost: bool = False,
        app_dir: str = "",
    ) -> None:
        self.app = _DummyApp(app_dir)
        self.mode = mode
        self._perch_on = perch_on
        self._perch_active = perch_active
        self.dragging = False
        self._anim_flag = True
        self._still_perch_ghost = ghost
        self._opacity = 0.60 if ghost else 1.0
        self.opacity_calls: list[float] = []
        self._pet_runtime = {"ACTIONS": actions if actions is not None else _load_real_actions()}
        self.played: list[tuple[str, float]] = []
        self.particles: list[tuple[str, int]] = []

    def perch_enabled(self) -> bool:
        return bool(self._perch_on)

    def _anim_enabled(self) -> bool:
        return self._anim_flag

    def windowOpacity(self) -> float:
        return self._opacity

    def setWindowOpacity(self, val: float) -> None:
        self._opacity = float(val)
        self.opacity_calls.append(float(val))

    def _play_temp(self, name: str, total: float = 1.0, squash: bool = False) -> None:
        self.played.append((name, float(total)))

    def emit_emotion_particles(self, kind: str, count: int = 4) -> None:
        self.particles.append((kind, int(count)))


class _SchedulerHost(ActionScheduler):
    def __init__(
        self,
        app_dir: str,
        actions: dict[str, Any],
        *,
        mode: str = "still",
        perch_on: bool = True,
        perch_active: bool = True,
        fg_title: str = "",
        hour: int = 14,
    ) -> None:
        self.app = _DummyApp(app_dir)
        self.pet_id = "main"
        self.mode = mode
        self._perch_on = perch_on
        self._perch_active = perch_active
        self.chain_action = "idle_breath"
        self.action = ""
        self.action_t = 0.0
        self._frame_action = ""
        self._combo = None
        self._combo_step = 0
        self._paused_for_hidden = False
        self._idle_stage = "normal"
        self.last_interact = time.time()
        self.t = 100
        self._action_last: dict[str, float] = {}
        self._tier_last: dict[str, float] = {}
        self._action_history: list[tuple[float, str]] = []
        self._test_fg_title = fg_title

        class _FakeTime:
            @staticmethod
            def time() -> float:
                return 1000.0

            @staticmethod
            def localtime() -> Any:
                return time.struct_time((2026, 6, 15, hour, 0, 0, 0, 166, -1))

        cats = {str(spec.get("category") or "idle"): 1.0 for spec in actions.values()}
        cats.setdefault("idle", 1.0)
        cats.setdefault("move", 1.0)
        cats.setdefault("turn", 1.0)
        cats.setdefault("custom", 1.0)

        self._pet_runtime = {
            "ACTIONS": actions,
            "ACTION_CATEGORY_WEIGHTS": cats,
            "ANIMATION_TIERS_DEFAULT": {"small": 0.4, "medium": 0.35, "large": 0.25},
            "VALID_TIERS": ("small", "medium", "large"),
            "TIER_COOLDOWN": {"small": 0.0, "medium": 0.0, "large": 0.0},
            "TIER_GLOBAL_GAP": {"small": 0.0, "medium": 0.0, "large": 0.0},
            "TICK": 50,
            "FRAME_CODE_WEIGHT": 1.0,
            "IDLE_SLEEP_ACTIONS": set(),
            "IDLE_SIT_ACTIONS": set(),
            "IDLE_TIRED_ACTIONS": set(),
            "IDLE_BORED_BOOST": 1.0,
            "COMBOS": {},
            "time_matches": lambda _tod: False,
            "action_has_frames": lambda _name: False,
            "time": _FakeTime,
            "random": random.Random(42),
            "log": lambda _msg: None,
        }

    def perch_enabled(self) -> bool:
        return bool(self._perch_on)

    def pos_locked(self) -> bool:
        return False

    def isVisible(self) -> bool:
        return True


def test_companion_motion_still_perch_unlocks_expressive_actions_and_restores_opacity(
    tmp_path: Path,
) -> None:
    # 1. 协同静陪态（still + perch）：放行 milestone_greeting（hop/idle_dance/idle_play/idle_360）与粒子
    pet = _StillPerchPet(mode="still", perch_on=True, perch_active=True, ghost=True, app_dir=str(tmp_path))
    res = trigger_companion_motion(pet, "milestone_greeting")
    assert res["played"] is True
    assert res["action"] == "hop"
    assert res["particle"] == "star"
    assert pet.played and pet.played[0][0] == "hop"
    assert pet.particles and pet.particles[0][0] == "star"
    # 半透明防挡态在主动陪伴动作前自然恢复 1.0
    assert pet._still_perch_ghost is False
    assert pet.windowOpacity() == pytest.approx(1.0)
    assert pet.opacity_calls and pet.opacity_calls[-1] == pytest.approx(1.0)

    # 2. 仅剩 idle_dance 候选时同样放行（不再被 perch_active 拦截）
    pet_dance = _StillPerchPet(
        mode="still",
        perch_on=True,
        perch_active=True,
        actions={"idle_dance": {"moves": False}},
        app_dir=str(tmp_path),
    )
    res_dance = trigger_companion_motion(pet_dance, "watch_along", media_kind="music")
    assert res_dance["played"] is True
    assert res_dance["action"] == "idle_dance"
    assert res_dance["particle"] == "note"

    # 3. 非 still 趴窗态（wander + perch_active）仍维持原保守拦截，确保无回归
    pet_wander_perch = _StillPerchPet(mode="wander", perch_on=True, perch_active=True, app_dir=str(tmp_path))
    res_blocked = trigger_companion_motion(pet_wander_perch, "milestone_greeting")
    assert res_blocked["played"] is False
    assert res_blocked["reason"] == "perch_active"
    assert not pet_wander_perch.played


def test_action_scheduler_still_perch_allows_all_non_moving_rich_actions(tmp_path: Path) -> None:
    actions = {
        "idle_breath": {"category": "idle", "weight": 1, "moves": False, "tier": "small"},
        "walk": {"category": "move", "weight": 50, "moves": True, "tier": "small"},
        "hop": {"category": "move", "weight": 50, "moves": True, "tier": "small"},
        "turn_big": {"category": "turn", "weight": 50, "moves": False, "tier": "small"},
        "blush_shy": {"category": "custom", "weight": 5, "moves": False, "tier": "small"},
        "listen_headphones": {"category": "custom", "weight": 5, "moves": False, "tier": "medium"},
        "idle_dance": {"category": "idle", "weight": 5, "moves": False, "tier": "medium"},
        "idle_play": {"category": "idle", "weight": 5, "moves": False, "tier": "large"},
        "idle_sleep": {"category": "idle", "weight": 5, "moves": False, "tier": "large"},
        "work_think": {"category": "custom", "weight": 5, "moves": False, "tier": "small"},
    }
    host = _SchedulerHost(str(tmp_path), actions, mode="still", perch_on=True, perch_active=True)

    picked: set[str] = set()
    for _ in range(120):
        act = host._pick_next_action()
        picked.add(act)
        host.chain_action = act

    # 屏蔽纯走动位移与大转向
    assert "walk" not in picked
    assert "hop" not in picked
    assert "turn_big" not in picked
    # 全套非位移丰富动作全部允许出场
    for expected in ("blush_shy", "listen_headphones", "idle_dance", "idle_play", "idle_sleep", "work_think"):
        assert expected in picked


def test_still_perch_scene_bias_scenes_and_non_active_neutral(tmp_path: Path) -> None:
    pet = _StillPerchPet(mode="still", perch_on=True, perch_active=True, app_dir=str(tmp_path))

    # 1. 写代码/终端场景 → 1.35
    for act in ("work_think", "idle_code", "idle_record", "idle_look"):
        val = still_perch_scene_bias(pet, act, fg_title_lower="main.py - visual studio code", hour=14)
        assert val == pytest.approx(1.35)
    assert still_perch_scene_bias(pet, "blush_shy", fg_title_lower="cursor - app.py", hour=14) == pytest.approx(1.0)

    # 2. 听歌场景（参数 music_playing=True 与灵动岛 _island_music_state） → 1.45
    for act in ("listen_headphones", "idle_music", "idle_hum", "idle_dance"):
        assert still_perch_scene_bias(pet, act, music_playing=True, hour=14) == pytest.approx(1.45)

    pet.app._island_music_state = {"title": "夜曲", "artist": "周杰伦", "playing": True}
    assert still_perch_scene_bias(pet, "listen_headphones", hour=14) == pytest.approx(1.45)
    assert still_perch_scene_bias(pet, "idle_dance", hour=14) == pytest.approx(1.45)
    pet.app._island_music_state = {"title": "", "artist": "", "playing": False}

    # 3. 视频/追番场景 → 1.30
    for act in ("idle_look", "idle_snack", "play_handheld"):
        assert still_perch_scene_bias(pet, act, fg_title_lower="哔哩哔哩 - 追番", hour=20) == pytest.approx(1.30)

    # 4. 深夜场景（23:00–05:00） → 1.40
    for act in ("idle_yawn", "idle_rubeye", "idle_sleep", "idle_lie"):
        assert still_perch_scene_bias(pet, act, hour=23) == pytest.approx(1.40)
        assert still_perch_scene_bias(pet, act, hour=2) == pytest.approx(1.40)
        assert still_perch_scene_bias(pet, act, hour=14) == pytest.approx(1.0)

    # 5. 多场景叠加也严格限制在 [1.0, 1.5]
    combined = still_perch_scene_bias(
        pet,
        "idle_look",
        fg_title_lower="vscode bilibili",
        music_playing=True,
        hour=23,
    )
    assert 1.0 <= combined <= 1.5

    # 6. 非协同静陪态严格返回 1.0（零影响普通模式）
    for inactive in (
        _StillPerchPet(mode="wander", perch_on=True, app_dir=str(tmp_path)),
        _StillPerchPet(mode="still", perch_on=False, app_dir=str(tmp_path)),
        None,
    ):
        assert still_perch_scene_bias(
            inactive,
            "listen_headphones",
            fg_title_lower="visual studio code",
            music_playing=True,
            hour=23,
        ) == pytest.approx(1.0)


def test_action_scheduler_context_weight_applies_still_perch_scene_bias(tmp_path: Path) -> None:
    actions = {
        "work_think": {"category": "custom", "weight": 1, "moves": False, "tier": "small"},
        "listen_headphones": {"category": "custom", "weight": 1, "moves": False, "tier": "small"},
    }
    host_still = _SchedulerHost(
        str(tmp_path),
        actions,
        mode="still",
        perch_on=True,
        fg_title="workspace - cursor",
        hour=14,
    )
    host_wander = _SchedulerHost(
        str(tmp_path),
        actions,
        mode="wander",
        perch_on=True,
        fg_title="workspace - cursor",
        hour=14,
    )

    w_still = host_still._context_action_weight("work_think")
    w_wander = host_wander._context_action_weight("work_think")
    assert w_still == pytest.approx(w_wander * 1.35, rel=1e-3)

    # 灵动岛 _island_music_state.playing=True 时，协同静陪态给 listen_headphones 叠加 1.45
    host_still.app._island_music_state = {"title": "晴天", "playing": True}
    host_wander.app._island_music_state = {"title": "晴天", "playing": True}
    wm_still = host_still._context_action_weight("listen_headphones")
    wm_wander = host_wander._context_action_weight("listen_headphones")
    assert wm_still == pytest.approx(wm_wander * 1.45, rel=1e-3)
