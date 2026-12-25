# -*- coding: utf-8 -*-
"""sticker_gate.py — 本地四重防刷屏门控与情绪/语境选图（纯逻辑，零 Qt）。

严守红线：绝不修改 System Prompt 前缀（100% 保护前缀缓存）。
四重门控：
1. 冷却间隔：同会话默认至少间隔 2 轮或 45 秒（强情绪/告别可缩至 1 轮或 20 秒）；
2. 去重窗口：最近 5 次发过的 sticker_id 不重复；
3. 场景动态概率：闲聊 20%、强情绪/早晚安/撒娇 60%、长篇严肃安慰/报错排查 0%；
4. 关键词 + 情绪组加权，并按权重混入 sticker_vault 里语义匹配的用户收藏/偷来表情。
"""
from __future__ import annotations

import random
import re
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from petcore.chat.sticker_vault import search_vault_stickers
from petcore.chat.stickers_manifest import BUILTIN_STICKERS

DEFAULT_MIN_TURNS = 2
DEFAULT_MIN_SEC = 45.0
STRONG_MIN_TURNS = 1
STRONG_MIN_SEC = 20.0
DEDUP_WINDOW = 5

PROB_CASUAL = 0.20
PROB_STRONG = 0.60
PROB_SERIOUS = 0.0

_SERIOUS_KEYWORDS = (
    "traceback", "exception", "syntaxerror", "typeerror", "valueerror",
    "keyerror", "importerror", "segfault", "stack trace", "报错", "堆栈",
    "崩溃了", "抑郁", "想死", "不想活", "自杀", "去世", "葬礼",
    "住院", "手术", "分手", "离婚", "裁员", "破产", "救命帮我修",
)
_STRONG_KEYWORDS = (
    "早安", "早上好", "晚安", "拜拜", "再见", "爱你", "喜欢你", "抱抱",
    "贴贴", "撒娇", "恭喜", "太棒", "好耶", "哈哈", "呜呜", "气死",
    "谢谢", "辛苦啦", "火锅", "奶茶", "生日", "周末", "下班",
    "害羞", "脸红", "夸我", "听歌", "单曲循环", "歌单", "好困", "犯困",
    "熬夜", "加油", "冲呀", "你可以的", "别怕", "无语", "吐槽", "离谱", "笑死",
)
# Wave 9 场景语境加权映射：(场景关键词, 匹配情绪组, 优先贴纸 ID, 额外加分)
_SCENE_CONTEXT_BOOSTS: tuple[tuple[tuple[str, ...], frozenset[str], frozenset[str], float], ...] = (
    (
        ("开心", "好耶", "太棒", "哈哈", "笑死", "真棒", "爽", "快乐", "赢了", "成了", "搞定"),
        frozenset({"happy", "excited"}),
        frozenset({"happy_jump", "idle_bubble", "tickle", "hop"}),
        2.8,
    ),
    (
        ("害羞", "脸红", "不好意思", "社死", "夸我", "可爱", "贴贴", "羞羞", "捂脸"),
        frozenset({"shy"}),
        frozenset({"blush_shy", "shy"}),
        3.2,
    ),
    (
        ("听歌", "音乐", "歌单", "耳机", "单曲循环", "切歌", "旋律", "翻唱", "好听", "bgm"),
        frozenset({"cozy", "happy"}),
        frozenset({"listen_headphones", "idle_music"}),
        3.6,
    ),
    (
        ("犯困", "好困", "困死", "打哈欠", "熬夜", "睡不醒", "想睡", "晚安", "眼皮打架"),
        frozenset({"sleepy"}),
        frozenset({"idle_yawn", "idle_sleep"}),
        3.2,
    ),
    (
        ("加油", "冲呀", "你可以的", "肯定行", "稳了", "别怕", "撑住", "棒棒哒", "辛苦啦", "小红花"),
        frozenset({"excited", "affection"}),
        frozenset({"fx_firework", "hop", "idle_flower", "idle_cat"}),
        3.0,
    ),
    (
        ("无语", "吐槽", "离谱", "服了", "什么鬼", "破防", "大无语", "绝了", "裂开", "真服了"),
        frozenset({"playful", "angry", "surprised"}),
        frozenset({"tsundere", "idle_mad", "idle_scare"}),
        3.2,
    ),
)
_EMO_NORMALIZE = {
    "happy": "happy", "joy": "happy", "cheerful": "happy", "delighted": "happy",
    "excited": "excited", "proud": "excited", "celebrate": "excited",
    "shy": "shy", "blush": "shy", "embarrassed": "shy",
    "playful": "playful", "teasing": "playful", "tsundere": "playful",
    "angry": "angry", "mad": "angry", "annoyed": "angry",
    "sleepy": "sleepy", "tired": "sleepy", "exhausted": "sleepy",
    "cozy": "cozy", "calm": "cozy", "relaxed": "cozy",
    "affection": "affection", "warm": "affection", "caring": "affection", "gentle": "affection",
    "greeting": "greeting", "farewell": "greeting",
    "thinking": "thinking", "curious": "thinking", "focused": "thinking",
    "surprised": "surprised", "shocked": "surprised", "wow": "surprised",
    "sad": "affection", "anxious": "affection", "stressed": "affection", "low": "affection",
}
_STRONG_EMOS = frozenset({
    "happy", "excited", "shy", "playful", "angry", "sleepy", "affection", "greeting", "surprised",
})
_CODE_FENCE_RE = re.compile(r"```")


