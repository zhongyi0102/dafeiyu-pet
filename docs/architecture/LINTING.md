# 代码检查（ruff 基线）

只开 **pyflakes（F）级规则**：抓真 bug，不管代码风格。

## 用法

```powershell
$dir = 'E:\dafeiyu-pet'
$py  = Join-Path $dir '.venv\Scripts\python.exe'

# 全项目检查
& $py -m ruff check .

# 只看统计
& $py -m ruff check . --statistics

# 只查某个文件
& $py -m ruff check petcore/chat.py
```

**期望输出：`All checks passed!`**

---

## F 级规则抓什么

| 规则 | 含义 | 真实案例 |
|---|---|---|
| **F821** | 未定义名 | `vision.py` 里用了 `time.time()` 但没 `import time` → 运行期 `NameError` |
| **F601** | 字典键重复 | `idle_rubeye` 定义了两次，后者的 `duration: 1.0` 静默覆盖前者 `10.0` → 动作只播 1 秒 |
| **F811** | 重复定义 | 同名 import 出现两次，后者覆盖前者 |
| **F401** | 未用导入 | 无害，但会拖慢启动、误导阅读 |
| **F841** | 未用变量 | 有时是真漏用（赋值了但忘了用） |

**不开** E/W（行长、空白等风格规则），避免给存量代码制造格式噪音。

---

## 豁免策略

`pyproject.toml` 的 `per-file-ignores` 里逐文件登记存量豁免，每条写明原因：

| 豁免 | 原因 |
|---|---|
| `F405` on `桌宠.py` / `petcore/*.py` | `from petcore.consts import *` 的固有产物，不是真 bug |
| `F401` on `consts.py` | 拆模块后刻意 re-export，供 star-import 继续拿到 |
| `F401/F841/F811` on 大文件 | 存量未用导入，逐条清理属独立批次 |

**收紧节奏**：清理一批，就删掉对应豁免条目。目标是把 `per-file-ignores` 缩到只剩 `F405`（那个是设计决定，去不掉）。

---

## 为什么不开更多规则

参考项目（MerZlin/dsh-pet-indesktop，3417 stars）的策略：
- 批 0a 建立基线时**只选 F 规则**，让 `ruff check` 立刻全绿
- 不改任何存量代码
- 后续结构优化批次逐条清理，同步收紧配置

本项目的做法相同。等 F 级稳定后，再考虑加 `I`（isort，导入排序）等低风险规则。
