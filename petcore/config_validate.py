# -*- coding: utf-8 -*-
"""config_validate.py — 配置的迁移与逐字段校验编排。

从 ``petcore.consts`` 拆出（原 3354–4221 行）。职责：把任意读到的
config dict 迁移到当前结构，返回 ``(cfg, changed, issues)``。

拆分原则
--------
原 ``migrate_and_validate`` 是一个 676 行的单函数，按配置分区顺序执行。
这里按**同一顺序**拆成若干 ``_migrate_*`` 子步骤，用一个小的可变状态
（``_Ctx``）串起来。拆的是「可读性」，不是「执行顺序」——顺序与原实现
逐行对应，任何一步都不能挪位置（后者依赖前者写入的 cfg 值）。

单字段的校验器在 ``config_fields.py``；本文件只管「按什么顺序跑」。
"""

import logging

from petcore import config_defaults as _CD
from petcore.config_fields import (      # noqa: F401  对外仍可从这里取
    _Ctx,
    _coerce_pet,
    _is_number,
    _merge_remind_extras,
    _valid_hhmm,
)
from petcore.config_validate_media import (   # noqa: F401
    _migrate_partner,
    _migrate_vision,
)
from petcore.config_validate_pet import (     # noqa: F401
    _migrate_features,
    _migrate_pets,
    _migrate_proactive,
    _migrate_scalars,
    _migrate_ui_prefs,
)
def _consts():
    """延迟取 consts 模块，规避与 re-export 垫片的循环导入。"""
    from petcore import consts
    return consts



CONFIG_VERSION = _CD.CONFIG_VERSION
VALID_MODES = _CD.VALID_MODES


def _valid_sizes():
    """尺寸档位取值，来自 consts.SIZE_LEVELS（延迟取，规避循环导入）。"""
    return tuple(_consts().SIZE_LEVELS.values())

default_config = _CD.default_config
_default_features = _CD._default_features
_default_pet = _CD._default_pet
_default_reminders = _CD._default_reminders
_default_remind_extras = _CD._default_remind_extras
_default_usage = _CD._default_usage
default_pet_name = _CD.default_pet_name
_migrate_legacy_features = _CD._migrate_legacy_features



