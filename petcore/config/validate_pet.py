# -*- coding: utf-8 -*-
"""config_validate_pet.py — 宠物与基础字段的配置迁移。

从 ``config_validate.py`` 拆出。覆盖配置里最「底层」的四块：
宠物列表、标量字段、功能开关、主动搭话。

这些字段是其它迁移步骤的前提（后面的步骤会读 ``cfg["features"]``、
``cfg["physics"]`` 等），所以它们在 ``_STEPS`` 里排在最前。
"""

from petcore.config import defaults as _CD
from petcore.config.fields import (
    _coerce_pet,
    _is_number,
    _merge_remind_extras,     # noqa: F401  供同包其它步骤复用
)
from petcore.config.defaults import (
    _default_pet,
    _migrate_legacy_features,
)


def _consts():
    """延迟取 consts 模块，规避与 re-export 垫片的循环导入。"""
    from petcore import consts
    return consts


CONFIG_VERSION = _CD.CONFIG_VERSION
VALID_MODES = _CD.VALID_MODES
_TRUE_FISH_ID = "b47c9202f6dd46c19554bc1df84384d6"
_LEGACY_FISH_IDS = (
    "fcc5270a1f3140ff95ced0fab202d01e",
    "dc318044099545bd9ecae1f6d592bb90",
    "f4483b407e5a4e4ca56c8af6d2f1db52",
)



def _migrate_pets(ctx):
    """1) 旧格式迁移：顶层 mode/size/x/y -> pets[0]"""
    c = _consts()
    raw, cfg = ctx.raw, ctx.cfg
    if not isinstance(raw.get("pets"), list) or not raw.get("pets"):
        old_mode = raw.get("mode", "wander")
        old_size = raw.get("size", 0.7)
        pet = _default_pet("main")
        pet["mode"] = old_mode if old_mode in VALID_MODES else "wander"
        try:
            pet["size"] = float(old_size) if _is_number(old_size) else 0.7
        except Exception:
            pet["size"] = 0.7
        pet["x"] = raw.get("x") if isinstance(raw.get("x"), int) else None
        pet["y"] = raw.get("y") if isinstance(raw.get("y"), int) else None
        cfg["pets"] = [pet]
        ctx.changed = True
        c.log("config.json 旧格式已迁移：顶层 mode/size/x/y -> pets[0](id=main)")
    else:
        cfg["pets"] = []
        seen = set()
        for i, item in enumerate(raw["pets"]):
            p = _coerce_pet(item, ctx.issues, i)
            if p["id"] in seen:
                p["id"] = "%s_%d" % (p["id"], i)
                ctx.issues.append("pets[%d].id 重复" % i)
            seen.add(p["id"])
            cfg["pets"].append(p)
        if not cfg["pets"]:
            cfg["pets"] = [_default_pet("main")]
            ctx.changed = True
            ctx.issues.append("pets 为空")
        if not any(p["id"] == "main" for p in cfg["pets"]):
            cfg["pets"][0]["id"] = "main"
            ctx.issues.append("pets 缺少 id=main")


def _migrate_perch_fields(raw, cfg, issues):
    pr = raw.get("pet_perch_ratio")
    if _is_number(pr) and (-1.0 <= float(pr) <= 1.0):
        cfg["pet_perch_ratio"] = float(pr)
    elif pr is not None:
        issues.append("pet_perch_ratio")
    pco = raw.get("pet_perch_corner_offset")
    if isinstance(pco, (list, tuple)) and len(pco) == 2 and all(_is_number(x) for x in pco):
        cfg["pet_perch_corner_offset"] = [float(pco[0]), float(pco[1])]


