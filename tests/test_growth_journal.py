"""GrowthJournal 单元测试（完全隔离在 tmp_path）。"""

from __future__ import annotations

import json
import os

from petcore.memory.growth_journal import (
    GROWTH_SESSION_ID,
    GROWTH_SESSION_TITLE,
    GrowthJournal,
    _redact_text,
)


def _read_chats(app_dir: str) -> dict:
    path = os.path.join(app_dir, "data", "chat", "chats.json")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _seed_chats(app_dir: str, payload: dict) -> str:
    chat_dir = os.path.join(app_dir, "data", "chat")
    os.makedirs(chat_dir, exist_ok=True)
    path = os.path.join(chat_dir, "chats.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return path


def test_ensure_session_creates_when_missing(tmp_path):
    journal = GrowthJournal(str(tmp_path))
    sess = journal.ensure_session()

    assert sess["id"] == GROWTH_SESSION_ID
    assert sess["title"] == GROWTH_SESSION_TITLE
    data = _read_chats(str(tmp_path))
    assert data["current"] == ""
    assert len(data["sessions"]) == 1
    assert data["sessions"][0]["id"] == GROWTH_SESSION_ID


def test_ensure_session_reuses_and_preserves_current(tmp_path):
    _seed_chats(
        str(tmp_path),
        {
            "sessions": [
                {
                    "id": "user_chat_1",
                    "title": "日常聊天",
                    "messages": [{"role": "user", "content": "你好", "ts": 1798000000.0}],
                    "summary": "",
                    "summarized_upto": 0,
                    "mem_extracted_upto": 0,
                    "created": "2026-12-24 10:00:00",
                    "updated": "2026-12-24 10:00:00",
                }
            ],
            "current": "user_chat_1",
            "updated": "2026-12-24 10:00:00",
        },
    )
    journal = GrowthJournal(str(tmp_path))
    journal.ensure_session()
    journal.ensure_session()

    data = _read_chats(str(tmp_path))
    assert data["current"] == "user_chat_1"
    ids = [s["id"] for s in data["sessions"]]
    assert ids == ["user_chat_1", GROWTH_SESSION_ID]
    assert data["sessions"][0]["messages"][0]["content"] == "你好"


def test_post_message_appends_assistant_without_changing_current(tmp_path):
    _seed_chats(
        str(tmp_path),
        {
            "sessions": [
                {
                    "id": "active_win",
                    "title": "工作",
                    "messages": [],
                    "summary": "",
                    "summarized_upto": 0,
                    "mem_extracted_upto": 0,
                    "created": "2026-12-24 10:00:00",
                    "updated": "2026-12-24 10:00:00",
                }
            ],
            "current": "active_win",
            "updated": "2026-12-24 10:00:00",
        },
    )
    journal = GrowthJournal(str(tmp_path))
    msg = journal.post_message("今日复盘完成", kind="digest", ts=1798001234.5)

    assert msg["role"] == "assistant"
    assert msg["meta"] == {"kind": "digest"}
    assert msg["ts"] == 1798001234.5

    data = _read_chats(str(tmp_path))
    assert data["current"] == "active_win"
    growth = next(s for s in data["sessions"] if s["id"] == GROWTH_SESSION_ID)
    assert len(growth["messages"]) == 1
    assert growth["messages"][0]["content"] == "今日复盘完成"


def test_post_daily_digest_and_archive(tmp_path):
    journal = GrowthJournal(str(tmp_path))
    md = journal.post_daily_digest(
        new_habits=["晚间 11 点前放下手机"],
        pending_questions=[{"question": "是否需要开启番茄钟提醒？"}],
        wishlist_items=[{"title": "支持导出周报 PDF"}],
        date_str="2026-12-24",
    )

    assert "大肥鱼成长日报（2026-12-24）" in md
    assert "晚间 11 点前放下手机" in md
    assert "是否需要开启番茄钟提醒？" in md
    assert "- [ ] 支持导出周报 PDF" in md

    archive_path = tmp_path / "data" / "memory" / "growth" / "daily_2026-12-24.md"
    assert archive_path.exists()
    assert archive_path.read_text(encoding="utf-8") == md


def test_post_weekly_report_and_archive(tmp_path):
    journal = GrowthJournal(str(tmp_path))
    md = journal.post_weekly_report(
        active_habits=[{"name": "晨间喝水", "count": 5}],
        wishlist_items=[{"title": "增加语音播报", "done": False}, {"title": "主题切换", "done": True}],
        pacer_summary={"专注时长": "12h", "休息达标率": "85%"},
        week_label="2026-W52",
    )

    assert "大肥鱼成长周报（2026-W52）" in md
    assert "- [ ] 晨间喝水（本周 5 次）" in md
    assert "- [ ] 增加语音播报" in md
    assert "- [x] 主题切换" in md
    assert "专注时长：12h" in md

    archive_path = tmp_path / "data" / "memory" / "growth" / "weekly_2026-W52.md"
    assert archive_path.exists()
    assert archive_path.read_text(encoding="utf-8") == md


def test_redact_text_masks_sensitive_info():
    raw = (
        "key=sk-1234567890abcdef email=alice@example.com "
        "phone=13812345678 password=my_super_secret"
    )
    redacted = _redact_text(raw)

    assert "sk-1234567890abcdef" not in redacted
    assert "alice@example.com" not in redacted
    assert "13812345678" not in redacted
    assert "my_super_secret" not in redacted
    assert "[REDACTED_KEY]" in redacted
    assert "[REDACTED_EMAIL]" in redacted
    assert "[REDACTED_PHONE]" in redacted
    assert "password=[REDACTED]" in redacted


def test_post_fault_notice_redacts_and_never_raises(tmp_path):
    journal = GrowthJournal(str(tmp_path))
    notice = journal.post_fault_notice("pacer", "请求失败 token=secret_xyz987 sk-abcdef12345678")

    assert "pacer" in notice
    assert "secret_xyz987" not in notice
    assert "sk-abcdef12345678" not in notice

    data = _read_chats(str(tmp_path))
    growth = next(s for s in data["sessions"] if s["id"] == GROWTH_SESSION_ID)
    assert growth["messages"][-1]["meta"] == {"kind": "fault"}


def test_corrupted_chats_json_recovers_gracefully(tmp_path):
    chat_dir = tmp_path / "data" / "chat"
    chat_dir.mkdir(parents=True, exist_ok=True)
    (chat_dir / "chats.json").write_text("{broken json!!!", encoding="utf-8")

    journal = GrowthJournal(str(tmp_path))
    msg = journal.post_message("容错恢复测试", kind="digest")

    assert msg["content"] == "容错恢复测试"
    data = _read_chats(str(tmp_path))
    assert data["current"] == ""
    assert any(s["id"] == GROWTH_SESSION_ID for s in data["sessions"])


def test_digest_and_weekly_accept_habits_ledger_schema(tmp_path):
    journal = GrowthJournal(str(tmp_path))
    daily_md = journal.post_daily_digest(
        new_habits=[],
        pending_questions=[
            {
                "id": "hab_1",
                "rule": "晚上十点提醒早睡",
                "confirm_question": "以后我按「晚上十点提醒早睡」来相处，这样可以吗？",
            }
        ],
        wishlist_items=[],
        date_str="2026-12-24",
    )
    assert "以后我按「晚上十点提醒早睡」来相处，这样可以吗？" in daily_md
    assert "{'id':" not in daily_md

    weekly_md = journal.post_weekly_report(
        active_habits=[{"id": "hab_2", "rule": "回复尽量简短"}],
        wishlist_items=[],
        week_label="2026-W52",
    )
    assert "- [ ] 回复尽量简短" in weekly_md
    assert "{'id':" not in weekly_md
