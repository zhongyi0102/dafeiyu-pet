# -*- coding: utf-8 -*-
"""交互卡状态持久化（纯逻辑，零 Qt / 零项目内依赖）。

将卡片交互状态按稳定指纹键落盘到 ``<app_dir>/data/chat/card_states.json``，
按更新时间保留最近 ``max_entries`` 条，防止无限膨胀。
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import tempfile
import time

_STATE_REL_PATH = os.path.join("data", "chat", "card_states.json")
_KEY_HEX_LEN = 16


def make_card_key(kind: str, title: str, raw_json: str) -> str:
    """根据卡片类型、标题与原始 JSON 生成稳定幂等的 16 位十六进制指纹键。"""
    payload = f"{kind or ''}\x00{title or ''}\x00{raw_json or ''}"
    return hashlib.sha256(payload.encode("utf-8", "replace")).hexdigest()[:_KEY_HEX_LEN]


class CardStateStore:
    """卡片状态存储：JSON 原子落盘 + 最近使用上限裁剪。"""

    def __init__(self, app_dir: str, max_entries: int = 128):
        self._path = os.path.join(str(app_dir), _STATE_REL_PATH)
        self._max_entries = max(1, int(max_entries))
        self._entries: dict[str, dict] = {}
        self._last_ts = 0.0
        self._load()

    @property
    def path(self) -> str:
        return self._path

    def _load(self) -> None:
        try:
            with open(self._path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, ValueError, TypeError):
            self._entries = {}
            return
        cards = raw.get("cards") if isinstance(raw, dict) else None
        if not isinstance(cards, dict):
            self._entries = {}
            return
        clean: dict[str, dict] = {}
        for key, item in cards.items():
            if not isinstance(key, str) or not isinstance(item, dict):
                continue
            state = item.get("state")
            if not isinstance(state, dict):
                continue
            ts = item.get("updated_at")
            if not isinstance(ts, (int, float)) or isinstance(ts, bool):
                ts = 0.0
            clean[key] = {"state": copy.deepcopy(state), "updated_at": float(ts)}
        self._entries = clean
        if clean:
            self._last_ts = max(v["updated_at"] for v in clean.values())

    def _flush(self) -> None:
        directory = os.path.dirname(self._path)
        try:
            os.makedirs(directory, exist_ok=True)
            payload = {"version": 1, "cards": self._entries}
            fd, tmp_path = tempfile.mkstemp(prefix=".card_states_", suffix=".tmp", dir=directory)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(payload, fh, ensure_ascii=False)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp_path, self._path)
            except OSError:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
        except OSError:
            pass

    def _trim(self) -> None:
        if len(self._entries) <= self._max_entries:
            return
        ordered = sorted(self._entries.items(), key=lambda kv: kv[1]["updated_at"], reverse=True)
        keep = dict(ordered[: self._max_entries])
        self._entries = keep

    def get(self, card_key: str) -> dict:
        item = self._entries.get(str(card_key))
        if not item:
            return {}
        return copy.deepcopy(item["state"])

    def save(self, card_key: str, state: dict) -> None:
        if not isinstance(state, dict):
            state = {}
        now = time.time()
        if now <= self._last_ts:
            now = self._last_ts + 1e-6
        self._last_ts = now
        self._entries[str(card_key)] = {"state": copy.deepcopy(state), "updated_at": now}
        self._trim()
        self._flush()

    def delete(self, card_key: str) -> None:
        if str(card_key) in self._entries:
            del self._entries[str(card_key)]
            self._flush()

    def clear(self) -> None:
        self._entries = {}
        self._last_ts = 0.0
        self._flush()

    def __len__(self) -> int:
        return len(self._entries)
