# 洛雪音源外部插件目录

本仓库不再直接内置第三方洛雪音源 `.js` 脚本（避免第三方接口频繁失效与命名混乱），改由用户在本地按需放置。

## 放置位置（按优先级查找）

1. 环境变量 `DFY_LX_SOURCES_DIR` 指定的目录
2. 用户数据目录：`<程序目录>/data/lx-sources/*.js`（推荐，升级覆盖不丢）
3. 兼容目录：`<程序目录>/voice-server/lx-sources/*.js`

## 最小接口规范

- 标准 LX Music 自定义音源脚本（`.js`），通过 `globalThis.lx.on(EVENT_NAMES.request, handler)` 注册 `musicUrl` 回调；
- 由 `tools/lx_source_runner.js` 在 Node.js 沙箱中加载执行；
- `lx_source.py` 会自动扫描目录内所有 `.js` 并按可用优先级轮询回退。
