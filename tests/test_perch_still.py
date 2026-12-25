# -*- coding: utf-8 -*-
"""Wave 8 阶段 1：「原地待着 × 趴在窗口上」锁窗静陪 + 三重防挡视线 隔离单测。"""

from __future__ import annotations

import ast
import os
from pathlib import Path

from petcore.pet import perch as perch_mod
from petcore.pet.perch_still import (
    apply_still_perch_visuals,
    compute_anti_occlude_opacity,
    compute_cursor_dodge_target,
    is_still_perch_active,
    restore_still_perch_opacity,
)
from petcore.pet.window import PetWindow


def _isolate_env(monkeypatch, tmp_path):
    app_dir = str(tmp_path / "app")
    os.makedirs(app_dir, exist_ok=True)
    monkeypatch.setenv("DFY_APP_DIR", app_dir)
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    assert os.environ["DFY_APP_DIR"] == app_dir
    assert os.environ["DFY_TEST_MODE"] == "1"
    return app_dir


class _DummyTimer:
    def __init__(self):
        self.active = False

    def isActive(self):
        return self.active

    def start(self):
        self.active = True

    def stop(self):
        self.active = False


class _DummyApp:
    def __init__(self):
        self.cfg = {"pet_perch_enabled": True}
        self.pets = []
        self.saved = []

    def save_cfg(self):
        self.saved.append(dict(self.cfg))

    def save_pet_changes(self, pet_id, fields):
        self.saved.append((pet_id, dict(fields)))
        return True

    def screen_avoid_enabled(self):
        return False


class _StubPet:
    """无 Qt 弹窗的轻量桌宠桩对象，用于验证静陪协调与接线。"""

    def __init__(
        self,
        *,
        mode: str = "still",
        perch_on: bool = True,
        pos: tuple[int, int] = (1700, 120),
        size: tuple[int, int] = (160, 220),
    ):
        self.app = _DummyApp()
        self.pet_id = "main"
        self.pet = {"perch_enabled": perch_on, "mode": mode}
        self.mode = mode
        self._perch_on = perch_on
        self._x, self._y = pos
        self._w, self._h = size
        self._opacity = 1.0
        self.opacity_calls: list[float] = []
        self.t = 40  # 2.0s
        self.bubble_text = ""
        self.bubble_until = 0.0
        self.remind_text = ""
        self.remind_alpha = 0.0
        self.proactive_unread_count = 0
        self.dragging = False
        self._dragging_physics = False
        self._stroke = None
        self._interacting = False
        self._perch_timer = _DummyTimer()
        self._perch_active = perch_on
        self._perch_target = pos
        self._perch_fx = float(pos[0])
        self._perch_fy = float(pos[1])
        self._perch_manual_hold_rect = None
        self.body = None
        self.target = None
        self.dir = "down"
        self.facing = 1
        self.prev_key = None
        self.cross_t = 0.0
        self.chain_action = "idle_breath"
        self.said: list[str] = []
        self.updates = 0

    def perch_enabled(self) -> bool:
        return bool(self._perch_on)

    def x(self) -> int:
        return self._x

    def y(self) -> int:
        return self._y

    def width(self) -> int:
        return self._w

    def height(self) -> int:
        return self._h

    def isVisible(self) -> bool:
        return True

    def windowOpacity(self) -> float:
        return self._opacity

    def setWindowOpacity(self, val: float) -> None:
        self._opacity = float(val)
        self.opacity_calls.append(float(val))

    def say(self, text: str) -> None:
        self.said.append(text)

    def update(self) -> None:
        self.updates += 1

    def _save_perch_fields(self, fields: dict) -> None:
        self.pet.update(fields)
        if "perch_enabled" in fields:
            self._perch_on = bool(fields["perch_enabled"])

    def _is_physics_busy(self, body) -> bool:
        return perch_mod._is_physics_busy(body)


