# -*- coding: utf-8 -*-
"""rag_classics_fts.py — 纯标准库 SQLite FTS5 古文典籍与本地知识库检索引擎（零 Qt）。

核心能力：
  1. 内置 45+ 篇高频古诗词、文言文与名句种子库（首次建库自动灌入）；
  2. 支持扫描用户自定义目录（.md / .txt）按 mtime 增量分块同步至 FTS5 索引；
  3. `verify_classic_quote()`：规范化精确子串 + FTS5 模糊召回，防止古文张冠李戴；
  4. `search_knowledge_base()`：本地知识库与典籍库毫秒级混合检索（BM25 + 精确加权）。
"""
from __future__ import annotations

import os
import re
import sqlite3
import tempfile
import time
from typing import Any, Dict, List, Tuple

from petcore.dialogue.rag_classics_seed import CLASSIC_SEED_DOCS

_SEED_VERSION = "2026-12-v2"

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS kb_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS kb_docs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL DEFAULT 'classic',
    title TEXT NOT NULL,
    author TEXT NOT NULL DEFAULT '',
    dynasty TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    norm_content TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT '',
    file_path TEXT NOT NULL DEFAULT '',
    mtime REAL NOT NULL DEFAULT 0.0,
    chunk_idx INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_kb_docs_kind ON kb_docs(kind);