def _migrate_chat(ctx):
    c = _consts()
    """max_tokens / animation_tiers / 强度 / chat_migrated / chat_base/model / ui_sections"""
    raw, cfg, issues = ctx.raw, ctx.cfg, ctx.issues

    # reply_style 已移除（回复长度由人设控制）；旧配置里的值直接忽略

    # max_tokens：单次回复上限
    mt = raw.get("max_tokens")
    if isinstance(mt, int) and not isinstance(mt, bool) and c.MAX_TOKENS_MIN <= mt <= c.MAX_TOKENS_MAX:
        cfg["max_tokens"] = mt
    else:
        if mt is not None:
            issues.append("max_tokens")
        ctx.changed = True

    # ===== 默认值升级：旧默认 → 新默认（聊天 max_tokens）=====
    if cfg.get("max_tokens") == c._OLD_MAX_TOKENS_DEFAULT \
            and c._OLD_MAX_TOKENS_DEFAULT != c.MAX_TOKENS_DEFAULT:
        cfg["max_tokens"] = c.MAX_TOKENS_DEFAULT
        ctx.changed = True
        c.log("默认值升级：max_tokens %s → %s（用户未手动修改过）"
            % (c._OLD_MAX_TOKENS_DEFAULT, c.MAX_TOKENS_DEFAULT))

    # animation_tiers：small/medium/large 三层概率
    at = raw.get("animation_tiers")
    if isinstance(at, dict):
        for k in c.ANIMATION_TIERS_DEFAULT:
            v = at.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0:
                cfg["animation_tiers"][k] = float(v)
            elif v is not None:
                issues.append("animation_tiers.%s" % k)
            else:
                ctx.changed = True
    else:
        if at is not None:
            issues.append("animation_tiers")
        ctx.changed = True

    # 转向 / 代码动作强度（0~1）
    for key, default in (("turn_strength", c.TURN_STRENGTH_DEFAULT),
                         ("action_strength", c.ACTION_STRENGTH_DEFAULT)):
        v = raw.get(key)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and 0.0 <= float(v) <= 1.0:
            cfg[key] = float(v)
        elif v is not None:
            issues.append(key)
        else:
            ctx.changed = True

    # chat_migrated：旧配置迁移标记（只做一次）
    _cm = raw.get("chat_migrated")
    if isinstance(_cm, bool):
        cfg["chat_migrated"] = _cm

    # chat_base / chat_model：聊天接口地址与模型（字符串，空则用内置默认）
    for _ck in ("chat_base", "chat_model"):
        _cv = raw.get(_ck)
        if isinstance(_cv, str):
            cfg[_ck] = _cv.strip()[:300]
        elif _cv is not None:
            issues.append(_ck)

    # 迁移：旧配置只有 ds_api_key，没有 chat_base/chat_model 时不算问题，
    # 由 App 启动时按 DS_BASE_URL / DS_MODEL 填入界面（见 _chat_cfg）

    # ui_sections：设置页可收缩区块状态（只影响显示）
    _us = raw.get("ui_sections")
    if isinstance(_us, dict):
        for _k2 in ("persona", "vision_rule", "vision_advanced", "chat_model"):
            if isinstance(_us.get(_k2), bool):
                cfg["ui_sections"][_k2] = _us[_k2]

    # balance.provider：余额来源（auto / deepseek / zhipu）
    _bp = raw.get("balance")
    if isinstance(_bp, dict):
        _pv = _bp.get("provider")
        if isinstance(_pv, str) and _pv.lower() in ("auto", "deepseek", "zhipu"):
            cfg["balance"]["provider"] = _pv.lower()
        elif _pv is not None:
            issues.append("balance.provider")

    # balance_full：满额基准已废弃（档位判断移除），旧字段读取时忽略


def _migrate_dicts(ctx):
    c = _consts()
    """3) 字典类字段：usage / reminders / remind_extras"""
    raw, cfg, issues = ctx.raw, ctx.cfg, ctx.issues

    u = raw.get("usage")
    if isinstance(u, dict):
        for k in cfg["usage"]:
            v = u.get(k, 0)
            if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
                cfg["usage"][k] = v
            else:
                issues.append("usage.%s" % k)
    elif u is not None:
        issues.append("usage")

    rem = raw.get("reminders")
    if isinstance(rem, dict):
        for kind in c.REMINDERS:
            item = rem.get(kind)
            if not isinstance(item, dict):
                if item is not None:
                    issues.append("reminders.%s" % kind)
                continue
            on = item.get("on", True)
            if isinstance(on, bool):
                cfg["reminders"][kind]["on"] = on
            else:
                issues.append("reminders.%s.on" % kind)
            # 每类独立间隔；缺省用该类默认（喝水45/起身60/护眼30）
            m = item.get("min", c.DEFAULT_REMIND_MIN_BY_KIND[kind])
            if isinstance(m, int) and not isinstance(m, bool) and 1 <= m <= 600:
                # 旧默认值自动升级：值恰好等于旧默认（说明用户没改过）才升
                if kind in c._OLD_REMIND_MIN_BY_KIND:
                    old = c._OLD_REMIND_MIN_BY_KIND[kind]
                    new = c.DEFAULT_REMIND_MIN_BY_KIND.get(kind, old)
                    if m == old and old != new:
                        m = new
                        ctx.changed = True
                cfg["reminders"][kind]["min"] = m
            else:
                issues.append("reminders.%s.min" % kind)
    elif rem is not None:
        issues.append("reminders")

    # remind_extras：气泡/提示音/免打扰/待办/定时/计数
    _merge_remind_extras(cfg, raw.get("remind_extras"), issues)