def _migrate_scalars(ctx):
    c = _consts()
    """2) 标量字段：布尔 / 字符串 / 动画 / 物理 / 余额 / 季节特效"""
    raw, cfg, issues = ctx.raw, ctx.cfg, ctx.issues

    for key in ("topmost", "passthrough", "autostart", "pet_perch_enabled", "pet_auto_social", "pet_screen_avoid"):
        v = raw.get(key, cfg[key])
        if isinstance(v, bool):
            cfg[key] = v
        else:
            issues.append(key)

    for key in ("ds_api_key", "city", "birthday", "pet_outfit"):
        v = raw.get(key, cfg[key])
        if isinstance(v, str):
            cfg[key] = v
        else:
            issues.append(key)

    for key, valid in (("ui_theme", ("auto", "light", "dark")),
                       ("animation_mode", ("auto", "on", "off")),
                       ("pet_perch_side", ("auto", "top", "right", "left", "bottom"))):
        val = raw.get(key)
        if val in valid:
            cfg[key] = val
        else:
            if val is not None:
                issues.append(key)
            ctx.changed = True   # 缺省时补写进配置，方便用户直接改

    _migrate_perch_fields(raw, cfg, issues)

    # animation_weights: idle/turn/move 三个非负数
    aw = raw.get("animation_weights")
    if isinstance(aw, dict):
        for k in c.ACTION_CATEGORY_WEIGHTS:
            v = aw.get(k)
            if _is_number(v) and v >= 0:
                cfg["animation_weights"][k] = float(v)
            elif v is not None:
                issues.append("animation_weights.%s" % k)
            else:
                ctx.changed = True
    else:
        if aw is not None:
            issues.append("animation_weights")
        ctx.changed = True

    # physics: 甩抛/弹跳/摩擦/力度/顶部反弹/互撞
    from petcore.consts import DEFAULT_PHYSICS
    from petcore.pet.physics import sanitize_physics
    ph, bad_ph = sanitize_physics(raw.get("physics"), DEFAULT_PHYSICS)
    cfg["physics"] = ph
    for k in bad_ph:
        issues.append(k)
    if not isinstance(raw.get("physics"), dict):
        ctx.changed = True

    # balance：只保留查询范围 / 上次结果（auto、interval_min 已废弃，读取时忽略）
    bl = raw.get("balance")
    if isinstance(bl, dict):
        _pv = bl.get("provider")
        if isinstance(_pv, str) and _pv.lower() in ("auto", "deepseek", "zhipu"):
            cfg["balance"]["provider"] = _pv.lower()
        elif _pv is not None:
            issues.append("balance.provider")
        v = bl.get("last_value")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            cfg["balance"]["last_value"] = float(v)
        elif v is not None:
            issues.append("balance.last_value")
        v = bl.get("last_time")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            cfg["balance"]["last_time"] = float(v)
        elif v is not None:
            issues.append("balance.last_time")
    else:
        if bl is not None:
            issues.append("balance")
        ctx.changed = True

    # seasonal_fx：只保留"按日期自动触发"（总开关已迁到 features.seasonal_fx）
    sf = raw.get("seasonal_fx")
    if isinstance(sf, dict):
        v = sf.get("auto")
        if isinstance(v, bool):
            cfg["seasonal_fx"]["auto"] = v
        elif v is not None:
            issues.append("seasonal_fx.auto")
        if "enabled" in sf:
            ctx.changed = True       # 旧字段，写回时会被移除
    else:
        if sf is not None:
            issues.append("seasonal_fx")
        ctx.changed = True
    ctx.sf = sf if isinstance(sf, dict) else None


def _migrate_features(ctx):
    """features：功能开关（含旧开关一次性迁移）"""
    raw, cfg = ctx.raw, ctx.cfg
    feats = _migrate_legacy_features(cfg, raw)
    has_new = isinstance(raw.get("features"), dict) and "capture_hide" in raw["features"]
    # 旧顶层 hide_in_capture -> features.capture_hide
    # 只有在新格式里还没有该键时才迁移，避免每次加载都覆盖用户后来改的值
    legacy_hide = raw.get("hide_in_capture")
    if isinstance(legacy_hide, bool):
        if not has_new:
            feats["capture_hide"] = legacy_hide
        ctx.changed = True        # 旧字段要写回时清掉
    # 旧 seasonal_fx.enabled -> features.seasonal_fx（同样只在缺失时迁移）
    sf = getattr(ctx, "sf", None)
    if isinstance(sf, dict) and isinstance(sf.get("enabled"), bool):
        if "seasonal_fx" not in (raw.get("features") or {}):
            feats["seasonal_fx"] = bool(sf["enabled"])
        ctx.changed = True
    cfg["features"] = feats
    # 已移除功能的旧配置不再参与校验，写回时清理其字段。
    if "games" in raw or (isinstance(raw.get("features"), dict)
                          and "system_monitor" in raw["features"]):
        ctx.changed = True


