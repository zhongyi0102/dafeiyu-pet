# -*- coding: utf-8 -*-
"""原声微反应池 —— 0-UVR 李诗雅真实短反应，内存热缓存 <10ms 秒取。

数据来自 ``voice-server/refs/micro-reactions-lisy/``：
  - ``*.wav``：0.5-1.5s 干净短句（80Hz 零相位高通 + 活跃 RMS=0.14 + 首尾 15ms 淡入淡出）
  - ``index.json``：``{"version":1,"sample_rate":32000,"items":[{filename,category,duration,text}]}``

设计约定（与桌宠语音链路一致）：
  - 纯 Python（标准库），不依赖 PySide6 / numpy / soundfile；
  - ``pick()`` 命中内存预热缓存，只做一次字典查找 + 随机下标，目标 <10ms；
  - 缺目录 / 缺索引 / 空池 一律返回 ``None``，不抛异常；
  - ``avoid_recent`` 保证连续抽取不重复（历史按 filename 记）。
"""
from __future__ import annotations

import json
import os
import random
import threading
import time
from typing import Dict, List, Optional

# 默认池目录：<repo>/voice-server/refs/micro-reactions-lisy
# 本文件位于 <repo>/petcore/voice/micro_reactions.py，向上三级即 <repo>
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DEFAULT_POOL_DIR = os.path.join(
    _REPO_ROOT, "voice-server", "refs", "micro-reactions-lisy"
)

DEFAULT_CATEGORY = "think"


