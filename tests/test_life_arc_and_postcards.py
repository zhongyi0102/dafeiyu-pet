# -*- coding: utf-8 -*-
"""life_arc / postcard_store / companion_memory_view / living_rhythm 回归测试。

全程隔离到临时目录，零 Qt。
"""
import json
import os
import shutil
import tempfile
from datetime import datetime, timedelta

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTDIR = os.path.join(tempfile.gettempdir(), "dfy-life-arc-postcards")
shutil.rmtree(TESTDIR, ignore_errors=True)
os.makedirs(TESTDIR, exist_ok=True)
os.environ["DFY_APP_DIR"] = TESTDIR
os.environ["DFY_BUNDLE_DIR"] = BASE
os.environ["DFY_TEST_MODE"] = "1"

from petcore.memory.companion_memory_view import (  # noqa: E402
    CompanionMemoryView,
    NaturalMemoryEntry,
)
from petcore.memory.diary import Diary  # noqa: E402
from petcore.memory.dream_engine import DreamConsolidationEngine  # noqa: E402
from petcore.memory.life_arc import LifeArcEntry, LifeArcStore  # noqa: E402
from petcore.memory.postcard_store import PostcardItem, PostcardStore  # noqa: E402
from petcore.memory.store import MemoryStore  # noqa: E402
from petcore.proactive import living_rhythm  # noqa: E402

assert os.environ["DFY_APP_DIR"] == TESTDIR


@pytest.fixture()
def app_dir(tmp_path):
    return str(tmp_path)


def _ts(day: int, hour: int = 10, base_day: int = 1) -> float:
    dt = datetime(2026, 12, base_day, hour, 0, 0) + timedelta(days=day)
    return dt.timestamp()


# ---------------- life_arc ----------------


def test_life_arc_empty_and_hint(app_dir):
    store = LifeArcStore(app_dir)
    assert store.recent_entries() == []
    assert store.build_arc_prompt_hint() == ""
    assert store.souvenirs() == []


def test_life_arc_idempotent_same_slot(app_dir):
    store = LifeArcStore(app_dir)
    now = _ts(0, 10)
    first = store.advance_on_return(now=now, weather="晴")
    assert isinstance(first, LifeArcEntry)
    assert first.date_str == "2026-12-01"
    assert first.title
    assert first.chapter
    assert first.weather == "晴"
    second = store.advance_on_return(now=now + 600, weather="晴")
    assert second is None
    assert len(store.recent_entries()) == 1
    assert json.loads(open(store.path, encoding="utf-8").read())["entries"]


def test_life_arc_continues_arc_across_days_and_long_absence(app_dir):
    store = LifeArcStore(app_dir)
    e1 = store.advance_on_return(now=_ts(0, 10))
    assert e1 is not None
    # 隔一周回来：仍是温暖续写，不重置、不惩罚
    e2 = store.advance_on_return(now=_ts(7, 10), last_seen_ts=_ts(0, 10))
    assert e2 is not None
    assert e2.arc_id == e1.arc_id
    assert e2.returned_from_hours > 100
    assert e2.chapter != e1.chapter
    # 续写提示可用
    hint = store.build_arc_prompt_hint(now=_ts(7, 10), weather="微风")
    assert hint.startswith("[最近的小生活：")
    assert e2.title in hint


def test_life_arc_souvenirs_capped_with_archive(app_dir):
    store = LifeArcStore(app_dir)
    # 走足够多天，覆盖多轮主题弧，触发小物件上限 7
    for i in range(40):
        store.advance_on_return(now=_ts(i, 10))
    assert len(store.souvenirs()) <= 7
    assert len(store.archived_souvenirs()) > 0
    assert len(store.recent_entries(limit=5)) == 5


# ---------------- living_rhythm ----------------


def test_living_rhythm_backward_compatible(app_dir):
    now = _ts(0, 10)
    base = living_rhythm.describe_companion_slice(now=now, weather="晴")
    assert isinstance(base, str) and base
    hint = living_rhythm.build_living_rhythm_hint(now=now, weather="晴")
    assert hint.startswith("[你此刻的小日常状态：")
    # 无故事记录时，与旧逻辑无损一致
    with_dir = living_rhythm.describe_companion_slice(now=now, weather="晴", app_dir=app_dir)
    assert with_dir == base


def test_living_rhythm_fuses_arc_hint(app_dir):
    now = _ts(0, 10)
    store = LifeArcStore(app_dir)
    store.advance_on_return(now=now)
    fused = living_rhythm.describe_companion_slice(now=now, weather="晴", app_dir=app_dir)
    assert "最近的小生活" in fused
    hint = living_rhythm.build_living_rhythm_hint(
        now=now, weather="晴", arc_hint="[最近的小生活：折纸船]"
    )
    assert "折纸船" in hint
    assert len(hint) <= 140


# ---------------- postcard_store ----------------


def test_postcard_empty_store(app_dir):
    ps = PostcardStore(app_dir)
    assert ps.list_postcards() == []
    assert ps.list_postcards(kind="diary", collected_only=True) == []
    assert ps.get_card("diary:2026-12-01") is None


