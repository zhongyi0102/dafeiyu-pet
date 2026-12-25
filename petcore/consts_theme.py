# -*- coding: utf-8 -*-
"""聊天窗口主题色板与 Primitive Design Tokens（从 consts.py 拆出）。"""
import html
import re
from PySide6.QtGui import QFontMetrics, QPalette
from PySide6.QtWidgets import QApplication

# ===== 聊天窗口主题（改这里就能换肤；会自动跟随系统深浅色） =====
CHAT_FONT_FAMILY = "Microsoft YaHei UI"
CHAT_CODE_FONT = "Consolas, 'Cascadia Mono', 'Courier New', monospace"

# 宠物显示名（聊天窗口顶栏可双击改名；这是默认值）
PET_NAME_DEFAULT = "大肥鱼"

# ===== 设计令牌：三级字号 =====
CHAT_FONT_SIZE = 14          # 正文（对齐 QQ 的 14px）
CHAT_TITLE_SIZE = 15         # 标题（会话名、空状态标题）
CHAT_SMALL_SIZE = 11         # 辅助（时间戳、提示）
CHAT_USAGE_SIZE = 12         # 用量行（比辅助略大，保证可读）

# ===== 设计令牌：圆角分级 =====
CHAT_RADIUS_SM = 6           # 小控件（按钮、标签）
CHAT_RADIUS_MD = 10          # 气泡
CHAT_RADIUS_LG = 12          # 容器（输入区卡片）

CHAT_BUBBLE_RADIUS = 16               # 气泡主圆角（方案 B）
CHAT_BUBBLE_TIP = 4                   # 气泡尖端圆角（指向头像那侧，对齐 QQ）
CHAT_BUBBLE_MAXW_RATIO = 0.72         # 气泡最大宽 = 聊天区宽度 × 该比例
CHAT_BUBBLE_PAD = (15, 11, 15, 11)     # 左 上 右 下（窄窗与长消息留白更清爽）
CHAT_BUBBLE_MAXW = 460
CHAT_BUBBLE_GAP = 13                   # 气泡之间的间距（对齐 QQ 的宽松感）
CHAT_AVATAR_SIZE = 36
CHAT_EMPTY_AVATAR = 150               # 空白状态头像（约 120px 高）
CHAT_LEFT_WIDTH = 220                 # 左栏默认宽（旧配置兼容）
CHAT_LEFT_COLLAPSED = 34              # 收起后的窄条宽
CHAT_LEFT_MIN = 160                   # 左栏可拖拽的最小宽度
CHAT_LEFT_MAX = 400                   # 左栏可拖拽的最大宽度
CHAT_LEFT_DEFAULT = 220               # 左栏默认宽度（可拖拽后）
CHAT_TOP_BAR_H = 54                   # 聊天顶部栏高度
CHAT_MIN_WIDTH = 560                  # 窗口最小宽度，避免内容被挤
CHAT_INPUT_MIN_H = 80                 # 输入框默认高度（对齐 QQ 的宽松输入区）
CHAT_INPUT_MAX_LINES = 6              # 最多 6 行自动增高

from petcore.data_loader import load_json as _load_json

_THEME_DATA = _load_json("themes.json")

# 空白状态的欢迎语（傲娇风，随机取一条）
CHAT_EMPTY_GREETINGS = _THEME_DATA["CHAT_EMPTY_GREETINGS"]

# ============================================================================
# ===== Primitive Design Tokens（原始设计令牌）=====
# 借鉴 Saas UI 3.x 三层 token 结构（Primitive → Semantic → Component）。
# 这里只定义「原始值」，不直接被界面使用；语义层见 CHAT_THEME_*，
# 组件层见 theme_qss() / chat_qss() / chat_bubble_qss()。
#
# 命名与数值对齐 Saas UI 3.x 的 chakra-preset 原始令牌：
#   - 间距基数 4px（0.25rem）
#   - 圆角 sm/md/lg = 4/6/8px
#   - 字号 2xs~3xl = 11~24px
# ============================================================================