@dataclass
class _SessionGateState:
    turn_index: int = 0
    last_sent_turn: int = -999
    last_sent_ts: float = 0.0
    recent_ids: deque[str] = field(default_factory=lambda: deque(maxlen=DEDUP_WINDOW))


_SESSIONS: dict[str, _SessionGateState] = {}


def reset_gate_state(session_id: str | None = None) -> None:
    """重置指定或全部会话的防刷屏状态（便于测试或新会话清理）。"""
    if session_id is None:
        _SESSIONS.clear()
    else:
        _SESSIONS.pop(str(session_id), None)


def _get_state(session_id: str) -> _SessionGateState:
    key = str(session_id or "default")
    st = _SESSIONS.get(key)
    if st is None:
        st = _SessionGateState()
        _SESSIONS[key] = st
    return st


def is_serious_or_debug_context(user_text: str, reply_text: str) -> bool:
    """判断是否为长篇严肃安慰、技术报错排查或大段代码场景（0% 概率）。"""
    u = (user_text or "").strip()
    r = (reply_text or "").strip()
    joined = (u + "\n" + r).lower()
    if any(k in joined for k in _SERIOUS_KEYWORDS):
        return True
    if _CODE_FENCE_RE.search(r):
        return True
    # 长篇严肃安慰/深度分析回复（超过 260 字且含安慰/排查语义）
    if len(r) >= 260 and any(k in joined for k in ("难过", "安慰", "别担心", "理解你", "排查", "步骤", "原因")):
        return True
    return False


def classify_scene_probability(
    user_text: str,
    reply_text: str,
    emotion: str = "",
    esm_state: str = "",
) -> tuple[float, bool]:
    """返回 (触发概率, 是否强情绪/告别场景)。"""
    if is_serious_or_debug_context(user_text, reply_text):
        return PROB_SERIOUS, False
    joined = ((user_text or "") + " " + (reply_text or "")).lower()
    emo = _EMO_NORMALIZE.get((emotion or "").strip().lower(), "")
    esm = _EMO_NORMALIZE.get((esm_state or "").strip().lower(), "")
    if any(k in joined for k in _STRONG_KEYWORDS):
        return PROB_STRONG, True
    if emo in _STRONG_EMOS or esm in _STRONG_EMOS:
        return PROB_STRONG, True
    return PROB_CASUAL, False


def _scene_context_boost(spec: dict[str, Any], joined_text: str) -> float:
    """按开心/害羞/听歌/犯困/鼓励/吐槽等日常语境为贴纸追加精准加分。"""
    boost = 0.0
    sid = str(spec.get("id") or "")
    emo = str(spec.get("emo_group") or "")
    for keywords, emo_groups, sticker_ids, weight in _SCENE_CONTEXT_BOOSTS:
        if any(k in joined_text for k in keywords):
            if sid in sticker_ids:
                boost += weight
            elif emo in emo_groups:
                boost += weight * 0.55
    return boost


def _score_builtin(
    spec: dict[str, Any],
    joined_text: str,
    target_emo: str,
    target_esm: str,
) -> float:
    score = float(spec.get("weight", 1.0)) * 0.5
    kw_hits = sum(1 for k in spec.get("keywords", ()) if k and k.lower() in joined_text)
    tag_hits = sum(1 for t in spec.get("tags", ()) if t and t.lower() in joined_text)
    score += kw_hits * 4.5 + tag_hits * 1.8
    score += _scene_context_boost(spec, joined_text)
    if target_emo and spec.get("emo_group") == target_emo:
        score += 3.0
    if target_esm and spec.get("emo_group") == target_esm:
        score += 1.5
    return score


