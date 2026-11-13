# 本地取字（用户自建工具迁入）

## 功能边界

原工具：`E:\_Data\Tools\ocr-tool\ocr_translate.py`，用户确认是自建源码。
迁入：`E:\dafeiyu-pet\tools\ocr_translate.py`。

保留 Tkinter 框选和结果窗口、原完整行文本、编辑、置信度、自动复制、手动复制、Esc / Ctrl+W 关闭窗口。
Ctrl+F2 仍退出 OCR 子服务，不退出桌宠。不改变原空结果清空剪贴板与固定临时截图的行为。

仅增加桌宠通用设置中的取字快捷键；默认 F2，验证新组合后切换并保存，Ctrl+F2 保留。
系统 RegisterHotKey 冲突可检测；其他程序使用全局钩子的占用无法保证全面检测。

## 运行与数据

- 唯一日常入口仍是 `E:\dafeiyu-pet\大肥鱼桌宠.exe` 源码启动器。
- OCR 使用项目内 `.ocr-venv` 独立环境（Python 3.11，与原工具一致），不更改桌宠 `.venv`。
- OCR 数据在 `DFY_APP_DIR\ocr_data`（日常为 `E:\dafeiyu-pet\ocr_data`），配置与截图不与桌宠文件混用。
- 首次启动只迁移旧配置 `auto_copy`；已有新配置不覆盖。
- 原服务还在运行时不重复启动；停用原自启动必须在验收后的独立切换阶段进行。
- 子服务使用标准输入/输出管道接收快捷键和菜单命令；不开放网络端口。
- 管理进程管道关闭时 OCR 子服务退出；桌宠只清理自己创建的服务。
- `DFY_TEST_MODE=1` 不启动服务、不注册热键、不截图、弹窗或写真实剪贴板。

## 依赖隔离

`tools/ocr_requirements.txt` 记录原工具主要版本。独立环境保留 RapidOCR 1.4.4 和 PP-OCRv4 模型。
看屏 OCR 仍是桌宠环境中的 RapidOCR 1.2.3 / PP-OCRv3，源文件、模型和流程不改。

依赖许可：RapidOCR Apache-2.0，ONNX Runtime MIT，keyboard MIT，pyperclip BSD，Pillow MIT-CMU；原依赖包中的许可文件一并保留。
环境属于本机依赖，不提交 Git。运行环境创建与依赖准备不等于业务 EXE 打包或发布。
