# -*- coding: utf-8 -*-
"""功能愿望清单与夜间复盘信号分析器（纯 Python 业务逻辑层）。"""
from __future__ import annotations

import copy
import json
import logging
import os
import re
import time
import uuid
from typing import Any

logger = logging.getLogger(__name__)

VALID_STATUSES = ("proposed", "approved", "dismissed", "implemented")
PRIORITY_ORDER = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
MAX_EVIDENCE = 3

_REDACT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{6,}"), "***"),
    (re.compile(r"\bBearer\s+[A-Za-z0-9_\-\.]{8,}", re.IGNORECASE), "Bearer ***"),
    (re.compile(r"(?<![0-9])1[3-9]\d{9}(?![0-9])"), "***"),
    (re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"), "***"),
)

_NORM_STRIP_RE = re.compile(
    r"[\s\-_—–.,，。!！?？:：;；/\\()（）【】\[\]\"'“”‘’]+"
)

_WISH_REQUEST_RE = re.compile(
    r"(?:要是你能|如果能|希望能|能不能加个|能不能加上|能不能加|能不能支持|可不可以加个|怎么没有|为什么没有|要是能)"
    r"\s*([^，。！？?!\r\n]{2,40})"
)
_LEAD_VERB_RE = re.compile(r"^(?:加一个|加个|加上|加入|加|支持|新增一个|新增|增加一个|增加|有个|有)+")
_TAIL_FILLER_RE = re.compile(r"(?:就好了|就好|就太好了|呀|啊|呢|吗|吧|嘛|哦|喔)+$")


