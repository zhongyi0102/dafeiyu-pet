# -*- coding: utf-8 -*-
"""partner_memory_panel.py — 「伙伴记忆与梦境日记」轻量管理面板组件。

设计规范：
  - 顶层零 Qt 依赖：纯逻辑管理接口（快照、锁定/解锁事实、遗忘事实）可在无头单测中直接调用；
  - UI 构建函数 `build_partner_memory_panel(page, ilay)` 复用 `PartnerSettingsPage._settings_runtime`
    与 `_pt_group`，在伙伴设置页提供第 ⑥ 分区：
      1) 当前关系阶梯与成长进度
      2) 最近大肥鱼梦境日记预览
      3) 双时间线有效事实查看 / 锁定保护 / 一键遗忘
"""
from __future__ import annotations

import json
import os
import uuid
from typing import Any, Dict, List, Set

from petcore import ui_style
from petcore.memory.dream_engine import DreamConsolidationEngine
from petcore.memory.fact_ledger import FactLedger
from petcore.memory.relationship_stage import RelationshipStageEngine

PANEL_TITLE = "⑥ 伙伴记忆与梦境日记（关系阶梯 · 事实锁定/遗忘）"
PANEL_DESC = "查看当前关系成长阶段、最近梦境日记，并可锁定重要记忆或遗忘过时事实。"


def _locks_path(app_dir: str) -> str:
    return os.path.join(os.path.abspath(app_dir), "memory", "fact_locks.json")


def _fact_key(entity: str, attr: str) -> str:
    return f"{str(entity or '').strip()}::{str(attr or '').strip()}"


def load_locked_facts(app_dir: str) -> Set[str]:
    path = _locks_path(app_dir)
    if not os.path.isfile(path):
        return set()
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        items = data.get("locked", []) if isinstance(data, dict) else []
        return {str(x).strip() for x in items if str(x).strip()}
    except Exception:
        return set()


def _save_locked_facts(app_dir: str, locked: Set[str]) -> None:
    path = _locks_path(app_dir)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{uuid.uuid4().hex[:8]}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"version": 1, "locked": sorted(locked)}, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def toggle_fact_lock(app_dir: str, entity: str, attr: str) -> bool:
    """切换单条双时间线事实的锁定状态，返回切换后的锁定状态（True=已锁定）。"""
    key = _fact_key(entity, attr)
    if key == "::":
        return False
    locked = load_locked_facts(app_dir)
    if key in locked:
        locked.remove(key)
        is_locked = False
    else:
        locked.add(key)
        is_locked = True
    _save_locked_facts(app_dir, locked)
    return is_locked


def forget_fact(app_dir: str, entity: str, attr: str) -> Dict[str, Any]:
    """遗忘（软删）单条双时间线事实；若已锁定则保护拒绝。"""
    key = _fact_key(entity, attr)
    if key in load_locked_facts(app_dir):
        return {"ok": False, "reason": "locked", "retracted": 0}
    db_path = os.path.join(os.path.abspath(app_dir), "memory", "facts_ledger.sqlite3")
    if not os.path.isfile(db_path):
        return {"ok": False, "reason": "not_found", "retracted": 0}
    ledger = FactLedger(db_path)
    try:
        cnt = ledger.retract_fact(entity, attr)
        return {"ok": cnt > 0, "reason": "ok" if cnt > 0 else "not_found", "retracted": cnt}
    finally:
        ledger.close()


def load_partner_memory_snapshot(
    app_dir: str,
    *,
    diary_limit: int = 5,
    fact_limit: int = 20,
) -> Dict[str, Any]:
    """聚合伙伴关系阶梯、最近梦境日记与双时间线有效事实快照（纯逻辑，零 Qt）。"""
    base = os.path.abspath(app_dir) if app_dir else os.path.abspath(".")
    stage = RelationshipStageEngine(base).get_state()
    diaries = DreamConsolidationEngine(base).load_diaries(limit=diary_limit)
    locked = load_locked_facts(base)

    facts: List[Dict[str, Any]] = []
    db_path = os.path.join(base, "memory", "facts_ledger.sqlite3")
    if os.path.isfile(db_path):
        ledger = FactLedger(db_path)
        try:
            for row in ledger.query_active_facts(limit=fact_limit):
                item = dict(row)
                item["locked"] = _fact_key(item.get("entity", ""), item.get("attr", "")) in locked
                facts.append(item)
        finally:
            ledger.close()

    return {
        "stage": stage,
        "diaries": list(reversed(diaries)),
        "facts": facts,
    }


