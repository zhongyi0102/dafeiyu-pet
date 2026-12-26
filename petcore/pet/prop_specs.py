# -*- coding: utf-8 -*-
"""全皮肤通用道具/场景前景层规格（纯逻辑，零 Qt 依赖）。

把 90+ 帧动作名归并为 10 类通用道具/场景类型，并给出周期动画相位，
供渲染层 ``prop_overlay`` 统一绘制（非默认皮肤缺专属帧时的视觉增强）。
"""
from __future__ import annotations

import math

_FALLBACK_PERIOD = 1.6

# 精确动作名 → 道具类型
_EXACT_KINDS = {
    # 堆雪人：雪人 + 飘雪
    "fx_winter": "snowman",
    # 烟花绽放
    "fx_firework": "firework",
    "fx_newyear2": "firework",
    # 节日光环与彩星
    "fx_dragon": "festival",
    "fx_midautumn": "festival",
    "fx_river": "festival",
    "fx_chrysanth": "festival",
    "fx_halloween": "festival",
    "fx_xmas": "festival",
    # 珍珠奶茶杯 + 热气
    "drink_milktea": "milktea",
    "eat_water": "milktea",
    "idle_water": "milktea",
    # 小蛋糕 / 美食托盘 + 香气
    "idle_snack": "snack",
    # 炫彩律动音符 + 耳机光环
    "listen_headphones": "music",
    "idle_music": "music",
    "idle_dance": "music",
    "idle_hum": "music",
    "idle_flute": "music",
    # 发光小掌机
    "play_handheld": "handheld",
    "idle_play": "handheld",
    # 悬浮小屏幕 + 代码光条
    "work_think": "coding",
    "work_busy": "coding",
    "idle_code": "coding",
    "idle_record": "coding",
    # 柔和飘起 Zzz 气泡
    "idle_yawn": "sleep",
    "idle_sleep": "sleep",
    "idle_lie": "sleep",
    "idle_rubeye": "sleep",
    # 脸颊粉红光晕 + 小爱心 / 傲娇井字
    "blush_shy": "blush",
    "shy": "blush",
    "idle_shy2": "blush",
    "tsundere": "blush",
}

# 无道具动作：待机呼吸与空名不绘制前景层
_NO_KIND = frozenset(("idle_breath",))

# 前缀兜底：未命中的动作按前缀归类
_PREFIX_KINDS = (
    ("eat_", "snack"),
    ("drink_", "milktea"),
    ("bal_", "festival"),
    ("fx_", "festival"),
    ("work_", "coding"),
    ("perch_", "festival"),
    ("idle_", "festival"),
    ("edge_", "festival"),
)

# 具名兜底：常用基础动作
_NAMED_KINDS = {
    "happy_jump": "festival",
    "hop": "festival",
    "wave": "festival",
    "walk": "festival",
    "drag": "festival",
    "tickle": "blush",
}

# 其余任意非空动作名的最终兜底类别
_DEFAULT_KIND = "festival"

PROP_KINDS = (
    "snowman", "firework", "festival", "milktea", "snack",
    "music", "handheld", "coding", "sleep", "blush",
)


def resolve_prop_kind(action_name: str) -> str:
    """把动作名映射为通用道具/场景类型；仅 idle_breath/空名返回空串。"""
    name = str(action_name or "").strip()
    if not name or name in _NO_KIND:
        return ""
    hit = _EXACT_KINDS.get(name)
    if hit:
        return hit
    for prefix, kind in _PREFIX_KINDS:
        if name.startswith(prefix):
            return kind
    return _NAMED_KINDS.get(name, _DEFAULT_KIND)


def compute_prop_phase(elapsed: float, duration: float) -> float:
    """返回 [0.0, 1.0] 的周期动画相位（动作时长内循环，异常输入安全兜底）。"""
    try:
        e = abs(float(elapsed))
    except (TypeError, ValueError):
        e = 0.0
    try:
        d = float(duration)
    except (TypeError, ValueError):
        d = 0.0
    period = d if (math.isfinite(d) and d > 0.05) else _FALLBACK_PERIOD
    if not math.isfinite(e):
        e = 0.0
    return max(0.0, min(1.0, (e % period) / period))
