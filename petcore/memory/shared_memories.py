# -*- coding: utf-8 -*-
"""petcore.memory.shared_memories — 共同回忆 / 内部梗 / 歌书自动沉淀（纯 Python 零 Qt）。

以原子 JSON（`memory/shared_memories.json`）沉淀并去重 4 类陪伴共同记忆：
  - `song`：一起听/翻唱过的歌；
  - `media`：聊过的书/电影/动漫/游戏；
  - `joke`：内部梗（自动联动 `relationship_milestones.add_inside_joke`）；
  - `promise`：轻松约定/小仪式。

提供轻量正则自动提取 `extract_shared_memories(user_text, assistant_text)` 与
纯本地低延迟（<5ms）检索 `recall_shared_memories(app_dir, query, limit=3)`。
"""
from __future__ import annotations

import logging
import os
import re
import time
import uuid
from typing import Any

from petcore import json_store
from petcore.memory import relationship_milestones

_log = logging.getLogger(__name__)

SHARED_MEMORIES_FILENAME = "shared_memories.json"
SHARED_CATEGORIES = ("song", "media", "joke", "promise")
CATEGORY_LABELS = {
    "song": "歌",
    "media": "书影番",
    "joke": "梗",
    "promise": "约定",
}
MAX_SHARED_MEMORIES = 120
MAX_TITLE_CHARS = 60
MAX_NOTE_CHARS = 100

_PUNCT_RE = re.compile(r"[\s，。、；：！？,.;:!?「」『』《》\"'（）()【】\[\]…—\-]+")
_WS_RE = re.compile(r"\s+")
_BOOK_TITLE_RE = re.compile(r"《([^《》\n]{1,40})》")
_SONG_CTX_RE = re.compile(r"(听|唱|翻唱|单曲循环|首歌|bgm|歌单|点歌|合唱|音乐|旋律)", re.I)
_MEDIA_CTX_RE = re.compile(r"(看|读|追|补|玩|电影|书|小说|动漫|番剧|番|游戏|漫画|纪录片|剧)")
_BARE_SONG_RE = re.compile(
    r"(?:一起听|翻唱(?:过|了)?|单曲循环|循环播放|合唱(?:过|了)?)(?:一首|那首|这首)?\s*([^\s，。！？；：、]{2,24})"
)
_BARE_MEDIA_RE = re.compile(
    r"(?:一起看|在追|在看|刚看完|刚读完|一起玩)(?:一部|那部|这部|一本)?\s*(?:电影|番|动漫|小说|书|游戏)?\s*([^\s，。！？；：、]{2,24})"
)
_JOKE_RE = re.compile(
    r"(?:我们的(?:专属)?(?:内部)?梗|以后(?:我们的)?暗号(?:就是|叫)|这个梗(?:叫|就是)?|外号(?:叫|就是))[：:「『\"“]?\s*([^，。！？\n」』\"”]{2,40})"
)
_PROMISE_RE = re.compile(
    r"(?:说好了|拉钩|约定(?:好)?|下次一起|周末一起|明晚一起|以后每天|以后周末)\s*([^。！？\n]{2,44})"
)

_CAT_QUERY_HINTS: dict[str, re.Pattern[str]] = {
    "song": re.compile(r"(歌|听|唱|翻唱|曲|音乐|bgm|单曲)", re.I),
    "media": re.compile(r"(电影|书|小说|动漫|番|游戏|剧|漫画|看什么|读什么)"),
    "joke": re.compile(r"(梗|暗号|外号|笑死|默契)"),
    "promise": re.compile(r"(约定|说好|拉钩|周末|下次|仪式|一起)"),
}
_ASCII_TOKEN_RE = re.compile(r"[a-z0-9]{2,}", re.I)


def _resolve_now(now: float | None) -> float:
    if now is None:
        return time.time()
    try:
        return float(now)
    except (TypeError, ValueError):
        return time.time()


def _clean_text(value: Any, limit: int) -> str:
    if value is None:
        return ""
    return _WS_RE.sub(" ", str(value)).strip()[:limit].strip()


def _norm_key(text: str) -> str:
    return _PUNCT_RE.sub("", _clean_text(text, MAX_TITLE_CHARS)).lower()


def shared_memories_path(app_dir: str | os.PathLike[str]) -> str:
    """返回共同回忆存储路径：`memory/shared_memories.json`。"""
    base = os.fspath(app_dir) if app_dir else ""
    return os.path.join(base, "memory", SHARED_MEMORIES_FILENAME)


