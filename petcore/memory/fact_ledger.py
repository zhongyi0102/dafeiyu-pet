# -*- coding: utf-8 -*-
"""fact_ledger.py — 双时间线 SQLite 事实账本（零 Qt，独立新表，不删旧表）。

表结构：
  facts(id, entity, attr, value, valid_from, valid_until, confidence, source, updated_at)

特性：
  - `upsert_fact()` 按 `(entity, attr)` 在单事务内将旧冲突记录软删（`valid_until=now`）后写入新记录；
  - `query_active_facts()` 纯本地索引查询，只读 `valid_until IS NULL`，延迟 < 5ms；
  - 绝不删除或修改同库中任何存量旧表。
"""
from __future__ import annotations

import os
import sqlite3
import threading
import time
from typing import Any, Dict, List

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity TEXT NOT NULL,
    attr TEXT NOT NULL,
    value TEXT NOT NULL,
    valid_from REAL NOT NULL,
    valid_until REAL,
    confidence REAL NOT NULL DEFAULT 0.9,
    source TEXT NOT NULL DEFAULT 'dialogue',
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_facts_active_key
    ON facts (entity, attr, valid_until);
CREATE INDEX IF NOT EXISTS idx_facts_active_updated
    ON facts (valid_until, updated_at DESC);
"""


class FactLedger:
    """线程安全的双时间线 SQLite 事实账本。"""

    def __init__(self, db_path: str) -> None:
        self.db_path = os.path.abspath(db_path)
        parent = os.path.dirname(self.db_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(_SCHEMA_SQL)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    def upsert_fact(
        self,
        entity: str,
        attr: str,
        value: str,
        *,
        confidence: float = 0.9,
        source: str = "dialogue",
        now_ts: float | None = None,
    ) -> int:
        """原子事务写入事实：若 `(entity, attr)` 存在冲突旧值则软删旧记录后再插新值。"""
        ent = (entity or "").strip()
        att = (attr or "").strip()
        val = (value or "").strip()
        if not ent or not att or not val:
            return 0
        ts = float(time.time() if now_ts is None else now_ts)
        conf = max(0.0, min(1.0, float(confidence)))
        src = (source or "dialogue").strip()

        with self._lock:
            with self._conn:
                cur = self._conn.execute(
                    "SELECT id, value FROM facts "
                    "WHERE entity = ? AND attr = ? AND valid_until IS NULL",
                    (ent, att),
                )
                active_rows = cur.fetchall()
                if len(active_rows) == 1 and active_rows[0]["value"] == val:
                    row_id = int(active_rows[0]["id"])
                    self._conn.execute(
                        "UPDATE facts SET confidence = ?, source = ?, updated_at = ? WHERE id = ?",
                        (conf, src, ts, row_id),
                    )
                    return row_id
                if active_rows:
                    self._conn.execute(
                        "UPDATE facts SET valid_until = ?, updated_at = ? "
                        "WHERE entity = ? AND attr = ? AND valid_until IS NULL",
                        (ts, ts, ent, att),
                    )
                ins = self._conn.execute(
                    "INSERT INTO facts (entity, attr, value, valid_from, valid_until, confidence, source, updated_at) "
                    "VALUES (?, ?, ?, ?, NULL, ?, ?, ?)",
                    (ent, att, val, ts, conf, src, ts),
                )
                return int(ins.lastrowid or 0)

    def retract_fact(self, entity: str, attr: str, *, now_ts: float | None = None) -> int:
        """软删除指定 `(entity, attr)` 的当前有效事实，返回受影响行数。"""
        ent = (entity or "").strip()
        att = (attr or "").strip()
        if not ent or not att:
            return 0
        ts = float(time.time() if now_ts is None else now_ts)
        with self._lock:
            with self._conn:
                cur = self._conn.execute(
                    "UPDATE facts SET valid_until = ?, updated_at = ? "
                    "WHERE entity = ? AND attr = ? AND valid_until IS NULL",
                    (ts, ts, ent, att),
                )
                return int(cur.rowcount or 0)

    def query_active_facts(
        self,
        *,
        entity: str = "",
        attr: str = "",
        query: str = "",
        limit: int = 30,
    ) -> List[Dict[str, Any]]:
        """纯本地读取当前有效事实（仅 `valid_until IS NULL`）。"""
        clauses = ["valid_until IS NULL"]
        params: List[Any] = []
        if entity and entity.strip():
            clauses.append("entity = ?")
            params.append(entity.strip())
        if attr and attr.strip():
            clauses.append("attr = ?")
            params.append(attr.strip())
        if query and query.strip():
            like = f"%{query.strip()}%"
            clauses.append("(entity LIKE ? OR attr LIKE ? OR value LIKE ?)")
            params.extend([like, like, like])
        lim = max(1, min(200, int(limit)))
        sql = (
            "SELECT id, entity, attr, value, valid_from, valid_until, confidence, source, updated_at "
            f"FROM facts WHERE {' AND '.join(clauses)} "
            "ORDER BY updated_at DESC, id DESC LIMIT ?"
        )
        params.append(lim)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def query_history(self, entity: str, attr: str) -> List[Dict[str, Any]]:
        """查询某 `(entity, attr)` 的完整双时间线演进记录（含已软删旧值）。"""
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, entity, attr, value, valid_from, valid_until, confidence, source, updated_at "
                "FROM facts WHERE entity = ? AND attr = ? ORDER BY valid_from ASC, id ASC",
                ((entity or "").strip(), (attr or "").strip()),
            ).fetchall()
        return [dict(r) for r in rows]
