# -*- coding: utf-8 -*-
"""conftest.py — pytest 会话级配置。

用例本体在 tests/test_regression.py（pytest 不从 conftest 收集用例，
只从这里读 hook）。这里只保留会话开始的说明输出。
"""


def pytest_report_header(config):
    """会话开始打印一句说明，便于确认这是「子进程包装」模式。"""
    return ("dafeiyu-pet 回归测试（脚本式测试在独立子进程运行，"
            "避免 Qt 单例冲突）")
