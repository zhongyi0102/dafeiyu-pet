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
    from petcore.action_scheduler import ActionScheduler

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


def test_edge_dock_and_window_perch_geometry():
    """验证贴边半身躲藏/探头坐标与趴活动窗口顶栏计算（含全屏/窄窗自动退避）。"""
    from petcore.pet_interactions import (
        compute_edge_dock,
        compute_edge_target_x,
        compute_perch_target,
    )

    # 1) 贴边判定与坐标
    assert compute_edge_dock(4, 200, 0, 1920) == "left"
    assert compute_edge_dock(1715, 200, 0, 1920) == "right"
    assert compute_edge_dock(600, 200, 0, 1920) is None
    assert compute_edge_target_x("left", 200, 0, 1920, peeking=False) < 0
    assert compute_edge_target_x("left", 200, 0, 1920, peeking=True) == 0
    assert compute_edge_target_x("right", 200, 0, 1920, peeking=False) > 1920 - 200
    assert compute_edge_target_x("right", 200, 0, 1920, peeking=True) == 1920 - 200

    # 2) 正常普通窗口 → 落在顶边右偏位置
    pos = compute_perch_target((300, 260, 1400, 900), 200, 220, (0, 0, 1920, 1040))
    assert pos is not None
    tx, ty = pos
    assert tx == 1400 - 200 - 48
    assert ty == 260 - 220 + 18

    # 3) 最大化/全屏窗口或顶边空间不足 → 自动退避返回 None
    assert compute_perch_target((0, 0, 1920, 1040), 200, 220, (0, 0, 1920, 1040)) is None
    assert compute_perch_target((300, 20, 1200, 800), 200, 220, (0, 0, 1920, 1040)) is None
    assert compute_perch_target((300, 300, 450, 500), 200, 220, (0, 0, 1920, 1040)) is None


