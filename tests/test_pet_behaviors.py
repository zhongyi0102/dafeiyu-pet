# -*- coding: utf-8 -*-
"""桌宠可扩展动作包、部位触摸、情境联动与贴边/趴窗行为测试。"""
import json


def test_custom_actions_autodiscover_and_json_reload(tmp_path):
    """验证自动扫描新 PNG 目录 + custom_actions.json 精细配置 + 热重载移除旧项。"""
    from petcore import custom_actions as ca

    anim_dir = tmp_path / "anim"
    anim_dir.mkdir()

    # 1) 零配置新目录（直接放 PNG）
    d1 = anim_dir / "play_switch"
    d1.mkdir()
    (d1 / "001.png").write_bytes(b"\x89PNG\r\n\x1a\n")

    # 2) 保留前缀目录（eat_*/fx_*）不应被扫为普通自定义动作
    d_res = anim_dir / "eat_pizza"
    d_res.mkdir()
    (d_res / "001.png").write_bytes(b"\x89PNG\r\n\x1a\n")

    # 3) custom_actions.json 声明精细配置（含槽位与台词）
    d2 = anim_dir / "sit_window"
    d2.mkdir()
    (d2 / "001.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (anim_dir / ca.CUSTOM_CONFIG_FILENAME).write_text(json.dumps({
        "actions": {
            "sit_window": {
                "label": "窗边晃腿",
                "fps": 15,
                "duration": [5, 9],
                "slots": ["perch", "idle"],
                "lines": ["窗台风景还不错嘛～"],
            }
        }
    }, ensure_ascii=False), encoding="utf-8")

    actions = {"idle_breath": {"category": "idle"}}
    labels = {"idle_breath": "呼吸"}
    cat_labels = {"idle": "待机"}

    res = ca.reload_custom_actions(str(anim_dir), actions, labels, cat_labels)
    assert res["count"] == 2
    assert "play_switch" in actions and actions["play_switch"]["custom"] is True
    assert "eat_pizza" not in actions
    assert labels["sit_window"] == "窗边晃腿"
    assert actions["sit_window"]["fps"] == 15.0
    assert "sit_window" in ca.slot_actions("perch", ("idle_squat",))
    assert ca.custom_lines("sit_window") == ["窗台风景还不错嘛～"]
    assert cat_labels[ca.CUSTOM_CATEGORY] == ca.CUSTOM_CATEGORY_LABEL

    # 4) 删除目录后再次热重载：旧自定义动作自动清理，内置动作不受影响
    (d1 / "001.png").unlink()
    d1.rmdir()
    res2 = ca.reload_custom_actions(str(anim_dir), actions, labels, cat_labels)
    assert res2["count"] == 1
    assert "play_switch" not in actions
    assert "idle_breath" in actions


def test_context_action_weight_music_coding_night():
    """验证情境动作联动：播歌/写代码/深夜分别正确提高对应动作权重。"""
    from types import SimpleNamespace
    from petcore.pet.action_scheduler import ActionScheduler

    class DummySched(ActionScheduler):
        def __init__(self, playing=False, fg="", hour=14):
            self.app = SimpleNamespace(
                cfg={},
                _island=SimpleNamespace(
                    window=SimpleNamespace(music_page=SimpleNamespace(_playing=playing))
                ),
            )
            self._test_fg_title = fg
            self._pet_runtime = {
                "time": SimpleNamespace(localtime=lambda: SimpleNamespace(tm_hour=hour)),
            }

    # 播歌时 idle_music 权重 x5
    s_music = DummySched(playing=True, fg="", hour=14)
    assert s_music._context_action_weight("idle_music") == 5.0
    assert s_music._context_action_weight("idle_breath") == 1.0

    # 写代码时 idle_code 权重 x3.5
    s_code = DummySched(playing=False, fg="chat.py - visual studio code", hour=14)
    assert s_code._context_action_weight("idle_code") == 3.5

    # 深夜 23 点 idle_sleep 权重 x3.5
    s_night = DummySched(playing=False, fg="", hour=23)
    assert s_night._context_action_weight("idle_sleep") == 3.5
    assert s_night._context_action_weight("idle_code") == 1.0