def _migrate_window_geometry(ctx):
    """4) 窗口位置与尺寸：聊天窗口 + 设置/记忆/台词编辑窗口。"""
    raw, cfg, issues = ctx.raw, ctx.cfg, ctx.issues

    cw = raw.get("chat_window")
    if isinstance(cw, dict):
        ok_geo = True
        geo = {}
        for k in ("x", "y", "w", "h"):
            v = cw.get(k)
            if isinstance(v, int) and not isinstance(v, bool):
                geo[k] = v
            else:
                ok_geo = False
                issues.append("chat_window.%s" % k)
        if ok_geo and geo["w"] > 0 and geo["h"] > 0:
            cfg["chat_window"] = geo
    elif cw is not None:
        issues.append("chat_window")

    # 4.1) 其他窗口的位置/尺寸（设置 / 记忆 / 台词编辑）
    for _wkey in ("win_settings", "win_memory", "win_persona_lines"):
        _wg = raw.get(_wkey)
        if isinstance(_wg, dict):
            _ok = True
            _geo = {}
            for k in ("x", "y", "w", "h"):
                v = _wg.get(k)
                if isinstance(v, int) and not isinstance(v, bool):
                    _geo[k] = v
                else:
                    _ok = False
                    issues.append("%s.%s" % (_wkey, k))
            if _ok and _geo["w"] > 0 and _geo["h"] > 0:
                cfg[_wkey] = _geo
        elif _wg is not None:
            issues.append(_wkey)


def _migrate_chat_params(ctx):
    c = _consts()
    """4.85) 对话参数 + 侧栏 + 记忆语义 + 版本号。"""
    raw, cfg, issues = ctx.raw, ctx.cfg, ctx.issues

    _hm = raw.get("history_msg_limit")
    if isinstance(_hm, int) and not isinstance(_hm, bool):
        cfg["history_msg_limit"] = max(c.HISTORY_MSG_MIN,
                                       min(c.HISTORY_MSG_MAX, int(_hm)))
        if cfg["history_msg_limit"] != _hm:
            ctx.changed = True
    elif _hm is not None:
        issues.append("history_msg_limit")
        ctx.changed = True

    _tp = raw.get("temperature")
    if _tp is None:
        cfg["temperature"] = None
    elif isinstance(_tp, (int, float)) and not isinstance(_tp, bool):
        cfg["temperature"] = max(0.0, min(2.0, float(_tp)))
        if cfg["temperature"] != _tp:
            ctx.changed = True
    else:
        issues.append("temperature")
        ctx.changed = True

    _tpp = raw.get("top_p")
    if _tpp is None:
        cfg["top_p"] = None
    elif isinstance(_tpp, (int, float)) and not isinstance(_tpp, bool):
        cfg["top_p"] = max(0.0, min(1.0, float(_tpp)))
        if cfg["top_p"] != _tpp:
            ctx.changed = True
    else:
        issues.append("top_p")
        ctx.changed = True

    _mh = raw.get("model_history")
    if isinstance(_mh, list):
        _clean = []
        for v in _mh[:10]:
            if isinstance(v, str) and v.strip():
                v = v.strip()
                if v not in _clean:
                    _clean.append(v)
        cfg["model_history"] = _clean
        if cfg["model_history"] != _mh:
            ctx.changed = True
    elif _mh is not None:
        issues.append("model_history")
        ctx.changed = True

    _pg = raw.get("persona_greeting")
    if isinstance(_pg, str):
        cfg["persona_greeting"] = _pg.strip()[:500]
    elif _pg is not None:
        issues.append("persona_greeting")
        ctx.changed = True

    _re = raw.get("reasoning_effort")
    if _re in ("", None):
        cfg["reasoning_effort"] = ""
    elif isinstance(_re, str) and _re in ("low", "medium", "high"):
        cfg["reasoning_effort"] = _re
    else:
        issues.append("reasoning_effort")
        ctx.changed = True

    _so = raw.get("stream_output")
    if isinstance(_so, bool):
        cfg["stream_output"] = _so
    elif _so is not None:
        issues.append("stream_output")
        ctx.changed = True

    # 4.8.5) 记忆语义能力 / 睡眠整合（字符串，直接透传，带长度上限）
    for _mk, _lim in (("memory_embed_base", 300),
                      ("memory_embed_key", 300),
                      ("memory_embed_model", 100),
                      ("memory_dream_model", 100),
                      ("memory_last_dream", 20)):
        _mv = raw.get(_mk)
        if isinstance(_mv, str):
            cfg[_mk] = _mv.strip()[:_lim]
        elif _mv is not None:
            issues.append(_mk)
            ctx.changed = True

    # 4.9) 聊天侧栏宽度 / 折叠状态（UI 偏好，直接透传）
    _sw = raw.get("chat_sidebar_width")
    if isinstance(_sw, int) and not isinstance(_sw, bool):
        cfg["chat_sidebar_width"] = max(c.CHAT_LEFT_MIN,
                                        min(c.CHAT_LEFT_MAX, int(_sw)))
        if cfg["chat_sidebar_width"] != _sw:
            ctx.changed = True
    elif _sw is not None:
        issues.append("chat_sidebar_width")
        ctx.changed = True

    _sc = raw.get("chat_sidebar_collapsed")
    if isinstance(_sc, bool):
        cfg["chat_sidebar_collapsed"] = _sc
    elif _sc is not None:
        issues.append("chat_sidebar_collapsed")
        ctx.changed = True

    # 5) 版本号
    ver = raw.get("config_version")
    if isinstance(ver, int) and not isinstance(ver, bool):
        if ver > CONFIG_VERSION:
            c.log("config.json 版本 %s 高于程序支持的 %s，按当前结构读取" % (ver, CONFIG_VERSION),
                logging.WARNING)
        cfg["config_version"] = CONFIG_VERSION
        if ver != CONFIG_VERSION:
            ctx.changed = True
    else:
        cfg["config_version"] = CONFIG_VERSION
        if ver is not None:
            issues.append("config_version")
        ctx.changed = True