# 间距（键为 Saas UI 的 token 名，值为像素）
# 用法：SPACE[2] == 8
SPACE = {
    0.5: 2, 1: 4, 2: 8, 3: 12, 4: 16,
    5: 20, 6: 24, 8: 32, 10: 40, 12: 48,
}

# 圆角（像素）
RADIUS = {
    "2xs": 2, "xs": 3, "sm": 4, "md": 6,
    "lg": 8, "xl": 12, "2xl": 16, "3xl": 24,
}

# 字号（像素）。与现有 CHAT_FONT_SIZE / CHAT_TITLE_SIZE 等并存，不替换。
FONT_SIZE = {
    "2xs": 11, "xs": 12, "sm": 13, "md": 14,
    "lg": 16, "xl": 18, "2xl": 20, "3xl": 24,
}

# 行高（倍数，Qt 里换算成 setLineHeight 或 QSS line-height）
LINE_HEIGHT = {
    "2xs": 1.25, "xs": 1.33, "sm": 1.4,
    "md": 1.44, "lg": 1.5,
}

# 边框宽度（像素）
BORDER = {
    "xs": 0.5, "sm": 1, "md": 2, "lg": 4,
}

# 动效时长（毫秒）
DURATION = {
    "fast": 150, "normal": 200, "slow": 300,
}

# 透明度阶梯（Saas UI 的 whiteAlpha / blackAlpha 阶梯）
ALPHA = {
    50: 0.04, 100: 0.06, 200: 0.08,
    300: 0.16, 400: 0.24, 500: 0.36,
}


CHAT_THEME_LIGHT = _THEME_DATA["CHAT_THEME_LIGHT"]
CHAT_THEME_DARK = _THEME_DATA["CHAT_THEME_DARK"]

THEME_MODE_CHOICES = (
    ("跟随系统", "auto"),
    ("浅色模式", "light"),
    ("深色模式", "dark"),
)

_THEME_MODE = "auto"
# 使用共享可变字典作为全应用唯一事实来源：原地 update() 后所有模块的引用自动同步
_CHAT_THEME = dict(CHAT_THEME_LIGHT)


def _detect_system_theme():
    """按系统调色板判断深浅色。"""
    try:
        app = QApplication.instance()
        if app is not None:
            pal = app.palette()
            if pal.color(QPalette.ColorRole.Window).lightness() < 128:
                return CHAT_THEME_DARK
    except Exception:
        pass
    return CHAT_THEME_LIGHT


def apply_theme_mode(mode=None):
    """切换并原地刷新全局 _CHAT_THEME（auto / light / dark），返回当前主题字典。"""
    global _THEME_MODE
    if mode in ("auto", "light", "dark"):
        _THEME_MODE = mode
    if _THEME_MODE == "dark":
        target = CHAT_THEME_DARK
    elif _THEME_MODE == "light":
        target = CHAT_THEME_LIGHT
    else:
        target = _detect_system_theme()
    _CHAT_THEME.clear()
    _CHAT_THEME.update(target)
    return _CHAT_THEME


def chat_detect_theme():
    """返回当前生效主题（优先尊重用户手动选择的 light/dark，auto 时跟随系统）。"""
    return apply_theme_mode(_THEME_MODE)


# chat_qss 已抽到 petcore/qss_chat.py（纯 QSS 字符串，与配置无关）。
# 这里保留同名 re-export，全项目 ``consts.chat_qss(...)`` 的调用点无需改动。
from petcore.chat.qss import chat_qss   # noqa: F401


# 气泡圆角：主 16px，指向头像那侧 5px（方案 B）
# 用户气泡在右侧 → 右下尖；助手气泡在左侧 → 左下尖
_R_TL = CHAT_BUBBLE_RADIUS
_R_TR = CHAT_BUBBLE_RADIUS
_R_BR = CHAT_BUBBLE_RADIUS
_R_BL = CHAT_BUBBLE_RADIUS
_USER_RADIUS = "%dpx %dpx %dpx %dpx" % (_R_TL, _R_TR, CHAT_BUBBLE_TIP, _R_BL)
_PET_RADIUS = "%dpx %dpx %dpx %dpx" % (_R_TL, _R_TR, _R_BR, CHAT_BUBBLE_TIP)


