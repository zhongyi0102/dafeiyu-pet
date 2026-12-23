# -*- coding: utf-8 -*-
"""petcore.memory.know_me_quiz — 破冰「了解你小问答」（纯 Python 零 Qt）。

以轻松、无压迫感的 8 道生活陪伴小问题逐步了解主人，绝不做效率/工作盘问：
  - 持久化进度至 `memory/know_me_quiz.json`（原子写入）；
  - 支持随时跳过（`skip_question`）、单题回答（`answer_question`）、
    随时重启或补答跳过题（`next_question` / `reset_quiz` / `quiz_progress`）；
  - 回答自动同步写入双时间线 `FactLedger` 与 `user_portrait.observe_portrait`
    （称呼题同时联动 `relationship_milestones.set_nickname`）。
"""
from __future__ import annotations

import logging
import os
import re
import time
from typing import Any

from petcore import json_store
from petcore.memory import relationship_milestones, user_portrait
from petcore.memory.fact_ledger import FactLedger

_log = logging.getLogger(__name__)

QUIZ_FILENAME = "know_me_quiz.json"
MAX_ANSWER_CHARS = 120
_WS_RE = re.compile(r"\s+")

QUIZ_QUESTIONS: tuple[dict[str, str], ...] = (
    {
        "id": "taste",
        "title": "口味偏好",
        "prompt": "悄悄问一句，平时吃东西你是偏爱重口麻辣，还是清淡甜口呀？夜宵最馋哪一口？",
        "fact_entity": "user",
        "fact_attr": "taste_preference",
        "portrait_dim": "likes_dislikes",
        "portrait_prefix": "口味偏好：",
    },
    {
        "id": "taboo",
        "title": "禁忌雷区",
        "prompt": "有没有什么绝对不想踩的雷区——比如讨厌的食物、不爱听的话，或者不想被聊的话题？告诉我我好避开。",
        "fact_entity": "user",
        "fact_attr": "taboo_dislike",
        "portrait_dim": "likes_dislikes",
        "portrait_prefix": "雷区忌口：",
    },
    {
        "id": "sleep_routine",
        "title": "作息习惯",
        "prompt": "你平时大概几点才肯去睡觉呀？是早睡乖宝宝，还是深夜精神满满的夜猫子？",
        "fact_entity": "user",
        "fact_attr": "sleep_routine",
        "portrait_dim": "routine",
        "portrait_prefix": "作息习惯：",
    },
    {
        "id": "music_taste",
        "title": "喜欢的歌/曲风",
        "prompt": "戴上耳机的时候，你最常循环什么曲风或者哪位歌手的歌呀？下次我也能顺着你口味唠。",
        "fact_entity": "user",
        "fact_attr": "music_preference",
        "portrait_dim": "likes_dislikes",
        "portrait_prefix": "常听的歌：",
    },
    {
        "id": "media_taste",
        "title": "喜欢的书/影/番",
        "prompt": "平时放松的时候，你更爱看书、追番、看电影还是打游戏？有没有一部特别喜欢的作品？",
        "fact_entity": "user",
        "fact_attr": "media_preference",
        "portrait_dim": "likes_dislikes",
        "portrait_prefix": "喜欢的作品：",
    },
    {
        "id": "comfort_mode",
        "title": "难过时的陪伴方式",
        "prompt": "如果哪天心情有点闷，你是希望我安安静静听你倒苦水，还是讲点轻松的帮你转移注意力呀？",
        "fact_entity": "user",
        "fact_attr": "comfort_preference",
        "portrait_dim": "comfort_style",
        "portrait_prefix": "安抚偏好：",
    },
    {
        "id": "nickname",
        "title": "喜欢的称呼",
        "prompt": "平时我怎么叫你你会觉得最顺耳、最亲切呀？直接说你喜欢的称呼就行。",
        "fact_entity": "user",
        "fact_attr": "preferred_nickname",
        "portrait_dim": "comfort_style",
        "portrait_prefix": "喜欢的称呼：",
    },
    {
        "id": "little_ritual",
        "title": "在意的小仪式",
        "prompt": "日常生活里有没有什么你特别在意的小仪式？比如早安晚安、睡前听首歌，或者周末的一杯奶茶。",
        "fact_entity": "user",
        "fact_attr": "little_ritual",
        "portrait_dim": "routine",
        "portrait_prefix": "小仪式：",
    },
)

