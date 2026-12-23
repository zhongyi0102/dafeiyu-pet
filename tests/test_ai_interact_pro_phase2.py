# -*- coding: utf-8 -*-
"""test_ai_interact_pro_phase2.py — Phase 2（轻视觉时间线 + HUD 编号锚点）隔离测试。"""
from __future__ import annotations

from petcore.events import EVT_VISION_EVENT_LOGGED, PetEventBus
from petcore.vision.event_timeline import VisualEventTimeline
from petcore.vision.screen_hud import extract_hud_regions
from petcore.vision.ui_anchor import annotate_ui_anchors, resolve_anchor


def test_visual_timeline_privacy_short_circuit_and_bus_event(tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))

    bus = PetEventBus()
    logged_events = []
    bus.subscribe(EVT_VISION_EVENT_LOGGED, lambda ev: logged_events.append(ev))

    tl = VisualEventTimeline(str(tmp_path), daily_limit=200, event_bus=bus)
    t0 = 2000000.0

    # 隐私黑名单 100% 入口短路丢弃（密码管理器、银行、无痕浏览器、微信/QQ）
    assert tl.log_event("查看密码库", app_name="1Password.exe", now_ts=t0) is None
    assert tl.log_event("转账确认", window_title="招商银行个人网银", now_ts=t0 + 10) is None
    assert tl.log_event("私密浏览", window_title="Edge InPrivate 无痕窗口", now_ts=t0 + 20) is None
    assert tl.log_event("和朋友聊天", app_name="WeChat.exe", now_ts=t0 + 30) is None
    assert tl.log_event("群聊消息", app_name="QQ.exe", now_ts=t0 + 40) is None
    assert len(logged_events) == 0
    assert tl.recent_events(minutes=30, now_ts=t0 + 50) == []

    # 正常陪伴兴趣场景写入并发布事件
    e1 = tl.log_event("在看猫猫搞笑合集", app_name="Bilibili", now_ts=t0 + 100)
    e2 = tl.log_event("在听轻柔的钢琴曲", app_name="网易云音乐", now_ts=t0 + 300)
    assert e1 is not None and e1["category"] == "video"
    assert e2 is not None and e2["category"] == "music"
    assert len(logged_events) == 2

    ctx = tl.format_recent_context(minutes=30, limit=5, now_ts=t0 + 600)
    assert ctx.startswith("[recent_visual] ")
    assert "猫猫搞笑合集" in ctx
    assert "钢琴曲" in ctx

    # 超过 30 分钟窗口自动不可见
    assert tl.format_recent_context(minutes=30, limit=5, now_ts=t0 + 3600) == ""


def test_visual_timeline_daily_cap_200(tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))

    bus = PetEventBus()
    tl = VisualEventTimeline(str(tmp_path), daily_limit=200, event_bus=bus, persist=False)
    base_ts = 1700000000.0
    accepted = 0
    for i in range(215):
        res = tl.log_event(f"看了第 {i} 个风景图", app_name="PhotoViewer", now_ts=base_ts + i * 70)
        if res is not None:
            accepted += 1
    assert accepted == 200


def test_ui_anchor_deterministic_numbering_and_hud_compat():
    # 故意乱序输入，验证确定性阅读顺序编号（从上到下、从左到右）
    raw_detect = {
        "elements": [
            {"id": 9, "name": "发送", "box": [1600, 900, 1800, 980], "role": "按钮"},
            {"id": 3, "name": "搜索框", "box": [200, 40, 800, 100], "role": "输入框"},
            {"id": 1, "name": "播放", "box": [900, 45, 1020, 95], "role": "按钮"},
            {"id": 4, "name": "无效框", "box": [100, 100, 100, 100]},
        ]
    }
    res1 = annotate_ui_anchors(raw_detect, 1920, 1080)
    res2 = annotate_ui_anchors(list(reversed(raw_detect["elements"])), 1920, 1080)

    assert len(res1["anchors"]) == 3
    assert [a["label"] for a in res1["anchors"]] == ["搜索框", "播放", "发送"]
    assert [a["anchor_id"] for a in res1["anchors"]] == ["#1", "#2", "#3"]
    assert res1["anchors"] == res2["anchors"]

    # 校验 0..1000 归一化与 ScreenHighlightHud 标记兼容
    a2 = resolve_anchor(res1["anchors"], "#2")
    assert a2 is not None and a2["label"] == "播放"
    for coord in a2["norm_box"]:
        assert 0 <= coord <= 1000
    cleaned, regions = extract_hud_regions(f"点这里 {a2['hud_tag']} 就好啦")
    assert cleaned == "点这里 就好啦"
    assert len(regions) == 1
    assert regions[0]["label"] == "#2 播放"

    # 兼容 ground_element 输出格式
    grounded = {"found": True, "box": [100, 200, 300, 400], "label": "设置图标"}
    g_res = annotate_ui_anchors(grounded, 1000, 1000)
    assert len(g_res["anchors"]) == 1
    assert g_res["anchors"][0]["norm_box"] == [100, 200, 300, 400]
    assert resolve_anchor(g_res["anchors"], "设置")["anchor_id"] == "#1"
