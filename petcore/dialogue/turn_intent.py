# -*- coding: utf-8 -*-
"""turn_intent.py — 本轮聊天意图提示（纯规则，零 LLM，零 Qt）。

只生成给 `<runtime_context>` 的提示行，不改用户原文与聊天记录。
"""
from __future__ import annotations

import re

# ASR 同音误识："中文" 紧跟 吃/饭/餐 → 中午
_ASR_ZHONGWEN = re.compile(r"中文(?=[^，。！？,.!?\s]{0,2}?[吃饭餐])")

_ACTIVITY = r"(?:吃|喝|干|做|玩|看|去|忙|睡|起|聊|买|写|听|逛|搞)"
_TIME = r"(?:中午|中文|早上|早饭|晚上|昨天|今天|刚才|刚刚|昨晚|下午|早晨|上午|晚饭|午饭)"
_WHAT = r"(?:啥|什么|甚么|哪|干嘛|干吗|做啥|做什么)"

_PATTERNS = [
    # 你吃了啥 / 你今天干了什么 / 你刚才去哪
    re.compile(r"你(?:" + _TIME + r")?" + r"(?:有|都|又|已经|是)?" + _ACTIVITY + r"(?:了|过|的)?" + r".{0,4}" + _WHAT),
    # 你在干嘛 / 你在做什么
    re.compile(r"你(?:现在|这会儿|此刻)?在(?:干嘛|干吗|做啥|做什么|忙啥|忙什么|干啥)"),
    # 你吃饭了吗 / 你吃过了吗
    re.compile(r"你(?:" + _TIME + r")?(?:吃|睡|起)(?:了|过)?(?:饭|午饭|早饭|晚饭)?(?:了)?(?:没|吗|没有)"),
    # 省略主语的过去式短问：中午吃的啥 / 昨天干了啥
    re.compile(r"^\s*" + _TIME + r"?" + _ACTIVITY + r"(?:了|的)" + _WHAT + r"[？?呀啊呢]*\s*$"),
    re.compile(r"^\s*" + _TIME + _ACTIVITY + r".{0,2}" + _WHAT + r"[？?呀啊呢]*\s*$"),
]
# 用户自述（"我…"）不算问桌宠
_SELF_SUBJECT = re.compile(r"^\s*我")

HINT_SELF = (
    "【本轮意图】用户在问你自己的经历/状态，先以第一人称如实回答，不要给用户提建议；"
    "若没有确切记录，就按人设自然、含糊但不编造具体细节地回答，不要反问用户建议。"
)


def normalize_asr(text: str) -> str:
    """仅用于意图判定的归一（不回写聊天）：中文吃/饭 → 中午吃/饭。"""
    return _ASR_ZHONGWEN.sub("中午", text or "")


def asr_correction_hint(text: str) -> str:
    """常见 ASR 同音误识纠错提示；无命中返回空。"""
    if text and _ASR_ZHONGWEN.search(text):
        return "【输入纠错】用户话里的“中文”应为语音识别同音误识，按“中午”理解。"
    return ""


def is_self_experience_question(text: str) -> bool:
    """用户本轮是否在问桌宠自己的经历/状态。"""
    t = normalize_asr((text or "").strip())
    if not t or len(t) > 40 or _SELF_SUBJECT.match(t):
        return False
    return any(p.search(t) for p in _PATTERNS)


def build_intent_hint(user_query: str) -> str:
    """生成一行/两行意图提示；无命中返回空字符串。"""
    parts = []
    fix = asr_correction_hint(user_query)
    if fix:
        parts.append(fix)
    if is_self_experience_question(user_query):
        parts.append(HINT_SELF)
    return "\n".join(parts)