def test_window_perch_geometry():
    """验证趴活动窗口顶栏计算（普通窗坐顶边、最大化窗落右上角安全区、真全屏/窄窗退避）。"""
    from petcore.pet.interactions import compute_perch_target

    # 1) 正常普通窗口 → 脚底坐在窗口顶边（含气泡区高度扣除）
    pos = compute_perch_target((300, 320, 1400, 900), 200, 320, (0, 0, 1920, 1040), bubble_h=100)
    assert pos is not None
    tx, ty = pos
    assert tx == 1400 - 200 - 44
    assert ty == 320 - 320 + 14

    # 2) 全屏窗口（盖住任务栏）与最大化窗口均优先落到右上角安全区
    pos_full = compute_perch_target((0, 0, 1920, 1080), 200, 320, (0, 0, 1920, 1040), bubble_h=100)
    assert pos_full is not None and pos_full[0] == 1920 - 200 - 24
    pos_max = compute_perch_target((0, 0, 1920, 1040), 200, 320, (0, 0, 1920, 1040), bubble_h=100)
    assert pos_max is not None and pos_max[0] == 1920 - 200 - 24

    # 3) 靠顶贴边内屏（如微信叠在全屏上）必须落在内屏外面，绝不进入内屏
    pos_left_inner = compute_perch_target((0, 60, 520, 960), 200, 320, (0, 0, 1920, 1040), bubble_h=100)
    assert pos_left_inner is not None and pos_left_inner[0] >= 520
    pos_right_inner = compute_perch_target((1400, 60, 1920, 960), 200, 320, (0, 0, 1920, 1040), bubble_h=100)
    assert pos_right_inner is not None and pos_right_inner[0] + 200 <= 1400

    # 4) 极窄小弹窗忽略返回 None
    assert compute_perch_target((300, 300, 450, 500), 200, 320, (0, 0, 1920, 1040), bubble_h=100) is None

    # 5) 趴在窗边开关重启迁移后必须保留
    from petcore.config.validate import migrate_and_validate
    cfg, _changed, _issues = migrate_and_validate({"pet_perch_enabled": True, "pet_outfit": "maid"})
    assert cfg.get("pet_perch_enabled") is True
    assert cfg.get("pet_outfit") == "maid"


def test_perch_does_not_override_other_actions():
    """验证趴在窗口上后，_tick_perch 只锚定位置，不会打断/覆盖正在播放的其他动作或动画链。"""
    from petcore.pet.interactions import PetInteractionMixin

    class _DummyScreen:
        def availableGeometry(self):
            class _G:
                def left(self): return 0
                def top(self): return 0
                def right(self): return 1920
                def bottom(self): return 1040
            return _G()

    class _DummyPet(PetInteractionMixin):
        def __init__(self):
            self._perch_active = True
            self.dragging = False
            self.action = None
            self.chain_action = "drink_milktea"
            self._combo = None
            self.target = None
            self._x, self._y = 1156, 14
            self.played = []
            self.app = type("A", (), {"cfg": {"pet_perch_enabled": True}})()

        def isVisible(self): return True
        def _foreground_win_rect(self): return (300, 320, 1400, 900)
        def screen(self): return _DummyScreen()
        def width(self): return 200
        def height(self): return 320
        def _bubble_area_h(self): return 100
        def x(self): return self._x
        def y(self): return self._y
        def move(self, x, y): self._x, self._y = x, y
        def _body_state(self): pass
        def _pick_slot_anim(self, slot, fallback): return "perch_sit", []
        def _play_temp(self, act, total=10.0): self.played.append((act, total))

    pet = _DummyPet()
    pet._tick_perch()
    assert pet.played == [], f"趴窗不应强行打断其他动作，却播放了: {pet.played}"
    assert pet.chain_action == "drink_milktea"

    # 甩抛物理活跃时（PhysicsBody.asleep=False），_tick_perch 不应抢坐标
    pet._x, pet._y = 500, 500
    pet.body = type("B", (), {"asleep": False})()
    pet._tick_perch()
    assert (pet._x, pet._y) == (500, 500)
    pet.body.asleep = True

    # 手动拖远（距窗边 > 120px）松手后，当前窗口未切换/未移动时不硬拉回原位；切到新窗口后自动恢复趴窗
    pet._x, pet._y = 600, 600
    pet._on_perch_manual_drag_end()
    pet._tick_perch()
    assert (pet._x, pet._y) == (600, 600), "拖远放到桌面后不应立刻弹回原位"
    pet._foreground_win_rect = lambda: (100, 320, 1200, 900)
    pet._tick_perch()
    assert (pet._x, pet._y) != (600, 600), "切换/移动窗口后应恢复自动趴窗"
    # 连续多帧 60fps 步进应平滑收敛到最终目标点
    for _ in range(45):
        pet._step_perch_motion(1.0 / 60.0)
    assert abs(pet._x - pet._perch_target[0]) <= 1 and abs(pet._y - pet._perch_target[1]) <= 1

    # 方位感知 + 窗边动作去重轮换
    from petcore.pet.interactions import compute_perch_pose
    assert compute_perch_pose((300, 320, 1400, 900), 200, 320, (0, 0, 1920, 1040), bubble_h=100)[2] == "top"
    assert compute_perch_pose((0, 60, 520, 960), 200, 320, (0, 0, 1920, 1040), bubble_h=100)[2] == "right"
    assert compute_perch_pose((1400, 60, 1920, 960), 200, 320, (0, 0, 1920, 1040), bubble_h=100)[2] == "left"
    assert compute_perch_pose((0, 0, 1920, 1040), 200, 320, (0, 0, 1920, 1040), bubble_h=100)[2] == "corner"

    pet._frame_list = lambda a: [a] if a in ("edge_peek_left", "edge_peek_right", "perch_sit") else []
    assert pet._perch_side_peek_action("right") == "edge_peek_left"
    assert pet._perch_side_peek_action("left") == "edge_peek_right"
    assert pet._perch_side_peek_action("top") == ""
    assert 2.5 <= pet._perch_action_duration("perch_sit") <= 5.0