def _migrate_proactive_screen(ctx):
    """透传主动看屏配置与运行态 + 打字节奏，防止重启加载配置时被丢弃。"""
    raw, cfg, issues = ctx.raw, ctx.cfg, ctx.issues
    _ps = raw.get("proactive_screen")
    if isinstance(_ps, dict):
        try:
            from petcore import proactive_screen as _PS
            cfg["proactive_screen"] = _PS.normalize_cfg(_ps)
        except Exception:
            cfg["proactive_screen"] = dict(_ps)
    elif _ps is not None:
        issues.append("proactive_screen")
        ctx.changed = True

    _pss = raw.get("proactive_screen_state")
    if isinstance(_pss, dict):
        cfg["proactive_screen_state"] = dict(_pss)

    _tpace = raw.get("typing_pace")
    if isinstance(_tpace, dict):
        cfg["typing_pace"] = dict(_tpace)
    elif _tpace is not None:
        issues.append("typing_pace")
        ctx.changed = True


# 迁移步骤的执行顺序 —— 与原实现逐段对应，不可调换。
_STEPS = (
    _migrate_pets,
    _migrate_scalars,
    _migrate_features,
    _migrate_ui_prefs,
    _migrate_proactive,
    _migrate_proactive_screen,
    _migrate_vision,
    _migrate_chat,
    _migrate_dicts,
    _migrate_window_geometry,
    _migrate_chat_params,
)


def migrate_and_validate(raw):
    """把任意读到的 config 迁移到当前结构并逐字段校验。

    返回 (cfg, changed, issues)。changed=True 表示需要写回磁盘。
    """
    c = _consts()
    if not isinstance(raw, dict):
        c.log("config.json 顶层不是对象，使用默认配置", logging.ERROR)
        return default_config(), True, ["<顶层>"]

    ctx = _Ctx(raw)
    for step in _STEPS:
        step(ctx)

    for name in ctx.issues:
        c.log("配置字段校验失败，已回落默认值: %s" % name, logging.WARNING)
    if ctx.issues:
        ctx.changed = True
    return ctx.cfg, ctx.changed, ctx.issues
