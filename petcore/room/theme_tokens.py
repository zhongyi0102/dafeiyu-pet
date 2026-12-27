# -*- coding: utf-8 -*-
"""伴侣小屋 / 纸艺明信片 / 记忆本 的主题令牌（纯 Python，零 Qt 依赖）。

定义浅色与深色两套 RoomPalette，并提供按时间（昼 / 昏 / 夜）与天气（雨）
解析环境色板的 resolve_room_palette。所有颜色均为 #RRGGBB 字符串，
控件在绘制时用 QColor(...) 转换；动效只做位移、缩放、透明度与渐变光晕。
"""
from __future__ import annotations

from dataclasses import dataclass, replace


@dataclass(frozen=True)
class RoomPalette:
    """小屋 UI 的完整色彩令牌集合。"""

    dark: bool
    env_key: str  # day / dusk / night / rain
    # 环境（窗外天色）
    env_top: str
    env_mid: str
    env_bottom: str
    env_glow: str
    star_color: str
    rain_color: str
    ray_color: str
    # 室内（墙面 / 桌台 / 微景）
    wall_top: str
    wall_bottom: str
    desk_top: str
    desk_bottom: str
    desk_edge: str
    plant_leaf: str
    plant_pot: str
    frame_color: str
    # 纸艺明信片
    paper_card: str
    paper_card_edge: str
    paper_back: str
    paper_line: str
    paper_shadow: str
    stamp_color: str
    # 文字层级
    text_primary: str
    text_secondary: str
    text_tertiary: str
    text_on_accent: str
    # 强调与光晕
    accent: str
    accent_soft: str
    accent_text: str
    halo_color: str
    ripple_color: str
    glow_warm: str
    # 控件与浮层
    surface: str
    surface_alt: str
    chip_bg: str
    chip_active_bg: str
    chip_active_text: str
    divider: str
    overlay_bg: str
    overlay_border: str
    subtitle_bg: str
    subtitle_text: str
    danger: str
    danger_soft: str


_ENV_DAY = {
    "env_top": "#8FC5F2",
    "env_mid": "#C4E2F7",
    "env_bottom": "#FBE8C8",
    "env_glow": "#FFF3D6",
    "star_color": "#FFF7E0",
    "rain_color": "#DCEBF7",
    "ray_color": "#FFF4D9",
}

_ENV_DUSK = {
    "env_top": "#6E6BA8",
    "env_mid": "#D98C8E",
    "env_bottom": "#F8C58C",
    "env_glow": "#FFD9A8",
    "star_color": "#FFF1CC",
    "rain_color": "#D9D4EC",
    "ray_color": "#FFD8B0",
}

_ENV_NIGHT = {
    "env_top": "#141A33",
    "env_mid": "#243057",
    "env_bottom": "#3B3F6B",
    "env_glow": "#6C7BC4",
    "star_color": "#F4F1DE",
    "rain_color": "#9FB3D9",
    "ray_color": "#8E9CE0",
}

_ENV_RAIN = {
    "env_top": "#6B7C8F",
    "env_mid": "#93A6B8",
    "env_bottom": "#C3CED8",
    "env_glow": "#DDE7EE",
    "star_color": "#E8EEF3",
    "rain_color": "#EAF2F8",
    "ray_color": "#DCE6EE",
}

_LIGHT_BASE = RoomPalette(
    dark=False,
    env_key="day",
    env_top=_ENV_DAY["env_top"],
    env_mid=_ENV_DAY["env_mid"],
    env_bottom=_ENV_DAY["env_bottom"],
    env_glow=_ENV_DAY["env_glow"],
    star_color=_ENV_DAY["star_color"],
    rain_color=_ENV_DAY["rain_color"],
    ray_color=_ENV_DAY["ray_color"],
    wall_top="#FAF6EF",
    wall_bottom="#F0E7DA",
    desk_top="#E7C9A0",
    desk_bottom="#CFA678",
    desk_edge="#B78E62",
    plant_leaf="#7FB08A",
    plant_pot="#D59A7A",
    frame_color="#FFFFFF",
    paper_card="#FFFDF8",
    paper_card_edge="#EADFCF",
    paper_back="#F8F1E4",
    paper_line="#E3D6C2",
    paper_shadow="#B9A88F",
    stamp_color="#C77B6B",
    text_primary="#2C2823",
    text_secondary="#6B6258",
    text_tertiary="#9B9083",
    text_on_accent="#FFFFFF",
    accent="#C9644B",
    accent_soft="#F6DDD3",
    accent_text="#8E3F2E",
    halo_color="#FFD9B8",
    ripple_color="#FFE6CC",
    glow_warm="#FFE9C9",
    surface="#FFFBF5",
    surface_alt="#F4EDE2",
    chip_bg="#EFE6D8",
    chip_active_bg="#2C2823",
    chip_active_text="#FFFDF8",
    divider="#E5DACB",
    overlay_bg="#FFFDF8",
    overlay_border="#E7DCCC",
    subtitle_bg="#2C2823",
    subtitle_text="#FFFDF8",
    danger="#B44B3E",
    danger_soft="#F7E0DC",
)

