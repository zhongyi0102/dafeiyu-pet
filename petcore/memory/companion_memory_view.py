# -*- coding: utf-8 -*-
"""自然短句记忆视图层（纯 Python，零 Qt）。

把 MemoryStore 里的记忆自动清洗成面向用户展示的自然短句，
支持直接改写成一句话与彻底遗忘（幂等墓碑，防止旧库/迁移复活）。
"""
from __future__ import annotations

import json
import os
import re
import time
import uuid
from dataclasses import dataclass
from typing import Any

_WS_RE = re.compile(r"\s+")
_PREFIX_RE = re.compile(r"^(?:[-*•·]\s*|(?:记住|记忆|备注|remember)\s*[:：]\s*)", re.I)
_PUNCT_RE = re.compile(r"[\s,，。.!！?？、;；:：\"'“”‘’()（）\[\]【】~～-]+")
_MAX_SENTENCE_LEN = 120

MEMORY_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("all", "全部"),
    ("about_you", "关于你"),
    ("preference", "喜好习惯"),
    ("promise", "共同约定"),
    ("recent", "近期印象"),
)

_PROMISE_KW = ("约定", "一起", "打算", "计划", "周末", "下次", "以后", "明天", "周五", "要去", "记得", "答应", "提醒")
_PREF_KW = ("喜欢", "爱吃", "不吃", "讨厌", "偏好", "习惯", "常喝", "最爱", "忌口", "口味", "听歌", "喝", "咖啡", "奶茶", "辣", "甜")
_ABOUT_KW = ("名字", "叫", "生日", "住在", "老家", "工作", "职业", "专业", "猫", "狗", "宠物", "家人", "朋友", "公司", "学校", "今年", "属")


def classify_memory_category(sentence: str) -> str:
    """纯本地零耗时启发式归类：about_you / preference / promise / recent。"""
    s = str(sentence or "").strip()
    if not s:
        return "recent"
    if any(k in s for k in _PROMISE_KW):
        return "promise"
    if any(k in s for k in _PREF_KW):
        return "preference"
    if any(k in s for k in _ABOUT_KW):
        return "about_you"
    return "recent"


@dataclass(frozen=True)
class NaturalMemoryEntry:
    mem_id: str
    sentence: str
    updated_at: float
    source: str
    category: str = "recent"


def _clean_sentence(text: Any, limit: int = _MAX_SENTENCE_LEN) -> str:
    s = _WS_RE.sub(" ", str(text or "")).strip()
    s = _PREFIX_RE.sub("", s).strip()
    s = s.rstrip("。.;；")
    if len(s) > limit:
        s = s[: max(0, limit - 1)].rstrip("，、 ,.") + "…"
    return s


def _fingerprint(text: Any) -> str:
    return _PUNCT_RE.sub("", str(text or "").lower())


def _parse_ts(raw: Any) -> float:
    if isinstance(raw, (int, float)):
        return float(raw)
    stamp = str(raw or "").strip()
    if not stamp:
        return 0.0
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return time.mktime(time.strptime(stamp[:19], fmt))
        except (ValueError, OverflowError):
            continue
    return 0.0


def _atomic_write(path: str, payload: Any) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = f"{path}.{uuid.uuid4().hex[:8]}.tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _logical_id(raw_id: Any) -> str:
    return f"mem:{int(raw_id)}"


def _parse_id(mem_id: str) -> int | None:
    s = str(mem_id or "").strip()
    if s.lower().startswith("mem:"):
        s = s[4:]
    try:
        return int(s)
    except (TypeError, ValueError):
        return None


