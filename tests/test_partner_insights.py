# -*- coding: utf-8 -*-
"""tests/test_partner_insights.py — 「她眼里的你」透明伴侣档案单元测试。"""

from __future__ import annotations

import os
import sys
import types

os.environ["DFY_TEST_MODE"] = "1"

from petcore.memory import care_threads, user_portrait  # noqa: E402
from petcore.settings import partner_insights as pi  # noqa: E402


def test_format_insights_snapshot_empty_dir(tmp_path):
    """空目录时返回完整规范结构且优雅降级。"""
    snap = pi.format_insights_snapshot(str(tmp_path))

    assert set(snap.keys()) == {"portrait_text", "threads", "milestone_text"}
    for label in ("作息节奏", "安抚偏好", "近期主线", "喜好与雷区"):
        assert label in snap["portrait_text"]
    assert snap["threads"] == []
    assert "累计通话" in snap["milestone_text"]
    assert "专属称呼" in snap["milestone_text"]


def test_format_insights_snapshot_populated_portrait_and_threads(tmp_path):
    """填充画像与惦记清单后，仅返回 open 线程并正确汇总 4 维度。"""
    app_dir = str(tmp_path)
    user_portrait.observe_portrait(
        app_dir,
        [
            {"dim": "routine", "text": "常在凌晨一点后睡觉"},
            {"dim": "comfort_style", "text": "累了喜欢安静陪着"},
            {"dim": "current_focus", "text": "准备下周项目评审"},
            {"dim": "likes_dislikes", "text": "喜欢冰美式，讨厌被催"},
        ],
        force=True,
    )
    care_threads.save_threads(
        app_dir,
        [
            {
                "id": "t-open-1",
                "topic": "明天下午面试",
                "category": "work",
                "status": "open",
                "created_ts": 100.0,
                "due_after_ts": 200.0,
                "expires_ts": 900.0,
                "asked_ts": 0.0,
            },
            {
                "id": "t-asked-1",
                "topic": "已经问过的感冒",
                "category": "health",
                "status": "asked",
                "created_ts": 100.0,
                "due_after_ts": 200.0,
                "expires_ts": 900.0,
                "asked_ts": 250.0,
            },
            {
                "id": "t-res-1",
                "topic": "已经解决的体检",
                "category": "event",
                "status": "resolved",
                "created_ts": 100.0,
                "due_after_ts": 200.0,
                "expires_ts": 900.0,
                "asked_ts": 0.0,
            },
        ],
    )

    snap = pi.format_insights_snapshot(app_dir)
    assert "常在凌晨一点后睡觉" in snap["portrait_text"]
    assert "累了喜欢安静陪着" in snap["portrait_text"]
    assert "准备下周项目评审" in snap["portrait_text"]
    assert "喜欢冰美式，讨厌被催" in snap["portrait_text"]
    assert snap["threads"] == [
        {"id": "t-open-1", "topic": "明天下午面试", "category": "work"}
    ]


def test_format_insights_snapshot_with_milestones_module(tmp_path, monkeypatch):
    """relationship_milestones 可用时，共同刻度正确展示天数/通话/称呼。"""
    fake_mod = types.ModuleType("petcore.memory.relationship_milestones")
    fake_mod.load_milestones = lambda _dir: {
        "days_together": 42,
        "total_calls": 15,
        "longest_call_sec": 1860,
        "custom_nickname": "阿鱼",
    }
    monkeypatch.setitem(sys.modules, "petcore.memory.relationship_milestones", fake_mod)

    snap = pi.format_insights_snapshot(str(tmp_path))
    assert "相伴 42 天" in snap["milestone_text"]
    assert "累计通话：15 次" in snap["milestone_text"]
    assert "最长通话：31 分钟" in snap["milestone_text"]
    assert "专属称呼：阿鱼" in snap["milestone_text"]


def test_rollback_portrait_updates_snapshot(tmp_path):
    """回滚一条懂你档案后，快照立即反映上一版本。"""
    app_dir = str(tmp_path)
    user_portrait.observe_portrait(
        app_dir, [{"dim": "routine", "text": "早上八点起床"}], force=True
    )
    user_portrait.observe_portrait(
        app_dir, [{"dim": "likes_dislikes", "text": "爱喝乌龙茶"}], force=True
    )

    before = pi.format_insights_snapshot(app_dir)
    assert "早上八点起床" in before["portrait_text"]
    assert "爱喝乌龙茶" in before["portrait_text"]

    assert user_portrait.rollback_portrait(app_dir) is True
    after = pi.format_insights_snapshot(app_dir)
    assert "早上八点起床" in after["portrait_text"]
    assert "爱喝乌龙茶" not in after["portrait_text"]


