# -*- coding: utf-8 -*-
"""test_settings_data.py — 「数据管理」页的行为约定。

用户诉求（2026-12）：
  「桌宠产生任何数据，我都要掌握它在我磁盘的哪个地方。」

这组测试锁住四条：
  1. 所有数据位置都能列出来，路径来自 consts（不写死盘符）
  2. 大小统计准确（含不存在的目录）
  3. **不提供删除**（页面只有打开/刷新/导出，防误删）
  4. 诊断信息能导出，且不泄露 Key
"""
import os
import sys

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

from petcore.settings.data import DataSettingsPage, _dir_size, _fmt_size


# ============================================================
# 工具函数
# ============================================================

class TestFmtSize:
    @pytest.mark.parametrize("n,expect", [
        (0, "0 B"),
        (512, "512 B"),
        (2048, "2.0 KB"),
        (1024 * 1024, "1.0 MB"),
        (1024 * 1024 * 1024, "1.0 GB"),
    ])
    def test_正常值(self, n, expect):
        assert _fmt_size(n) == expect

    @pytest.mark.parametrize("bad", [-1, None])
    def test_不存在显示为不存在(self, bad):
        assert _fmt_size(bad) == "不存在"


class TestDirSize:
    def test_目录大小(self, tmp_path):
        d = tmp_path / "a"
        d.mkdir()
        (d / "f1.bin").write_bytes(b"x" * 100)
        (d / "f2.bin").write_bytes(b"y" * 200)
        assert _dir_size(str(d)) == 300

    def test_文件大小(self, tmp_path):
        f = tmp_path / "a.bin"
        f.write_bytes(b"z" * 50)
        assert _dir_size(str(f)) == 50

    def test_不存在返回负一(self, tmp_path):
        assert _dir_size(str(tmp_path / "没有这个")) == -1

    def test_空路径返回负一(self):
        assert _dir_size("") == -1

    def test_嵌套子目录(self, tmp_path):
        d = tmp_path / "a"
        sub = d / "b" / "c"
        sub.mkdir(parents=True)
        (sub / "f.bin").write_bytes(b"q" * 10)
        assert _dir_size(str(d)) == 10


# ============================================================
# 数据项定义
# ============================================================

class TestDataRows:
    def test_列出所有数据目录(self):
        rows = DataSettingsPage._data_rows()
        keys = [r[0] for r in rows]
        for need in ("data_root", "chat", "memory", "logs", "persona",
                     "ocr", "state", "vision", "voice_cache", "voice_cover"):
            assert need in keys, "缺少数据项 %s" % need

    def test_每项有名称与说明(self):
        for key, name, fn, desc in DataSettingsPage._data_rows():
            assert name, "%s 没有显示名" % key
            assert desc, "%s 没有说明" % key
            assert callable(fn), "%s 的路径不是可调用" % key

    def test_源码里不写死盘符(self):
        """路径必须从 consts 现取，换机器/换盘也要对。

        注意：运行时拿到的当然是真实盘符（consts 算出来的），
        所以这里检查的是**源码**里没有硬编码路径。
        """
        import io
        p = os.path.join(BASE, "petcore", "settings", "data.py")
        src = io.open(p, encoding="utf-8").read()
        assert "E:\\" not in src, "settings_data.py 里写死了 E 盘路径"
        assert "C:\\" not in src, "settings_data.py 里写死了 C 盘路径"
        # 路径必须来自 consts
        assert "from petcore import consts as C" in src

    def test_路径是有效字符串(self):
        for key, name, fn, _desc in DataSettingsPage._data_rows():
            p = fn()
            assert isinstance(p, str) and p, "%s 的路径为空" % key

    def test_数据目录都在data下(self):
        from petcore import consts as C
        for key, name, fn, _desc in DataSettingsPage._data_rows():
            if key == "data_root":
                continue
            p = fn()
            assert os.path.abspath(p).startswith(os.path.abspath(C.DATA_DIR)), (
                "%s 不在 data 目录下：%s" % (key, p))

    def test_翻唱产物在data_voice下(self):
        from petcore import consts as C
        rows = {r[0]: r for r in DataSettingsPage._data_rows()}
        p = rows["voice_cover"][2]()
        assert os.path.abspath(p) == os.path.abspath(C.DATA_VOICE_COVER_DIR)


class TestResourceRows:
    def test_列出所有资源(self):
        rows = DataSettingsPage._resource_rows()
        keys = [r[0] for r in rows]
        for need in ("vs_root", "vs_models", "vs_refs", "vs_engines",
                     "vs_work", "sprites"):
            assert need in keys, "缺少资源项 %s" % need

    def test_资源用BUNDLE_DIR(self):
        """模型和素材随程序走，测试隔离时 APP_DIR 变但资源不变。"""
        from petcore import consts as C
        root = getattr(C, "BUNDLE_DIR", None) or C.APP_DIR
        rows = {r[0]: r for r in DataSettingsPage._resource_rows()}
        p = rows["vs_root"][2]()
        assert os.path.abspath(p).startswith(os.path.abspath(root))


# ============================================================
# 不提供删除（关键约定）
# ============================================================

class TestNoDeleteButton:
    """用户明确要求不要清理按钮——防误删。"""

    def test_没有删除类方法(self):
        names = [n for n in dir(DataSettingsPage) if n.startswith("_data_")]
        for bad in ("_data_delete", "_data_clear", "_data_clean",
                    "_data_remove", "_data_purge"):
            assert bad not in names, "出现了删除方法 %s" % bad

    def test_源码里没有删除调用(self):
        import io
        p = os.path.join(BASE, "petcore", "settings", "data.py")
        src = io.open(p, encoding="utf-8").read()
        for bad in ("shutil.rmtree", "os.remove", "os.unlink"):
            assert bad not in src, "数据管理页出现了删除操作：%s" % bad

    def test_有打开与导出方法(self):
        for need in ("_data_open_dir", "_data_open_root",
                     "_data_refresh_sizes", "_data_export_diag"):
            assert hasattr(DataSettingsPage, need), "缺少方法 %s" % need


# ============================================================
# 诊断信息
# ============================================================

class TestDiagExport:
    def test_导出不写Key(self):
        """诊断信息可能发给别人，绝不能带 Key。"""
        import io
        p = os.path.join(BASE, "petcore", "settings", "data.py")
        src = io.open(p, encoding="utf-8").read()
        # 摘要里只允许取这些非敏感字段
        for safe in ("engine", "enabled", "sovits_path", "gpt_path"):
            assert safe in src
        # 不允许出现取 Key 的字段名
        for bad in ("api_key", "vision_key", "chat_key", "ds_api_key"):
            assert bad not in src, "诊断信息里取了敏感字段 %s" % bad
