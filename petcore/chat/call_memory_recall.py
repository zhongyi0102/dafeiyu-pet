# -*- coding: utf-8 -*-
"""Live voice-call local memory recall (zero network, zero Qt).

Performs millisecond lexical + recency + importance recall across
memory.json, recent diary markdown files, and memory_digest.json,
formatting a compact 1-line dynamic hint for user-turn injection
without mutating the static system prompt prefix.
"""
from __future__ import annotations

import datetime as _dt
import json
import math
import os
import re
import time

_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
_ASCII_RE = re.compile(r"[a-z0-9]+")
_NORM_RE = re.compile(r"[\s\W_]+", re.UNICODE)
_DIARY_HHMM_RE = re.compile(r"^\d{2}:\d{2}\s+")
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_WEEK_RE = re.compile(r"^(\d{4})-W(\d{2})$")
_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")

_CN_STOPWORDS = frozenset(
    "的了呢吗呀啊哦嗯哈呵嘛吧啦哇哟嘿哎喂唔呃噢唉"
    "我你他她它咱是在有就也都还很太这那哪"
    "把被让给和与跟或而但之乎者也个些么"
)

_EN_STOPWORDS = frozenset({
    "a", "an", "the", "is", "are", "am", "was", "were", "be",
    "to", "of", "in", "on", "at", "by", "for", "with", "it",
    "this", "that", "and", "or", "but", "if", "so", "as",
    "i", "you", "he", "she", "we", "they", "me", "my", "your",
    "ok", "okay", "yes", "no", "oh", "um", "uh", "hi", "hello",
})

_GENERIC_UTTERANCES = frozenset({
    "好", "好的", "好呀", "好啊", "好吧", "好哒", "好的呢", "好嘞",
    "行", "行的", "行吧", "可以", "可以的", "收到", "明白", "知道了",
    "知道", "懂了", "没问题", "没事", "没关系", "算了", "没事儿",
    "谢谢", "感谢", "多谢", "不客气", "晚安", "早安", "拜拜", "再见",
    "哈哈", "哈哈哈", "哈哈哈哈", "嘿嘿", "嘻嘻", "呵呵",
    "嗯", "嗯嗯", "嗯哼", "哦", "哦哦", "噢", "啊", "啊啊",
    "是", "是的", "对", "对的", "没错", "确实", "真的吗",
    "ok", "okay", "yes", "no", "yeah", "yep", "nope", "hi", "hello",
})

_SOURCE_PRIORITY = {"memory": 0, "diary": 1, "digest": 2}
_HINT_PREFIX = "[脑海里自然想起的相关往事："
_HINT_SUFFIX = "（仅在贴合话题时自然带出，不要生硬背诵）]"
_SHORT_PREFIX = "[相关往事："
_SHORT_SUFFIX = "]"

_MAX_DIARY_DAYS = 14
_MAX_DIGEST_DAYS = 14
_MAX_DIGEST_WEEKS = 8
_MAX_DIGEST_MONTHS = 6


def _tokenize(text: str) -> set[str]:
    """Extract Chinese bigrams (splitting on stopwords) and ASCII words."""
    if not text:
        return set()
    lower = str(text).lower()
    tokens: set[str] = set()

    for word in _ASCII_RE.findall(lower):
        if word in _EN_STOPWORDS:
            continue
        if len(word) >= 2 or word.isdigit():
            tokens.add(word)

    for run in _CJK_RE.findall(lower):
        buf: list[str] = []
        for ch in run:
            if ch in _CN_STOPWORDS:
                if buf:
                    _emit_cjk_segment("".join(buf), tokens)
                    buf.clear()
            else:
                buf.append(ch)
        if buf:
            _emit_cjk_segment("".join(buf), tokens)

    return tokens


def _emit_cjk_segment(seg: str, out: set[str]) -> None:
    if len(seg) == 1:
        out.add(seg)
        return
    for idx in range(len(seg) - 1):
        out.add(seg[idx:idx + 2])


def _normalize_for_dedup(text: str) -> str:
    return _NORM_RE.sub("", str(text or "").lower())


def _is_generic_utterance(utterance: str) -> bool:
    cleaned = _normalize_for_dedup(utterance)
    if not cleaned:
        return True
    if cleaned in _GENERIC_UTTERANCES:
        return True
    if len(cleaned) <= 2 and all(ch in _CN_STOPWORDS for ch in cleaned):
        return True
    return False