def _format_stage_line(stage: Dict[str, Any]) -> str:
    title = stage.get("stage_title") or "初识"
    score = stage.get("score", 0.0)
    nxt = stage.get("next_stage_title") or ""
    gap = stage.get("next_stage_gap", 0.0)
    tail = f" · 距「{nxt}」还差 {gap} 分" if nxt else " · 已达最高阶段"
    return (
        f"当前阶段：{title}（{score} 分）{tail} · "
        f"相伴 {stage.get('active_days', 0)} 天 · 称呼：{stage.get('preferred_address', '')}"
    )


def _format_diaries_text(diaries: List[Dict[str, Any]]) -> str:
    if not diaries:
        return "（还没有大肥鱼的梦境日记，睡前整合后会自动生成）"
    lines: List[str] = []
    for it in diaries[:5]:
        date = str(it.get("date") or "")
        content = str(it.get("content") or "").strip()
        lines.append(f"[{date}] {content}")
    return "\n\n".join(lines)


def build_partner_memory_panel(page: Any, ilay: Any) -> None:
    """在 PartnerSettingsPage 上挂载「⑥ 伙伴记忆与梦境日记」分区。"""
    R = page._settings_runtime
    app_dir = getattr(getattr(page, "app", None), "app_dir", "") or os.getcwd()
    sec = page._pt_group(ilay, PANEL_TITLE, PANEL_DESC)

    stage_lbl = R["QLabel"]("")
    stage_lbl.setWordWrap(True)
    stage_lbl.setStyleSheet(ui_style.HINT)
    sec.body_add(stage_lbl)

    _qpte = R.get("QPlainTextEdit")
    if _qpte is None:
        from PySide6.QtWidgets import QPlainTextEdit as _qpte
    diary_box = _qpte()
    diary_box.setReadOnly(True)
    diary_box.setFixedHeight(96)
    sec.body_add(diary_box)

    fact_combo = R["QComboBox"]()
    sec.body_add(fact_combo)

    row_wrap = R["QWidget"]()
    row = R["QHBoxLayout"](row_wrap)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(8)
    status_lbl = R["QLabel"]("")
    status_lbl.setStyleSheet(ui_style.HINT)
    row.addWidget(status_lbl, 1)

    lock_btn = R["QPushButton"]("锁定/解锁")
    forget_btn = R["QPushButton"]("遗忘该条")
    forget_btn.setProperty("btnRole", "danger")
    refresh_btn = R["QPushButton"]("刷新")
    for btn in (lock_btn, forget_btn, refresh_btn):
        btn.setFixedWidth(84)
        row.addWidget(btn, 0)
    sec.body_add(row_wrap)

    state: Dict[str, Any] = {"facts": []}

    def _refresh() -> None:
        snap = load_partner_memory_snapshot(app_dir)
        stage_lbl.setText(_format_stage_line(snap["stage"]))
        diary_box.setPlainText(_format_diaries_text(snap["diaries"]))
        fact_combo.clear()
        state["facts"] = snap["facts"]
        if not snap["facts"]:
            fact_combo.addItem("（暂无双时间线有效事实）")
        else:
            for f in snap["facts"]:
                mark = "[锁] " if f.get("locked") else ""
                fact_combo.addItem(f"{mark}{f['entity']} · {f['attr']} = {f['value']}")
        status_lbl.setText(f"共 {len(snap['facts'])} 条有效事实")

    def _selected_fact() -> Dict[str, Any] | None:
        idx = fact_combo.currentIndex()
        facts = state["facts"]
        if 0 <= idx < len(facts):
            return facts[idx]
        return None

    def _on_lock() -> None:
        f = _selected_fact()
        if not f:
            return
        locked = toggle_fact_lock(app_dir, f["entity"], f["attr"])
        status_lbl.setText("已锁定保护" if locked else "已解除锁定")
        _refresh()

    def _on_forget() -> None:
        f = _selected_fact()
        if not f:
            return
        res = forget_fact(app_dir, f["entity"], f["attr"])
        status_lbl.setText("该事实已锁定，请先解锁" if res.get("reason") == "locked" else "已遗忘")
        _refresh()

    lock_btn.clicked.connect(_on_lock)
    forget_btn.clicked.connect(_on_forget)
    refresh_btn.clicked.connect(_refresh)
    _refresh()
