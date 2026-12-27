# -*- coding: utf-8 -*-
"""dream_engine.py — 三阶段睡眠梦境整合引擎（纯 Python，零 Qt）。

三阶段设计：
  1. Light Sleep（浅睡清洗）：扫描当天对话摘要/事件与 FactLedger 有效事实候选，去重清洗；
  2. REM Sleep（快速眼动整合）：按艾宾浩斯遗忘权重 + 频次 + 情感强度打分，消解矛盾并提炼长期洞察；
  3. Deep Sleep（深睡归档）：原子落盘「大肥鱼梦境日记」（memory/dream_diary.json），
     支持可选 LLM 润色回调与零 LLM 离线确定性兜底，并发布 `partner.dream_written` 事件。
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import time
import uuid
from datetime import datetime
from typing import Any, Callable, Dict, Iterable, List, Sequence

from petcore.events import EVT_PARTNER_DREAM_WRITTEN, PetEvent, PetEventBus, get_event_bus

_log = logging.getLogger(__name__)

_TRIVIAL_RE = re.compile(r"^(嗯+|哦+|好[的呀啊]?|ok|hi|hello|哈+|[。，！？!?.~～\s]+)$", re.I)
_WS_RE = re.compile(r"\s+")


def _clean_text(text: Any, max_len: int = 220) -> str:
    s = _WS_RE.sub(" ", str(text or "")).strip()
    return s[:max_len]


def _ebbinghaus_retention(age_days: float, stability_days: float = 14.0) -> float:
    age = max(0.0, float(age_days))
    stab = max(1.0, float(stability_days))
    return math.exp(-age / stab)


def _atomic_write_json(path: str, payload: Any) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = f"{path}.{uuid.uuid4().hex[:8]}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


class DreamConsolidationEngine:
    """三阶段睡眠梦境整合引擎。"""

    def __init__(
        self,
        app_dir: str,
        *,
        ledger: Any | None = None,
        event_bus: PetEventBus | None = None,
        llm_polish: Callable[[str], str] | None = None,
        max_entries: int = 120,
    ) -> None:
        self.app_dir = os.path.abspath(app_dir) if app_dir else os.path.abspath(".")
        self.diary_path = os.path.join(self.app_dir, "memory", "dream_diary.json")
        self.ledger = ledger
        self.event_bus = event_bus
        self.llm_polish = llm_polish
        self.max_entries = max(10, int(max_entries))

    def _bus(self) -> PetEventBus:
        return self.event_bus if self.event_bus is not None else get_event_bus()

    def light_sleep(
        self,
        episodes: Sequence[Dict[str, Any] | str] = (),
        *,
        candidate_facts: Sequence[Dict[str, Any]] | None = None,
        now_ts: float | None = None,
    ) -> Dict[str, Any]:
        """阶段一 Light Sleep：扫描当天对话摘要/事件与 FactLedger 候选项并去重清洗。"""
        now = float(time.time() if now_ts is None else now_ts)
        seen_ep: Dict[str, Dict[str, Any]] = {}
        for item in episodes or ():
            if isinstance(item, str):
                text = _clean_text(item)
                mood, emotion, ts, count = "steady", 0.5, now, 1
            elif isinstance(item, dict):
                text = _clean_text(item.get("summary") or item.get("text") or "")
                mood = _clean_text(item.get("mood") or "steady", 24) or "steady"
                emotion = max(0.0, min(1.0, float(item.get("emotion", 0.5))))
                ts = float(item.get("ts", now))
                count = max(1, int(item.get("count", 1)))
            else:
                continue
            if not text or len(text) < 3 or _TRIVIAL_RE.match(text):
                continue
            key = text.lower()
            if key in seen_ep:
                prev = seen_ep[key]
                prev["count"] += count
                prev["emotion"] = max(prev["emotion"], emotion)
                prev["ts"] = max(prev["ts"], ts)
            else:
                seen_ep[key] = {
                    "text": text,
                    "mood": mood,
                    "emotion": emotion,
                    "ts": ts,
                    "count": count,
                }

        raw_facts: List[Dict[str, Any]] = list(candidate_facts or ())
        if self.ledger is not None:
            try:
                raw_facts.extend(self.ledger.query_active_facts(limit=80))
            except Exception:
                pass

        cleaned_facts: List[Dict[str, Any]] = []
        seen_fact_sig = set()
        for f in raw_facts:
            if not isinstance(f, dict):
                continue
            ent = _clean_text(f.get("entity"), 48)
            att = _clean_text(f.get("attr"), 48)
            val = _clean_text(f.get("value"), 120)
            if not ent or not att or not val:
                continue
            sig = (ent.lower(), att.lower(), val.lower())
            if sig in seen_fact_sig:
                continue
            seen_fact_sig.add(sig)
            cleaned_facts.append({
                "entity": ent,
                "attr": att,
                "value": val,
                "confidence": max(0.0, min(1.0, float(f.get("confidence", 0.85)))),
                "emotion": max(0.0, min(1.0, float(f.get("emotion", 0.55)))),
                "mentions": max(1, int(f.get("mentions", 1))),
                "updated_at": float(f.get("updated_at", now)),
            })

        return {
            "now_ts": now,
            "episodes": list(seen_ep.values()),
            "facts": cleaned_facts,
            "dropped_count": max(0, len(episodes or ()) - len(seen_ep)),
        }

    def rem_sleep(
        self,
        light_result: Dict[str, Any],
        *,
        top_k: int = 6,
        now_ts: float | None = None,
    ) -> Dict[str, Any]:
        """阶段二 REM Sleep：艾宾浩斯遗忘加权 + 频次/情感打分，消解矛盾并提炼洞察。"""
        now = float(light_result.get("now_ts", time.time()) if now_ts is None else now_ts)
        grouped: Dict[tuple[str, str], List[Dict[str, Any]]] = {}
        for f in light_result.get("facts") or ():
            age_days = max(0.0, (now - float(f.get("updated_at", now))) / 86400.0)
            retention = _ebbinghaus_retention(age_days, stability_days=14.0)
            freq_bonus = min(1.0, math.log1p(int(f.get("mentions", 1))) / math.log(6.0))
            emotion = max(0.0, min(1.0, float(f.get("emotion", 0.5))))
            conf = max(0.0, min(1.0, float(f.get("confidence", 0.8))))
            score = round(0.35 * retention + 0.25 * conf + 0.20 * freq_bonus + 0.20 * emotion, 4)
            scored = dict(f)
            scored["score"] = score
            scored["retention"] = round(retention, 4)
            key = (f["entity"].lower(), f["attr"].lower())
            grouped.setdefault(key, []).append(scored)

        resolved_facts: List[Dict[str, Any]] = []
        conflicts: List[Dict[str, Any]] = []
        for _key, items in grouped.items():
            items.sort(key=lambda x: (x["score"], x["updated_at"]), reverse=True)
            winner = items[0]
            resolved_facts.append(winner)
            if len(items) > 1:
                conflicts.append({
                    "entity": winner["entity"],
                    "attr": winner["attr"],
                    "kept": winner["value"],
                    "dropped": [x["value"] for x in items[1:]],
                })

        scored_eps: List[Dict[str, Any]] = []
        for ep in light_result.get("episodes") or ():
            age_days = max(0.0, (now - float(ep.get("ts", now))) / 86400.0)
            retention = _ebbinghaus_retention(age_days, stability_days=7.0)
            freq_bonus = min(1.0, math.log1p(int(ep.get("count", 1))) / math.log(5.0))
            emotion = max(0.0, min(1.0, float(ep.get("emotion", 0.5))))
            score = round(0.40 * retention + 0.35 * emotion + 0.25 * freq_bonus, 4)
            item = dict(ep)
            item["score"] = score
            scored_eps.append(item)

        scored_eps.sort(key=lambda x: x["score"], reverse=True)
        resolved_facts.sort(key=lambda x: x["score"], reverse=True)

        insights: List[str] = []
        for f in resolved_facts[:top_k]:
            insights.append(f"{f['entity']}的{f['attr']}是「{f['value']}」")
        for ep in scored_eps[: max(2, top_k - len(insights))]:
            insights.append(ep["text"])

        dominant_mood = scored_eps[0]["mood"] if scored_eps else "warm"
        return {
            "now_ts": now,
            "insights": insights[:top_k],
            "resolved_facts": resolved_facts,
            "scored_episodes": scored_eps,
            "conflicts": conflicts,
            "dominant_mood": dominant_mood,
        }

    def _compose_offline_diary(self, date_str: str, rem_result: Dict[str, Any]) -> str:
        insights = rem_result.get("insights") or []
        mood = rem_result.get("dominant_mood") or "warm"
        if not insights:
            return (
                f"{date_str} 的夜里很安静，我在桌角轻轻晃着尾巴，"
                "把今天陪在你身边的空气都收进贝壳里啦。"
            )
        joined = "；".join(insights[:3])
        return (
            f"{date_str} 睡前悄悄复盘了一下今天的点滴（心情：{mood}）："
            f"记得最清楚的是{joined}。明天也想继续软乎乎地陪着你。"
        )

    def deep_sleep(
        self,
        rem_result: Dict[str, Any],
        *,
        date_str: str = "",
        now_ts: float | None = None,
    ) -> Dict[str, Any]:
        """阶段三 Deep Sleep：生成有温度的梦境日记、原子落盘并发布事件。"""
        now = float(rem_result.get("now_ts", time.time()) if now_ts is None else now_ts)
        day = date_str.strip() if date_str else datetime.fromtimestamp(now).strftime("%Y-%m-%d")
        draft = self._compose_offline_diary(day, rem_result)
        content = draft
        source = "offline_deterministic"

        if callable(self.llm_polish):
            try:
                polished = _clean_text(self.llm_polish(draft), max_len=400)
                if len(polished) >= 8:
                    content = polished
                    source = "llm_polished"
            except Exception:
                content = draft
                source = "offline_deterministic"

        entry = {
            "id": uuid.uuid4().hex[:12],
            "date": day,
            "title": f"{day} 大肥鱼的梦境小记",
            "content": content,
            "mood": str(rem_result.get("dominant_mood") or "warm"),
            "highlights": list(rem_result.get("insights") or ())[:5],
            "conflicts_resolved": len(rem_result.get("conflicts") or ()),
            "source": source,
            "created_at": now,
        }

        entries = self.load_diaries(limit=self.max_entries)
        entries.append(entry)
        if len(entries) > self.max_entries:
            entries = entries[-self.max_entries :]
        _atomic_write_json(self.diary_path, {"version": 1, "entries": entries})

        try:
            self._bus().publish(
                PetEvent(
                    type=EVT_PARTNER_DREAM_WRITTEN,
                    source="dream_engine",
                    payload={
                        "diary_id": entry["id"],
                        "date": day,
                        "highlights_count": len(entry["highlights"]),
                        "source": source,
                    },
                    priority=45,
                )
            )
        except Exception:
            pass
        return entry

    def run_cycle(
        self,
        episodes: Sequence[Dict[str, Any] | str] = (),
        *,
        candidate_facts: Sequence[Dict[str, Any]] | None = None,
        date_str: str = "",
        now_ts: float | None = None,
    ) -> Dict[str, Any]:
        """一键串联 Light -> REM -> Deep 三阶段梦境整合。"""
        t0 = time.monotonic()
        _log.info("[整合] 开始：片段 %d 条", len(episodes or ()))
        try:
            light = self.light_sleep(episodes, candidate_facts=candidate_facts, now_ts=now_ts)
            rem = self.rem_sleep(light, now_ts=now_ts)
            diary = self.deep_sleep(rem, date_str=date_str, now_ts=now_ts)
        except Exception as ex:
            _log.info("[整合] 失败: %s: %s", type(ex).__name__, ex)
            raise
        _log.info("[整合] 完成：事实 %d 条、冲突 %d 条、洞察 %d 条，耗时 %.0fms",
                  len(rem.get("resolved_facts") or ()), len(rem.get("conflicts") or ()),
                  len(rem.get("insights") or ()), (time.monotonic() - t0) * 1000.0)
        growth = self._run_growth_review_safe(episodes, date_str=date_str, now_ts=now_ts)
        return {"light": light, "rem": rem, "diary": diary, "growth": growth}

    def _run_growth_review_safe(
        self,
        episodes: Sequence[Dict[str, Any] | str],
        *,
        date_str: str = "",
        now_ts: float | None = None,
    ) -> Dict[str, Any]:
        """解耦的夜间成长复盘：沉淀习惯与愿望提案并推送独立成长日志，出错绝不阻断主整合。"""
        if str(os.environ.get("DFY_GROWTH_REVIEW_HOOK", "1")).strip().lower() in ("0", "false", "off"):
            return {}
        try:
            from petcore.memory.feature_wishlist import FeatureWishlist, analyze_daily_signals
            from petcore.memory.growth_journal import GrowthJournal
            from petcore.memory.habits_ledger import HabitsLedger

            app_dir = os.path.dirname(os.path.dirname(os.path.abspath(self.diary_path)))
            mem_dir = os.path.join(app_dir, "data", "memory")
            chats = [
                (ep.get("text") or ep.get("content") or "") if isinstance(ep, dict) else str(ep)
                for ep in (episodes or ())
            ]
            signals = analyze_daily_signals(
                failures=[], ignored_topics=[], chat_requests=chats, now=now_ts,
            )
            hl = HabitsLedger(mem_dir)
            hl.prune_and_promote(now=now_ts)
            new_habits: List[str] = []
            for hc in signals.get("habit_candidates") or ():
                res = hl.propose_habit(
                    str(hc.get("rule") or ""), source="dream",
                    confident=bool(hc.get("confident")), now=now_ts,
                )
                if res.get("ok"):
                    new_habits.append(str(hc.get("rule") or ""))
            wl = FeatureWishlist(mem_dir)
            new_wishes: List[Dict[str, Any]] = []
            for wp in signals.get("wishlist_proposals") or ():
                item = wl.add_or_bump(
                    str(wp.get("title") or ""), str(wp.get("reason") or ""),
                    category=str(wp.get("category") or "capability"),
                    evidence=str(wp.get("evidence") or ""), now=now_ts,
                )
                new_wishes.append(item)
            pending_q = hl.get_pending_questions()
            if new_habits or pending_q or new_wishes:
                GrowthJournal(app_dir).post_daily_digest(
                    new_habits=new_habits,
                    pending_questions=pending_q,
                    wishlist_items=new_wishes,
                    date_str=date_str,
                )
            checkup_count = 0
            try:
                from petcore.memory.self_checkup import run_self_checkup

                checkup_res = run_self_checkup(
                    app_dir,
                    signals={"messages": chats},
                    date_str=date_str,
                    now=now_ts,
                )
                checkup_count = len(checkup_res.get("suggestions") or ())
            except Exception as checkup_exc:
                _log.warning("[整合] 自我体检异常（已隔离）: %s: %s", type(checkup_exc).__name__, checkup_exc)
            evolved_count = self._run_persona_evolution_safe(
                app_dir, episodes, date_str=date_str, now_ts=now_ts,
            )
            from petcore.memory.ritual_digest import run_ritual_digests_safe

            ritual_res = run_ritual_digests_safe(app_dir, date_str=date_str, now_ts=now_ts)
            return {
                "new_habits": len(new_habits),
                "pending_questions": len(pending_q),
                "wishlist_proposals": len(new_wishes),
                "self_checkup_suggestions": checkup_count,
                "persona_evolution": evolved_count,
                "ritual_digests": ritual_res,
            }
        except Exception as exc:
            _log.warning("[整合] 成长复盘异常（已隔离）: %s: %s", type(exc).__name__, exc)
            try:
                from petcore.memory.growth_journal import GrowthJournal
                app_dir = os.path.dirname(os.path.dirname(os.path.abspath(self.diary_path)))
                GrowthJournal(app_dir).post_fault_notice("dream_growth_review", f"{type(exc).__name__}: {exc}")
            except Exception as inner:
                _log.debug("[整合] 故障通知写入跳过: %s", inner)
            return {"error": type(exc).__name__}

    def _run_persona_evolution_safe(
        self,
        app_dir: str,
        episodes: Sequence[Dict[str, Any] | str],
        *,
        date_str: str = "",
        now_ts: float | None = None,
    ) -> int:
        """解耦的自主人设演化：提炼 0-2 条自然特质并报备到独立成长日志，出错绝不阻断主整合。"""
        try:
            from petcore.memory.growth_journal import GrowthJournal
            from petcore.memory.persona_evolution import (
                evolve_persona_from_episodes,
                format_evolution_journal_notice,
            )

            new_traits = evolve_persona_from_episodes(app_dir, episodes, now=now_ts)
            if new_traits:
                notice = format_evolution_journal_notice(new_traits, date_str=date_str)
                if notice:
                    GrowthJournal(app_dir).post_message(
                        notice, kind="persona_evolution", ts=now_ts,
                    )
            return len(new_traits)
        except Exception as exc:
            _log.warning("[整合] 自主人设演化异常（已隔离）: %s: %s", type(exc).__name__, exc)
            return 0

    def load_diaries(self, limit: int = 30) -> List[Dict[str, Any]]:
        if not os.path.isfile(self.diary_path):
            return []
        try:
            with open(self.diary_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            entries = data.get("entries", []) if isinstance(data, dict) else []
            if not isinstance(entries, list):
                return []
            lim = max(1, int(limit))
            return [e for e in entries if isinstance(e, dict)][-lim:]
        except Exception:
            return []

    def get_readonly_summary(self) -> Dict[str, Any]:
        """只读摘要（绝不写入或建目录），供 life/ 与 self_care_hub 复用。"""
        empty = {"diary_count": 0, "latest_date": "", "latest_title": ""}
        try:
            if not os.path.isfile(self.diary_path):
                return empty
            with open(self.diary_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            entries = data.get("entries", []) if isinstance(data, dict) else []
            if not isinstance(entries, list):
                return empty
            valid = [e for e in entries if isinstance(e, dict)]
            if not valid:
                return empty
            latest = max(
                valid,
                key=lambda e: (str(e.get("date") or ""), float(e.get("created_at") or 0.0)),
            )
            return {
                "diary_count": len(valid),
                "latest_date": str(latest.get("date") or ""),
                "latest_title": str(latest.get("title") or ""),
            }
        except Exception:
            return empty

    def export_markdown(self, limit: int = 10) -> str:
        """导出最近梦境日记为兼容 Markdown 文本。"""
        items = self.load_diaries(limit=limit)
        if not items:
            return "# 大肥鱼梦境日记\n\n（还没有梦境记录）\n"
        lines = ["# 大肥鱼梦境日记", ""]
        for it in reversed(items):
            lines.append(f"## {it.get('title', it.get('date', ''))}")
            lines.append("")
            lines.append(str(it.get("content", "")))
            hl: Iterable[str] = it.get("highlights") or ()
            hl_list = [str(x) for x in hl if str(x).strip()]
            if hl_list:
                lines.append("")
                for h in hl_list:
                    lines.append(f"- {h}")
            lines.append("")
        return "\n".join(lines)