class MicroReactionPool:
    """原声微反应池：加载 index.json + 预热 WAV 字节到内存。"""

    def __init__(self, pool_dir: Optional[str] = None, preload: bool = True):
        self.pool_dir = os.path.abspath(pool_dir) if pool_dir else DEFAULT_POOL_DIR
        self._lock = threading.Lock()
        self._items: List[dict] = []
        self._by_index: Dict[str, dict] = {}
        self._wav_cache: Dict[str, bytes] = {}
        self._history: List[str] = []
        self._rng = random.Random()
        self._last_load_error: Optional[str] = None

        self._load_index()
        if preload and self._items:
            self._preload()

    # ------------------------------------------------------------------ 内部
    def _load_index(self) -> None:
        """读取 index.json；缺文件/坏 JSON 时保持空池，不抛异常。"""
        index_path = os.path.join(self.pool_dir, "index.json")
        try:
            with open(index_path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, ValueError) as exc:
            self._last_load_error = str(exc)
            return

        items = raw.get("items") if isinstance(raw, dict) else None
        if not isinstance(items, list):
            return

        loaded: List[dict] = []
        for entry in items:
            if not isinstance(entry, dict):
                continue
            filename = entry.get("filename")
            if not isinstance(filename, str) or not filename:
                continue
            path = os.path.join(self.pool_dir, filename)
            if not os.path.isfile(path):
                continue
            try:
                duration = float(entry.get("duration", 0.0) or 0.0)
            except (TypeError, ValueError):
                duration = 0.0
            loaded.append(
                {
                    "filename": filename,
                    "path": path,
                    "category": str(entry.get("category") or ""),
                    "duration": duration,
                    "text": str(entry.get("text") or ""),
                }
            )
        self._items = loaded
        self._by_index = {it["filename"]: it for it in loaded}

    def _preload(self) -> None:
        """把 WAV 字节读进内存，避免 play 时磁盘 IO。"""
        for item in self._items:
            # 提前读；读失败就标记成 None，pick 时会跳过
            self._ensure_cached(item["filename"])

    def _ensure_cached(self, filename: str) -> Optional[bytes]:
        """取内存缓存；未命中则从磁盘补读。失败返回 None。"""
        cached = self._wav_cache.get(filename)
        if cached is not None:
            return cached
        item = self._by_index.get(filename)
        if item is None:
            return None
        try:
            with open(item["path"], "rb") as fh:
                data = fh.read()
        except OSError:
            return None
        if not data:
            return None
        self._wav_cache[filename] = data
        return data

    def _candidates(self, category: Optional[str]) -> List[dict]:
        if not category:
            return [it for it in self._items if self._ensure_cached(it["filename"])]
        return [
            it
            for it in self._items
            if it["category"] == category and self._ensure_cached(it["filename"])
        ]

    def _recent(self, avoid_recent: int) -> List[str]:
        if avoid_recent <= 0:
            return []
        with self._lock:
            return list(self._history[-avoid_recent:])

    def _remember(self, filename: str) -> None:
        with self._lock:
            self._history.append(filename)
            # 只留最近 32 条，避免无限增长
            if len(self._history) > 32:
                self._history = self._history[-32:]

    def _pick_from(self, candidates: List[dict], avoid_recent: int) -> Optional[dict]:
        if not candidates:
            return None
        recent = set(self._recent(avoid_recent))
        fresh = [it for it in candidates if it["filename"] not in recent]
        # 候选池小于避让窗口时，允许退回到全部候选（总比 None 强）
        pool = fresh if fresh else candidates
        chosen = self._rng.choice(pool)
        data = self._ensure_cached(chosen["filename"])
        if not data:
            return None
        self._remember(chosen["filename"])
        return {
            "filename": chosen["filename"],
            "path": chosen["path"],
            "wav_bytes": data,
            "duration": chosen["duration"],
            "duration_sec": chosen["duration"],
            "text": chosen["text"],
            "category": chosen["category"],
        }

    # ------------------------------------------------------------------ 公共
    def categories(self) -> List[str]:
        seen: List[str] = []
        for it in self._items:
            if it["category"] and it["category"] not in seen:
                seen.append(it["category"])
        return seen

    def count(self, category: Optional[str] = None) -> int:
        if not category:
            return len(self._items)
        n = 0
        for it in self._items:
            if it["category"] == category and self._ensure_cached(it["filename"]):
                n += 1
        return n

    def pick(self, category: str = DEFAULT_CATEGORY, avoid_recent: int = 3) -> Optional[dict]:
        """抽一条微反应。

        参数
        ----
        category : 分类（think / ack / laugh / surprise ...）；传 ``None`` 或空串表示全池
        avoid_recent : 避开最近 N 条（按 filename），默认 3

        返回 ``dict``（含 path / wav_bytes / duration / text / category），
        池为空或分类不存在时返回 ``None``（不抛异常）。
        """
        try:
            return self._pick_from(self._candidates(category), avoid_recent)
        except Exception:  # noqa: BLE001 - 池是降级链路，任何异常都不能打断调用方
            return None

    def clear_history(self) -> None:
        with self._lock:
            self._history = []

    @property
    def last_load_error(self) -> Optional[str]:
        return self._last_load_error


# 模块级单例（懒加载）—— 业务侧可直接 from ... import get_default_pool
_DEFAULT_POOL: Optional[MicroReactionPool] = None
_DEFAULT_POOL_LOCK = threading.Lock()


def get_default_pool() -> MicroReactionPool:
    """返回默认池的单例（首次调用时加载并预热）。"""
    global _DEFAULT_POOL
    if _DEFAULT_POOL is None:
        with _DEFAULT_POOL_LOCK:
            if _DEFAULT_POOL is None:
                _DEFAULT_POOL = MicroReactionPool()
    return _DEFAULT_POOL


def quick_pick(category: str = DEFAULT_CATEGORY, avoid_recent: int = 3) -> Optional[dict]:
    """便捷函数：默认池抽一条。"""
    return get_default_pool().pick(category=category, avoid_recent=avoid_recent)


def measure_pick_ms(pool: MicroReactionPool, category: str = DEFAULT_CATEGORY, rounds: int = 200) -> float:
    """测量 pick() 平均耗时（毫秒），用于回归 smoke。"""
    t0 = time.perf_counter()
    for _ in range(max(1, rounds)):
        pool.pick(category=category)
    return (time.perf_counter() - t0) * 1000.0 / max(1, rounds)


__all__ = [
    "DEFAULT_POOL_DIR",
    "DEFAULT_CATEGORY",
    "MicroReactionPool",
    "get_default_pool",
    "quick_pick",
    "measure_pick_ms",
]
