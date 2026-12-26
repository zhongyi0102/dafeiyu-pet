# -*- coding: utf-8 -*-
"""Wave 22：非默认皮肤严格防穿帮（绝不混播女仆装帧）+ 语义程序化动作兜底 + 帧动画权重单测。"""
from __future__ import annotations

import random
import time
from types import SimpleNamespace

from petcore import consts as CA
from petcore.pet.action_scheduler import ActionScheduler
from petcore.pet.frame_turn import PetFrameTurnController


def _ctrl(oid):
    """构造最小 PetFrameTurnController（窗口只提供帧动画所需的少量只读字段）。"""
    win = SimpleNamespace(
        app=SimpleNamespace(cfg={"frame_anim": {"enabled": True}}),
        cur_h=180,
        dir="down",
        mode="wander",
        current_outfit_id=lambda: oid,
    )
    return PetFrameTurnController(win)


def test_non_default_outfit_frame_list_blocks_default_frames(monkeypatch):
    """核心红线：非默认皮肤（如 chibi_winter）无专属帧时必须返回 None，绝不穿帮变回女仆装。"""
    called = []
    ctrl = _ctrl("chibi_winter")
    monkeypatch.setattr("petcore.pet.frame_turn._FRAME_CACHE.get",
                        lambda key, spec, h: (called.append((key, h)) or (["bad"], "")))
    # 没有专属帧目录 → 必须拒绝（不回落默认动画目录）
    assert ctrl.frame_list("happy_jump") is None
    assert ctrl.frame_list("idle_breath") is None
    assert called == []


def test_default_outfit_still_uses_default_frame_sequence(monkeypatch):
    """默认女仆装仍走原 frame_anim_spec，缓存 key 为动作名本身。"""
    called = []
    monkeypatch.setattr("petcore.pet.frame_turn._FRAME_CACHE.get",
                        lambda key, spec, h: (called.append((key, h)) or (["f1", "f2"], "")))
    monkeypatch.setattr("petcore.pet.frame_turn.frame_anim_spec",
                        lambda act: {"fps": 12} if act == "idle_dance" else None)
    ctrl = _ctrl("default")
    assert ctrl.frame_list("idle_dance") == ["f1", "f2"]
    assert called == [("idle_dance", 180)]
    assert ctrl.frame_list("no_such_action") is None


def test_outfit_own_frames_load_with_scoped_cache_key(monkeypatch, tmp_path):
    """非默认皮肤自带 anim/<action>/ 时加载专属帧，缓存 key 带 oid 前缀防串缓存。"""
    called = []
    monkeypatch.setattr("petcore.pet.frame_turn.SPRITE_DIR", str(tmp_path))
    monkeypatch.setattr("petcore.pet.frame_turn._FRAME_CACHE.get",
                        lambda key, spec, h: (called.append((key, spec.get("frames_dir"), h))
                                              or (["of1"], "")))
    monkeypatch.setattr("petcore.pet.outfits.outfit_has_action_frames",
                        lambda sd, oid, act: oid == "chibi_winter" and act == "happy_jump")
    monkeypatch.setattr("petcore.pet.outfits.find_outfit",
                        lambda sd, oid: {"id": oid, "dir": str(tmp_path / oid)})
    ctrl = _ctrl("chibi_winter")
    assert ctrl.frame_list("happy_jump") == ["of1"]
    assert called and called[0][0] == "chibi_winter:happy_jump"
    assert called[0][1].replace("\\", "/").endswith("chibi_winter/anim/happy_jump")
    # 同动作但没有专属帧目录 → 仍然拒绝
    assert ctrl.frame_list("idle_dance") is None


