# -*- coding: utf-8 -*-
"""self_checkup.py — 大肥鱼自我体检器（纯 Python，零 Qt，纯规则统计）。

职责：
1. 指标体检 (`run_self_checkup`)：统计冷场率、引擎失败率与空白场景，
   生成 1–5 条带编号的具体改进建议，并同步至 FeatureWishlist；
2. 成长日志推送与归档：将 Markdown 勾选选择题推送到「大肥鱼成长日志」
   （不改 current 会话），归档至 `data/memory/growth_journal/checkup_{date}.md`，
   并原子持久化当期选项到 `data/memory/self_checkup_state.json`；
3. 勾选解析与一键导出 (`apply_checkup_selections_and_export`)：支持解析回复文本
   （如 `选 1,3`）或扫描归档 `.md` 中的 `- [x] [1]`，自动在 FeatureWishlist 批准
   并调用 `export_approved_dev_cards` 导出开发任务卡。
"""
from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from petcore.dialogue.topic_rescuer import _is_short_reply
from petcore.memory.dev_card_export import export_approved_dev_cards
from petcore.memory.feature_wishlist import FeatureWishlist
from petcore.memory.field_feedback import (
    attach_case_evidence_to_wishlist,
    build_complaint_suggestions,
    collect_before_after_comparisons,
    collect_field_feedback,
    find_case_context,
    merge_field_feedback,
)
from petcore.memory.growth_journal import GROWTH_SESSION_ID, GrowthJournal

LOG = logging.getLogger(__name__)

_SECRET_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{10,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{10,}\b"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._-]{8,}\b"),
    re.compile(r"(?i)(api[_-]?key|token|secret|password)\s*[:=]\s*['\"]?([^\s,'\"]{4,})['\"]?"),
    re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
)
_CHECKED_ARCHIVE_RE = re.compile(r"^\s*-\s*\[[xX]\]\s*\[(\d+)\]")
_REPLY_TRIGGER_RE = re.compile(r"(?:选|选择|勾选|批准|pick|select)\s*([0-9,\s、，/]+)", re.IGNORECASE)
_BRACKET_ID_RE = re.compile(r"\[(\d+)\]")
_SAFE_PART_RE = re.compile(r"[^0-9A-Za-z_-]+")

_SLOT_LABELS = {
    "morning": "早间时段(6-11点)",
    "afternoon": "午后时段(12-17点)",
    "evening": "晚间时段(18-22点)",
    "late_night": "深夜时段(23-5点)",
}
_FEATURE_KEYWORDS = {
    "music": ("听歌", "歌单", "音乐", "放首歌", "bgm"),
    "daily_arc": ("小剧场", "连续剧", "日常进展"),
    "todo": ("待办", "提醒", "日程", "闹钟"),
}
_FEATURE_LABELS = {
    "music": "歌单点播",
    "daily_arc": "跨天小剧场",
    "todo": "待办提醒",
}
_CASE_KIND_LABELS = {
    "user_complaint": "用户吐槽",
    "engine_error": "引擎报错",
    "awkward_turn": "对话冷场",
    "proactive_ignored": "主动忽略",
}


def _redact_text(text: Any, max_len: int = 240) -> str:
    raw = str(text or "").strip()
    if not raw:
        return ""
    out = raw
    for pat in _SECRET_PATTERNS:
        if pat.groups >= 2:
            out = pat.sub(r"\1=***", out)
        else:
            out = pat.sub("***", out)
    out = " ".join(out.split())
    return out[:max_len]


def _safe_date(date_str: str, now_ts: float) -> str:
    cleaned = _SAFE_PART_RE.sub("", (date_str or "").strip())
    if cleaned:
        return cleaned[:20]
    return datetime.fromtimestamp(now_ts).strftime("%Y-%m-%d")


def _atomic_write_text(path: str, content: str) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    tmp_path = ""
    try:
        fd, tmp_path = tempfile.mkstemp(prefix=".sc_", suffix=".tmp", dir=parent)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
        tmp_path = ""
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError as exc:
                LOG.debug("[self_checkup] 清理临时文件失败 (%s): %s", tmp_path, exc)


