# -*- coding: utf-8 -*-
"""跨天连续生活故事线（纯 Python，零 Qt）。

设计理念：离线不是缺失，而是桌宠自己的另一段生活。
无论离开几分钟、几天还是一周，回来时都是温暖续写，绝不惩罚缺席。
数据落盘到 <app_dir>/memory/life_arc.json，原子写入。
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

MAX_SOUVENIRS = 7
MAX_ENTRIES = 200
SLOT_GAP_SECONDS = 3 * 3600.0
ARC_MAX_DAYS = 4

# 温暖日常主题弧：每条包含固定长度的小章节（2-4 天自然延续）
_ARCS: tuple[dict[str, Any], ...] = (
    {
        "arc_id": "balcony_green",
        "title": "阳台上的小绿植",
        "mood": "warm",
        "souvenir": "一片刚冒头的新芽",
        "chapters": (
            "给阳台那盆小绿植换了点新土，土香香软软的",
            "小绿植悄悄抽出了第二片新芽，我蹲在旁边看了好一会儿",
            "今天给它转了个方向晒太阳，叶子亮得能照出光",
            "小绿植长得挺精神，顺手记下它今天的样子",
        ),
    },
    {
        "arc_id": "paper_boat",
        "title": "折纸船日记",
        "mood": "playful",
        "souvenir": "一只歪歪扭扭的小纸船",
        "chapters": (
            "折了只小纸船放在窗台边，船头翘得有点好笑",
            "给纸船上画了个小笑脸，它好像也在朝我乐",
            "纸船边上又折了一只小的，排成一队慢慢晃",
            "把纸船们都收进小盒子里，等哪天一起放水里试试",
        ),
    },
    {
        "arc_id": "rain_sounds",
        "title": "收集雨声",
        "mood": "rainy",
        "souvenir": "一小罐雨点白噪音",
        "chapters": (
            "傍晚听见雨点敲窗，偷偷录了一小段淅淅沥沥的声音",
            "把昨天录的雨声又听了一遍，心里安安静静的",
            "雨停后天边有点透亮，雨声罐子又多存了一点",
            "整理雨声小罐，按轻重缓急排了排顺序",
        ),
    },
    {
        "arc_id": "little_snack",
        "title": "准备做小点心",
        "mood": "calm",
        "souvenir": "一块烤得香香的黄油小饼干",
        "chapters": (
            "翻了翻食谱，打算周末做点小饼干",
            "把面粉和黄油都备齐了，摆在桌角整整齐齐",
            "试着烤了一小盘，香味飘得满屋子都是",
            "给烤好的小点心装进玻璃罐，留着慢慢吃",
        ),
    },
    {
        "arc_id": "window_clouds",
        "title": "窗边看云",
        "mood": "calm",
        "souvenir": "一张像小鲸鱼的云朵小画",
        "chapters": (
            "靠在窗边看云飘过去，有一朵特别像小鲸鱼",
            "把这朵像鲸鱼的云随手画在了小纸上",
            "今天的云薄薄的，像被风轻轻拉开的棉花糖",
            "把看云的小画贴到了桌角的小墙面上",
        ),
    },
)

_SLOT_NAMES: tuple[tuple[int, int, str], ...] = (
    (5, 11, "morning"),
    (11, 17, "afternoon"),
    (17, 23, "evening"),
)


@dataclass
class LifeArcEntry:
    arc_id: str
    date_str: str
    chapter: str
    title: str
    summary: str
    mood: str
    weather: str
    created_at: float
    returned_from_hours: float
    polished: bool = False


def _slot_for_hour(hour: int) -> str:
    for start, end, name in _SLOT_NAMES:
        if start <= hour < end:
            return name
    return "night"


def _atomic_write(path: str, payload: Any) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = f"{path}.{uuid.uuid4().hex[:8]}.tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _pick_arc(seed: str) -> dict[str, Any]:
    digest = hashlib.sha256(seed.encode("utf-8")).digest()
    return _ARCS[int.from_bytes(digest[:4], "big") % len(_ARCS)]


class LifeArcStore:
    """连续生活故事线存储：<app_dir>/memory/life_arc.json。"""

    def __init__(self, app_dir: str) -> None:
        root = str(app_dir or "").strip()
        if not root:
            raise ValueError("LifeArcStore 需要 app_dir，不能为空")
        self.app_dir = root
        self.path = os.path.join(root, "memory", "life_arc.json")
        self._state: dict[str, Any] = self._load()

    # ---------- 读写 ----------

    def _load(self) -> dict[str, Any]:
        blank = {
            "version": 1,
            "current_arc": None,
            "entries": [],
            "souvenirs": [],
            "archived_souvenirs": [],
        }
        if not os.path.isfile(self.path):
            return blank
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if not isinstance(data, dict):
                return blank
            for key in ("entries", "souvenirs", "archived_souvenirs"):
                if not isinstance(data.get(key), list):
                    data[key] = []
            data.setdefault("current_arc", None)
            data.setdefault("last_polish_day", "")
            return data
        except Exception:
            return blank

    def _save(self) -> None:
        try:
            _atomic_write(self.path, self._state)
        except OSError:
            pass

    # ---------- 读取视图 ----------

    @staticmethod
    def _to_entry(raw: dict[str, Any]) -> LifeArcEntry | None:
        if not isinstance(raw, dict):
            return None
        try:
            return LifeArcEntry(
                arc_id=str(raw.get("arc_id") or ""),
                date_str=str(raw.get("date_str") or ""),
                chapter=str(raw.get("chapter") or ""),
                title=str(raw.get("title") or ""),
                summary=str(raw.get("summary") or ""),
                mood=str(raw.get("mood") or "warm"),
                weather=str(raw.get("weather") or ""),
                created_at=float(raw.get("created_at") or 0.0),
                returned_from_hours=float(raw.get("returned_from_hours") or 0.0),
                polished=bool(raw.get("polished", False)),
            )
        except (TypeError, ValueError):
            return None

    def recent_entries(self, limit: int = 10) -> list[LifeArcEntry]:
        """按时间倒序返回最近的生活故事条目。"""
        try:
            lim = max(0, int(limit))
        except (TypeError, ValueError):
            lim = 10
        if lim == 0:
            return []
        out: list[LifeArcEntry] = []
        for raw in reversed(self._state.get("entries") or []):
            ent = self._to_entry(raw)
            if ent is not None:
                out.append(ent)
            if len(out) >= lim:
                break
        return out

    def souvenirs(self) -> list[str]:
        """当前展示的小物件（上限 7 样）。"""
        return [str(s) for s in (self._state.get("souvenirs") or []) if str(s).strip()]

    def archived_souvenirs(self) -> list[str]:
        """超出上限自动归档的历史小物件。"""
        return [str(s) for s in (self._state.get("archived_souvenirs") or []) if str(s).strip()]

    def last_polish_day(self) -> str:
        """最近一次异步润色的日期串（YYYY-MM-DD），没有则为空串。"""
        return str(self._state.get("last_polish_day") or "")

    def mark_polished(self, arc_id: str, new_summary: str, day_str: str) -> LifeArcEntry | None:
        """原子更新指定 arc_id 最新条目的 summary、标记 polished 并记录润色日期。"""
        target = str(arc_id or "").strip()
        summary = " ".join(str(new_summary or "").split())
        day = str(day_str or "").strip()
        if not target or not summary:
            return None
        entries = self._state.get("entries")
        if not isinstance(entries, list):
            return None
        for raw in reversed(entries):
            if not isinstance(raw, dict) or str(raw.get("arc_id") or "") != target:
                continue
            raw["summary"] = summary
            raw["polished"] = True
            if day:
                self._state["last_polish_day"] = day
            self._save()
            return self._to_entry(raw)
        return None

    # ---------- 推进故事线 ----------

    def _pick_or_continue_arc(self, date_str: str, slot: str) -> tuple[dict[str, Any], int]:
        cur = self._state.get("current_arc")
        if isinstance(cur, dict):
            arc_id = str(cur.get("arc_id") or "")
            day_index = int(cur.get("day_index") or 0)
            same_day = str(cur.get("last_date_str") or "") == date_str
            if same_day:
                day_index = max(0, day_index - 1) if str(cur.get("last_slot_key") or "") else day_index
            for arc in _ARCS:
                if arc["arc_id"] == arc_id and day_index < len(arc["chapters"]):
                    return arc, day_index
        arc = _pick_arc(f"{date_str}|{slot}")
        return arc, 0

    def _add_souvenir(self, item: str) -> None:
        text = str(item or "").strip()
        if not text:
            return
        cur = [str(s) for s in (self._state.get("souvenirs") or [])]
        archived = list(self._state.get("archived_souvenirs") or [])
        if text in cur or text in archived:
            text = f"{text}（{self._state.get('_last_date', '')}）"
        if text in cur or text in archived:
            return
        cur.append(text)
        archived = list(self._state.get("archived_souvenirs") or [])
        while len(cur) > MAX_SOUVENIRS:
            archived.append(cur.pop(0))
        self._state["souvenirs"] = cur
        self._state["archived_souvenirs"] = archived

    def advance_on_return(
        self,
        now: float | None = None,
        weather: str = "",
        last_seen_ts: float | None = None,
    ) -> LifeArcEntry | None:
        """按间隔/跨天自然推进一章生活小故事；同日同槽位幂等返回 None。"""
        ts = float(time.time() if now is None else now)
        dt = datetime.fromtimestamp(ts)
        date_str = dt.strftime("%Y-%m-%d")
        slot = _slot_for_hour(dt.hour)
        key = f"{date_str}|{slot}"
        if any(isinstance(e, dict) and e.get("slot_key") == key
               for e in self._state.get("entries") or []):
            return None

        gap_hours = 0.0
        if last_seen_ts is not None:
            try:
                gap_hours = max(0.0, (ts - float(last_seen_ts)) / 3600.0)
            except (TypeError, ValueError):
                gap_hours = 0.0
        last_ts = self._last_created_ts()
        if gap_hours == 0.0 and last_ts > 0:
            gap_hours = max(0.0, (ts - last_ts) / 3600.0)
        if 0 < gap_hours < SLOT_GAP_SECONDS / 3600.0:
            # 间隔过短不算新的一节，保持同日同槽位节奏
            if not self._state.get("entries"):
                pass
            elif last_ts > 0 and (ts - last_ts) < SLOT_GAP_SECONDS:
                return None

        arc, day_index = self._pick_or_continue_arc(date_str, slot)
        chapter = str(arc["chapters"][min(day_index, len(arc["chapters"]) - 1)])
        weather_text = str(weather or "").strip()
        summary = chapter if not weather_text else f"{chapter}（{weather_text}）"
        entry = LifeArcEntry(
            arc_id=str(arc["arc_id"]),
            date_str=date_str,
            chapter=chapter,
            title=str(arc["title"]),
            summary=summary,
            mood=str(arc["mood"]),
            weather=weather_text,
            created_at=ts,
            returned_from_hours=round(gap_hours, 2),
        )
        raw = asdict(entry)
        raw["slot_key"] = key
        entries = list(self._state.get("entries") or [])
        entries.append(raw)
        if len(entries) > MAX_ENTRIES:
            entries = entries[-MAX_ENTRIES:]
        self._state["entries"] = entries
        self._state["_last_date"] = date_str
        next_day = day_index + 1
        self._state["current_arc"] = {
            "arc_id": arc["arc_id"],
            "day_index": 0 if next_day >= len(arc["chapters"]) else next_day,
            "last_slot_key": key,
            "last_date_str": date_str,
        }
        if day_index == 0 or day_index == len(arc["chapters"]) - 1:
            self._add_souvenir(str(arc["souvenir"]))
        self._state.pop("_last_date", None)
        self._save()
        return entry

    def _last_created_ts(self) -> float:
        entries = self._state.get("entries") or []
        for raw in reversed(entries):
            if isinstance(raw, dict):
                try:
                    return float(raw.get("created_at") or 0.0)
                except (TypeError, ValueError):
                    return 0.0
        return 0.0

    # ---------- 提示词 ----------

    def build_arc_prompt_hint(self, now: float | None = None, weather: str = "") -> str:
        """给动态上下文段的简短连续剧情提示；没有故事记录时返回空串。"""
        recent = self.recent_entries(limit=1)
        if not recent:
            return ""
        latest = recent[0]
        title = latest.title or "小日常"
        chapter = latest.chapter or latest.summary
        extra = ""
        if weather and weather.strip() and latest.weather != weather.strip():
            extra = f"，今天窗外{weather.strip()}"
        body = f"这几天在忙「{title}」：{chapter}{extra}"
        body = " ".join(body.split())
        if len(body) > 90:
            body = body[:89].rstrip("，、 ") + "…"
        return f"[最近的小生活：{body}]"
