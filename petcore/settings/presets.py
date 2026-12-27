# -*- coding: utf-8 -*-
"""一键陪伴预设：纯逻辑配置（零 Qt 依赖）。

三档预设只改陪伴功能开关与语音开关，绝不触碰 API Key、模型、城市、
生日等个人配置；所有合并均基于当前 cfg 的深拷贝，未涉及的字段原样保留。
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class PresetSpec:
    """单档预设定义：features / voice 按字段覆盖，top_patch 写顶层键。"""

    preset_id: str
    title: str
    badge: str
    summary: str
    features: dict[str, bool]
    top_patch: dict[str, Any]
    proactive_ai_patch: dict[str, Any]
    voice_patch: dict[str, Any]


COMPANION_PRESETS: tuple[PresetSpec, ...] = (
    PresetSpec(
        preset_id="quiet_idle",
        title="安静挂机",
        badge="低打扰 · 省电",
        summary="保留桌宠动画、提醒与文字聊天，关闭主动搭话、语音自动播与后台反思",
        features={"idle_talk": False, "care_live_generate": False, "self_reflect": False},
        top_patch={"companion_bridge_enabled": False},
        proactive_ai_patch={"enabled": False},
        voice_patch={"enabled": False, "chat_voice_reply": False, "chat_voice_autoplay": False},
    ),
    PresetSpec(
        preset_id="warm_companion",
        title="暖心陪伴",
        badge="推荐",
        summary="开启主动陪伴与共时搭话，保持日常文字为主，语音按需手动点播",
        features={"idle_talk": True, "care_live_generate": False, "self_reflect": True},
        top_patch={"companion_bridge_enabled": True},
        proactive_ai_patch={"enabled": True},
        voice_patch={"chat_voice_reply": False, "chat_voice_autoplay": False},
    ),
    PresetSpec(
        preset_id="full_voice",
        title="全能语音",
        badge="沉浸声画",
        summary="开启暖心陪伴全部能力，同时开启语音回复与自动播报，声画同步陪伴",
        features={"idle_talk": True, "care_live_generate": False, "self_reflect": True},
        top_patch={"companion_bridge_enabled": True},
        proactive_ai_patch={"enabled": True},
        voice_patch={"enabled": True, "chat_voice_reply": True, "chat_voice_autoplay": True},
    ),
)

_PRESETS_BY_ID = {spec.preset_id: spec for spec in COMPANION_PRESETS}

# 缺省值只用于判定当前档位，与 app.is_enabled / DEFAULT_VOICE_CFG 对齐。
_FEATURE_DEFAULTS = {
    "idle_talk": True,
    "care_live_generate": False,
    "self_reflect": False,
}
_VOICE_DEFAULTS = {
    "enabled": False,
    "chat_voice_reply": False,
    "chat_voice_autoplay": True,
}
_TOP_DEFAULTS = {"companion_bridge_enabled": True}
_PROACTIVE_AI_DEFAULTS = {"enabled": False}


def get_preset(preset_id: str) -> PresetSpec | None:
    """按 id 取预设；未知 id 返回 None。"""
    return _PRESETS_BY_ID.get(str(preset_id or ""))


def _as_dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _spec_matches(spec: PresetSpec, cfg: dict) -> bool:
    feat = _as_dict(cfg.get("features"))
    for key, want in spec.features.items():
        cur = feat.get(key, _FEATURE_DEFAULTS.get(key))
        if bool(cur) != bool(want):
            return False
    for key, want in spec.top_patch.items():
        cur = cfg.get(key, _TOP_DEFAULTS.get(key))
        if bool(cur) != bool(want):
            return False
    pai = _as_dict(cfg.get("proactive_ai"))
    for key, want in spec.proactive_ai_patch.items():
        cur = pai.get(key, _PROACTIVE_AI_DEFAULTS.get(key))
        if bool(cur) != bool(want):
            return False
    voice = _as_dict(cfg.get("voice"))
    for key, want in spec.voice_patch.items():
        cur = voice.get(key, _VOICE_DEFAULTS.get(key))
        if bool(cur) != bool(want):
            return False
    return True


def detect_active_preset(cfg: dict | None) -> str:
    """判定当前配置命中的预设 id；都不命中返回 "custom"。

    判定顺序固定：full_voice → quiet_idle → warm_companion → custom。
    """
    if not isinstance(cfg, dict):
        return "custom"
    for pid in ("full_voice", "quiet_idle", "warm_companion"):
        spec = _PRESETS_BY_ID[pid]
        if _spec_matches(spec, cfg):
            return pid
    return "custom"


def build_preset_patch(preset_id: str, current_cfg: dict | None = None) -> dict:
    """生成可直接传给 app.save_settings_changes(patch) 的完整 patch。

    在 current_cfg 已有字段基础上只覆盖预设字段，保留 api_key、engine、
    gpt_url、volume 等全部个人配置。无效 preset_id 抛 ValueError。
    """
    spec = get_preset(preset_id)
    if spec is None:
        raise ValueError("未知预设: %r" % (preset_id,))
    cur = current_cfg if isinstance(current_cfg, dict) else {}
    features = copy.deepcopy(_as_dict(cur.get("features")))
    features.update(spec.features)
    voice = copy.deepcopy(_as_dict(cur.get("voice")))
    voice.update(spec.voice_patch)
    proactive_ai = copy.deepcopy(_as_dict(cur.get("proactive_ai")))
    proactive_ai.update(spec.proactive_ai_patch)
    patch = copy.deepcopy(dict(spec.top_patch))
    patch["features"] = features
    patch["proactive_ai"] = proactive_ai
    patch["voice"] = voice
    return patch


def _write_without_save_api(app, cfg: Any, patch: dict) -> bool:
    """没有 save_settings_changes 时的兜底：合并进 cfg 并调 save_cfg。"""
    if isinstance(cfg, dict):
        cfg.update(patch)
    save_cfg = getattr(app, "save_cfg", None)
    if callable(save_cfg):
        try:
            return save_cfg() is not False
        except Exception:
            return False
    return True


def apply_preset_to_app(app, preset_id: str) -> tuple[bool, str]:
    """把预设应用到 PetApp，返回 (成功, 提示文案)。"""
    spec = get_preset(preset_id)
    if spec is None:
        return False, "未知预设：%s" % preset_id
    cfg = getattr(app, "cfg", None)
    try:
        patch = build_preset_patch(preset_id, cfg)
    except Exception as ex:
        return False, "生成预设失败：%s" % type(ex).__name__
    set_feature = getattr(app, "set_feature", None)
    if callable(set_feature):
        for key, value in spec.features.items():
            try:
                set_feature(key, value)
            except Exception:
                pass
    save_changes = getattr(app, "save_settings_changes", None)
    if callable(save_changes):
        try:
            ok = save_changes(patch)
        except Exception:
            ok = False
        if ok is False:
            return False, "保存预设失败，原设置仍生效"
    elif not _write_without_save_api(app, cfg, patch):
        return False, "保存预设失败，原设置仍生效"
    return True, "已切换到「%s」预设" % spec.title
