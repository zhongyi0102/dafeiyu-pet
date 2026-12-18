# -*- coding: utf-8 -*-
"""conftest.py — pytest 适配层（子进程模式）。

本项目原有 4 个回归测试是「模块顶层直接跑 assert + 打印 RESULT」的
脚本式测试（`python test_physics.py`），覆盖 195 个用例、长期稳定，
**不该为了换框架而重写**。

为什么用子进程而不是 import
--------------------------
这些脚本在模块顶层无条件执行：
    app = QApplication(sys.argv)

PySide6 不允许一个进程里创建第二个 QApplication
（RuntimeError: Please destroy the QApplication singleton ...）。
在同一个 pytest 进程里连续 import 三个 vision 相关测试必然崩。
试过 patch `__new__` / `__init__` / 模块属性，都拦不住
（错误在 `__new__` 阶段抛出，且 `from ... import` 已提前绑定名字）。

所以：每个脚本在**独立子进程**里跑，天然隔离 Qt 单例。
代价是每个脚本起一次 Python（约 1-2 秒），换来零侵入、零风险。

优点：
  1. 完全不改原脚本，`python test_physics.py` 行为一字不变
  2. 子进程崩溃不会带崩整个 pytest
  3. 每个脚本的 RESULT 行被解析成「通过/总数」，与手工跑一致

用法：
    .venv\\Scripts\\python.exe -m pytest            # 全部
    .venv\\Scripts\\python.exe -m pytest -k physics  # 只跑 physics
    .venv\\Scripts\\python.exe -m pytest -s          # 看原始输出
"""
import os
import re
import subprocess
import sys

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 脚本式测试：(文件名, 展示名, 是否计入基线)
# lookscreen_e2e 依赖外部视觉 API，网络波动会偶发失败，不计入基线。
SCRIPT_TESTS = [
    pytest.param("tests/scripts/test_physics.py", "physics", True, id="test_physics.py", marks=pytest.mark.integration),
    pytest.param("tests/scripts/test_region_select.py", "region_select", True, id="test_region_select.py", marks=pytest.mark.integration),
    pytest.param("tests/scripts/test_vision24b.py", "vision24b", True, id="test_vision24b.py", marks=pytest.mark.integration),
    pytest.param("tests/scripts/test_vision_style.py", "vision_style", True, id="test_vision_style.py", marks=pytest.mark.integration),
    pytest.param("tests/scripts/test_lookscreen_e2e.py", "lookscreen_e2e", False, id="test_lookscreen_e2e.py", marks=[pytest.mark.e2e, pytest.mark.live_api]),
]

# test_architecture.py 是纯 Python（不建 Qt），可以直接子进程跑
ARCH_TEST = ("tests/scripts/test_architecture.py", "architecture")

_RESULT_RE = re.compile(r"RESULT:\s*(\d+)\s*/\s*(\d+)")
_FAILED_RE = re.compile(r"FAILED:\s*(.+)")


def _run_script(script, timeout=300):
    """在子进程里跑一个脚本式测试，返回 (通过数, 总数, 失败明细, 输出)。

    环境变量沿用父进程（含 DFY_TEST_MODE 等），脚本自己会设
    DFY_APP_DIR 到临时目录，不会碰真实数据。
    """
    path = os.path.join(BASE, script)
    if not os.path.isfile(path):
        return 0, 0, ["脚本不存在: %s" % script], ""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        p = subprocess.run(
            [sys.executable, "-u", path],
            cwd=BASE, env=env, timeout=timeout,
            capture_output=True, text=True, encoding="utf-8",
            errors="replace",
        )
        out = (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return 0, 0, ["超时（%d 秒）" % timeout], ""
    except Exception as ex:
        return 0, 0, ["%s: %s" % (type(ex).__name__, ex)], ""

    m = _RESULT_RE.search(out)
    if not m:
        return 0, 0, ["输出里没有 RESULT 行（脚本可能崩了）"], out
    passed, total = int(m.group(1)), int(m.group(2))

    failed = []
    fm = _FAILED_RE.search(out)
    if fm:
        raw = fm.group(1).strip()
        if raw and raw.lower() != "none":
            failed = [x.strip() for x in raw.split(",") if x.strip()]
    # 数量对不上时补一条说明
    if passed < total and not failed:
        failed = ["%d 条未通过（详见脚本输出）" % (total - passed)]
    return passed, total, failed, out


def _case_id(script, label):
    return "%s::%s" % (label, script)


@pytest.mark.parametrize(
    "script,label,counted",
    SCRIPT_TESTS,
)
def test_script(script, label, counted):
    """跑一个脚本式回归测试。

    断言口径：脚本输出里的 `RESULT: N / M` 且 N == M。
    不计入基线的脚本（e2e）即使失败也只警告，不判红。
    """
    passed, total, failed, out = _run_script(script)
    if total == 0:
        if counted:
            pytest.fail("%s 未产出结果：%s" % (script, "; ".join(failed)))
        pytest.skip("%s 未产出结果（不计入基线）：%s"
                    % (script, "; ".join(failed)))
    if passed < total:
        msg = "%s: %d / %d 通过；失败项: %s" % (
            script, passed, total, ", ".join(failed) or "(未知)")
        if counted:
            pytest.fail(msg)
        pytest.skip("不计入基线 — " + msg)
    assert passed == total, "%s: %d / %d" % (script, passed, total)


@pytest.mark.unit
@pytest.mark.parametrize(
    "script,label", [ARCH_TEST], ids=["test_architecture.py"],
)
def test_architecture(script, label):
    """跑架构红线检查（test_architecture.py）。"""
    passed, total, failed, out = _run_script(script)
    if total == 0:
        pytest.fail("%s 未产出结果：%s" % (script, "; ".join(failed)))
    if passed < total:
        pytest.fail("%s: %d / %d 通过；%s"
                    % (script, passed, total, "; ".join(failed)))


def pytest_report_header(config):
    """会话开始打印一句说明，便于确认这是「子进程包装」模式。"""
    return ("dafeiyu-pet 回归测试（脚本式测试在独立子进程运行，"
            "避免 Qt 单例冲突）")