def _load_json_safe(path: str) -> Any:
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception as exc:
        LOG.debug("[self_checkup] 读取 JSON 失败 (%s): %s", path, exc)
        return None


def _hour_to_slot(hour: int) -> str:
    if 6 <= hour <= 11:
        return "morning"
    if 12 <= hour <= 17:
        return "afternoon"
    if 18 <= hour <= 22:
        return "evening"
    return "late_night"


def _extract_chats_and_faults(
    app_dir: str,
    signals: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], list[str]]:
    """提取用户消息记录与故障模块名列表。"""
    messages: list[dict[str, Any]] = []
    fault_modules: list[str] = []

    raw_msgs = signals.get("messages") if signals.get("messages") is not None else signals.get("chats")
    if isinstance(raw_msgs, Sequence) and not isinstance(raw_msgs, (str, bytes)):
        for item in raw_msgs:
            if isinstance(item, str):
                messages.append({"role": "user", "content": item})
            elif isinstance(item, Mapping):
                messages.append(dict(item))
    else:
        chats_data = _load_json_safe(os.path.join(app_dir, "data", "chat", "chats.json"))
        if isinstance(chats_data, Mapping):
            for sess in chats_data.get("sessions") or ():
                if not isinstance(sess, Mapping):
                    continue
                is_journal = sess.get("id") == GROWTH_SESSION_ID
                for msg in sess.get("messages") or ():
                    if not isinstance(msg, Mapping):
                        continue
                    if is_journal:
                        meta = msg.get("meta")
                        if isinstance(meta, Mapping) and meta.get("kind") == "fault":
                            content = str(msg.get("content") or "")
                            m = re.search(r"模块[：:]\s*([^\s\n]+)", content)
                            fault_modules.append(m.group(1) if m else "runtime")
                    else:
                        messages.append(dict(msg))

    raw_failures = (
        signals.get("engine_failures")
        if signals.get("engine_failures") is not None
        else signals.get("failures")
    )
    if isinstance(raw_failures, Sequence) and not isinstance(raw_failures, (str, bytes)):
        for item in raw_failures:
            if isinstance(item, Mapping):
                mod = str(item.get("module") or item.get("engine") or item.get("name") or "engine").strip()
                fault_modules.append(mod or "engine")
            elif isinstance(item, str) and item.strip():
                fault_modules.append(item.strip())

    return messages, fault_modules


def _collect_metrics(app_dir: str, signals: Mapping[str, Any]) -> dict[str, Any]:
    """统计冷场率、引擎失败率与空白场景。"""
    messages, fault_modules = _extract_chats_and_faults(app_dir, signals)

    user_texts = [
        str(m.get("content") or m.get("text") or "").strip()
        for m in messages
        if str(m.get("role") or "user").strip().lower() == "user"
    ]
    user_texts = [t for t in user_texts if t]
    short_hits = sum(1 for t in user_texts if _is_short_reply(t))
    short_reply_rate = round(short_hits / len(user_texts), 4) if user_texts else 0.0

    pacer_data = signals.get("pacer")
    if not isinstance(pacer_data, Mapping):
        pacer_data = _load_json_safe(os.path.join(app_dir, "data", "memory", "adaptive_pacer.json")) or {}
    engaged = int(pacer_data.get("engaged_count", 0) or 0) + int(pacer_data.get("accepted_count", 0) or 0)
    ignored = int(pacer_data.get("ignored_count", 0) or 0) + int(pacer_data.get("rejected_count", 0) or 0)
    total_proactive = engaged + ignored
    proactive_ignore_rate = round(ignored / total_proactive, 4) if total_proactive > 0 else 0.0

    if signals.get("awkward_rate") is not None:
        awkward_rate = max(0.0, min(1.0, float(signals["awkward_rate"])))
    elif user_texts and total_proactive > 0:
        awkward_rate = round(0.5 * short_reply_rate + 0.5 * proactive_ignore_rate, 4)
    else:
        awkward_rate = max(short_reply_rate, proactive_ignore_rate)

    failure_count = len(fault_modules)
    total_runs = int(signals.get("engine_total_runs") or signals.get("total_runs") or 0)
    if signals.get("engine_failure_rate") is not None:
        engine_failure_rate = max(0.0, min(1.0, float(signals["engine_failure_rate"])))
    elif total_runs > 0:
        engine_failure_rate = round(min(1.0, failure_count / total_runs), 4)
    elif failure_count > 0:
        denom = max(failure_count, len(messages), 10)
        engine_failure_rate = round(min(1.0, failure_count / denom), 4)
    else:
        engine_failure_rate = 0.0

    top_failed = [mod for mod, _ in Counter(fault_modules).most_common(3)]
    blank_scenarios = _detect_blank_scenarios(app_dir, signals, messages)

    return {
        "awkward_rate": round(awkward_rate, 4),
        "short_reply_rate": short_reply_rate,
        "proactive_ignore_rate": proactive_ignore_rate,
        "engine_failure_rate": round(engine_failure_rate, 4),
        "failure_count": failure_count,
        "top_failed_modules": top_failed,
        "blank_scenarios": blank_scenarios,
    }


