# -*- coding: utf-8 -*-
"""empathy_bridge.py — 聊天情绪接住共情引导与新开会话极轻余温桥接（纯 Python 零 Qt）。"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

_TIRED_WORDS = ("好累", "累死", "困死", "好困", "通宵", "熬夜", "加班", "赶工", "没睡好", "快撑不住", "精疲力竭")
_UPSET_WORDS = ("烦死", "好烦", "崩溃", "委屈", "难受", "想哭", "气死", "郁闷", "焦虑", "压力好大", "emo", "低落", "心累")
_HAPPY_WORDS = ("太棒了", "好开心", "拿下", "过了", "成功了", "爽死", "发工资", "中奖", "升职", "夸我", "超开心")
_SKIP_PROACTIVE = frozenset({"[主动搭话]", "[主动打招呼]", "[宠物主动搭话]"})


def build_empathy_guidance(user_text: str, esm_state: str = "") -> str:
    """根据用户当前话语与 ESM 状态，生成极短动态共情接住提示（<=48 字）。"""
    t = str(user_text or "").strip().lower()
    esm = str(esm_state or "").strip().lower()
    if any(w in t for w in _UPSET_WORDS) or esm in ("anxious", "sad", "stressed", "low"):
        return "情绪接住：对方现在烦躁/委屈，先站他这边哄一哄抱一抱，绝不急着讲道理或列123建议"
    if any(w in t for w in _TIRED_WORDS) or esm == "tired":
        return "情绪接住：对方很累，语气放软心疼他，简短陪着就好，别啰嗦说教"
    if any(w in t for w in _HAPPY_WORDS) or esm in ("excited", "happy"):
        return "情绪接住：对方正开心，跟着真心替他高兴夸两句，一起接住这份兴奋"
    return ""


def _last_meaningful_snippet(messages: Sequence[Mapping[str, Any]]) -> str:
    """从会话末尾提取一条有实质内容的简短摘要（跳过主动搭话占位符与空内容）。"""
    for m in reversed(messages):
        if not isinstance(m, Mapping):
            continue
        role = str(m.get("role") or "")
        if role not in ("user", "assistant"):
            continue
        raw = m.get("content")
        if isinstance(raw, list):
            txt = " ".join(
                str(p.get("text") or "") for p in raw
                if isinstance(p, Mapping) and p.get("type") == "text"
            ).strip()
        else:
            txt = str(raw or "").strip()
        if not txt or txt in _SKIP_PROACTIVE or len(txt) < 4:
            continue
        compact = " ".join(txt.splitlines()).strip()
        return compact[:32] + ("…" if len(compact) > 32 else "")
    return ""


def build_cross_session_warmth(
    sessions: Sequence[Mapping[str, Any]] | None,
    current_id: str,
    *,
    current_msg_count: int = 0,
) -> str:
    """新开空白会话（消息 <=2 条）时，提取最近一条实质会话余温（<=60 字，防断片不翻旧账）。"""
    if current_msg_count > 2 or not sessions:
        return ""
    cands = []
    for s in sessions:
        if not isinstance(s, Mapping):
            continue
        sid = str(s.get("id") or "")
        if not sid or sid == str(current_id or "") or sid == "growth_journal":
            continue
        msgs = s.get("messages") or []
        if not isinstance(msgs, list) or len(msgs) < 2:
            continue
        updated = str(s.get("updated") or "")
        cands.append((updated, s))
    if not cands:
        return ""
    cands.sort(key=lambda pair: pair[0], reverse=True)
    for _, sess in cands[:3]:
        snippet = _last_meaningful_snippet(sess.get("messages") or [])
        if snippet:
            return f"近期余温（仅作背景勿硬翻旧账）：上次聊过「{snippet}」"
    return ""
