# 测试

## 一条命令跑全部

```powershell
$dir = 'E:\dafeiyu-pet'
& "$dir\.venv\Scripts\python.exe" -m pytest
```

**期望输出**：

```
tests/test_regression.py::test_script[test_physics.py] PASSED            [ 16%]
tests/test_regression.py::test_script[test_region_select.py] PASSED      [ 33%]
tests/test_regression.py::test_script[test_vision24b.py] PASSED          [ 50%]
tests/test_regression.py::test_script[test_vision_style.py] PASSED       [ 66%]
tests/test_regression.py::test_script[test_lookscreen_e2e.py] SKIPPED    [ 83%]
tests/test_regression.py::test_architecture[test_architecture.py] PASSED [100%]

5 passed, 1 skipped in 5.75s
```

---

## 常用命令

```powershell
$py = 'E:\dafeiyu-pet\.venv\Scripts\python.exe'

& $py -m pytest                      # 全部
& $py -m pytest -k physics           # 只跑 physics
& $py -m pytest -k architecture      # 只跑架构红线
& $py -m pytest -s                   # 看脚本原始输出
& $py -m pytest --tb=long            # 完整堆栈
```

**单个脚本仍可直跑**（行为与以前一字不变）：

```powershell
& $py -u E:\dafeiyu-pet\test_physics.py
```

---

## 测试清单

| 脚本 | 用例数 | 计入基线 | 内容 |
|---|---|---|---|
| `test_physics.py` | 45 | ✅ | 弹簧/甩抛/重力/多屏边界/宠物互撞 |
| `test_region_select.py` | 29 | ✅ | 框选区域的坐标换算与边界 |
| `test_vision24b.py` | 65 | ✅ | 视觉面板控件与联动 |
| `test_vision_style.py` | 56 | ✅ | 视觉风格配置与渲染 |
| `test_architecture.py` | 4 项红线 | ✅ | Qt 边界、函数/文件行数预算 |
| `test_lookscreen_e2e.py` | 5 | ❌ | 端到端看屏，**依赖外部视觉 API**，网络波动会偶发失败 |

**基线合计：195 个用例**（45 + 29 + 65 + 56）。

---

## 为什么用子进程

原有 4 个测试是「模块顶层直接跑 assert + 打印 RESULT」的脚本式测试，
覆盖 195 个用例、长期稳定，**不该为了换框架而重写**。

但它们在模块顶层无条件执行：

```python
app = QApplication(sys.argv)
```

PySide6 **不允许一个进程里创建第二个 QApplication**：

```
RuntimeError: libshiboken: Please destroy the QApplication singleton
              before creating a new QApplication instance.
```

在同一个 pytest 进程里连续 import 三个 vision 相关测试必然崩。

试过的方案（都不可行）：

| 方案 | 结果 |
|---|---|
| patch `QApplication.__new__` | `TypeError: __new__ is not safe, use QGuiApplication.__new__` |
| patch `QApplication.__init__` | 错误在 `__new__` 阶段抛出，拦不住 |
| patch `QtWidgets.QApplication` 模块属性 | `from ... import` 已提前绑定名字，来不及 |

**最终方案：每个脚本在独立子进程里跑**。

| 优点 | 说明 |
|---|---|
| 零侵入 | 原脚本一行不改，`python test_physics.py` 行为不变 |
| 隔离 | Qt 单例天然隔离，子进程崩溃不带崩 pytest |
| 一致 | 解析脚本的 `RESULT: N / M` 行，与手工跑口径相同 |

代价：每个脚本起一次 Python（约 1-2 秒），全部跑完 5.75 秒，可接受。

---

## 失败时的输出

故意让 `test_physics.py` 挂一条，pytest 会精确指出：

```
E   Failed: test_physics.py: 44 / 45 通过；失败项: ['缺省用默认值']
```

---

## 测试隔离（必须）

所有脚本都自己设隔离目录，**不碰真实数据**：

```python
TESTDIR = os.path.join(tempfile.gettempdir(), "physics-verify")
os.environ["DFY_APP_DIR"] = TESTDIR      # 配置/聊天/记忆全在这里
os.environ["DFY_BUNDLE_DIR"] = APP       # 素材和代码从正式目录读
os.environ["DFY_TEST_MODE"] = "1"        # 不弹窗
```

新写测试时必须沿用这个模式，并断言 `consts.APP_DIR == TESTDIR`。

---

## 与其它检查的分工

| 工具 | 管什么 | 命令 |
|---|---|---|
| `ruff` | 语法级真 bug（未定义名、重复字典键、未用导入） | `python -m ruff check .` |
| `test_architecture.py` | 结构纪律（Qt 边界、行数预算） | 已含在 pytest 里 |
| 4 个回归测试 | 行为正确性（195 用例） | 已含在 pytest 里 |

**改完代码应全跑**：`ruff check .` + `pytest`。