_QUESTION_BY_ID: dict[str, dict[str, str]] = {q["id"]: q for q in QUIZ_QUESTIONS}


def _resolve_now(now: float | None) -> float:
    if now is None:
        return time.time()
    try:
        return float(now)
    except (TypeError, ValueError):
        return time.time()


def _clean_text(value: Any, limit: int = MAX_ANSWER_CHARS) -> str:
    if value is None:
        return ""
    return _WS_RE.sub(" ", str(value)).strip()[:limit].strip()


def quiz_path(app_dir: str | os.PathLike[str]) -> str:
    """返回小问答持久化路径：`memory/know_me_quiz.json`。"""
    base = os.fspath(app_dir) if app_dir else ""
    return os.path.join(base, "memory", QUIZ_FILENAME)


def ledger_db_path(app_dir: str | os.PathLike[str]) -> str:
    """返回双时间线事实账本路径：`memory/facts_ledger.sqlite3`。"""
    base = os.fspath(app_dir) if app_dir else ""
    return os.path.join(base, "memory", "facts_ledger.sqlite3")


def list_questions() -> list[dict[str, str]]:
    """返回全部 8 道题目的浅拷贝列表。"""
    return [dict(q) for q in QUIZ_QUESTIONS]


def get_question(question_id: str) -> dict[str, str] | None:
    """按题目 ID 获取题目定义；不存在返回 None。"""
    q = _QUESTION_BY_ID.get(str(question_id or "").strip())
    return dict(q) if q else None


def _normalize_state(raw: Any) -> dict[str, Any]:
    data = raw if isinstance(raw, dict) else {}
    answers: dict[str, dict[str, Any]] = {}
    raw_ans = data.get("answers")
    if isinstance(raw_ans, dict):
        for qid, rec in raw_ans.items():
            if qid not in _QUESTION_BY_ID:
                continue
            if isinstance(rec, dict):
                text = _clean_text(rec.get("answer"))
                ts = _resolve_now(rec.get("updated_at"))
            else:
                text = _clean_text(rec)
                ts = 0.0
            if text:
                answers[qid] = {"answer": text, "updated_at": ts}

    skipped: list[str] = []
    raw_skip = data.get("skipped")
    if isinstance(raw_skip, list):
        for qid in raw_skip:
            qs = str(qid or "").strip()
            if qs in _QUESTION_BY_ID and qs not in answers and qs not in skipped:
                skipped.append(qs)

    updated = data.get("updated_at")
    try:
        updated_at = float(updated) if updated is not None else 0.0
    except (TypeError, ValueError):
        updated_at = 0.0
    return {"answers": answers, "skipped": skipped, "updated_at": updated_at}


def load_quiz_state(app_dir: str | os.PathLike[str]) -> dict[str, Any]:
    """读取小问答进度状态，损坏或不存在时返回规范空结构。"""
    raw = json_store.load(quiz_path(app_dir), {})
    return _normalize_state(raw)


def save_quiz_state(app_dir: str | os.PathLike[str], state: dict[str, Any]) -> None:
    """原子保存小问答进度状态。"""
    normalized = _normalize_state(state)
    ok = json_store.save(quiz_path(app_dir), normalized)
    if not ok:
        _log.warning("保存了解你小问答进度失败: %s", quiz_path(app_dir))


def quiz_progress(app_dir: str | os.PathLike[str]) -> dict[str, Any]:
    """返回当前小问答的进度摘要。"""
    state = load_quiz_state(app_dir)
    answered_ids = [q["id"] for q in QUIZ_QUESTIONS if q["id"] in state["answers"]]
    skipped_ids = [q["id"] for q in QUIZ_QUESTIONS if q["id"] in state["skipped"]]
    remaining_ids = [
        q["id"]
        for q in QUIZ_QUESTIONS
        if q["id"] not in state["answers"] and q["id"] not in state["skipped"]
    ]
    total = len(QUIZ_QUESTIONS)
    return {
        "total": total,
        "answered": len(answered_ids),
        "skipped": len(skipped_ids),
        "remaining": len(remaining_ids),
        "completed": len(answered_ids) == total,
        "answered_ids": answered_ids,
        "skipped_ids": skipped_ids,
        "remaining_ids": remaining_ids,
    }