def test_semantic_map_action_to_proc_and_eval():
    """语义映射覆盖开心/跳舞/傲娇/伸懒腰/吃喝/工作/特效等，且全部可被 eval 求值。"""
    from petcore.proc_actions import PROC_ACTIONS, eval_proc_action, map_action_to_proc

    cases = {
        "happy_jump": "joy_bounce", "hop": "joy_bounce", "idle_play": "joy_bounce",
        "idle_juggle": "joy_bounce", "idle_kite": "joy_bounce", "idle_balloon": "joy_bounce",
        "idle_dance": "sway_dance", "idle_music": "sway_dance", "idle_hum": "sway_dance",
        "idle_flute": "sway_dance", "listen_headphones": "sway_dance",
        "idle_360": "spin_360", "idle_top": "spin_360", "idle_swing": "spin_360",
        "blush_shy": "shy_shrink", "shy": "shy_shrink", "idle_shy2": "shy_shrink",
        "tickle": "shy_shrink", "tsundere": "tsundere_turn",
        "wave": "greet_nod", "idle_gift": "greet_nod", "idle_flower": "greet_nod",
        "idle_stretch": "stretch_up",
        "idle_yawn": "nap_sway", "idle_rubeye": "nap_sway", "idle_sleep": "nap_sway",
        "idle_lie": "nap_sway",
        "idle_look": "curious_tilt", "edge_peek_left": "curious_tilt",
        "edge_peek_right": "curious_tilt", "idle_bfly": "curious_tilt",
        "idle_cat": "curious_tilt", "idle_dove": "curious_tilt",
        "idle_mad": "angry_stomp", "idle_kick": "angry_stomp", "idle_knock": "angry_stomp",
        "work_think": "work_focus", "work_busy": "work_focus", "idle_code": "work_focus",
        "idle_record": "work_focus", "idle_brush": "work_focus", "idle_chess": "work_focus",
        "eat_cake": "cozy_sip", "eat_dango": "cozy_sip", "drink_milktea": "cozy_sip",
        "idle_snack": "cozy_sip", "idle_water": "cozy_sip", "play_handheld": "cozy_sip",
        "fx_firework": "excited_wiggle", "fx_xmas": "excited_wiggle", "work_ok": "excited_wiggle",
        "idle_magic": "excited_wiggle", "idle_whale": "excited_wiggle",
        # 其他 idle_* 兜底；idle_breath / 空串返回 None；自身为 PROC_ACTIONS 时原样返回
        "idle_run": "curious_tilt", "idle_bubble": "curious_tilt", "idle_tail": "curious_tilt",
        "spin_360": "spin_360", "cozy_sip": "cozy_sip",
        "idle_breath": None, "": None, None: None, "walk": None,
    }
    for act, want in cases.items():
        assert map_action_to_proc(act) == want, "(action=%r want=%r)" % (act, want)

    # 新增 6 个动作已注册且参数符合规格
    assert PROC_ACTIONS["stretch_up"]["duration"] == 1.9
    assert PROC_ACTIONS["stretch_up"]["particle"] == "star"
    assert PROC_ACTIONS["tsundere_turn"]["duration"] == 2.1
    assert PROC_ACTIONS["tsundere_turn"]["particle"] == "heart"
    assert PROC_ACTIONS["curious_tilt"]["duration"] == 1.6
    assert PROC_ACTIONS["cozy_sip"]["duration"] == 2.2
    assert PROC_ACTIONS["excited_wiggle"]["duration"] == 1.5
    assert PROC_ACTIONS["work_focus"]["duration"] == 2.0
    assert PROC_ACTIONS["work_focus"]["particle"] is None

    # AMBIENT 池包含新增动作
    from petcore.proc_actions import AMBIENT_PROC_POOL
    for nm in ("stretch_up", "tsundere_turn", "curious_tilt",
               "cozy_sip", "excited_wiggle", "work_focus"):
        assert nm in AMBIENT_PROC_POOL

    # 全部动作都能被 eval_proc_action 正常求值（起/中/末进度）
    assert len(PROC_ACTIONS) >= 16
    for nm in PROC_ACTIONS:
        for p in (0.0, 0.3, 0.6, 1.0):
            rot, sx, sy, dx, dy, view = eval_proc_action(nm, p, strength=1.0)
            assert all(isinstance(v, float) for v in (rot, sx, sy, dx, dy))
            assert view is None or (isinstance(view, tuple) and len(view) == 2)

    # 傲娇背身：侧面 → 背面 → 侧面 → 正面
    seq = [eval_proc_action("tsundere_turn", p)[5] for p in (0.1, 0.4, 0.7, 0.95)]
    assert [v[0] for v in seq] == ["侧面", "背面", "侧面", "正面"]

    # 伸懒腰有纵向拉伸 + 上抬
    _, sx, sy, _, dy, _ = eval_proc_action("stretch_up", 0.3)
    assert sy > 0.05 and sx < 0 and dy < -5.0