def _normalize_record(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    cat = str(raw.get("category") or "").strip().lower()
    if cat not in SHARED_CATEGORIES:
        return None
    title = _clean_text(raw.get("title"), MAX_TITLE_CHARS)
    key = _norm_key(title)
    if not title or not key:
        return None
    note = _clean_text(raw.get("note"), MAX_NOTE_CHARS)
    try:
        mentions = max(1, int(raw.get("mentions", 1)))
    except (TypeError, ValueError):
        mentions = 1
    created = _resolve_now(raw.get("created_at"))
    updated = _resolve_now(raw.get("updated_at") or created)
    rec_id = str(raw.get("id") or "").strip() or uuid.uuid4().hex[:10]
    return {
        "id": rec_id,
        "category": cat,
        "title": title,
        "note": note,
        "norm_key": key,
        "mentions": mentions,
        "created_at": created,
        "updated_at": updated,
    }


def load_shared_memories(app_dir: str | os.PathLike[str]) -> list[dict[str, Any]]:
    """读取共同回忆列表，坏数据自动跳过。"""
    raw = json_store.load(shared_memories_path(app_dir), [])
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in raw:
        rec = _normalize_record(item)
        if rec is None:
            continue
        pair = (rec["category"], rec["norm_key"])
        if pair in seen:
            continue
        seen.add(pair)
        out.append(rec)
    return out[-MAX_SHARED_MEMORIES:]


def save_shared_memories(
    app_dir: str | os.PathLike[str],
    items: list[dict[str, Any]],
) -> None:
    """原子保存共同回忆列表。"""
    cleaned = [rec for item in items if (rec := _normalize_record(item)) is not None]
    if len(cleaned) > MAX_SHARED_MEMORIES:
        cleaned.sort(key=lambda r: (r["updated_at"], r["mentions"]))
        cleaned = cleaned[-MAX_SHARED_MEMORIES:]
    ok = json_store.save(shared_memories_path(app_dir), cleaned)
    if not ok:
        _log.warning("保存共同回忆失败: %s", shared_memories_path(app_dir))


def add_shared_memory(
    app_dir: str | os.PathLike[str],
    category: str,
    title: str,
    *,
    note: str = "",
    now: float | None = None,
) -> dict[str, Any] | None:
    """新增或去重更新一条共同回忆；`joke` 类自动联动 `add_inside_joke`。"""
    cat = str(category or "").strip().lower()
    if cat not in SHARED_CATEGORIES:
        return None
    clean_title = _clean_text(title, MAX_TITLE_CHARS)
    key = _norm_key(clean_title)
    if not clean_title or len(key) < 2:
        return None
    clean_note = _clean_text(note, MAX_NOTE_CHARS)
    ts = _resolve_now(now)

    items = load_shared_memories(app_dir)
    existing: dict[str, Any] | None = None
    for rec in items:
        if rec["category"] == cat and rec["norm_key"] == key:
            existing = rec
            break

    if existing is not None:
        existing["mentions"] = int(existing["mentions"]) + 1
        existing["updated_at"] = ts
        if clean_note and len(clean_note) > len(existing["note"]):
            existing["note"] = clean_note
        target = dict(existing)
    else:
        target = {
            "id": uuid.uuid4().hex[:10],
            "category": cat,
            "title": clean_title,
            "note": clean_note,
            "norm_key": key,
            "mentions": 1,
            "created_at": ts,
            "updated_at": ts,
        }
        items.append(target)

    save_shared_memories(app_dir, items)
    if cat == "joke":
        relationship_milestones.add_inside_joke(app_dir, clean_title)
    return dict(target)


def _extract_from_sentence(sentence: str, out: list[dict[str, str]], seen: set[tuple[str, str]]) -> None:
    def _push(cat: str, raw_title: str) -> None:
        title = _clean_text(raw_title.strip("「」『』《》\"'“”()（）:：，。！？"), MAX_TITLE_CHARS)
        key = _norm_key(title)
        if len(key) < 2 or (cat, key) in seen:
            return
        seen.add((cat, key))
        out.append({"category": cat, "title": title, "note": _clean_text(sentence, MAX_NOTE_CHARS)})

    has_song_ctx = bool(_SONG_CTX_RE.search(sentence))
    has_media_ctx = bool(_MEDIA_CTX_RE.search(sentence))
    book_titles = _BOOK_TITLE_RE.findall(sentence)
    for bt in book_titles:
        if has_song_ctx and not has_media_ctx:
            _push("song", bt)
        elif has_song_ctx and re.search(r"(翻唱|首歌|单曲|合唱|听这首|点歌)", sentence):
            _push("song", bt)
        else:
            _push("media", bt)

    if not book_titles:
        for m in _BARE_SONG_RE.finditer(sentence):
            _push("song", m.group(1))
        for m in _BARE_MEDIA_RE.finditer(sentence):
            _push("media", m.group(1))

    for m in _JOKE_RE.finditer(sentence):
        _push("joke", m.group(1))
    for m in _PROMISE_RE.finditer(sentence):
        _push("promise", m.group(0))


def extract_shared_memories(
    user_text: str,
    assistant_text: str = "",
) -> list[dict[str, str]]:
    """纯规则轻量提取一轮对话中的 4 类共同记忆（零 LLM，延迟 <1ms）。"""
    out: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for block in (user_text, assistant_text):
        text = str(block or "").strip()
        if not text:
            continue
        for seg in re.split(r"[。！？!\?\n]+", text):
            seg_clean = seg.strip()
            if len(seg_clean) >= 3:
                _extract_from_sentence(seg_clean, out, seen)
    return out


def record_shared_memories(
    app_dir: str | os.PathLike[str],
    user_text: str,
    assistant_text: str = "",
    *,
    now: float | None = None,
) -> list[dict[str, Any]]:
    """提取并持久化一轮对话中的共同记忆，返回本次写入/更新的记录列表。"""
    candidates = extract_shared_memories(user_text, assistant_text)
    saved: list[dict[str, Any]] = []
    for cand in candidates:
        rec = add_shared_memory(
            app_dir,
            cand["category"],
            cand["title"],
            note=cand.get("note", ""),
            now=now,
        )
        if rec is not None:
            saved.append(rec)
    return saved


def _char_bigrams(text: str) -> set[str]:
    norm = _norm_key(text)
    if len(norm) < 2:
        return {norm} if norm else set()
    return {norm[i : i + 2] for i in range(len(norm) - 1)}


def _score_memory(rec: dict[str, Any], query: str, q_norm: str, q_bigrams: set[str], q_tokens: set[str]) -> float:
    score = 0.0
    title_norm = rec["norm_key"]
    if title_norm and (title_norm in q_norm or q_norm in title_norm):
        score += 6.0

    rec_bigrams = _char_bigrams(rec["title"] + " " + rec.get("note", ""))
    overlap = len(q_bigrams & rec_bigrams)
    if overlap:
        score += min(4.0, overlap * 1.2)

    rec_tokens = set(_ASCII_TOKEN_RE.findall((rec["title"] + " " + rec.get("note", "")).lower()))
    if q_tokens and rec_tokens:
        score += len(q_tokens & rec_tokens) * 2.0

    cat_re = _CAT_QUERY_HINTS.get(rec["category"])
    if cat_re is not None and cat_re.search(query):
        score += 1.5
    return score


def recall_shared_memories(
    app_dir: str | os.PathLike[str],
    query: str = "",
    *,
    limit: int = 3,
    category: str = "",
) -> list[dict[str, Any]]:
    """按当前话题快速检索相关共同记忆（纯本地 <5ms）。"""
    lim = max(1, min(20, int(limit)))
    items = load_shared_memories(app_dir)
    if category:
        cat_norm = str(category).strip().lower()
        items = [r for r in items if r["category"] == cat_norm]
    if not items:
        return []

    q = str(query or "").strip()
    if not q:
        items.sort(key=lambda r: (r["updated_at"], r["mentions"]), reverse=True)
        return items[:lim]

    q_norm = _norm_key(q)
    q_bigrams = _char_bigrams(q)
    q_tokens = set(_ASCII_TOKEN_RE.findall(q.lower()))
    scored: list[tuple[float, float, int, dict[str, Any]]] = []
    for rec in items:
        sc = _score_memory(rec, q, q_norm, q_bigrams, q_tokens)
        if sc > 0.0:
            scored.append((sc, float(rec["updated_at"]), int(rec["mentions"]), rec))

    scored.sort(key=lambda t: (t[0], t[1], t[2]), reverse=True)
    return [t[3] for t in scored[:lim]]


def format_shared_memories_hint(
    items: list[dict[str, Any]],
    *,
    max_chars: int = 120,
) -> str:
    """将召回的共同回忆格式化为紧凑单行提示。"""
    if not items or max_chars <= 0:
        return ""
    prefix = "[共同回忆] "
    if len(prefix) >= max_chars:
        return prefix[:max_chars]

    parts: list[str] = []
    used = len(prefix)
    for rec in items:
        label = CATEGORY_LABELS.get(str(rec.get("category") or ""), "回忆")
        title = _clean_text(rec.get("title"), 36)
        if not title:
            continue
        seg = f"{label}：{title}"
        sep = 1 if parts else 0
        if used + sep + len(seg) <= max_chars:
            parts.append(seg)
            used += sep + len(seg)
        elif not parts:
            avail = max_chars - len(prefix) - 1
            if avail >= 3:
                parts.append(seg[:avail] + "…")
            break
        else:
            break
    return f"{prefix}{'；'.join(parts)}" if parts else ""
