# -*- coding: utf-8 -*-
"""ui_style.py — 设置页/聊天页反复用到的单行内联样式。

这些样式原先在各页面里逐字重复（`color:#8a8f9c;font-size:11px;` 出现
24 次，其余 9 种模式共 49 处）。集中成函数后，改配色只改一处。

只收「纯静态、无变量拼接」的那几种；带主题变量或运行时计算的样式
仍留在调用点——它们本来就不该被固定成常量。

用法::

    from petcore import ui_style
    label.setStyleSheet(ui_style.HINT)          # 灰字提示
    label.setStyleSheet(ui_style.ERROR)         # 红字报错
    label.setStyleSheet(ui_style.OK)            # 绿字成功
"""

# 灰字提示（最常用：说明、状态、占位提示）
HINT = "color:#8a8f9c;font-size:11px;"
# 灰字提示 + 左侧缩进（跟在表单行下面，与输入框对齐）
HINT_INDENT = "color:#8a8f9c;font-size:11px;margin-left:22px;"
# 灰字提示 + 极小缩进
HINT_TIGHT = "color:#8a8f9c;font-size:11px;margin-left:2px;"
# 报错
ERROR = "color:#d93025;font-size:11px;"
# 成功
OK = "color:#1a7f37;font-size:11px;"
# 警告（Key 格式等「不是错但不该忽略」）
WARN = "color:#d08a00;font-size:11px;"
# 次要正文（比 HINT 深一点）
NOTE = "color:#777;font-size:11px;"
# 强调链接色
LINK = "color:#5686fe;font-size:12px;"
# 透明背景的滚动区
SCROLL_FLAT = "QScrollArea { background: transparent; border: none; }"
# 无边框图标按钮
ICON_PLAIN = "background:transparent;border:none;font-size:20px;"
