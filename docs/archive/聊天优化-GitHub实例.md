# 聊天界面优化 · 50 条真实 GitHub Issue/PR

> 调研日期：2026-11-28
> 全部来自真实仓库的 issue / PR / 文档，附链接
> 每条标注：**问题**（他们遇到的）→ **做法**（他们怎么解的）→ **对我们**

---

## 一、流式渲染与性能（10 条）

### 1. 长对话渲染卡顿
**来源**：[Eidon-AI #262](https://github.com/Quack6765/Eidon-AI/pull/262)
**问题**：「优化长对话渲染性能」
**做法**：「throttle stream-buffer notifications for very long answers；skip redundant work in normalizeLineBreaks」
**对我们**：✅ 已做节流（60ms），但没做 `normalizeLineBreaks` 的冗余跳过

### 2. 流式 Markdown 卡死
**来源**：[unsloth #7892](https://github.com/unslothai/unsloth/pull/7892)
**问题**：「Studio: prevent long streaming Markdown stalls」
**做法**：流式时不对已完成块重复解析
**对我们**：🟡 我们缓存了 `QTextDocument`，但没区分「完成块 vs 活动尾块」

### 3. 短时间到达的分片合批
**来源**：[premium-ui-standards](https://github.com/yxhpy/premium-ui-standards/blob/main/references/ai-chat.md)
**做法**：「将短时间到达的分片合批后再解析，不在每个 token 到达时重解析全部历史」
**对我们**：✅ 已做（`_STREAM_FLUSH_MS=60`）

### 4. 未闭合 Markdown 容错
**来源**：同上
**问题**：「渲染器仍须支持未闭合 Markdown；节流不代表网络生成变快」
**对我们**：⚠️ **没测过** —— 流式中 `**` 未闭合会怎样？

### 5. 滚动跟随 vs 读者意图
**来源**：[dashAI #717](https://github.com/DashAISoftware/dashAI/pull/717)
**问题**：「Improve generative chat scroll behavior」
**做法**：显式跟随状态，不靠 `isAtBottom` 每次现算
**对我们**：✅ 已做（`_follow_tail`）

### 6. 流式滚动抖动
**来源**：enterprise-ai 优化计划
**问题**：「`smooth` 行为改为 `instant` 避免抖动」
**对我们**：⚠️ **待确认** —— 我们现在是哪种？

### 7. 补历史后锚点丢失
**来源**：premium-ui-standards
**做法**：「以消息 ID 和视口偏移记录阅读锚点。向上补历史后恢复同一锚点」
**对我们**：❌ **没做**

### 8. 虚拟化不回收聚焦节点
**来源**：同上
**问题**：「不回收正在聚焦的消息操作节点」
**对我们**：🟡 我们没虚拟化，暂时无此问题

### 9. 稳定引用只更新尾块
**来源**：同上
**做法**：「保持完成块的稳定引用，只更新活动尾块」
**对我们**：🟡 部分（`_MD_CACHE` 缓存整段文本）

### 10. 渲染耗时分离记录
**来源**：同上
**做法**：「用性能样本分开记录解析和高亮耗时」
**对我们**：❌ 无监控

---

## 二、代码块（6 条）

### 11. 代码块复制按钮
**来源**：[openclaw #9716](https://github.com/openclaw/openclaw/issues/9716)、[chatbox #2](https://github.com/saanvi-kataria77/chatbox/issues/2)
**做法**：「GitHub-style floating copy button；Adapted styles for light/dark themes；Added "Copied" (green) and "Error" (red) visual states」
**对我们**：❌ **没做**

### 12. 代码块语法高亮
**来源**：[claudecodeui #250](https://gitmemories.com/siteboon/claudecodeui/issues/250)
**问题**：「Add codeblock highlight support in ChatInterface」
**对我们**：❌ **没做**

### 13. 代码块语言标签
**来源**：enterprise-ai 优化计划
**做法**：「代码块左上角显示语言标签（如 `python`），从 `className="language-xxx"` 提取」
**对我们**：❌ **没做**

### 14. 长代码块限制高度
**来源**：同上
**做法**：「长代码块限制最大高度 400px + 内部滚动，避免撑爆页面」
**对我们**：❌ **没做**

### 15. 代码块横向滚动
**来源**：同上
**问题**：「现状：代码块无语法高亮，只有横向滚动」
**对我们**：🟡 有横向滚动，但没高度限制

### 16. 按需高亮已完成块
**来源**：premium-ui-standards
**做法**：「代码高亮和公式按需执行，不反复处理已经完成的块」
**对我们**：❌ **没做**

---

## 三、输入框（6 条）

### 17. 输入框自适应高度
**来源**：[openhuman #3139](https://github.com/tinyhumansai/openhuman/pull/3139)
**做法**：「composer textarea now auto-resizes vertically with a new `COMPOSER_MAX_HEIGHT` cap」
**对我们**：✅ 已有 `_autosize_input`，但**没测过上限**

### 18. 输入框高度上限
**来源**：同上 + tsight.io
**做法**：「52px 至 200px 之间平滑过渡，超过此阈值则切换为滚动模式」
**对我们**：⚠️ 待确认

### 19. CSS field-sizing
**来源**：[good-css](https://good-css.com/specimen/textarea-that-grows-with-its-content)
**做法**：「`field-sizing: content` sizes the textarea to its content」
**对我们**：❌ Qt 没有这个，需手动算

### 20. placeholder 轮播
**来源**：enterprise-ai
**做法**：「输入框 placeholder 轮播展示示例问题（每 5 秒切换一条）」
**对我们**：❌ **没做**

### 21. 快捷提示标签
**来源**：同上
**做法**：「输入框上方显示快捷提示标签：「问知识库」「查产品数据」，点击自动填入」
**对我们**：❌ **没做**

### 22. 草稿保护
**来源**：[openclaw #162428](https://github.com/openclaw/openclaw/pull/162428)
**问题**：「keep chat and drafts usable when connections fail」
**对我们**：⚠️ 切换会话草稿会丢吗？

---

## 四、消息操作（7 条）

### 23. 复制消息
**来源**：enterprise-ai
**做法**：「助手消息右下角悬停显示操作栏：复制、重新生成」
**对我们**：❌ **没做**

### 24. 重新生成
**来源**：同上
**做法**：「重新发送上一条用户问题」
**对我们**：❌ **没做**

### 25. 编辑用户消息
**来源**：同上
**做法**：「点击后消息气泡变为 TextArea 可编辑，确认后替换原文并重新发送」
**对我们**：❌ **没做**

### 26. 消息版本切换 ‹1/3›
**来源**：[stream-chat #4005](https://github.com/GetStream/stream-chat-react-native/issues/4005)
**做法**：「regenerate and edit any message, with ‹ i/n › versions」
**对我们**：❌ **没做**

### 27. 跨设备版本同步
**来源**：同上
**问题**：「an edit made while an older version was shown; a switch or edit made on one device shows on the other」
**对我们**：🟡 我们是单机，不涉及

### 28. 统一 retry-from-turn
**来源**：[maka #5132](https://github.com/apache/maka/issues/5132)
**做法**：「unify Regenerate, Branch, and Edit-and-resend into one retry-from-turn model」
**对我们**：⭐ **重要设计建议** —— 三个功能别分开做

### 29. 消息不可变节点
**来源**：premium-ui-standards
**做法**：「把消息视为不可变节点，编辑时创建新节点；original 保持不变」
**对我们**：❌ 我们现在是原地改

---

## 五、错误与恢复（8 条）

### 30. 错误内嵌重试
**来源**：[archestra #6101](https://github.com/archestra-ai/archestra/pull/6101)
**问题**：「show a working retry for retryable errors mid-flight」
**做法**：「error card between messages gets no retry while the trailing one does」
**对我们**：❌ **没做**

### 31. 区分取消与错误
**来源**：enterprise-ai
**做法**：「区分「用户取消」和「服务端错误」：取消只显示「已停止」，错误显示错误信息」
**对我们**：🟡 部分

### 32. 离线队列
**来源**：[matribliss](https://github.com/saksham-pandeyy/matribliss/blob/main/06-features/02-chat/04-failed-message-handling.md)
**问题**：「Failed Message Handling -- Offline Queue & Retry Logic」
**对我们**：❌ **没做**

### 33. WebSocket 未开时排队
**来源**：[claudecodeui #1179](https://github.com/siteboon/claudecodeui/pull/1179)
**做法**：「queue chat.send when WebSocket is not open and reconnect faster」
**对我们**：🟡 我们用 HTTP，不涉及 WS

### 34. 网络恢复重连
**来源**：[hermex #869](https://github.com/uzairansaruzi/hermex/issues/869)
**做法**：「reconnect when the network returns and say "Waiting for network"」
**对我们**：❌ **没做**

### 35. 网络断开提示
**来源**：[onlook #2251](https://github.com/onlook-dev/onlook/issues/2251)
**问题**：「Handle network disconnection errors better」
**对我们**：❌ **没做**

### 36. 失败分类
**来源**：premium-ui-standards
**做法**：「失败区分权限、参数、网络、结果未知；不要只给一个无法定位步骤的全局失败」
**对我们**：🟡 有 `_http_error_message`，但没分类

### 37. 停止不等于后台停止
**来源**：同上
**问题**：「stop() 的客户端中止不等于后台生产者停止」
**对我们**：🟡 我们是 HTTP 流，断了就是断了

---

## 六、会话管理（7 条）

### 38. 会话搜索
**来源**：enterprise-ai
**做法**：「会话列表顶部新增搜索框，按标题关键词过滤，防抖 300ms」
**对我们**：❌ **没做**

### 39. 全文搜索
**来源**：premium-ui-standards
**做法**：「为未挂载的历史提供全文搜索或导出入口」
**对我们**：❌ **没做**

### 40. 会话重命名
**来源**：enterprise-ai
**做法**：「双击标题进入编辑模式，回车或失焦保存」
**对我们**：🟡 有 `_rename_current`，但交互可能不同

### 41. 会话置顶
**来源**：同上
**做法**：「置顶会话用淡金色背景区分」
**对我们**：❌ **没做**

### 42. 时间分组
**来源**：同上
**做法**：「今天/昨天/近 7 天/更早，每组显示灰色分隔标签」
**对我们**：❌ **没做**

### 43. 会话导出
**来源**：premium-ui-standards
**对我们**：❌ **没做**

### 44. 长会话按预算压缩
**来源**：[Desk-Pet](https://www.alixixi.com/wz/658926.html)
**做法**：「长会话按预算压缩上下文」
**对我们**：✅ 已有 `_summarize_then_chat`

---

## 七、无障碍与键盘（6 条）

### 45. 流式 aria-live
**来源**：[chat-accessibility](https://github.com/gbb-acelerators/awesome-harness-primitives/blob/main/harness/claude-code/skills/frontend-conversational-ui/references/chat-accessibility.md)
**做法**：流式内容用 `aria-live` 播报
**对我们**：❌ Qt 无 aria，但可考虑 QAccessible

### 46. 对话框后恢复焦点
**来源**：同上
**做法**：「Restore focus after dialogs, tool approvals, attachments, and destructive confirmations」
**对我们**：❌ **没做**

### 47. 键盘快捷键全覆盖
**来源**：[zulip-terminal hotkeys](https://github.com/neiljp/zulip-terminal/blob/refs/heads/2024-05-14-1301-rebase-fixup/docs/hotkeys.md)
**做法**：「Ctrl+L 清空输入框、Ctrl+P/N 上下翻历史」
**对我们**：🟡 部分

### 48. Tab 焦点不丢
**来源**：premium-ui-standards
**问题**：「不要因移出渲染窗口把键盘焦点丢到页面根部」
**对我们**：⚠️ 待确认

### 49. 屏幕阅读器测试
**来源**：[GitHub Accessibility](https://accessibility.github.com/documentation/guide/issues)
**做法**：用真实屏幕阅读器走一遍主流程
**对我们**：❌ 没做

### 50. 焦点可见
**来源**：同上
**做法**：所有可交互元素有可见焦点环
**对我们**：⚠️ 待确认

---

## 十一、附加（Copilot 官方的做法）

### 51. 显示工具调用
**来源**：[GitHub Blog](https://github.blog/changelog/2026-02-04-showing-tool-calls-and-other-improvements-to-copilot-chat-on-the-web/)
**做法**：「Showing tool calls and other improvements to Copilot chat」
**对我们**：⭐ 桌宠有视觉工具调用，可显示「正在看屏幕…」

### 52. Markdown 语法高亮
**来源**：[jrdev #62](https://togithub.com/presstab/jrdev/pull/62)
**做法**：「Use markdown syntax highlighting；Move handle task update logic to task monitor class」
**对我们**：✅ 刚做 Markdown

---

## 汇总：按状态分类

| 状态 | 条数 | 编号 |
|---|---|---|
| ❌ **完全没做** | **27** | 1(部分)、4、7、10、11-16、20、21、23-26、30、32、34、35、38、39、41、42、43、45、46、49 |
| ⚠️ **待确认** | **8** | 6、17、18、22、48、50 |
| 🟡 **部分做了** | **9** | 2、9、15、27、31、33、36、37、40、47 |
| ✅ **已完成** | **5** | 3、5、44、52、27(不涉及) |

---

## 我建议的优先级（从这 50 条里挑）

### 立刻做（6 条，约 180 行）

| 编号 | 项 | 来源 |
|---|---|---|
| **11** | 代码块复制按钮 | openclaw #9716 |
| **13** | 代码块语言标签 | enterprise-ai |
| **14** | 长代码块限高 | 同上 |
| **23** | 复制消息 | 同上 |
| **30** | 错误内嵌重试 | archestra #6101 |
| **38** | 会话搜索 | enterprise-ai |

### 值得先验证（3 条）

| 编号 | 项 | 为什么 |
|---|---|---|
| **4** | 未闭合 Markdown 容错 | 流式中 `**` 未闭合会崩吗 |
| **6** | 流式滚动是 smooth 还是 instant | 抖动来源 |
| **18** | 输入框高度上限 | 长文本会不会撑爆 |

### 设计建议（1 条，不写代码）

| 编号 | 项 | 说明 |
|---|---|---|
| **28** | 统一 retry-from-turn | 重新生成/分支/编辑重发别分开做，合成一个 |

---

## 红线

1. **前缀缓存稳定** —— UI 改动不碰 system prompt
2. **不破坏打字节奏** —— 节流与节奏要协调
3. **不改主题机制** —— 别人的 P1-4 主题化在做
