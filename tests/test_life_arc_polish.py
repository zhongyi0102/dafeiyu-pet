# -*- coding: utf-8 -*-
"""life_arc_polish 回归测试：近期上下文融合、每日限额、失败无损回退、零 Qt。"""
import json
import os
import shutil
import tempfile
from datetime import datetime, timedelta

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTDIR = os.path.join(tempfile.gettempdir(), "dfy-life-arc-polish")
shutil.rmtree(TESTDIR, ignore_errors=True)
os.makedirs(TESTDIR, exist_ok=True)
os.environ["DFY_APP_DIR"] = TESTDIR
os.environ["DFY_BUNDLE_DIR"] = BASE
os.environ["DFY_TEST_MODE"] = "1"

from petcore.memory.diary import Diary  # noqa: E402
from petcore.memory.dream_engine import DreamConsolidationEngine  # noqa: E402
from petcore.memory.life_arc import LifeArcStore  # noqa: E402
from petcore.memory.life_arc_polish import (  # noqa: E402
    build_life_arc_polish_prompt,
    gather_recent_personal_context,
    polish_life_arc_entry,
)
from petcore.memory.store import MemoryStore  # noqa: E402

assert os.environ["DFY_APP_DIR"] == TESTDIR


@pytest.fixture()
def app_dir(tmp_path):
    return str(tmp_path)


def _ts(day: int, hour: int = 10) -> float:
    dt = datetime(2026, 12, 1, hour, 0, 0) + timedelta(days=day)
    return dt.timestamp()


def _seed_context(app_dir):
    mem = MemoryStore(os.path.join(app_dir, "memory", "memory.json"))
    mem.add("今天一起看了窗外的小雨", source="manual")
    today = datetime.now().strftime("%Y-%m-%d")
    Diary(app_dir).write_today(mem, now=today)
    engine = DreamConsolidationEngine(app_dir)
    engine.deep_sleep(
        {"now_ts": _ts(1, 23), "insights": ["用户喜欢热可可"], "dominant_mood": "warm"},
        date_str="2026-12-02",
        now_ts=_ts(1, 23),
    )


def test_gather_context_fuses_diary_dream_chat(app_dir):
    _seed_context(app_dir)
    ctx = gather_recent_personal_context(
        app_dir,
        recent_messages=[
            {"role": "system", "content": "系统提示不应出现"},
            {"role": "user", "content": "今天有点累，想喝热可可"},
            {"role": "assistant", "content": "那我们一起歇会儿呀"},
        ],
    )
    assert "最近的日记" in ctx
    assert "最近的小梦" in ctx
    assert "最近聊到" in ctx
    assert "窗外的小雨" in ctx
    assert "热可可" in ctx
    assert "系统提示不应出现" not in ctx
    assert len(ctx) <= 360


def test_gather_context_empty_dir_and_limits(app_dir):
    assert gather_recent_personal_context(app_dir) == ""
    assert gather_recent_personal_context("") == ""
    _seed_context(app_dir)
    short = gather_recent_personal_context(
        app_dir, recent_messages=[{"role": "user", "content": "x" * 200}], max_chars=40
    )
    assert 0 < len(short) <= 40


def test_polish_success_persists_and_daily_guard(app_dir):
    _seed_context(app_dir)
    store = LifeArcStore(app_dir)
    entry = store.advance_on_return(now=_ts(0, 10), weather="晴")
    assert entry is not None
    calls = []
    polished_text = "窗外下着小雨，我捧着你喜欢的可可，安安静静陪你待了一会儿。"

    def fake_llm(prompt):
        calls.append(prompt)
        return polished_text

    updated, changed = polish_life_arc_entry(
        store,
        entry,
        app_dir=app_dir,
        recent_messages=[{"role": "user", "content": "今天想喝热可可"}],
        llm_polish=fake_llm,
        weather="小雨",
    )
    assert changed is True
    assert len(calls) == 1
    assert updated.summary == polished_text
    assert updated.polished is True
    raw = json.loads(open(store.path, encoding="utf-8").read())
    assert raw["last_polish_day"] == entry.date_str
    assert raw["entries"][-1]["summary"] == polished_text
    assert raw["entries"][-1]["polished"] is True

    # 重新加载后状态持久化，旧字段缺省向下兼容
    reloaded = LifeArcStore(app_dir)
    assert reloaded.last_polish_day() == entry.date_str
    assert reloaded.recent_entries(limit=1)[0].polished is True

    # 同一天第二次调用触发每日限额，不再调用模型
    again, changed2 = polish_life_arc_entry(
        reloaded,
        reloaded.recent_entries(limit=1)[0],
        app_dir=app_dir,
        recent_messages=[{"role": "user", "content": "又聊了两句"}],
        llm_polish=fake_llm,
    )
    assert changed2 is False
    assert len(calls) == 1
    assert again.summary == polished_text