def test_perch_direction_and_snap_memory():
    """验证方案 B：手动指定上下左右 + 放不下回退 + 窗边拖拽吸附记住边与比例 + 配置迁移保留。"""
    from petcore.pet.interactions import compute_perch_pose, detect_perch_snap
    from petcore.config.validate import migrate_and_validate

    scr = (0, 0, 1920, 1040)
    win = (350, 260, 1350, 740)  # 四周外侧空间都充足

    # 1) 可手动指定上/下/左/右四条边，且沿边比例生效
    tx_l, _ty, s_top = compute_perch_pose(win, 200, 320, scr, bubble_h=100, prefer_side="top", ratio=0.0)
    tx_r, _ty, _ = compute_perch_pose(win, 200, 320, scr, bubble_h=100, prefer_side="top", ratio=1.0)
    assert s_top == "top" and tx_l == 350 and tx_r == 1350 - 200

    assert compute_perch_pose(win, 200, 320, scr, bubble_h=100, prefer_side="left")[2] == "left"
    assert compute_perch_pose(win, 200, 320, scr, bubble_h=100, prefer_side="right")[2] == "right"
    assert compute_perch_pose(win, 200, 320, scr, bubble_h=100, prefer_side="bottom")[2] == "bottom"

    # 2) 指定边放不下时自动回退（贴左窗选 left → 自动回退到 top）
    left_edge_win = (0, 260, 1000, 740)
    assert compute_perch_pose(left_edge_win, 200, 320, scr, bubble_h=100, prefer_side="left")[2] == "top"

    # 3) 窗边拖拽吸附检测：靠近右侧窗边返回 ("right", ratio)；拖远返回 None
    snapped = detect_perch_snap((1370, 300, 200, 320), win, scr, bubble_h=100)
    assert snapped is not None and snapped[0] == "right" and 0.0 <= snapped[1] <= 1.0
    assert detect_perch_snap((50, 800, 200, 320), win, scr, bubble_h=100) is None

    # 4) 配置迁移保留 pet_perch_side、pet_perch_ratio 与 pet_perch_corner_offset
    cfg, _c, _i = migrate_and_validate({
        "pet_perch_side": "left",
        "pet_perch_ratio": 0.25,
        "pet_perch_corner_offset": [-280.0, 120.0],
    })
    assert cfg["pet_perch_side"] == "left" and abs(cfg["pet_perch_ratio"] - 0.25) < 1e-6
    assert cfg["pet_perch_corner_offset"] == [-280.0, 120.0]


