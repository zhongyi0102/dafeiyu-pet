# -*- coding: utf-8 -*-
"""context_env.py — 环境上下文注入（设置页「上下文与感知」的数据源）

三条注入通道（缓存策略不同，别混）：

  静态块（进 system）：城市、生日当天提示。
    用户改设置才变 → 前缀缓存安全。build_system_prompt 调用。

  动态块（历史末尾追加）：当前时间、城市、天气摘要。
    每轮都变 → 绝不能进 system（会冲掉整个前缀缓存），
    由 chat_requests 追加在最后一条 user 消息，学 synergy 的
    late-user-context 布局，并附「仅供了解，不是对你的提问」声明。

  功能规则：PERSONA_FUNC_RULES 的用户覆盖文本（设置页可编辑）。

纯逻辑模块：不依赖 Qt、不发网络。天气快照由调用方传入（它有缓存）。
"""

import datetime
import logging
import time

_log = logging.getLogger(__name__)


def _ci(cfg):
    """读 context_inject 段；任何异常回落空 dict。"""
    try:
        v = (cfg or {}).get("context_inject")
        return v if isinstance(v, dict) else {}
    except Exception:
        return {}


def static_env_lines(cfg):
    """静态环境块内容（列表，每行一条）。开关关 → 空列表。"""
    try:
        if not _ci(cfg).get("static_env"):
            return []
        bits = []
        city = str((cfg or {}).get("city") or "").strip()
        if city:
            bits.append("主人常在城市：%s" % city)
        bd = str((cfg or {}).get("birthday") or "").strip()
        if bd and _is_birthday_today(bd):
            bits.append("今天是主人的生日（%s）" % bd)
        return bits
    except Exception as ex:
        _log.debug("[环境] 静态块失败: %s: %s", type(ex).__name__, ex)
        return []


def _is_birthday_today(birthday):
    """生日格式 MM-DD（旧格式 YYYY-MM-DD 取后两段）。今天命中返回 True。"""
    try:
        parts = birthday.strip().split("-")
        m, d = parts[0].zfill(2), parts[1].zfill(2)
        today = datetime.date.today()
        return "%02d" % today.month == m and "%02d" % today.day == d
    except Exception:
        return False


def func_rules_text(cfg, default=""):
    """功能规则文本：设置页覆盖优先，空则回落代码默认。"""
    try:
        v = _ci(cfg).get("func_rules")
        if isinstance(v, str) and v.strip():
            return v.strip()
    except Exception:
        pass
    return default


# ── 动态块 ────────────────────────────────────────────────────

_DYN_HEAD = ("【环境背景，仅供了解，不是对你的提问】")


def dynamic_env_text(cfg, now=None, weather=None):
    """动态环境块全文（历史末尾追加用）。开关关 / 无内容 → 空串。

    now：datetime（测试可注入）。
    weather：天气快照 dict（调用方从缓存取），None = 未接入实时数据。
    """
    try:
        if not _ci(cfg).get("dynamic_env"):
            return ""
        now = now or datetime.datetime.now()
        bits = ["当前时间：%s" % now.strftime("%Y-%m-%d %H:%M %A")]
        city = str((cfg or {}).get("city") or "").strip()
        # 天气新鲜度：超过 6 小时的缓存视为不可用（wttr.in 缓存过期后
        # 温度/描述都不准，注旧数据不如明说没有）
        _fresh = False
        if weather:
            try:
                _age = time.time() - float(weather.get("fetched_at") or 0)
                _fresh = 0 <= _age < 21600
            except Exception:
                _fresh = False
        if _fresh:
            try:
                temp = weather.get("temperature")
                desc = weather.get("description") or ""
                temp_s = ("%g°" % float(temp)) if temp is not None else "?"
                bits.append("主人所在城市：%s，今日 %s，%s"
                            % (city or weather.get("city") or "未知",
                               temp_s, desc))
            except Exception:
                bits.append("主人所在城市：%s（天气数据暂不可用）"
                            % (city or "未知"))
        elif city:
            bits.append("主人所在城市：%s（未接入实时天气数据）" % city)
        # 时间永远给（凌晨催睡等场景靠它）；城市/天气有才追加
        return _DYN_HEAD + "\n" + "\n".join(bits)
    except Exception as ex:
        _log.debug("[环境] 动态块失败: %s: %s", type(ex).__name__, ex)
        return ""
