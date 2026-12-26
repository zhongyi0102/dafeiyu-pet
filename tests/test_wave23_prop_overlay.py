# -*- coding: utf-8 -*-
"""Wave 23：全皮肤通用道具/场景前景层规格与离屏绘制回归。"""
from __future__ import annotations

import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from petcore.pet.prop_overlay import draw_action_prop_overlay  # noqa: E402
from petcore.pet.prop_specs import (  # noqa: E402
    PROP_KINDS, compute_prop_phase, resolve_prop_kind,
)

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 10 类道具各取一个代表动作
_KIND_ACTIONS = {
    "snowman": "fx_winter",
    "firework": "fx_firework",
    "festival": "fx_dragon",
    "milktea": "drink_milktea",
    "snack": "idle_snack",
    "music": "idle_music",
    "handheld": "play_handheld",
    "coding": "work_think",
    "sleep": "idle_sleep",
    "blush": "blush_shy",
}


def test_resolve_prop_kind_covers_all_ten_kinds():
    """10 类道具均能由动作名解析出来，且结果都在 PROP_KINDS 内。"""
    assert set(_KIND_ACTIONS) == set(PROP_KINDS)
    for kind, act in _KIND_ACTIONS.items():
        assert resolve_prop_kind(act) == kind, act


def test_resolve_prop_kind_prefix_and_named_fallbacks():
    """前缀兜底与具名兜底覆盖常见动作。"""
    assert resolve_prop_kind("eat_cake") == "snack"
    assert resolve_prop_kind("drink_milktea") == "milktea"
    for act in ("bal_empty", "bal_full", "bal_good", "bal_low", "bal_ok",
                "bal_zero"):
        assert resolve_prop_kind(act) == "festival", act
    assert resolve_prop_kind("fx_newyear2") == "firework"
    assert resolve_prop_kind("work_err") == "coding"
    assert resolve_prop_kind("work_wait") == "coding"
    assert resolve_prop_kind("perch_sit") == "festival"
    for act in ("idle_look", "idle_run", "idle_tail", "edge_peek_left",
                "happy_jump", "hop", "wave", "walk", "drag"):
        assert resolve_prop_kind(act) == "festival", act
    assert resolve_prop_kind("tickle") == "blush"


def test_resolve_prop_kind_default_and_empty():
    """未知动作落到 festival 兜底；仅 idle_breath 与空串返回空串。"""
    assert resolve_prop_kind("some_unknown_action") == "festival"
    assert resolve_prop_kind("idle_breath") == ""
    assert resolve_prop_kind("") == ""
    assert resolve_prop_kind("   ") == ""
    assert resolve_prop_kind(None) == ""


def test_all_real_actions_have_prop_kind():
    """actions.json 中 90+ 动作除 idle_breath 外全部有明确 prop_kind。"""
    with open(os.path.join(BASE, "assets", "data", "actions.json"),
              encoding="utf-8") as fh:
        data = json.load(fh)
    names = set(data.get("ACTIONS", {})) | set(data.get("CLICK_RESPONSES", {}))
    assert len(names) >= 90
    missing = []
    for name in sorted(names):
        kind = resolve_prop_kind(name)
        if name == "idle_breath":
            assert kind == ""
        elif kind not in PROP_KINDS:
            missing.append(name)
    assert missing == []


def test_draw_action_prop_overlay_paints_all_ten_kinds():
    """离屏 QPixmap 绘制 10 类道具：返回 True 且有非透明像素。"""
    from tests.conftest import get_qapp
    from PySide6.QtGui import QColor, QImage, QPainter, QPixmap

    get_qapp()
    for kind, act in _KIND_ACTIONS.items():
        pix = QPixmap(220, 220)
        pix.fill(QColor(0, 0, 0, 0))
        painter = QPainter(pix)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            ok = draw_action_prop_overlay(
                painter, action_name=act, pet_rect=(40.0, 40.0, 140.0, 140.0),
                elapsed=0.4, duration=1.6, facing=1)
        finally:
            painter.end()
        assert ok is True, kind
        img = pix.toImage().convertToFormat(QImage.Format.Format_ARGB32)
        raw = bytes(img.constBits())
        painted = sum(1 for i in range(3, len(raw), 4) if raw[i] > 0)
        assert painted > 0, "kind=%s 未绘制任何像素" % kind


def test_draw_action_prop_overlay_returns_false_without_prop():
    """无道具动作、空动作名与非法矩形返回 False。"""
    from tests.conftest import get_qapp
    from PySide6.QtGui import QPainter, QPixmap

    get_qapp()
    pix = QPixmap(64, 64)
    painter = QPainter(pix)
    try:
        assert draw_action_prop_overlay(
            painter, action_name="idle_breath",
            pet_rect=(0, 0, 64, 64), elapsed=0.0, duration=1.0) is False
        assert draw_action_prop_overlay(
            painter, action_name="",
            pet_rect=(0, 0, 64, 64), elapsed=0.0, duration=1.0) is False
        assert draw_action_prop_overlay(
            painter, action_name="fx_dragon",
            pet_rect=(0, 0), elapsed=0.0, duration=1.0) is False
        assert draw_action_prop_overlay(
            None, action_name="fx_dragon",
            pet_rect=(0, 0, 64, 64), elapsed=0.0, duration=1.0) is False
    finally:
        painter.end()


def test_compute_prop_phase_bounds_and_invalid_inputs():
    """相位计算始终落在 [0, 1]，异常输入不抛错。"""
    for e, d in ((0.0, 1.6), (0.8, 1.6), (5.0, 0.0), (None, None),
                 (float("nan"), float("inf"))):
        ph = compute_prop_phase(e, d)
        assert 0.0 <= ph <= 1.0