def test_perch_still_module_is_pure_python_no_qt():
    src = Path("petcore/pet/perch_still.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith(("PySide6", "PyQt5", "PyQt6"))
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert not mod.startswith(("PySide6", "PyQt5", "PyQt6"))


def test_is_still_perch_active_states(monkeypatch, tmp_path):
    _isolate_env(monkeypatch, tmp_path)
    assert is_still_perch_active(_StubPet(mode="still", perch_on=True)) is True
    assert is_still_perch_active(_StubPet(mode="wander", perch_on=True)) is False
    assert is_still_perch_active(_StubPet(mode="still", perch_on=False)) is False
    assert is_still_perch_active(None) is False

    class _BrokenPet:
        mode = "still"

        def perch_enabled(self):
            raise RuntimeError("boom")

    assert is_still_perch_active(_BrokenPet()) is False


def test_compute_anti_occlude_opacity_rules(monkeypatch, tmp_path):
    _isolate_env(monkeypatch, tmp_path)
    assert compute_anti_occlude_opacity(True, True) == 0.60
    assert compute_anti_occlude_opacity(True, True, ghost_opacity=0.10) == 0.35
    assert compute_anti_occlude_opacity(True, True, ghost_opacity=0.98) == 0.90
    assert compute_anti_occlude_opacity(True, True, ghost_opacity=float("nan")) == 0.60

    # 冒泡、未读留痕、拖拽、互动、非最大化贴边、非 still+perch 一律恢复 1.0
    assert compute_anti_occlude_opacity(True, True, bubble_visible=True) == 1.0
    assert compute_anti_occlude_opacity(True, True, has_unread=True) == 1.0
    assert compute_anti_occlude_opacity(True, True, dragging=True) == 1.0
    assert compute_anti_occlude_opacity(True, True, interacting=True) == 1.0
    assert compute_anti_occlude_opacity(True, False) == 1.0
    assert compute_anti_occlude_opacity(False, True) == 1.0


def test_compute_cursor_dodge_target_directions_clamp_and_hysteresis(monkeypatch, tmp_path):
    _isolate_env(monkeypatch, tmp_path)
    screen = (0, 0, 1920, 1080)

    # 1. 鼠标在警戒区外不动
    anchor = (800, 100)
    pet_rect = (800, 100, 160, 200)
    tx, ty, dodging = compute_cursor_dodge_target(
        pet_rect, anchor, (400, 500), "top", screen, dodge_margin=26, dodge_shift=110
    )
    assert (tx, ty, dodging) == (800, 100, False)

    # 2. top 边：鼠标从右侧靠近 -> 向左让位
    nx, ny, dodging = compute_cursor_dodge_target(
        pet_rect, anchor, (940, 180), "top", screen, dodge_margin=26, dodge_shift=110
    )
    assert dodging is True
    assert nx < anchor[0] and ny == anchor[1]
    assert screen[0] <= nx <= screen[2] - pet_rect[2]

    # 3. 迟滞回差防抖动：已避让后，鼠标退到 dodge_margin(26) 外但仍在 dodge_margin+18(44) 内，保持避让
    dodged_rect = (nx, ny, 160, 200)
    stay_x, stay_y, still_dodging = compute_cursor_dodge_target(
        dodged_rect, anchor, (anchor[0] + 160 + 34, 180), "top", screen, dodge_margin=26, dodge_shift=110
    )
    assert still_dodging is True
    assert (stay_x, stay_y) == (nx, ny)

    # 4. 彻底离开回差区（> 44px）后柔和归位
    back_x, back_y, back_dodging = compute_cursor_dodge_target(
        dodged_rect, anchor, (anchor[0] + 160 + 60, 180), "top", screen, dodge_margin=26, dodge_shift=110
    )
    assert (back_x, back_y, back_dodging) == (anchor[0], anchor[1], False)

    # 5. right 边：优先沿垂直 Y 远离，严格不越屏
    r_anchor = (1760, 400)
    r_rect = (1760, 400, 160, 200)
    rx, ry, r_dodging = compute_cursor_dodge_target(
        r_rect, r_anchor, (1820, 560), "right", screen, dodge_margin=26, dodge_shift=110
    )
    assert r_dodging is True
    assert rx == r_anchor[0] and ry < r_anchor[1]
    assert screen[1] <= ry <= screen[3] - r_rect[3]

    # 6. 垂直空间不足时自动退化为水平方向远离，且严格夹紧在 screen_rect 内
    tight_screen = (0, 0, 1920, 220)
    t_anchor = (1760, 10)
    t_rect = (1760, 10, 160, 200)
    fx, fy, f_dodging = compute_cursor_dodge_target(
        t_rect, t_anchor, (1860, 100), "right", tight_screen, dodge_margin=26, dodge_shift=110
    )
    assert f_dodging is True
    assert fx < t_anchor[0]
    assert tight_screen[0] <= fx <= tight_screen[2] - t_rect[2]
    assert tight_screen[1] <= fy <= tight_screen[3] - t_rect[3]

    # 7. enabled=False 时绝不让位
    assert compute_cursor_dodge_target(
        pet_rect, anchor, (880, 180), "top", screen, enabled=False
    ) == (anchor[0], anchor[1], False)


def test_unread_and_bubble_block_cursor_dodge_and_restore_opacity(monkeypatch, tmp_path):
    _isolate_env(monkeypatch, tmp_path)
    screen = (0, 0, 1920, 1080)
    pet = _StubPet(mode="still", perch_on=True, pos=(1720, 120))

    # 正常静陪 + 最大化贴边 + 鼠标靠近 -> 半透明 0.60 且触发沿边让位
    res = apply_still_perch_visuals(
        pet,
        is_maximized_overlap=True,
        cursor_pos=(1780, 200),
        screen_rect=screen,
        side="corner",
        anchor_pos=(1720, 120),
    )
    assert res["active"] is True
    assert res["opacity"] == 0.60
    assert res["ghost"] is True
    assert res["dodging"] is True
    assert pet._still_perch_ghost is True
    assert pet.windowOpacity() == 0.60

    # 有未读留痕时 -> 不让位且恢复 1.0，方便点击未读角标
    pet.proactive_unread_count = 1
    res_unread = apply_still_perch_visuals(
        pet,
        is_maximized_overlap=True,
        cursor_pos=(1780, 200),
        screen_rect=screen,
        side="corner",
        anchor_pos=(1720, 120),
    )
    assert res_unread["dodging"] is False
    assert res_unread["blocked_reason"] == "unread"
    assert res_unread["opacity"] == 1.0
    assert pet._still_perch_ghost is False
    assert pet.windowOpacity() == 1.0

    # 冒泡期 -> 同样不让位且保持 1.0，方便点击气泡
    pet.proactive_unread_count = 0
    pet.bubble_text = "刚看到一条消息～"
    pet.bubble_until = 10.0  # pet.t * 0.05 == 2.0 < 10.0
    res_bubble = apply_still_perch_visuals(
        pet,
        is_maximized_overlap=True,
        cursor_pos=(1780, 200),
        screen_rect=screen,
        side="corner",
        anchor_pos=(1720, 120),
    )
    assert res_bubble["dodging"] is False
    assert res_bubble["blocked_reason"] == "bubble"
    assert res_bubble["opacity"] == 1.0
    assert pet.windowOpacity() == 1.0


def test_apply_still_perch_visuals_opacity_throttle_and_exception_isolation(monkeypatch, tmp_path):
    _isolate_env(monkeypatch, tmp_path)
    pet = _StubPet(mode="still", perch_on=True)
    # 首次从 1.0 -> 0.60 会写入一次
    r1 = apply_still_perch_visuals(pet, is_maximized_overlap=True)
    assert r1["opacity_changed"] is True
    assert len(pet.opacity_calls) == 1
    # 再次调用目标仍是 0.60（差值 < 0.02）不重复调 setWindowOpacity
    r2 = apply_still_perch_visuals(pet, is_maximized_overlap=True)
    assert r2["opacity_changed"] is False
    assert len(pet.opacity_calls) == 1

    # 异常隔离：坏对象调用不崩溃
    class _ExplodingPet:
        mode = "still"

        def perch_enabled(self):
            return True

        def setWindowOpacity(self, _v):
            raise RuntimeError("qt dead")

        def x(self):
            raise RuntimeError("no x")

    res_bad = apply_still_perch_visuals(
        _ExplodingPet(),
        is_maximized_overlap=True,
        cursor_pos=(10, 10),
        screen_rect=(0, 0, 1920, 1080),
    )
    assert isinstance(res_bad, dict)
    assert res_bad["dodging"] is False


def test_perch_disable_and_mode_switch_restore_opacity(monkeypatch, tmp_path):
    _isolate_env(monkeypatch, tmp_path)
    pet = _StubPet(mode="still", perch_on=True)
    apply_still_perch_visuals(pet, is_maximized_overlap=True)
    assert pet.windowOpacity() == 0.60
    assert pet._still_perch_ghost is True

    # 关闭趴在窗口上 -> 必须恢复不透明 1.0
    perch_mod.set_perch_enabled(pet, False)
    assert pet.windowOpacity() == 1.0
    assert pet._still_perch_ghost is False

    # 重新半透明后，通过 PetWindow.set_mode 切离 still -> 必须恢复不透明 1.0
    pet._perch_on = True
    apply_still_perch_visuals(pet, is_maximized_overlap=True)
    assert pet.windowOpacity() == 0.60
    assert PetWindow.set_mode(pet, "wander") is True
    assert pet.windowOpacity() == 1.0
    assert pet._still_perch_ghost is False

    # 前台窗口为空（切到桌面/小弹窗/最小化）时，原地稳稳待着不动且不残留半透明
    pet.mode = "still"
    pet._perch_on = True
    apply_still_perch_visuals(pet, is_maximized_overlap=True)
    pet._perch_target = (1700, 120)
    pet._foreground_win_rect = lambda: None
    perch_mod._tick_perch(pet)
    assert pet._perch_target == (1700, 120)
    assert pet.windowOpacity() == 1.0
    assert pet._still_perch_ghost is False

    # restore_still_perch_opacity 幂等安全
    restore_still_perch_opacity(None)
