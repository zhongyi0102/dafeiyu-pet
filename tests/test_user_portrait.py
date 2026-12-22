# -*- coding: utf-8 -*-
"""tests/test_user_portrait.py — 活的主人画像（A18）单元测试。"""

import os

os.environ["DFY_TEST_MODE"] = "1"

from petcore.memory import user_portrait as up


def test_first_observation_pending_second_promotes(tmp_path):
    app_dir = str(tmp_path)
    obs1 = [{"dim": "routine", "text": "经常凌晨一点后才睡"}]
    adopted1, st1 = up.observe_portrait(app_dir, obs1)

    assert adopted1 == []
    assert st1["dimensions"]["routine"] == []
    assert any(k.startswith("routine:") for k in st1["seen"])
    assert st1["history"] == []

    # 标点/空白差异归一化后应视为同一观察并晋升
    obs2 = [{"dim": "routine", "text": "经常凌晨一点后才睡。"}]
    adopted2, st2 = up.observe_portrait(app_dir, obs2)

    assert len(adopted2) == 1
    assert adopted2[0]["dim"] == "routine"
    assert st2["dimensions"]["routine"] == ["经常凌晨一点后才睡。"]
    assert len(st2["history"]) == 1

    # 持久化和去重：第 3 次不重复加入
    adopted3, st3 = up.observe_portrait(app_dir, obs1)
    assert adopted3 == []
    assert len(st3["dimensions"]["routine"]) == 1


def test_force_promotes_immediately_and_clips_items(tmp_path):
    app_dir = str(tmp_path)
    long_text = "喜欢被轻声安慰" + "很" * 80
    adopted, state = up.observe_portrait(
        app_dir,
        [{"dim": "comfort_style", "text": long_text}],
        force=True,
    )

    assert len(adopted) == 1
    assert len(adopted[0]["text"]) == up.MAX_ITEM_CHARS
    assert state["dimensions"]["comfort_style"] == [long_text[: up.MAX_ITEM_CHARS]]

    # 超过 MAX_ITEMS_PER_DIM 时只保留最新的 3 条
    for idx in range(4):
        up.observe_portrait(
            app_dir,
            [{"dim": "current_focus", "text": f"主线任务编号{idx}"}],
            force=True,
        )
    loaded = up.load_portrait(app_dir)
    assert loaded["dimensions"]["current_focus"] == [
        "主线任务编号1",
        "主线任务编号2",
        "主线任务编号3",
    ]


def test_invalid_dimension_and_short_text_ignored(tmp_path):
    app_dir = str(tmp_path)
    adopted, state = up.observe_portrait(
        app_dir,
        [
            {"dim": "unknown_dim", "text": "会被忽略"},
            {"dim": "routine", "text": "a"},
            {"dim": "likes_dislikes", "text": "   "},
            "not-a-dict",
        ],
        force=True,
    )

    assert adopted == []
    assert all(state["dimensions"][d] == [] for d in up.DIMENSIONS)
    assert state["seen"] == {}


def test_rollback_restores_prior_state_and_history_cap(tmp_path):
    app_dir = str(tmp_path)
    assert up.rollback_portrait(app_dir) is False

    up.observe_portrait(
        app_dir,
        [{"dim": "likes_dislikes", "text": "喜欢喝冰美式"}],
        force=True,
    )
    up.observe_portrait(
        app_dir,
        [{"dim": "current_focus", "text": "准备年底项目上线"}],
        force=True,
    )

    assert up.rollback_portrait(app_dir, steps=1) is True
    after_one = up.load_portrait(app_dir)
    assert after_one["dimensions"]["likes_dislikes"] == ["喜欢喝冰美式"]
    assert after_one["dimensions"]["current_focus"] == []

    assert up.rollback_portrait(app_dir, steps=1) is True
    after_two = up.load_portrait(app_dir)
    assert after_two["dimensions"]["likes_dislikes"] == []
    assert up.rollback_portrait(app_dir, steps=1) is False

    # 历史快照上限 MAX_HISTORY = 12
    for idx in range(15):
        up.observe_portrait(
            app_dir,
            [{"dim": "routine", "text": f"习惯记录第{idx}号"}],
            force=True,
        )
    st = up.load_portrait(app_dir)
    assert len(st["history"]) == up.MAX_HISTORY


def test_parse_portrait_reply_variants():
    fenced = (
        "好的，提取如下：\n"
        "```json\n"
        '[{"dim": "routine", "text": "习惯早起跑步"},'
        ' {"dim": "bad_dim", "text": "无效维度"},'
        ' {"dim": "likes_dislikes", "text": "讨厌被催促"}]\n'
        "```"
    )
    parsed = up.parse_portrait_reply(fenced)
    assert parsed == [
        {"dim": "routine", "text": "习惯早起跑步"},
        {"dim": "likes_dislikes", "text": "讨厌被催促"},
    ]

    malformed = (
        "以下是我注意到的：\n"
        "- [comfort_style]: 累了喜欢安静陪着\n"
        "2. current_focus：冲刺毕业论文\n"
        "- unknown：忽略我\n"
        "随便一句废话\n"
    )
    parsed_lines = up.parse_portrait_reply(malformed)
    assert parsed_lines == [
        {"dim": "comfort_style", "text": "累了喜欢安静陪着"},
        {"dim": "current_focus", "text": "冲刺毕业论文"},
    ]

    assert up.parse_portrait_reply("NONE") == []
    assert up.parse_portrait_reply("[]") == []
    assert up.parse_portrait_reply("") == []


def test_build_prompt_and_render_portrait_context(tmp_path):
    app_dir = str(tmp_path)
    # 空画像返回空串
    assert up.render_portrait_context(app_dir) == ""

    up.observe_portrait(
        app_dir,
        [
            {"dim": "routine", "text": "工作日经常加班到深夜十一点"},
            {"dim": "comfort_style", "text": "心情低落时更希望安静陪着而不是讲道理"},
            {"dim": "current_focus", "text": "正在推进语音通话陪伴能力重构"},
            {"dim": "likes_dislikes", "text": "喜欢喝热拿铁，讨厌反复被催进度"},
        ],
        force=True,
    )

    full_ctx = up.render_portrait_context(app_dir, max_chars=240)
    assert full_ctx.startswith("[主人画像]")
    assert "作息与生活节奏" in full_ctx
    assert len(full_ctx) <= 240

    tight_ctx = up.render_portrait_context(app_dir, max_chars=50)
    assert tight_ctx != ""
    assert len(tight_ctx) <= 50

    prompt = up.build_portrait_extract_prompt(
        ["主人：最近天天加班到十一点", "我：注意休息呀"],
        existing_portrait=up.load_portrait(app_dir),
    )
    assert "routine" in prompt
    assert "已有画像" in prompt
    assert "最近天天加班到十一点" in prompt


def test_portrait_path_uses_tmp_dir(tmp_path):
    p = up.portrait_path(str(tmp_path))
    assert p == os.path.join(str(tmp_path), "data", "memory", "user_portrait.json")
