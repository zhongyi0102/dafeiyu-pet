# -*- coding: utf-8 -*-
"""tests/test_tactile_feedback.py — Wave 9 阶段 2 触觉亲密记忆/物理手感/换装仪式感单测。"""

from __future__ import annotations

import json
import os
import random
from pathlib import Path
from typing import Any

import pytest

from petcore.dialogue.text_polish import has_ai_cliche
from petcore.pet import tactile_feedback as tf


class _DummyPet:
    """最小桌宠替身（零 Qt），记录动作、粒子、气泡与物理手感属性。"""

    def __init__(self, app_dir: str, *, anim_enabled: bool = True):
        self.app_dir = app_dir
        self._anim_flag = anim_enabled
        self.squash_t = 0.0
        self.played: list[tuple[str, float, bool]] = []
        self.particles: list[tuple[str, int]] = []
        self.said: list[str] = []

    def _anim_enabled(self) -> bool:
        return self._anim_flag

    def _play_temp(self, action: str, total: float = 1.5, squash: bool = False) -> None:
        self.played.append((action, float(total), bool(squash)))

    def emit_emotion_particles(self, kind: str, count: int = 4) -> None:
        self.particles.append((kind, int(count)))

    def say(self, text: str) -> None:
        self.said.append(str(text))


class _BrokenPet:
    """所有回调都抛异常的桌宠替身，验证异常隔离。"""

    app_dir = ""

    def _anim_enabled(self) -> bool:
        raise RuntimeError("anim boom")

    def _play_temp(self, *_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("play boom")

    def emit_emotion_particles(self, *_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("particle boom")

    def say(self, *_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("say boom")


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    return tmp_path


def test_affinity_store_persistence_and_stages(tmp_path: Path):
    store = tf.TactileAffinityStore(str(tmp_path))
    assert store.stage == tf.STAGE_GUARDED
    assert store.affinity_score == 0.0

    # 8 次摸头 -> 16 分 -> warming
    for idx in range(8):
        snap = store.record_pat(delta=2.0, now=1000.0 + idx)
    assert snap["pat_count"] == 8
    assert snap["affinity_score"] == 16.0
    assert snap["stage"] == tf.STAGE_WARMING

    # 连点抗议不扣分，仅累计 rapid_poke_count
    snap_rapid = store.record_rapid_poke(now=1020.0)
    assert snap_rapid["rapid_poke_count"] == 1
    assert snap_rapid["affinity_score"] == 16.0
    assert snap_rapid["stage"] == tf.STAGE_WARMING

    # 戳脸与摸头继续推到 close (>= 50)
    store.record_poke(delta=4.0, now=1030.0)
    snap_close = store.record_pat(delta=35.0, now=1040.0)
    assert snap_close["poke_count"] == 1
    assert snap_close["affinity_score"] == 55.0
    assert snap_close["stage"] == tf.STAGE_CLOSE

    # 原子落盘验证：重新实例化从磁盘恢复一致状态，且无残留 .tmp
    assert os.path.isfile(store.path)
    assert not os.path.exists(store.path + ".tmp")
    reloaded = tf.TactileAffinityStore(str(tmp_path))
    assert reloaded.snapshot() == store.snapshot()

    # 坏 JSON 安全回落默认值
    Path(store.path).write_text("{broken json", encoding="utf-8")
    recovered = tf.TactileAffinityStore(str(tmp_path))
    assert recovered.affinity_score == 0.0
    assert recovered.stage == tf.STAGE_GUARDED


def test_tactile_reactions_stages_and_live_tone(tmp_path: Path):
    rng = random.Random(42)
    head_lines: dict[str, str] = {}
    cheek_lines: dict[str, str] = {}

    for stage in tf.VALID_STAGES:
        r_head = tf.build_tactile_reaction("head", affinity_stage=stage, rng=rng)
        assert r_head["particle"] == "heart"
        assert r_head["count"] >= 3
        assert r_head["squash"] is True
        assert r_head["line"]
        assert not has_ai_cliche(r_head["line"])
        assert "笨蛋主人" not in r_head["line"]
        head_lines[stage] = r_head["line"]

        r_cheek = tf.build_tactile_reaction("cheek", affinity_stage=stage, rng=rng)
        assert r_cheek["action"] in ("blush_shy", "idle_shy2")
        assert r_cheek["particle"] in ("heart", "star")
        assert r_cheek["line"]
        assert not has_ai_cliche(r_cheek["line"])
        assert "笨蛋主人" not in r_cheek["line"]
        cheek_lines[stage] = r_cheek["line"]

        r_rapid = tf.build_tactile_reaction("cheek", affinity_stage=stage, rapid_count=4, rng=rng)
        assert r_rapid["action"] == "poke"
        assert r_rapid["particle"] == "star"
        assert r_rapid["line"]
        assert not has_ai_cliche(r_rapid["line"])

    # 不同亲密阶段台词池区分明显
    assert len(set(head_lines.values())) == 3
    assert len(set(cheek_lines.values())) == 3

    # 全量词库检查：零 AI 套话、零刻板称呼
    for pool_map in (tf._HEAD_LINES, tf._CHEEK_LINES, tf._RAPID_POKE_LINES):
        for lines in pool_map.values():
            for line in lines:
                assert not has_ai_cliche(line), f"命中套话: {line}"
                assert "笨蛋主人" not in line

    # 端到端 handle_pet_tactile + 3 秒内连点 >= 4 次触发抗议
    pet = _DummyPet(str(tmp_path))
    res_head = tf.handle_pet_tactile(pet, part="head", app_dir=str(tmp_path), now=2000.0)
    assert res_head["handled"] is True
    assert res_head["part"] == "head"
    assert pet.particles[-1][0] == "heart"
    assert pet.said[-1] == res_head["line"]

    counts = [tf.track_rapid_poke(pet, now=2010.0 + i * 0.4) for i in range(4)]
    assert counts == [1, 2, 3, 4]
    res_rapid = tf.handle_pet_tactile(pet, part="cheek", rapid_count=counts[-1], app_dir=str(tmp_path), now=2012.0)
    assert res_rapid["handled"] is True
    assert res_rapid["part"] == "rapid_poke"
    assert pet.particles[-1] == ("star", 3)


def test_physics_feel_lift_land_and_wall_hit(tmp_path: Path):
    pet = _DummyPet(str(tmp_path))

    lift = tf.apply_physics_feel(pet, "lift", now=3000.0)
    assert lift["applied"] is True
    assert lift["sway"]["active"] is True
    assert pet._lift_sway["active"] is True

    land_soft = tf.apply_physics_feel(pet, "land", speed=260.0, now=3001.0)
    land_hard = tf.apply_physics_feel(pet, "land", speed=1350.0, now=3002.0)
    assert land_soft["applied"] is True and land_hard["applied"] is True
    assert land_hard["squash_x"] > land_soft["squash_x"]
    assert abs(land_hard["squash_y"]) > abs(land_soft["squash_y"])
    assert pet._squash == (land_hard["squash_x"], land_hard["squash_y"])
    assert pet._squash_t == land_hard["squash_t"]
    assert pet.squash_t > 0.0
    assert pet._lift_sway["active"] is False

    # 低速撞边不触发
    low_hit = tf.apply_physics_feel(pet, "wall_hit", speed=200.0, now=3003.0)
    assert low_hit["applied"] is False
    assert low_hit["reason"] == "below_threshold"

    # 高速撞边触发 3 颗星 + 短叹词；冷却内连撞被拦截
    hit1 = tf.apply_physics_feel(pet, "wall_hit", speed=900.0, now=3005.0)
    assert hit1["applied"] is True
    assert hit1["particle"] == "star"
    assert hit1["count"] == 3
    assert hit1["line"] and not has_ai_cliche(hit1["line"])
    assert pet.particles[-1] == ("star", 3)

    hit2 = tf.apply_physics_feel(pet, "wall_hit", speed=950.0, now=3006.0)
    assert hit2["applied"] is False
    assert hit2["reason"] == "cooldown"

    hit3 = tf.apply_physics_feel(pet, "wall_hit", speed=950.0, now=3010.0)
    assert hit3["applied"] is True


def test_outfit_ceremony_forms_and_cooldown(tmp_path: Path):
    pet = _DummyPet(str(tmp_path))

    r_chibi = tf.trigger_outfit_ceremony(
        pet, "chibi_winter", form="chibi", label="冬日毛衣", app_dir=str(tmp_path), now=4000.0,
    )
    assert r_chibi["triggered"] is True
    assert r_chibi["form"] == "chibi"
    assert r_chibi["particle"] == "star"
    assert r_chibi["count"] == 4
    assert "冬日毛衣" in r_chibi["line"]
    assert not has_ai_cliche(r_chibi["line"])
    assert r_chibi["outfit_switches"] == 1

    # 冷却期内连点防刷屏
    r_cd = tf.trigger_outfit_ceremony(
        pet, "adult_black_gown", form="adult", label="黑礼服", app_dir=str(tmp_path), now=4001.0,
    )
    assert r_cd["triggered"] is False
    assert r_cd["reason"] == "cooldown"

    # 冷却过后切换成人版
    r_adult = tf.trigger_outfit_ceremony(
        pet, "adult_black_gown", form="adult", label="黑礼服", app_dir=str(tmp_path), now=4005.0,
    )
    assert r_adult["triggered"] is True
    assert r_adult["form"] == "adult"
    assert "黑礼服" in r_adult["line"]
    assert not has_ai_cliche(r_adult["line"])
    assert r_adult["outfit_switches"] == 2

    # 持久化检查
    saved = json.loads((tmp_path / "data" / "memory" / "tactile_affinity.json").read_text(encoding="utf-8"))
    assert saved["outfit_switches"] == 2


def test_exception_isolation(tmp_path: Path):
    assert tf.handle_pet_tactile(None, part="head")["handled"] is False
    assert tf.apply_physics_feel(None, "lift")["applied"] is False
    assert tf.trigger_outfit_ceremony(None, "default")["triggered"] is False

    broken = _BrokenPet()
    broken.app_dir = str(tmp_path)
    res_t = tf.handle_pet_tactile(broken, part="head", app_dir=str(tmp_path), now=5000.0)
    assert res_t["handled"] is True
    assert res_t["spoken"] is False
    assert res_t["particle_emitted"] is False

    res_p = tf.apply_physics_feel(broken, "wall_hit", speed=800.0, now=5001.0)
    assert res_p["applied"] is True
    assert res_p["spoken"] is False

    res_unknown = tf.apply_physics_feel(broken, "unknown_ev", now=5002.0)
    assert res_unknown["applied"] is False
    assert res_unknown["reason"] == "unknown_event"

    res_o = tf.trigger_outfit_ceremony(broken, "adult_maid", form="adult", label="女仆装", app_dir=str(tmp_path), now=5003.0)
    assert res_o["triggered"] is True
    assert res_o["spoken"] is False
