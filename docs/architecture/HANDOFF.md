# 大肥鱼桌宠 — 现行工程交接文档

> 更新时间：2026-12-18
> 用途：供新会话快速了解当前仓库状态、已完成重构里程碑与本轮止损边界。

---

## 一、项目现状

| 项 | 值 |
|---|---|
| 项目路径 | `E:\dafeiyu-pet` |
| 技术栈 | Python 3.13（`.venv`）+ PySide6 |
| GitHub | `https://github.com/zhongyi0102/dafeiyu-pet`（`main`） |
| 启动方式 | `E:\dafeiyu-pet\大肥鱼桌宠.exe` 源码启动器 → `.venv\Scripts\pythonw.exe "桌宠.py"` |
| CI 门禁 | `.github/workflows/ci.yml`（`ruff` + 架构 8/8 + `桌宠.spec` 清单 + `pytest -m "not live_api"`） |
| 回归基线 | `ruff` 0 errors；`test_architecture.py` **8 / 8**；全量 `pytest` **977 passed**（含 195/195 脚本基线） |

---

## 二、已完成重构总览（M1–M4 + A-1–A-4）

| 阶段 | 核心成果 |
|---|---|
| **M1 工程治理** | 根目录测试并入 `tests/scripts/` 并加 marker；接入 `ruff` + 架构棘轮 + GitHub Actions CI；文档三级归档（`guides/`、`architecture/`、`archive/`）；清理调试残留 |
| **M2 减法瘦身** | 伙伴/人设配置迁移单测收口；5 份静态数据外置至 `assets/data/*.json`（经零 Qt `petcore/data_loader.py` 加载）；30 张换装 PNG 转 WebP（8.79 → 1.93 MB，-78.1%）；第三方洛雪音源 `.js` 迁出主库 |
| **M3 领域子包化** | 扁平 `petcore/` 重组为 11 个领域子包（`config` / `memory` / `todo` / `vision` / `proactive` / `island` / `voice` / `pet` / `chat` / `app` / `settings`），完成全库导入切换并清除全部 100 个过渡兼容桩 |
| **M4 设置与依赖分层** | 新增零 Qt `petcore/settings/schema.py` 与 `schema_binder.py`；拆解 `settings/proactive.py`、`settings/chat.py`、`settings/vision.py`；`pyproject.toml` 拆分 `ocr` / `voice-server` / `dev` 可选依赖；补齐 `桌宠.spec` 打包清单守卫 |
| **A-1 窗口与交互拆解** | 拆解 `pet/window.py`（→ `input_events.py` + `physics_bridge.py`）、`app/controls.py`（→ `menus.py` + `capture_guard.py`）、`pet/interactions.py`（→ `perch.py`） |
| **A-2 聊天链路拆解** | 拆解 `chat/requests.py`（→ 零 Qt `prompt_builder.py` + `stream_handler.py`，移出大文件白名单）；拆解 `chat/window.py` 并消除 `chat/ui_mixin.py`（→ `layout_ui.py`、`scroll_theme.py`、`message_view.py`、`model_picker.py`） |
| **A-3 灵动岛与提醒拆解** | 拆解 `island/widget.py`（→ `panels.py` + `gesture_paint.py`）、`todo/form.py`（→ 零 Qt `form_rules.py` + `form_sections.py`）、`todo/app_reminder_delivery.py`（→ 零 Qt `reminder_policy.py` + `delivery_channels.py`，移出大文件白名单） |
| **A-4 重型 Mixin 组合化** | 消除最后 2 个跨层重型 Mixin：`pet/render_mixin.py` → `PetRenderer` + `PetFrameTurnController`；`app/social_mixin.py` → `ScreenAvoidMonitor` + `SocialCoordinator`；`FROZEN_MIXINS` 降至 **5** |

---

## 三、本轮止损线（刻意不动，后续按需推进）

1. **5 个内聚 `petcore/vision/*_mixin.py`**：保持在 `FROZEN_MIXINS` 冻结白名单内，不新增新 Mixin 即可。
2. **存量高内聚大文件**：`petcore/voice/tts.py`（53 KB）、`petcore/proactive/engine.py`（46 KB）、`桌宠.py`（55 KB）已由红线 6 体积棘轮锁死只许降不许涨，待后续有明确功能改动时再顺手拆分。
3. **打包发布**：日常本机使用源码启动器，打包 / tag / Release 仅在用户明确要求时执行。