def _detect_blank_scenarios(
    app_dir: str,
    signals: Mapping[str, Any],
    messages: Sequence[Mapping[str, Any]],
) -> list[str]:
    blanks: list[str] = []
    explicit = signals.get("blank_scenarios")
    if isinstance(explicit, Sequence) and not isinstance(explicit, (str, bytes)):
        for item in explicit:
            val = _redact_text(item, max_len=40)
            if val and val not in blanks:
                blanks.append(val)

    active_slots: set[str] = set()
    raw_hours = signals.get("active_hours")
    if isinstance(raw_hours, Sequence) and not isinstance(raw_hours, (str, bytes)):
        for h in raw_hours:
            try:
                active_slots.add(_hour_to_slot(int(h) % 24))
            except (TypeError, ValueError):
                continue
    for msg in messages:
        ts = msg.get("ts")
        if ts is not None:
            try:
                active_slots.add(_hour_to_slot(datetime.fromtimestamp(float(ts)).hour))
            except (TypeError, ValueError, OSError):
                continue
    if active_slots:
        for slot in ("morning", "afternoon", "evening", "late_night"):
            if slot not in active_slots and slot not in blanks:
                blanks.append(slot)

    triggered = set(str(x).strip() for x in (signals.get("triggered_features") or ()) if str(x).strip())
    all_text = " ".join(str(m.get("content") or m.get("text") or "") for m in messages).lower()
    if os.path.isfile(os.path.join(app_dir, "daily_living.json")):
        triggered.add("daily_arc")
    for feat, kws in _FEATURE_KEYWORDS.items():
        if feat in triggered or any(kw in all_text for kw in kws):
            continue
        if feat not in blanks:
            blanks.append(feat)
    return blanks[:6]


