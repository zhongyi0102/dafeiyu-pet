# -*- coding: utf-8 -*-
"""tests/test_expression_stickers.py — 表情功能方案 B（满血伴侣版）隔离单元测试。"""
from __future__ import annotations

import os
import random
import shutil
import tempfile
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTDIR = os.path.join(tempfile.gettempdir(), "dfy-expression-stickers-test")
shutil.rmtree(TESTDIR, ignore_errors=True)
os.makedirs(TESTDIR, exist_ok=True)
os.environ["DFY_APP_DIR"] = TESTDIR
os.environ["DFY_BUNDLE_DIR"] = BASE
os.environ["DFY_TEST_MODE"] = "1"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from petcore import consts as _C  # noqa: E402

assert os.path.abspath(_C.APP_DIR) == os.path.abspath(TESTDIR), (
    f"测试隔离失败: APP_DIR={_C.APP_DIR} != {TESTDIR}"
)

from petcore.chat.sticker_gate import (  # noqa: E402
    PROB_CASUAL,
    PROB_SERIOUS,
    PROB_STRONG,
    classify_scene_probability,
    pick_reply_sticker,
    reset_gate_state,
)
from petcore.chat.sticker_vault import (  # noqa: E402
    get_custom_sticker,
    import_custom_sticker,
    list_custom_stickers,
    list_recent_stickers,
    record_recent,
    search_vault_stickers,
    steal_and_tag_sticker_async,
    steal_and_tag_sticker_sync,
)
from petcore.chat.stickers_manifest import (  # noqa: E402
    BUILTIN_STICKERS,
    get_builtin_sticker,
    list_builtin_stickers,
    resolve_builtin_frames,
    scan_anim_frames,
)

