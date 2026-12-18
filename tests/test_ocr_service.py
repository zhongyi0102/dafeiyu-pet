# -*- coding: utf-8 -*-
"""test_ocr_service.py — 本地取字服务的稳定性约定。

用户诉求（2026-12）：
  「开关是管理它使不使用；在使用的情况下，它和桌宠一样」
  —— 开着就该一直可用，崩了自己拉起来，不该每次手动检查。

这组测试锁住三条：
  1. 意外退出 → 自动重启（带指数退避，不无限重试）
  2. 用户主动 stop() → 不自动重启（否则关不掉）
  3. 托盘菜单能反映各状态（就绪 / 关闭 / 启动中 / 失败）

不启动真实子进程：只验证调度逻辑与状态机。
"""
import os
import sys

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("DFY_TEST_MODE", "1")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv)
    return app


@pytest.fixture()
def svc(qapp, tmp_path):
    from petcore.vision import ocr_service as OS
    s = OS.OcrService(app_dir=str(tmp_path), bundle_dir=BASE, test_mode=True)
    yield s
    try:
        s.stop()
    except Exception:
        pass


# ============================================================
# 1. 自动重启策略
# ============================================================

class TestAutoRestartPolicy:
    def test_常量存在且合理(self):
        from petcore.vision import ocr_service as OS
        assert OS.RESTART_BASE_SEC > 0
        assert OS.MAX_AUTO_RESTARTS >= 1

    def test_退避是指数增长(self, svc):
        """连续崩溃不能立刻重试——2/4/8/16/32 秒。"""
        from petcore.vision import ocr_service as OS
        delays = []
        svc.enabled = True
        svc._stopping = False
        for i in range(OS.MAX_AUTO_RESTARTS):
            svc._auto_restarts = i
            svc._restart_timer.stop()
            svc._schedule_restart()
            delays.append(svc._restart_timer.interval())
        # 严格递增
        assert delays == sorted(delays), "退避间隔没有递增：%r" % delays
        assert delays[0] < delays[-1], "首次与末次间隔该有明显差别"

    def test_超过上限不再重试(self, svc):
        from petcore.vision import ocr_service as OS
        svc.enabled = True
        svc._stopping = False
        svc._auto_restarts = OS.MAX_AUTO_RESTARTS
        svc._restart_timer.stop()
        svc._schedule_restart()
        assert not svc._restart_timer.isActive(), "超过上限还在排重启"
        assert svc.phase == "error"
        assert "停止自动重试" in svc.status

    def test_开关关闭时不重启(self, svc):
        """用户关了开关，崩了也不该自己爬起来。"""
        svc.enabled = False
        svc._stopping = False
        svc._auto_restarts = 0
        svc._restart_timer.stop()
        svc._schedule_restart()
        assert not svc._restart_timer.isActive()

    def test_正在停止时不重启(self, svc):
        """stop() 之后不能又冒出个新进程。"""
        svc.enabled = True
        svc._stopping = True
        svc._auto_restarts = 0
        svc._restart_timer.stop()
        svc._schedule_restart()
        assert not svc._restart_timer.isActive()

    def test_就绪后清零退避计数(self, svc):
        """真正启动成功要清零，否则几次偶发崩溃后就永久放弃。"""
        svc._auto_restarts = 3
        # _on_message 收的是 (proc, payload) 二元组
        svc._on_message((svc.process, {"event": "ready"}))
        assert svc.ready is True
        assert svc._auto_restarts == 0

    def test_start会解除停止标记(self, svc):
        """手动/自动重启都要能真的跑起来。"""
        svc._stopping = True
        svc.test_mode = True          # 让它快速返回，不真起进程
        svc.start()
        assert svc._stopping is False


# ============================================================
# 2. stop() 必须彻底
# ============================================================

class TestStopIsFinal:
    def test_stop停掉重启定时器(self, svc):
        svc.enabled = True
        svc._stopping = False
        svc._auto_restarts = 0
        svc._schedule_restart()
        assert svc._restart_timer.isActive()
        svc.stop()
        assert not svc._restart_timer.isActive(), "stop 后重启定时器还在跑"

    def test_stop清空状态(self, svc):
        svc.ready = True
        svc.busy = True
        svc.retryable = True
        svc.stop()
        assert svc.ready is False
        assert svc.busy is False
        assert svc.retryable is False
        assert svc.phase == "idle"

    def test_stop设置stopping标记(self, svc):
        svc.stop()
        assert svc._stopping is True


# ============================================================
# 2.5 数据目录：统一在 data\ocr 下 + 旧目录自动迁移
# ============================================================

