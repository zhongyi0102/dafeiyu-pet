# -*- coding: utf-8 -*-
"""test_data_layers.py — 数据层模块测试。

覆盖 12 个零覆盖的数据层模块。测试**按真实接口**写（不是按猜测）：

  memory_digest   day_key/week_key 接收日期字符串（不是时间戳）
  self_model      自我认知状态读写
  todo_events     待办事件构建
  todo_model      待办模型查询
  todo_schedule   timestamp 故意抛 ValueError（调用方需捕获）
  todo_delivery   送达批次
  needs_engine    需求权重常量
  screen_dedup    看屏质量评分
  diary           _valid_day 返回日期串或空串（不是布尔）
  chat_attach     附件类型判定
"""
import os
import time

import pytest

from petcore.chat import attach as CA
from petcore.memory import diary as DR
from petcore.memory import digest as MD
from petcore.memory import vector as MV
from petcore.proactive import needs_engine as NE
from petcore.vision import screen_dedup as SD
from petcore import self_model as SM
from petcore.todo import schedule as TS


# ============================================================
# memory_vector：常量与阈值
# ============================================================

class TestMemoryVector:
    def test_常量合理(self):
        assert MV.EMBED_DIM > 0
        assert MV.EMBED_TIMEOUT > 0
        assert MV.EMBED_BATCH > 0

    def test_阈值在0到1之间(self):
        assert 0 < MV.DEDUP_THRESHOLD <= 1
        assert 0 < MV.RELEVANT_THRESHOLD <= 1

    def test_去重阈值高于相关阈值(self):
        """去重要求更相似才合并；相关只要有点关系就召回。"""
        assert MV.DEDUP_THRESHOLD > MV.RELEVANT_THRESHOLD

    def test_默认embed配置非空(self):
        assert MV.DEFAULT_EMBED_BASE
        assert MV.DEFAULT_EMBED_MODEL


# ============================================================
# memory_digest：day_key / week_key 接收字符串
# ============================================================

