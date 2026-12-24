# -*- coding: utf-8 -*-
"""tests/test_field_feedback.py — Wave 4 阶段 3 实战反馈闭环隔离测试。"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from petcore.chat.growth_reply import maybe_handle_explicit_complaint
from petcore.dialogue.runtime_hooks import _record_field_rhythm_bg
from petcore.memory.feature_wishlist import FeatureWishlist
from petcore.memory.field_feedback import FieldFeedbackStore, detect_explicit_complaint
from petcore.memory.growth_journal import GROWTH_SESSION_ID
from petcore.memory.self_checkup import apply_checkup_selections_and_export, run_self_checkup
from petcore.proactive.companion_tick import notify_companion_reaction, run_companion_tick


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    monkeypatch.setenv("DFY_TEST_MODE", "1")


def test_store_four_events_redaction_bad_lines_and_window_summary(tmp_path: Path) -> None:
    store = FieldFeedbackStore(str(tmp_path))
    base_ts = 1_766_500_000.0

    # 写入 4 类事件（含敏感信息）
    store.record_proactive_outcome(
        "topic_rescue", "shown", message="试试 api_key=abc12345678", latency_sec=1.2, ts=base_ts + 10
    )
    store.record_proactive_outcome("topic_rescue", "clicked", latency_sec=2.5, ts=base_ts + 20)
    store.record_proactive_outcome(
        "morning_ritual", "shown", message="早安 token=secret_xyz999", ts=base_ts + 30
    )
    store.record_proactive_outcome(
        "morning_ritual", "ignored", message="早安忽略", ts=base_ts + 40
    )
    store.record_chat_rhythm("嗯", "好哦", is_awkward=True, turn_depth=1, ts=base_ts + 50)
    store.record_chat_rhythm(
        "今天写了个新功能超开心", "太棒啦快讲讲细节", is_awkward=False, turn_depth=2, ts=base_ts + 60
    )
    store.record_engine_error(
        "vision_engine",
        "timeout sk-live9876543210",
        context="password=my_secret_pwd",
        ts=base_ts + 70,
    )
    store.record_user_complaint(
        "刚才语音播报卡住了 13812345678",
        recent_context=[
            {"role": "user", "content": "帮我读一下 test@example.com"},
            {"role": "assistant", "content": "好的正在读"},
        ],
        source="explicit",
        ts=base_ts + 80,
    )
    # 窗口外的事件不应计入
    store.record_engine_error("old_mod", "old_err", ts=base_ts - 1000)

    # 注入坏行与非字典行
    with open(store.file_path, "a", encoding="utf-8") as fh:
        fh.write("{bad json line\n")
        fh.write("[1, 2, 3]\n")

    raw_text = Path(store.file_path).read_text(encoding="utf-8")
    for secret in ("abc12345678", "secret_xyz999", "sk-live9876543210", "my_secret_pwd", "13812345678", "test@example.com"):
        assert secret not in raw_text

    events = store.load_events(start_ts=base_ts, end_ts=base_ts + 100)
    assert len(events) == 8

    summary = store.summarize_window(base_ts, base_ts + 100)
    assert summary["proactive_shown"] == 2
    assert summary["proactive_clicked"] == 1
    assert summary["proactive_ignored"] == 1
    assert summary["click_rate"] == 0.5
    assert summary["chat_turns"] == 2
    assert summary["awkward_turns"] == 1
    assert summary["awkward_rate"] == 0.5
    assert summary["engine_error_count"] == 1
    assert summary["complaints_count"] == 1

    top_cases = summary["top_cases"]
    assert len(top_cases) == 3
    # 优先级：用户槽点 > 引擎报错 > 冷场/忽略
    assert top_cases[0]["kind"] == "user_complaint"
    assert top_cases[1]["kind"] == "engine_error"
    assert top_cases[2]["kind"] in ("awkward_turn", "proactive_ignored")
    for case in top_cases:
        assert set(case.keys()) == {"kind", "summary", "context", "ts"}


def test_detect_and_handle_explicit_complaint(tmp_path: Path) -> None:
    assert detect_explicit_complaint("/吐槽 刚刚打断我写代码了") == "刚刚打断我写代码了"
    assert detect_explicit_complaint("记个槽点：回答太官方了") == "回答太官方了"
    assert detect_explicit_complaint("记个槽点 反应有点慢") == "反应有点慢"
    assert detect_explicit_complaint("槽点：语音突然破音") == "语音突然破音"
    assert detect_explicit_complaint("/吐槽   ") is None
    assert detect_explicit_complaint("今天天气真不错，聊点别的吧") is None

    appended: list[tuple[str, str, str]] = []
    finished = {"count": 0}
    cur_session = {
        "id": "normal_chat_1",
        "title": "日常聊天",
        "messages": [
            {"role": "user", "content": "帮我看下这段代码"},
            {"role": "assistant", "content": "好的，我来分析一下"},
            {"role": "user", "content": "怎么这么慢 sk-secret12345678"},
            {"role": "assistant", "content": "抱歉让你久等了"},
            {"role": "user", "content": "/吐槽 响应太慢还老复读"},
        ],
    }

    class _DummyWin:
        def __init__(self) -> None:
            self._chat_runtime = {"APP_DIR": str(tmp_path)}

        def _current_session(self):
            return cur_session

        def append_external_to_session(self, sid: str, role: str, text: str) -> None:
            appended.append((sid, role, text))

        def _finish_busy(self) -> None:
            finished["count"] += 1

    win = _DummyWin()

    # 普通消息不拦截
    assert maybe_handle_explicit_complaint(win, "普通聊天内容") is False
    assert appended == []

    # 命中槽点：拦截、记录最近 2 轮上下文（脱敏且不含槽点自身）、写入愿望清单
    assert maybe_handle_explicit_complaint(win, "/吐槽 响应太慢还老复读") is True
    assert len(appended) == 1
    assert appended[0][0] == "normal_chat_1"
    assert appended[0][1] == "assistant"
    assert "槽点" in appended[0][2]
    assert finished["count"] == 1

    store = FieldFeedbackStore(str(tmp_path))
    events = store.load_events()
    assert len(events) == 1
    ev = events[0]
    assert ev["type"] == "user_complaint"
    assert ev["note"] == "响应太慢还老复读"
    assert len(ev["recent_context"]) == 4
    assert all("sk-secret12345678" not in line for line in ev["recent_context"])
    assert all("/吐槽" not in line for line in ev["recent_context"])

    wl = FeatureWishlist(str(tmp_path / "data" / "memory"))
    items = wl.list_items(status="proposed", limit=10)
    assert any(it["category"] == "field_feedback" and "响应太慢" in it["title"] for it in items)


def test_compare_before_after_window(tmp_path: Path) -> None:
    store = FieldFeedbackStore(str(tmp_path))
    change_ts = 1_766_500_000.0
    day = 86400.0

    # 改前 7 天：点击率 25% (1/4)，冷场率 100% (2/2)，报错 3 次
    for i in range(4):
        store.record_proactive_outcome("topic_rescue", "shown", ts=change_ts - 3 * day + i * 10)
    store.record_proactive_outcome("topic_rescue", "clicked", ts=change_ts - 3 * day + 50)
    store.record_chat_rhythm("嗯", "哦", is_awkward=True, ts=change_ts - 2 * day)
    store.record_chat_rhythm("好吧", "行", is_awkward=True, ts=change_ts - 1 * day)
    for i in range(3):
        store.record_engine_error("voice_engine", f"err-{i}", ts=change_ts - day + i * 5)

    # 改后 7 天：点击率 75% (3/4)，冷场率 0% (0/2)，报错 1 次
    for i in range(4):
        store.record_proactive_outcome("topic_rescue", "shown", ts=change_ts + day + i * 10)
    for i in range(3):
        store.record_proactive_outcome("topic_rescue", "clicked", ts=change_ts + day + 50 + i)
    store.record_chat_rhythm("聊聊电影吧", "好呀最近看了哪部", is_awkward=False, ts=change_ts + 2 * day)
    store.record_chat_rhythm("星际穿越真好看", "配乐和反转都超绝", is_awkward=False, ts=change_ts + 3 * day)
    store.record_engine_error("voice_engine", "minor-err", ts=change_ts + 2 * day)

    comp = store.compare_before_after(
        change_ts,
        label="冷场救场节奏优化",
        window_days=7,
        now=change_ts + 5 * day,
    )
    assert comp["label"] == "冷场救场节奏优化"
    assert comp["before"]["click_rate"] == 0.25
    assert comp["after"]["click_rate"] == 0.75
    assert comp["delta"]["click_rate"] == 0.5
    assert comp["before"]["awkward_rate"] == 1.0
    assert comp["after"]["awkward_rate"] == 0.0
    assert comp["delta"]["awkward_rate"] == -1.0
    assert comp["delta"]["engine_error_count"] == -2
    assert "冷场救场节奏优化" in comp["summary_line"]
    assert "25%→75%" in comp["summary_line"]


def test_self_checkup_integrates_top_cases_before_after_and_dev_card_evidence(tmp_path: Path) -> None:
    store = FieldFeedbackStore(str(tmp_path))
    now_ts = 1_766_600_000.0
    change_ts = now_ts - 2 * 86400.0

    # 改前数据
    store.record_proactive_outcome("topic_rescue", "shown", ts=change_ts - 3600)
    store.record_engine_error("tts_engine", "before_fail", ts=change_ts - 1800)

    # 最近 24h 真实翻车现场（槽点 + 报错 + 冷场）
    store.record_user_complaint(
        "切歌时气泡挡住字幕了",
        recent_context=[{"role": "user", "content": "放首晴天"}, {"role": "assistant", "content": "马上播放"}],
        ts=now_ts - 600,
    )
    store.record_engine_error("tts_engine", "voice timeout", context="song=晴天", ts=now_ts - 300)
    store.record_chat_rhythm("嗯", "好", is_awkward=True, ts=now_ts - 120)

    # 在 FeatureWishlist 中写入一条 status == "done" 且带 updated_at 的历史改进
    mem_dir = tmp_path / "data" / "memory"
    mem_dir.mkdir(parents=True, exist_ok=True)
    wl_payload = {
        "version": 1,
        "items": [
            {
                "id": "wish_done_1",
                "title": "优化切歌气泡避让",
                "norm_title": "优化切歌气泡避让",
                "reason": "避免遮挡字幕",
                "category": "field_feedback",
                "status": "done",
                "votes": 2,
                "priority": "P2",
                "evidence": ["历史吐槽"],
                "first_seen": change_ts - 86400,
                "last_seen": change_ts,
                "updated_at": change_ts,
            }
        ],
    }
    (mem_dir / "feature_wishlist.json").write_text(
        json.dumps(wl_payload, ensure_ascii=False), encoding="utf-8"
    )

    res = run_self_checkup(str(tmp_path), date_str="2026-12-24", now=now_ts)
    md = res["markdown"]
    assert "## 今日真实翻车现场" in md
    assert "切歌时气泡挡住字幕了" in md
    assert "## 改后实战效果对比（Before vs After）" in md
    assert "优化切歌气泡避让" in md
    assert len(res["before_after"]) == 1

    # 成长日志已推送该报告
    chats = json.loads((tmp_path / "data" / "chat" / "chats.json").read_text(encoding="utf-8"))
    journal = next(s for s in chats["sessions"] if s["id"] == GROWTH_SESSION_ID)
    assert any("## 今日真实翻车现场" in m.get("content", "") for m in journal["messages"])

    # 勾选第 1 项（用户槽点）导出开发任务卡，应自带复现现场上下文
    export_res = apply_checkup_selections_and_export(
        str(tmp_path),
        reply_text="选 1",
        scan_archives=False,
        out_dir=str(tmp_path / "cards"),
    )
    assert len(export_res["exported_cards"]) == 1
    card_text = Path(export_res["exported_cards"][0]).read_text(encoding="utf-8")
    assert "放首晴天" in card_text


def test_companion_tick_and_rhythm_hook_record_telemetry(tmp_path: Path) -> None:
    said: list[tuple[str, bool]] = []

    class _FakeBridge:
        def __init__(self) -> None:
            self.reactions: list[bool] = []

        def evaluate_proactive_tick(self, _signals):
            return [{"capability": "topic_rescue", "message": "要不要听首歌放松一下？"}]

        def record_user_reaction(self, engaged: bool) -> None:
            self.reactions.append(engaged)

    host = SimpleNamespace(
        _app_runtime={"APP_DIR": str(tmp_path), "time": time, "logging": logging},
        _companion_bridge=_FakeBridge(),
        cfg={},
        chat_paused=False,
        chat_window=SimpleNamespace(messages=[], quick_chips_bar=None),
        _pro_last_info={},
        _pro_state=SimpleNamespace(ignored_streak=0),
        _in_dnd=lambda: False,
        _on_proactive_say=lambda msg, welcome: said.append((msg, welcome)),
    )

    assert run_companion_tick(host, {}) is True
    assert len(said) == 1

    notify_companion_reaction(host, True)
    assert host._companion_bridge.reactions == [True]

    _record_field_rhythm_bg(str(tmp_path), "嗯", "好吧")

    store = FieldFeedbackStore(str(tmp_path))
    events = store.load_events()
    pro_events = [e for e in events if e["type"] == "proactive_outcome"]
    assert [e["outcome"] for e in pro_events] == ["shown", "clicked"]
    assert pro_events[0]["cap_name"] == "topic_rescue"
    assert pro_events[1]["cap_name"] == "topic_rescue"

    rhythm_events = [e for e in events if e["type"] == "chat_rhythm"]
    assert len(rhythm_events) == 1
    assert rhythm_events[0]["is_awkward"] is True
