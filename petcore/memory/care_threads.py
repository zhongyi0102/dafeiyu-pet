# -*- coding: utf-8 -*-
"""care_threads.py — 惦记清单（Caring Follow-up Threads）。

记录用户在语音通话或文字聊天里顺口提到的未完待续生活事件
（如面试、感冒、体检结果、赶方案、情绪低落等），在合适的
时间窗口内提醒陪伴角色自然顺嘴关心一次，问过即自动标记，
绝不反复追问。

约束：
- 严格零 Qt 依赖，可在纯后台/单元测试环境直接导入。
- 存储路径：`<app_dir>/data/memory/care_threads.json`
  （当 `app_dir == APP_DIR` 时尊重 `petcore.consts.DATA_MEMORY_DIR`）。
"""

from __future__ import annotations

import os
import re
import time
import uuid
from typing import Any

from petcore import json_store

THREADS_FILENAME = "care_threads.json"
MAX_TOPIC_LEN = 60
MAX_ACTIVE_THREADS = 12
MAX_CLOSED_THREADS = 24

VALID_CATEGORIES = ("health", "work", "event", "mood")
VALID_STATUSES = ("open", "asked", "resolved", "expired")
CATEGORY_PRIORITY = {"health": 0, "work": 1, "event": 2, "mood": 3}

_SENTENCE_SPLIT_RE = re.compile(r"[。！？!?；;\r\n]+")
_CLAUSE_SPLIT_RE = re.compile(r"[，,、]+")
_LEADING_FILLER_RE = re.compile(
    r"^(?:嗯+|啊+|哎+|诶+|哦+|对了|其实|就是|然后|而且|另外|不过|但是|还有|顺便说下|顺便说一下)[，,、\s]*"
)
_TRAILING_PUNCT_RE = re.compile(r"[，,、。！？!?；;：:…~\s]+$")
_NORM_STRIP_RE = re.compile(r"[^\u4e00-\u9fff0-9a-zA-Z]+")
_NORM_STOP_RE = re.compile(
    r"(?:今天|今晚|今早|明天|明早|明晚|后天|这几天|最近|现在|刚刚|刚刚才|"
    r"有点|有一点|感觉|觉得|好像|还是|一直|真的|好|很|太|了|的|呢|啊|呀|吧|嘛|"
    r"我|自己|有个|一个|要|在|去|做|搞)"
)
_FUTURE_TIME_RE = re.compile(r"(?:明天|明早|明晚|明儿|后天|下周|周[一二三四五六日天]|礼拜[一二三四五六日天]|过两天)")

# 类别正则按优先级排列：health > work > event > mood
_CATEGORY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "health",
        re.compile(
            r"(感冒|发烧|高烧|低烧|头疼|头痛|胃疼|胃痛|失眠|睡不着|牙疼|牙痛|"
            r"看医生|去医院|挂号|咳嗽|拉肚子|发炎|扭伤|过敏|身体不舒服)"
        ),
    ),
    (
        "work",
        re.compile(
            r"(面试|开会|汇报|答辩|考试|加班赶|赶(?:完|着|工|方案|报告|稿|项目|进度|PPT|ppt)|"
            r"上线|交付|笔试|述职|评审|路演|发版)"
        ),
    ),
    (
        "event",
        re.compile(
            r"(等.{0,4}结果|体检|出差|相亲|搬家|买车|装修|拿报告|等通知|办签证|复查|见家长)"
        ),
    ),
    (
        "mood",
        re.compile(r"(吵架|难受|焦虑|崩溃|委屈|郁闷|压力大|撑不住|失恋|挨骂)"),
    ),
)


def threads_path(app_dir: str | os.PathLike[str]) -> str:
    """返回惦记清单 JSON 路径（<app_dir>/data/memory/care_threads.json）。"""
    base = os.fspath(app_dir) if app_dir is not None else ""
    try:
        from petcore import consts as _C

        if base and os.path.abspath(base) == os.path.abspath(_C.APP_DIR):
            return os.path.join(_C.DATA_MEMORY_DIR, THREADS_FILENAME)
    except Exception:
        pass
    return os.path.join(base, "data", "memory", THREADS_FILENAME)


def _normalize_record(raw: Any) -> dict[str, Any] | None:
    """校验并规整单条线程记录，损坏项返回 None。"""
    if not isinstance(raw, dict):
        return None
    topic = str(raw.get("topic") or "").strip()
    category = str(raw.get("category") or "").strip()
    status = str(raw.get("status") or "open").strip()
    if not topic or category not in VALID_CATEGORIES:
        return None
    if status not in VALID_STATUSES:
        status = "open"
    tid = str(raw.get("id") or "").strip() or uuid.uuid4().hex[:12]
    try:
        created_ts = float(raw.get("created_ts", 0.0))
        due_after_ts = float(raw.get("due_after_ts", created_ts))
        expires_ts = float(raw.get("expires_ts", created_ts))
        asked_ts = float(raw.get("asked_ts", 0.0))
    except (TypeError, ValueError):
        return None
    return {
        "id": tid,
        "topic": _trim_topic(topic),
        "category": category,
        "status": status,
        "created_ts": created_ts,
        "due_after_ts": due_after_ts,
        "expires_ts": expires_ts,
        "asked_ts": asked_ts,
    }


