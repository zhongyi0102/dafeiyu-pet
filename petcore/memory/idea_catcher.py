# -*- coding: utf-8 -*-
"""碎片想法捕手（纯 Python 业务逻辑层）。"""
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

VALID_CATEGORIES = ("buy", "idea", "memo")
CATEGORY_LABELS: dict[str, str] = {
    "buy": "想买 / 囤货",
    "idea": "灵感 / 点子",
    "memo": "备忘 / 别忘了",
}

_REDACT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{6,}"), "***"),
    (re.compile(r"\bBearer\s+[A-Za-z0-9_\-\.]{6,}", re.IGNORECASE), "***"),
    (re.compile(r"(?<![0-9])1[3-9]\d{9}(?![0-9])"), "***"),
    (re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"), "***"),
)

_NORM_STRIP_RE = re.compile(
    r"[\s\-_—–.,，。!！?？:：;；/\\()（）【】\[\]\"'“”‘’]+"
)
_LEAD_STRIP_RE = re.compile(r"^[\s:：,，、\-—–]+")
_TAIL_STRIP_RE = re.compile(r"[\s，。！？?!、；;：:~～呀啊呢吗吧嘛哦喔啦]+$")

_CAPTURE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "buy",
        re.compile(
            r"(?:想买(?:一个|个|点|些)?|准备囤货|要囤货|囤点|囤货|加(?:进|入)?购物车)"
            r"\s*[:：，,]?\s*([^。！？?!\r\n]{2,60})"
        ),
    ),
    (
        "buy",
        re.compile(
            r"把\s*([^，。！？?!\r\n]{2,40}?)\s*加(?:进|入)?购物车"
        ),
    ),
    (
        "idea",
        re.compile(
            r"(?:有个(?:好)?灵感|突发奇想|突然想到|想到一个?(?:好)?点子|有个(?:好)?点子|新点子)"
            r"\s*[:：，,]?\s*([^。！？?!\r\n]{2,80})"
        ),
    ),
    (
        "memo",
        re.compile(
            r"(?:帮我记一下|帮我记个|记一下|别忘了|不要忘了|提醒我别忘(?:了)?)"
            r"\s*[:：，,]?\s*([^。！？?!\r\n]{2,80})"
        ),
    ),
)


def _sanitize_text(text: Any, max_len: int = 200) -> str:
    """脱敏 sk-... / Bearer / 手机号 / 邮箱并规整空白。"""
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


def _normalize_content(content: str) -> str:
    """生成用于去重的归一化内容键。"""
    return _NORM_STRIP_RE.sub("", content.strip().lower())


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
        logger.debug("atomic write ideas inbox failed (%s): %s", path, exc)
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception as cleanup_exc:
            logger.debug("cleanup temp ideas file failed (%s): %s", tmp_path, cleanup_exc)
        raise


def detect_idea_capture(user_text: str) -> tuple[str, str] | None:
    """轻量正则识别用户随口说的碎片想法，返回 (category, content) 或 None。"""
    text = _sanitize_text(user_text, max_len=240)
    if not text:
        return None
    best_match: tuple[int, str, str] | None = None
    for category, pattern in _CAPTURE_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        raw_content = _LEAD_STRIP_RE.sub("", match.group(1).strip())
        candidate = _TAIL_STRIP_RE.sub("", raw_content).strip()
        if len(candidate) < 2:
            continue
        pos = match.start()
        if best_match is None or pos < best_match[0]:
            best_match = (pos, category, candidate)
    if best_match is None:
        return None
    return best_match[1], best_match[2]