def test_postcard_aggregates_all_three_sources(app_dir):
    # 1) diary
    mem = MemoryStore(os.path.join(app_dir, "memory", "memory.json"))
    mem.add("今天一起看了窗外的小雨", source="manual")
    today = datetime.now().strftime("%Y-%m-%d")
    Diary(app_dir).write_today(mem, now=today)
    # 2) dream
    engine = DreamConsolidationEngine(app_dir)
    engine.deep_sleep(
        {"now_ts": _ts(1, 23), "insights": ["用户喜欢热可可"], "dominant_mood": "warm"},
        date_str="2026-12-02",
        now_ts=_ts(1, 23),
    )
    # 3) life_arc
    LifeArcStore(app_dir).advance_on_return(now=_ts(2, 10), weather="晴")

    ps = PostcardStore(app_dir)
    cards = ps.list_postcards()
    assert len(cards) == 3
    assert all(isinstance(c, PostcardItem) for c in cards)
    assert [c.kind for c in cards] == ["diary", "life_arc", "dream"]
    assert all(len(c.front_caption) <= 42 for c in cards)
    assert all(c.mood in ("warm", "calm", "playful", "sleepy", "rainy") for c in cards)
    assert ps.list_postcards(kind="dream")[0].date_str == "2026-12-02"
    assert cards[0].card_id == f"diary:{today}"


def test_postcard_collect_and_note_persist(app_dir):
    LifeArcStore(app_dir).advance_on_return(now=_ts(0, 10))
    ps = PostcardStore(app_dir)
    card = ps.list_postcards()[0]
    assert card.collected is False
    assert ps.toggle_collect(card.card_id) is True
    assert ps.set_note(card.card_id, "今天的阳光很好") is True

    ps2 = PostcardStore(app_dir)
    got = ps2.list_postcards(collected_only=True)
    assert len(got) == 1 and got[0].card_id == card.card_id
    assert ps2.get_note(card.card_id) == "今天的阳光很好"
    assert ps2.toggle_collect(card.card_id) is False
    assert ps2.list_postcards(collected_only=True) == []


# ---------------- companion_memory_view ----------------


def test_memory_view_list_and_edit(app_dir):
    mem = MemoryStore(os.path.join(app_dir, "memory", "memory.json"))
    auto = mem.add("记住：  用户喜欢  热可可。", source="auto")
    manual = mem.add("用户养了一只猫", source="manual")
    view = CompanionMemoryView(mem, app_dir)
    entries = view.list_entries()
    assert all(isinstance(e, NaturalMemoryEntry) for e in entries)
    by_text = {e.sentence for e in entries}
    assert "用户喜欢 热可可" in by_text
    assert entries[0].source in ("chat", "manual")
    auto_entry = next(e for e in entries if e.source == "chat")
    assert auto_entry.mem_id == f"mem:{auto['id']}"

    assert view.edit_entry(auto_entry.mem_id, "用户很喜欢热可可") is True
    assert any(e.sentence == "用户很喜欢热可可" for e in view.list_entries())
    assert view.edit_entry(manual["id"], "") is False


def test_memory_view_forget_tombstone(app_dir):
    mem = MemoryStore(os.path.join(app_dir, "memory", "memory.json"))
    m = mem.add("用户喜欢下雨天", source="manual")
    view = CompanionMemoryView(mem, app_dir)
    mem_id = f"mem:{m['id']}"
    assert view.is_forgotten(mem_id=mem_id) is False
    assert view.forget_entry(mem_id) is True
    assert view.forget_entry(mem_id) is False  # 幂等
    assert view.is_forgotten(mem_id=mem_id) is True
    assert view.is_forgotten(text="用户喜欢下雨天！！") is True
    assert view.list_entries() == []

    # 迁移/旧库复活同文本或同 ID，依然被墓碑过滤
    mem.add("用户喜欢下雨天", source="manual")
    view2 = CompanionMemoryView(MemoryStore(os.path.join(app_dir, "memory", "memory.json")), app_dir)
    assert view2.is_forgotten(text="用户喜欢下雨天") is True
    assert view2.list_entries() == []


def test_memory_view_filters_superseded_and_mood(app_dir):
    mem = MemoryStore(os.path.join(app_dir, "memory", "memory.json"))
    old = mem.add("用户住在北京", source="manual")
    new = mem.add("用户搬到上海了", source="manual")
    mem.supersede(old["id"], new["id"])
    mem.add_mood("今天有点小开心")
    view = CompanionMemoryView(mem, app_dir)
    sentences = [e.sentence for e in view.list_entries()]
    assert sentences == ["用户搬到上海了"]


def test_new_modules_zero_qt(app_dir):
    for rel in (
        "petcore/memory/life_arc.py",
        "petcore/memory/postcard_store.py",
        "petcore/memory/companion_memory_view.py",
        "petcore/proactive/living_rhythm.py",
    ):
        src = open(os.path.join(BASE, rel), encoding="utf-8").read()
        assert "PySide6" not in src and "PyQt" not in src
        assert "petcore.chat" not in src and "petcore.app" not in src
        assert "petcore.settings" not in src
