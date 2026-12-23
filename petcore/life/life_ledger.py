# -*- coding: utf-8 -*-
"""life_ledger.py — 真实室友生活账本（SQLite，纯 Python 零 Qt）。

管理 4 张轻量表（`<app_dir>/memory/life_ledger.sqlite3`）：
  1. `reading_progress`：对接古籍种子/本地书单，每次真实推进 500–800 字原文游标并落盘原文摘录与读后感；
  2. `music_state`：关联听歌/翻唱曲库状态；
  3. `web_browse_notes`：实时联网轻浏览记录（硬超时 + 2–4h 频控 + 断网优雅回落）；
  4. `journal_entries`：晨间梦境日记（`dream`）与时间胶囊小信（`capsule`），强制校验 ≥2 个真实锚点。
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from petcore.dialogue.rag_classics_seed import CLASSIC_SEED_DOCS
from petcore.dialogue.web_tools import CircuitBreaker, fetch_web_search
from petcore.timeouts import WEB_READER

DEFAULT_BOOK_ID = "classics_anthology"
DEFAULT_BOOK_TITLE = "中华古诗文选集"
DEFAULT_WEB_COOLDOWN_SEC = 10800.0  # 默认 3 小时（硬控区间 2–4h）
MIN_WEB_COOLDOWN_SEC = 7200.0       # 最短 2 小时
MAX_WEB_COOLDOWN_SEC = 14400.0      # 最长 4 小时

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS reading_progress (
    book_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    char_offset INTEGER NOT NULL DEFAULT 0,
    last_excerpt TEXT NOT NULL DEFAULT '',
    thought TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS music_state (
    track_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    mood_tag TEXT NOT NULL DEFAULT '',
    lyric_hook TEXT NOT NULL DEFAULT '',
    elapsed_sec REAL NOT NULL DEFAULT 0.0,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS web_browse_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    query TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    source_url TEXT NOT NULL DEFAULT '',
    fetched_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_web_browse_fetched
    ON web_browse_notes(fetched_at DESC);
CREATE TABLE IF NOT EXISTS journal_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    trigger_refs TEXT NOT NULL,
    read_flag INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_journal_unread
    ON journal_entries(read_flag, created_at DESC);
"""


@dataclass(frozen=True)
class ReadingProgress:
    book_id: str
    title: str
    char_offset: int
    last_excerpt: str
    thought: str
    updated_at: float


@dataclass(frozen=True)
class MusicState:
    track_id: str
    title: str
    mood_tag: str
    lyric_hook: str
    elapsed_sec: float
    updated_at: float


@dataclass(frozen=True)
class WebBrowseNote:
    id: int
    query: str
    title: str
    summary: str
    source_url: str
    fetched_at: float


@dataclass(frozen=True)
class JournalEntry:
    id: int
    kind: str
    title: str
    content: str
    trigger_refs: Tuple[str, ...]
    read_flag: bool
    created_at: float


def build_default_classics_text() -> str:
    """将内置古诗文种子拼装为连续可读典籍原文（供游标按 500–800 字真实消费）。"""
    parts: List[str] = []
    for title, author, dynasty, content, source in CLASSIC_SEED_DOCS:
        parts.append(f"《{title}》·{dynasty}·{author}（{source}）：{content}")
    return "\n".join(parts)


def _slice_natural_chunk(text: str, start: int, min_len: int, max_len: int) -> Tuple[str, int]:
    """从 `start` 处截取 `[min_len, max_len]` 字真实原文，优先在句末标点断句。"""
    total = len(text)
    if total == 0:
        return "", 0
    pos = start % total
    lo = max(1, int(min_len))
    hi = max(lo, int(max_len))
    if pos + lo >= total:
        excerpt = text[pos:].strip()
        if len(excerpt) < lo and total > lo:
            need = min(hi - len(excerpt), total)
            excerpt = (excerpt + "\n" + text[:need]).strip()
            return excerpt, need % total
        return excerpt, 0

    end_hi = min(total, pos + hi)
    window = text[pos:end_hi]
    cut = len(window)
    for idx in range(len(window) - 1, min(lo, len(window)) - 1, -1):
        if window[idx] in "。！？\n":
            cut = idx + 1
            break
    excerpt = window[:cut].strip()
    next_offset = (pos + cut) % total
    return excerpt, next_offset