def test_perch_drag_memory_when_pet_foreground():
    """验证拖桌宠松手时（桌宠短暂为前台窗，_foreground_win_rect=None）仍能记住位置且切回窗口不恢复原状。"""
    from petcore.pet.interactions import PetInteractionMixin

    class _DummyGeo:
        def left(self): return 0
        def top(self): return 0
        def right(self): return 1920
        def bottom(self): return 1040

    class _DummyScreen:
        def availableGeometry(self): return _DummyGeo()

    class _DummyPet(PetInteractionMixin):
        def __init__(self, ext_rect):
            self._perch_active = True
            self._last_ext_wrect = ext_rect
            self._fg = ext_rect
            self._perch_manual_hold_rect = None
            self._perch_target = None
            self._perch_side = None
            self._perch_fx = None
            self._perch_fy = None
            self.dragging = False
            self.action = None
            self.chain_action = None
            self._combo = None
            self.target = None
            self._x, self._y = 1696, -56
            self.saved = 0
            self.app = type("A", (), {
                "cfg": {"pet_perch_enabled": True, "pet_perch_side": "auto", "pet_perch_ratio": -1.0,
                        "pet_perch_corner_offset": None},
                "save_cfg": lambda _self=None: setattr(self, "saved", self.saved + 1),
            })()

        def isVisible(self): return True
        def _foreground_win_rect(self): return self._fg
        def screen(self): return _DummyScreen()
        def width(self): return 200
        def height(self): return 320
        def _bubble_area_h(self): return 100
        def x(self): return self._x
        def y(self): return self._y
        def move(self, x, y): self._x, self._y = x, y
        def _body_state(self): pass
        def _frame_list(self, _a): return []

    # 1) 全屏窗口：拖桌宠到新位置松手时 _foreground_win_rect() 返回 None（桌宠自身为前台）
    full_win = (0, 0, 1920, 1040)
    pet = _DummyPet(full_win)
    pet._tick_perch()  # 记录 _last_ext_wrect
    pet._fg = None     # 模拟点击/拖动桌宠导致前台窗为自身
    pet._x, pet._y = 1520, 88
    pet._on_perch_manual_drag_end()
    assert pet.app.cfg["pet_perch_corner_offset"] == [-400.0, 88.0]
    assert pet.saved >= 1

    # 点回全屏窗口后 _tick_perch 必须保持在微调后的位置，不能弹回默认右上角
    pet._fg = full_win
    pet._tick_perch()
    assert pet._perch_target == (1520, 88), f"切回全屏窗不应恢复原状，实际 target={pet._perch_target}"

    # 2) 普通窗口：拖到左侧窗边松手时 _foreground_win_rect() 返回 None，仍回落 _last_ext_wrect 记住边与比例
    norm_win = (350, 260, 1350, 740)
    pet2 = _DummyPet(norm_win)
    pet2._tick_perch()
    pet2._fg = None
    pet2._x, pet2._y = 155, 320
    pet2._on_perch_manual_drag_end()
    assert pet2.app.cfg["pet_perch_side"] == "left"
    assert 0.0 <= pet2.app.cfg["pet_perch_ratio"] <= 1.0


def test_gentle_move_does_not_drop_from_high():
    """验证方案 A：高处轻移松手原地稳停不掉落，趴窗模式下防误坠，真正猛甩才触发甩抛。"""
    from petcore.pet.window import PetWindow

    class _FakeBody:
        def __init__(self):
            self.placed = None
            self.thrown = None
        def place(self, x, y):
            self.placed = (x, y)
        def throw(self, vx, vy, power=1.0):
            self.thrown = (vx, vy, power)

    class _DummyPet:
        _release_drag_physics = PetWindow._release_drag_physics
        def __init__(self, perched=False, origin=(1500, 40), end=(1540, 50), vel=(260.0, 20.0)):
            self._dragging_physics = True
            self._perched = perched
            self._drag_origin_xy = origin
            self._x, self._y = end
            self.body = _FakeBody()
            self.spring = type("S", (), {"pos": end})()
            self.tracker = type("T", (), {
                "velocity": staticmethod(lambda _t: vel),
                "clear": staticmethod(lambda: None),
            })()
        def _physics_cfg(self): return {"power": 1.0}
        def perch_enabled(self): return self._perched
        def x(self): return self._x
        def y(self): return self._y
        def move(self, x, y): self._x, self._y = x, y
        def _body_state(self): pass
        def _clamp_into_work_area(self): pass

    # 1) 高处轻微挪动（位移 ~41px，速度 ~260px/s）→ 稳停不掉落
    p1 = _DummyPet(perched=False, origin=(1500, 40), end=(1540, 50), vel=(260.0, 20.0))
    assert p1._release_drag_physics() is False and p1.body.thrown is None and p1.body.placed == (1540.0, 50.0)

    # 2) 趴窗模式下中等力度微调（位移 100px，速度 480px/s）→ 稳停不掉落
    p2 = _DummyPet(perched=True, origin=(1500, 40), end=(1600, 40), vel=(480.0, 0.0))
    assert p2._release_drag_physics() is False and p2.body.thrown is None

    # 3) 真正用力猛甩（位移 220px，速度 850px/s）→ 正常触发甩抛
    p3 = _DummyPet(perched=True, origin=(1500, 40), end=(1280, 40), vel=(-850.0, 0.0))
    assert p3._release_drag_physics() is True and p3.body.thrown is not None


