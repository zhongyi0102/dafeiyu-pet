# -*- coding: utf-8 -*-
"""主动搭话的情绪状态面板（P2）。

把 needs_engine 里用户看不到的三个需求值 + 渴望度可视化，
让用户理解「她为什么现在话多 / 为什么一直不说」。

职责单一：只负责渲染，不推进引擎、不改配置。
数据来源由调用方传入（通常是 app 的 _pro_needs 实例 + _pro_state）。
"""

# 三个需求的显示元信息：(字段名, 中文名, 说明, 颜色)
NEEDS = (
    ("miss", "想念", "多久没和你说话", "#e8734a"),
    ("social", "社交", "想有人陪着", "#4a86e8"),
    ("curious", "好奇", "想知道你在做什么", "#9b59b6"),
)

# 冲动值的显示分档
_LEVELS = (
    (0.75, "很想说话", "#d93025"),
    (0.45, "有点想", "#d08a00"),
    (0.20, "还好", "#1a7f37"),
    (0.00, "安静", "#8a8f9c"),
)


def level_text(impulse):
    """把冲动值转成一句人话。"""
    try:
        v = max(0.0, min(1.0, float(impulse or 0.0)))
    except Exception:
        v = 0.0
    for th, text, color in _LEVELS:
        if v >= th:
            return text, color
    return "安静", "#8a8f9c"


def bar_html(name, value, color, desc=""):
    """生成一条需求的进度条 HTML（Qlabel rich text 用）。"""
    try:
        v = max(0.0, min(1.0, float(value or 0.0)))
    except Exception:
        v = 0.0
    pct = int(round(v * 100))
    # 用嵌套 div 模拟进度条：外层灰底，内层彩色按比例
    tip = ("　%s" % desc) if desc else ""
    return (
        '<div style="margin:2px 0;">'
        '<span style="color:#2f3542;font-size:11px;">%s</span>'
        '<span style="color:#8a8f9c;font-size:10px;">%s</span>'
        '<div style="background:#eef1f6;border-radius:3px;height:6px;'
        'margin-top:2px;">'
        '<div style="background:%s;border-radius:3px;height:6px;'
        'width:%d%%;"></div>'
        '</div>'
        '<span style="color:#8a8f9c;font-size:10px;">%d%%</span>'
        '</div>'
        % (name, tip, color, pct, pct))


def render(needs_snapshot, impulse=None, desire=None,
           cooldown_left=None, used_today=None, daily_max=None):
    """把状态渲染成完整 HTML。

    needs_snapshot: dict，含 miss / social / curious（0~1）
    impulse:        当前净冲动值（0~1），None 表示还没算
    desire:         渴望度（0~1）
    cooldown_left:  剩余冷却秒数，None 表示不在冷却
    used_today:     今日已开口次数
    daily_max:      每日上限
    """
    try:
        snap = needs_snapshot or {}
        parts = []

        # ① 三个需求条
        for key, name, desc, color in NEEDS:
            parts.append(bar_html(name, snap.get(key, 0.0), color, desc))

        # ② 冲动值 + 渴望度
        if impulse is not None:
            text, color = level_text(impulse)
            try:
                iv = max(0.0, min(1.0, float(impulse)))
            except Exception:
                iv = 0.0
            parts.append(
                '<div style="margin-top:8px;padding-top:6px;'
                'border-top:1px solid #eef1f6;">'
                '<span style="color:#2f3542;font-size:11px;">当前冲动</span>'
                '<span style="color:%s;font-size:11px;font-weight:bold;">'
                '　%s（%d%%）</span></div>' % (color, text, int(iv * 100)))

        if desire is not None:
            try:
                dv = max(0.0, min(1.0, float(desire)))
            except Exception:
                dv = 0.0
            if dv > 0:
                parts.append(
                    '<div style="margin-top:2px;">'
                    '<span style="color:#2f3542;font-size:11px;">憋着的渴望</span>'
                    '<span style="color:#8a8f9c;font-size:10px;">'
                    '　考虑过但没开口，攒着</span>'
                    '<span style="color:#d08a00;font-size:11px;'
                    'font-weight:bold;">　%d%%</span></div>' % int(dv * 100))

        # ③ 计数与冷却
        foot = []
        if used_today is not None and daily_max:
            foot.append("今日已开口 %d / %d 次" % (int(used_today), int(daily_max)))
        if cooldown_left is not None:
            try:
                m = int(max(0, int(cooldown_left)) // 60)
                if m > 0:
                    foot.append("冷却中，还要 %d 分钟" % m)
            except Exception:
                pass
        if foot:
            parts.append(
                '<div style="margin-top:6px;color:#8a8f9c;font-size:10px;">'
                + "　·　".join(foot) + "</div>")

        return "".join(parts)
    except Exception:
        return ""
