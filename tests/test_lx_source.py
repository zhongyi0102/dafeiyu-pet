# -*- coding: utf-8 -*-
"""test_lx_source.py — 洛雪音源接入的约定。

用户诉求（2026-12）：
  「唱歌链路接洛雪音源（替换下载源 + 保留 RVC）」

## 背景

洛雪本身没有搜索/下载 API，但它的音源脚本是纯 JS。
本项目的做法：用 Node 跑音源脚本，补齐 globalThis.lx 环境，
直接调脚本的 search / musicUrl 动作。

这组测试锁住：
  1. 音源可用性判断（缺 node / 缺 runner / 缺音源 都要能识别）
  2. 音源优先级排序（好的先用）
  3. 搜索结果解析（不同音源返回格式不同，都要能读）
  4. 降级行为（音源不可用时返回明确原因，不抛异常）
"""
import os
import sys

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

from petcore.voice import lx_source as LX


# ============================================================
# 可用性判断
# ============================================================

class TestAvailability:
    def test_node可执行文件能识别(self):
        node = LX._node_exe()
        # 本机装了 Node（音源功能依赖它）；没装时返回空串也是正确行为
        assert isinstance(node, str)
        if node:
            assert os.path.isfile(node) or node.endswith((".exe", ".CMD"))

    def test_runner路径存在时有效(self):
        p = LX.runner_path()
        assert isinstance(p, str)
        if p:
            assert os.path.isfile(p), "runner 路径存在但文件不在：%s" % p

    def test_音源目录返回字符串(self):
        assert isinstance(LX.sources_dir(), str)

    def test_列出音源返回列表(self):
        out = LX.list_sources()
        assert isinstance(out, list)
        for item in out:
            assert isinstance(item, tuple) and len(item) == 2
            path, score = item
            assert os.path.isfile(path)
            assert isinstance(score, int)

    def test_available返回布尔(self):
        assert isinstance(LX.available(), bool)

    def test_缺node时不可用(self, monkeypatch):
        monkeypatch.setattr(LX, "_node_exe", lambda: "")
        assert LX.available() is False

    def test_缺音源时不可用(self, monkeypatch):
        monkeypatch.setattr(LX, "list_sources", lambda: [])
        assert LX.available() is False


# ============================================================
# 音源优先级
# ============================================================

class TestPriority:
    def test_优先级表存在(self):
        assert LX._SOURCE_PRIORITY
        for kw, score in LX._SOURCE_PRIORITY:
            assert isinstance(kw, str) and kw
            assert isinstance(score, int) and score > 0

    def test_排序是按分数降序(self):
        """好的音源要排在前面先用。"""
        srcs = LX.list_sources()
        if len(srcs) < 2:
            pytest.skip("音源不足 2 个，无法验证排序")
        scores = [s for _p, s in srcs]
        assert scores == sorted(scores, reverse=True), (
            "音源没有按优先级排序：%r" % scores)

    def test_溯音排在前面(self):
        """溯音实测可用（支持 search），应优先。"""
        srcs = LX.list_sources()
        if not srcs:
            pytest.skip("没有音源文件")
        names = [os.path.basename(p) for p, _s in srcs]
        top3 = " ".join(names[:3])
        if any("溯音" in n for n in names):
            assert "溯音" in top3, "溯音应该排在前三：%r" % names[:5]


# ============================================================
# 搜索与取直链的降级
# ============================================================

class TestFallback:
    def test_空关键词返回空列表(self):
        assert LX.search("") == []
        assert LX.search("   ") == []
        assert LX.search(None) == []

    def test_无音源时搜索返回空(self, monkeypatch):
        monkeypatch.setattr(LX, "list_sources", lambda: [])
        assert LX.search("起风了") == []

    def test_取直链传非字典返回错误(self):
        url, err = LX.music_url("不是字典")
        assert url == ""
        assert err

    def test_取直链无音源返回错误(self, monkeypatch):
        monkeypatch.setattr(LX, "list_sources", lambda: [])
        url, err = LX.music_url({"name": "x", "source": "kw"})
        assert url == ""
        assert "音源" in err

    def test_runner找不到时返回错误(self, monkeypatch):
        monkeypatch.setattr(LX, "runner_path", lambda: "")
        d = LX._run(["x", "search", "y"], 5)
        assert d.get("ok") is False
        assert "runner" in d.get("err", "").lower() or "找不到" in d.get("err", "")

    def test_没有node时返回错误(self, monkeypatch):
        monkeypatch.setattr(LX, "_node_exe", lambda: "")
        d = LX._run(["x", "search", "y"], 5)
        assert d.get("ok") is False
        assert "node" in d.get("err", "").lower()


# ============================================================
# runner 脚本本身
# ============================================================

class TestRunnerScript:
    def _src(self):
        import io
        p = LX.runner_path()
        if not p:
            pytest.skip("runner 不存在")
        return io.open(p, encoding="utf-8").read()

    def test_有搜索与取直链命令(self):
        src = self._src()
        assert '"search"' in src or "'search'" in src or "CMD === \"search\"" in src
        assert "musicUrl" in src

    def test_提供rawScript给脚本自校验(self):
        """音源脚本会算 rawScript 的 md5，不提供就报 FAILED。"""
        src = self._src()
        assert "rawScript" in src

    def test_默认跳过脚本自校验(self):
        """作者停更后 npm 上的 md5 会失效，不跳过所有音源都用不了。"""
        src = self._src()
        assert "LX_SKIP_VERIFY" in src

    def test_支持文件传参(self):
        """命令行传长 JSON 容易被转义搞坏。"""
        src = self._src()
        assert "@" in src and "readFileSync" in src

    def test_只输出一行JSON到stdout(self):
        """Python 侧靠解析 stdout 的 JSON 行拿结果。"""
        src = self._src()
        assert "process.stdout.write" in src


def test_external_lx_sources_dir_env_override(tmp_path, monkeypatch):
    """DFY_LX_SOURCES_DIR 可将音源插件目录重定向到外部目录。"""
    from petcore.voice import lx_source as LX

    ext = tmp_path / "ext_lx"
    ext.mkdir()
    (ext / "custom_source.js").write_text("// dummy\n", encoding="utf-8")
    monkeypatch.setenv("DFY_LX_SOURCES_DIR", str(ext))
    assert LX.sources_dir() == str(ext)
    listed = LX.list_sources()
    assert len(listed) == 1 and listed[0][0].endswith("custom_source.js")
