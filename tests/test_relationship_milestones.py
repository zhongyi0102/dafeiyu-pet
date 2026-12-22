# -*- coding: utf-8 -*-
"""tests/test_relationship_milestones.py — 共同里程碑与默契梗单元测试。"""

import os

os.environ["DFY_TEST_MODE"] = "1"

from petcore.memory import relationship_milestones as rm  # noqa: E402


def test_first_met_ts_preserved_across_reloads_and_saves(tmp_path):
    t0 = 1_700_000_000.0
    s1 = rm.load_milestones(tmp_path, now=t0)
    assert s1["first_met_ts"] == t0
    assert os.path.isfile(rm.milestones_path(tmp_path))

    # 后续以不同时间戳重载，first_met_ts 保持不变
    s2 = rm.load_milestones(tmp_path, now=t0 + 99_999.0)
    assert s2["first_met_ts"] == t0

    # 即使调用方尝试改写 first_met_ts，save_milestones 也不应覆盖
    s2["first_met_ts"] = t0 + 500_000.0
    s2["total_calls"] = 3
    rm.save_milestones(tmp_path, s2)

    s3 = rm.load_milestones(tmp_path, now=t0 + 600_000.0)
    assert s3["first_met_ts"] == t0
    assert s3["total_calls"] == 3


def test_record_call_milestone_achievements(tmp_path):
    t0 = 1_700_000_000.0

    # 第 1 通电话（短通话 120s，非深夜）：只解锁首次语音通话
    u1 = rm.record_call_milestone(tmp_path, 120.0, is_night=False, now=t0)
    assert "第一次语音通话" in u1
    assert "第一次深夜通话" not in u1
    assert "刷新最长通话记录" not in u1

    # 第 2 通电话（深夜 200s，>=180 且比 120 多 80s >=30）：解锁深夜 + 最长记录
    u2 = rm.record_call_milestone(tmp_path, 200.0, is_night=True, now=t0 + 3600)
    assert "第一次语音通话" not in u2
    assert "第一次深夜通话" in u2
    assert "刷新最长通话记录" in u2

    # 第 3 通电话（深夜 220s，只比 200 多 20s <30）：不再重复解锁深夜，也不解锁最长记录
    u3 = rm.record_call_milestone(tmp_path, 220.0, is_night=True, now=t0 + 7200)
    assert u3 == []

    # 第 4 通电话（260s，比 220 多 40s >=30）：再次刷新最长记录
    u4 = rm.record_call_milestone(tmp_path, 260.0, is_night=False, now=t0 + 10800)
    assert u4 == ["刷新最长通话记录"]

    state = rm.load_milestones(tmp_path)
    assert state["total_calls"] == 4
    assert state["total_call_sec"] == 800.0
    assert state["longest_call_sec"] == 260.0
    assert state["first_late_night_ts"] == t0 + 3600


def test_add_inside_joke_dedup_truncate_and_cap(tmp_path):
    assert rm.add_inside_joke(tmp_path, "   ") is False
    assert rm.add_inside_joke(tmp_path, "凌晨三点煮泡面") is True
    # 标点/空白变体视为重复
    assert rm.add_inside_joke(tmp_path, "凌晨三点煮泡面！") is False

    long_phrase = "超长默契梗" * 20
    assert rm.add_inside_joke(tmp_path, long_phrase) is True

    # 写满超过 8 条，验证上限为 8
    for i in range(10):
        assert rm.add_inside_joke(tmp_path, f"第{i}个默契暗语") is True

    jokes = rm.load_milestones(tmp_path)["inside_jokes"]
    assert len(jokes) == 8
    assert all(len(j) <= 60 for j in jokes)
    assert jokes[-1] == "第9个默契暗语"


def test_days_together_and_anniversary_hint_fires_once(tmp_path):
    t0 = 1_700_000_000.0
    state = rm.load_milestones(tmp_path, now=t0)
    assert rm.days_together(state, now=t0) == 1
    assert rm.days_together(state, now=t0 - 100) == 1

    # 普通日且无称呼/无梗：返回空串不污染提示词
    day3 = t0 + 3 * 86400
    assert rm.days_together(state, now=day3) == 3
    assert rm.build_milestone_hint(tmp_path, now=day3, mark_celebrated=True) == ""

    # 第 7 天纪念日：mark_celebrated=False 时可预览但不标记
    day7 = t0 + 7 * 86400
    hint7_preview = rm.build_milestone_hint(tmp_path, now=day7, mark_celebrated=False)
    assert "第7天" in hint7_preview
    assert 7 not in rm.load_milestones(tmp_path)["celebrated_days"]

    # mark_celebrated=True 时触发一次并记录，再次调用不再重复
    hint7 = rm.build_milestone_hint(tmp_path, now=day7, mark_celebrated=True)
    assert "第7天" in hint7
    assert "\n" not in hint7
    assert len(hint7) <= 160
    assert 7 in rm.load_milestones(tmp_path)["celebrated_days"]
    assert rm.build_milestone_hint(tmp_path, now=day7, mark_celebrated=True) == ""

    # 第 30 天纪念日同样只触发一次
    day30 = t0 + 30 * 86400
    hint30 = rm.build_milestone_hint(tmp_path, now=day30, mark_celebrated=True)
    assert "第30天" in hint30
    assert rm.build_milestone_hint(tmp_path, now=day30, mark_celebrated=True) == ""


def test_set_nickname_and_compact_hint(tmp_path):
    t0 = 1_700_000_000.0
    rm.load_milestones(tmp_path, now=t0)

    updated = rm.set_nickname(tmp_path, "阿鱼", locked=True)
    assert updated["custom_nickname"] == "阿鱼"
    assert updated["nickname_locked"] is True

    rm.add_inside_joke(tmp_path, "键盘侠猫猫")
    rm.add_inside_joke(tmp_path, "咖啡续命协会")

    day12 = t0 + 12 * 86400
    hint = rm.build_milestone_hint(tmp_path, now=day12)
    assert "阿鱼" in hint
    assert "键盘侠猫猫" in hint
    assert "\n" not in hint
    assert len(hint) <= 160

    # 清空称呼后 nickname_locked 自动复位
    cleared = rm.set_nickname(tmp_path, "")
    assert cleared["custom_nickname"] == ""
    assert cleared["nickname_locked"] is False
