# -*- coding: utf-8 -*-
"""solar_terms.py — 纯 Python 二十四节气实时计算与四季意境映射（零 Qt）。

采用寿星公式（1900–2100 精确到日）计算公历日期所属的二十四节气、
四季键（spring / summer / autumn / winter）、明信片节气邮戳文案、
伴侣小屋粒子类型与节气微语。纯标准库，无外部依赖。
"""
from __future__ import annotations

import datetime
from dataclasses import dataclass

# 24 节气按公历月份顺序排列（每公历月 2 个节气：月初节气 + 月中节气）
# (名称, 21世纪常数C, 季节键, 季节中文, 邮戳短标, 粒子类型, 主题色, 节气小语)
_TERMS_SPEC: tuple[tuple[str, float, str, str, str, str, str, str], ...] = (
    ("小寒", 5.4055, "winter", "冬", "小寒 · 映雪", "snow", "#5B84B1", "天寒地冻，手边留一杯热可可"),
    ("大寒", 20.12, "winter", "冬", "大寒 · 围炉", "snow", "#4E74A3", "岁末最冷的日子，屋里灯光最暖"),
    ("立春", 3.87, "spring", "春", "立春 · 萌芽", "petals", "#E08E9D", "东风解冻，窗外的枝头悄悄发芽了"),
    ("雨水", 18.73, "spring", "春", "雨水 · 润物", "petals", "#7AA899", "细雨润窗，空气里有泥土的清香"),
    ("惊蛰", 5.63, "spring", "春", "惊蛰 · 春雷", "petals", "#82B366", "春雷轻响，小世界都醒过来了"),
    ("春分", 20.646, "spring", "春", "春分 · 樱柳", "petals", "#E598A8", "昼夜均分，粉樱和纸鸢都在风里"),
    ("清明", 4.81, "spring", "春", "清明 · 纸鸢", "petals", "#6FAF8E", "天朗气清，适合把窗推开透透气"),
    ("谷雨", 20.1, "spring", "春", "谷雨 · 惜春", "petals", "#7EB693", "雨生百谷，煮一盏新茶留住春天"),
    ("立夏", 5.52, "summer", "夏", "立夏 · 初晴", "fireflies", "#54A4C9", "微风渐暖，窗外绿意一下子浓起来"),
    ("小满", 21.04, "summer", "夏", "小满 · 盈枝", "fireflies", "#5CA98E", "小得盈满，一切刚刚好"),
    ("芒种", 5.678, "summer", "夏", "芒种 · 听蝉", "fireflies", "#4D9E9E", "栀子飘香，远处隐约听见夏蝉"),
    ("夏至", 21.37, "summer", "夏", "夏至 · 荷风", "fireflies", "#4A90D9", "白昼最长，风铃摇着冰镇气泡水"),
    ("小暑", 7.108, "summer", "夏", "小暑 · 摇扇", "fireflies", "#51A3C4", "暑气渐起，把西瓜放进清凉水盆里"),
    ("大暑", 22.83, "summer", "夏", "大暑 · 流萤", "fireflies", "#4D8EC4", "盛夏热烈，傍晚风里会有萤火微光"),
    ("立秋", 7.5, "autumn", "秋", "立秋 · 梧桐", "leaves", "#D48A4E", "一叶知秋，晚风悄悄带了点凉意"),
    ("处暑", 23.13, "autumn", "秋", "处暑 · 云高", "leaves", "#CE844B", "暑气散去，傍晚的云显得又高又轻"),
    ("白露", 7.646, "autumn", "秋", "白露 · 清晨", "leaves", "#C98D59", "清晨微凉，记得多添一件薄外套"),
    ("秋分", 23.042, "autumn", "秋", "秋分 · 枫夕", "leaves", "#D97B43", "丹桂飘香，整扇窗都染上蜜糖晚霞"),
    ("寒露", 8.318, "autumn", "秋", "寒露 · 桂茶", "leaves", "#C8733B", "露重风轻，捧一杯热桂花茶正合适"),
    ("霜降", 23.438, "autumn", "秋", "霜降 · 红柿", "leaves", "#C4633B", "枫叶最红的时候，桌角摆着甜柿子"),
    ("立冬", 7.438, "winter", "冬", "立冬 · 添衣", "snow", "#6689B0", "冬天悄悄落座，先把小台灯点亮吧"),
    ("小雪", 22.36, "winter", "冬", "小雪 · 初寒", "snow", "#5E86B5", "天边浮着雪意，屋里暖洋洋的"),
    ("大雪", 7.18, "winter", "冬", "大雪 · 映梅", "snow", "#547EB0", "雪落松枝，红梅在冷空气里静静开着"),
    ("冬至", 21.94, "winter", "冬", "冬至 · 瑞雪", "snow", "#4E78AB", "冬至夜最长，还好这盏暖灯一直亮着"),
)