def _default_reading_thought(title: str, excerpt: str) -> str:
    """基于刚消费的真实原文片段生成可溯源的短读后感（绝不编造书外内容）。"""
    clean = " ".join((excerpt or "").split())
    if not clean:
        return f"刚翻开《{title}》，准备慢慢读。"
    anchor = clean[:32].rstrip("，、；： ")
    return f"刚读到《{title}》里「{anchor}…」这段，后劲挺足。"


def _clamp_cooldown(sec: float) -> float:
    return max(MIN_WEB_COOLDOWN_SEC, min(MAX_WEB_COOLDOWN_SEC, float(sec)))


class LifeLedger:
    """真实室友 4 表 SQLite 账本（线程安全，纯 Python 零 Qt）。"""

    def __init__(
        self,
        app_dir_or_db: str,
        *,
        custom_books: Optional[Dict[str, Tuple[str, str]]] = None,
    ) -> None:
        if app_dir_or_db.endswith(".sqlite3"):
            self.db_path = os.path.abspath(app_dir_or_db)
            os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        else:
            mem_dir = os.path.join(os.path.abspath(app_dir_or_db), "memory")
            os.makedirs(mem_dir, exist_ok=True)
            self.db_path = os.path.join(mem_dir, "life_ledger.sqlite3")

        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(_SCHEMA_SQL)
            self._conn.commit()

        self._books: Dict[str, Tuple[str, str]] = {
            DEFAULT_BOOK_ID: (DEFAULT_BOOK_TITLE, build_default_classics_text()),
        }
        if custom_books:
            for bid, (btitle, btext) in custom_books.items():
                self.register_book(bid, btitle, btext)

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    def register_book(self, book_id: str, title: str, text: str) -> None:
        bid = str(book_id or "").strip()
        if not bid or not (text or "").strip():
            raise ValueError("book_id 与 text 不能为空")
        self._books[bid] = (str(title or bid).strip(), str(text))

    def get_book_text(self, book_id: str = DEFAULT_BOOK_ID) -> Tuple[str, str]:
        if book_id in self._books:
            return self._books[book_id]
        return self._books[DEFAULT_BOOK_ID]

    # ---------- 1. reading_progress ----------

    def get_reading_progress(self, book_id: str = DEFAULT_BOOK_ID) -> Optional[ReadingProgress]:
        with self._lock:
            row = self._conn.execute(
                "SELECT book_id, title, char_offset, last_excerpt, thought, updated_at "
                "FROM reading_progress WHERE book_id = ?",
                (book_id,),
            ).fetchone()
        if row is None:
            return None
        return ReadingProgress(
            book_id=row["book_id"],
            title=row["title"],
            char_offset=int(row["char_offset"]),
            last_excerpt=row["last_excerpt"],
            thought=row["thought"],
            updated_at=float(row["updated_at"]),
        )

    def get_latest_reading(self) -> Optional[ReadingProgress]:
        with self._lock:
            row = self._conn.execute(
                "SELECT book_id, title, char_offset, last_excerpt, thought, updated_at "
                "FROM reading_progress ORDER BY updated_at DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        return ReadingProgress(
            book_id=row["book_id"],
            title=row["title"],
            char_offset=int(row["char_offset"]),
            last_excerpt=row["last_excerpt"],
            thought=row["thought"],
            updated_at=float(row["updated_at"]),
        )

    def advance_reading(
        self,
        book_id: str = DEFAULT_BOOK_ID,
        *,
        chunk_min: int = 500,
        chunk_max: int = 800,
        thought_fn: Optional[Callable[[str, str], str]] = None,
        now: Optional[float] = None,
    ) -> ReadingProgress:
        """真实消费下一段 500–800 字原文并持久化游标、摘录与读后感。"""
        title, full_text = self.get_book_text(book_id)
        prev = self.get_reading_progress(book_id)
        start_offset = prev.char_offset if prev is not None else 0
        excerpt, next_offset = _slice_natural_chunk(full_text, start_offset, chunk_min, chunk_max)
        thought = thought_fn(title, excerpt) if thought_fn else _default_reading_thought(title, excerpt)
        ts = time.time() if now is None else float(now)
        with self._lock:
            self._conn.execute(
                "INSERT INTO reading_progress(book_id, title, char_offset, last_excerpt, thought, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(book_id) DO UPDATE SET "
                "title=excluded.title, char_offset=excluded.char_offset, "
                "last_excerpt=excluded.last_excerpt, thought=excluded.thought, updated_at=excluded.updated_at",
                (book_id, title, next_offset, excerpt, thought, ts),
            )
            self._conn.commit()
        return ReadingProgress(
            book_id=book_id,
            title=title,
            char_offset=next_offset,
            last_excerpt=excerpt,
            thought=thought,
            updated_at=ts,
        )

    def is_excerpt_grounded(self, book_id: str, snippet: str) -> bool:
        """校验给定句段是否真实存在于对应典籍原文中（追问溯源校验）。"""
        s = (snippet or "").strip()
        if not s:
            return False
        _, full_text = self.get_book_text(book_id)
        return s in full_text

    # ---------- 2. music_state ----------

    def update_music_state(
        self,
        track_id: str,
        title: str,
        *,
        mood_tag: str = "",
        lyric_hook: str = "",
        elapsed_sec: float = 0.0,
        now: Optional[float] = None,
    ) -> MusicState:
        ts = time.time() if now is None else float(now)
        tid = str(track_id or title or "track").strip()
        with self._lock:
            self._conn.execute(
                "INSERT INTO music_state(track_id, title, mood_tag, lyric_hook, elapsed_sec, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(track_id) DO UPDATE SET "
                "title=excluded.title, mood_tag=excluded.mood_tag, lyric_hook=excluded.lyric_hook, "
                "elapsed_sec=excluded.elapsed_sec, updated_at=excluded.updated_at",
                (tid, str(title), str(mood_tag), str(lyric_hook), float(elapsed_sec), ts),
            )
            self._conn.commit()
        return MusicState(
            track_id=tid,
            title=str(title),
            mood_tag=str(mood_tag),
            lyric_hook=str(lyric_hook),
            elapsed_sec=float(elapsed_sec),
            updated_at=ts,
        )

    def get_latest_music_state(self) -> Optional[MusicState]:
        with self._lock:
            row = self._conn.execute(
                "SELECT track_id, title, mood_tag, lyric_hook, elapsed_sec, updated_at "
                "FROM music_state ORDER BY updated_at DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        return MusicState(
            track_id=row["track_id"],
            title=row["title"],
            mood_tag=row["mood_tag"],
            lyric_hook=row["lyric_hook"],
            elapsed_sec=float(row["elapsed_sec"]),
            updated_at=float(row["updated_at"]),
        )

    # ---------- 3. web_browse_notes ----------

    def get_latest_web_note(self) -> Optional[WebBrowseNote]:
        with self._lock:
            row = self._conn.execute(
                "SELECT id, query, title, summary, source_url, fetched_at "
                "FROM web_browse_notes ORDER BY fetched_at DESC, id DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        return WebBrowseNote(
            id=int(row["id"]),
            query=row["query"],
            title=row["title"],
            summary=row["summary"],
            source_url=row["source_url"],
            fetched_at=float(row["fetched_at"]),
        )

    def can_browse_web(
        self,
        *,
        now: Optional[float] = None,
        cooldown_sec: float = DEFAULT_WEB_COOLDOWN_SEC,
    ) -> bool:
        latest = self.get_latest_web_note()
        if latest is None:
            return True
        ts = time.time() if now is None else float(now)
        return (ts - latest.fetched_at) >= _clamp_cooldown(cooldown_sec)

    def browse_web_once(
        self,
        query: str,
        *,
        now: Optional[float] = None,
        cooldown_sec: float = DEFAULT_WEB_COOLDOWN_SEC,
        search_fetcher: Optional[Callable[..., Dict[str, Any]]] = None,
        breaker: Optional[CircuitBreaker] = None,
    ) -> Dict[str, Any]:
        """执行 1 次受频控与硬超时保护的实时联网轻浏览；断网/冷却时返回回落标记。"""
        q = (query or "").strip()
        if not q:
            return {"status": "invalid_query", "note": None, "fallback": "local"}
        ts = time.time() if now is None else float(now)
        if not self.can_browse_web(now=ts, cooldown_sec=cooldown_sec):
            return {"status": "cooldown", "note": None, "fallback": "local"}

        try:
            if search_fetcher is not None:
                res = search_fetcher(q, max_results=3, timeout=WEB_READER, breaker=breaker)
            else:
                res = fetch_web_search(q, max_results=3, timeout=WEB_READER, breaker=breaker)
        except Exception:
            return {"status": "offline_fallback", "note": None, "fallback": "local"}

        if not isinstance(res, dict) or res.get("status") != "ok":
            return {"status": "offline_fallback", "note": None, "fallback": "local"}
        results = res.get("results") or []
        if not results:
            return {"status": "offline_fallback", "note": None, "fallback": "local"}

        top = results[0]
        title = str(top.get("title") or q).strip()[:80]
        summary = str(top.get("snippet") or res.get("summary") or "").strip()[:240]
        source_url = str(top.get("url") or "").strip()[:300]
        if not summary:
            summary = title

        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO web_browse_notes(query, title, summary, source_url, fetched_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (q, title, summary, source_url, ts),
            )
            self._conn.commit()
            row_id = int(cur.lastrowid or 0)
        note = WebBrowseNote(
            id=row_id,
            query=q,
            title=title,
            summary=summary,
            source_url=source_url,
            fetched_at=ts,
        )
        return {"status": "ok", "note": note, "fallback": ""}

    # ---------- 4. journal_entries ----------

    def create_journal_entry(
        self,
        kind: str,
        title: str,
        content: str,
        trigger_refs: Sequence[str],
        *,
        now: Optional[float] = None,
    ) -> JournalEntry:
        """写入晨间梦境日记（`dream`）或时间胶囊小信（`capsule`），强制要求 ≥2 个真实锚点。"""
        k = (kind or "").strip().lower()
        if k not in ("dream", "capsule"):
            raise ValueError(f"不支持的 journal kind: {kind!r}")
        refs = tuple(dict.fromkeys(str(r).strip() for r in (trigger_refs or ()) if str(r).strip()))
        if len(refs) < 2:
            raise ValueError("journal_entries 必须至少引用 2 个真实锚点（trigger_refs >= 2）")
        ts = time.time() if now is None else float(now)
        refs_json = json.dumps(list(refs), ensure_ascii=False)
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO journal_entries(kind, title, content, trigger_refs, read_flag, created_at) "
                "VALUES (?, ?, ?, ?, 0, ?)",
                (k, str(title).strip(), str(content).strip(), refs_json, ts),
            )
            self._conn.commit()
            entry_id = int(cur.lastrowid or 0)
        return JournalEntry(
            id=entry_id,
            kind=k,
            title=str(title).strip(),
            content=str(content).strip(),
            trigger_refs=refs,
            read_flag=False,
            created_at=ts,
        )

    def _row_to_journal(self, row: sqlite3.Row) -> JournalEntry:
        try:
            refs = tuple(json.loads(row["trigger_refs"] or "[]"))
        except Exception:
            refs = ()
        return JournalEntry(
            id=int(row["id"]),
            kind=row["kind"],
            title=row["title"],
            content=row["content"],
            trigger_refs=refs,
            read_flag=bool(row["read_flag"]),
            created_at=float(row["created_at"]),
        )

    def unread_count(self, kind: Optional[str] = None) -> int:
        with self._lock:
            if kind:
                row = self._conn.execute(
                    "SELECT COUNT(*) AS c FROM journal_entries WHERE read_flag = 0 AND kind = ?",
                    (kind,),
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT COUNT(*) AS c FROM journal_entries WHERE read_flag = 0"
                ).fetchone()
        return int(row["c"]) if row is not None else 0

    def list_unread_journals(
        self,
        *,
        kind: Optional[str] = None,
        limit: int = 5,
    ) -> List[JournalEntry]:
        lim = max(1, min(20, int(limit)))
        with self._lock:
            if kind:
                rows = self._conn.execute(
                    "SELECT id, kind, title, content, trigger_refs, read_flag, created_at "
                    "FROM journal_entries WHERE read_flag = 0 AND kind = ? "
                    "ORDER BY created_at DESC, id DESC LIMIT ?",
                    (kind, lim),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT id, kind, title, content, trigger_refs, read_flag, created_at "
                    "FROM journal_entries WHERE read_flag = 0 "
                    "ORDER BY created_at DESC, id DESC LIMIT ?",
                    (lim,),
                ).fetchall()
        return [self._row_to_journal(r) for r in rows]

    def mark_read(self, entry_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE journal_entries SET read_flag = 1 WHERE id = ? AND read_flag = 0",
                (int(entry_id),),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def get_journal_entry(self, entry_id: int) -> Optional[JournalEntry]:
        with self._lock:
            row = self._conn.execute(
                "SELECT id, kind, title, content, trigger_refs, read_flag, created_at "
                "FROM journal_entries WHERE id = ?",
                (int(entry_id),),
            ).fetchone()
        return self._row_to_journal(row) if row is not None else None