def _migrate_ui_prefs(ctx):
    c = _consts()
    """frame_anim / persona 废弃标记 / anim_rate / bubble_scale / proactive_cfg / voice"""
    raw, cfg, issues = ctx.raw, ctx.cfg, ctx.issues

    # frame_anim：帧动画总开关 / 缓存上限
    fa = raw.get("frame_anim")
    if isinstance(fa, dict):
        v = fa.get("enabled")
        if isinstance(v, bool):
            cfg["frame_anim"]["enabled"] = v
        elif v is not None:
            issues.append("frame_anim.enabled")
        v = fa.get("max_cache")
        if isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 64:
            cfg["frame_anim"]["max_cache"] = v
            c._FRAME_CACHE.max_items = v
        elif v is not None:
            issues.append("frame_anim.max_cache")
    else:
        if fa is not None:
            issues.append("frame_anim")
        ctx.changed = True

    # persona：已废弃字段（风格唯一来源是 partner 声音层）。
    # 历史配置里可能还有值，一律忽略；若存在则标记 changed 让下次保存时清掉。
    if raw.get("persona"):
        ctx.changed = True

    # anim_rate：播放速率
    ar = raw.get("anim_rate")
    if _is_number(ar):
        best = min(c.ANIM_RATE_CHOICES, key=lambda r: abs(r - float(ar)))
        cfg["anim_rate"] = best
    elif ar is not None:
        issues.append("anim_rate")

    # bubble_scale：气泡文字缩放
    bs = raw.get("bubble_scale")
    if _is_number(bs):
        cfg["bubble_scale"] = max(c.BUBBLE_SCALE_MIN, min(c.BUBBLE_SCALE_MAX, float(bs)))
    elif bs is not None:
        issues.append("bubble_scale")

    # proactive_cfg：主动陪伴阈值
    pc = raw.get("proactive_cfg")
    if isinstance(pc, dict):
        _plimits = (("idle_min", 1, 180), ("same_app_min", 1, 480),
                    ("cooldown_min", 1, 240), ("daily_max", 1, 50))
        for _k, _lo, _hi in _plimits:
            _v = pc.get(_k)
            if isinstance(_v, int) and not isinstance(_v, bool) and _lo <= _v <= _hi:
                cfg["proactive_cfg"][_k] = _v
            elif _v is not None:
                issues.append("proactive_cfg.%s" % _k)
    elif pc is not None:
        issues.append("proactive_cfg")

    # voice：语音服务配置（逐字段校验，缺失的用默认值补齐）
    _vc = raw.get("voice")
    if isinstance(_vc, dict):
        _old_fid = _vc.get("fish_reference_id")
        cfg["voice"] = _migrate_voice_cfg(_vc, cfg["voice"])
        _old_sp = str(_vc.get("sovits_path") or "")
        _old_gp = str(_vc.get("gpt_path") or "")
        _old_iu = str(_vc.get("indextts_url") or "")
        _old_ir = str(_vc.get("indextts_ref_audio") or "")
        if (
            (_old_fid in _LEGACY_FISH_IDS and cfg["voice"].get("fish_reference_id") != _old_fid)
            or ("lisy_v4" in _old_sp and "lisy_v3" in str(cfg["voice"].get("sovits_path") or ""))
            or ("lisy_v4" in _old_gp and "lisy_v3" in str(cfg["voice"].get("gpt_path") or ""))
            or ("trycloudflare.com" in _old_iu and not str(cfg["voice"].get("indextts_url") or ""))
            or (_old_ir.startswith("/content/drive/") and not str(cfg["voice"].get("indextts_ref_audio") or ""))
        ):
            ctx.changed = True
    elif _vc is not None:
        issues.append("voice")

