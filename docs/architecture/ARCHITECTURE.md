# 现行架构与红线守卫（tests/scripts/test_architecture.py）

把「靠人记住」的目录边界与体积纪律变成机器断言，CI 每次 push/PR 自动执行，红了就是架构倒退。

```powershell
$dir = 'E:\dafeiyu-pet'
& "$dir\.venv\Scripts\python.exe" -m ruff check .
& "$dir\.venv\Scripts\python.exe" -u "$dir\tests\scripts\test_architecture.py"
& "$dir\.venv\Scripts\python.exe" -m pytest -m "not live_api" -q
```

**期望输出**：`ruff` 0 errors、`test_architecture.py` **`RESULT: 8 / 8`**、`pytest` 全绿（含 195/195 脚本基线）。

---

## 一、11 个领域子包与分层边界

| 子包 | 职责 | 层级 |
|---|---|---|
| `petcore/config/` | 配置默认值、字段定义、校验与迁移、事务提交 | 底层领域包（禁反向导入上层 UI） |
| `petcore/memory/` | 记忆存储、提取、隐私过滤、日记 | 底层领域包 |
| `petcore/todo/` | 待办存储、提醒引擎/门禁/策略、表单规则与投递通道 | 底层领域包 |
| `petcore/vision/` | 截屏视觉分析、元素定位、本地 OCR、框选 | 底层领域包 |
| `petcore/proactive/` | 主动关心、需求引擎、场景自动化、主动搭话 | 底层领域包 |
| `petcore/voice/` | 语音合成、翻唱管线、洛雪音源加载（外部插件） | 底层领域包 |
| `petcore/island/` | 灵动岛视图/面板/手势绘制、歌词解析、看屏避让算法 | 表现与交互层 |
| `petcore/pet/` | 宠物窗口、组合渲染器（`PetRenderer` / `PetFrameTurnController`）、动作播放/调度、交互/趴窗、物理引擎、换装 | 表现与交互层 |
| `petcore/chat/` | 聊天窗口、提示词构建、流式处理、消息视图/主题/模型选择 | 表现与交互层 |
| `petcore/app/` | 应用状态、托盘/菜单控制、看屏避让监控（`ScreenAvoidMonitor`）、多宠社交协调器（`SocialCoordinator`） | 应用编排层 |
| `petcore/settings/` | Schema 声明式绑定引擎（`schema.py` / `schema_binder.py`）与各设置页 | 设置 UI 层 |

- **静态数据外置**：核心台词、动作表、主题与人设词库已抽离至 `assets/data/*.json`，由零 Qt 模块 `petcore/data_loader.py` 加载。
- **重资产与可选依赖**：换装图统一为 WebP；洛雪音源 `.js` 改为外部目录加载；`pyproject.toml` 已拆分为核心依赖 + `[project.optional-dependencies]`（`ocr` / `voice-server` / `dev`）。

---

## 二、8 项架构守卫（`tests/scripts/test_architecture.py`）

| 编号 | 检查项 | 规则摘要 |
|---|---|---|
| 红线 1 | 纯逻辑层不依赖 Qt | `physics.py`、`lyrics.py`、`weather_cn.py`、`data_loader.py`、`settings/schema.py`、`chat/prompt_builder.py`、`todo/form_rules.py`、`todo/reminder_policy.py` 禁止导入 PySide6/PyQt |
| 红线 2 | 单函数行数预算 | 默认上限 `BUDGET_FUNC`，豁免仅限纯数据表/顺序敏感主循环 |
| 红线 3 | 文件行数预算 | 限制单文件总行数，防止巨型脚本反弹 |
| 红线 4 | 拆分模块运行态符号完整 | AST 静态审计拆分模块真实运行态命名空间，防止漏导入 |
| 红线 5 | 禁止新增 `*_mixin.py` | 仅冻结 5 个内聚 `petcore/vision/*_mixin.py`；新功能一律组合注入（`PetRenderer`、`PetFrameTurnController`、`ScreenAvoidMonitor`、`SocialCoordinator` 为范例） |
| 红线 6 | 业务文件体积棘轮 | 新业务文件一律 ≤ 25 KB（按 LF 归一化字节计数）；存量白名单只许降、不许反弹 |
| 红线 7 | 底层领域子包依赖方向 | 6 个底层领域子包严禁反向导入 `settings`、`app`、`pet.window`、`chat`、`island.widget`、`island.controller` |
| 附加 | 豁免清单有效性 | 校验 `FUNC_EXEMPT` / `FILE_EXEMPT` 指向的符号与文件仍存在，防止豁免腐化 |

---

## 三、CI 与质量分工

GitHub Actions（`.github/workflows/ci.yml`）在每次 push / PR 自动执行：
1. `ruff check .` — 语法与静态缺陷检查
2. `tests/scripts/test_architecture.py` — 8 项架构红线守卫
3. `pytest tests/test_settings_schema.py -k packaging_manifest` — `桌宠.spec` 打包清单完整性检查
4. `pytest -m "not live_api"` — 全量本地单元与集成回归（含 195/195 脚本基线）

---

## 四、预算变更纪律

预算**只许降不许涨**。确需上调时必须：
1. 在提交信息里写明理由与实测数据；
2. 同步更新 `tests/scripts/test_architecture.py` 的对应限额；
3. 严禁通过删除或跳过检查放行。