def next_question(
    app_dir: str | os.PathLike[str],
    *,
    include_skipped: bool = False,
) -> dict[str, str] | None:
    """返回下一道待答题目；默认先挑未答且未跳过的，全部答完返回 None。"""
    state = load_quiz_state(app_dir)
    answers = state["answers"]
    skipped = set(state["skipped"])
    for q in QUIZ_QUESTIONS:
        qid = q["id"]
        if qid not in answers and qid not in skipped:
            return dict(q)
    if include_skipped:
        for q in QUIZ_QUESTIONS:
            qid = q["id"]
            if qid not in answers:
                return dict(q)
    return None


def skip_question(
    app_dir: str | os.PathLike[str],
    question_id: str,
    *,
    now: float | None = None,
) -> dict[str, Any]:
    """跳过指定题目（已答题目不会被覆盖为跳过），返回最新进度。"""
    qid = str(question_id or "").strip()
    if qid not in _QUESTION_BY_ID:
        return {"ok": False, "reason": "unknown_question", "progress": quiz_progress(app_dir)}
    state = load_quiz_state(app_dir)
    if qid not in state["answers"] and qid not in state["skipped"]:
        state["skipped"].append(qid)
        state["updated_at"] = _resolve_now(now)
        save_quiz_state(app_dir, state)
    return {"ok": True, "question_id": qid, "progress": quiz_progress(app_dir)}


def _write_fact(
    app_dir: str | os.PathLike[str],
    question: dict[str, str],
    answer: str,
    *,
    ledger: FactLedger | None,
    ts: float,
) -> int:
    owns_ledger = ledger is None
    active_ledger = ledger if ledger is not None else FactLedger(ledger_db_path(app_dir))
    try:
        return active_ledger.upsert_fact(
            question["fact_entity"],
            question["fact_attr"],
            answer,
            confidence=0.95,
            source="know_me_quiz",
            now_ts=ts,
        )
    finally:
        if owns_ledger:
            active_ledger.close()


def answer_question(
    app_dir: str | os.PathLike[str],
    question_id: str,
    answer: str,
    *,
    ledger: FactLedger | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """记录单题回答，并自动写入 FactLedger 与 user_portrait。"""
    qid = str(question_id or "").strip()
    question = _QUESTION_BY_ID.get(qid)
    if question is None:
        return {"ok": False, "reason": "unknown_question", "progress": quiz_progress(app_dir)}
    clean = _clean_text(answer, MAX_ANSWER_CHARS)
    if not clean:
        return {"ok": False, "reason": "empty_answer", "progress": quiz_progress(app_dir)}

    ts = _resolve_now(now)
    state = load_quiz_state(app_dir)
    state["answers"][qid] = {"answer": clean, "updated_at": ts}
    state["skipped"] = [s for s in state["skipped"] if s != qid]
    state["updated_at"] = ts
    save_quiz_state(app_dir, state)

    fact_id = _write_fact(app_dir, question, clean, ledger=ledger, ts=ts)
    portrait_text = f"{question['portrait_prefix']}{clean}"
    adopted, _ = user_portrait.observe_portrait(
        app_dir,
        [{"dim": question["portrait_dim"], "text": portrait_text}],
        force=True,
    )
    if qid == "nickname":
        relationship_milestones.set_nickname(app_dir, clean, locked=True)

    return {
        "ok": True,
        "question_id": qid,
        "answer": clean,
        "fact_id": fact_id,
        "portrait_adopted": adopted,
        "progress": quiz_progress(app_dir),
    }


def reset_quiz(
    app_dir: str | os.PathLike[str],
    *,
    clear_skipped_only: bool = False,
    now: float | None = None,
) -> dict[str, Any]:
    """重置小问答进度；`clear_skipped_only=True` 时仅清空跳过记录以方便补答。"""
    ts = _resolve_now(now)
    if clear_skipped_only:
        state = load_quiz_state(app_dir)
        state["skipped"] = []
        state["updated_at"] = ts
    else:
        state = {"answers": {}, "skipped": [], "updated_at": ts}
    save_quiz_state(app_dir, state)
    return quiz_progress(app_dir)