def _migrate_voice_cfg(_vc, _vd):
    if isinstance(_vc.get("enabled"), bool):
        _vd["enabled"] = _vc["enabled"]
    _eng = _vc.get("engine")
    if _eng in ("edge", "voxcpm", "yin1", "cosyvoice", "indextts", "minimax", "fish", "moss"):
        _vd["engine"] = _eng
    _asr = _vc.get("asr_backend")
    if _asr in ("sensevoice", "paraformer"):
        _vd["asr_backend"] = _asr
    for _k in ("url", "vox_url", "gpt_url", "cosy_url", "indextts_url", "minimax_url", "fish_url", "moss_url"):
        _v = _vc.get(_k)
        if isinstance(_v, str) and _v.strip():
            _vd[_k] = _v.strip().rstrip("/")
    if isinstance(_vc.get("vox_control"), str):
        _vd["vox_control"] = _vc["vox_control"]
    if isinstance(_vc.get("sovits_path"), str):
        _vd["sovits_path"] = _vc["sovits_path"].strip()
    for _k in ("gpt_path", "emotion_dir", "ref_text",
               "cosy_api_key", "cosy_model", "cosy_voice", "cosy_instruct",
               "indextts_api_key", "indextts_ref_audio",
               "minimax_api_key", "minimax_group_id", "minimax_model", "minimax_voice_id",
               "fish_api_key", "fish_model", "fish_reference_id",
               "moss_api_key", "moss_model", "moss_voice_id"):
        if isinstance(_vc.get(_k), str):
            _vd[_k] = _vc[_k].strip()
    # 旧音色号（含串声包 v3/v5/v6）统一升级到纯李诗雅真声 v7
    if _vd.get("fish_reference_id") in _LEGACY_FISH_IDS:
        _vd["fish_reference_id"] = _TRUE_FISH_ID
    # 本地兜底权重从串声 lisy_v4/v5_s1 切回真声 lisy_v3
    for _k, _old, _new in (
        ("sovits_path", r"lisy_v4\s2\lisy_v4_e60_s2940.pth", r"lisy_v3\s2\lisy_v3_e60_s2820.pth"),
        ("gpt_path", r"lisy_v4\s1\lisy_v5_s1-e12.ckpt", r"lisy_v3\s1\lisy_v3_s1-e15.ckpt"),
    ):
        _p = _vd.get(_k) or ""
        if _old in _p:
            _vd[_k] = _p.replace(_old, _new)
    # 非 indextts 模式下清理失效的 trycloudflare 临时隧道与 Colab Drive 参考路径
    if _vd.get("engine") != "indextts":
        if "trycloudflare.com" in str(_vd.get("indextts_url") or ""):
            _vd["indextts_url"] = ""
        if str(_vd.get("indextts_ref_audio") or "").startswith("/content/drive/"):
            _vd["indextts_ref_audio"] = ""
    for _fk, _flo, _fhi in (("fish_temperature", 0.1, 1.0), ("fish_top_p", 0.1, 1.0)):
        if _vc.get(_fk) is not None:
            try:
                _vd[_fk] = round(max(_flo, min(_fhi, float(_vc[_fk]))), 2)
            except Exception:
                pass
    if _vc.get("fish_chunk_length") is not None:
        try:
            _vd["fish_chunk_length"] = max(100, min(300, int(_vc["fish_chunk_length"])))
        except Exception:
            pass
    try:
        if _vc.get("indextts_emo_alpha") is not None:
            _vd["indextts_emo_alpha"] = round(
                max(0.0, min(1.2, float(_vc["indextts_emo_alpha"]))), 2)
    except Exception:
        pass
    for _bk in (
        "stream",
        "chat_voice_reply",
        "chat_voice_autoplay",
        "remind_voice",
        "wake_word_enabled",
        "speaker_lock_enabled",
        "tts_mastering",
        "fish_prosody_prep",
        "moss_prosody_prep",
        "tts_real_breath",
        "tts_segmented_prosody",
    ):
        if isinstance(_vc.get(_bk), bool):
            _vd[_bk] = _vc[_bk]
    try:
        if _vc.get("speed") is not None:
            _vd["speed"] = round(max(0.85, min(1.10, float(_vc["speed"]))), 2)
    except Exception:
        pass
    for _k, _lo, _hi in (("timeout", 5, 120), ("volume", 0, 100), ("vox_steps", 4, 60)):
        try:
            _vd[_k] = max(_lo, min(_hi, int(_vc.get(_k, _vd[_k]))))
        except Exception:
            pass
    return _vd


def _migrate_proactive(ctx):
    """proactive_ai / smash_spin / 旧 proactive 开关"""
    raw, cfg, issues = ctx.raw, ctx.cfg, ctx.issues

    # proactive_ai：主动搭话（结构复杂，交给 proactive.normalize_cfg 校验）
    _pai = raw.get("proactive_ai")
    if _pai is not None:
        if isinstance(_pai, dict):
            cfg["proactive_ai"] = _pai
        else:
            issues.append("proactive_ai")

    # smash_spin / proactive
    # 注：pause_when_hidden 已废弃（隐藏时永远暂停动画），旧字段读取时忽略。
    for key in ("smash_spin", "proactive"):
        v = raw.get(key)
        if isinstance(v, bool):
            cfg[key] = v
        elif v is not None:
            issues.append(key)