def load_threads(app_dir: str | os.PathLike[str]) -> list[dict[str, Any]]:
    """读取惦记清单；文件不存在或损坏时返回空列表。"""
    data = json_store.load(threads_path(app_dir), default=[])
    if isinstance(data, dict):
        data = data.get("threads", [])
    if not isinstance(data, list):
        return []
    result: list[dict[str, Any]] = []
    for item in data:
        rec = _normalize_record(item)
        if rec is not None:
            result.append(rec)
    return result


def save_threads(app_dir: str | os.PathLike[str], threads: list[dict[str, Any]]) -> None:
    """原子保存惦记清单。"""
    cleaned: list[dict[str, Any]] = []
    for item in threads or ():
        rec = _normalize_record(item)
        if rec is not None:
            cleaned.append(rec)
    json_store.save(threads_path(app_dir), cleaned, indent=2)


def _trim_topic(text: str) -> str:
    """清理口语前缀并截断到 MAX_TOPIC_LEN 字以内。"""
    s = re.sub(r"\s+", " ", (text or "").strip())
    s = _LEADING_FILLER_RE.sub("", s).strip()
    s = _TRAILING_PUNCT_RE.sub("", s).strip()
    if len(s) <= MAX_TOPIC_LEN:
        return s
    return s[: MAX_TOPIC_LEN - 1].rstrip() + "…"


def _compute_window(category: str, clause: str, now_ts: float) -> tuple[float, float]:
    """按事件类别与时间词推导 (due_after_ts, expires_ts)。"""
    has_future = bool(_FUTURE_TIME_RE.search(clause))
    if category in ("health", "mood"):
        if has_future and category == "health":
            return now_ts + 8 * 3600.0, now_ts + 72 * 3600.0
        return now_ts + 4 * 3600.0, now_ts + 48 * 3600.0
    if category == "work":
        expire_h = 72.0 if has_future else 48.0
        return now_ts + 8 * 3600.0, now_ts + expire_h * 3600.0
    # event
    return now_ts + 8 * 3600.0, now_ts + 72 * 3600.0


def _match_categories(clause: str) -> list[str]:
    """返回子句命中的所有类别（按优先级排序）。"""
    hits: list[str] = []
    for cat, pat in _CATEGORY_PATTERNS:
        if pat.search(clause):
            hits.append(cat)
    return hits


def _extract_keywords(text: str, category: str) -> set[str]:
    """提取指定类别下命中的关键词集合，用于语义去重。"""
    for cat, pat in _CATEGORY_PATTERNS:
        if cat == category:
            return {m.group(0).lower() for m in pat.finditer(text or "")}
    return set()


def _make_candidate(category: str, clause: str, now_ts: float) -> dict[str, Any] | None:
    topic = _trim_topic(clause)
    if len(topic) < 2:
        return None
    due_ts, exp_ts = _compute_window(category, topic, now_ts)
    return {
        "id": uuid.uuid4().hex[:12],
        "topic": topic,
        "category": category,
        "status": "open",
        "created_ts": now_ts,
        "due_after_ts": due_ts,
        "expires_ts": exp_ts,
        "asked_ts": 0.0,
    }


def extract_thread_candidates(text: str, *, now: float | None = None) -> list[dict[str, Any]]:
    """0ms 本地正则/启发式提取中文生活悬念事件候选列表。"""
    if not text or not isinstance(text, str):
        return []
    now_ts = float(time.time() if now is None else now)
    candidates: list[dict[str, Any]] = []
    seen_cats_in_utterance: list[dict[str, Any]] = []

    for sent in _SENTENCE_SPLIT_RE.split(text.strip()):
        sent = sent.strip()
        if len(sent) < 2:
            continue
        cats = _match_categories(sent)
        if not cats:
            continue
        if len(cats) == 1:
            cand = _make_candidate(cats[0], sent, now_ts)
            if cand and not any(_is_similar_thread(cand, prev) for prev in seen_cats_in_utterance):
                candidates.append(cand)
                seen_cats_in_utterance.append(cand)
            continue
        # 同句命中多类时按逗号拆分，尽量保留各自上下文
        claimed_cats: set[str] = set()
        for sub in _CLAUSE_SPLIT_RE.split(sent):
            sub = sub.strip()
            if len(sub) < 2:
                continue
            sub_cats = _match_categories(sub)
            if not sub_cats:
                continue
            cat = sub_cats[0]
            if cat in claimed_cats:
                continue
            claimed_cats.add(cat)
            cand = _make_candidate(cat, sub, now_ts)
            if cand and not any(_is_similar_thread(cand, prev) for prev in seen_cats_in_utterance):
                candidates.append(cand)
                seen_cats_in_utterance.append(cand)
    return candidates


def _normalize_topic(topic: str) -> str:
    s = _NORM_STRIP_RE.sub("", (topic or "").lower())
    s = _NORM_STOP_RE.sub("", s)
    return s


