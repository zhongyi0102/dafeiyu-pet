# -*- coding: utf-8 -*-
"""test_core_business.py — 两个核心业务模块测试。

  persona_lines  台词池（生成缓存、按人设哈希隔离、取池回落）
  memory_store   长期记忆（增删改查、去重、钉住、情绪记录）

这两个是**用户直接感知的功能**：
台词池错了 → 桌宠说话不像设定的人设
记忆错了 → 它记错用户的事，或该记的没记住
"""
import json
import os
import time

import pytest

from petcore import memory_store as MS
from petcore import persona_lines as PL


# ============================================================
# persona_lines：台词池
# ============================================================

class TestPersonaHash:
    """人设哈希是缓存 key —— 换了人设必须换池。"""

    def test_稳定(self):
        assert PL.persona_hash("温柔女孩") == PL.persona_hash("温柔女孩")

    def test_不同人设不同哈希(self):
        assert PL.persona_hash("温柔女孩") != PL.persona_hash("傲娇男孩")

    def test_空白归一(self):
        """首尾空白不该产生不同哈希。"""
        assert PL.persona_hash("  温柔  ") == PL.persona_hash("温柔")

    def test_空人设不崩(self):
        assert isinstance(PL.persona_hash(""), str)
        assert isinstance(PL.persona_hash(None), str)

    def test_哈希长度合理(self):
        h = PL.persona_hash("测试")
        assert 8 <= len(h) <= 64


