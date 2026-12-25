# -*- coding: utf-8 -*-
"""cover_color.py — 从封面采样像素中挑出柔和氛围主色（零 Qt 纯逻辑）。"""
from __future__ import annotations

MIN_CHANNEL_SPAN = 24
MIN_SATURATION = 0.18
MIN_VALUE = 48
MAX_MIN_CHANNEL = 224
TARGET_VALUE = 0.62
TARGET_SATURATION = 0.55


def _candidate(raw):
    """把单个采样值规整为 (r, g, b)；非法输入返回 None。"""
    try:
        values = tuple(int(v) for v in tuple(raw)[:3])
    except (TypeError, ValueError):
        return None
    if len(values) != 3:
        return None
    return tuple(max(0, min(255, v)) for v in values)


def pick_ambient_rgb(samples):
    """从采样 RGB 列表挑出饱和度适中、明度柔和的主色；无合格样本返回 None。

    过滤近黑、近白与死灰，避免氛围微光过暗发闷或高亮刺眼。
    """
    best = None
    best_score = -1.0
    for raw in samples or ():
        rgb = _candidate(raw)
        if rgb is None:
            continue
        red, green, blue = rgb
        high, low = max(rgb), min(rgb)
        if high < MIN_VALUE or low > MAX_MIN_CHANNEL:
            continue
        span = high - low
        if span < MIN_CHANNEL_SPAN:
            continue
        saturation = span / high if high else 0.0
        if saturation < MIN_SATURATION:
            continue
        value = high / 255.0
        soft = 1.0 - abs(value - TARGET_VALUE)
        sat_fit = 1.0 - abs(min(saturation, 1.0) - TARGET_SATURATION)
        score = soft * 0.5 + sat_fit * 0.5
        if score > best_score:
            best_score = score
            best = rgb
    return best