def _char_bigrams(s: str) -> set[str]:
    if len(s) < 2:
        return {s} if s else set()
    return {s[i : i + 2] for i in range(len(s) - 1)}


def _is_similar_thread(cand: dict[str, Any], existing: dict[str, Any]) -> bool:
    """判断候选事件与已有活跃事件是否指向同一件事。"""
    n1 = _normalize_topic(cand.get("topic", ""))
    n2 = _normalize_topic(existing.get("topic", ""))
    if n1 and n2:
        if n1 == n2:
            return True
        shorter, longer = (n1, n2) if len(n1) <= len(n2) else (n2, n1)
        if len(shorter) >= 2 and shorter in longer:
            return True
        b1, b2 = _char_bigrams(n1), _char_bigrams(n2)
        union = b1 | b2
        if union and (len(b1 & b2) / len(union)) >= 0.45:
            return True
    cat = cand.get("category")
    if cat and cat == existing.get("category"):
        kw1 = _extract_keywords(cand.get("topic", ""), cat)
        kw2 = _extract_keywords(existing.get("topic", ""), cat)
        if kw1 and kw2 and (kw1 & kw2):
            return True
    return False


def _expire_open_threads(threads: list[dict[str, Any]], now_ts: float) -> bool:
    """把已过期的 open 线程标记为 expired，返回是否发生变更。"""
    changed = False
    for t in threads:
        if t.get("status") == "open" and now_ts > float(t.get("expires_ts", 0.0)):
            t["status"] = "expired"
            changed = True
    return changed


def record_utterance_threads(
    app_dir: str | os.PathLike[str],
    text: str,
    *,
    now: float | None = None,
) -> list[dict[str, Any]]:
    """提取并去重记录用户话语中的惦记事项，活跃上限 12 条，原子落盘。"""
    now_ts = float(time.time() if now is None else now)
    candidates = extract_thread_candidates(text, now=now_ts)
    if not candidates:
        return []

    threads = load_threads(app_dir)
    _expire_open_threads(threads, now_ts)

    active = [t for t in threads if t.get("status") in ("open", "asked")]
    closed = [t for t in threads if t.get("status") not in ("open", "asked")]

    added: list[dict[str, Any]] = []
    for cand in candidates:
        if any(_is_similar_thread(cand, ex) for ex in active):
            continue
        active.append(cand)
        added.append(cand)

    if not added:
        return []

    if len(active) > MAX_ACTIVE_THREADS:
        active.sort(
            key=lambda t: (
                0 if t.get("status") == "open" else 1,
                -float(t.get("created_ts", 0.0)),
            )
        )
        active = active[:MAX_ACTIVE_THREADS]

    if len(closed) > MAX_CLOSED_THREADS:
        closed.sort(key=lambda t: float(t.get("created_ts", 0.0)))
        closed = closed[-MAX_CLOSED_THREADS:]

    save_threads(app_dir, active + closed)
    return added


def pick_due_thread(
    app_dir: str | os.PathLike[str],
    *,
    now: float | None = None,
) -> dict[str, Any] | None:
    """清理过期线程，返回当前到期且优先级最高的 open 线程。"""
    now_ts = float(time.time() if now is None else now)
    threads = load_threads(app_dir)
    if not threads:
        return None

    if _expire_open_threads(threads, now_ts):
        save_threads(app_dir, threads)

    due = [
        t
        for t in threads
        if t.get("status") == "open"
        and float(t.get("due_after_ts", 0.0)) <= now_ts <= float(t.get("expires_ts", 0.0))
    ]
    if not due:
        return None

    due.sort(
        key=lambda t: (
            CATEGORY_PRIORITY.get(str(t.get("category")), 99),
            -float(t.get("created_ts", 0.0)),
        )
    )
    return dict(due[0])


def mark_thread_asked(
    app_dir: str | os.PathLike[str],
    thread_id: str,
    *,
    now: float | None = None,
) -> bool:
    """将指定线程标记为已关心（asked），防止重复追问。"""
    if not thread_id:
        return False
    now_ts = float(time.time() if now is None else now)
    threads = load_threads(app_dir)
    for t in threads:
        if t.get("id") == thread_id:
            t["status"] = "asked"
            t["asked_ts"] = now_ts
            save_threads(app_dir, threads)
            return True
    return False


def resolve_thread(app_dir: str | os.PathLike[str], thread_id: str) -> bool:
    """将指定线程标记为已了结（resolved）。"""
    if not thread_id:
        return False
    threads = load_threads(app_dir)
    for t in threads:
        if t.get("id") == thread_id:
            t["status"] = "resolved"
            save_threads(app_dir, threads)
            return True
    return False


def build_followup_hint(thread: dict[str, Any] | None) -> str:
    """生成 1 行动态用户侧提示，供陪伴角色自然顺嘴关心一句。"""
    if not thread or not isinstance(thread, dict):
        return ""
    topic = _trim_topic(str(thread.get("topic") or ""))
    if not topic:
        return ""
    return (
        f"[你一直惦记着Ta之前提到过：「{topic}」，"
        "如果时机自然，可以轻描淡写顺嘴关心一句进展，不要生硬拷问]"
    )
