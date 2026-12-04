# 架构红线（test_architecture.py）

把「靠人记住」的结构约定变成机器可校验的断言。红了就是架构倒退。

```powershell
$dir = 'E:\dafeiyu-pet'
& "$dir\.venv\Scripts\python.exe" -u "$dir\test_architecture.py"
```

**期望输出：`RESULT: 4 / 4`**

---

## 三条红线

### 红线 1：纯逻辑层不依赖 Qt

`physics.py` / `lyrics.py` / `weather_cn.py` 必须能在没有 Qt 的环境下 import。

**为什么**：它们是纯算法，被 UI 层调用。反向依赖会让单元测试被迫拉起 Qt（慢且容易在无显示器环境崩）。

**已验证**：`physics.py` 只 `import math`，`lyrics.py` 只 `logging`/`re`。

---

### 红线 2：单函数行数预算 = 100

超过 100 行的函数读完要滚好几屏，维护成本陡增。

**当前豁免 9 项**（`FUNC_EXEMPT`），都是「行数来自数据量而非职责混杂」：

| 函数 | 行数 | 为什么不拆 |
|---|---|---|
| `qss_chat.chat_qss` | 302 | 全是 QSS 规则字符串，拆开改颜色要跳好几处 |
| `config_defaults.default_config` | 125 | 纯字段清单 |
| `config_fields._merge_remind_extras` | 124 | 逐字段校验清单（线性） |
| `config_validate._migrate_chat_params` | 122 | 同上 |
| `vision.model_caps` | 108 | 模型能力判定表（纯映射） |
| `physics.step_body` | 116 | 物理积分主循环，顺序敏感；有 45 个用例兜底 |
| `screen_vision.analyze_screen` | 116 | 已按阶段调用子函数，主函数是流程串联 |
| `settings._apply_window_qss` | 103 | QSS 字符串拼接 |
| `gptsovits_server.tts_stream` | 107 | FastAPI 端点，拆开要跨函数传 6-7 个参数 |

---

### 红线 3：文件行数预算 = 3500

超过 3500 行的模块该拆了。

**当前豁免 4 项**（`FILE_EXEMPT`，正在拆分中，预算按实测设定）：

| 文件 | 行数 |
|---|---|
| `petcore/chat.py` | 3454 |
| `petcore/consts.py` | 2942 |
| `petcore/pet_window.py` | 2789 |
| `petcore/settings.py` | 2108 |

---

### 附加：豁免清单有效性

检查 `FUNC_EXEMPT` / `FILE_EXEMPT` 里的条目是否还存在。

**为什么**：函数改名或删掉后，豁免不会自动失效，预算会**悄悄放宽**。这条检查防止「豁免清单腐化」。

---

## 预算只许降不许涨

确实该涨时：

1. 在**提交信息**里写清理由与实测数据
2. **同步上调**本文件的 `BUDGET_*` 或豁免清单
3. **不许**靠删检查放行

---

## 排除范围

| 排除 | 原因 |
|---|---|
| `.venv` / `voice-server` / `data` / `sprites` 等 | 第三方/运行时数据/素材 |
| `tools/asset-tools` / `tools/voice-debug` | 一次性素材与音色调试脚本 |
| `tools/make_frames.py` 等 9 个 | 纯开发脚本，不进产品运行路径 |

**产品运行时依赖的 tools 脚本仍受检查**：`gptsovits_server.py`、`voxcpm_server.py`、`rvc_server.py`、`ocr_translate.py`。

---

## 踩过的坑（写在代码注释里）

**`ast.parse` 失败不能静默跳过**。

第一版用 `try: ast.parse() except SyntaxError: return`，结果测试时给 `physics.py` 写入了 BOM，解析失败 → 红线 1 静默跳过 → **显示全绿但实际没检查**。

现在 `_parse_or_none()` 会打印 `[WARN]`，且红线 1 把「解析失败」本身算作违规。

---

## 与 ruff 的分工

| 工具 | 管什么 |
|---|---|
| `ruff check .` | 语法级真 bug（未定义名、重复字典键、未用导入） |
| `test_architecture.py` | 结构纪律（Qt 边界、函数/文件行数预算） |
| 4 个回归测试 | 行为正确性（195 用例） |

三者互补，改完代码应全跑。