def _parse_timestamp(value: str | None) -> float | None:
    """Parse 'YYYY-MM-DD HH:MM:SS', 'YYYY-MM-DD', 'YYYY-Www', or 'YYYY-MM'."""
    s = str(value or "").strip()
    if not s:
        return None
    if len(s) >= 19 and s[4] == "-" and s[7] == "-" and s[10] == " ":
        try:
            dt = _dt.datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S")
            return dt.timestamp()
        except ValueError:
            return None
    if _DAY_RE.match(s[:10]):
        try:
            d = _dt.date.fromisoformat(s[:10])
            return _dt.datetime(d.year, d.month, d.day, 12, 0, 0).timestamp()
        except ValueError:
            return None
    m_week = _WEEK_RE.match(s)
    if m_week:
        try:
            d = _dt.date.fromisocalendar(int(m_week.group(1)), int(m_week.group(2)), 4)
            return _dt.datetime(d.year, d.month, d.day, 12, 0, 0).timestamp()
        except ValueError:
            return None
    m_month = _MONTH_RE.match(s)
    if m_month:
        try:
            year, month = int(m_month.group(1)), int(m_month.group(2))
            return _dt.datetime(year, month, 15, 12, 0, 0).timestamp()
        except ValueError:
            return None
    return None


def _read_json_safe(path: str) -> dict | None:
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _load_memory_candidates(app_dir: str) -> list[dict]:
    paths = [
        os.path.join(app_dir, "data", "memory", "memory.json"),
        os.path.join(app_dir, "memory.json"),
    ]
    data = None
    for path in paths:
        data = _read_json_safe(path)
        if data is not None:
            break
    if not data:
        return []

    raw_items = data.get("memories")
    if not isinstance(raw_items, list):
        return []

    out: list[dict] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        if item.get("superseded_by"):
            continue
        text = " ".join(str(item.get("text") or "").split())
        if not text:
            continue
        ts = _parse_timestamp(item.get("last_access")) or _parse_timestamp(item.get("time"))
        try:
            mention_count = max(0, int(item.get("mention_count") or 0))
        except (TypeError, ValueError):
            mention_count = 0
        out.append({
            "text": text,
            "source": "memory",
            "ts": ts,
            "pinned": bool(item.get("pinned", False)),
            "manual": str(item.get("source") or "").strip().lower() == "manual",
            "mention_count": mention_count,
        })
    return out


def _load_diary_candidates(app_dir: str) -> list[dict]:
    diary_dirs = [
        os.path.join(app_dir, "memory", "diary"),
        os.path.join(app_dir, "data", "memory", "diary"),
    ]
    seen_days: set[str] = set()
    day_files: list[tuple[str, str]] = []
    for ddir in diary_dirs:
        if not os.path.isdir(ddir):
            continue
        try:
            names = os.listdir(ddir)
        except OSError:
            continue
        for name in names:
            if not name.endswith(".md"):
                continue
            day = name[:-3]
            if not _DAY_RE.match(day) or day in seen_days:
                continue
            seen_days.add(day)
            day_files.append((day, os.path.join(ddir, name)))

    day_files.sort(key=lambda pair: pair[0], reverse=True)
    out: list[dict] = []
    for day, fpath in day_files[:_MAX_DIARY_DAYS]:
        ts = _parse_timestamp(day)
        try:
            with open(fpath, "r", encoding="utf-8") as fh:
                content = fh.read()
        except (OSError, ValueError):
            continue
        for raw_line in content.splitlines():
            line = raw_line.strip()
            if not line.startswith("- "):
                continue
            body = _DIARY_HHMM_RE.sub("", line[2:].strip()).strip()
            body = " ".join(body.split())
            if not body:
                continue
            out.append({
                "text": body,
                "source": "diary",
                "ts": ts,
                "pinned": False,
                "manual": False,
                "mention_count": 0,
            })
    return out


def _load_digest_candidates(app_dir: str) -> list[dict]:
    paths = [
        os.path.join(app_dir, "data", "memory", "memory_digest.json"),
        os.path.join(app_dir, "memory_digest.json"),
    ]
    data = None
    for path in paths:
        data = _read_json_safe(path)
        if data is not None:
            break
    if not data:
        return []

    limits = (
        ("day", _MAX_DIGEST_DAYS),
        ("week", _MAX_DIGEST_WEEKS),
        ("month", _MAX_DIGEST_MONTHS),
    )
    out: list[dict] = []
    for bucket_name, max_entries in limits:
        bucket = data.get(bucket_name)
        if not isinstance(bucket, dict):
            continue
        keys = sorted((str(k) for k in bucket.keys()), reverse=True)[:max_entries]
        for key in keys:
            entry = bucket.get(key)
            if not isinstance(entry, dict):
                continue
            raw_text = str(entry.get("text") or "")
            ts = _parse_timestamp(key)
            for raw_line in raw_text.splitlines():
                line = raw_line.strip().lstrip("-•*·").strip()
                line = " ".join(line.split())
                if not line:
                    continue
                out.append({
                    "text": line,
                    "source": "digest",
                    "ts": ts,
                    "pinned": False,
                    "manual": False,
                    "mention_count": 0,
                })
    return out


