# 大肥鱼桌宠 — 文档总索引

> 按「使用指南 / 现行架构规范 / 历史归档」三级目录维护。日常开发与 AI 协作只读 `guides/` 与 `architecture/`，`archive/` 仅作历史溯源。

---

## 1. 使用与部署指南（`docs/guides/`）

| 文档 | 内容 |
|---|---|
| [免费视觉服务配置.md](guides/免费视觉服务配置.md) | 免费视觉 API 配置指引 |
| [声音系统交付文档.md](guides/声音系统交付文档.md) | 语音合成 / 翻唱系统部署与使用说明 |
| [RVC训练交付物.md](guides/RVC训练交付物.md) | RVC 音色训练产出与使用说明 |
| [RELEASE_NOTES_v1.3.0.md](guides/RELEASE_NOTES_v1.3.0.md) | v1.3.0 发布说明 |

## 2. 现行架构与工程规范（`docs/architecture/`）

| 文档 | 内容 |
|---|---|
| [ARCHITECTURE.md](architecture/ARCHITECTURE.md) | 架构分层、核心模块与红线说明 |
| [TESTING.md](architecture/TESTING.md) | 测试体系与隔离规范 |
| [LINTING.md](architecture/LINTING.md) | Ruff 最小基线与收紧策略 |
| [SILENT_EXCEPTIONS.md](architecture/SILENT_EXCEPTIONS.md) | 静默异常治理规范 |
| [HANDOFF.md](architecture/HANDOFF.md) | 工程交接摘要 |
| [能力框架.md](architecture/能力框架.md) | 能力规划框架（注：`feeds.py` 信息源方向已取消） |
| [人设并入伙伴方案.md](architecture/人设并入伙伴方案.md) | M2 收口方案：人设统一并入伙伴层 |
| [冲突排查.md](architecture/冲突排查.md) | M2 待收口：能力冲突矩阵 |
| [深层重复.md](architecture/深层重复.md) | M2 待收口：深层重复链路清单 |

## 3. 历史归档（`docs/archive/`）

包含过往多批次「50 条优化清单」、竞品项目对比、RVC/TTS 调研、历史代码排查记录（`行数勘误.md`、`巨型模块分层.md` 等），以及原 `tools/*.md` 下的 8 份历史模块拆分说明（共 45 份），仅作历史溯源，不作为当前派活依据。

---

## 明确不做（长期红线）

| 项 | 决定日期 | 原因 |
|---|---|---|
| **信息源（`feeds.py`）** | 2026-11-27 | 用户决定不做。原计划接入外部热榜与资讯源用于主动搭话，**该方向整体取消**，`能力框架.md` 里相关设计仅作历史记录，不要据此派活。 |