def test_outfit_fallback_plays_proc_action_on_missing_frames():
    """非默认套装帧动画启动失败时，自动映射并播放语义程序化动作。"""
    from petcore.pet.action_playback import ActionPlayback

    class _Host(ActionPlayback):
        def __init__(self):
            self.calls = []
            self.chain_action = None
            self.chain_dur = 0.0
            self.chain_elapsed = 0.0
            self.action = None
            self.action_total = 0.0
            self.action_t = 0.0
            self._temp_resume_frame = None
            self._squash_pending = False
            self.prev_action_key = None
            self.t = 0
            self.last_speak_tick = 0
            self.mode = "still"
            self._combo = None
            self._frame_index = 0
            self._frame_elapsed = 0.0
            self._frame_action = None
            self._pet_runtime = {
                "ACTIONS": {"happy_jump": {"duration": 1.4}, "pat": {"duration": 1.5}},
                "COMBOS": {}, "TURN_DIRS": {}, "random": random.Random(7),
                "log": lambda *_a: None, "LINES": [], "INNER_LINES": [],
            }
            self.app = SimpleNamespace(is_enabled=lambda _k: False, cfg={})

        def current_outfit_id(self):
            return "chibi_winter"

        def _start_frame_anim(self, action, start_index=0, transition=True):
            return False

        def _stop_frame_anim(self, transition=True):
            pass

        def _begin_action_transition(self):
            pass

        def _interrupt_combo(self):
            pass

        def _turn_interrupt(self, transition=True):
            pass

        def _sprite_key(self):
            return ("idle", 180, "front")

        def _is_autonomous_speaker(self):
            return False

        def _record_action(self, name):
            pass

        def _set_dir(self, *a, **k):
            pass

        def play_proc_action(self, name, duration=None, **_kw):
            self.calls.append((name, duration))
            return True

    host = _Host()
    host._start_chain_action("happy_jump")
    assert host.calls and host.calls[-1][0] == "joy_bounce"
    assert 0.6 <= (host.calls[-1][1] or 0.0) <= 1.5 * 1.4

    host._play_temp("pat", total=1.5)
    # 无映射的动作不打扰（不抛错也不乱播）
    assert len(host.calls) == 1

    host._play_temp("idle_breath", total=1.0)
    assert len(host.calls) == 1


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

    # 帧动画结束后才允许环境程序化动作注入，且新冷却落在 9~18s
    host.anim_active = False
    host._step_proc_action(0.1)
    assert len(host.proc_calls) == 1
    assert 9.0 <= host._proc_ambient_cd <= 18.0


def test_lively_tier_defaults_and_gaps():
    """验证待机分级与冷却已调优为丝滑不卡顿的平衡档。"""
    assert CA.TIER_GLOBAL_GAP["medium"] <= 15.0
    assert CA.TIER_GLOBAL_GAP["large"] <= 40.0
    assert CA.ANIMATION_TIERS_DEFAULT["medium"] >= 0.25
    assert CA.ANIMATION_TIERS_DEFAULT["large"] >= 0.10
    assert CA.FRAME_ANIM_MAX_CACHE >= 10


def test_outfit_frame_spec_cache_avoids_repeated_disk_scan(monkeypatch, tmp_path):
    """同一 (oid, action) 第二次调用 _outfit_frame_spec 命中内存缓存，不再重复扫盘。"""
    scans = []
    monkeypatch.setattr("petcore.pet.frame_turn.SPRITE_DIR", str(tmp_path))
    monkeypatch.setattr(
        "petcore.pet.outfits.outfit_has_action_frames",
        lambda sd, oid, act: (scans.append((oid, act)) or True))
    monkeypatch.setattr(
        "petcore.pet.outfits.find_outfit",
        lambda sd, oid: {"id": oid, "dir": str(tmp_path / oid)})
    ctrl = _ctrl("chibi_winter")
    spec1 = ctrl._outfit_frame_spec("chibi_winter", "happy_jump")
    spec2 = ctrl._outfit_frame_spec("chibi_winter", "happy_jump")
    assert spec1 is not None and spec2 is spec1
    assert spec1["frames_dir"].replace("\\", "/").endswith("chibi_winter/anim/happy_jump")
    assert scans == [("chibi_winter", "happy_jump")]
    # 换装/停止动画后可显式清空本地缓存，下一次重新解析
    ctrl.clear_local_cache()
    ctrl._outfit_frame_spec("chibi_winter", "happy_jump")
    assert scans == [("chibi_winter", "happy_jump")] * 2


def test_tick_move_always_calls_update_when_perched_or_locked():
    """趴窗 / 锁位置 / 看屏避让下 _tick_move 提前返回前必须触发一次 update()，防止画面冻结。"""
    from petcore.pet.window import PetWindow

    def _dummy(**kw):
        base = dict(
            target=(123, 456),
            cur_speed=5.0,
            mode="wander",
            pos_locked=lambda: False,
            perch_enabled=lambda: False,
            app=SimpleNamespace(screen_avoid_enabled=lambda: False),
        )
        calls = []
        base["update"] = lambda: calls.append(1)
        base.update(kw)
        return SimpleNamespace(**base), calls

    cases = [
        ("pos_locked", dict(pos_locked=lambda: True)),
        ("perch", dict(perch_enabled=lambda: True)),
        ("screen_avoid", dict(mode="wander",
                              app=SimpleNamespace(screen_avoid_enabled=lambda: True))),
    ]
    for name, kw in cases:
        dummy, calls = _dummy(**kw)
        PetWindow._tick_move(dummy)
        assert len(calls) == 1, "%s: update() 调用次数=%d" % (name, len(calls))
        assert dummy.target is None, name
        assert dummy.cur_speed == 0.0, name