def _build_suggestions(metrics: Mapping[str, Any]) -> list[dict[str, Any]]:
    """基于体检指标生成 1–5 条带编号的可落地改进建议。"""
    top_cases = list(metrics.get("top_cases") or ())
    raw: list[dict[str, Any]] = build_complaint_suggestions(top_cases)
    awk = float(metrics.get("awkward_rate", 0.0))
    short_r = float(metrics.get("short_reply_rate", 0.0))
    ign_r = float(metrics.get("proactive_ignore_rate", 0.0))
    fail_r = float(metrics.get("engine_failure_rate", 0.0))
    fail_cnt = int(metrics.get("failure_count", 0))
    top_mods = list(metrics.get("top_failed_modules") or ())
    blanks = list(metrics.get("blank_scenarios") or ())

    if awk >= 0.35 or short_r >= 0.4 or ign_r >= 0.4:
        raw.append(
            {
                "title": "优化冷场救场与主动打扰节律",
                "reason": "近期短回复或主动搭话忽略偏高，需要更轻量的带节奏开场与冷却收敛",
                "category": "dialogue",
                "priority": "P0" if awk >= 0.6 else "P1",
                "evidence": f"冷场率 {awk:.0%}（短回复 {short_r:.0%}，忽略率 {ign_r:.0%}）",
            }
        )

    if fail_r >= 0.1 or fail_cnt >= 2:
        mod_hint = "、".join(_redact_text(m, 30) for m in top_mods[:2]) or "核心引擎"
        raw.append(
            {
                "title": f"加固 {mod_hint} 故障兜底与自愈机制",
                "reason": "运行期间存在模块失败记录，建议补充超时隔离与离线降级路径",
                "category": "stability",
                "priority": "P0" if fail_r >= 0.25 else "P1",
                "evidence": f"引擎失败率 {fail_r:.0%}（记录故障 {fail_cnt} 次）",
            }
        )

    for scenario in blanks:
        if len(raw) >= 5:
            break
        if scenario in _SLOT_LABELS:
            label = _SLOT_LABELS[scenario]
            raw.append(
                {
                    "title": f"补齐{label}轻量陪伴互动",
                    "reason": f"{label}互动长期空白，可增加低打扰的时段轻问候或状态分享",
                    "category": "scenario",
                    "priority": "P2",
                    "evidence": f"空白场景：{label}",
                }
            )
        elif scenario in _FEATURE_LABELS:
            label = _FEATURE_LABELS[scenario]
            raw.append(
                {
                    "title": f"激活{label}自然触发与快捷入口",
                    "reason": f"{label}近期未被触发，建议在轻话题卡片中提供一键引导",
                    "category": "capability",
                    "priority": "P2",
                    "evidence": f"未触发场景：{label}",
                }
            )
        else:
            clean_sc = _redact_text(scenario, 30)
            raw.append(
                {
                    "title": f"补齐「{clean_sc}」空白陪伴场景",
                    "reason": f"检测到「{clean_sc}」场景缺少有效触达，建议补充对应轻互动规则",
                    "category": "scenario",
                    "priority": "P2",
                    "evidence": f"空白场景：{clean_sc}",
                }
            )

    if not raw:
        raw.append(
            {
                "title": "定期复盘高频话题与专属梗库",
                "reason": "当前各项指标稳定，可沉淀新梗与偏好以持续提升陪伴新鲜感",
                "category": "experience",
                "priority": "P2",
                "evidence": f"冷场率 {awk:.0%}，引擎失败率 {fail_r:.0%}",
            }
        )

    suggestions: list[dict[str, Any]] = []
    for idx, item in enumerate(raw[:5], start=1):
        cat = _redact_text(item["category"], 32) or "capability"
        case_ctx = _redact_text(item.get("case_context") or find_case_context(cat, top_cases), 160)
        suggestions.append(
            {
                "option_id": str(idx),
                "title": _redact_text(item["title"], 80),
                "reason": _redact_text(item["reason"], 160),
                "category": cat,
                "priority": str(item.get("priority") or "P2"),
                "evidence": _redact_text(item["evidence"], 120),
                "case_context": case_ctx,
            }
        )
    return suggestions


def _format_checkup_markdown(
    day: str,
    metrics: Mapping[str, Any],
    suggestions: Sequence[Mapping[str, Any]],
    *,
    before_after: Sequence[Mapping[str, Any]] = (),
) -> str:
    blanks = list(metrics.get("blank_scenarios") or ())
    blank_labels = [_SLOT_LABELS.get(b, _FEATURE_LABELS.get(b, str(b))) for b in blanks]
    blank_str = "、".join(blank_labels) if blank_labels else "暂无明显空白"
    lines = [
        f"# 大肥鱼自我体检报告（{day}）",
        "",
        "## 核心指标",
        (
            f"- 冷场率：{metrics['awkward_rate']:.0%}"
            f"（短回复占比 {metrics['short_reply_rate']:.0%}，"
            f"主动忽略率 {metrics['proactive_ignore_rate']:.0%}）"
        ),
        (
            f"- 引擎失败率：{metrics['engine_failure_rate']:.0%}"
            f"（记录故障 {metrics['failure_count']} 次）"
        ),
        f"- 空白场景：{_redact_text(blank_str, 160)}",
        "",
        "## 改进建议（选择题）",
    ]
    for sug in suggestions:
        lines.append(
            f"- [ ] [{sug['option_id']}] {sug['title']} — {sug['reason']}（证据：{sug['evidence']}）"
        )

    top_cases = list(metrics.get("top_cases") or ())
    if top_cases:
        lines.extend(["", "## 今日真实翻车现场"])
        for case in top_cases[:3]:
            kind_label = _CASE_KIND_LABELS.get(str(case.get("kind") or ""), "实战片段")
            summary = _redact_text(case.get("summary") or "", 140)
            ctx = _redact_text(case.get("context") or "", 200)
            if ctx:
                lines.append(f"- [{kind_label}] {summary}（现场：{ctx}）")
            else:
                lines.append(f"- [{kind_label}] {summary}")

    if before_after:
        lines.extend(["", "## 改后实战效果对比（Before vs After）"])
        for comp in before_after:
            line = _redact_text(comp.get("summary_line") or "", 220)
            if line:
                lines.append(f"- {line}")

    lines.extend(
        [
            "",
            (
                f"> 操作指引：直接回复 `选 1,3`（或 `选1、2`），"
                f"或在归档 `checkup_{day}.md` 中勾选 `- [x]`，即可自动批准并导出开发任务卡。"
            ),
        ]
    )
    return "\n".join(lines).strip() + "\n"