_SEASON_REPRESENTATIVE: dict[str, str] = {
    "spring": "春分",
    "summer": "夏至",
    "autumn": "秋分",
    "winter": "冬至",
}

_SEASON_LABELS: dict[str, str] = {
    "auto": "自动",
    "spring": "春",
    "summer": "夏",
    "autumn": "秋",
    "winter": "冬",
}

VALID_SEASONS: tuple[str, ...] = ("spring", "summer", "autumn", "winter")
VALID_SEASON_MODES: tuple[str, ...] = ("auto", "spring", "summer", "autumn", "winter")


@dataclass(frozen=True)
class SolarTermInfo:
    name: str
    season: str
    season_cn: str
    stamp_label: str
    particle_kind: str
    accent_hex: str
    poetic_cue: str


def _term_day(year: int, term_idx: int) -> int:
    """寿星公式计算 2000–2099（兼容 1900–2100）某年某节气的公历日。"""
    y = year % 100
    c = _TERMS_SPEC[term_idx][1]
    leap = (y - 1) // 4 if term_idx < 4 else y // 4
    day = int(y * 0.2422 + c) - leap
    if year < 2000:
        day += 1
    return max(1, min(31, day))


def _coerce_date(value) -> datetime.date:
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, (int, float)) and value > 0:
        try:
            return datetime.date.fromtimestamp(float(value))
        except (OSError, OverflowError, ValueError):
            return datetime.date.today()
    s = str(value or "").strip()
    if len(s) >= 10:
        try:
            return datetime.date(int(s[0:4]), int(s[5:7]), int(s[8:10]))
        except ValueError:
            pass
    return datetime.date.today()


def _info_from_index(idx: int) -> SolarTermInfo:
    spec = _TERMS_SPEC[idx % 24]
    return SolarTermInfo(
        name=spec[0],
        season=spec[2],
        season_cn=spec[3],
        stamp_label=spec[4],
        particle_kind=spec[5],
        accent_hex=spec[6],
        poetic_cue=spec[7],
    )


def resolve_solar_term(date_like=None) -> SolarTermInfo:
    """解析任意日期（date / datetime / YYYY-MM-DD / timestamp）所属二十四节气。"""
    d = _coerce_date(date_like)
    m = d.month
    first_idx = (m - 1) * 2
    second_idx = first_idx + 1
    d1 = _term_day(d.year, first_idx)
    d2 = _term_day(d.year, second_idx)
    if d.day >= d2:
        return _info_from_index(second_idx)
    if d.day >= d1:
        return _info_from_index(first_idx)
    return _info_from_index((first_idx - 1) % 24)


def season_for_date(date_like=None) -> str:
    """按二十四节气归属返回四季键：spring / summer / autumn / winter。"""
    return resolve_solar_term(date_like).season


def normalize_season_mode(mode: str | None) -> str:
    val = str(mode or "auto").strip().lower()
    return val if val in VALID_SEASON_MODES else "auto"


def season_mode_label(mode: str | None) -> str:
    return _SEASON_LABELS.get(normalize_season_mode(mode), "自动")


def solar_term_for_season(season: str | None, date_like=None) -> SolarTermInfo:
    """若 season 为 auto 或空，按真实日期算当日节气；否则返回该季代表节气（春分/夏至/秋分/冬至）。"""
    norm = normalize_season_mode(season)
    if norm == "auto":
        return resolve_solar_term(date_like)
    rep = _SEASON_REPRESENTATIVE[norm]
    for idx, spec in enumerate(_TERMS_SPEC):
        if spec[0] == rep:
            return _info_from_index(idx)
    return resolve_solar_term(date_like)


__all__ = [
    "SolarTermInfo",
    "VALID_SEASONS",
    "VALID_SEASON_MODES",
    "normalize_season_mode",
    "resolve_solar_term",
    "season_for_date",
    "season_mode_label",
    "solar_term_for_season",
]