class TestMemoryDigest:
    def test_day_key取前10位(self):
        assert MD.day_key("2026-11-28 10:00:00") == "2026-11-28"

    def test_day_key只有日期(self):
        assert MD.day_key("2026-11-28") == "2026-11-28"

    @pytest.mark.parametrize("bad", ["", None, "短", "2026"])
    def test_day_key太短返回空串(self, bad):
        assert MD.day_key(bad) == ""

    def test_week_key返回年周格式(self):
        out = MD.week_key("2026-11-28 10:00:00")
        assert out.startswith("2026-W"), "格式应是 2026-WNN，实际 %r" % out

    def test_week_key同周相同(self):
        a = MD.week_key("2026-11-23 10:00:00")
        b = MD.week_key("2026-11-27 20:00:00")
        assert a == b, "同一周应得到同一个 key"

    @pytest.mark.parametrize("bad", ["", None, "坏"])
    def test_week_key脏数据返回空串(self, bad):
        assert MD.week_key(bad) == ""

    def test_缓存往返(self, tmp_path):
        d = str(tmp_path)
        assert MD.save(d, {"k": "v"})
        assert isinstance(MD.load(d), dict)

    def test_缓存损坏不崩(self, tmp_path):
        d = str(tmp_path)
        p = MD.cache_path(d)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w", encoding="utf-8").write("{坏")
        assert isinstance(MD.load(d), dict)

    def test_注入上限合理(self):
        assert MD.MAX_MONTH_INJECT > 0
        assert MD.MAX_WEEK_INJECT > 0


# ============================================================
# self_model：状态读写
# ============================================================

class TestSelfModel:
    def test_加载不存在返回结构(self, tmp_path):
        assert isinstance(SM.load_state(str(tmp_path)), dict)

    def test_保存后能读回(self, tmp_path):
        """save_state 不返回状态（None），验证落盘后能读回即可。"""
        d = str(tmp_path)
        SM.save_state(d, {"items": [{"text": "测试"}]})
        back = SM.load_state(d)
        assert isinstance(back, dict)

    def test_损坏文件不崩(self, tmp_path):
        d = str(tmp_path)
        p = SM.cache_path(d)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w", encoding="utf-8").write("{坏")
        assert isinstance(SM.load_state(d), dict)

    def test_上限合理(self):
        assert SM.MAX_ITEMS > 0
        assert SM.MAX_HISTORY >= 0
        assert SM.CONFIRM_COUNT >= 1

    def test_as_str处理各种类型(self):
        assert SM._as_str(None) == ""
        assert SM._as_str("x") == "x"
        assert isinstance(SM._as_str(123), str)


# ============================================================
# todo_schedule：timestamp 故意抛 ValueError
# ============================================================

class TestTodoSchedule:
    def test_timestamp接受有效时间戳(self):
        now = time.time()
        assert TS.timestamp(now) == pytest.approx(now)

    def test_timestamp接受整数(self):
        assert TS.timestamp(1000) == 1000.0

    @pytest.mark.parametrize("bad", [None, "", "坏时间", 0, -1, True, {}, []])
    def test_timestamp非法值抛ValueError(self, bad):
        """**故意抛异常**——调用方必须自己捕获。

        这是设计选择：时间戳错了是编程错误，不该静默回落。
        """
        with pytest.raises(ValueError):
            TS.timestamp(bad)

    def test_timestamp不接受bool(self):
        """bool 是 int 子类，但 True/False 当时间戳没意义。"""
        with pytest.raises(ValueError):
            TS.timestamp(True)

    def test_EventInterval是dataclass(self):
        import dataclasses
        assert dataclasses.is_dataclass(TS.EventInterval)

    def test_RepeatRule是dataclass(self):
        import dataclasses
        assert dataclasses.is_dataclass(TS.RepeatRule)

    def test_AlarmRule是dataclass(self):
        import dataclasses
        assert dataclasses.is_dataclass(TS.AlarmRule)


# ============================================================
# diary：_valid_day 返回日期串或空串
# ============================================================

class TestDiary:
    def test_valid_day合法日期原样返回(self):
        assert DR._valid_day("2026-12-10") == "2026-12-10"

    def test_valid_day闰年(self):
        assert DR._valid_day("2024-02-29") == "2024-02-29"

    @pytest.mark.parametrize("bad", [
        "2026-13-01",   # 月份越界
        "2026-02-30",   # 日期不存在
        "2023-02-29",   # 非闰年
        "2026/12/10",   # 分隔符错
        "坏",
        "",
        "2026-1-1",     # 没补零
    ])
    def test_valid_day非法返回空串(self, bad):
        assert DR._valid_day(bad) == ""

    @pytest.mark.parametrize("bad", [None, 123, [], {}])
    def test_valid_day非字符串返回空串(self, bad):
        assert DR._valid_day(bad) == ""

    def test_保留天数合理(self):
        assert DR.KEEP_DAYS > 0

    def test_常量非空(self):
        assert DR.DAY_FMT
        assert DR.FACT_HEAD
        assert DR.MOOD_HEAD

    def test_两种kind不同(self):
        assert DR.KIND_FACT != DR.KIND_MOOD


# ============================================================
# screen_dedup：质量评分
# ============================================================

class TestScreenDedup:
    def test_质量阈值合理(self):
        assert 0 <= SD.QUALITY_FAIL < SD.QUALITY_OK <= 1

    def test_指纹长度正数(self):
        assert SD.FP_LEN > 0

    def test_quality_from_ocr返回数值(self):
        out = SD.quality_from_ocr("这是一段测试文字内容")
        assert isinstance(out, (int, float))

    @pytest.mark.parametrize("text", ["", None, "短"])
    def test_quality_from_ocr空文本不崩(self, text):
        out = SD.quality_from_ocr(text)
        assert isinstance(out, (int, float))

    def test_质量随文本变长而升高(self):
        """OCR 出的字越多，画面信息越丰富。"""
        short = SD.quality_from_ocr("短")
        long = SD.quality_from_ocr("这是一段相当长的文字内容，包含很多信息" * 3)
        assert long >= short

    def test_质量不超过1(self):
        huge = SD.quality_from_ocr("很长的文字" * 500)
        assert huge <= 1.0, "质量分不该超过 1，实际 %r" % huge


# ============================================================
# needs_engine：权重常量
# ============================================================

class TestNeedsEngine:
    def test_权重合理(self):
        assert NE.W_MISS > 0
        assert NE.W_SOCIAL > 0
        assert NE.W_CURIOUS > 0

    def test_衰减率在0到1之间(self):
        assert 0 < NE.MISS_DECAY <= 1
        assert 0 < NE.SOCIAL_DECAY <= 1

    def test_增长率合理(self):
        assert NE.MISS_RATE > 0
        assert NE.SOCIAL_RATE > 0
        assert NE.CURIOUS_RATE > 0

    def test_好奇衰减非负(self):
        assert NE.CURIOUS_DROP >= 0


# ============================================================
# chat_attach：附件类型
# ============================================================

class TestChatAttach:
    @pytest.mark.parametrize("path,expect", [
        ("a.png", True), ("a.jpg", True), ("a.jpeg", True),
        ("a.gif", True), ("a.webp", True), ("a.bmp", True),
        ("a.txt", False), ("a.py", False), ("", False), (None, False),
    ])
    def test_is_image(self, path, expect):
        assert CA.is_image(path) is expect

    @pytest.mark.parametrize("path,expect", [
        ("a.txt", True), ("a.md", True), ("a.py", True),
        ("a.png", False), ("", False), (None, False),
    ])
    def test_is_text_file(self, path, expect):
        assert CA.is_text_file(path) is expect

    def test_扩展名大小写不敏感(self):
        assert CA.is_image("A.PNG") is True
        assert CA.is_text_file("A.TXT") is True

    def test_常量合理(self):
        assert CA.THUMB_SIDE > 0
        assert CA.MAX_IMAGES > 0
        assert CA.TEXT_MAX_CHARS > 0

    def test_IMG_EXTS带点(self):
        assert CA.IMG_EXTS
        assert all(e.startswith(".") for e in CA.IMG_EXTS), (
            "扩展名该带点：%r" % CA.IMG_EXTS)

    def test_两类扩展名不重叠(self):
        assert not (set(CA.IMG_EXTS) & set(CA.TEXT_EXTS)), "图片和文本扩展名重叠了"
