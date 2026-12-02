# -*- coding: utf-8 -*-
"""config_validate_media.py — 视觉与伙伴层的配置迁移。

从 ``config_validate.py`` 拆出。这两块是配置里结构最复杂的部分：
``look_screen`` 有十几个字段且带「旧默认值自动升级」，``partner`` 是
四层结构且要处理旧 persona 的一次性迁移。放在一起，改视觉不会碰到
窗口参数，读伙伴迁移也不必翻过 500 行别的字段。

调用顺序由 ``config_validate._STEPS`` 决定，本模块不自行编排。
"""

from petcore.config_fields import _Ctx      # noqa: F401
def _consts():
    """延迟取 consts 模块，规避与 re-export 垫片的循环导入。"""
    from petcore import consts
    return consts





def _migrate_vision(ctx):
    """look_screen 全组 + 默认值升级"""
    c = _consts()
    raw, cfg, issues = ctx.raw, ctx.cfg, ctx.issues

    # look_screen
    ls = raw.get("look_screen")
    if isinstance(ls, dict):
        for k in ("vision_model", "vision_base", "vision_key"):
            v = ls.get(k)
            if isinstance(v, str):
                cfg["look_screen"][k] = v[:200]
            elif v is not None:
                issues.append("look_screen.%s" % k)
    elif ls is not None:
        issues.append("look_screen")

    # look_screen.save_desc：是否把屏幕描述写进聊天记录（默认 False）
    _sd = ls.get("save_desc") if isinstance(ls, dict) else None
    if isinstance(_sd, bool):
        cfg["look_screen"]["save_desc"] = _sd

    # look_screen.save_shot：是否把截图原图也存进聊天记录（默认 False）
    _ss = ls.get("save_shot") if isinstance(ls, dict) else None
    if isinstance(_ss, bool):
        cfg["look_screen"]["save_shot"] = _ss

    # ── 多服务多 Key（聊天 / 视觉）────────────────────────────
    # 这两组结构由 petcore.llm_services 负责校验，这里只做「保留」。
    # 不保留的话每次启动 migrate_and_validate 从 default_config() 重建，
    # 服务列表会被整块丢弃（配置里写了也留不住）。
    for _svk, _actk, _modk in (
            ("chat_services", "chat_active_service", "chat_active_model"),
            ("vision_services", "vision_active_service", "vision_active_model")):
        _sv = raw.get(_svk)
        if isinstance(_sv, list):
            cfg[_svk] = _sv          # 原样保留，交给 llm_services.normalize_services
        elif _sv is not None:
            issues.append(_svk)
        for _k in (_actk, _modk):
            _v = raw.get(_k)
            if isinstance(_v, str):
                cfg[_k] = _v[:300]
            elif _v is not None:
                issues.append(_k)
    # look_screen 里的 vision_active_model 也要留
    if isinstance(ls, dict):
        _vam = ls.get("vision_active_model")
        if isinstance(_vam, str):
            cfg["look_screen"]["vision_active_model"] = _vam[:200]

    _migrate_partner(ctx)

    # look_screen.vision_system（识别规则，字符串，空则回落默认）
    _vsys = ls.get("vision_system") if isinstance(ls, dict) else None
    if isinstance(_vsys, str) and _vsys.strip():
        cfg["look_screen"]["vision_system"] = _vsys[:8000]
    elif _vsys is not None and not isinstance(_vsys, str):
        issues.append("look_screen.vision_system")

    # look_screen.max_side / quality / timeout（视觉请求限制）
    for _k, _lo, _hi in (("max_side", c.LOOK_SCREEN_SIDE_MIN, c.LOOK_SCREEN_SIDE_MAX),
                         ("quality", c.LOOK_SCREEN_QUALITY_MIN, c.LOOK_SCREEN_QUALITY_MAX),
                         ("timeout", c.LOOK_SCREEN_TIMEOUT_MIN, c.LOOK_SCREEN_TIMEOUT_MAX)):
        _v = ls.get(_k) if isinstance(ls, dict) else None
        if isinstance(_v, int) and not isinstance(_v, bool) and _lo <= _v <= _hi:
            cfg["look_screen"][_k] = _v
        elif _v is not None:
            issues.append("look_screen.%s" % _k)

    # look_screen.style / max_tokens（描述风格与单次上限，独立于聊天页）
    _vs = ls.get("style") if isinstance(ls, dict) else None
    if isinstance(_vs, str) and _vs in c.VISION_STYLE_SUFFIXES:
        cfg["look_screen"]["style"] = _vs
    elif _vs is not None:
        issues.append("look_screen.style")
    _vt = ls.get("max_tokens") if isinstance(ls, dict) else None
    if isinstance(_vt, int) and not isinstance(_vt, bool) \
            and c.VISION_TOKENS_MIN <= _vt <= c.VISION_TOKENS_MAX:
        cfg["look_screen"]["max_tokens"] = _vt
    elif _vt is not None:
        issues.append("look_screen.max_tokens")

    # ===== 默认值升级：旧默认 → 新默认（视觉四项）=====
    # 只搬「值恰好等于旧默认」的字段（= 用户从没手动调过），
    # 用户自己改过的值一律保留。
    for _k, _old, _new in (
            ("max_tokens", c._OLD_VISION_TOKENS_DEFAULT, c.VISION_TOKENS_DEFAULT),
            ("max_side", c._OLD_LOOK_SCREEN_SIDE_DEFAULT, c.LOOK_SCREEN_SIDE_DEFAULT),
            ("quality", c._OLD_LOOK_SCREEN_QUALITY_DEFAULT, c.LOOK_SCREEN_QUALITY_DEFAULT),
            ("timeout", c._OLD_LOOK_SCREEN_TIMEOUT_DEFAULT, c.LOOK_SCREEN_TIMEOUT_DEFAULT)):
        if cfg["look_screen"].get(_k) == _old and _old != _new:
            cfg["look_screen"][_k] = _new
            ctx.changed = True
            c.log("默认值升级：look_screen.%s %s → %s（用户未手动修改过）"
                % (_k, _old, _new))