def run_self_checkup(
    app_dir: str,
    *,
    signals: Mapping[str, Any] | None = None,
    date_str: str = "",
    now: float | None = None,
    post_to_journal: bool = True,
) -> dict[str, Any]:
    """执行一次规则统计自我体检，推送选择题到成长日志并归档持久化。"""
    root = os.path.abspath(app_dir)
    ts = float(now) if now is not None else time.time()
    day = _safe_date(date_str, ts)
    sig = signals if isinstance(signals, Mapping) else {}

    metrics = _collect_metrics(root, sig)
    field_summary = collect_field_feedback(root, ts)
    merge_field_feedback(metrics, sig, field_summary)
    suggestions = _build_suggestions(metrics)

    mem_dir = os.path.join(root, "data", "memory")
    wishlist = FeatureWishlist(mem_dir)
    for sug in suggestions:
        ev_text = sug["evidence"]
        if sug.get("case_context"):
            ev_text = f"{ev_text}｜现场：{sug['case_context']}"
        wish = wishlist.add_or_bump(
            sug["title"],
            sug["reason"],
            category=sug["category"],
            evidence=ev_text,
            now=ts,
        )
        sug["wishlist_id"] = str(wish.get("id") or "")

    before_after = collect_before_after_comparisons(root, wishlist, sig, ts)
    markdown = _format_checkup_markdown(day, metrics, suggestions, before_after=before_after)

    archive_dir = os.path.join(mem_dir, "growth_journal")
    archive_path = os.path.join(archive_dir, f"checkup_{day}.md")
    _atomic_write_text(archive_path, markdown)

    state_path = os.path.join(mem_dir, "self_checkup_state.json")
    state_payload = {
        "version": 1,
        "date": day,
        "updated_at": ts,
        "metrics": metrics,
        "options": suggestions,
        "before_after": before_after,
        "archive_path": archive_path,
    }
    _atomic_write_text(state_path, json.dumps(state_payload, ensure_ascii=False, indent=2))

    posted = False
    if post_to_journal:
        GrowthJournal(root).post_message(markdown, kind="self_checkup", ts=ts)
        posted = True

    return {
        "date": day,
        "metrics": metrics,
        "suggestions": suggestions,
        "field_feedback": field_summary,
        "before_after": before_after,
        "markdown": markdown,
        "archive_path": archive_path,
        "state_path": state_path,
        "posted": posted,
    }


def parse_selection_reply(text: str) -> list[str]:
    """解析用户勾选回复文本（如 '选 1,3'、'选1、2'、'[1] [2]'），返回去重编号列表。"""
    raw = str(text or "").strip()
    if not raw:
        return []
    found: list[str] = []
    for match in _REPLY_TRIGGER_RE.finditer(raw):
        found.extend(re.findall(r"\d+", match.group(1)))
    for match in _BRACKET_ID_RE.finditer(raw):
        found.append(match.group(1))
    seen: set[str] = set()
    ordered: list[str] = []
    for num in found:
        if num not in seen:
            seen.add(num)
            ordered.append(num)
    return ordered


