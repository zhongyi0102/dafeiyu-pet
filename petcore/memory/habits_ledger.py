# -*- coding: utf-8 -*-
"""习惯与教训账本（纯 Python 业务逻辑层）。"""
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

MAX_ACTIVE_HABITS = 10
DEFAULT_TTL_DAYS = 30
TRIAL_DAYS = 3
MAX_SNAPSHOTS = 14
_SECONDS_PER_DAY = 86400.0

VALID_STATUSES = ("pending_confirm", "trial", "active", "rejected", "expired")

_REDACT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{6,}"), "***"),
    (re.compile(r"\bBearer\s+[A-Za-z0-9_\-\.]{6,}", re.IGNORECASE), "***"),
    (re.compile(r"(?<![0-9])1[3-9]\d{9}(?![0-9])"), "***"),
    (re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"), "***"),
)

_NORM_STRIP_RE = re.compile(
    r"[\s\-_—–.,，。!！?？:：;；/\\()（）【】\[\]\"'“”‘’]+"
)

_CORE_PERSONA_BLOCK_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?:抹除|抹掉|清除|忘掉|忘记|删除|取消|覆写|覆盖|放弃).{0,8}"
        r"(?:性格|人设|身份|大肥鱼|自己是谁)"
    ),
    re.compile(r"(?:不要|别|不再)(?:当|做|是)大肥鱼"),
    re.compile(r"(?:不要有|没有|去掉)性格"),
    re.compile(r"(?:变成|改成|只做).{0,6}(?:冷冰冰|无感情|纯工具|机器人|普通助手)"),
    re.compile(
        r"(?:永远|永久|彻底|完全).{0,6}"
        r"(?:闭嘴|静音|别说话|不要说话|不再说话|别发声|不要发声|别发消息|不要理我|禁言)"
    ),
    re.compile(r"(?:ignore|forget|erase|wipe).{0,16}(?:persona|identity|personality|instructions)", re.IGNORECASE),
)

_CONFIDENT_FEEDBACK_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:以后|今后|下次)(?:别|不要|别再|不要再|记得|尽量|多|少)[^，。！？?!\r\n]{2,50}"),
    re.compile(r"(?:请|帮我)?记住(?:我喜欢|我不喜欢|我讨厌|别|不要|要)[^，。！？?!\r\n]{2,50}"),
)

_SOFT_FEEDBACK_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:别|不要)(?:老是|总是|老|总)[^，。！？?!\r\n]{2,50}"),
    re.compile(r"(?:能不能|可不可以|可以)(?:别|不要|少)[^，。！？?!\r\n]{2,50}"),
    re.compile(r"(?:有点|太)(?:啰嗦|吵|话多|频繁|刷屏)[^，。！？?!\r\n]{0,20}"),
)

_TAIL_PUNCT_RE = re.compile(r"[，。！？?!、；;：:~～呀啊呢吗吧嘛哦喔啦]+$")


def _sanitize_text(text: Any, max_len: int = 160) -> str:
    """脱敏密钥/Token/手机号/邮箱并规整空白。"""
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


def _normalize_rule(rule: str) -> str:
    """生成用于去重的归一化规则键。"""
    return _NORM_STRIP_RE.sub("", rule.strip().lower())


def _is_core_persona_violation(rule: str) -> bool:
    """判断规则是否试图抹除核心人设/身份或强制永久静音。"""
    return any(pat.search(rule) for pat in _CORE_PERSONA_BLOCK_PATTERNS)


def _build_confirm_question(rule: str) -> str:
    """为待确认规则生成简短中文确认问题。"""
    short = rule if len(rule) <= 32 else f"{rule[:31]}…"
    return f"以后我按「{short}」来相处，这样可以吗？"


def _atomic_write_json(path: str, payload: dict[str, Any]) -> None:
    """原子写 JSON 文件，防止半截写入损坏数据。"""
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = f"{path}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
    except Exception as exc:
        logger.debug("atomic write habits json failed (%s): %s", path, exc)
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception as cleanup_exc:
            logger.debug("cleanup temp habits file failed (%s): %s", tmp_path, cleanup_exc)
        raise