def _sanitize_text(text: Any, max_len: int = 200) -> str:
    """脱敏 API Key / 手机号 / 邮箱并规整空白。"""
    raw = str(text or "").strip()
    if not raw:
        return ""
    cleaned = raw
    for pattern, repl in _REDACT_PATTERNS:
        cleaned = pattern.sub(repl, cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if max_len > 0 and len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip()
    return cleaned


def _normalize_title(title: str) -> str:
    """生成用于去重的归一化标题键。"""
    return _NORM_STRIP_RE.sub("", title.strip().lower())


def _compute_priority(votes: int) -> str:
    """按票数自动计算优先级：votes >= 3 -> P1，否则 P2。"""
    return "P1" if votes >= 3 else "P2"


def _atomic_write_json(path: str, payload: dict[str, Any]) -> None:
    """原子写 JSON 文件，避免半截写入损坏数据。"""
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = f"{path}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
    except Exception as exc:
        logger.debug("atomic write feature wishlist failed: %s", exc)
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception as cleanup_exc:
            logger.debug("cleanup temp wishlist file failed: %s", cleanup_exc)
        raise


class FeatureWishlist:
    """功能愿望清单持久化管理类。"""

    def __init__(self, data_dir: str) -> None:
        self.data_dir = os.path.abspath(data_dir)
        self.file_path = os.path.join(self.data_dir, "feature_wishlist.json")
        self._items: list[dict[str, Any]] = self._load()

    def _load(self) -> list[dict[str, Any]]:
        if not os.path.exists(self.file_path):
            return []
        try:
            with open(self.file_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict) and isinstance(data.get("items"), list):
                return [item for item in data["items"] if isinstance(item, dict)]
            if isinstance(data, list):
                return [item for item in data if isinstance(item, dict)]
        except Exception as exc:
            logger.debug("load feature wishlist failed (%s): %s", self.file_path, exc)
        return []

    def _save(self) -> None:
        _atomic_write_json(self.file_path, {"version": 1, "items": self._items})

    def _find_by_norm(self, norm_title: str) -> dict[str, Any] | None:
        for item in self._items:
            existing_norm = item.get("norm_title") or _normalize_title(str(item.get("title", "")))
            if existing_norm == norm_title:
                return item
        return None

    def add_or_bump(
        self,
        title: str,
        reason: str,
        *,
        category: str = "capability",
        evidence: str = "",
        now: float | None = None,
    ) -> dict[str, Any]:
        """新增愿望或按归一化标题去重加票。"""
        clean_title = _sanitize_text(title, max_len=80)
        if not clean_title:
            raise ValueError("title cannot be empty")
        clean_reason = _sanitize_text(reason, max_len=200)
        clean_category = _sanitize_text(category, max_len=40) or "capability"
        clean_evidence = _sanitize_text(evidence, max_len=120)
        norm = _normalize_title(clean_title)
        ts = float(now) if now is not None else time.time()

        existing = self._find_by_norm(norm)
        if existing is not None:
            votes = int(existing.get("votes", 1)) + 1
            existing["votes"] = votes
            existing["last_seen"] = ts
            existing["priority"] = _compute_priority(votes)
            if clean_reason and not existing.get("reason"):
                existing["reason"] = clean_reason
            ev_list = list(existing.get("evidence") or [])
            if clean_evidence and clean_evidence not in ev_list:
                ev_list.append(clean_evidence)
            existing["evidence"] = ev_list[-MAX_EVIDENCE:]
            self._save()
            return copy.deepcopy(existing)

        item: dict[str, Any] = {
            "id": f"wish_{uuid.uuid4().hex[:10]}",
            "title": clean_title,
            "norm_title": norm,
            "reason": clean_reason,
            "category": clean_category,
            "status": "proposed",
            "votes": 1,
            "priority": _compute_priority(1),
            "evidence": [clean_evidence] if clean_evidence else [],
            "first_seen": ts,
            "last_seen": ts,
        }
        self._items.append(item)
        self._save()
        return copy.deepcopy(item)

    def set_status(self, item_id: str, status: str) -> bool:
        """更新愿望条目状态。"""
        if status not in VALID_STATUSES:
            logger.debug("invalid wishlist status: %s", status)
            return False
        for item in self._items:
            if item.get("id") == item_id:
                item["status"] = status
                item["updated_at"] = time.time()
                self._save()
                return True
        logger.debug("wishlist item not found: %s", item_id)
        return False

    def list_items(self, status: str | None = "proposed", limit: int = 10) -> list[dict[str, Any]]:
        """按优先级与票数降序列出愿望条目。"""
        if limit <= 0:
            return []
        if status is None:
            matched = list(self._items)
        else:
            matched = [item for item in self._items if item.get("status") == status]
        matched.sort(
            key=lambda it: (
                PRIORITY_ORDER.get(str(it.get("priority", "P2")), 99),
                -int(it.get("votes", 0)),
                -float(it.get("last_seen", 0.0)),
            )
        )
        return [copy.deepcopy(item) for item in matched[:limit]]


def _analyze_failures(failures: list[dict[str, Any]]) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    display_names: dict[str, str] = {}
    errors_by_mod: dict[str, list[str]] = {}
    order: list[str] = []

    for entry in failures or []:
        if not isinstance(entry, dict):
            continue
        raw_mod = (
            entry.get("module")
            or entry.get("engine")
            or entry.get("component")
            or entry.get("name")
            or ""
        )
        clean_mod = _sanitize_text(raw_mod, max_len=60)
        if not clean_mod:
            continue
        norm = _normalize_title(clean_mod)
        if norm not in counts:
            counts[norm] = 0
            display_names[norm] = clean_mod
            errors_by_mod[norm] = []
            order.append(norm)
        counts[norm] += 1
        err_text = _sanitize_text(
            entry.get("error") or entry.get("message") or entry.get("reason") or "",
            max_len=80,
        )
        if err_text and err_text not in errors_by_mod[norm]:
            errors_by_mod[norm].append(err_text)

    proposals: list[dict[str, Any]] = []
    for norm in order:
        cnt = counts[norm]
        if cnt < 2:
            continue
        mod_name = display_names[norm]
        samples = errors_by_mod[norm][:2]
        evidence = _sanitize_text("; ".join(samples), max_len=120) or f"{mod_name} 当日失败 {cnt} 次"
        proposals.append(
            {
                "title": f"提升 {mod_name} 稳定性",
                "reason": f"{mod_name} 当天失败 {cnt} 次，建议排查并增强容错",
                "category": "stability",
                "evidence": evidence,
                "count": cnt,
                "source": "failures",
            }
        )
    return proposals


def _analyze_ignored_topics(ignored_topics: list[str]) -> list[dict[str, Any]]:
    max_streaks: dict[str, int] = {}
    display_names: dict[str, str] = {}
    order: list[str] = []
    prev_norm = ""
    current_streak = 0

    for raw_topic in ignored_topics or []:
        clean_topic = _sanitize_text(raw_topic, max_len=60)
        if not clean_topic:
            prev_norm = ""
            current_streak = 0
            continue
        norm = _normalize_title(clean_topic)
        if norm == prev_norm:
            current_streak += 1
        else:
            prev_norm = norm
            current_streak = 1
        if norm not in display_names:
            display_names[norm] = clean_topic
            order.append(norm)
        if current_streak > max_streaks.get(norm, 0):
            max_streaks[norm] = current_streak

    candidates: list[dict[str, Any]] = []
    for norm in order:
        streak = max_streaks.get(norm, 0)
        if streak < 2:
            continue
        topic = display_names[norm]
        candidates.append(
            {
                "topic": topic,
                "kind": "reduce_proactive_topic",
                "streak": streak,
                "confident": False,
                "needs_confirmation": True,
                "question": f"最近我提「{topic}」时你好像不太想聊，以后要不要少提这个话题？",
                "evidence": f"主动话题「{topic}」连续被忽略 {streak} 次",
            }
        )
    return candidates


def _analyze_chat_requests(chat_requests: list[str]) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    display_names: dict[str, str] = {}
    examples: dict[str, list[str]] = {}
    order: list[str] = []

    for raw_msg in chat_requests or []:
        clean_msg = _sanitize_text(raw_msg, max_len=160)
        if not clean_msg:
            continue
        match = _WISH_REQUEST_RE.search(clean_msg)
        if not match:
            continue
        phrase = _TAIL_FILLER_RE.sub("", match.group(1).strip()).strip()
        phrase = _LEAD_VERB_RE.sub("", phrase).strip()
        if len(phrase) < 2:
            continue
        norm = _normalize_title(phrase)
        if not norm:
            continue
        if norm not in counts:
            counts[norm] = 0
            display_names[norm] = phrase
            examples[norm] = []
            order.append(norm)
        counts[norm] += 1
        if clean_msg not in examples[norm]:
            examples[norm].append(clean_msg)

    proposals: list[dict[str, Any]] = []
    for norm in order:
        cnt = counts[norm]
        if cnt < 2:
            continue
        feature = display_names[norm]
        proposals.append(
            {
                "title": f"支持{feature}",
                "reason": f"用户在聊天中多次（{cnt} 次）表达希望具备「{feature}」",
                "category": "capability",
                "evidence": _sanitize_text(" | ".join(examples[norm][:2]), max_len=120),
                "count": cnt,
                "source": "chat_requests",
            }
        )
    return proposals


def analyze_daily_signals(
    *,
    failures: list[dict[str, Any]],
    ignored_topics: list[str],
    chat_requests: list[str],
    now: float | None = None,
) -> dict[str, Any]:
    """无副作用的夜间复盘分析器（纯规则 + 频次统计，不调 LLM）。"""
    ts = float(now) if now is not None else time.time()
    stability_proposals = _analyze_failures(failures)
    habit_candidates = _analyze_ignored_topics(ignored_topics)
    feature_proposals = _analyze_chat_requests(chat_requests)
    return {
        "analyzed_at": ts,
        "habit_candidates": habit_candidates,
        "wishlist_proposals": stability_proposals + feature_proposals,
    }
