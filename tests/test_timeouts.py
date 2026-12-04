# -*- coding: utf-8 -*-
"""test_timeouts.py — 超时常量表的一致性测试。

被测：petcore/timeouts.py

这组测试的目的不是「验证某个数字对不对」，而是**锁住分层结构**：
  1. 五层超时的量级不能乱（探测 < 短交互 < 常规 < 重合成 < 长任务）
  2. 常量必须都是正数
  3. 项目里不该再出现新的裸 timeout 字面量（见 test_no_bare_timeout）

背景：审计发现超时字面量散落 20 种数值、50+ 处。集中到 timeouts.py 后，
想统一调整（比如「本机探测全部调快一倍」）只需改一处。
"""
import io
import os
import re

import pytest

from petcore import timeouts as T


BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _all_constants():
    """取出模块里所有全大写常量。"""
    out = {}
    for name in dir(T):
        if not name.isupper():
            continue
        val = getattr(T, name)
        if isinstance(val, (int, float)):
            out[name] = val
    return out


# ============================================================
# 基本约束
# ============================================================

class TestConstants:
    def test_有足够多的常量(self):
        consts = _all_constants()
        assert len(consts) >= 20, "常量太少（%d 个），集中化的意义不大" % len(consts)

    @pytest.mark.parametrize("name", sorted(_all_constants()))
    def test_常量是正数(self, name):
        val = _all_constants()[name]
        assert val > 0, "%s = %r 不是正数" % (name, val)

    def test_全部是数值(self):
        for name, val in _all_constants().items():
            assert isinstance(val, (int, float)), "%s 不是数值" % name


# ============================================================
# 分层量级约束（防止有人把探测改成 60 秒）
# ============================================================

class TestLayering:
    """五层必须保持递增：探测 < 短交互 < 常规 < 重合成 < 长任务。"""

    def test_探测层在10秒内(self):
        for name in ("PORT_CHECK", "PROBE_TCP", "PROBE_HTTP",
                     "PROBE_HTTP_SHORT", "PROBE_VISION"):
            assert getattr(T, name) <= 10, (
                "%s = %r 太长了——探测本机服务不该等这么久"
                % (name, getattr(T, name)))

    def test_短交互在10到30秒(self):
        for name in ("LYRICS_SEARCH", "LYRICS_SHORT", "BALANCE_QUERY",
                     "BLUETOOTH_QUERY", "WEATHER"):
            v = getattr(T, name)
            assert 10 <= v <= 30, "%s = %r 不在 10-30 秒区间" % (name, v)

    def test_常规请求在60到180秒(self):
        for name in ("CHAT_STREAM", "CHAT_ONCE", "MEMORY_EXTRACT",
                     "SELF_REFLECT", "PROACTIVE_GEN", "LOOK_REPLY"):
            v = getattr(T, name)
            assert 60 <= v <= 180, "%s = %r 不在 60-180 秒区间" % (name, v)

    def test_重合成在300秒以上(self):
        assert T.TTS_GPT >= 300
        assert T.TTS_VOX >= 600

    def test_长任务在900秒以上(self):
        assert T.COVER_STAGE >= 900
        assert T.COVER_MIX >= 1000
        assert T.COVER_TOTAL >= 1800

    def test_层级递增(self):
        """探测 < 短交互 < 常规 < 重合成 < 长任务。"""
        probe = T.PROBE_HTTP
        short = T.LYRICS_SEARCH
        normal = T.CHAT_STREAM
        heavy = T.TTS_GPT
        long_task = T.COVER_TOTAL
        assert probe < short < normal < heavy < long_task, (
            "分层乱了：探测=%r 短交互=%r 常规=%r 重合成=%r 长任务=%r"
            % (probe, short, normal, heavy, long_task))

    def test_总时长大于单阶段(self):
        """翻唱总上限必须大于单个阶段的上限。"""
        assert T.COVER_TOTAL > T.COVER_STAGE
        assert T.COVER_TOTAL > T.COVER_MIX


# ============================================================
# 反向检查：项目里不该再出现裸 timeout 字面量
# ============================================================

# 允许保留字面量的位置（有自己的量级语义，不适合套常量）
ALLOW_BARE = {
    # timeouts.py 自己
    "petcore/timeouts.py",
    # 服务端（独立进程，有自己的超时语义）
    "tools/gptsovits_server.py",
    "tools/voxcpm_server.py",
    "tools/rvc_server.py",
    "tools/ocr_translate.py",
    # 一次性开发脚本（不进产品运行路径）
    "tools/make_frames.py",
    "tools/rvc_cover.py",
    "tools/asset-tools/",
    "tools/voice-debug/",
    # 测试
    "tests/",
}


def _is_allowed(rel):
    rel = rel.replace(os.sep, "/")
    for a in ALLOW_BARE:
        if rel.startswith(a) or rel == a:
            return True
    return False


class TestNoBareTimeout:
    """回归：新代码不该再写 `timeout=数字`。

    这不是绝对禁止（有些地方确实该用字面量），而是**提醒**：
    新增裸数字时，先想想是否该进 timeouts.py。

    本次集中化已把产品代码里的裸 timeout 全部替换成常量，
    所以 KNOWN_BARE 为空。以后确实需要保留字面量时，
    在这里登记并写明理由——**只许增有理由的，不许默默放行**。
    """

    # 存量的裸 timeout（本次集中化后已清零）
    # 格式：(相对路径, 行号)
    KNOWN_BARE = set()

    def test_没有新增裸timeout(self):
        """扫描全项目，找不在白名单里的裸 timeout 字面量。"""
        skip_dirs = {".venv", ".ocr-venv", "__pycache__", "backup", "build",
                     "dist", ".git", "voice-server", "data", "sprites",
                     "chat_images", "ocr_data"}
        found = []
        for root, dirs, names in os.walk(BASE):
            dirs[:] = [d for d in dirs if d not in skip_dirs]
            for n in names:
                if not n.endswith(".py") or n.startswith("_"):
                    continue
                p = os.path.join(root, n)
                rel = os.path.relpath(p, BASE).replace(os.sep, "/")
                if _is_allowed(rel):
                    continue
                try:
                    src = io.open(p, "r", encoding="utf-8",
                                  errors="replace").read()
                except Exception:
                    continue
                for m in re.finditer(r"timeout\s*=\s*(\d+(?:\.\d+)?)", src):
                    line = src[:m.start()].count("\n") + 1
                    found.append((rel, line, float(m.group(1))))

        # 已知的存量允许
        known_lines = {(f, ln) for f, ln in self.KNOWN_BARE}
        new_ones = [(f, ln, v) for f, ln, v in found if (f, ln) not in known_lines]

        assert not new_ones, (
            "发现 %d 处新的裸 timeout 字面量。请改用 petcore.timeouts 里的常量，"
            "或在本测试的 KNOWN_BARE 里登记：\n%s"
            % (len(new_ones),
               "\n".join("  %s:%d = %s" % (f, ln, v) for f, ln, v in new_ones[:15])))