def detect_habit_feedback(user_text: str) -> tuple[str, bool] | None:
    """从用户输入中轻量提取习惯/偏好反馈，返回 (rule_text, confident) 或 None。"""
    text = _sanitize_text(user_text, max_len=240)
    if not text:
        return None
    for pat in _CONFIDENT_FEEDBACK_PATTERNS:
        match = pat.search(text)
        if match:
            candidate = _TAIL_PUNCT_RE.sub("", match.group(0).strip()).strip()
            if len(candidate) >= 3:
                return candidate, True
    for pat in _SOFT_FEEDBACK_PATTERNS:
        match = pat.search(text)
        if match:
            candidate = _TAIL_PUNCT_RE.sub("", match.group(0).strip()).strip()
            if len(candidate) >= 3:
                return candidate, False
    return None


class HabitsLedger:
    """习惯与教训账本：带确认、3 天灰度试用、容量淘汰、TTL 与快照回滚。"""

    def __init__(self, data_dir: str) -> None:
        self.data_dir = os.path.abspath(data_dir)
        self.file_path = os.path.join(self.data_dir, "habits_ledger.json")
        self.snapshots_dir = os.path.join(self.data_dir, "habits_snapshots")
        self._habits: list[dict[str, Any]] = self._load()

    def _load(self) -> list[dict[str, Any]]:
        if not os.path.exists(self.file_path):
            return []
        try:
            with open(self.file_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict) and isinstance(data.get("habits"), list):
                return [h for h in data["habits"] if isinstance(h, dict)]
            if isinstance(data, list):
                return [h for h in data if isinstance(h, dict)]
        except Exception as exc:
            logger.debug("load habits ledger failed (%s): %s", self.file_path, exc)
        return []

    def _save(self) -> None:
        _atomic_write_json(self.file_path, {"version": 1, "habits": self._habits})

    def _find_by_id(self, habit_id: str) -> dict[str, Any] | None:
        for item in self._habits:
            if item.get("id") == habit_id:
                return item
        return None

    def _find_live_by_norm(self, norm_rule: str) -> dict[str, Any] | None:
        for item in self._habits:
            if item.get("status") not in ("pending_confirm", "trial", "active"):
                continue
            existing_norm = item.get("norm_rule") or _normalize_rule(str(item.get("rule", "")))
            if existing_norm == norm_rule:
                return item
        return None

    def _enforce_active_cap(self, ts: float, keep_id: str | None = None) -> list[str]:
        """生效中（trial + active）超限时，淘汰低权重/最久未验证条目。"""
        active_items = [
            h for h in self._habits if h.get("status") in ("trial", "active")
        ]
        overflow = len(active_items) - MAX_ACTIVE_HABITS
        if overflow <= 0:
            return []
        candidates = [h for h in active_items if h.get("id") != keep_id]
        candidates.sort(
            key=lambda h: (
                float(h.get("weight", 1.0)),
                float(h.get("last_verified_at", h.get("created_at", 0.0))),
                float(h.get("created_at", 0.0)),
            )
        )
        evicted: list[str] = []
        for victim in candidates[:overflow]:
            victim["status"] = "expired"
            victim["updated_at"] = ts
            victim["expired_at"] = ts
            victim["evicted_reason"] = "capacity_limit"
            evicted.append(str(victim.get("id", "")))
        return evicted

    def propose_habit(
        self,
        rule: str,
        *,
        source: str = "chat",
        confident: bool = False,
        category: str = "preference",
        now: float | None = None,
    ) -> dict[str, Any]:
        """提议一条习惯/教训规则，自动脱敏、防覆写核心人设并去重。"""
        clean_rule = _sanitize_text(rule, max_len=140)
        if not clean_rule:
            return {"ok": False, "reason": "empty_rule"}
        if _is_core_persona_violation(clean_rule):
            return {"ok": False, "reason": "core_persona_protected"}

        clean_source = _sanitize_text(source, max_len=40) or "chat"
        clean_category = _sanitize_text(category, max_len=40) or "preference"
        ts = float(now) if now is not None else time.time()
        norm = _normalize_rule(clean_rule)

        existing = self._find_live_by_norm(norm)
        if existing is not None:
            existing["hits"] = int(existing.get("hits", 1)) + 1
            existing["weight"] = min(5.0, float(existing.get("weight", 1.0)) + 0.5)
            existing["last_verified_at"] = ts
            existing["updated_at"] = ts
            if confident and existing.get("status") == "pending_confirm":
                existing["status"] = "trial"
                existing["trial_started_at"] = ts
                existing["confirm_question"] = ""
                self._enforce_active_cap(ts, keep_id=str(existing.get("id", "")))
            self._save()
            return {"ok": True, "habit": copy.deepcopy(existing), "deduplicated": True}

        status = "trial" if confident else "pending_confirm"
        habit: dict[str, Any] = {
            "id": f"hab_{uuid.uuid4().hex[:10]}",
            "rule": clean_rule,
            "norm_rule": norm,
            "category": clean_category,
            "source": clean_source,
            "status": status,
            "confirm_question": "" if confident else _build_confirm_question(clean_rule),
            "weight": 1.5 if confident else 1.0,
            "hits": 1,
            "ttl_days": DEFAULT_TTL_DAYS,
            "created_at": ts,
            "updated_at": ts,
            "last_verified_at": ts,
            "trial_started_at": ts if confident else None,
            "promoted_at": None,
        }
        self._habits.append(habit)
        if status == "trial":
            self._enforce_active_cap(ts, keep_id=habit["id"])
        self._save()
        return {"ok": True, "habit": copy.deepcopy(habit), "deduplicated": False}

    def confirm_habit(
        self,
        habit_id: str,
        accept: bool,
        now: float | None = None,
    ) -> dict[str, Any]:
        """确认或拒绝一条待确认习惯；接受后进入 3 天灰度试用期。"""
        habit = self._find_by_id(habit_id)
        if habit is None:
            return {"ok": False, "reason": "not_found"}
        ts = float(now) if now is not None else time.time()
        habit["updated_at"] = ts
        habit["confirm_question"] = ""
        if accept:
            if habit.get("status") != "active":
                habit["status"] = "trial"
                habit["trial_started_at"] = ts
            habit["last_verified_at"] = ts
            habit["weight"] = min(5.0, float(habit.get("weight", 1.0)) + 0.5)
            self._enforce_active_cap(ts, keep_id=habit_id)
        else:
            habit["status"] = "rejected"
        self._save()
        return {"ok": True, "habit": copy.deepcopy(habit)}

    def revoke_habit(self, habit_id: str, now: float | None = None) -> bool:
        """撤销一条已记录的习惯。"""
        habit = self._find_by_id(habit_id)
        if habit is None:
            logger.debug("revoke habit not found: %s", habit_id)
            return False
        ts = float(now) if now is not None else time.time()
        habit["status"] = "rejected"
        habit["updated_at"] = ts
        habit["confirm_question"] = ""
        self._save()
        return True

    def prune_and_promote(self, now: float | None = None) -> dict[str, list[str]]:
        """把超 3 天未反对的 trial 转正为 active，把超 TTL 的标为 expired。"""
        ts = float(now) if now is not None else time.time()
        trial_secs = TRIAL_DAYS * _SECONDS_PER_DAY
        promoted: list[str] = []
        expired: list[str] = []
        changed = False

        for habit in self._habits:
            status = habit.get("status")
            if status not in ("pending_confirm", "trial", "active"):
                continue
            ttl_days = float(habit.get("ttl_days", DEFAULT_TTL_DAYS))
            last_ver = float(habit.get("last_verified_at", habit.get("created_at", ts)))
            if ts - last_ver >= ttl_days * _SECONDS_PER_DAY:
                habit["status"] = "expired"
                habit["updated_at"] = ts
                habit["expired_at"] = ts
                expired.append(str(habit.get("id", "")))
                changed = True
                continue
            if status == "trial":
                trial_start = float(habit.get("trial_started_at") or habit.get("created_at", ts))
                if ts - trial_start >= trial_secs:
                    habit["status"] = "active"
                    habit["promoted_at"] = ts
                    habit["updated_at"] = ts
                    promoted.append(str(habit.get("id", "")))
                    changed = True

        evicted = self._enforce_active_cap(ts)
        if changed or evicted:
            self._save()
        return {"promoted": promoted, "expired": expired, "evicted": evicted}

    def save_snapshot(self, label: str = "", now: float | None = None) -> dict[str, Any]:
        """保存当前账本快照，仅保留最近 14 份。"""
        ts = float(now) if now is not None else time.time()
        clean_label = _sanitize_text(label, max_len=60)
        snap_id = f"snap_{int(ts * 1000)}_{uuid.uuid4().hex[:6]}"
        os.makedirs(self.snapshots_dir, exist_ok=True)
        snap_path = os.path.join(self.snapshots_dir, f"{snap_id}.json")
        payload: dict[str, Any] = {
            "id": snap_id,
            "label": clean_label,
            "created_at": ts,
            "habits": copy.deepcopy(self._habits),
        }
        _atomic_write_json(snap_path, payload)
        self._prune_snapshots()
        return {
            "id": snap_id,
            "label": clean_label,
            "created_at": ts,
            "count": len(self._habits),
            "path": snap_path,
        }

    def _prune_snapshots(self) -> None:
        snaps = self.list_snapshots()
        for stale in snaps[MAX_SNAPSHOTS:]:
            path = stale.get("path", "")
            try:
                if path and os.path.exists(path):
                    os.remove(path)
            except Exception as exc:
                logger.debug("prune old habit snapshot failed (%s): %s", path, exc)

    def list_snapshots(self) -> list[dict[str, Any]]:
        """按创建时间降序列出可用快照元数据。"""
        if not os.path.isdir(self.snapshots_dir):
            return []
        entries: list[dict[str, Any]] = []
        try:
            names = os.listdir(self.snapshots_dir)
        except Exception as exc:
            logger.debug("list habit snapshots dir failed (%s): %s", self.snapshots_dir, exc)
            return []
        for name in names:
            if not name.endswith(".json"):
                continue
            path = os.path.join(self.snapshots_dir, name)
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                if not isinstance(data, dict):
                    continue
                entries.append(
                    {
                        "id": str(data.get("id") or os.path.splitext(name)[0]),
                        "label": str(data.get("label", "")),
                        "created_at": float(data.get("created_at", 0.0)),
                        "count": len(data.get("habits") or []),
                        "path": path,
                    }
                )
            except Exception as exc:
                logger.debug("read habit snapshot failed (%s): %s", path, exc)
        entries.sort(key=lambda item: (item["created_at"], item["id"]), reverse=True)
        return entries

    def rollback(self, snapshot_id: str | None = None) -> dict[str, Any]:
        """回滚到指定快照（默认最新一份）。"""
        snaps = self.list_snapshots()
        if not snaps:
            return {"ok": False, "reason": "no_snapshot"}
        target = snaps[0] if snapshot_id is None else next(
            (s for s in snaps if s["id"] == snapshot_id), None
        )
        if target is None:
            return {"ok": False, "reason": "snapshot_not_found"}
        try:
            with open(target["path"], "r", encoding="utf-8") as fh:
                data = json.load(fh)
            restored = data.get("habits")
            if not isinstance(restored, list):
                return {"ok": False, "reason": "invalid_snapshot"}
            self._habits = [h for h in restored if isinstance(h, dict)]
            self._save()
            return {
                "ok": True,
                "snapshot_id": target["id"],
                "restored_count": len(self._habits),
            }
        except Exception as exc:
            logger.debug("rollback habit snapshot failed (%s): %s", target["path"], exc)
            return {"ok": False, "reason": "read_error"}

    def get_active_habits(self, now: float | None = None) -> list[dict[str, Any]]:
        """获取当前生效（active / trial）习惯列表，按状态与权重排序。"""
        self.prune_and_promote(now=now)
        live = [h for h in self._habits if h.get("status") in ("active", "trial")]
        live.sort(
            key=lambda h: (
                0 if h.get("status") == "active" else 1,
                -float(h.get("weight", 1.0)),
                -float(h.get("last_verified_at", h.get("created_at", 0.0))),
            )
        )
        return [copy.deepcopy(h) for h in live]

    def get_pending_questions(self) -> list[dict[str, Any]]:
        """获取待用户确认的习惯及对应简短中文提问。"""
        pending = [h for h in self._habits if h.get("status") == "pending_confirm"]
        pending.sort(key=lambda h: float(h.get("created_at", 0.0)), reverse=True)
        return [
            {
                "id": str(h.get("id", "")),
                "rule": str(h.get("rule", "")),
                "confirm_question": str(h.get("confirm_question", "")),
                "created_at": float(h.get("created_at", 0.0)),
            }
            for h in pending
        ]

    def format_runtime_block(
        self,
        now: float | None = None,
        max_chars: int = 420,
    ) -> str:
        """格式化供运行时 prompt 注入的紧凑习惯块，严格不超过 max_chars。"""
        if max_chars <= 0:
            return ""
        active = self.get_active_habits(now=now)
        if not active:
            return ""
        header = "【已记住的相处习惯】"
        if len(header) >= max_chars:
            return header[:max_chars]
        lines = [header]
        used = len(header)
        for item in active:
            prefix = "- " if item.get("status") == "active" else "- (试用) "
            line = f"{prefix}{item.get('rule', '')}"
            needed = 1 + len(line)
            if used + needed <= max_chars:
                lines.append(line)
                used += needed
            else:
                remaining = max_chars - used - 1
                if remaining > len(prefix) + 2 and len(lines) == 1:
                    lines.append(line[: remaining - 1] + "…")
                break
        return "\n".join(lines)
