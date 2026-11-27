# -*- coding: utf-8 -*-
"""待办文案与时间戳格式化；管理窗口与岛共用同一套标签。

只做字符串投影，不读配置、不改提醒状态。时间戳格式化对无效值按各处
原有口径回落（stamp → 「未设有效时间」，day → None），不抛给界面。
"""
import datetime

# 值沿用配置与 compare 里的实际键：text / sound。
NOTIFY_LABELS = {"text": "仅文字", "sound": "文字＋提示音"}
# 重复规则的显示名，与 consts.TODO_REPEATS（配置真源）保持同一口径：
#   once=仅一次 / daily=每天 / workday=工作日
# 历史上这里曾用「周一至周五」，而下拉框曾用「不重复」，三处叫法不一致，
# 导致用户在下拉里选「不重复」、列表里却显示「仅一次」。
REPEAT_LABELS = {"once": "仅一次", "daily": "每天", "workday": "工作日"}
REPEAT_FALLBACK = "仅一次"


def stamp(value):
    """%Y-%m-%d %H:%M；传入 datetime 时直接格式化，避免时间戳往返。"""
    try:
        if isinstance(value, datetime.datetime):
            return value.strftime("%Y-%m-%d %H:%M")
        return datetime.datetime.fromtimestamp(value).strftime("%Y-%m-%d %H:%M")
    except (ValueError, TypeError, OverflowError, OSError):
        return "未设有效时间"


def stamp_two_line(value):
    """日期一行、时刻一行（%Y-%m-%d\\n%H:%M）。

    事件列专用：该列基础宽 204px，完整时间戳加起止时间单行放不下，
    所以日期与时刻分行显示。不要拿 stamp() 替代——少了换行会横向溢出。
    """
    try:
        if isinstance(value, datetime.datetime):
            return value.strftime("%Y-%m-%d\n%H:%M")
        return datetime.datetime.fromtimestamp(value).strftime("%Y-%m-%d\n%H:%M")
    except (ValueError, TypeError, OverflowError, OSError):
        return "未设有效时间"


def day(value):
    """时间戳 → 本地日期 isoformat；无效返回 None（日历不出错日期）。"""
    try:
        return datetime.datetime.fromtimestamp(value).date().isoformat()
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def snooze(value):
    """实际延后时间直接格式化；跨天时带日期，不让模型改写。"""
    at = datetime.datetime.fromtimestamp(value)
    return at.strftime("%H:%M" if at.date() == datetime.date.today() else "%m-%d %H:%M")


def notify_label(value):
    """提醒方式显示：只有显式的 text 才是「仅文字」，其余按实际默认声音显示。"""
    return NOTIFY_LABELS.get(value, NOTIFY_LABELS["sound"])


def repeat_label(value):
    """重复规则显示：未知（含缺省）按「仅一次」。"""
    return REPEAT_LABELS.get(value, REPEAT_FALLBACK)