def test_combo_cooldown_and_sleep_guard():
    """验证连招带冷却不复读，且 sleep 态下不触发清醒连招。"""
    from petcore.pet.action_scheduler import ActionScheduler

    class _Dummy(ActionScheduler):
        def __init__(self):
            self._t = 1000.0
            self._idle_stage = "normal"
            self._action_last = {}
            self._tier_last = {}
            self._pet_runtime = {
                "COMBOS": {"yawn_rub_stretch": {"steps": ["yawn"], "tier": "large"}},
                "TIER_GLOBAL_GAP": {"large": 30.0},
                "random": type("R", (), {
                    "random": staticmethod(lambda: 0.0),
                    "choice": staticmethod(lambda seq: seq[0]),
                })(),
            }
        def _now_s(self): return self._t
        def _visible_peer_actions(self): return set(), set()
        def _tier_weights(self): return {"large": 1.0}

    p = _Dummy()
    # sleep 态禁止触发连招
    p._idle_stage = "sleep"
    assert p._pick_combo() is None

    # normal 态首次可触发，随后 180s 冷却内不复读，超过冷却可再触发
    p._idle_stage = "normal"
    assert p._pick_combo() == "yawn_rub_stretch"
    p._t += 60.0
    assert p._pick_combo() is None
    p._t += 130.0
    assert p._pick_combo() == "yawn_rub_stretch"


def test_builtin_custom_actions_loaded():
    """验证刚安装的扒边探头与窗边晃腿 3 套动作已正确加载进运行时 ACTIONS。"""
    import os
    import pytest
    from petcore import consts as C, custom_actions as CA

    if not os.path.isdir(os.path.join(C.FRAME_ANIM_DIR, "perch_sit")):
        pytest.skip("sprites/anim/ 资产目录在干净 CI 环境中未入库")

    CA.reload_custom_actions(C.FRAME_ANIM_DIR, C.ACTIONS, C.ACTION_LABELS, C.ACTION_CATEGORY_LABELS)
    for name in (
        "edge_peek_right", "edge_peek_left", "perch_sit",
        "drink_milktea", "listen_headphones", "play_handheld", "blush_shy",
    ):
        assert name in C.ACTIONS
        assert isinstance(C.ACTIONS[name]["duration"], float)
    assert "perch_sit" in CA.slot_actions("perch")
    assert "listen_headphones" in CA.slot_actions("music")
    assert "blush_shy" in CA.slot_actions("head_pat")
    assert len(CA.custom_lines("edge_peek_right")) >= 1


def test_emotion_particle_lifecycle_and_cap():
    """验证情绪粒子发射、上限裁剪、向上飘动与到期自动回收。"""
    from petcore.pet.particles import EmotionParticleSystem, _MAX_PARTICLES

    ps = EmotionParticleSystem()
    ps.emit("heart", 100, 120, count=5)
    assert len(ps.particles) == 5
    y0 = ps.particles[0]["y"]
    assert ps.step(0.2) is True
    assert ps.particles[0]["y"] < y0  # 向上飘起

    # 超出上限自动裁剪
    ps.emit("note", 100, 120, count=50)
    assert len(ps.particles) <= _MAX_PARTICLES

    # 推进超过最大生命周期后全部回收
    for _ in range(20):
        ps.step(0.2)
    assert ps.particles == []


