# -*- coding: utf-8 -*-
"""纸艺明信片统一数据契约（纯 Python，零 Qt）。

聚合日记、梦境日记与连续生活故事线，转成统一的 PostcardItem，
并持久化收藏状态与用户手写备注（<app_dir>/memory/postcard_meta.json）。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from dataclasses import dataclass
from typing import Any

from petcore.memory.diary import Diary
from petcore.memory.dream_engine import DreamConsolidationEngine
from petcore.memory.life_arc import LifeArcStore

_VALID_KINDS = ("diary", "dream", "life_arc")
_VALID_MOODS = ("warm", "calm", "playful", "sleepy", "rainy")
_MOOD_ALIASES = {
    "happy": "warm",
    "joy": "playful",
    "steady": "calm",
    "peaceful": "calm",
    "tired": "sleepy",
    "quiet": "calm",
    "sad": "rainy",
    "melancholy": "rainy",
}
_WS_RE = re.compile(r"\s+")
_HEADING_RE = re.compile(r"^#{1,6}\s")


@dataclass(frozen=True)
class PostcardItem:
    card_id: str
    kind: str
    date_str: str
    title: str
    front_caption: str
    back_text: str
    mood: str
    weather: str
    collected: bool


def _norm_mood(raw: Any) -> str:
    val = str(raw or "").strip().lower()
    val = _MOOD_ALIASES.get(val, val)
    return val if val in _VALID_MOODS else "calm"


def _clip(text: str, limit: int = 42) -> str:
    s = _WS_RE.sub(" ", str(text or "")).strip()
    if len(s) <= limit:
        return s
    return s[: max(0, limit - 1)].rstrip("，、 ,.") + "…"


def _first_sentence(text: str) -> str:
    cleaned = _WS_RE.sub(" ", str(text or "")).strip()
    for sep in ("。", "！", "？", ".", "!", "?"):
        if sep in cleaned:
            cleaned = cleaned.split(sep, 1)[0]
            break
    cleaned = cleaned.lstrip("-•* ").strip()
    return cleaned


def _diary_caption(markdown: str) -> str:
    for line in str(markdown or "").splitlines():
        s = line.strip()
        if not s or _HEADING_RE.match(s):
            continue
        return _first_sentence(s)
    return ""


def _atomic_write(path: str, payload: Any) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = f"{path}.{uuid.uuid4().hex[:8]}.tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _short_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]


class PostcardStore:
    """纸艺明信片统一聚合与收藏/备注持久化。"""

    def __init__(self, app_dir: str) -> None:
        root = str(app_dir or "").strip()
        if not root:
            raise ValueError("PostcardStore 需要 app_dir，不能为空")
        self.app_dir = root
        self.meta_path = os.path.join(root, "memory", "postcard_meta.json")
        self._meta: dict[str, Any] = self._load_meta()

    # ---------- 元数据 ----------

    def _load_meta(self) -> dict[str, Any]:
        blank: dict[str, Any] = {"collected": {}, "notes": {}}
        if not os.path.isfile(self.meta_path):
            return blank
        try:
            with open(self.meta_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if not isinstance(data, dict):
                return blank
            for key in ("collected", "notes"):
                if not isinstance(data.get(key), dict):
                    data[key] = {}
            return data
        except Exception:
            return blank

    def _save_meta(self) -> None:
        try:
            _atomic_write(self.meta_path, self._meta)
        except OSError:
            pass

    # ---------- 聚合原始数据 ----------

    def _from_diary(self) -> list[PostcardItem]:
        items: list[PostcardItem] = []
        try:
            diary = Diary(self.app_dir)
            for day in diary.days(limit=60):
                body = diary.read_day(day)
                if not str(body or "").strip():
                    continue
                caption = _diary_caption(body) or f"{day} 的小记"
                items.append(self._make_item(
                    card_id=f"diary:{day}",
                    kind="diary",
                    date_str=day,
                    title=f"{day} 的日常小记",
                    front_caption=caption,
                    back_text=str(body).strip(),
                    mood="warm",
                    weather="",
                ))
        except Exception:
            return items
        return items

    def _from_dreams(self) -> list[PostcardItem]:
        items: list[PostcardItem] = []
        try:
            entries = DreamConsolidationEngine(self.app_dir).load_diaries(limit=60)
        except Exception:
            return items
        for raw in entries:
            if not isinstance(raw, dict):
                continue
            day = str(raw.get("date") or "").strip()
            content = str(raw.get("content") or "").strip()
            if not day or not content:
                continue
            dream_id = str(raw.get("id") or _short_hash(content))
            items.append(self._make_item(
                card_id=f"dream:{day}:{dream_id}",
                kind="dream",
                date_str=day,
                title=str(raw.get("title") or f"{day} 的梦境小记"),
                front_caption=_first_sentence(content) or "夜里做的一个小梦",
                back_text=content,
                mood=_norm_mood(raw.get("mood")),
                weather="",
            ))
        return items

    def _from_life_arc(self) -> list[PostcardItem]:
        items: list[PostcardItem] = []
        try:
            entries = LifeArcStore(self.app_dir).recent_entries(limit=80)
        except Exception:
            return items
        for ent in entries:
            if not ent.date_str or not (ent.chapter or ent.summary):
                continue
            items.append(self._make_item(
                card_id=f"arc:{ent.date_str}:{ent.arc_id}:{_short_hash(ent.chapter)[:6]}",
                kind="life_arc",
                date_str=ent.date_str,
                title=ent.title or "小日常",
                front_caption=_clip(ent.chapter or ent.summary),
                back_text=ent.summary or ent.chapter,
                mood=_norm_mood(ent.mood),
                weather=ent.weather,
            ))
        return items

    def _make_item(
        self,
        *,
        card_id: str,
        kind: str,
        date_str: str,
        title: str,
        front_caption: str,
        back_text: str,
        mood: str,
        weather: str,
    ) -> PostcardItem:
        collected = bool((self._meta.get("collected") or {}).get(card_id))
        return PostcardItem(
            card_id=card_id,
            kind=kind,
            date_str=date_str,
            title=title,
            front_caption=_clip(front_caption, 42),
            back_text=back_text,
            mood=_norm_mood(mood),
            weather=str(weather or "").strip(),
            collected=collected,
        )

    # ---------- 对外接口 ----------

    def list_postcards(
        self,
        *,
        kind: str = "",
        collected_only: bool = False,
        limit: int = 120,
    ) -> list[PostcardItem]:
        """按日期倒序返回统一明信片列表；空数据返回空列表。"""
        all_items = self._from_diary() + self._from_dreams() + self._from_life_arc()
        k = str(kind or "").strip().lower()
        if k:
            all_items = [it for it in all_items if it.kind == k]
        if collected_only:
            all_items = [it for it in all_items if it.collected]
        all_items.sort(key=lambda it: (it.date_str, it.card_id), reverse=True)
        try:
            lim = int(limit)
        except (TypeError, ValueError):
            lim = 120
        if lim <= 0:
            return []
        return all_items[:lim]

    def get_card(self, card_id: str) -> PostcardItem | None:
        target = str(card_id or "").strip()
        if not target:
            return None
        for it in self.list_postcards(limit=1000):
            if it.card_id == target:
                return it
        return None

    def toggle_collect(self, card_id: str) -> bool:
        """切换收藏状态，返回切换后的状态。"""
        cid = str(card_id or "").strip()
        if not cid:
            return False
        collected = dict(self._meta.get("collected") or {})
        new_state = not bool(collected.get(cid))
        if new_state:
            collected[cid] = True
        else:
            collected.pop(cid, None)
        self._meta["collected"] = collected
        self._save_meta()
        return new_state

    def set_note(self, card_id: str, note: str) -> bool:
        """写入/覆盖用户手写寄语备注（空串则清除）。"""
        cid = str(card_id or "").strip()
        if not cid:
            return False
        notes = dict(self._meta.get("notes") or {})
        text = str(note or "").strip()
        if text:
            notes[cid] = text[:500]
        else:
            notes.pop(cid, None)
        self._meta["notes"] = notes
        self._save_meta()
        return True

    def get_note(self, card_id: str) -> str:
        cid = str(card_id or "").strip()
        if not cid:
            return ""
        return str((self._meta.get("notes") or {}).get(cid) or "")
