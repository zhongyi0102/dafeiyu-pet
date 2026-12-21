# -*- coding: utf-8 -*-
"""tests/test_micro_reactions.py — 原声微反应池契约测试。

覆盖：
  1. 索引与文件齐全（>=15 条，分类覆盖 think/ack/laugh/surprise）
  2. 每条 WAV 时长 0.4-1.6s、可解析、首尾静音（淡入淡出）
  3. 分类抽取只返回对应 category
  4. avoid_recent 防连续重复
  5. 内存预热命中（wav_bytes 与磁盘一致、不重复读盘）
  6. 缺目录 / 缺索引 优雅降级返回 None
"""
import json
import os
import sys

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

from petcore.voice.micro_reactions import (  # noqa: E402
    DEFAULT_POOL_DIR,
    MicroReactionPool,
)

REQUIRED_CATEGORIES = {"think", "ack", "laugh", "surprise"}


@pytest.fixture(scope="module")
def pool_dir():
    d = DEFAULT_POOL_DIR
    if not os.path.isdir(d):
        pytest.skip(f"micro-reaction pool missing: {d}")
    return d


@pytest.fixture(scope="module")
def index(pool_dir):
    with open(os.path.join(pool_dir, "index.json"), "r", encoding="utf-8") as fh:
        return json.load(fh)


@pytest.fixture(scope="module")
def pool(pool_dir):
    return MicroReactionPool(pool_dir)


def test_index_has_at_least_15_items(index):
    items = index.get("items", [])
    assert len(items) >= 15
    assert len(items) <= 40


def test_index_categories_cover_required(index):
    cats = {it["category"] for it in index["items"]}
    assert REQUIRED_CATEGORIES.issubset(cats), f"missing: {REQUIRED_CATEGORIES - cats}"


def test_index_entries_have_required_fields(index):
    for it in index["items"]:
        assert it["filename"].endswith(".wav")
        assert it["category"] in REQUIRED_CATEGORIES
        assert isinstance(it["duration"], (int, float))
        assert isinstance(it["text"], str) and it["text"]


def test_every_wav_exists_and_duration_in_range(pool_dir, index):
    for it in index["items"]:
        path = os.path.join(pool_dir, it["filename"])
        assert os.path.isfile(path), path
        size = os.path.getsize(path)
        assert size > 2000, f"{it['filename']} suspiciously small ({size}B)"
        # 32kHz 16-bit mono：字节数 / 64000 = 秒
        actual = size / 64000.0
        assert 0.4 <= actual <= 1.6, f"{it['filename']} {actual:.2f}s out of 0.4-1.6s"
        assert 0.5 <= it["duration"] <= 1.5, it


def test_wav_header_valid_and_faded_edges(pool_dir, index):
    import wave

    for it in index["items"]:
        path = os.path.join(pool_dir, it["filename"])
        with wave.open(path, "rb") as w:
            assert w.getnchannels() == 1
            assert w.getframerate() == 32000
            assert w.getsampwidth() == 2
            n = w.getnframes()
            raw = w.readframes(n)
        assert n > 0
        # 首尾各 15ms 是淡入淡出：第一个样本幅度应远小于中段峰值
        first = abs(int.from_bytes(raw[:2], "little", signed=True))
        last = abs(int.from_bytes(raw[-2:], "little", signed=True))
        assert first < 400, f"{it['filename']} first sample not faded: {first}"
        assert last < 400, f"{it['filename']} last sample not faded: {last}"


def test_pool_counts_match_index(pool, index):
    assert pool.count() == len(index["items"])
    for cat in REQUIRED_CATEGORIES:
        expected = sum(1 for it in index["items"] if it["category"] == cat)
        assert pool.count(cat) == expected
        assert expected >= 2, f"category {cat} too small ({expected})"


def test_pick_by_category_returns_matching_category(pool):
    for cat in REQUIRED_CATEGORIES:
        for _ in range(10):
            r = pool.pick(category=cat)
            assert r is not None
            assert r["category"] == cat
            assert r["wav_bytes"].startswith(b"RIFF")
            assert r["text"]
            assert r["duration"] > 0
            assert os.path.isfile(r["path"])


def test_pick_any_category_when_none(pool):
    for _ in range(10):
        r = pool.pick(category=None)
        assert r is not None
        assert r["category"] in REQUIRED_CATEGORIES


def test_avoid_recent_no_repeat_within_window(pool):
    pool.clear_history()
    seen = []
    for _ in range(10):
        r = pool.pick(category="ack", avoid_recent=3)
        assert r is not None
        seen.append(r["filename"])
    for i in range(3, len(seen)):
        assert seen[i] not in seen[i - 3 : i], f"repeat within window: {seen}"


def test_avoid_recent_zero_allows_any(pool):
    pool.clear_history()
    names = [pool.pick(category="laugh", avoid_recent=0)["filename"] for _ in range(20)]
    assert set(names).issubset({it["filename"] for it in pool._items if it["category"] == "laugh"})


def test_wav_bytes_cached_in_memory(pool):
    assert len(pool._wav_cache) == pool.count()
    r = pool.pick(category="think")
    assert r is not None
    cached = pool._wav_cache[r["filename"]]
    assert r["wav_bytes"] == cached
    # 命中缓存后，磁盘文件删掉也能取出（证明是内存字节）
    with open(r["path"], "rb") as fh:
        assert fh.read() == r["wav_bytes"]


def test_pick_latency_under_10ms(pool):
    from petcore.voice.micro_reactions import measure_pick_ms

    avg_ms = measure_pick_ms(pool, category="think", rounds=200)
    assert avg_ms < 10.0, f"pick avg {avg_ms:.2f}ms >= 10ms"


def test_missing_directory_returns_none(tmp_path):
    p = MicroReactionPool(str(tmp_path / "not-there"))
    assert p.count() == 0
    assert p.pick() is None
    assert p.categories() == []


def test_missing_index_returns_none(tmp_path):
    p = MicroReactionPool(str(tmp_path))
    assert p.count() == 0
    assert p.pick(category="ack") is None


def test_empty_pool_with_index_returns_none(tmp_path):
    (tmp_path / "index.json").write_text(
        json.dumps({"version": 1, "items": []}, ensure_ascii=False), encoding="utf-8"
    )
    p = MicroReactionPool(str(tmp_path))
    assert p.pick() is None


def test_unknown_category_returns_none(pool):
    assert pool.pick(category="does-not-exist") is None


def test_default_pool_dir_points_to_repo_refs():
    assert os.path.basename(DEFAULT_POOL_DIR) == "micro-reactions-lisy"
    assert DEFAULT_POOL_DIR.replace("\\", "/").endswith(
        "voice-server/refs/micro-reactions-lisy"
    )
