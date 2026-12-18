# -*- coding: utf-8 -*-
"""test_data_loader.py — 外置静态 JSON 数据加载与类型还原回归测试。"""
import pytest

from petcore import consts as C
from petcore import data_loader as DL
from petcore import persona_lines as PL


@pytest.mark.parametrize("fname", [
    "themes.json",
    "lines.json",
    "actions.json",
    "persona_pools.json",
    "consts_presets.json",
])
def test_json_files_load_and_cache(fname):
    DL.clear_cache()
    d1 = DL.load_json(fname)
    d2 = DL.load_json(fname)
    assert isinstance(d1, dict) and len(d1) > 0
    assert d1 is d2


def test_tuple_types_preserved_after_externalization():
    # consts_actions tuple 还原
    assert isinstance(C.MOOD_ACTIONS, tuple) and len(C.MOOD_ACTIONS) >= 8
    assert isinstance(C.MOOD_ACTIONS[0], tuple)
    assert isinstance(C.MOOD_ACTIONS[0][1], tuple)
    assert all(isinstance(v, tuple) for v in C.WORK_STATES.values())
    assert all(isinstance(x, tuple) for x in C.TIME_SLOTS)
    assert all(isinstance(v, tuple) for v in C.TIME_SLOT_ALIAS.values())
    assert isinstance(C.SEASONAL_EFFECTS["snow"]["trigger"], tuple)
    # consts tuple 还原
    assert all(isinstance(v, tuple) for v in C.VISION_KNOWN_MODELS.values())
    assert isinstance(C.VISION_SYSTEM_DEFAULTS_HISTORY, tuple)
    assert len(C.VISION_SYSTEM_DEFAULTS_HISTORY) >= 5
    # 核心字典与台词非空
    assert "idle_breath" in C.ACTIONS
    assert "window" in C.CHAT_THEME_LIGHT and "window" in C.CHAT_THEME_DARK
    assert "WATER_LINES" in C.NEUTRAL_POOLS
    assert "WATER_LINES" in PL.POOL_HINTS
    assert "{persona}" in PL.GEN_PROMPT
    assert "reminders" in C.FEATURES