class IdeaCatcher:
    """碎片想法收件箱，持久化到 ideas_inbox.json。"""

    def __init__(self, data_dir: str) -> None:
        self.data_dir = os.path.abspath(data_dir)
        self.file_path = os.path.join(self.data_dir, "ideas_inbox.json")
        self._items: list[dict[str, Any]] = self._load()

    def _load(self) -> list[dict[str, Any]]:
        if not os.path.exists(self.file_path):
            return []
        try:
            with open(self.file_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict) and isinstance(data.get("items"), list):
                return [it for it in data["items"] if isinstance(it, dict)]
            if isinstance(data, list):
                return [it for it in data if isinstance(it, dict)]
        except Exception as exc:
            logger.debug("load ideas inbox failed (%s): %s", self.file_path, exc)
        return []

    def _save(self) -> None:
        _atomic_write_json(self.file_path, {"version": 1, "items": self._items})

    def _find_open_by_norm(self, norm_content: str) -> dict[str, Any] | None:
        for item in self._items:
            if item.get("status") != "open":
                continue
            existing_norm = item.get("norm_content") or _normalize_content(
                str(item.get("content", ""))
            )
            if existing_norm == norm_content:
                return item
        return None

    def add_idea(
        self,
        content: str,
        category: str = "memo",
        now: float | None = None,
    ) -> dict[str, Any]:
        """新增碎片想法，按归一化内容去重并脱敏落盘。"""
        clean_content = _sanitize_text(content, max_len=200)
        if not clean_content:
            raise ValueError("content cannot be empty")
        clean_cat = category if category in VALID_CATEGORIES else "memo"
        norm = _normalize_content(clean_content)
        ts = float(now) if now is not None else time.time()

        existing = self._find_open_by_norm(norm)
        if existing is not None:
            existing["count"] = int(existing.get("count", 1)) + 1
            existing["updated_at"] = ts
            self._save()
            return copy.deepcopy(existing)

        item: dict[str, Any] = {
            "id": f"idea_{uuid.uuid4().hex[:10]}",
            "category": clean_cat,
            "content": clean_content,
            "norm_content": norm,
            "status": "open",
            "count": 1,
            "created_at": ts,
            "updated_at": ts,
        }
        self._items.append(item)
        self._save()
        return copy.deepcopy(item)

    def list_open(
        self,
        category: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """列出未完成的碎片想法，按最近更新时间降序。"""
        if limit <= 0:
            return []
        matched = [
            it
            for it in self._items
            if it.get("status") == "open"
            and (category is None or it.get("category") == category)
        ]
        matched.sort(
            key=lambda it: (
                -float(it.get("updated_at", it.get("created_at", 0.0))),
                -int(it.get("count", 1)),
            )
        )
        return [copy.deepcopy(it) for it in matched[:limit]]

    def mark_done(self, idea_id: str) -> bool:
        """将指定碎片条目标记为已完成。"""
        for item in self._items:
            if item.get("id") == idea_id:
                ts = time.time()
                item["status"] = "done"
                item["done_at"] = ts
                item["updated_at"] = ts
                self._save()
                return True
        logger.debug("idea item not found: %s", idea_id)
        return False

    def format_evening_digest(self, limit: int = 10) -> str:
        """按类别分组输出简洁中文晚间清单，无条目时返回空串。"""
        items = self.list_open(limit=limit)
        if not items:
            return ""
        grouped: dict[str, list[dict[str, Any]]] = {cat: [] for cat in VALID_CATEGORIES}
        for item in items:
            cat = str(item.get("category", "memo"))
            if cat not in grouped:
                cat = "memo"
            grouped[cat].append(item)

        lines: list[str] = ["【今日碎片清单】"]
        for cat in VALID_CATEGORIES:
            bucket = grouped[cat]
            if not bucket:
                continue
            lines.append(f"- {CATEGORY_LABELS[cat]}（{len(bucket)}）")
            for entry in bucket:
                text = _sanitize_text(entry.get("content", ""), max_len=120)
                cnt = int(entry.get("count", 1))
                suffix = f"（提过 {cnt} 次）" if cnt > 1 else ""
                lines.append(f"  · {text}{suffix}")
        return "\n".join(lines)