class TestDataDir:
    """OCR 配置与日志统一放 data\\ocr\\，旧版 APP_DIR\\ocr_data 自动搬过来。"""

    def test_数据目录在data下(self, qapp, tmp_path):
        from petcore.vision import ocr_service as OS
        s = OS.OcrService(app_dir=str(tmp_path), bundle_dir=BASE, test_mode=True)
        assert s.data_dir == os.path.join(str(tmp_path), "data", "ocr")

    def test_配置与日志都在该目录(self, qapp, tmp_path):
        from petcore.vision import ocr_service as OS
        s = OS.OcrService(app_dir=str(tmp_path), bundle_dir=BASE, test_mode=True)
        for p in (s.config_path, s.enabled_path):
            assert os.path.dirname(p) == s.data_dir

    def test_旧目录文件被搬到新目录(self, qapp, tmp_path):
        """旧版把配置放 APP_DIR\\ocr_data，升级后要能用上原设置。"""
        legacy = tmp_path / "ocr_data"
        legacy.mkdir()
        (legacy / "config.json").write_text(
            '{"auto_copy": false, "hotkey": "ctrl+shift+o"}', encoding="utf-8")
        (legacy / "service.json").write_text('{"enabled": false}', encoding="utf-8")
        (legacy / "ocr.log").write_text("旧日志", encoding="utf-8")

        from petcore.vision import ocr_service as OS
        s = OS.OcrService(app_dir=str(tmp_path), bundle_dir=BASE, test_mode=True)
        assert os.path.isfile(os.path.join(s.data_dir, "config.json"))
        assert os.path.isfile(os.path.join(s.data_dir, "service.json"))
        assert os.path.isfile(os.path.join(s.data_dir, "ocr.log"))
        # 设置也要跟着过来，不能退回默认值
        cfg = s.config()
        assert cfg["auto_copy"] is False
        assert cfg["hotkey"].lower() == "ctrl+shift+o"
        assert s.enabled is False

    def test_迁移保留原件(self, qapp, tmp_path):
        """只搬不删：用户想回退随时能拿。"""
        legacy = tmp_path / "ocr_data"
        legacy.mkdir()
        (legacy / "config.json").write_text('{"auto_copy": true}', encoding="utf-8")
        from petcore.vision import ocr_service as OS
        OS.OcrService(app_dir=str(tmp_path), bundle_dir=BASE, test_mode=True)
        assert (legacy / "config.json").is_file(), "旧文件被删了"

    def test_新目录已有文件不覆盖(self, qapp, tmp_path):
        """新数据优先，迁移不能盖掉它。"""
        new = tmp_path / "data" / "ocr"
        new.mkdir(parents=True)
        (new / "config.json").write_text('{"hotkey": "f2"}', encoding="utf-8")
        legacy = tmp_path / "ocr_data"
        legacy.mkdir()
        (legacy / "config.json").write_text('{"hotkey": "ctrl+f2"}', encoding="utf-8")

        from petcore.vision import ocr_service as OS
        s = OS.OcrService(app_dir=str(tmp_path), bundle_dir=BASE, test_mode=True)
        cfg = s.config()
        assert cfg["hotkey"].lower() == "f2", "新目录的配置被旧文件覆盖了"

    def test_没有旧目录时正常(self, qapp, tmp_path):
        from petcore.vision import ocr_service as OS
        s = OS.OcrService(app_dir=str(tmp_path), bundle_dir=BASE, test_mode=True)
        assert s.config()["hotkey"]  # 有默认值，不崩


# ============================================================
# 3. 托盘状态文案
# ============================================================

class TestTrayLabel:
    """托盘要能一眼看出「F2 现在能不能用」。"""

    def _label(self, svc, ready, enabled, phase, status=""):
        svc.ready = ready
        svc.enabled = enabled
        svc.phase = phase
        svc.status = status

        class _Menu:
            def __init__(self):
                self.items = []

            def addAction(self, text, slot=None):
                self.items.append([text, True])

                class _Act:
                    def __init__(self, row):
                        self.row = row

                    def setEnabled(self, on):
                        self.row[1] = on

                    def setToolTip(self, tip):
                        pass
                return _Act(self.items[-1])

        class _Host:
            _ocr_service = svc
            _app_runtime = {"log": lambda *a, **k: None,
                            "logging": type("L", (), {"WARNING": 30})}
            open_local_ocr = staticmethod(lambda: True)

        from petcore.app.controls import ControlsDomain
        menu = _Menu()
        ControlsDomain._add_tray_ocr_action(_Host(), menu)
        return menu.items[0] if menu.items else (None, None)

    def test_就绪显示快捷键(self, svc):
        text, enabled = self._label(svc, True, True, "idle")
        assert "取字" in text
        assert "F2" in text.upper()
        assert enabled is True

    def test_关闭时置灰(self, svc):
        text, enabled = self._label(svc, False, False, "idle")
        assert "关闭" in text
        assert enabled is False

    def test_启动中置灰(self, svc):
        text, enabled = self._label(svc, False, True, "starting")
        assert "启动中" in text
        assert enabled is False

    def test_失败可点重试(self, svc):
        text, enabled = self._label(svc, False, True, "error", "取字服务意外退出")
        assert "失败" in text
        assert enabled is True

    def test_被占用置灰(self, svc):
        text, enabled = self._label(svc, False, True, "blocked", "原 F2 工具仍在运行")
        assert "占用" in text
        assert enabled is False

    def test_无服务实例时不崩(self):
        class _Host:
            _ocr_service = None
            _app_runtime = {"log": lambda *a, **k: None,
                            "logging": type("L", (), {"WARNING": 30})}

        class _Menu:
            def addAction(self, *a, **k):
                raise AssertionError("没有服务时不该加菜单项")

        from petcore.app.controls import ControlsDomain
        ControlsDomain._add_tray_ocr_action(_Host(), _Menu())   # 不抛异常即通过