def _collect_candidates(
    user_text: str,
    reply_text: str,
    target_emo: str,
    target_esm: str,
    exclude_ids: set[str],
    app_dir: str,
) -> list[tuple[float, dict[str, Any]]]:
    joined = ((user_text or "") + " " + (reply_text or "")).lower()
    scored: list[tuple[float, dict[str, Any]]] = []
    for spec in BUILTIN_STICKERS:
        if spec["id"] in exclude_ids:
            continue
        sc = _score_builtin(spec, joined, target_emo, target_esm)
        payload = {
            "id": spec["id"],
            "kind": "builtin",
            "anim_dir": spec["anim_dir"],
            "file_path": "",
            "caption": spec["caption"],
            "emoji": spec["emoji"],
            "emo_group": spec["emo_group"],
            "fps": spec["fps"],
        }
        scored.append((sc, payload))

    if app_dir:
        try:
            vault_hits = search_vault_stickers(
                app_dir,
                emo_group=target_emo or target_esm,
                text=joined,
                exclude_ids=list(exclude_ids),
                limit=6,
            )
            for idx, item in enumerate(vault_hits):
                # 混入用户收藏/偷图：命中语义时给予与高优内置贴纸接近的权重
                v_score = 4.2 - idx * 0.4
                scored.append((max(1.0, v_score), {
                    "id": item["id"],
                    "kind": "custom",
                    "anim_dir": "",
                    "file_path": item["file_path"],
                    "caption": item["caption"],
                    "emoji": "🖼️",
                    "emo_group": item["emo_group"],
                    "fps": 12,
                }))
        except Exception:
            pass

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return scored


def pick_reply_sticker(
    user_text: str,
    reply_text: str,
    emotion: str = "",
    esm_state: str = "",
    session_id: str = "default",
    app_dir: str = "",
    *,
    now: float | None = None,
    rng: random.Random | None = None,
    force_prob: float | None = None,
) -> dict[str, Any] | None:
    """四重防刷屏门控 + 情绪/语境加权选图入口。"""
    st = _get_state(session_id)
    st.turn_index += 1
    ts = float(now if now is not None else time.time())
    r = rng if rng is not None else random

    # 门控 3（前置）：场景动态概率（严肃安慰/报错排查直接 0%）
    prob, is_strong = classify_scene_probability(
        user_text, reply_text, emotion=emotion, esm_state=esm_state
    )
    if prob <= 0.0:
        return None
    if force_prob is not None:
        prob = max(0.0, min(1.0, float(force_prob)))

    # 门控 1：冷却间隔（默认至少间隔 2 轮或 45 秒；强情绪/告别可缩至 1 轮或 20 秒）
    if st.last_sent_turn > -900:
        min_turns = STRONG_MIN_TURNS if is_strong else DEFAULT_MIN_TURNS
        min_sec = STRONG_MIN_SEC if is_strong else DEFAULT_MIN_SEC
        turns_gap = st.turn_index - st.last_sent_turn
        sec_gap = ts - st.last_sent_ts
        if turns_gap < min_turns and sec_gap < min_sec:
            return None

    # 概率掷骰
    if r.random() > prob:
        return None

    # 门控 2 & 4：去重窗口（最近 5 次） + 关键词/情绪加权 + vault 混入
    target_emo = _EMO_NORMALIZE.get((emotion or "").strip().lower(), "")
    target_esm = _EMO_NORMALIZE.get((esm_state or "").strip().lower(), "")
    exclude = set(st.recent_ids)
    candidates = _collect_candidates(
        user_text, reply_text, target_emo, target_esm, exclude, app_dir
    )
    if not candidates:
        return None

    # 若有明确关键词/情绪命中，从高分 Top-4 按权重抽样，兼顾精准与自然变化
    top_k = candidates[:4]
    weights = [max(0.1, sc) for sc, _ in top_k]
    total = sum(weights)
    pick_val = r.random() * total
    acc = 0.0
    chosen = top_k[0][1]
    for w, cand in zip(weights, top_k):
        acc += w
        if pick_val <= acc:
            chosen = cand[1]
            break

    st.last_sent_turn = st.turn_index
    st.last_sent_ts = ts
    st.recent_ids.append(chosen["id"])
    return dict(chosen)
