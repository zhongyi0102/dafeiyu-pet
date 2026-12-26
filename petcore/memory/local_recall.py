# -*- coding: utf-8 -*-
"""local_recall.py — 零延迟本地中文混合记忆召回（2-gram + 词项 + 同义词组 + 重要度加权，纯 Python 零 Qt）。"""
from __future__ import annotations

import math
import re
from typing import Any, Sequence

_EN_NUM_RE = re.compile(r"[a-zA-Z0-9_]{2,}")
_ZH_SEQ_RE = re.compile(r"[\u4e00-\u9fff]+")

# 轻量化高频陪伴同义词组（解决「换个说法就搜不到」的痛点）
_SYNONYM_GROUPS: tuple[tuple[str, ...], ...] = (
    ("累", "疲惫", "好累", "犯困", "困", "加班", "赶工", "通宵", "熬夜", "没睡好", "失眠"),
    ("烦", "烦躁", "郁闷", "难受", "委屈", "焦虑", "崩溃", "emo", "低落", "难过", "伤心", "压力"),
    ("开心", "高兴", "快乐", "爽", "太棒", "激动", "兴奋", "惊喜", "满足"),
    ("歌", "音乐", "唱", "翻唱", "歌单", "曲子", "旋律", "循环"),
    ("吃", "吃饭", "饿", "零食", "奶茶", "咖啡", "做饭", "外卖", "晚饭", "午饭", "早饭", "宵夜"),
    ("猫", "小猫", "猫咪", "狗", "小狗", "狗狗", "宠物"),
    ("雨", "下雨", "晴", "太阳", "冷", "降温", "热", "天气", "刮风"),
    ("工作", "上班", "开会", "项目", "代码", "bug", "面试", "老板", "同事"),
    ("学习", "考试", "复习", "作业", "论文", "背书", "课程"),
    ("游戏", "开黑", "上分", "副本", "抽卡", "steam", "原神", "王者"),
    ("电影", "追剧", "番剧", "动漫", "看剧", "综艺"),
)

_WORD_TO_GROUP: dict[str, int] = {}
for _gid, _grp in enumerate(_SYNONYM_GROUPS):
    for _w in _grp:
        _WORD_TO_GROUP[_w] = _gid


def extract_local_tokens(text: str) -> tuple[set[str], set[int]]:
    """提取文本的本地检索词项集合（中文 2-gram + 英文词）与命中的同义词组 ID。"""
    s = str(text or "").strip().lower()
    if not s:
        return set(), set()
    tokens: set[str] = set(_EN_NUM_RE.findall(s))
    for seq in _ZH_SEQ_RE.findall(s):
        if len(seq) == 1:
            tokens.add(seq)
        else:
            for i in range(len(seq) - 1):
                tokens.add(seq[i : i + 2])
    groups: set[int] = set()
    for w, gid in _WORD_TO_GROUP.items():
        if w in s:
            groups.add(gid)
    return tokens, groups


def local_hybrid_relevant(
    items: Sequence[dict[str, Any]],
    query: str,
    *,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """<3ms 本地混合召回：结合中文 2-gram 重叠、同义词组命中与重要度权重排序。"""
    q_tokens, q_groups = extract_local_tokens(query)
    if not q_tokens and not q_groups:
        return []

    active = [m for m in items if isinstance(m, dict) and not m.get("superseded_by")]
    if not active:
        return []

    doc_tokens_list: list[tuple[dict[str, Any], set[str], set[int]]] = []
    df: dict[str, int] = {}
    for m in active:
        text = str(m.get("text") or "")
        dt, dg = extract_local_tokens(text)
        if not dt and not dg:
            continue
        doc_tokens_list.append((m, dt, dg))
        for tok in dt:
            df[tok] = df.get(tok, 0) + 1

    n_docs = max(1, len(doc_tokens_list))
    scored: list[tuple[float, dict[str, Any]]] = []
    for m, dt, dg in doc_tokens_list:
        overlap = q_tokens & dt
        group_hit = q_groups & dg
        if not overlap and not group_hit:
            continue

        # 轻量 BM25/IDF 风格词项得分
        tok_score = 0.0
        for tok in overlap:
            idf = math.log(1.0 + (n_docs + 0.5) / (df.get(tok, 1) + 0.5))
            tok_score += idf
        if q_tokens:
            tok_score = tok_score / max(1.0, math.sqrt(len(q_tokens)))

        # 同义词组命中（即使字面没重合也能语义召回）
        syn_score = 1.15 * len(group_hit)

        # 条目重要度微调（不喧宾夺主）
        try:
            imp = float(m.get("importance") or 0.5)
        except (TypeError, ValueError):
            imp = 0.5
        total = tok_score + syn_score + 0.15 * max(0.0, min(1.0, imp))
        if total >= 0.45:
            scored.append((total, m))

    scored.sort(key=lambda pair: -pair[0])
    return [m for _, m in scored[: max(1, int(limit))]]
