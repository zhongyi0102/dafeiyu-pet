# -*- coding: utf-8 -*-
"""跨会话搜索、会话导出、记忆筛选、语音缓存瘦身与健康体检单元测试。"""


def test_cross_session_search_and_export():
    """验证跨会话搜索标题/正文/语音原文，以及 Markdown 与 TXT 导出格式。"""
    from petcore import chat_search_export as CSE

    sessions = [
        {
            "id": "s1",
            "title": "周末去吃火锅",
            "updated": "2026-12-09 18:00",
            "messages": [
                {"role": "user", "content": "晚上吃重庆老火锅吧", "ts": 1796800000},
                {"role": "assistant", "content": "好呀，微辣就行！", "ts": 1796800010},
            ],
        },
        {
            "id": "s2",
            "title": "点歌记录",
            "updated": "2026-12-09 19:00",
            "messages": [
                {"role": "assistant", "content": "🎵 茶汤", "voice": "a.wav", "voice_text": "山上的茶汤真香"},
            ],
        },
    ]

    # 1) 空搜索返回全部
    assert len(CSE.search_sessions(sessions, "")) == 2
    # 2) 按标题命中
    r1 = CSE.search_sessions(sessions, "火锅")
    assert len(r1) == 1 and r1[0][0]["id"] == "s1" and "标题命中" in r1[0][1]
    # 3) 按语音原文命中
    r2 = CSE.search_sessions(sessions, "茶汤真香")
    assert len(r2) == 1 and r2[0][0]["id"] == "s2" and "茶汤真香" in r2[0][1]

    # 4) Markdown / TXT 导出与安全文件名
    md = CSE.export_session_markdown(sessions[0], pet_name="大肥鱼")
    assert "# 周末去吃火锅" in md and "晚上吃重庆老火锅吧" in md and "### 大肥鱼" in md
    txt = CSE.export_session_txt(sessions[1], pet_name="大肥鱼")
    assert "=== 点歌记录 ===" in txt and "山上的茶汤真香" in txt
    assert CSE.safe_export_filename('a/b:c*?"<>|', "md") == "a_b_c.md"


def test_filter_memories_by_kind_and_query():
    """验证长期记忆按分类（全部/核心/手动/自动）与关键词精确筛选。"""
    from petcore.chat_search_export import filter_memories

    items = [
        {"id": 1, "text": "喜欢喝珍珠奶茶", "source": "manual", "pinned": True},
        {"id": 2, "text": "住在重庆", "source": "manual", "pinned": False},
        {"id": 3, "text": "最近在写 Python 桌宠", "source": "auto", "pinned": False},
    ]
    assert len(filter_memories(items, "", "all")) == 3
    assert [m["id"] for m in filter_memories(items, "", "pinned")] == [1]
    assert [m["id"] for m in filter_memories(items, "", "manual")] == [2]
    assert [m["id"] for m in filter_memories(items, "", "auto")] == [3]
    assert [m["id"] for m in filter_memories(items, "python", "all")] == [3]
    assert [m["id"] for m in filter_memories(items, "重庆", "auto")] == []


def test_prune_voice_cache_and_health_check(tmp_path):
    """验证语音缓存按过期/上限瘦身（不删受保护与新文件）及健康体检输出脱敏。"""
    import os
    from types import SimpleNamespace
    from petcore import health_check as HC

    cdir = tmp_path / "cache"
    cdir.mkdir()
    now = 2_000_000_000.0

    f_old = cdir / "old.wav"
    f_prot = cdir / "prot.wav"
    f_fresh = cdir / "fresh.wav"
    for f in (f_old, f_prot, f_fresh):
        f.write_bytes(b"0" * 4096)
    os.utime(f_old, (now - 40 * 86400, now - 40 * 86400))
    os.utime(f_prot, (now - 40 * 86400, now - 40 * 86400))
    os.utime(f_fresh, (now - 60, now - 60))

    res = HC.prune_voice_cache(
        str(cdir), max_files=10, max_mb=10.0, max_age_days=30,
        protected_paths=[str(f_prot)], now_ts=now,
    )
    assert res["removed"] == 1
    assert not f_old.exists()
    assert f_prot.exists() and f_fresh.exists()

    fake_app = SimpleNamespace(
        cfg={"vision_active_model": "glm-4.6v", "vision_api_key": "secret-k", "city": "重庆"},
        _chat_cfg=lambda: ("http://api", "secret-chat-key", "glm-5.3"),
        voice_cfg=lambda: {"enabled": True, "engine": "yin1", "gpt_url": "http://127.0.0.1:9882"},
        _ocr_service=SimpleNamespace(enabled=True, ready=True, phase="ready"),
        state=SimpleNamespace(data=lambda k: {"snapshot": {"description": "晴", "temperature": 20}} if k == "weather" else {}),
    )
    items = HC.run_health_checks(fake_app)
    report = HC.format_health_report(items)
    assert len(items) == 6
    assert "secret-k" not in report and "secret-chat-key" not in report
    assert "🟢 聊天模型" in report and "🟢 视觉看屏" in report and "🟢 天气定位" in report