_DARK_BASE = RoomPalette(
    dark=True,
    env_key="night",
    env_top=_ENV_NIGHT["env_top"],
    env_mid=_ENV_NIGHT["env_mid"],
    env_bottom=_ENV_NIGHT["env_bottom"],
    env_glow=_ENV_NIGHT["env_glow"],
    star_color=_ENV_NIGHT["star_color"],
    rain_color=_ENV_NIGHT["rain_color"],
    ray_color=_ENV_NIGHT["ray_color"],
    wall_top="#22212A",
    wall_bottom="#1A1A22",
    desk_top="#5A4636",
    desk_bottom="#3E3026",
    desk_edge="#6E5642",
    plant_leaf="#5E8C70",
    plant_pot="#8C6250",
    frame_color="#3A3844",
    paper_card="#2E2C35",
    paper_card_edge="#454250",
    paper_back="#282630",
    paper_line="#403D4A",
    paper_shadow="#0E0D12",
    stamp_color="#D89283",
    text_primary="#F2EEE6",
    text_secondary="#B9B2A6",
    text_tertiary="#857F75",
    text_on_accent="#1A1612",
    accent="#E58A6E",
    accent_soft="#4A3229",
    accent_text="#F2B49E",
    halo_color="#FFB98F",
    ripple_color="#FFC9A8",
    glow_warm="#FFB877",
    surface="#26242D",
    surface_alt="#2F2D37",
    chip_bg="#34323D",
    chip_active_bg="#F2EEE6",
    chip_active_text="#22212A",
    divider="#3C3A46",
    overlay_bg="#2B2933",
    overlay_border="#454250",
    subtitle_bg="#F2EEE6",
    subtitle_text="#22212A",
    danger="#E8806F",
    danger_soft="#4A2C29",
)


def env_key_for(hour: int, weather: str) -> str:
    """按小时与天气选出环境键：rain / day / dusk / night。"""
    w = str(weather or "").strip().lower()
    if "rain" in w or "雨" in str(weather or ""):
        return "rain"
    h = int(hour) % 24
    if 6 <= h < 17:
        return "day"
    if 17 <= h < 20:
        return "dusk"
    return "night"


def _env_for(key: str) -> dict[str, str]:
    if key == "rain":
        return _ENV_RAIN
    if key == "dusk":
        return _ENV_DUSK
    if key == "night":
        return _ENV_NIGHT
    return _ENV_DAY


def resolve_room_palette(dark: bool, hour: int, weather: str) -> RoomPalette:
    """解析小屋调色板：浅/深主题 + 昼/昏/夜/雨环境渐变。"""
    base = _DARK_BASE if dark else _LIGHT_BASE
    key = env_key_for(hour, weather)
    env = _env_for(key)
    return replace(base, env_key=key, **env)


def mood_gradient(mood: str, dark: bool) -> tuple[str, str]:
    """明信片正面的氛围纸纹渐变（起 / 止）。"""
    m = str(mood or "calm").strip().lower()
    table_light = {
        "warm": ("#FFF3DF", "#F9DCC0"),
        "calm": ("#F4F7F2", "#DCE8DD"),
        "playful": ("#FFF1F1", "#F8DDE4"),
        "sleepy": ("#EEF0FA", "#D9DDF2"),
        "rainy": ("#EEF3F7", "#D4E0EA"),
    }
    table_dark = {
        "warm": ("#3A2F28", "#4A3A2E"),
        "calm": ("#263230", "#2E3F3A"),
        "playful": ("#3A2A32", "#4A3240"),
        "sleepy": ("#2A2D3F", "#333A52"),
        "rainy": ("#28313A", "#323E4A"),
    }
    table = table_dark if dark else table_light
    return table.get(m, table["calm"])


def kind_label(kind: str) -> str:
    """明信片类型 → 中文标签。"""
    k = str(kind or "").strip().lower()
    if k in ("dream", "梦境"):
        return "梦境"
    if k in ("life_arc", "daily", "日常"):
        return "日常"
    if k in ("diary", "日记"):
        return "日记"
    return "手记"


def kind_filter_key(kind: str) -> str:
    """明信片类型 → 筛选键：diary / dream / life_arc。"""
    k = str(kind or "").strip().lower()
    if k in ("dream", "梦境"):
        return "dream"
    if k in ("life_arc", "daily", "日常"):
        return "life_arc"
    return "diary"