# 1x1 合法透明 PNG 字节（用于测试导入与渲染，不碰真实数据）
_PNG_1X1 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc`\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _make_png(path: str, extra: bytes = b"") -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(_PNG_1X1 + extra)
    return path


def test_manifest_catalog_and_frame_scan():
    items = list_builtin_stickers()
    assert 25 <= len(items) <= 30
    assert len(items) == len(BUILTIN_STICKERS)

    # 校验字段完整与旧短 key 别名兼容
    for it in items:
        for k in ("id", "anim_dir", "caption", "emo_group", "tags", "fps", "weight", "cooldown_turns"):
            assert k in it
    assert get_builtin_sticker("sleepy")["id"] == "idle_sleep"
    assert get_builtin_sticker("happy")["id"] == "idle_bubble"

    # 自定义 assets_dir 扫描与排序
    fake_assets = os.path.join(TESTDIR, "fake_anim")
    _make_png(os.path.join(fake_assets, "happy_jump", "002.png"))
    _make_png(os.path.join(fake_assets, "happy_jump", "001.png"))
    frames = scan_anim_frames("happy_jump", assets_dir=fake_assets)
    assert [os.path.basename(p) for p in frames] == ["001.png", "002.png"]

    # 真实素材目录至少核心动作都有帧
    real_frames = resolve_builtin_frames("happy_jump", max_frames=16)
    assert 1 <= len(real_frames) <= 16


def test_vault_import_dedup_recent_and_steal_tagging():
    app_dir = os.path.join(TESTDIR, "vault_case")
    shutil.rmtree(app_dir, ignore_errors=True)
    src1 = _make_png(os.path.join(TESTDIR, "src", "milktea_happy.png"), b"1")
    src2 = _make_png(os.path.join(TESTDIR, "src", "cat_hug.png"), b"2")

    r1 = import_custom_sticker(app_dir, src1, caption="奶茶贴贴", emo_group="cozy", tags=["奶茶", "开心"])
    r1_dup = import_custom_sticker(app_dir, src1, caption="重复导入")
    assert r1["id"] == r1_dup["id"]
    assert os.path.isfile(r1["file_path"])
    assert len(list_custom_stickers(app_dir)) == 1

    # 偷图打标（注入 mock vlm_caller）
    def _mock_vlm(_path, _cfg):
        return {
            "caption": "小猫抱抱",
            "emo_group": "affection",
            "tags": ["小猫", "抱抱", "治愈"],
            "description": "一只软萌小猫张开双手求抱抱",
        }

    stolen = steal_and_tag_sticker_sync(app_dir, src2, cfg={}, vlm_caller=_mock_vlm)
    assert stolen is not None
    assert stolen["caption"] == "小猫抱抱"
    assert stolen["emo_group"] == "affection"
    assert "抱抱" in stolen["tags"]

    # 无 VLM / 测试模式零报错降级启发式打标
    src3 = _make_png(os.path.join(TESTDIR, "src", "sleepy_dog.png"), b"3")
    done_holder = []
    th = steal_and_tag_sticker_async(app_dir, src3, cfg={}, on_done=done_holder.append)
    th.join(timeout=5.0)
    assert done_holder and done_holder[0] is not None
    assert done_holder[0]["emo_group"] == "sleepy"
    assert get_custom_sticker(app_dir, done_holder[0]["id"]) is not None

    # 最近使用与语义检索
    record_recent(app_dir, "happy_jump", used_at=100.0)
    record_recent(app_dir, stolen["id"], used_at=200.0)
    recents = list_recent_stickers(app_dir)
    assert recents[0]["sticker_id"] == stolen["id"]
    assert recents[1]["sticker_id"] == "happy_jump"

    hits = search_vault_stickers(app_dir, emo_group="affection", text="想抱抱小猫")
    assert hits and hits[0]["id"] == stolen["id"]


def test_sticker_gate_four_guards():
    reset_gate_state()
    app_dir = os.path.join(TESTDIR, "gate_case")
    shutil.rmtree(app_dir, ignore_errors=True)

    # 1. 严肃报错排查 / 代码 / 长篇安慰 -> 0% 概率
    prob_err, _ = classify_scene_probability("帮我看下这个 Traceback", "这是 KeyError 报错，需要检查字段")
    assert prob_err == PROB_SERIOUS
    assert pick_reply_sticker("报错了", "```python\nraise ValueError()\n```", session_id="s_err", force_prob=1.0) is None

    # 2. 场景概率区分：强情绪 60% vs 普通闲聊 20%
    p_strong, is_strong = classify_scene_probability("晚安啦大肥鱼", "晚安好梦呀", emotion="sleepy")
    assert p_strong == PROB_STRONG and is_strong is True
    p_casual, is_strong2 = classify_scene_probability("今天路过公园", "风还挺舒服的", emotion="")
    assert p_casual == PROB_CASUAL and is_strong2 is False

    # 3. 冷却间隔：普通闲聊连续第 2 轮且时间 < 45s 被拦截，第 3 轮放行
    t0 = 1000.0
    rng = random.Random(7)
    s1 = pick_reply_sticker("路过公园", "风吹着好舒服", session_id="s_cool", now=t0, rng=rng, force_prob=1.0)
    assert s1 is not None
    s2 = pick_reply_sticker("继续散步", "慢慢走挺好的", session_id="s_cool", now=t0 + 10.0, rng=rng, force_prob=1.0)
    assert s2 is None
    s3 = pick_reply_sticker("回到家啦", "歇一会儿吧", session_id="s_cool", now=t0 + 15.0, rng=rng, force_prob=1.0)
    assert s3 is not None

    # 强情绪可缩至 1 轮冷却
    s4 = pick_reply_sticker("好开心呀！", "太棒啦！", emotion="happy", session_id="s_cool", now=t0 + 20.0, rng=rng, force_prob=1.0)
    assert s4 is not None

    # 4. 去重窗口：连续 5 次触发 id 互不重复
    reset_gate_state("s_dedup")
    seen_ids = []
    cur_t = 2000.0
    for i in range(5):
        cur_t += 60.0
        st = pick_reply_sticker(
            f"今天好开心 {i}", "太棒啦哈哈", emotion="happy",
            session_id="s_dedup", now=cur_t, rng=random.Random(i + 1), force_prob=1.0,
        )
        assert st is not None
        seen_ids.append(st["id"])
    assert len(set(seen_ids)) == 5

    # 5. 关键词精准命中（火锅）
    reset_gate_state("s_kw")
    hotpot_hits = 0
    for i in range(6):
        reset_gate_state("s_kw")
        st = pick_reply_sticker(
            "今晚去吃火锅和涮肉！", "火锅太香啦", session_id="s_kw",
            now=time.time(), rng=random.Random(i), force_prob=1.0,
        )
        if st and st["id"] == "eat_hotpot":
            hotpot_hits += 1
    assert hotpot_hits >= 1
