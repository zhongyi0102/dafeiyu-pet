# 静默异常（except: pass）的分类与处理

## 现状（2026-12 审计）

| 指标 | 数值 |
|---|---|
| `try` 块总数 | 1354 |
| 静默 `except ... pass` | **422 处（31%）** |
| 有日志的 `except` | 305 处 |
| **裸 `except:`** | **0 处** ✅ |

裸 `except:` 为 0 是好现象——全部写了 `Exception`，不会误吞
`KeyboardInterrupt` / `SystemExit`。

---

## 关键结论：绝大多数不该改

用 ast 把 422 处按「try 块里在干什么」分类：

| 类别 | 处数 | 是否该改 |
|---|---|---|
| UI 可选操作（样式/几何/滚动/剪贴板） | 约 200 | ❌ 不该 |
| 属性探测（`getattr`/`hasattr`） | 54 | ❌ 不该 |
| 配置读取（有默认值兜底） | 29 | ❌ 不该 |
| IO 操作（清理临时文件等） | 23 | ❌ 多半不该 |
| 窗口几何恢复 | 21 | ❌ 不该 |
| **嵌套 try 里保护「日志调用本身」** | **17** | ❌ **正确写法** |
| **嵌套 try 里吞掉业务操作** | **12** | ⚠️ 需逐个看 |
| 其他 | 265 | 混合，多数是 UI |

**嵌套 try 里的两种性质必须分清**：

```python
# ✅ 正确：保护日志调用本身（log 崩了不能连带崩业务）
except Exception as ex:
    try:
        log("[模块] 失败: %s" % ex, logging.ERROR)
    except Exception:
        pass          # ← 合理，日志设施不该是新的故障点

# ⚠️ 需要看：吞掉的是业务操作
except Exception as ex:
    log("[模块] 主流程失败", logging.ERROR)
    try:
        self._fallback()      # ← 回退也失败就彻底没线索
    except Exception:
        pass
```

---

## 实际修掉的 2 处（2026-12）

12 处「嵌套吞业务」里，只有 2 处真的会掩盖问题：

### 1. `petcore/chat.py` 流式双层回退

```python
# 修复前
except Exception as ex:
    log("[聊天] 流式节流失败，退回直渲染", logging.WARNING)
    try:
        ChatRequestDomain._on_chunk(self, text)
    except Exception:
        pass          # ← 这段文字彻底丢失，无任何记录

# 修复后：记下丢失的字数
    except Exception as ex2:
        log("[聊天] 直渲染也失败，本段文字丢失（%d 字）: %s: %s"
            % (len(text or ""), type(ex2).__name__, ex2), logging.ERROR)
```

**后果**：用户看到回复缺一段，但日志里查不到原因。

### 2. `petcore/chat_audio.py` 翻唱写回失败后的回退

```python
# 修复前
except Exception as ex:
    log("[翻唱] 写回发起会话失败", logging.ERROR)
    try:
        self._activate_session(user_sid)   # 尽力回用户会话
    except Exception:
        pass          # ← 界面卡在错误会话，无任何记录

# 修复后
    except Exception as ex2:
        log("[翻唱] 回退到用户会话 %s 也失败，界面可能停留在错误会话: %s: %s"
            % (user_sid, type(ex2).__name__, ex2), logging.ERROR)
```

**后果**：用户看到界面停在错误会话，以为是程序 bug。

---

## 其余 10 处为什么保留

| 位置 | 保留理由 |
|---|---|
| `memory_extract.py:265` | 发 Qt 信号失败的保护（信号本身不该崩） |
| `diary.py:209` | 清理临时文件失败（上层已记 ERROR） |
| `settings_partner.py:243` | UI 状态设置失败（上层已记异常） |
| `桌宠.py:1314` | 弹错误框失败（日志已记，且 `raise` 会抛出） |
| `chat.py:1215/1312` | 装饰性 UI（文本格式/语音提示） |
| `chat_audio.py:27` | 气泡不支持时的文字退化 |
| `consts.py:445` | logging 初始化失败时写 stderr |
| `app_reminders.py:910` | 普通属性赋值，失败概率极低 |
| `tools/rvc_convert_cli.py:33` | 写 stdout 失败（CLI 退出前的最后一句） |

---

## 判断规则（新增代码时用）

遇到 `except: pass` 时问三个问题：

1. **失败后用户会看到什么异常现象？**
   - 无感（样式没生效、滚动位置不对）→ 可以静默
   - 有感的错乱（缺字、卡在错误状态、功能不工作）→ **必须记日志**

2. **这是第一层失败，还是回退路径的失败？**
   - 第一层失败通常已有日志
   - **回退路径失败是最容易漏的**——它意味着「已经出问题了，又没救回来」

3. **记日志本身会不会成为新的故障点？**
   - 会（比如 logging 未初始化）→ 用嵌套 try 保护，这是正确写法

---

## 审计脚本（可复用）

```powershell
$py = 'E:\dafeiyu-pet\.venv\Scripts\python.exe'
& $py -c @"
import ast, io, os
BASE = r'E:\dafeiyu-pet'
SKIP = {'.venv','.ocr-venv','__pycache__','voice-server','data','sprites','tests'}
for root,dirs,names in os.walk(BASE):
    dirs[:] = [d for d in dirs if d not in SKIP]
    for n in names:
        if not n.endswith('.py') or n.startswith('_'): continue
        p = os.path.join(root,n)
        src = io.open(p,'r',encoding='utf-8',errors='replace').read()
        try: tree = ast.parse(src)
        except SyntaxError: continue
        rel = os.path.relpath(p,BASE)
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler):
                if len(node.body)==1 and isinstance(node.body[0], ast.Pass):
                    print('%s:%d' % (rel, node.lineno))
"@
```

配合 `ast` 判断 try 块内容，区分「日志保护」与「业务吞掉」。

---

## 结论

**422 处静默异常不是 422 个 bug**。

- 410 处是刻意的「尽力而为」（UI 可选、有默认值兜底、日志保护）
- 12 处是嵌套回退失败，其中 **2 处真的会掩盖问题**（已修）

盲目全改会引入风险（把正常降级改成崩溃），**分类后精确修**才是正确做法。
