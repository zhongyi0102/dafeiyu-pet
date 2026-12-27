# -*- coding: utf-8 -*-
"""Wave 7 阶段 1：文字 × 桌宠本体动作 + 粒子双层联动隔离单测（零 Qt）。"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import pytest

from petcore.pet.action_scheduler import ActionScheduler
from petcore.pet.companion_motion import (
    COMPANION_MOTION_MAP,
    VALID_PARTICLE_KINDS,
    clear_daily_living_bias_cache,
    daily_living_action_bias,
    trigger_companion_motion,
)
from petcore.proactive.companion_tick import deliver_companion_item


def _load_real_actions() -> dict[str, Any]:
    root = Path(__file__).resolve().parent.parent
    data = json.loads((root / "assets" / "data" / "actions.json").read_text(encoding="utf-8"))
    return dict(data["ACTIONS"])


class _FakePet:
    def __init__(
        self,
        actions: dict[str, Any] | None = None,
        *,
        dragging: bool = False,
        perch_active: bool = False,
        anim_enabled: bool = True,
    ) -> None:
        self._pet_runtime = {"ACTIONS": actions if actions is not None else _load_real_actions()}
        self.dragging = dragging
        self._perch_active = perch_active
        self._anim_flag = anim_enabled
        self.played: list[tuple[str, float]] = []
        self.particles: list[tuple[str, int]] = []

    def _anim_enabled(self) -> bool:
        return self._anim_flag

    def _play_temp(self, name: str, total: float = 1.0, squash: bool = False) -> None:
        self.played.append((name, float(total)))

    def emit_emotion_particles(self, kind: str, count: int = 4) -> None:
        self.particles.append((kind, int(count)))


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    clear_daily_living_bias_cache()
    return tmp_path


def test_motion_map_uses_only_real_actions_and_valid_particles() -> None:
    real_actions = _load_real_actions()
    for key, spec in COMPANION_MOTION_MAP.items():
        actions = spec["actions"]
        assert actions, f"{key} 缺少候选动作"
        for act in actions:
            assert act in real_actions, f"{key} 包含不存在的动作名: {act}"
        assert spec["particle"] in VALID_PARTICLE_KINDS, f"{key} 粒子类型非法: {spec['particle']}"
        assert 2 <= int(spec["count"]) <= 4, f"{key} 粒子数量应在 2-4 之间"
        assert 1.0 <= float(spec["duration"]) <= 2.2, f"{key} 时长应在 1.0-2.2s 之间"


@pytest.mark.parametrize(
    ("kind", "media_kind", "expected_action", "expected_particle"),
    [
        ("morning_ritual", "", "idle_wake", "star"),
        ("night_ritual", "", "idle_yawn", "zzz"),
        ("care_followup", "", "blush_shy", "heart"),
        ("milestone_greeting", "", "hop", "star"),
        ("time_capsule", "", "idle_gift", "star"),
        ("know_me_quiz", "", "idle_look", "star"),
        ("watch_along", "music", "listen_headphones", "note"),
        ("watch_along", "video", "idle_look", "star"),
        ("watch_along", "reading", "work_think", "star"),
        ("topic_rescue", "", "idle_look", "heart"),
        ("music_changed", "", "listen_headphones", "note"),
    ],
)
def test_trigger_companion_motion_hits_real_action_and_particle(
    kind: str,
    media_kind: str,
    expected_action: str,
    expected_particle: str,
) -> None:
    pet = _FakePet()
    res = trigger_companion_motion(pet, kind, media_kind=media_kind)
    assert res["played"] is True
    assert res["action"] == expected_action
    assert res["particle"] == expected_particle
    assert pet.played and pet.played[0][0] == expected_action
    assert pet.particles and pet.particles[0][0] == expected_particle


def test_trigger_companion_motion_fallback_and_guards() -> None:
    # 候选动作优先级回退
    pet_subset = _FakePet(actions={"idle_stretch": {"moves": False}})
    res_fb = trigger_companion_motion(pet_subset, "morning_ritual")
    assert res_fb["played"] is True
    assert res_fb["action"] == "idle_stretch"

    # 硬守卫：None / 拖拽 / 动画关闭 / 免打扰 / 趴窗打断
    assert trigger_companion_motion(None, "morning_ritual")["played"] is False

    pet_drag = _FakePet(dragging=True)
    res_drag = trigger_companion_motion(pet_drag, "morning_ritual")
    assert res_drag == {"played": False, "reason": "dragging"}
    assert not pet_drag.played

    pet_no_anim = _FakePet(anim_enabled=False)
    res_no_anim = trigger_companion_motion(pet_no_anim, "care_followup")
    assert res_no_anim == {"played": False, "reason": "anim_disabled"}
    assert not pet_no_anim.played

    pet_dnd = _FakePet()
    res_dnd = trigger_companion_motion(pet_dnd, "time_capsule", in_dnd=True)
    assert res_dnd == {"played": False, "reason": "in_dnd"}
    assert not pet_dnd.played

    pet_perch = _FakePet(perch_active=True)
    res_perch = trigger_companion_motion(pet_perch, "milestone_greeting")
    assert res_perch["played"] is False
    assert res_perch["reason"] == "perch_active"
    assert not pet_perch.played


def test_daily_living_action_bias_mood_range_and_cache(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from petcore.life import daily_living as dl_mod

    calls = {"count": 0}
    orig_fn = dl_mod.DailyLivingEngine.weather_season_mood

    def _counted(self: Any, weather_text: str = "", date_str: str = "", hour: int = 12) -> str:
        calls["count"] += 1
        return orig_fn(self, weather_text=weather_text, date_str=date_str, hour=hour)

    monkeypatch.setattr(dl_mod.DailyLivingEngine, "weather_season_mood", _counted)

    rain_bias = daily_living_action_bias(
        str(tmp_path),
        weather_snap={"description": "小雨"},
        date_str="2026-06-15",
        hour=14,
    )
    assert rain_bias["idle_yawn"] > 1.0
    assert rain_bias["hop"] < 1.0
    assert all(0.85 <= v <= 1.25 for v in rain_bias.values())
    assert calls["count"] == 1

    # 同 (app_dir, weather, date, hour) 命中缓存，不重复调用
    rain_bias_cached = daily_living_action_bias(
        str(tmp_path),
        weather_snap={"description": "小雨"},
        date_str="2026-06-15",
        hour=14,
    )
    assert rain_bias_cached == rain_bias
    assert calls["count"] == 1

    sunny_bias = daily_living_action_bias(
        str(tmp_path),
        weather_snap={"description": "晴"},
        date_str="2026-06-15",
        hour=14,
    )
    assert sunny_bias["hop"] > 1.0
    assert sunny_bias["idle_yawn"] < 1.0
    assert all(0.85 <= v <= 1.25 for v in sunny_bias.values())
    assert calls["count"] == 2


def test_deliver_companion_item_triggers_pet_motion(tmp_path: Path) -> None:
    pet = _FakePet()
    spoken: list[tuple[str, bool]] = []

    class _FakeHost:
        app_dir = str(tmp_path)
        main_pet = pet
        cfg = {"companion_polish_async": False}
        _companion_polish_fn = staticmethod(lambda _p, _t: "这首歌的副歌真的越听越上头呀")

        def _in_dnd(self) -> bool:
            return False

        def _on_proactive_say(self, msg: str, welcome: bool) -> None:
            spoken.append((msg, welcome))

    host = _FakeHost()
    ok = deliver_companion_item(
        host,
        {
            "capability": "watch_along",
            "media_kind": "music",
            "message": "这首歌副歌还挺好听的。",
            "async_polish": False,
        },
    )
    assert ok is True
    assert len(spoken) == 1
    assert pet.played and pet.played[0][0] == "listen_headphones"
    assert pet.particles and pet.particles[0][0] == "note"


def test_action_scheduler_context_weight_applies_living_bias_and_isolates_errors(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class _FakeState:
        def __init__(self, desc: str) -> None:
            self._desc = desc

        def data(self, key: str) -> dict[str, Any]:
            if key == "weather":
                return {"snapshot": {"description": self._desc}}
            return {}

    class _FakeApp:
        def __init__(self, desc: str) -> None:
            self.app_dir = str(tmp_path)
            self.state = _FakeState(desc)
            self._island = None

    class _DummyScheduler(ActionScheduler):
        def __init__(self, desc: str) -> None:
            self.app = _FakeApp(desc)
            self._test_fg_title = ""
            fixed_time = time.struct_time((2026, 6, 15, 14, 0, 0, 0, 166, 0))

            class _FakeTime:
                @staticmethod
                def localtime() -> time.struct_time:
                    return fixed_time

            self._pet_runtime = {"time": _FakeTime}

    assert os.environ.get("DFY_APP_DIR") == str(tmp_path)

    rain_sched = _DummyScheduler("细雨")
    sunny_sched = _DummyScheduler("晴朗")
    assert rain_sched._context_action_weight("idle_yawn") == pytest.approx(1.20)
    assert sunny_sched._context_action_weight("hop") == pytest.approx(1.20)

    # 异常隔离：daily_living_action_bias 抛错时不影响原权重计算
    import petcore.pet.companion_motion as cm_mod

    def _boom(*_args: Any, **_kwargs: Any) -> dict[str, float]:
        raise RuntimeError("boom")

    monkeypatch.setattr(cm_mod, "daily_living_action_bias", _boom)
    assert rain_sched._context_action_weight("idle_yawn") == pytest.approx(1.0)