def _migrate_partner(ctx):
    """伙伴层（四层：宪法/声音/画像/自省）+ 旧 persona 一次性迁移"""
    raw, cfg, issues = ctx.raw, ctx.cfg, ctx.issues
    # 结构由 petcore.partner 校验，这里原样保留。不保留的话每次启动
    # 会被 default_config() 重建为空 dict，用户填的画像就丢了。
    _pt = raw.get("partner")
    _old_persona = raw.get("persona")
    _old_persona = _old_persona.strip() if isinstance(_old_persona, str) else ""

    # 一次性迁移：旧 partner + 旧 persona → 新四层结构
    # 触发条件：partner 里还没有声音层字段（personality/speech/rules），
    # 但有旧 persona 文本 → 说明是老配置，需要拆。
    _need_migrate = False
    if isinstance(_pt, dict):
        _has_voice = any(_pt.get(k) for k in ("personality", "speech", "rules",
                                              "dos", "donts", "examples"))
        if _old_persona and not _has_voice:
            _need_migrate = True
    elif _old_persona:
        _need_migrate = True

    if _need_migrate:
        try:
            from petcore import partner as _PT
            _merged, _note = _PT.migrate_old_partner(
                _pt if isinstance(_pt, dict) else {},
                _old_persona,
                pet_name=raw.get("pet_name") or "")
            cfg["partner"] = _merged
            # 旧 persona 已被 migrate_old_partner 吸收进声音层，
            # 该字段本身不再写入 cfg（已废弃）。
            issues.append("partner.migrated")
        except Exception:
            cfg["partner"] = _pt if isinstance(_pt, dict) else {}
    elif isinstance(_pt, dict):
        cfg["partner"] = _pt
    elif _pt is not None:
        issues.append("partner")