def test_polish_fallback_on_error_or_blank(app_dir):
    _seed_context(app_dir)
    store = LifeArcStore(app_dir)
    entry = store.advance_on_return(now=_ts(0, 10), weather="晴")
    original = entry.summary

    def boom(prompt):
        raise RuntimeError("network down")

    out1, changed1 = polish_life_arc_entry(
        store, entry, app_dir=app_dir, llm_polish=boom
    )
    assert changed1 is False
    assert out1 is entry and out1.summary == original
    assert store.last_polish_day() == ""

    out2, changed2 = polish_life_arc_entry(
        store, entry, app_dir=app_dir, llm_polish=lambda _p: "   "
    )
    assert changed2 is False and out2.summary == original

    out3, changed3 = polish_life_arc_entry(
        store, entry, app_dir=app_dir, llm_polish=lambda _p: "好"
    )
    assert changed3 is False and out3.summary == original

    out4, changed4 = polish_life_arc_entry(store, entry, app_dir=app_dir, llm_polish=None)
    assert changed4 is False and out4.summary == original

    # 无上下文时即便给了模型也不调用
    empty_dir = os.path.join(app_dir, "empty_app")
    os.makedirs(empty_dir, exist_ok=True)
    calls = []
    out5, changed5 = polish_life_arc_entry(
        store, entry, app_dir=empty_dir, llm_polish=lambda p: calls.append(p) or "润色后的句子呀呀"
    )
    assert changed5 is False and out5.summary == original and calls == []


def test_old_entry_without_polished_flag_compatible(app_dir):
    store = LifeArcStore(app_dir)
    os.makedirs(os.path.dirname(store.path), exist_ok=True)
    legacy = {
        "version": 1,
        "current_arc": None,
        "entries": [
            {
                "arc_id": "balcony_green",
                "date_str": "2026-12-01",
                "chapter": "旧章节",
                "title": "旧主题",
                "summary": "旧摘要内容",
                "mood": "warm",
                "weather": "",
                "created_at": _ts(0),
                "returned_from_hours": 0.0,
            }
        ],
        "souvenirs": [],
        "archived_souvenirs": [],
    }
    with open(store.path, "w", encoding="utf-8") as fh:
        json.dump(legacy, fh, ensure_ascii=False)
    loaded = LifeArcStore(app_dir)
    assert loaded.last_polish_day() == ""
    assert loaded.recent_entries(limit=1)[0].polished is False


def test_prompt_constraints():
    prompt = build_life_arc_polish_prompt("阳台上的小绿植", "给小绿植浇水", "用户喜欢热可可", "晴")
    assert "阳台上的小绿植" in prompt
    assert "用户喜欢热可可" in prompt
    assert "70 字" in prompt
    assert "编造" in prompt and "催促" in prompt


def test_zero_qt_and_import_boundaries():
    for rel in ("petcore/memory/life_arc_polish.py", "petcore/memory/life_arc.py"):
        src = open(os.path.join(BASE, rel), encoding="utf-8").read()
        assert "PySide6" not in src and "PyQt" not in src
        assert "petcore.chat" not in src and "petcore.app" not in src
        assert "petcore.settings" not in src
    polish_path = os.path.join(BASE, "petcore/memory/life_arc_polish.py")
    assert os.path.getsize(polish_path) <= 12 * 1024
    assert not open(polish_path, "rb").read().startswith(b"\xef\xbb\xbf")
