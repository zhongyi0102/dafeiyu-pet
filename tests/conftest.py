# -*- coding: utf-8 -*-
"""conftest.py — pytest 共享 fixture。

提供两类东西：
  1. 隔离环境（临时 APP_DIR，绝不碰真实数据）
  2. 可复用的假对象（FakePet / FakeApp），供 mixin 方法测试用

设计原则：
  - 只测**行为**，不测实现细节（不 assert 内部字段名）
  - 每个测试独立，不依赖执行顺序
  - 需要 Qt 的测试自己建 QApplication（session 级共享）
"""
import os
import sys

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

# 隔离默认 APP_DIR：在 pytest 收集任何测试模块前就设置，避免某测试顶层先
# 导入 petcore.consts 时 DFY_APP_DIR 尚未就绪、APP_DIR 被固化为真实项目目录。
if not os.environ.get("DFY_APP_DIR"):
    import tempfile
    _ISOLATED_DEFAULT_APP = os.path.join(tempfile.gettempdir(), "dfy-pytest-default-app")
    os.makedirs(_ISOLATED_DEFAULT_APP, exist_ok=True)
    os.environ["DFY_APP_DIR"] = _ISOLATED_DEFAULT_APP

# Qt 单例（多个测试共用）
_QT_APP = [None]


def get_qapp():
    """取或建唯一的 QApplication。

    注意：PySide6 不允许建第二个实例，所以这里做单例缓存。
    测试之间共用同一个 app，各自管理自己的 widget 生命周期。
    """
    if _QT_APP[0] is not None:
        return _QT_APP[0]
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    _QT_APP[0] = app
    return app


@pytest.fixture()
def isolated_app_dir(tmp_path):
    """隔离的 APP_DIR。

    用法：
        def test_xxx(isolated_app_dir):
            import petcore.consts as C
            assert C.APP_DIR == isolated_app_dir
    """
    d = str(tmp_path / "app")
    os.makedirs(d, exist_ok=True)
    return d


@pytest.fixture()
def tmp_cfg_dir(tmp_path):
    """给需要自己造 config.json 的测试用的目录。"""
    d = str(tmp_path / "cfg")
    os.makedirs(d, exist_ok=True)
    return d


class FakePet:
    """最小假宠物：只实现被测代码会用到的属性/方法。

    不继承 QWidget——被测的 mixin 方法多数只读
    `self.pet.cfg` / `self.pet.voice_cfg()` 等，不需要真窗口。
    """

    def __init__(self, cfg=None, voice=None):
        self.cfg = dict(cfg or {})
        self._voice = dict(voice or {})
        self.said = []          # 记录 say() 被调了什么
        self.mood_calls = []    # 记录 _mood_action 调用
        self._work_state = "idle"

    def voice_cfg(self):
        return dict(self._voice)

    def say(self, text):
        self.said.append(text)

    def _mood_action(self, *args, **kwargs):
        self.mood_calls.append((args, kwargs))

    def set_work_state(self, state):
        self._work_state = state

    def self_on_turn(self):
        pass


@pytest.fixture()
def fake_pet():
    return FakePet()


def pytest_report_header(config):
    """会话开始打印一句说明，便于确认这是「子进程包装」模式。"""
    return ("dafeiyu-pet 回归测试（脚本式测试在独立子进程运行，"
            "避免 Qt 单例冲突）")


def pytest_sessionfinish(session, exitstatus):
    """进程退出前统一释放遗留 Qt 顶层窗口，避免 Windows PySide6 析构 0xC0000409。"""
    if "PySide6.QtWidgets" not in sys.modules:
        return
    try:
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is not None:
            _QT_APP[0] = app
            for w in list(app.topLevelWidgets()):
                try:
                    w.close()
                    w.deleteLater()
                except Exception:
                    pass
            app.processEvents()
            app.quit()
    except Exception:
        pass