def scan_checked_archive_options(archive_dir: str) -> list[str]:
    """扫描 checkup_*.md 归档文件中已勾选的 `- [x] [编号]` 条目。"""
    if not os.path.isdir(archive_dir):
        return []
    seen: set[str] = set()
    ordered: list[str] = []
    try:
        names = sorted(n for n in os.listdir(archive_dir) if n.startswith("checkup_") and n.endswith(".md"))
    except OSError as exc:
        LOG.debug("[self_checkup] 扫描归档目录失败 (%s): %s", archive_dir, exc)
        return []
    for name in names:
        full = os.path.join(archive_dir, name)
        try:
            with open(full, "r", encoding="utf-8") as fh:
                for line in fh:
                    m = _CHECKED_ARCHIVE_RE.match(line)
                    if m and m.group(1) not in seen:
                        seen.add(m.group(1))
                        ordered.append(m.group(1))
        except OSError as exc:
            LOG.debug("[self_checkup] 读取体检归档失败 (%s): %s", full, exc)
    return ordered


def apply_checkup_selections_and_export(
    app_dir: str,
    *,
    reply_text: str = "",
    scan_archives: bool = True,
    out_dir: str = "",
) -> dict[str, Any]:
    """解析勾选结果，在 FeatureWishlist 批准对应项并导出开发任务卡。"""
    root = os.path.abspath(app_dir)
    mem_dir = os.path.join(root, "data", "memory")
    archive_dir = os.path.join(mem_dir, "growth_journal")
    state_path = os.path.join(mem_dir, "self_checkup_state.json")

    selected: list[str] = []
    for opt_id in parse_selection_reply(reply_text):
        if opt_id not in selected:
            selected.append(opt_id)
    if scan_archives:
        for opt_id in scan_checked_archive_options(archive_dir):
            if opt_id not in selected:
                selected.append(opt_id)

    state = _load_json_safe(state_path)
    options = state.get("options") if isinstance(state, Mapping) else []
    opt_map: dict[str, dict[str, Any]] = {}
    if isinstance(options, list):
        for opt in options:
            if isinstance(opt, Mapping) and opt.get("option_id"):
                opt_map[str(opt["option_id"])] = dict(opt)

    wishlist = FeatureWishlist(mem_dir)
    approved_ids: list[str] = []
    for opt_id in selected:
        opt = opt_map.get(opt_id)
        if not opt:
            continue
        wish_id = str(opt.get("wishlist_id") or "")
        if not wish_id:
            wish = wishlist.add_or_bump(
                str(opt.get("title") or ""),
                str(opt.get("reason") or ""),
                category=str(opt.get("category") or "capability"),
                evidence=str(opt.get("evidence") or ""),
            )
            wish_id = str(wish.get("id") or "")
        if wish_id:
            attach_case_evidence_to_wishlist(wishlist, wish_id, opt)
        if wish_id and wishlist.set_status(wish_id, "approved"):
            approved_ids.append(wish_id)

    target_out = os.path.abspath(out_dir) if out_dir else os.path.join(mem_dir, "dev_cards")
    exported_cards = export_approved_dev_cards(mem_dir, target_out) if approved_ids else []

    if isinstance(state, dict) and approved_ids:
        state["approved_option_ids"] = list(selected)
        state["exported_cards"] = list(exported_cards)
        _atomic_write_text(state_path, json.dumps(state, ensure_ascii=False, indent=2))

    summary = (
        f"已批准 {len(approved_ids)} 项建议，导出 {len(exported_cards)} 张开发任务卡"
        if approved_ids
        else "未检测到可批准的勾选编号"
    )
    return {
        "selected_option_ids": selected,
        "approved_wishlist_ids": approved_ids,
        "exported_cards": exported_cards,
        "summary": summary,
    }


__all__ = [
    "apply_checkup_selections_and_export",
    "parse_selection_reply",
    "run_self_checkup",
    "scan_checked_archive_options",
]