def test_resolve_thread_updates_snapshot(tmp_path):
    """划掉首条 open 惦记事项后，快照仅保留剩余 open 项。"""
    app_dir = str(tmp_path)
    care_threads.save_threads(
        app_dir,
        [
            {
                "id": "t1",
                "topic": "有点感冒发烧",
                "category": "health",
                "status": "open",
                "created_ts": 100.0,
                "due_after_ts": 200.0,
                "expires_ts": 900.0,
                "asked_ts": 0.0,
            },
            {
                "id": "t2",
                "topic": "周五交方案",
                "category": "work",
                "status": "open",
                "created_ts": 101.0,
                "due_after_ts": 200.0,
                "expires_ts": 900.0,
                "asked_ts": 0.0,
            },
        ],
    )

    before = pi.format_insights_snapshot(app_dir)
    assert [t["id"] for t in before["threads"]] == ["t1", "t2"]

    assert care_threads.resolve_thread(app_dir, before["threads"][0]["id"]) is True
    after = pi.format_insights_snapshot(app_dir)
    assert [t["id"] for t in after["threads"]] == ["t2"]


class _FakeSignal:
    def __init__(self):
        self._slots = []

    def connect(self, fn):
        self._slots.append(fn)

    def emit(self):
        for fn in list(self._slots):
            fn()


class _FakeWidget:
    def __init__(self, *args, **kwargs):
        self._text = str(args[0]) if args else ""
        self.clicked = _FakeSignal()
        self.read_only = False

    def setContentsMargins(self, *args):
        pass

    def setSpacing(self, *args):
        pass

    def setWordWrap(self, *args):
        pass

    def setStyleSheet(self, *args):
        pass

    def setReadOnly(self, val):
        self.read_only = bool(val)

    def setFixedHeight(self, *args):
        pass

    def setFixedWidth(self, *args):
        pass

    def addWidget(self, *args):
        pass

    def addStretch(self, *args):
        pass

    def body_add(self, *args):
        pass

    def setText(self, text):
        self._text = str(text)

    def setPlainText(self, text):
        self._text = str(text)

    def text(self):
        return self._text

    def toPlainText(self):
        return self._text


def test_build_partner_insights_section_actions(tmp_path, monkeypatch):
    """使用轻量 stub 验证 UI 构建及回滚/划掉/导出/刷新按钮行为。"""
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    app_dir = str(tmp_path)
    user_portrait.observe_portrait(
        app_dir, [{"dim": "routine", "text": "午休半小时"}], force=True
    )
    care_threads.save_threads(
        app_dir,
        [
            {
                "id": "th-1",
                "topic": "准备答辩",
                "category": "work",
                "status": "open",
                "created_ts": 100.0,
                "due_after_ts": 200.0,
                "expires_ts": 900.0,
                "asked_ts": 0.0,
            }
        ],
    )

    captured_groups: list[tuple[str, str]] = []
    statuses: list[tuple[str, str]] = []

    class _FakePage:
        _settings_runtime = {
            "APP_DIR": app_dir,
            "QWidget": _FakeWidget,
            "QVBoxLayout": _FakeWidget,
            "QHBoxLayout": _FakeWidget,
            "QLabel": _FakeWidget,
            "QTextEdit": _FakeWidget,
            "QPushButton": _FakeWidget,
        }

        def _pt_group(self, _lay, title, desc):
            captured_groups.append((title, desc))
            return _FakeWidget()

        def _set_status(self, msg, color):
            statuses.append((msg, color))

    page = _FakePage()
    pi.build_partner_insights_section(page, _FakeWidget())

    assert captured_groups[0][0] == "⑤ 她眼里的你（透明档案 · 可随时纠偏）"
    assert page._pt_ins_portrait.read_only is True
    assert "午休半小时" in page._pt_ins_portrait.toPlainText()
    assert "准备答辩" in page._pt_ins_threads.toPlainText()

    # 回滚一条
    page._pt_ins_rb_btn.clicked.emit()
    assert "午休半小时" not in page._pt_ins_portrait.toPlainText()

    # 划掉首条
    page._pt_ins_resolve_btn.clicked.emit()
    assert "暂时没有正在惦记的事" in page._pt_ins_threads.toPlainText()

    # 导出（测试模式下不弹窗）
    page._pt_ins_export_btn.clicked.emit()
    assert any("测试模式" in msg for msg, _ in statuses)

    # 刷新
    page._pt_ins_refresh_btn.clicked.emit()
    assert statuses[-1][0] == "档案已刷新"
