# -*- coding: utf-8 -*-
"""call_empathy_router.py — 语音通话「纯共情 / 协作解题 / 日常闲聊」模式路由器（纯 Python，零 Qt）。

职责：
  1. 根据本轮转写文本、声学/情绪标签、是否开屏共享与是否深夜，快速判定本轮对话模式：
     - "empathy"     : 纯情绪倾诉/疲惫/委屈/深夜 emo —— 只温暖接住，严禁说教或列 1/2/3 建议；
     - "collaborate" : 明确求助/排错/做决定/开屏看代码 —— 直接务实一起解决，不客套铺垫；
     - "casual"      : 普通日常闲聊 —— 返回空提示，零额外上下文负担。
  2. 生成 1 行用户侧动态指令（绝不触碰静态 system 提示词前缀缓存）。
"""
from __future__ import annotations

MODE_EMPATHY = "empathy"
MODE_COLLABORATE = "collaborate"
MODE_CASUAL = "casual"
VALID_MODES = (MODE_EMPATHY, MODE_COLLABORATE, MODE_CASUAL)

# 明确求助 / 排错 / 决策词（带主动提问或协作意图）
_EXPLICIT_ASK_CUES = (
    "怎么办",
    "怎么改",
    "怎么修",
    "怎么写",
    "怎么弄",
    "怎么解决",
    "怎么排查",
    "帮我看看",
    "帮我想想",
    "帮我改",
    "帮我查",
    "帮我分析",
    "选哪个",
    "该选哪个",
    "给个建议",
    "哪里错了",
    "为什么不行",
)

# 技术 / 调试主题词（正常情况下触发协作；若仅在纯崩溃/哭诉语境且无任何提问则让位给共情）
_TECH_TOPIC_CUES = (
    "报错",
    "bug",
    "代码",
    "traceback",
    "exception",
    "stacktrace",
    "报错信息",
    "跑不通",
)

# 开屏共享时的轻量调试指代词
_SCREEN_DEBUG_CUES = (
    "你看这里",
    "屏幕上",
    "这里为什么",
    "这段",
    "这行",
    "这个函数",
    "这个报错",
    "卡住了",
    "运行不了",
    "终端",
    "日志",
)

# 情绪倾诉 / 疲惫 / 深夜 emo 词
_DISTRESS_CUES = (
    "好累",
    "累死了",
    "心累",
    "烦死了",
    "好烦",
    "难受",
    "委屈",
    "崩溃",
    "想哭",
    "气死了",
    "睡不着",
    "失眠",
    "压力好大",
    "好孤单",
    "孤独",
    "emo",
    "焦虑",
    "心情不好",
    "撑不住",
    "好难过",
    "难过",
    "伤心",
    "郁闷",
    "好丧",
)

# 纯哭诉/情绪宣泄强信号（用于区分「只是哭诉写代码好累」与「求助修代码」）
_PURE_VENT_CUES = (
    "想哭",
    "崩溃",
    "委屈",
    "撑不住",
    "难受",
    "气死了",
    "烦死了",
    "好累",
    "累死了",
)

# 深夜附加脆弱倾诉词（仅 is_night=True 时生效）
_NIGHT_SOFT_DISTRESS_CUES = (
    "一个人",
    "心烦",
    "叹气",
    "睡不踏实",
    "心里闷",
)

# 负面情绪标签（兼容中英文与常见声学情绪词）
_NEGATIVE_EMOTION_LABELS = (
    "难过",
    "伤心",
    "生气",
    "愤怒",
    "疲惫",
    "低落",
    "焦虑",
    "委屈",
    "沮丧",
    "烦躁",
    "sad",
    "angry",
    "fearful",
    "tired",
    "anxious",
    "depressed",
)

_QUESTION_MARKERS = ("?", "？", "吗", "怎么", "帮我", "能不能", "可以帮", "选哪个", "建议")


def _contains_any(text_lower: str, keywords: tuple[str, ...]) -> bool:
    return any(kw in text_lower for kw in keywords)


def _is_negative_emotion(emotion_label: str) -> bool:
    label = str(emotion_label or "").strip().lower()
    if not label:
        return False
    return _contains_any(label, _NEGATIVE_EMOTION_LABELS)


def classify_call_mode(
    utterance: str,
    *,
    emotion_label: str = "",
    screen_on: bool = False,
    is_night: bool = False,
) -> str:
    """判定本轮语音通话模式：'empathy' | 'collaborate' | 'casual'。"""
    text = str(utterance or "").strip()
    low = text.lower()

    has_explicit_ask = _contains_any(low, _EXPLICIT_ASK_CUES)
    has_tech_topic = _contains_any(low, _TECH_TOPIC_CUES)
    has_question = _contains_any(low, _QUESTION_MARKERS)
    has_pure_vent = _contains_any(low, _PURE_VENT_CUES)
    has_distress = _contains_any(low, _DISTRESS_CUES) or (
        bool(is_night) and _contains_any(low, _NIGHT_SOFT_DISTRESS_CUES)
    )
    has_neg_emotion = _is_negative_emotion(emotion_label)

    # 1. 明确求助/提问优先进入协作模式（即使略显疲惫）
    if has_explicit_ask:
        return MODE_COLLABORATE

    # 2. 技术/排错主题词：除非纯情绪哭诉且无任何提问，否则进入协作模式
    if has_tech_topic:
        if (has_pure_vent or has_neg_emotion) and not has_question and not screen_on:
            return MODE_EMPATHY
        return MODE_COLLABORATE

    # 3. 开屏共享下的调试/指向性排查
    if screen_on and _contains_any(low, _SCREEN_DEBUG_CUES):
        if not (has_pure_vent and not has_question):
            return MODE_COLLABORATE

    # 4. 情绪低落/倾诉/负面情绪标签 -> 纯情绪共情模式
    if has_distress or has_neg_emotion:
        return MODE_EMPATHY

    return MODE_CASUAL


def build_empathy_directive(
    mode: str,
    *,
    comfort_style: str = "",
    is_night: bool = False,
) -> str:
    """生成 1 行用户侧动态模式提示；casual 模式返回空字符串避免上下文冗余。"""
    m = str(mode or "").strip().lower()
    if m == MODE_EMPATHY:
        parts = [
            "先温暖接住并共情对方情绪，像真实伴侣一样轻声陪伴倾听，严禁说教、讲大道理或列123建议",
        ]
        style = " ".join(str(comfort_style or "").split()).strip()
        if style:
            parts.append(f"安慰偏好: {style}")
        if is_night:
            parts.append("深夜语气温柔放轻放慢")
        return "[对话模式: 纯情绪共情 — " + "；".join(parts) + "]"

    if m == MODE_COLLABORATE:
        parts = [
            "直接进入问题和对方一起务实梳理解决，不客套铺垫、不说机器化开场白",
        ]
        if is_night:
            parts.append("深夜保持简洁平和")
        return "[对话模式: 协作解题 — " + "；".join(parts) + "]"

    return ""
