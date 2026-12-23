# -*- coding: utf-8 -*-
"""sticker_vault.py — 用户表情收藏库与「偷图」语义索引（纯逻辑，零 Qt，SQLite）。

存储布局：
- `<APP_DIR>/stickers/vault.sqlite3`
- `<APP_DIR>/stickers/custom/<id><ext>`
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import threading
import time
import uuid
from typing import Any, Callable, Sequence

SUPPORTED_STICKER_EXTS = frozenset({".png", ".gif", ".webp", ".apng", ".jpg", ".jpeg"})
VALID_EMO_GROUPS = frozenset({
    "happy", "excited", "shy", "playful", "angry",
    "sleepy", "cozy", "affection", "greeting", "thinking",
    "surprised", "sad", "neutral",
})

_DDL = """
CREATE TABLE IF NOT EXISTS custom_stickers (
    id TEXT PRIMARY KEY,
    file_path TEXT NOT NULL,
    sha256 TEXT UNIQUE,
    caption TEXT NOT NULL DEFAULT '',
    emo_group TEXT NOT NULL DEFAULT 'neutral',
    tags TEXT NOT NULL DEFAULT '[]',
    description TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'import',
    use_count INTEGER NOT NULL DEFAULT 0,
    last_used_at REAL NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS recent_stickers (
    sticker_id TEXT PRIMARY KEY,
    used_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_custom_emo ON custom_stickers(emo_group);
CREATE INDEX IF NOT EXISTS idx_recent_used ON recent_stickers(used_at DESC);
"""


def _stickers_root(app_dir: str) -> str:
    if not app_dir:
        from petcore.consts import APP_DIR
        app_dir = APP_DIR
    return os.path.join(app_dir, "stickers")


def vault_db_path(app_dir: str) -> str:
    return os.path.join(_stickers_root(app_dir), "vault.sqlite3")


def custom_stickers_dir(app_dir: str) -> str:
    return os.path.join(_stickers_root(app_dir), "custom")


def _connect(app_dir: str) -> sqlite3.Connection:
    root = _stickers_root(app_dir)
    os.makedirs(root, exist_ok=True)
    os.makedirs(custom_stickers_dir(app_dir), exist_ok=True)
    conn = sqlite3.connect(vault_db_path(app_dir), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.executescript(_DDL)
    return conn


def init_vault(app_dir: str) -> str:
    """初始化表情库目录与 SQLite 表，返回数据库路径。"""
    conn = _connect(app_dir)
    conn.close()
    return vault_db_path(app_dir)


def _file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _normalize_tags(tags: Sequence[str] | str | None) -> list[str]:
    if not tags:
        return []
    if isinstance(tags, str):
        raw = tags.strip()
        if raw.startswith("["):
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    tags = [str(x) for x in parsed]
                else:
                    tags = [raw]
            except Exception:
                tags = re.split(r"[,，、\s]+", raw)
        else:
            tags = re.split(r"[,，、\s]+", raw)
    out: list[str] = []
    for item in tags:
        s = str(item or "").strip()
        if s and s not in out:
            out.append(s[:24])
        if len(out) >= 12:
            break
    return out


def _normalize_emo(emo_group: str) -> str:
    e = (emo_group or "").strip().lower()
    return e if e in VALID_EMO_GROUPS else "neutral"


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "kind": "custom",
        "file_path": row["file_path"],
        "sha256": row["sha256"],
        "caption": row["caption"] or "收藏表情",
        "emo_group": row["emo_group"] or "neutral",
        "tags": _normalize_tags(row["tags"]),
        "description": row["description"] or "",
        "source": row["source"] or "import",
        "use_count": int(row["use_count"] or 0),
        "last_used_at": float(row["last_used_at"] or 0.0),
        "created_at": float(row["created_at"] or 0.0),
    }


def import_custom_sticker(
    app_dir: str,
    src_path: str,
    *,
    caption: str = "",
    emo_group: str = "neutral",
    tags: Sequence[str] | str = (),
    description: str = "",
    source: str = "import",
) -> dict[str, Any]:
    """导入自定义表情图片（按 sha256 去重），返回入库记录字典。"""
    if not src_path or not os.path.isfile(src_path):
        raise FileNotFoundError(f"Sticker source not found: {src_path}")
    ext = os.path.splitext(src_path)[1].lower()
    if ext not in SUPPORTED_STICKER_EXTS:
        raise ValueError(f"Unsupported sticker extension: {ext}")

    digest = _file_sha256(src_path)
    norm_emo = _normalize_emo(emo_group)
    norm_tags = _normalize_tags(tags)
    cap = (caption or os.path.splitext(os.path.basename(src_path))[0] or "收藏表情").strip()[:20]

    conn = _connect(app_dir)
    try:
        row = conn.execute(
            "SELECT * FROM custom_stickers WHERE sha256 = ?", (digest,)
        ).fetchone()
        if row is not None:
            existing = _row_to_dict(row)
            # 若原文件意外缺失则补拷一份
            if not os.path.isfile(existing["file_path"]):
                shutil.copy2(src_path, existing["file_path"])
            return existing

        sid = f"custom_{uuid.uuid4().hex[:10]}"
        dst_path = os.path.join(custom_stickers_dir(app_dir), f"{sid}{ext}")
        shutil.copy2(src_path, dst_path)
        now = time.time()
        conn.execute(
            """INSERT INTO custom_stickers
               (id, file_path, sha256, caption, emo_group, tags, description, source, use_count, last_used_at, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?)""",
            (
                sid, dst_path, digest, cap, norm_emo,
                json.dumps(norm_tags, ensure_ascii=False),
                (description or "").strip()[:160],
                (source or "import").strip()[:24],
                now,
            ),
        )
        conn.commit()
        row2 = conn.execute("SELECT * FROM custom_stickers WHERE id = ?", (sid,)).fetchone()
        return _row_to_dict(row2)
    finally:
        conn.close()


def get_custom_sticker(app_dir: str, sticker_id: str) -> dict[str, Any] | None:
    if not sticker_id:
        return None
    conn = _connect(app_dir)
    try:
        row = conn.execute(
            "SELECT * FROM custom_stickers WHERE id = ?", (sticker_id,)
        ).fetchone()
        return _row_to_dict(row) if row is not None else None
    finally:
        conn.close()


def update_custom_sticker_meta(
    app_dir: str,
    sticker_id: str,
    *,
    caption: str | None = None,
    emo_group: str | None = None,
    tags: Sequence[str] | str | None = None,
    description: str | None = None,
) -> bool:
    """更新收藏表情的语义标签与描述。"""
    fields: list[str] = []
    params: list[Any] = []
    if caption is not None and caption.strip():
        fields.append("caption = ?")
        params.append(caption.strip()[:20])
    if emo_group is not None:
        fields.append("emo_group = ?")
        params.append(_normalize_emo(emo_group))
    if tags is not None:
        fields.append("tags = ?")
        params.append(json.dumps(_normalize_tags(tags), ensure_ascii=False))
    if description is not None:
        fields.append("description = ?")
        params.append(description.strip()[:160])
    if not fields:
        return False
    params.append(sticker_id)
    conn = _connect(app_dir)
    try:
        cur = conn.execute(
            f"UPDATE custom_stickers SET {', '.join(fields)} WHERE id = ?",
            params,
        )
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def record_recent(app_dir: str, sticker_id: str, *, used_at: float | None = None) -> None:
    """记录最近使用的表情，并同步累加自定义表情使用次数。"""
    sid = (sticker_id or "").strip()
    if not sid:
        return
    now = float(used_at if used_at is not None else time.time())
    conn = _connect(app_dir)
    try:
        conn.execute(
            """INSERT INTO recent_stickers (sticker_id, used_at) VALUES (?, ?)
               ON CONFLICT(sticker_id) DO UPDATE SET used_at = excluded.used_at""",
            (sid, now),
        )
        conn.execute(
            "UPDATE custom_stickers SET use_count = use_count + 1, last_used_at = ? WHERE id = ?",
            (now, sid),
        )
        conn.commit()
    finally:
        conn.close()


def list_custom_stickers(app_dir: str, limit: int = 200) -> list[dict[str, Any]]:
    conn = _connect(app_dir)
    try:
        rows = conn.execute(
            "SELECT * FROM custom_stickers ORDER BY created_at DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
        return [_row_to_dict(r) for r in rows]
    finally:
        conn.close()


def list_recent_stickers(app_dir: str, limit: int = 30) -> list[dict[str, Any]]:
    """返回最近使用的表情条目列表（包含内置与自定义）。"""
    conn = _connect(app_dir)
    try:
        rows = conn.execute(
            "SELECT sticker_id, used_at FROM recent_stickers ORDER BY used_at DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
        return [{"sticker_id": r["sticker_id"], "used_at": float(r["used_at"])} for r in rows]
    finally:
        conn.close()


def search_vault_stickers(
    app_dir: str,
    emo_group: str = "",
    text: str = "",
    exclude_ids: Sequence[str] = (),
    limit: int = 10,
) -> list[dict[str, Any]]:
    """按情绪组与文本关键词在收藏库中语义检索自定义表情。"""
    excluded = set(exclude_ids or ())
    emo = (emo_group or "").strip().lower()
    query = (text or "").strip().lower()
    items = list_custom_stickers(app_dir, limit=200)
    scored: list[tuple[float, dict[str, Any]]] = []
    for item in items:
        if item["id"] in excluded:
            continue
        if not os.path.isfile(item["file_path"]):
            continue
        score = 0.0
        if emo and item["emo_group"] == emo:
            score += 3.0
        hay = " ".join([
            item["caption"],
            item["description"],
            " ".join(item["tags"]),
        ]).lower()
        if query:
            for tok in item["tags"]:
                if tok and tok.lower() in query:
                    score += 2.5
            if item["caption"] and item["caption"].lower() in query:
                score += 2.0
            for word in re.findall(r"[\u4e00-\u9fff]{2,}|[a-z0-9]{2,}", query):
                if word in hay:
                    score += 1.0
        if score > 0:
            scored.append((score, item))
    scored.sort(key=lambda pair: (pair[0], pair[1]["use_count"]), reverse=True)
    return [it for _, it in scored[: max(1, int(limit))]]


def heuristic_tag_sticker(img_path: str, hint_text: str = "") -> dict[str, Any]:
    """无视觉 API 或测试模式下的零报错启发式打标。"""
    base = os.path.splitext(os.path.basename(img_path or ""))[0]
    joined = f"{base} {hint_text}".lower()
    rules = (
        (("happy", "smile", "laugh", "开心", "哈哈", "棒"), "happy", "开心表情", ["开心", "日常"]),
        (("shy", "blush", "love", "害羞", "贴贴", "爱"), "shy", "害羞表情", ["害羞", "贴贴"]),
        (("mad", "angry", "气", "哼", "烦"), "angry", "生气表情", ["生气", "哼"]),
        (("sleep", "tired", "yawn", "困", "晚安", "睡"), "sleepy", "困困表情", ["晚安", "困"]),
        (("tea", "coffee", "food", "吃", "奶茶", "火锅"), "cozy", "干饭摸鱼", ["美食", "摸鱼"]),
        (("cat", "dog", "猫", "狗", "抱"), "affection", "萌宠贴贴", ["可爱", "贴贴"]),
    )
    for keys, emo, cap, tags in rules:
        if any(k in joined for k in keys):
            return {"caption": cap, "emo_group": emo, "tags": tags, "description": cap}
    clean = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff]+", "", base)[:12]
    cap = clean if clean else "收藏表情"
    return {"caption": cap, "emo_group": "neutral", "tags": ["日常", "收藏"], "description": cap}


def _call_vlm_for_sticker(img_path: str, cfg: dict[str, Any] | None) -> dict[str, Any] | None:
    """复用现有 look_screen 视觉配置分析表情语义；无配置或异常时返回 None。"""
    if not isinstance(cfg, dict):
        return None
    ls = cfg.get("look_screen") or {}
    base = (ls.get("vision_base") or "").strip()
    key = (ls.get("vision_key") or "").strip()
    model = (ls.get("vision_model") or "").strip()
    if not (base and key and model):
        return None
    try:
        from petcore import http_client, image_b64
        url, _mime = image_b64.to_data_url(img_path)
        prompt = (
            "请分析这张表情包/图片，只返回 JSON："
            '{"caption":"4-8字简短标题","emo_group":"happy|excited|shy|playful|angry|sleepy|cozy|affection|greeting|thinking|surprised|sad|neutral",'
            '"tags":["标签1","标签2","标签3"],"description":"一句话画面与情绪描述"}'
        )
        payload = {
            "model": model,
            "messages": [
                {"role": "user", "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": url}},
                ]},
            ],
            "max_tokens": 180,
            "temperature": 0.2,
        }
        r = http_client.post_json(
            base.rstrip("/") + "/chat/completions", payload, key=key, timeout=15
        )
        if r.status_code != 200:
            return None
        txt = ((r.json().get("choices") or [{}])[0].get("message", {}).get("content") or "").strip()
        m = re.search(r"\{.*\}", txt, re.S)
        if not m:
            return None
        parsed = json.loads(m.group(0))
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def steal_and_tag_sticker_sync(
    app_dir: str,
    img_path: str,
    cfg: dict[str, Any] | None = None,
    *,
    vlm_caller: Callable[[str, dict[str, Any] | None], dict[str, Any] | None] | None = None,
    hint_text: str = "",
    source: str = "stolen",
) -> dict[str, Any] | None:
    """同步执行偷图入库 + 语义打标（支持注入 vlm_caller 便于单测）。"""
    if not img_path or not os.path.isfile(img_path):
        return None
    ext = os.path.splitext(img_path)[1].lower()
    if ext not in SUPPORTED_STICKER_EXTS:
        return None
    meta = heuristic_tag_sticker(img_path, hint_text=hint_text)
    test_mode = os.environ.get("DFY_TEST_MODE") == "1"
    vlm_res: dict[str, Any] | None = None
    try:
        if vlm_caller is not None:
            vlm_res = vlm_caller(img_path, cfg)
        elif not test_mode:
            vlm_res = _call_vlm_for_sticker(img_path, cfg)
    except Exception:
        vlm_res = None
    if isinstance(vlm_res, dict):
        if vlm_res.get("caption"):
            meta["caption"] = str(vlm_res["caption"])
        if vlm_res.get("emo_group"):
            meta["emo_group"] = _normalize_emo(str(vlm_res["emo_group"]))
        if vlm_res.get("tags"):
            meta["tags"] = _normalize_tags(vlm_res["tags"])
        if vlm_res.get("description"):
            meta["description"] = str(vlm_res["description"])

    rec = import_custom_sticker(
        app_dir,
        img_path,
        caption=meta["caption"],
        emo_group=meta["emo_group"],
        tags=meta["tags"],
        description=meta["description"],
        source=source,
    )
    # 若是已存在图片且本次拿到更丰富 VLM 元数据，顺手刷新元数据
    if isinstance(vlm_res, dict):
        update_custom_sticker_meta(
            app_dir,
            rec["id"],
            caption=meta["caption"],
            emo_group=meta["emo_group"],
            tags=meta["tags"],
            description=meta["description"],
        )
        rec = get_custom_sticker(app_dir, rec["id"]) or rec
    return rec


def steal_and_tag_sticker_async(
    app_dir: str,
    img_path: str,
    cfg: dict[str, Any] | None = None,
    *,
    vlm_caller: Callable[[str, dict[str, Any] | None], dict[str, Any] | None] | None = None,
    hint_text: str = "",
    source: str = "stolen",
    on_done: Callable[[dict[str, Any] | None], None] | None = None,
) -> threading.Thread:
    """后台线程静默执行偷图打标，绝不阻塞 UI、绝不抛未捕获异常。"""
    def _worker():
        rec = None
        try:
            rec = steal_and_tag_sticker_sync(
                app_dir, img_path, cfg,
                vlm_caller=vlm_caller, hint_text=hint_text, source=source,
            )
        except Exception:
            rec = None
        if callable(on_done):
            try:
                on_done(rec)
            except Exception:
                pass

    th = threading.Thread(target=_worker, daemon=True, name="dfy-sticker-steal")
    th.start()
    return th