def chat_bubble_qss(role, t=None):
    """单个气泡的样式。用户气泡右下尖，助手气泡左下尖。"""
    t = t or _CHAT_THEME
    if role == "user":
        return ("QFrame#Bubble{background:%s;border-radius:%s;}"
                "QLabel#BubbleText{color:%s;font-size:%dpx;font-family:'%s';}" % (
                    t["user_bg"], _USER_RADIUS, t["user_fg"], CHAT_FONT_SIZE,
                    CHAT_FONT_FAMILY))
    if role == "error":
        return ("QFrame#Bubble{background:%s;border:1px solid %s;"
                "border-radius:%dpx;}"
                "QLabel#BubbleText{color:%s;font-size:%dpx;font-family:'%s';}" % (
                    t["error_bg"], t["error_border"], CHAT_BUBBLE_RADIUS,
                    t["error_fg"], CHAT_FONT_SIZE, CHAT_FONT_FAMILY))
    if role == "note":
        return ("QFrame#Bubble{background:%s;border:1px solid %s;"
                "border-radius:%dpx;}"
                "QLabel#BubbleText{color:%s;font-size:%dpx;font-family:'%s';}" % (
                    t["note_bg"], t["note_border"], CHAT_BUBBLE_RADIUS,
                    t["note_fg"], CHAT_SMALL_SIZE, CHAT_FONT_FAMILY))
    # 助手气泡：无边框纯白（对齐 QQ，边框会让气泡显脏）
    return ("QFrame#Bubble{background:%s;border:none;border-radius:%s;}"
            "QLabel#BubbleText{color:%s;font-size:%dpx;font-family:'%s';}" % (
                t["pet_bg"], _PET_RADIUS,
                t["pet_fg"], CHAT_FONT_SIZE, CHAT_FONT_FAMILY))


_CHAT_CODE_RE = re.compile(r"```([^\n`]*)\n?(.*?)```", re.S)


def _html_escape_text(s):
    if not s:
        return ""
    return html.escape(s, quote=False).replace("\n", "<br>")


def chat_render_html(text):
    """纯文本 → 气泡 HTML：``` 代码块用等宽字体，普通段落保留换行与舒适行距"""
    text = text or ""
    t = _CHAT_THEME
    out = []
    pos = 0
    for m in _CHAT_CODE_RE.finditer(text):
        before = text[pos:m.start()]
        if before:
            out.append(_html_escape_text(before))
        code = m.group(2)
        out.append(
            "<pre style=\"font-family:%s;background:%s;margin:6px 0;padding:8px;"
            "border-radius:6px;white-space:pre-wrap;\">%s</pre>" % (
                CHAT_CODE_FONT, t["code_bg"], html.escape(code, quote=False)))
        pos = m.end()
    tail = text[pos:]
    if tail or not out:
        out.append(_html_escape_text(tail))
    return "<div style=\"line-height:1.52;\">%s</div>" % "".join(out)


def chat_text_width(text, font):
    """按纯文本估算气泡宽度（代码块按等宽近似）"""
    try:
        fm = QFontMetrics(font)
        w = 0
        for line in (text or "").splitlines() or [""]:
            plain = line.strip("`")
            w = max(w, fm.horizontalAdvance(plain))
        # 上限取「固定上限」与「聊天区宽度 × 比例」中较小者，
        # 这样窗口拉宽时气泡不会跟着无限变宽，窄窗口时也不溢出。
        limit = CHAT_BUBBLE_MAXW
        try:
            app = QApplication.instance()
            area = 0
            if app is not None:
                for wd in app.topLevelWidgets():
                    obj = wd.objectName() if hasattr(wd, "objectName") else ""
                    if obj == "ChatRoot" and wd.isVisible():
                        area = wd.width()
                        break
            if area > 200:
                limit = min(CHAT_BUBBLE_MAXW,
                            int(area * CHAT_BUBBLE_MAXW_RATIO))
        except Exception:
            pass
        return min(limit, max(80, w + 12))
    except Exception:
        return 240


