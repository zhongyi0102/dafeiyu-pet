# -*- coding: utf-8 -*-
"""self_care_hub.py — 自我关怀领域（梦境整合/摘要/每日成长/自我认知）的唯一写入真源（纯 Python，零 Qt）。

app 层只保留 Qt 线程调度；life 层通过 get_self_care_readonly_snapshot 只读消费。
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any

from petcore import json_store

_log = logging.getLogger("dafeiyu")

GROWTH_CATCHUP_FILENAME = "growth_catchup.json"


def growth_catchup_path(app_dir: str) -> str:
    return os.path.join(app_dir, "data", "state", GROWTH_CATCHUP_FILENAME)


def collect_recent_chat_episodes(app_dir: str, limit: int = 60) -> list[str]:
    """安全读取本地聊天记录近期消息文本。"""
    path = os.path.join(app_dir, "data", "chat", "chats.json")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        _log.debug("[成长补跑] 读取聊天记录失败: %s", exc)
        return []
    out: list[str] = []
    sessions = data.get("sessions") if isinstance(data, dict) else []
    for sess in sessions or []:
        if not isinstance(sess, dict):
            continue
        for msg in sess.get("messages") or []:
            if isinstance(msg, dict):
                text = str(msg.get("content") or "").strip()
                if text:
                    out.append(text)
    return out[-limit:] if limit > 0 else []


def _run_self_checkup(app_dir: str, episodes: list[str], today: str, ts: float) -> int:
    try:
        from petcore.memory.self_checkup import run_self_checkup

        res = run_self_checkup(
            app_dir, signals={"messages": episodes}, date_str=today, now=ts
        )
        return len((res or {}).get("suggestions") or ())
    except Exception as exc:
        _log.warning("[成长补跑] 自我体检异常（已隔离）: %s: %s", type(exc).__name__, exc)
        return 0


def _run_persona_evolution(app_dir: str, episodes: list[str], today: str, ts: float) -> int:
    try:
        from petcore.memory.growth_journal import GrowthJournal
        from petcore.memory.persona_evolution import (
            evolve_persona_from_episodes,
            format_evolution_journal_notice,
        )

        traits = evolve_persona_from_episodes(app_dir, episodes, now=ts)
        count = len(traits or [])
        if traits:
            notice = format_evolution_journal_notice(traits, date_str=today)
            if notice:
                GrowthJournal(app_dir).post_message(
                    notice, kind="persona_evolution", ts=ts
                )
        return count
    except Exception as exc:
        _log.warning("[成长补跑] 人设演化异常（已隔离）: %s: %s", type(exc).__name__, exc)
        return 0


def _run_ritual_digests(app_dir: str, today: str, ts: float) -> dict:
    try:
        from petcore.memory.ritual_digest import run_ritual_digests_safe

        res = run_ritual_digests_safe(app_dir, date_str=today, now_ts=ts)
        return res if isinstance(res, dict) else {}
    except Exception as exc:
        _log.warning("[成长补跑] 仪式汇总异常（已隔离）: %s: %s", type(exc).__name__, exc)
        return {}


def run_daily_growth_maintenance(
    app_dir: str,
    *,
    ts: float,
    today: str,
    episodes: list[str] | None = None,
    persist_state: bool = True,
) -> dict[str, Any]:
    """静默执行自我体检 / 人设演化 / 仪式汇总，可选落盘每日补跑状态。"""
    eps = collect_recent_chat_episodes(app_dir) if episodes is None else list(episodes)
    results: dict[str, Any] = {
        "self_checkup": _run_self_checkup(app_dir, eps, today, ts),
        "persona_evolution": _run_persona_evolution(app_dir, eps, today, ts),
        "ritual_digests": _run_ritual_digests(app_dir, today, ts),
        "state_saved": False,
    }
    if persist_state:
        path = growth_catchup_path(app_dir)
        try:
            ok = bool(json_store.save(path, {"last_date": today, "last_ts": ts}))
            if not ok:
                _log.warning("[成长补跑] 写入状态失败: %s", path)
            results["state_saved"] = ok
        except Exception as exc:
            _log.warning("[成长补跑] 写入状态异常: %s: %s", type(exc).__name__, exc)
    return results


def rebuild_memory_digests(app_dir: str, items: list[dict]) -> dict[str, int]:
    """日（前 8 条）/周（前 12 条）/月（前 15 条）三层摘要 upsert + prune + save。"""
    from petcore.memory import digest as DG

    data = DG.load(app_dir)
    for level, cap in (("day", 8), ("week", 12), ("month", 15)):
        for key, group in DG.group_items(items, level).items():
            texts = [m.get("text") or "" for m in group[:cap]]
            DG.upsert(
                data,
                level,
                key,
                "\n".join(t for t in texts if t),
                refs=[m.get("id") for m in group],
            )
    DG.prune(data)
    DG.save(app_dir, data)
    return {
        "day": len(data.get("day") or {}),
        "week": len(data.get("week") or {}),
        "month": len(data.get("month") or {}),
    }


def apply_dream_consolidation(
    memory_store, raw_reply: str, *, app_dir: str = ""
) -> dict[str, Any]:
    """解析并应用梦境整合动作（memory/ 为唯一写入路径）。"""
    from petcore.memory import dream as MD

    try:
        actions, err = MD.parse_actions(raw_reply)
        if err:
            return {"ok": False, "error": str(err), "actions_count": 0, "stats": {}}
        if not actions:
            return {"ok": True, "error": "", "actions_count": 0, "stats": {}}
        stats = MD.apply_actions(memory_store, actions)
        return {
            "ok": True,
            "error": "",
            "actions_count": len(actions),
            "stats": stats if isinstance(stats, dict) else {},
        }
    except Exception as exc:
        return {
            "ok": False,
            "error": "%s: %s" % (type(exc).__name__, exc),
            "actions_count": 0,
            "stats": {},
        }


def apply_self_reflection(app_dir: str, candidates: list) -> dict[str, Any]:
    """提交自我认知候选观察并渲染文本。"""
    from petcore import self_model as SM

    adopted, st = SM.observe(app_dir, candidates)
    rendered = SM.render_text(st)
    return {
        "adopted": list(adopted or []),
        "state": st if isinstance(st, dict) else {},
        "rendered_text": str(rendered or ""),
    }


def _read_json_readonly(path: str) -> Any:
    try:
        if not os.path.isfile(path):
            return None
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


def _first_existing(app_dir: str, rels: tuple[str, ...]) -> str:
    for rel in rels:
        p = os.path.join(app_dir, *rel.split("/"))
        if os.path.isfile(p):
            return p
    return ""


def get_self_care_readonly_snapshot(app_dir: str) -> dict[str, Any]:
    """只读快照：绝不创建或写入任何文件/目录，供 life/ 层消费。"""
    base = str(app_dir or "")
    snap: dict[str, Any] = {
        "growth_last_date": "",
        "growth_last_ts": 0.0,
        "dream_diary_count": 0,
        "dream_latest_date": "",
        "dream_latest_title": "",
        "portrait_confirmed_count": 0,
        "self_model_count": 0,
    }
    if not base:
        return snap

    state = _read_json_readonly(
        _first_existing(base, ("data/state/" + GROWTH_CATCHUP_FILENAME,))
    )
    if isinstance(state, dict):
        snap["growth_last_date"] = str(state.get("last_date") or "")
        try:
            snap["growth_last_ts"] = float(state.get("last_ts") or 0.0)
        except (TypeError, ValueError):
            snap["growth_last_ts"] = 0.0

    diary_path = _first_existing(
        base,
        (
            "memory/dream_diary.json",
            "memory/dream_diaries.json",
            "data/memory/dream_diary.json",
        ),
    )
    if diary_path:
        try:
            from petcore.memory.dream_engine import DreamConsolidationEngine

            eng = DreamConsolidationEngine(base)
            eng.diary_path = diary_path
            summary = eng.get_readonly_summary()
            snap["dream_diary_count"] = int(summary.get("diary_count") or 0)
            snap["dream_latest_date"] = str(summary.get("latest_date") or "")
            snap["dream_latest_title"] = str(summary.get("latest_title") or "")
        except Exception:
            pass

    portrait = _read_json_readonly(
        _first_existing(
            base,
            ("data/memory/user_portrait.json", "memory/user_portrait.json"),
        )
    )
    if isinstance(portrait, dict):
        dims = portrait.get("dimensions")
        if isinstance(dims, dict):
            snap["portrait_confirmed_count"] = sum(
                len(v) for v in dims.values() if isinstance(v, list)
            )

    self_model = _read_json_readonly(
        _first_existing(
            base,
            ("data/memory/self_model.json", "memory/self_model.json"),
        )
    )
    if isinstance(self_model, dict):
        items = self_model.get("items")
        if isinstance(items, list):
            snap["self_model_count"] = len(
                [x for x in items if str(x or "").strip()]
            )
    return snap