class CompanionMemoryView:
    """面向用户的一条一句话记忆视图 + 幂等遗忘墓碑。"""

    def __init__(self, memory_store: Any, app_dir: str) -> None:
        root = str(app_dir or "").strip()
        if not root:
            raise ValueError("CompanionMemoryView 需要 app_dir，不能为空")
        self.memory_store = memory_store
        self.app_dir = root
        self.tombstone_path = os.path.join(root, "memory", "memory_tombstones.json")
        self._tomb: dict[str, list[str]] = self._load_tombstones()

    # ---------- 墓碑 ----------

    def _backup_corrupt_tombstones(self) -> None:
        """把损坏的墓碑文件备份，避免静默丢失遗忘记录。"""
        backup = f"{self.tombstone_path}.corrupt.{int(time.time())}"
        try:
            with open(self.tombstone_path, "rb") as src:
                raw = src.read()
            with open(backup, "wb") as dst:
                dst.write(raw)
        except OSError:
            pass

    def _load_tombstones(self) -> dict[str, list[str]]:
        blank: dict[str, list[str]] = {"ids": [], "fingerprints": []}
        if not os.path.isfile(self.tombstone_path):
            return blank
        try:
            with open(self.tombstone_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if not isinstance(data, dict):
                self._backup_corrupt_tombstones()
                return blank
            ids = [str(x) for x in (data.get("ids") or []) if str(x).strip()]
            fps = [str(x) for x in (data.get("fingerprints") or []) if str(x).strip()]
            return {"ids": ids, "fingerprints": fps}
        except Exception:
            self._backup_corrupt_tombstones()
            return blank

    def _record_tombstone(self, mem_id: str, text: str) -> None:
        fresh = self._load_tombstones()
        ids = list(self._tomb.get("ids") or [])
        fps = list(self._tomb.get("fingerprints") or [])
        for extra in fresh.get("ids") or []:
            if extra not in ids:
                ids.append(extra)
        for extra in fresh.get("fingerprints") or []:
            if extra not in fps:
                fps.append(extra)
        if mem_id and mem_id not in ids:
            ids.append(mem_id)
        fp = _fingerprint(text)
        if fp and fp not in fps:
            fps.append(fp)
        self._tomb = {"ids": ids, "fingerprints": fps}
        try:
            _atomic_write(self.tombstone_path, {"version": 1, **self._tomb})
        except OSError:
            pass

    def is_forgotten(self, mem_id: str = "", text: str = "") -> bool:
        """检查某条记忆（按逻辑 ID 或标准化文本指纹）是否已被遗忘。"""
        merged = self._load_tombstones()
        ids = set(self._tomb.get("ids") or []) | set(merged.get("ids") or [])
        fps = set(self._tomb.get("fingerprints") or []) | set(merged.get("fingerprints") or [])
        mid = str(mem_id or "").strip()
        if mid and mid in ids:
            return True
        fp = _fingerprint(text)
        return bool(fp and fp in fps)

    # ---------- 视图 ----------

    def _raw_items(self) -> list[dict[str, Any]]:
        store = self.memory_store
        items: list[Any] = []
        active = getattr(store, "active_items", None)
        if callable(active):
            try:
                items = list(active() or [])
            except Exception:
                items = []
        if not items:
            try:
                items = list(getattr(store, "items", None) or [])
            except Exception:
                items = []
        out: list[dict[str, Any]] = []
        for m in items:
            if not isinstance(m, dict):
                continue
            if m.get("superseded_by"):
                continue
            if str(m.get("kind") or "fact").strip().lower() == "mood":
                continue
            if not str(m.get("text") or "").strip():
                continue
            out.append(m)
        return out

    def list_entries(self, limit: int = 80) -> list[NaturalMemoryEntry]:
        """返回清洗后的自然短句记忆（自动过滤已遗忘条目）。"""
        try:
            lim = max(0, int(limit))
        except (TypeError, ValueError):
            lim = 80
        if lim == 0:
            return []
        entries: list[NaturalMemoryEntry] = []
        for m in self._raw_items():
            try:
                raw_id = int(m.get("id") or 0)
            except (TypeError, ValueError):
                continue
            sentence = _clean_sentence(m.get("text"))
            if not sentence:
                continue
            mem_id = _logical_id(raw_id)
            if self.is_forgotten(mem_id=mem_id, text=sentence):
                continue
            src = str(m.get("source") or "manual").strip().lower()
            source = "chat" if src == "auto" else "manual"
            updated = _parse_ts(m.get("last_access") or m.get("time") or 0)
            entries.append(NaturalMemoryEntry(
                mem_id=mem_id,
                sentence=sentence,
                updated_at=updated,
                source=source,
                category=classify_memory_category(sentence),
            ))
            if len(entries) >= lim:
                break
        return entries

    def _find_item(self, mem_id: str) -> dict[str, Any] | None:
        target = _parse_id(mem_id)
        if target is None:
            return None
        try:
            items = list(getattr(self.memory_store, "items", None) or [])
        except Exception:
            return None
        for m in items:
            if isinstance(m, dict) and m.get("id") == target:
                return m
        return None

    def edit_entry(self, mem_id: str, new_sentence: str) -> bool:
        """改写一条记忆的自然短句并保存。"""
        target = _parse_id(mem_id)
        if target is None:
            return False
        cleaned = _clean_sentence(new_sentence, limit=200)
        if not cleaned:
            return False
        try:
            ok = bool(self.memory_store.update(target, cleaned))
        except Exception:
            return False
        if ok:
            self._clear_tombstone_fp(cleaned)
        return ok

    def forget_entry(self, mem_id: str) -> bool:
        """遗忘一条记忆，并写入幂等墓碑避免复活。"""
        target = _parse_id(mem_id)
        if target is None:
            return False
        item = self._find_item(mem_id)
        text = str(item.get("text") or "") if isinstance(item, dict) else ""
        removed = False
        try:
            removed = bool(self.memory_store.remove(target))
        except Exception:
            removed = False
        self._record_tombstone(_logical_id(target), text)
        return removed

    def _clear_tombstone_fp(self, text: str) -> None:
        fp = _fingerprint(text)
        if not fp:
            return
        fps = [x for x in (self._tomb.get("fingerprints") or []) if x != fp]
        if len(fps) != len(self._tomb.get("fingerprints") or []):
            self._tomb["fingerprints"] = fps
            try:
                _atomic_write(self.tombstone_path, {"version": 1, **self._tomb})
            except OSError:
                pass

    def add_entry(self, sentence: str, cfg: Any = None) -> NaturalMemoryEntry | None:
        """在记忆本手动新增一条自然短句并同步写入主记忆库。"""
        cleaned = _clean_sentence(sentence, limit=200)
        if not cleaned or self.memory_store is None:
            return None
        self._clear_tombstone_fp(cleaned)
        add_fn = getattr(self.memory_store, "add", None)
        if not callable(add_fn):
            return None
        try:
            res = add_fn(cleaned, cfg=cfg) if cfg is not None else add_fn(cleaned)
        except TypeError:
            try:
                res = add_fn(cleaned)
            except Exception:
                return None
        except Exception:
            return None
        raw_id = 0
        if isinstance(res, dict):
            raw_id = int(res.get("id") or 0)
        elif isinstance(res, int):
            raw_id = res
        if raw_id <= 0:
            raw_id = self._find_latest_id_by_text(cleaned)
        if raw_id <= 0:
            return None
        return NaturalMemoryEntry(
            mem_id=_logical_id(raw_id),
            sentence=cleaned,
            updated_at=time.time(),
            source="manual",
            category=classify_memory_category(cleaned),
        )

    def _find_latest_id_by_text(self, cleaned: str) -> int:
        """在原始条目中查找匹配 cleaned 的最新项 id，找不到返回 0。"""
        best_id = 0
        best_ts = -1.0
        for m in self._raw_items():
            try:
                raw_id = int(m.get("id") or 0)
            except (TypeError, ValueError):
                continue
            if raw_id <= 0:
                continue
            if _clean_sentence(m.get("text"), limit=200) != cleaned:
                continue
            ts = _parse_ts(m.get("last_access") or m.get("time") or 0)
            if ts > best_ts or (ts == best_ts and raw_id > best_id):
                best_ts = ts
                best_id = raw_id
        return best_id


def build_memory_profile(entries: list[Any], *, companion_days: int = 0) -> dict[str, Any]:
    """构建记忆本顶部「大肥鱼眼中的你」扉页小档案。"""
    norm_list: list[tuple[str, str]] = []
    counts = {"about_you": 0, "preference": 0, "promise": 0, "recent": 0}
    for e in entries or []:
        sent = str(e.get("sentence") if isinstance(e, dict) else getattr(e, "sentence", "") or "").strip()
        if not sent:
            continue
        cat = str(e.get("category") if isinstance(e, dict) else getattr(e, "category", "") or "").strip()
        if cat not in counts:
            cat = classify_memory_category(sent)
        counts[cat] += 1
        norm_list.append((sent, cat))
    total = len(norm_list)
    days = max(1, int(companion_days or 0)) if total > 0 or companion_days > 0 else 0
    tags: list[str] = []
    for kw_label, kws in (
        ("爱美食", ("吃", "喝", "奶茶", "咖啡", "辣", "甜")),
        ("爱听歌", ("听歌", "音乐", "歌单", "唱")),
        ("重约定", ("约定", "周末", "计划", "一起", "要去")),
        ("有小宠", ("猫", "狗", "宠物")),
        ("爱熬夜", ("深夜", "熬夜", "睡前", "晚睡")),
        ("温柔细腻", ("喜欢", "开心", "放松", "散步")),
    ):
        if any(any(k in s for k in kws) for s, _ in norm_list):
            tags.append(kw_label)
        if len(tags) >= 4:
            break
    if total == 0:
        line = "刚翻开的新手账页，聊着聊着就会慢慢写满你的样子。"
    elif days > 1:
        line = f"相伴第 {days} 天，悄悄记下了关于你的 {total} 件小事。"
    else:
        line = f"已经记下了关于你的 {total} 件小事，随时可以增删或改写。"
    return {
        "total_count": total,
        "companion_days": days,
        "keywords": tags,
        "category_counts": counts,
        "summary_line": line,
    }
