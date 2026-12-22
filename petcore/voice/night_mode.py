# -*- coding: utf-8 -*-
"""night_mode.py — 自动深夜轻声模式（22:30–07:00）判定与音量柔化（纯 Python，无 Qt）。"""
from __future__ import annotations

import datetime

NIGHT_START_HM: tuple[int, int] = (22, 30)
NIGHT_END_HM: tuple[int, int] = (7, 0)
NIGHT_VOLUME_SCALE: float = 0.80
NIGHT_VOLUME_FLOOR: int = 18


def is_night_whisper_time(
    now: datetime.datetime | datetime.time | None = None,
    *,
    start_hm: tuple[int, int] = NIGHT_START_HM,
    end_hm: tuple[int, int] = NIGHT_END_HM,
) -> bool:
    """判断给定本地时间是否处于深夜轻声时段（默认 [22:30, 07:00)）。"""
    cur_dt = datetime.datetime.now() if now is None else now
    cur_min = int(cur_dt.hour) * 60 + int(cur_dt.minute)
    start_min = int(start_hm[0]) * 60 + int(start_hm[1])
    end_min = int(end_hm[0]) * 60 + int(end_hm[1])
    if start_min == end_min:
        return False
    if start_min > end_min:
        return cur_min >= start_min or cur_min < end_min
    return start_min <= cur_min < end_min


def _night_auto_enabled(cfg: dict | None) -> bool:
    if isinstance(cfg, dict) and cfg.get("night_whisper_auto", True) is False:
        return False
    return True


def select_polish_preset(
    cfg: dict | None = None,
    now: datetime.datetime | datetime.time | None = None,
) -> str:
    """按时段与配置返回母带润色预设名（'night_whisper' 或 'day'）。"""
    if _night_auto_enabled(cfg) and is_night_whisper_time(now):
        return "night_whisper"
    return "day"


def effective_voice_volume(
    volume: int,
    cfg: dict | None = None,
    now: datetime.datetime | datetime.time | None = None,
) -> int:
    """深夜轻声时段自动将外放音量柔化 20%（下限 18，静音 0 保持 0）。"""
    try:
        vol = int(round(float(volume)))
    except (TypeError, ValueError):
        vol = 80
    vol = max(0, min(100, vol))
    if vol == 0:
        return 0
    if _night_auto_enabled(cfg) and is_night_whisper_time(now):
        return max(NIGHT_VOLUME_FLOOR, min(100, int(round(vol * NIGHT_VOLUME_SCALE))))
    return vol