CREATE INDEX IF NOT EXISTS idx_kb_docs_file ON kb_docs(file_path);
CREATE VIRTUAL TABLE IF NOT EXISTS kb_fts USING fts5(
    doc_id UNINDEXED,
    kind UNINDEXED,
    title,
    author,
    content,
    tokens,
    tokenize = 'unicode61'
);
"""

_PUNCT_RE = re.compile(r"[\s，。！？、；：“”‘’\"'《》〈〉（）()【】\[\]—…·\-:：,.\?!]+")
_SHELL_PREFIX_RE = re.compile(
    r"^(?:请问|帮我查一下|查一下|核实一下|验证一下|这句诗|这句|名句|古诗|古文|"
    r"原文是啥|原文是什么|是谁写的|出自哪里|出自哪首诗|出自哪篇)[:：，,\s]*"
)
_SHELL_SUFFIX_RE = re.compile(
    r"(?:下一句是什么|上一句是什么|下一句|上一句|是谁写的|是谁说的|出自哪里|出自哪首诗|出自哪篇|原文是什么|原文是啥|对不对|是真的吗|吗|呢|呀|吧|\?|？|，|,|」|「)+$"
)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_WORD_RE = re.compile(r"[A-Za-z0-9_]{2,}")


def _resolve_db_path(db_path: str = "") -> str:
    if db_path and db_path.strip():
        return os.path.abspath(db_path.strip())
    app_dir = (os.environ.get("DFY_APP_DIR") or "").strip()
    if app_dir:
        return os.path.abspath(os.path.join(app_dir, "memory", "classics_kb.sqlite3"))
    return os.path.abspath(os.path.join(tempfile.gettempdir(), "dfy_classics_kb.sqlite3"))


def normalize_quote_text(text: str) -> str:
    """去除常见提问壳与标点空白，保留核心古文/检索文本。"""
    s = (text or "").strip()
    s = _SHELL_PREFIX_RE.sub("", s)
    s = _SHELL_SUFFIX_RE.sub("", s)
    return _PUNCT_RE.sub("", s).lower()


def _tokenize_for_fts(text: str) -> str:
    """生成中英文混合 FTS5 词元（CJK 1-gram + 2-gram + 英文词）。"""
    raw = (text or "").strip()
    if not raw:
        return ""
    tokens: List[str] = []
    cjk_chars = _CJK_RE.findall(raw)
    if cjk_chars:
        tokens.extend(cjk_chars)
        for i in range(len(cjk_chars) - 1):
            tokens.append(cjk_chars[i] + cjk_chars[i + 1])
    for w in _WORD_RE.findall(raw.lower()):
        tokens.append(w)
    # 保序去重，控制索引体积
    seen = set()
    out: List[str] = []
    for tok in tokens:
        if tok not in seen:
            seen.add(tok)
            out.append(tok)
    return " ".join(out)


def _build_fts_query(query: str) -> str:
    """将用户查询转为安全的 FTS5 OR 匹配表达式。"""
    norm = normalize_quote_text(query)
    cjk = _CJK_RE.findall(norm)
    terms: List[str] = []
    for i in range(len(cjk) - 1):
        terms.append(cjk[i] + cjk[i + 1])
    if not terms and cjk:
        terms.extend(cjk)
    for w in _WORD_RE.findall((query or "").lower()):
        terms.append(w)
    seen = set()
    uniq: List[str] = []
    for t in terms:
        if t and t not in seen:
            seen.add(t)
            uniq.append(f'"{t}"')
        if len(uniq) >= 18:
            break
    return " OR ".join(uniq)


def _open_kb_conn(db_path: str = "") -> sqlite3.Connection:
    path = _resolve_db_path(db_path)
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA_SQL)
    _ensure_seed_loaded(conn)
    return conn


def _ensure_seed_loaded(conn: sqlite3.Connection) -> None:
    row = conn.execute("SELECT value FROM kb_meta WHERE key = 'seed_version'").fetchone()
    if row is not None and row["value"] == _SEED_VERSION:
        return
    with conn:
        old_ids = [
            int(r["id"])
            for r in conn.execute("SELECT id FROM kb_docs WHERE kind = 'classic'").fetchall()
        ]
        if old_ids:
            conn.execute("DELETE FROM kb_docs WHERE kind = 'classic'")
            conn.execute("DELETE FROM kb_fts WHERE kind = 'classic'")
        for title, author, dynasty, content, source in CLASSIC_SEED_DOCS:
            norm = _PUNCT_RE.sub("", content).lower()
            toks = _tokenize_for_fts(f"{title} {author} {dynasty} {content}")
            cur = conn.execute(
                "INSERT INTO kb_docs (kind, title, author, dynasty, content, norm_content, source) "
                "VALUES ('classic', ?, ?, ?, ?, ?, ?)",
                (title, author, dynasty, content, norm, source),
            )
            doc_id = int(cur.lastrowid or 0)
            conn.execute(
                "INSERT INTO kb_fts (doc_id, kind, title, author, content, tokens) "
                "VALUES (?, 'classic', ?, ?, ?, ?)",
                (doc_id, title, author, content, toks),
            )
        conn.execute(
            "INSERT OR REPLACE INTO kb_meta (key, value) VALUES ('seed_version', ?)",
            (_SEED_VERSION,),
        )


def _split_chunks(text: str, chunk_size: int = 500, overlap: int = 60) -> List[str]:
    clean = (text or "").replace("\r\n", "\n").strip()
    if not clean:
        return []
    size = max(100, int(chunk_size))
    ov = max(0, min(size // 2, int(overlap)))
    if len(clean) <= size:
        return [clean]
    chunks: List[str] = []
    start = 0
    while start < len(clean):
        end = min(len(clean), start + size)
        piece = clean[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(clean):
            break
        start = max(start + 1, end - ov)
    return chunks


def _delete_user_kb_file(conn: sqlite3.Connection, file_path: str) -> bool:
    ids = [
        int(r["id"])
        for r in conn.execute(
            "SELECT id FROM kb_docs WHERE kind = 'user_kb' AND file_path = ?",
            (file_path,),
        ).fetchall()
    ]
    if not ids:
        return False
    conn.execute("DELETE FROM kb_docs WHERE kind = 'user_kb' AND file_path = ?", (file_path,))
    conn.executemany("DELETE FROM kb_fts WHERE doc_id = ?", [(i,) for i in ids])
    return True


def _index_user_kb_file(
    conn: sqlite3.Connection,
    root: str,
    fpath: str,
    mtime: float,
    chunk_size: int,
    overlap: int,
) -> int:
    try:
        with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
            raw = f.read()
    except OSError:
        return 0
    _delete_user_kb_file(conn, fpath)
    title = os.path.splitext(os.path.basename(fpath))[0]
    rel_src = os.path.relpath(fpath, root)
    added = 0
    for idx, chunk in enumerate(_split_chunks(raw, chunk_size, overlap)):
        norm = _PUNCT_RE.sub("", chunk).lower()
        toks = _tokenize_for_fts(f"{title} {chunk}")
        cur = conn.execute(
            "INSERT INTO kb_docs "
            "(kind, title, author, dynasty, content, norm_content, source, file_path, mtime, chunk_idx) "
            "VALUES ('user_kb', ?, '', '', ?, ?, ?, ?, ?, ?)",
            (title, chunk, norm, rel_src, fpath, mtime, idx),
        )
        conn.execute(
            "INSERT INTO kb_fts (doc_id, kind, title, author, content, tokens) "
            "VALUES (?, 'user_kb', ?, '', ?, ?)",
            (int(cur.lastrowid or 0), title, chunk, toks),
        )
        added += 1
    return added


def sync_knowledge_dir(
    kb_dir: str,
    db_path: str = "",
    *,
    chunk_size: int = 500,
    overlap: int = 60,
) -> Dict[str, Any]:
    """扫描用户本地 `.md` / `.txt` 知识库目录并按 mtime 增量同步入 FTS5。"""
    root = os.path.abspath(kb_dir) if kb_dir else ""
    if not root or not os.path.isdir(root):
        return {"status": "invalid_dir", "scanned": 0, "updated": 0, "removed": 0, "chunks": 0}

    disk_files: Dict[str, float] = {}
    for cur_dir, _, filenames in os.walk(root):
        for fn in filenames:
            if not fn.lower().endswith((".md", ".txt")):
                continue
            full = os.path.abspath(os.path.join(cur_dir, fn))
            try:
                disk_files[full] = float(os.path.getmtime(full))
            except OSError:
                continue

    conn = _open_kb_conn(db_path)
    updated, removed, chunks_added = 0, 0, 0
    try:
        rows = conn.execute("SELECT DISTINCT file_path, mtime FROM kb_docs WHERE kind = 'user_kb'").fetchall()
        existing = {str(r["file_path"]): float(r["mtime"]) for r in rows}
        with conn:
            for old_path in list(existing.keys()):
                if old_path not in disk_files and old_path.startswith(root):
                    if _delete_user_kb_file(conn, old_path):
                        removed += 1
            for fpath, mtime in sorted(disk_files.items()):
                if fpath in existing and abs(existing[fpath] - mtime) < 1e-3:
                    continue
                chunks_added += _index_user_kb_file(conn, root, fpath, mtime, chunk_size, overlap)
                updated += 1
    finally:
        conn.close()

    return {
        "status": "ok",
        "scanned": len(disk_files),
        "updated": updated,
        "removed": removed,
        "chunks": chunks_added,
    }


def _extract_excerpt(content: str, query_norm: str, max_len: int = 120) -> str:
    text = (content or "").strip()
    if len(text) <= max_len:
        return text
    if query_norm:
        probe = query_norm[: min(6, len(query_norm))]
        idx = text.lower().find(probe)
        if idx >= 0:
            start = max(0, idx - 24)
            end = min(len(text), start + max_len)
            prefix = "…" if start > 0 else ""
            suffix = "…" if end < len(text) else ""
            return prefix + text[start:end] + suffix
    return text[: max_len - 1] + "…"


def _overlap_ratio(query_norm: str, doc_norm: str) -> float:
    if not query_norm or not doc_norm:
        return 0.0
    if query_norm in doc_norm:
        return 1.0
    q_bi = {query_norm[i : i + 2] for i in range(len(query_norm) - 1)} if len(query_norm) >= 2 else set(query_norm)
    d_bi = {doc_norm[i : i + 2] for i in range(len(doc_norm) - 1)} if len(doc_norm) >= 2 else set(doc_norm)
    if not q_bi:
        return 0.0
    return len(q_bi & d_bi) / float(len(q_bi))


def verify_classic_quote(query: str, db_path: str = "") -> Dict[str, Any]:
    """核验古诗词/文言文名句出处，防止古文张冠李戴或编造诗句。"""
    q_raw = (query or "").strip()
    q_norm = normalize_quote_text(q_raw)
    if len(q_norm) < 2:
        return {
            "verified": False,
            "exact_match": False,
            "matches": [],
            "hint": "查询语句过短，请提供至少 2 个字的诗句或篇名。",
        }

    conn = _open_kb_conn(db_path)
    try:
        # 1) 精确子串匹配（仅限典籍库）
        exact_rows = conn.execute(
            "SELECT title, author, dynasty, content, norm_content, source "
            "FROM kb_docs WHERE kind = 'classic' AND (norm_content LIKE ? OR title LIKE ?)",
            (f"%{q_norm}%", f"%{q_raw}%"),
        ).fetchall()
        if exact_rows:
            matches = [
                {
                    "title": str(r["title"]),
                    "author": str(r["author"]),
                    "dynasty": str(r["dynasty"]),
                    "excerpt": _extract_excerpt(str(r["content"]), q_norm),
                    "source": str(r["source"]),
                }
                for r in exact_rows[:3]
            ]
            top = matches[0]
            return {
                "verified": True,
                "exact_match": True,
                "matches": matches,
                "hint": f"已核验出处：[{top['dynasty']}] {top['author']}《{top['title']}》（{top['source']}）。",
            }

        # 2) FTS5 模糊召回（用于识别一字之差或近似原句，严格拒认伪造诗句）
        fts_q = _build_fts_query(q_raw)
        scored: List[Tuple[float, sqlite3.Row]] = []
        if fts_q:
            rows = conn.execute(
                "SELECT d.title, d.author, d.dynasty, d.content, d.norm_content, d.source, "
                "bm25(kb_fts) AS rank "
                "FROM kb_fts JOIN kb_docs d ON d.id = kb_fts.doc_id "
                "WHERE kb_fts MATCH ? AND d.kind = 'classic' "
                "ORDER BY rank LIMIT 6",
                (fts_q,),
            ).fetchall()
            for r in rows:
                ratio = _overlap_ratio(q_norm, str(r["norm_content"]))
                if ratio >= 0.45:
                    scored.append((ratio, r))
            scored.sort(key=lambda x: x[0], reverse=True)

        if scored and scored[0][0] >= 0.60:
            matches = [
                {
                    "title": str(r["title"]),
                    "author": str(r["author"]),
                    "dynasty": str(r["dynasty"]),
                    "excerpt": _extract_excerpt(str(r["content"]), q_norm),
                    "source": str(r["source"]),
                }
                for _, r in scored[:2]
            ]
            top = matches[0]
            return {
                "verified": False,
                "exact_match": False,
                "matches": matches,
                "hint": (
                    f"原文未完全精确命中，疑似近似名句：[{top['dynasty']}] {top['author']}《{top['title']}》，"
                    "请以原文为准，勿张冠李戴。"
                ),
            }

        return {
            "verified": False,
            "exact_match": False,
            "matches": [],
            "hint": "未在本地古文典籍库中核验到该句，可能为伪造/错记或未收录篇目，请勿编造出处。",
        }
    finally:
        conn.close()


def search_knowledge_base(
    query: str,
    db_path: str = "",
    top_k: int = 4,
) -> Dict[str, Any]:
    """本地知识库 + 典籍库毫秒级混合检索（FTS5 BM25 + 精确子串加权）。"""
    t0 = time.monotonic()
    q_raw = (query or "").strip()
    q_norm = normalize_quote_text(q_raw)
    limit = max(1, min(10, int(top_k)))
    if not q_norm:
        return {
            "status": "invalid_input",
            "query": q_raw,
            "top_score": 0.0,
            "matches": [],
            "summary": "",
            "elapsed_ms": 0.0,
        }

    conn = _open_kb_conn(db_path)
    try:
        candidates: Dict[int, Tuple[float, bool, sqlite3.Row]] = {}
        # 1) 精确子串命中直接高权重
        exact_rows = conn.execute(
            "SELECT id, kind, title, author, dynasty, content, norm_content, source "
            "FROM kb_docs WHERE norm_content LIKE ? OR title LIKE ? LIMIT ?",
            (f"%{q_norm}%", f"%{q_raw}%", limit * 2),
        ).fetchall()
        for r in exact_rows:
            doc_id = int(r["id"])
            title_hit = q_raw.lower() in str(r["title"]).lower()
            base = 0.96 if str(r["kind"]) == "user_kb" else 0.94
            score = min(1.0, base + (0.03 if title_hit else 0.0))
            candidates[doc_id] = (score, True, r)

        # 2) FTS5 BM25 检索
        fts_q = _build_fts_query(q_raw)
        if fts_q:
            fts_rows = conn.execute(
                "SELECT d.id, d.kind, d.title, d.author, d.dynasty, d.content, d.norm_content, d.source, "
                "bm25(kb_fts) AS rank "
                "FROM kb_fts JOIN kb_docs d ON d.id = kb_fts.doc_id "
                "WHERE kb_fts MATCH ? ORDER BY rank LIMIT ?",
                (fts_q, limit * 3),
            ).fetchall()
            for r in fts_rows:
                doc_id = int(r["id"])
                ratio = _overlap_ratio(q_norm, str(r["norm_content"]) + str(r["title"]).lower())
                # BM25 在 SQLite 中越小越相关（通常为负值）
                bm25_boost = min(0.25, max(0.0, (-float(r["rank"])) / 40.0))
                score = min(0.92, round(ratio * 0.75 + bm25_boost, 4))
                if doc_id not in candidates or score > candidates[doc_id][0]:
                    candidates[doc_id] = (score, False, r)

        ranked = sorted(candidates.values(), key=lambda x: x[0], reverse=True)[:limit]
        matches: List[Dict[str, Any]] = []
        lines: List[str] = []
        for idx, (sc, is_exact, r) in enumerate(ranked, 1):
            if sc < 0.18 and not is_exact:
                continue
            excerpt = _extract_excerpt(str(r["content"]), q_norm, max_len=140)
            item = {
                "kind": str(r["kind"]),
                "title": str(r["title"]),
                "author": str(r["author"]),
                "dynasty": str(r["dynasty"]),
                "source": str(r["source"]),
                "excerpt": excerpt,
                "score": round(float(sc), 3),
                "exact_match": bool(is_exact),
            }
            matches.append(item)
            src_tag = f"{item['author']}《{item['title']}》" if item["author"] else item["title"]
            lines.append(f"{idx}. [{src_tag}] {excerpt}")

        top_score = matches[0]["score"] if matches else 0.0
        elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
        return {
            "status": "ok",
            "source": "local_fts5",
            "query": q_raw,
            "top_score": top_score,
            "matches": matches,
            "summary": "\n".join(lines),
            "elapsed_ms": elapsed_ms,
        }
    finally:
        conn.close()