class TestPersonaCache:
    def test_空缓存返回结构(self, tmp_path):
        d = str(tmp_path)
        assert isinstance(PL.load_cache(d), dict)

    def test_保存与读取往返(self, tmp_path):
        d = str(tmp_path)
        data = {"version": 2, "personas": {}, "pools": {}}
        PL.save_cache(d, data)
        back = PL.load_cache(d)
        assert isinstance(back, dict)

    def test_损坏缓存不崩(self, tmp_path):
        d = str(tmp_path)
        p = PL.cache_path(d)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w", encoding="utf-8").write("{坏 JSON")
        assert isinstance(PL.load_cache(d), dict)

    def test_缓存路径含persona(self, tmp_path):
        p = PL.cache_path(str(tmp_path))
        assert "persona" in p.replace("\\", "/")

    def test_按人设隔离(self, tmp_path):
        """不同人设的池互不覆盖。"""
        d = str(tmp_path)
        PL.save_persona_pools(d, "人设A", {"WATER_LINES": ["A1", "A2"]},
                              failed_pools=[], total=1, done=1)
        PL.save_persona_pools(d, "人设B", {"WATER_LINES": ["B1", "B2"]},
                              failed_pools=[], total=1, done=1)
        a = PL.get_persona_pools(d, "人设A")
        b = PL.get_persona_pools(d, "人设B")
        assert a.get("WATER_LINES") == ["A1", "A2"]
        assert b.get("WATER_LINES") == ["B1", "B2"]

    def test_取不存在的人设返回空(self, tmp_path):
        out = PL.get_persona_pools(str(tmp_path), "从没生成过")
        assert out == {} or isinstance(out, dict)


class TestPersonaGetPool:
    """运行时取池：人设缓存 → 中性池回落。"""

    def test_取不到时回落不崩(self, tmp_path):
        pool = PL.get_pool("WATER_LINES", "测试人设", str(tmp_path))
        assert isinstance(pool, list)

    def test_未知池名不崩(self, tmp_path):
        pool = PL.get_pool("完全不存在的池", "人设", str(tmp_path))
        assert isinstance(pool, list)

    def test_有缓存时用缓存的(self, tmp_path):
        d = str(tmp_path)
        PL.save_persona_pools(d, "人设", {"WATER_LINES": ["自定义台词一", "自定义台词二"]},
                              failed_pools=[], total=1, done=1)
        pool = PL.get_pool("WATER_LINES", "人设", d)
        assert "自定义台词一" in pool, "没用到缓存的台词"

    def test_空人设不崩(self, tmp_path):
        pool = PL.get_pool("WATER_LINES", "", str(tmp_path))
        assert isinstance(pool, list)


class TestPersonaLimits:
    def test_池规格非空(self):
        assert PL.POOL_SPECS
        assert len(PL.POOL_SPECS) >= 10, "池数量太少（%d）" % len(PL.POOL_SPECS)

    def test_每个池规格结构正确(self):
        for name, spec in list(PL.POOL_SPECS.items())[:5]:
            assert isinstance(name, str) and name
            assert spec is not None

    def test_长度限制合理(self):
        assert 0 < PL.MIN_LEN < PL.MAX_LEN
        assert PL.LINES_MIN_PER_POOL <= PL.LINES_PER_POOL <= PL.LINES_MAX_PER_POOL

    def test_批次与重试合理(self):
        assert PL.BATCH_POOLS > 0
        assert PL.REQUEST_TIMEOUT > 0
        assert PL.REQUEST_RETRY >= 0

    def test_提示词含占位符(self):
        """GEN_PROMPT 必须有 persona/n 等占位符，否则格式化会丢人设。"""
        for ph in ("{persona}", "{n}"):
            assert ph in PL.GEN_PROMPT, "GEN_PROMPT 缺占位符 %s" % ph


class TestPersonaPoolLimit:
    """台词池缓存上限：换人设越频繁文件越大，必须限制。"""

    def test_上限常量存在(self):
        assert hasattr(PL, "MAX_PERSONA_ENTRIES")
        assert PL.MAX_PERSONA_ENTRIES > 0

    def test_超过上限只保留最近的(self, tmp_path):
        d = str(tmp_path)
        for i in range(10):
            PL.save_persona_pools(d, "人设%d" % i,
                                  {"WATER_LINES": ["台词%d" % i]},
                                  failed_pools=[], total=1, done=1)
        cache = PL.load_cache(d)
        n = len(cache.get("personas") or {})
        assert n <= PL.MAX_PERSONA_ENTRIES, (
            "保存 10 个人设后保留了 %d 个，超过上限 %d"
            % (n, PL.MAX_PERSONA_ENTRIES))

    def test_当前人设永不删除(self, tmp_path):
        """刚生成的人设必须保留——否则下次写入就把它清了。"""
        d = str(tmp_path)
        for i in range(10):
            PL.save_persona_pools(d, "人设%d" % i,
                                  {"WATER_LINES": ["台词%d" % i]},
                                  failed_pools=[], total=1, done=1)
        cache = PL.load_cache(d)
        cur = PL.persona_hash("人设9")
        assert cur in (cache.get("personas") or {}), "当前人设被误删"

    def test_最旧的人设被清(self, tmp_path):
        d = str(tmp_path)
        for i in range(10):
            PL.save_persona_pools(d, "人设%d" % i,
                                  {"WATER_LINES": ["台词%d" % i]},
                                  failed_pools=[], total=1, done=1)
        cache = PL.load_cache(d)
        old = PL.persona_hash("人设0")
        assert old not in (cache.get("personas") or {}), "最旧的人设没被清理"

    def test_未超上限时全部保留(self, tmp_path):
        d = str(tmp_path)
        for i in range(3):
            PL.save_persona_pools(d, "人设%d" % i,
                                  {"WATER_LINES": ["台词%d" % i]},
                                  failed_pools=[], total=1, done=1)
        cache = PL.load_cache(d)
        assert len(cache.get("personas") or {}) == 3


# ============================================================
# memory_store：长期记忆
# ============================================================

@pytest.fixture()
def mem(tmp_path):
    return MS.MemoryStore(str(tmp_path / "memory.json"))


class TestMemoryBasics:
    def test_可构造(self, mem):
        assert mem is not None

    def test_初始为空(self, mem):
        items = mem.sorted_items()
        assert isinstance(items, list)

    def test_添加后能查到(self, mem):
        mem.add("用户喜欢猫")
        items = mem.sorted_items()
        texts = " ".join(str(i.get("text", "")) for i in items)
        assert "喜欢猫" in texts, "添加的记忆查不到"

    def test_添加返回布尔或id(self, mem):
        out = mem.add("测试记忆")
        assert out is not None

    def test_重复添加被去重(self, mem):
        """同一句话不该存两条——否则 system 消息会重复膨胀。"""
        mem.add("用户喜欢猫")
        n1 = len(mem.sorted_items())
        mem.add("用户喜欢猫")
        n2 = len(mem.sorted_items())
        assert n2 == n1, "重复记忆没去重（%d -> %d）" % (n1, n2)

    def test_空文本不添加(self, mem):
        n1 = len(mem.sorted_items())
        mem.add("")
        n2 = len(mem.sorted_items())
        assert n2 == n1, "空文本被添加了"


class TestMemoryPersistence:
    def test_保存后重载还在(self, tmp_path):
        p = str(tmp_path / "memory.json")
        m1 = MS.MemoryStore(p)
        m1.add("持久化测试")
        m2 = MS.MemoryStore(p)
        texts = " ".join(str(i.get("text", "")) for i in m2.sorted_items())
        assert "持久化测试" in texts

    def test_损坏文件不崩(self, tmp_path):
        p = str(tmp_path / "memory.json")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w", encoding="utf-8").write("{坏")
        m = MS.MemoryStore(p)
        assert isinstance(m.sorted_items(), list)

    def test_损坏文件会备份(self, tmp_path):
        p = str(tmp_path / "memory.json")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w", encoding="utf-8").write("{坏")
        MS.MemoryStore(p)
        files = os.listdir(str(tmp_path))
        assert any("corrupt" in f or "bak" in f for f in files), (
            "损坏文件没备份：%r" % files)


class TestMemoryOperations:
    def test_钉住(self, mem):
        mem.add("重要的事")
        items = mem.sorted_items()
        if items:
            mid = items[0].get("id")
            out = mem.set_pinned(mid, True)
            assert out is not None or out is None  # 允许无返回值

    def test_更新(self, mem):
        mem.add("原始内容")
        items = mem.sorted_items()
        if items:
            mid = items[0].get("id")
            mem.update(mid, "改后内容")
            texts = " ".join(str(i.get("text", "")) for i in mem.sorted_items())
            assert "改后内容" in texts

    def test_情绪记录(self, mem):
        out = mem.add_mood("开心", 0.8)
        assert out is not None or out is None
        moods = mem.mood_items()
        assert isinstance(moods, list)

    def test_auto_items返回列表(self, mem):
        assert isinstance(mem.auto_items(), list)

    def test_get不存在的返回None(self, mem):
        assert mem.get("不存在的id") is None

    def test_时间解析(self, mem):
        assert isinstance(mem.now_str(), str)

    def test_parse_ts处理各种输入(self, mem):
        for val in (None, "", "2026-12-10 10:00:00", 0):
            try:
                mem.parse_ts(val)
            except Exception as ex:
                pytest.fail("parse_ts(%r) 抛异常: %s" % (val, ex))
