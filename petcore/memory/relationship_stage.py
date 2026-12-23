# -*- coding: utf-8 -*-
"""relationship_stage.py — 动态关系成长阶梯引擎（纯 Python，零 Qt）。

5 阶成长体系：
  1. 初识 (stranger)
  2. 熟络 (familiar)
  3. 默契 (tacit)
  4. 贴心伙伴 (close_partner)
  5. 灵魂知己 (soulmate)

根据互动天数、有效对话轮次、共同回忆/里程碑与好感度平滑演化，
解锁专属称呼建议、关心尺度与纪念日彩蛋提示，
并提供 `format_runtime_tag()`（≤120 字）供 `<runtime_context>` 尾段注入，绝不污染静态 system 前缀。
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Tuple

from petcore.events import EVT_PARTNER_STAGE_CHANGED, PetEvent, PetEventBus, get_event_bus


@dataclass(frozen=True)
class StageSpec:
    stage_id: str
    title: str
    min_score: float
    address_hint: str
    care_boundary: str


RELATIONSHIP_STAGES: Tuple[StageSpec, ...] = (
    StageSpec(
        stage_id="stranger",
        title="初识",
        min_score=0.0,
        address_hint="你/主人",
        care_boundary="温和礼貌、不越界，先熟悉你的节奏",
    ),
    StageSpec(
        stage_id="familiar",
        title="熟络",
        min_score=100.0,
        address_hint="你/主人",
        care_boundary="轻松自然、偶尔撒娇打趣，记得你的小喜好",
    ),
    StageSpec(
        stage_id="tacit",
        title="默契",
        min_score=300.0,
        address_hint="专属昵称/亲昵称呼",
        care_boundary="懂你的生活节律，主动接梗与轻声陪伴",
    ),
    StageSpec(
        stage_id="close_partner",
        title="贴心伙伴",
        min_score=650.0,
        address_hint="专属昵称",
        care_boundary="细腻共情、贴心照顾情绪，珍惜共同回忆",
    ),
    StageSpec(
        stage_id="soulmate",
        title="灵魂知己",
        min_score=1200.0,
        address_hint="专属亲密昵称",
        care_boundary="无需多言的默契，温暖长情的日常陪伴",
    ),
)


def _atomic_write_json(path: str, data: Dict[str, Any]) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = f"{path}.{uuid.uuid4().hex[:8]}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _resolve_stage(score: float) -> Tuple[StageSpec, StageSpec | None]:
    current = RELATIONSHIP_STAGES[0]
    nxt: StageSpec | None = None
    for idx, spec in enumerate(RELATIONSHIP_STAGES):
        if score >= spec.min_score:
            current = spec
            nxt = RELATIONSHIP_STAGES[idx + 1] if idx + 1 < len(RELATIONSHIP_STAGES) else None
        else:
            break
    return current, nxt


class RelationshipStageEngine:
    """动态关系成长阶梯引擎。"""

    def __init__(
        self,
        app_dir: str,
        *,
        event_bus: PetEventBus | None = None,
    ) -> None:
        self.app_dir = os.path.abspath(app_dir) if app_dir else os.path.abspath(".")
        self.state_path = os.path.join(self.app_dir, "memory", "relationship_stage.json")
        self.event_bus = event_bus
        self._lock = threading.Lock()
        self._state = self._load()

    def _bus(self) -> PetEventBus:
        return self.event_bus if self.event_bus is not None else get_event_bus()

    def _default_state(self) -> Dict[str, Any]:
        today = datetime.now().strftime("%Y-%m-%d")
        return {
            "version": 1,
            "first_met_date": today,
            "active_dates": [],
            "valid_turns": 0,
            "affection": 10.0,
            "milestones": [],
            "nickname": "",
            "anniversaries": [],
            "stage_id": "stranger",
            "score": 40.0,
            "updated_at": time.time(),
        }

    def _load(self) -> Dict[str, Any]:
        base = self._default_state()
        if not os.path.isfile(self.state_path):
            return base
        try:
            with open(self.state_path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            if isinstance(raw, dict):
                base.update(raw)
        except Exception:
            pass
        self._recompute_locked(base)
        return base

    def _save_locked(self) -> None:
        _atomic_write_json(self.state_path, self._state)

    @staticmethod
    def _compute_score(st: Dict[str, Any]) -> float:
        days = len(st.get("active_dates") or ())
        turns = max(0, int(st.get("valid_turns", 0)))
        milestones = len(st.get("milestones") or ())
        affection = max(0.0, min(100.0, float(st.get("affection", 0.0))))
        return round(days * 12.0 + turns * 2.5 + milestones * 25.0 + affection * 4.0, 2)

    def _recompute_locked(self, st: Dict[str, Any]) -> Tuple[str, str]:
        prev_stage = str(st.get("stage_id") or "stranger")
        score = self._compute_score(st)
        spec, _nxt = _resolve_stage(score)
        st["score"] = score
        st["stage_id"] = spec.stage_id
        return prev_stage, spec.stage_id

    def record_interaction(
        self,
        *,
        turns: int = 1,
        affection_delta: float = 0.5,
        milestone: str = "",
        date_str: str = "",
        now_ts: float | None = None,
    ) -> Dict[str, Any]:
        """登记互动、更新好感度/里程碑并平滑演化关系阶段。"""
        ts = float(time.time() if now_ts is None else now_ts)
        day = date_str.strip() if date_str else datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
        stage_changed = None
        with self._lock:
            dates = list(self._state.get("active_dates") or ())
            if day and day not in dates:
                dates.append(day)
                self._state["active_dates"] = dates[-3650:]
            self._state["valid_turns"] = max(0, int(self._state.get("valid_turns", 0))) + max(
                0, int(turns)
            )
            aff = float(self._state.get("affection", 10.0)) + float(affection_delta)
            self._state["affection"] = round(max(0.0, min(100.0, aff)), 2)

            ms = str(milestone or "").strip()[:80]
            if ms:
                m_list: List[str] = list(self._state.get("milestones") or ())
                if ms not in m_list:
                    m_list.append(ms)
                    self._state["milestones"] = m_list[-80:]

            prev_id, new_id = self._recompute_locked(self._state)
            self._state["updated_at"] = ts
            self._save_locked()
            if new_id != prev_id:
                stage_changed = (prev_id, new_id, float(self._state["score"]))
            snapshot = self._build_view_locked(today_str=day)

        if stage_changed is not None:
            try:
                self._bus().publish(
                    PetEvent(
                        type=EVT_PARTNER_STAGE_CHANGED,
                        source="relationship_stage",
                        payload={
                            "from_stage": stage_changed[0],
                            "to_stage": stage_changed[1],
                            "score": stage_changed[2],
                        },
                        priority=70,
                    )
                )
            except Exception:
                pass
        return snapshot

    def set_nickname(self, nickname: str) -> None:
        with self._lock:
            self._state["nickname"] = str(nickname or "").strip()[:24]
            self._state["updated_at"] = time.time()
            self._save_locked()

    def add_anniversary(self, label: str, month_day: str) -> None:
        """添加纪念日（month_day 格式如 '05-20'）。"""
        lb = str(label or "").strip()[:32]
        md = str(month_day or "").strip()[:10]
        if not lb or not md:
            return
        with self._lock:
            items = list(self._state.get("anniversaries") or ())
            if not any(x.get("label") == lb and x.get("month_day") == md for x in items):
                items.append({"label": lb, "month_day": md})
                self._state["anniversaries"] = items[-30:]
                self._state["updated_at"] = time.time()
                self._save_locked()

    def _today_anniversary_locked(self, today_str: str) -> str:
        mmdd = today_str[-5:] if len(today_str) >= 5 else ""
        if not mmdd:
            return ""
        for item in self._state.get("anniversaries") or ():
            if str(item.get("month_day") or "") == mmdd:
                return str(item.get("label") or "")
        first = str(self._state.get("first_met_date") or "")
        if len(first) == 10 and first != today_str and first[-5:] == mmdd:
            return "相识纪念日"
        return ""

    def _build_view_locked(self, today_str: str = "") -> Dict[str, Any]:
        day = today_str or datetime.now().strftime("%Y-%m-%d")
        score = float(self._state.get("score", 0.0))
        spec, nxt = _resolve_stage(score)
        nick = str(self._state.get("nickname") or "").strip()
        preferred = nick if nick else spec.address_hint
        anniv = self._today_anniversary_locked(day)
        next_gap = round(max(0.0, nxt.min_score - score), 1) if nxt else 0.0
        return {
            "stage_id": spec.stage_id,
            "stage_title": spec.title,
            "score": score,
            "next_stage_title": nxt.title if nxt else "",
            "next_stage_gap": next_gap,
            "active_days": len(self._state.get("active_dates") or ()),
            "valid_turns": int(self._state.get("valid_turns", 0)),
            "affection": float(self._state.get("affection", 0.0)),
            "milestones_count": len(self._state.get("milestones") or ()),
            "preferred_address": preferred,
            "care_boundary": spec.care_boundary,
            "anniversary_hint": anniv,
        }

    def get_state(self, *, today_str: str = "") -> Dict[str, Any]:
        with self._lock:
            return self._build_view_locked(today_str=today_str)

    def format_runtime_tag(self, *, today_str: str = "") -> str:
        """生成 ≤120 字的单行关系状态标签，仅用于 `<runtime_context>` 尾段注入。"""
        v = self.get_state(today_str=today_str)
        parts = [
            f"关系={v['stage_title']}",
            f"称呼={v['preferred_address']}",
            f"尺度={v['care_boundary']}",
        ]
        if v["anniversary_hint"]:
            parts.append(f"今日彩蛋={v['anniversary_hint']}")
        tag = "[partner_stage] " + " | ".join(parts)
        return tag[:120]
