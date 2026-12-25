# -*- coding: utf-8 -*-
"""智能情景自动化纯逻辑模块（零 Qt 依赖）：会议/游戏静默检测 + 早安/晚安仪式文案拼接。

待办/日程/天气核心数据严格由程序拼接，不交由大模型改写。
"""

MEETING_KEYWORDS = (
    "腾讯会议", "wemeet", "voov meeting",
    "zoom meeting", "zoom workplace",
    "microsoft teams", "钉钉会议", "飞书会议", "视频会议",
    "obs studio", "webex", "腾讯课堂",
)

GAME_KEYWORDS = (
    "原神", "genshin impact", "崩坏：星穹铁道", "绝区零", "鸣潮",
    "英雄联盟", "league of legends", "valorant", "counter-strike",
    "dota 2", "黑神话", "steam big picture", "apex legends",
)


def detect_quiet_app(fg_title: str) -> tuple[bool, str]:
    """根据前台窗口标题判断是否处于会议/录屏或游戏中，返回 (matched, reason)。"""
    low = (fg_title or "").strip().lower()
    if not low:
        return False, ""
    for kw in MEETING_KEYWORDS:
        if kw in low:
            return True, "会议/录屏中"
    for kw in GAME_KEYWORDS:
        if kw in low:
            return True, "游戏中"
    return False, ""


def should_trigger_ritual(kind: str, last_date: str, today_str: str, hour: int, minute: int = 0) -> bool:
    """判断今日早安（06:00~11:30）或晚安（23:30~01:59）仪式是否到期且今日尚未触发。"""
    if not today_str or (last_date or "").strip() == today_str:
        return False
    hm = int(hour) * 60 + int(minute)
    if kind == "morning":
        return 6 * 60 <= hm <= 11 * 60 + 30
    if kind == "night":
        return hm >= 23 * 60 + 30 or hm < 2 * 60
    return False


from petcore.dialogue.text_polish import clean_pet_text


def build_morning_greeting(
    city: str = "",
    weather_snap: dict | None = None,
    todo_count: int = 0,
) -> str:
    """程序确定性拼接早安问候（含天气与待办条数，不交由模型改写）。"""
    parts = ["早安，总算醒了。"]
    c = (city or "").strip()
    if isinstance(weather_snap, dict) and weather_snap.get("description"):
        desc = str(weather_snap.get("description") or "").strip()
        temp = weather_snap.get("temperature")
        temp_s = f" {temp}°C" if temp not in (None, "") else ""
        loc = f"{c}今天" if c else "今天"
        parts.append(f"{loc}{desc}{temp_s}，")
    n = max(0, int(todo_count or 0))
    if n > 0:
        parts.append(f"手里还有 {n} 项待办，挑顺手的先清一个就行。")
    else:
        parts.append("今天没排待办，难得清净，别又给自己找事忙。")
    return clean_pet_text("".join(parts), max_chars=120)


def build_night_greeting(todo_undone: int = 0) -> str:
    """程序确定性拼接深夜晚安轻提醒。"""
    n = max(0, int(todo_undone or 0))
    if n > 0:
        return clean_pet_text(
            f"都这个点了，剩下的 {n} 项待办留给明天吧，关屏早点休息。",
            max_chars=120,
        )
    return clean_pet_text("这么晚还盯着屏幕，眼睛不酸吗，早点休息。", max_chars=120)