def _score_candidates(
    candidates: list[dict],
    q_tokens: set[str],
    now_ts: float,
    min_score: float,
) -> list[dict]:
    tokenized: list[tuple[dict, set[str]]] = []
    df: dict[str, int] = {tok: 0 for tok in q_tokens}
    for cand in candidates:
        doc_tokens = _tokenize(cand["text"])
        if not doc_tokens:
            continue
        tokenized.append((cand, doc_tokens))
        for tok in q_tokens:
            if tok in doc_tokens:
                df[tok] += 1

    total_docs = len(tokenized)
    if total_docs == 0:
        return []

    idf = {
        tok: math.log((total_docs + 1.0) / (count + 1.0)) + 1.0
        for tok, count in df.items()
    }
    q_idf_sum = sum(idf.values())
    if q_idf_sum <= 0.0:
        return []

    lex_floor = min_score * 0.5
    scored: list[dict] = []
    for cand, doc_tokens in tokenized:
        overlap = q_tokens & doc_tokens
        if not overlap:
            continue
        hit_idf = sum(idf[tok] for tok in overlap)
        q_coverage = hit_idf / q_idf_sum
        jaccard = len(overlap) / len(q_tokens | doc_tokens)
        lex_score = 0.70 * q_coverage + 0.30 * jaccard
        if lex_score < lex_floor:
            continue

        recency_boost = 0.0
        ts = cand.get("ts")
        if ts is not None:
            age_days = max(0.0, (now_ts - ts) / 86400.0)
            recency_boost = 0.06 / (1.0 + age_days / 14.0)

        importance_boost = 0.0
        if cand.get("pinned"):
            importance_boost += 0.08
        if cand.get("manual"):
            importance_boost += 0.02
        mc = cand.get("mention_count", 0)
        if mc > 0:
            importance_boost += min(0.04, 0.01 * mc)

        total = min(1.0, lex_score + recency_boost + importance_boost)
        if total < min_score:
            continue

        scored.append({
            "text": cand["text"],
            "source": cand["source"],
            "score": round(total, 4),
            "_ts": ts or 0.0,
            "_norm": _normalize_for_dedup(cand["text"]),
            "_tokens": doc_tokens,
        })

    scored.sort(
        key=lambda item: (
            -item["score"],
            _SOURCE_PRIORITY.get(item["source"], 9),
            -item["_ts"],
        )
    )
    return scored


def _is_near_duplicate(cand: dict, chosen: list[dict]) -> bool:
    c_norm = cand["_norm"]
    c_tokens = cand["_tokens"]
    for prev in chosen:
        p_norm = prev["_norm"]
        if c_norm == p_norm:
            return True
        shorter, longer = (c_norm, p_norm) if len(c_norm) <= len(p_norm) else (p_norm, c_norm)
        if len(shorter) >= 4 and shorter in longer:
            return True
        p_tokens = prev["_tokens"]
        if c_tokens and p_tokens:
            union_len = len(c_tokens | p_tokens)
            if union_len > 0 and (len(c_tokens & p_tokens) / union_len) >= 0.75:
                return True
    return False


def recall_memories_for_utterance(
    app_dir: str,
    utterance: str,
    *,
    limit: int = 3,
    min_score: float = 0.18,
    now: float | None = None,
) -> list[dict]:
    """Recall top relevant local memories for a live voice utterance."""
    if not app_dir or not utterance or limit <= 0:
        return []
    root = str(app_dir).strip()
    if not root or not os.path.isdir(root):
        return []
    if _is_generic_utterance(utterance):
        return []

    q_tokens = _tokenize(utterance)
    if not q_tokens:
        return []

    candidates = _load_memory_candidates(root)
    candidates.extend(_load_diary_candidates(root))
    candidates.extend(_load_digest_candidates(root))
    if not candidates:
        return []

    now_ts = time.time() if now is None else float(now)
    scored = _score_candidates(candidates, q_tokens, now_ts, float(min_score))

    chosen: list[dict] = []
    for item in scored:
        if _is_near_duplicate(item, chosen):
            continue
        chosen.append(item)
        if len(chosen) >= limit:
            break

    return [
        {"text": item["text"], "source": item["source"], "score": item["score"]}
        for item in chosen
    ]


def build_live_recall_hint(
    app_dir: str,
    utterance: str,
    *,
    limit: int = 3,
    max_chars: int = 220,
) -> str:
    """Format recalled memories into a compact 1-line dynamic user-side hint."""
    if max_chars <= 0:
        return ""
    hits = recall_memories_for_utterance(app_dir, utterance, limit=limit)
    if not hits:
        return ""

    prefix, suffix = _HINT_PREFIX, _HINT_SUFFIX
    if len(prefix) + len(suffix) + 6 > max_chars:
        prefix, suffix = _SHORT_PREFIX, _SHORT_SUFFIX
    budget = max_chars - len(prefix) - len(suffix)
    if budget <= 0:
        return ""

    parts: list[str] = []
    used = 0
    for idx, hit in enumerate(hits, start=1):
        sep = "；" if parts else ""
        label = "%d) " % idx
        text = " ".join(str(hit.get("text") or "").split())
        if not text:
            continue
        piece = sep + label + text
        if used + len(piece) <= budget:
            parts.append(piece)
            used += len(piece)
            continue
        remaining = budget - used - len(sep) - len(label)
        if remaining >= 4:
            parts.append(sep + label + text[:remaining - 1] + "…")
        break

    if not parts:
        return ""
    return prefix + "".join(parts) + suffix
