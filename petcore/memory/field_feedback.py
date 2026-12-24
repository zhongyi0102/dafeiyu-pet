# -*- coding: utf-8 -*-
"""field_feedback.py — 实战反馈遥测账本（纯 Python，零 Qt，零网络依赖）。

职责：
1. 识别用户任意会话内的一键轻吐槽（`/吐槽`、`记个槽点：`、`槽点：`）；
2. 追加记录 4 类脱敏实战遥测事件到 `<app_dir>/data/memory/field_feedback.jsonl`：
   - proactive_outcome（主动触达曝光/点击/回复/忽略）
   - chat_rhythm（对话冷场与轮次节奏）
   - engine_error（模块报错摘要与上下文）
   - user_complaint（用户槽点与最近上下文）
3. 提供时间窗聚合 `summarize_window` 与改前改后对比 `compare_before_after`。
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from collections.abc import Mapping, Sequence
from typing import Any

LOG = logging.getLogger(__name__)

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{6,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{10,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{10,}\b"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._-]{6,}\b"),
    re.compile(r"(?i)\b(api[_-]?key|access[_-]?token|token|secret|password|passwd)\s*[:=]\s*['\"]?([^\s,'\"]{3,})['\"]?"),
    re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
)

_COMPLAINT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^\s*/吐槽(?:\s+|[:：]\s*)(.+?)\s*$", re.DOTALL),
    re.compile(r"^\s*记个槽点(?:\s*[:：]\s*|\s+)(.+?)\s*$", re.DOTALL),
    re.compile(r"^\s*槽点\s*[:：]\s*(.+?)\s*$", re.DOTALL),
)

_VALID_OUTCOMES = frozenset({"shown", "clicked", "replied", "ignored"})


def redact_text(text: Any, max_len: int = 240) -> str:
    """脱敏 API Key / Token / 密码 / 邮箱 / 手机号并压缩空白。"""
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
    if max_len > 0 and len(out) > max_len:
        out = out[:max_len].rstrip()
    return out


def detect_explicit_complaint(text: str) -> str | None:
    """识别一键轻吐槽指令，命中返回清洗后的槽点文本，普通聊天返回 None。"""
    raw = str(text or "").strip()
    if not raw:
        return None
    for pat in _COMPLAINT_PATTERNS:
        match = pat.match(raw)
        if match:
            cleaned = redact_text(match.group(1), max_len=300)
            return cleaned or None
    return None


def _normalize_context(recent_context: Sequence[Mapping[str, Any] | str] | None) -> list[str]:
    if not recent_context or isinstance(recent_context, (str, bytes)):
        return []
    result: list[str] = []
    for item in recent_context:
        if isinstance(item, Mapping):
            role = str(item.get("role") or "user").strip().lower()
            label = "用户" if role == "user" else ("大肥鱼" if role == "assistant" else role)
            content = redact_text(item.get("content") or item.get("text") or "", max_len=140)
            if content:
                result.append(f"{label}: {content}")
        else:
            content = redact_text(item, max_len=140)
            if content:
                result.append(content)
    return result[-6:]


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _build_top_cases(events: Sequence[dict[str, Any]], limit: int = 3) -> list[dict[str, Any]]:
    """按优先级（用户槽点 > 引擎报错 > 冷场/忽略片段）挑选最多 3 条代表性脱敏现场。"""
    complaints: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    friction: list[dict[str, Any]] = []

    for ev in events:
        etype = str(ev.get("type") or "")
        ev_ts = _safe_float(ev.get("ts"), 0.0)
        if etype == "user_complaint":
            ctx_list = ev.get("recent_context") or []
            ctx_str = " | ".join(redact_text(x, 100) for x in ctx_list if str(x).strip())
            complaints.append({
                "kind": "user_complaint",
                "summary": redact_text(ev.get("note") or "", 140),
                "context": redact_text(ctx_str, 220),
                "ts": ev_ts,
            })
        elif etype == "engine_error":
            mod = redact_text(ev.get("module") or "engine", 40) or "engine"
            err = redact_text(ev.get("err_summary") or "未知异常", 120)
            errors.append({
                "kind": "engine_error",
                "summary": f"[{mod}] {err}",
                "context": redact_text(ev.get("context") or "", 200),
                "ts": ev_ts,
            })
        elif etype == "chat_rhythm" and bool(ev.get("is_awkward")):
            u = redact_text(ev.get("user_text") or "", 80)
            a = redact_text(ev.get("reply_text") or "", 80)
            friction.append({
                "kind": "awkward_turn",
                "summary": f"冷场对话：用户「{u}」",
                "context": redact_text(f"用户: {u} | 大肥鱼: {a}", 200),
                "ts": ev_ts,
            })
        elif etype == "proactive_outcome" and str(ev.get("outcome") or "") == "ignored":
            cap = redact_text(ev.get("cap_name") or "proactive", 40)
            msg = redact_text(ev.get("message") or "", 100)
            friction.append({
                "kind": "proactive_ignored",
                "summary": f"主动触达被忽略（{cap}）",
                "context": msg,
                "ts": ev_ts,
            })

    ordered: list[dict[str, Any]] = []
    for bucket in (complaints, errors, friction):
        bucket.sort(key=lambda item: -float(item.get("ts", 0.0)))
        for item in bucket:
            if len(ordered) >= limit:
                return ordered
            ordered.append(item)
    return ordered


class FieldFeedbackStore:
    """实战反馈 JSONL 遥测账本。"""

    def __init__(self, app_dir: str) -> None:
        self.app_dir = os.path.abspath(app_dir)
        self.file_path = os.path.join(self.app_dir, "data", "memory", "field_feedback.jsonl")

    def _append_event(self, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            parent = os.path.dirname(self.file_path)
            os.makedirs(parent, exist_ok=True)
            line = json.dumps(payload, ensure_ascii=False)
            with open(self.file_path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except Exception as exc:
            LOG.debug("[field_feedback] 写入遥测事件失败 (%s): %s", self.file_path, exc)
        return dict(payload)

    def record_proactive_outcome(
        self,
        cap_name: str,
        outcome: str,
        *,
        message: str = "",
        latency_sec: float = 0.0,
        ts: float | None = None,
    ) -> dict[str, Any]:
        norm_outcome = str(outcome or "shown").strip().lower()
        if norm_outcome not in _VALID_OUTCOMES:
            norm_outcome = "shown"
        payload = {
            "type": "proactive_outcome",
            "cap_name": redact_text(cap_name, max_len=60) or "proactive",
            "outcome": norm_outcome,
            "message": redact_text(message, max_len=200),
            "latency_sec": round(max(0.0, _safe_float(latency_sec, 0.0)), 3),
            "ts": _safe_float(ts, time.time()) if ts is not None else time.time(),
        }
        return self._append_event(payload)

    def record_chat_rhythm(
        self,
        user_text: str,
        reply_text: str,
        *,
        is_awkward: bool = False,
        turn_depth: int = 1,
        ts: float | None = None,
    ) -> dict[str, Any]:
        try:
            depth = max(1, int(turn_depth))
        except (TypeError, ValueError):
            depth = 1
        payload = {
            "type": "chat_rhythm",
            "user_text": redact_text(user_text, max_len=200),
            "reply_text": redact_text(reply_text, max_len=200),
            "is_awkward": bool(is_awkward),
            "turn_depth": depth,
            "ts": _safe_float(ts, time.time()) if ts is not None else time.time(),
        }
        return self._append_event(payload)

    def record_engine_error(
        self,
        module: str,
        err_summary: str,
        *,
        context: str = "",
        ts: float | None = None,
    ) -> dict[str, Any]:
        payload = {
            "type": "engine_error",
            "module": redact_text(module, max_len=60) or "engine",
            "err_summary": redact_text(err_summary, max_len=200) or "error",
            "context": redact_text(context, max_len=240),
            "ts": _safe_float(ts, time.time()) if ts is not None else time.time(),
        }
        return self._append_event(payload)

    def record_user_complaint(
        self,
        note: str,
        *,
        recent_context: Sequence[Mapping[str, Any] | str] | None = None,
        source: str = "explicit",
        ts: float | None = None,
    ) -> dict[str, Any]:
        payload = {
            "type": "user_complaint",
            "note": redact_text(note, max_len=300),
            "recent_context": _normalize_context(recent_context),
            "source": redact_text(source, max_len=40) or "explicit",
            "ts": _safe_float(ts, time.time()) if ts is not None else time.time(),
        }
        return self._append_event(payload)

    def load_events(
        self,
        *,
        start_ts: float | None = None,
        end_ts: float | None = None,
        end_exclusive: bool = False,
    ) -> list[dict[str, Any]]:
        if not os.path.isfile(self.file_path):
            return []
        events: list[dict[str, Any]] = []
        try:
            with open(self.file_path, "r", encoding="utf-8") as fh:
                for line_no, raw_line in enumerate(fh, start=1):
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except Exception as exc:
                        LOG.debug("[field_feedback] 跳过损坏行 #%d: %s", line_no, exc)
                        continue
                    if not isinstance(obj, dict):
                        continue
                    ev_ts = _safe_float(obj.get("ts"), -1.0)
                    if start_ts is not None and ev_ts < float(start_ts):
                        continue
                    if end_ts is not None:
                        if end_exclusive and ev_ts >= float(end_ts):
                            continue
                        if not end_exclusive and ev_ts > float(end_ts):
                            continue
                    events.append(obj)
        except Exception as exc:
            LOG.debug("[field_feedback] 读取遥测文件失败 (%s): %s", self.file_path, exc)
        return events

    def summarize_window(
        self,
        start_ts: float,
        end_ts: float,
        *,
        end_exclusive: bool = False,
    ) -> dict[str, Any]:
        events = self.load_events(start_ts=start_ts, end_ts=end_ts, end_exclusive=end_exclusive)
        proactive_shown = 0
        proactive_clicked = 0
        proactive_ignored = 0
        chat_turns = 0
        awkward_turns = 0
        engine_error_count = 0
        complaints_count = 0

        for ev in events:
            etype = str(ev.get("type") or "")
            if etype == "proactive_outcome":
                outcome = str(ev.get("outcome") or "")
                if outcome == "shown":
                    proactive_shown += 1
                elif outcome in ("clicked", "replied"):
                    proactive_clicked += 1
                elif outcome == "ignored":
                    proactive_ignored += 1
            elif etype == "chat_rhythm":
                chat_turns += 1
                if bool(ev.get("is_awkward")):
                    awkward_turns += 1
            elif etype == "engine_error":
                engine_error_count += 1
            elif etype == "user_complaint":
                complaints_count += 1

        denom = proactive_shown if proactive_shown > 0 else (proactive_clicked + proactive_ignored)
        click_rate = round(min(1.0, proactive_clicked / denom), 4) if denom > 0 else 0.0
        awkward_rate = round(awkward_turns / chat_turns, 4) if chat_turns > 0 else 0.0

        return {
            "proactive_shown": proactive_shown,
            "proactive_clicked": proactive_clicked,
            "proactive_ignored": proactive_ignored,
            "click_rate": click_rate,
            "chat_turns": chat_turns,
            "awkward_turns": awkward_turns,
            "awkward_rate": awkward_rate,
            "engine_error_count": engine_error_count,
            "complaints_count": complaints_count,
            "top_cases": _build_top_cases(events, limit=3),
        }

    def compare_before_after(
        self,
        change_ts: float,
        *,
        label: str = "",
        window_days: int = 7,
        now: float | None = None,
    ) -> dict[str, Any]:
        win_days = max(1, int(window_days))
        win_sec = win_days * 86400.0
        cts = float(change_ts)
        now_ts = float(now) if now is not None else time.time()

        before = self.summarize_window(cts - win_sec, cts, end_exclusive=True)
        after_end = max(cts, min(now_ts, cts + win_sec))
        after = self.summarize_window(cts, after_end, end_exclusive=False)

        delta = {
            "click_rate": round(after["click_rate"] - before["click_rate"], 4),
            "awkward_rate": round(after["awkward_rate"] - before["awkward_rate"], 4),
            "engine_error_count": int(after["engine_error_count"]) - int(before["engine_error_count"]),
        }
        clean_label = redact_text(label, max_len=80) or "近期改动"
        summary_line = (
            f"{clean_label}（改前→改后 {win_days} 天）："
            f"点击率 {before['click_rate']:.0%}→{after['click_rate']:.0%}（{delta['click_rate']:+.0%}），"
            f"冷场率 {before['awkward_rate']:.0%}→{after['awkward_rate']:.0%}（{delta['awkward_rate']:+.0%}），"
            f"引擎报错 {before['engine_error_count']}→{after['engine_error_count']} 次"
            f"（{delta['engine_error_count']:+d}）"
        )
        return {
            "label": clean_label,
            "before": before,
            "after": after,
            "delta": delta,
            "summary_line": summary_line,
        }


def collect_field_feedback(app_dir: str, now_ts: float) -> dict[str, Any]:
    """安全读取最近 24h 的实战反馈遥测摘要。"""
    empty: dict[str, Any] = {
        "proactive_shown": 0,
        "proactive_clicked": 0,
        "proactive_ignored": 0,
        "click_rate": 0.0,
        "chat_turns": 0,
        "awkward_turns": 0,
        "awkward_rate": 0.0,
        "engine_error_count": 0,
        "complaints_count": 0,
        "top_cases": [],
    }
    try:
        return FieldFeedbackStore(app_dir).summarize_window(now_ts - 86400.0, now_ts)
    except Exception as exc:
        LOG.debug("[field_feedback] 读取 24h 遥测摘要失败: %s", exc)
        return empty


def merge_field_feedback(
    metrics: dict[str, Any],
    signals: Mapping[str, Any],
    field_summary: Mapping[str, Any],
) -> None:
    """将最近 24h 实战遥测融合进体检指标（不覆盖显式传入的 signals 指标）。"""
    top_cases = list(field_summary.get("top_cases") or ())
    err_cnt = int(field_summary.get("engine_error_count", 0) or 0)
    chat_turns = int(field_summary.get("chat_turns", 0) or 0)
    field_awk = float(field_summary.get("awkward_rate", 0.0) or 0.0)
    pro_ign = int(field_summary.get("proactive_ignored", 0) or 0)
    pro_shown = int(field_summary.get("proactive_shown", 0) or 0)
    pro_clk = int(field_summary.get("proactive_clicked", 0) or 0)

    if err_cnt > 0:
        metrics["failure_count"] = int(metrics.get("failure_count", 0)) + err_cnt
        mods = list(metrics.get("top_failed_modules") or ())
        for case in top_cases:
            if case.get("kind") == "engine_error":
                m = re.match(r"^\[([^\]]+)\]", str(case.get("summary") or ""))
                if m and m.group(1) not in mods:
                    mods.append(m.group(1))
        metrics["top_failed_modules"] = mods[:3]
        if signals.get("engine_failure_rate") is None:
            denom = max(metrics["failure_count"], chat_turns, 10)
            metrics["engine_failure_rate"] = round(min(1.0, metrics["failure_count"] / denom), 4)

    if signals.get("awkward_rate") is None:
        if chat_turns > 0:
            metrics["awkward_rate"] = round(max(float(metrics["awkward_rate"]), field_awk), 4)
        pro_denom = max(pro_shown, pro_clk + pro_ign)
        if pro_ign > 0 and pro_denom > 0 and float(metrics["proactive_ignore_rate"]) == 0.0:
            field_ign_rate = round(min(1.0, pro_ign / pro_denom), 4)
            metrics["proactive_ignore_rate"] = field_ign_rate
            metrics["awkward_rate"] = round(max(float(metrics["awkward_rate"]), field_ign_rate), 4)

    metrics["complaints_count"] = int(field_summary.get("complaints_count", 0) or 0)
    metrics["top_cases"] = top_cases
    metrics["field_feedback"] = dict(field_summary)


def find_case_context(category: str, top_cases: Sequence[Mapping[str, Any]]) -> str:
    kind_map = {
        "field_feedback": ("user_complaint",),
        "stability": ("engine_error",),
        "dialogue": ("awkward_turn", "proactive_ignored"),
    }
    wanted = kind_map.get(category, ())
    for case in top_cases:
        if str(case.get("kind") or "") in wanted:
            summary = redact_text(case.get("summary") or "", 80)
            ctx = redact_text(case.get("context") or "", 120)
            return f"{summary}（{ctx}）" if ctx else summary
    return ""


def build_complaint_suggestions(top_cases: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for case in top_cases:
        if str(case.get("kind") or "") != "user_complaint":
            continue
        summary = redact_text(case.get("summary") or "", 80)
        ctx = redact_text(case.get("context") or "", 140)
        if not summary:
            continue
        items.append(
            {
                "title": f"改进用户吐槽：{summary[:36]}",
                "reason": f"用户实战明确反馈：{summary}",
                "category": "field_feedback",
                "priority": "P1",
                "evidence": f"实战吐槽：{summary}",
                "case_context": f"{summary}（{ctx}）" if ctx else summary,
            }
        )
        if len(items) >= 2:
            break
    return items


def collect_before_after_comparisons(
    app_dir: str,
    wishlist: Any,
    signals: Mapping[str, Any],
    now_ts: float,
) -> list[dict[str, Any]]:
    """收集已完成改动（wishlist done/implemented 或 signals.completed_changes）的改前改后对比。"""
    changes: list[tuple[str, float, int]] = []
    seen_labels: set[str] = set()

    raw_changes = signals.get("completed_changes")
    if isinstance(raw_changes, Sequence) and not isinstance(raw_changes, (str, bytes)):
        for item in raw_changes:
            if not isinstance(item, Mapping):
                continue
            ts_val = item.get("change_ts") or item.get("done_at") or item.get("updated_at")
            if ts_val is None:
                continue
            try:
                cts = float(ts_val)
            except (TypeError, ValueError):
                continue
            label = redact_text(item.get("label") or item.get("title") or "近期改动", 60) or "近期改动"
            win_days = int(item.get("window_days") or 7)
            if label not in seen_labels:
                seen_labels.add(label)
                changes.append((label, cts, win_days))

    for wish in wishlist.list_items(status=None, limit=100):
        st = str(wish.get("status") or "").strip().lower()
        if st not in ("done", "implemented"):
            continue
        ts_val = wish.get("done_at") or wish.get("updated_at")
        if ts_val is None:
            continue
        try:
            cts = float(ts_val)
        except (TypeError, ValueError):
            continue
        label = redact_text(wish.get("title") or "已完成改进", 60) or "已完成改进"
        if label not in seen_labels:
            seen_labels.add(label)
            changes.append((label, cts, 7))

    if not changes:
        return []

    changes.sort(key=lambda it: -it[1])
    store = FieldFeedbackStore(app_dir)
    results: list[dict[str, Any]] = []
    for label, cts, win_days in changes[:3]:
        try:
            results.append(store.compare_before_after(cts, label=label, window_days=win_days, now=now_ts))
        except Exception as exc:
            LOG.debug("[field_feedback] 改前改后对比失败 (%s): %s", label, exc)
    return results


def attach_case_evidence_to_wishlist(
    wishlist: Any,
    wish_id: str,
    opt: Mapping[str, Any],
) -> None:
    """确保导出开发任务卡前，愿望条目的 evidence 带有脱敏的真实复现现场上下文。"""
    ctx = redact_text(opt.get("case_context") or "", 140)
    if not ctx or not wish_id:
        return
    entry = f"复现现场：{ctx}"
    for item in getattr(wishlist, "_items", ()):
        if item.get("id") != wish_id:
            continue
        ev_list = list(item.get("evidence") or [])
        if not any(ctx[:24] in str(ev) for ev in ev_list):
            ev_list.append(entry)
            item["evidence"] = ev_list[-3:]
            wishlist._save()
        break


__all__ = [
    "FieldFeedbackStore",
    "attach_case_evidence_to_wishlist",
    "build_complaint_suggestions",
    "collect_before_after_comparisons",
    "collect_field_feedback",
    "detect_explicit_complaint",
    "find_case_context",
    "merge_field_feedback",
    "redact_text",
]
