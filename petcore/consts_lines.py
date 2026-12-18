# -*- coding: utf-8 -*-
"""主动关心、记忆回访、好感度、中性台词池、触摸与节日台词常量（数据外置至 assets/data/lines.json）。"""
from petcore.consts import WATER_LINES, STAND_LINES, EYES_LINES, TODO_LINES
from petcore.data_loader import load_json as _load_json

_LINES_DATA = _load_json("lines.json")

# ===== 主动关心引擎 =====
CARE_KINDS = _LINES_DATA["CARE_KINDS"]

DAILY_MAX_FACTOR = 0.85       # 用到理论次数的 85%
DAILY_MAX_MIN = 3             # 下限，太少等于关掉
DAILY_MAX_CAP = 40            # 上限，避免间隔设很小导致离谱值


def _dnd_hours(dnd):
    """免打扰时长（小时）。跨午夜正确处理。"""
    try:
        st = str((dnd or {}).get("start") or "22:00")
        en = str((dnd or {}).get("end") or "08:00")
        sh, sm = [int(x) for x in st.split(":")]
        eh, em = [int(x) for x in en.split(":")]
        a = sh * 60 + sm
        b = eh * 60 + em
        mins = (b - a) % (24 * 60)
        return mins / 60.0
    except Exception:
        return 10.0        # 默认按 10 小时算


def calc_daily_max(kind, interval_min, dnd=None, dnd_enabled=True):
    """按可用时长与间隔算某类的每日上限（方案 B）。"""
    try:
        if kind in CARE_EXEMPT_KINDS:
            return 0
        iv = max(1.0, float(interval_min or 45))
        avail_h = 24.0 - (_dnd_hours(dnd) if dnd_enabled else 0.0)
        avail_h = max(1.0, avail_h)
        theory = (avail_h * 60.0) / iv
        n = int(round(theory * DAILY_MAX_FACTOR))
        return max(DAILY_MAX_MIN, min(DAILY_MAX_CAP, n))
    except Exception:
        return int((CARE_KINDS.get(kind) or {}).get("daily_max") or 8)


# 待办 / 日程：不受每日上限、降频影响；忙时只延后不丢弃
CARE_EXEMPT_KINDS = ("todo", "schedule")

# 关心状态文件名
CARE_STATE_NAME = "care_state.json"

# 实时生成约束
LIVE_GEN_DAILY_MAX = 30
LIVE_GEN_TIMEOUT_SEC = 6.0
LIVE_GEN_MAX_LEN = 30
LIVE_GEN_MIN_LEN = 4

# ===== 记忆回访话术 =====
REVISIT_TODAY_LINES = _LINES_DATA["REVISIT_TODAY_LINES"]
REVISIT_YESTERDAY_LINES = _LINES_DATA["REVISIT_YESTERDAY_LINES"]

# ===== 好感度 =====
AFFECTION_INIT = 50
AFFECTION_MIN = 30
AFFECTION_MAX = 100
AFFECTION_GAIN_CHAT = 1
AFFECTION_GAIN_CHAT_DAILY_MAX = 10
AFFECTION_GAIN_ACK = 2

AFFECTION_TIERS = (
    (0, 30, "cold"),
    (31, 60, "normal"),
    (61, 100, "clingy"),
)


def affection_tier(value):
    """好感度 → 区间名（cold / normal / clingy）。"""
    try:
        v = int(value)
    except Exception:
        v = AFFECTION_INIT
    for lo, hi, name in AFFECTION_TIERS:
        if lo <= v <= hi:
            return name
    return "normal"


AFFECTION_COLD_LINES = _LINES_DATA["AFFECTION_COLD_LINES"]
AFFECTION_NORMAL_LINES = _LINES_DATA["AFFECTION_NORMAL_LINES"]
AFFECTION_CLINGY_LINES = _LINES_DATA["AFFECTION_CLINGY_LINES"]


def affection_lines(kind, value):
    """按好感度区间取某类台词池；取不到就退回 normal。"""
    tier = affection_tier(value)
    table = {"cold": AFFECTION_COLD_LINES,
             "normal": AFFECTION_NORMAL_LINES,
             "clingy": AFFECTION_CLINGY_LINES}
    pool = (table.get(tier) or {}).get(kind)
    if not pool:
        pool = AFFECTION_NORMAL_LINES.get(kind) or []
    return pool


# ===== 中性台词池 =====
NEUTRAL_POOLS = _LINES_DATA["NEUTRAL_POOLS"]
NEUTRAL_AFFECTION_LINES = _LINES_DATA["NEUTRAL_AFFECTION_LINES"]


def neutral_pool(name):
    """取中性池；不存在返回空列表。"""
    lines = NEUTRAL_POOLS.get(name)
    if lines:
        return list(lines)
    n = (name or "").strip().upper()
    if n.startswith("AFFECTION_"):
        for kind in ("REACT", "POKE", "STROKE"):
            if n.endswith("_" + kind):
                return list(NEUTRAL_AFFECTION_LINES.get(kind.lower()) or [])
    return []


# 视觉工具结果卡片上方的开场白
TOOL_RESULT_OPENERS = list(NEUTRAL_POOLS.get("TOOL_RESULT_OPENERS") or [])

REMIND_LINES = {
    "water": WATER_LINES,
    "stand": STAND_LINES,
    "eyes":  EYES_LINES,
    "todo":  TODO_LINES,
}

REMIND_ACK_LINES = _LINES_DATA["REMIND_ACK_LINES"]
REMIND_SNOOZE_LINES = _LINES_DATA["REMIND_SNOOZE_LINES"]
REMIND_ACK_HOLD = 1.5

# ===== 触摸反应 =====
PAT_LINES = _LINES_DATA["PAT_LINES"]
POKE_LINES = _LINES_DATA["POKE_LINES"]
STROKE_LINES = _LINES_DATA["STROKE_LINES"]
DRAG_THRESHOLD = 20
STROKE_MAX_TRAVEL = 90
STROKE_REVERSALS = 2

# ===== 节日 / 生日台词 =====
FESTIVAL_WINDOW_DEFAULT = {"ahead": 3, "span": 1, "after": 3}
FESTIVAL_MD = _LINES_DATA["FESTIVAL_MD"]
LUNAR_FESTIVAL_DATES = {
    "春节": {2025: "01-29", 2026: "02-17", 2027: "02-06", 2028: "01-26", 2029: "02-13", 2030: "02-03"},
    "中秋": {2025: "10-06", 2026: "09-25", 2027: "09-15", 2028: "10-03", 2029: "09-22", 2030: "09-12"},
}
FESTIVAL_LINES = _LINES_DATA["FESTIVAL_LINES"]
BIRTHDAY_LINES = _LINES_DATA["BIRTHDAY_LINES"]
