# -*- coding: utf-8 -*-
"""config_defaults.py — 配置的默认结构与默认值工厂。

从 ``petcore.consts`` 拆出（原 3145–3351 行）。职责只有一件：
**定义一份完整、可直接使用的默认配置**，不含校验、不含磁盘 IO。

依赖方向
--------
本模块从 ``petcore.consts`` 取「标量默认值」（尺寸档位、视觉上限、
提醒间隔等）。但 ``consts`` 末尾又 re-export 本模块的函数，两者在
模块顶层互相 import 会形成循环。因此这里用**函数内延迟导入**：
只在真正构造默认配置时才去取常量，模块加载阶段不碰 consts。

代价是每次调用多一次 ``import``（Python 有模块缓存，开销可忽略）。

为什么单独成文件
----------------
``default_config()`` 是 100 多个字段的结构清单。和「校验迁移」
（config_validate.py）分开后，改默认值不会碰到 600 行的迁移逻辑，
读迁移逻辑时也不必滚动几千行常量。
"""

# ===== 配置版本与合法取值（不依赖 consts，可安全放顶层）=====
CONFIG_VERSION = 2
VALID_MODES = ("wander", "follow", "still")


def _consts():
    """延迟取 consts 模块，规避与 re-export 垫片的循环导入。"""
    from petcore import consts
    return consts


def _valid_sizes():
    """尺寸档位取值，来自 consts.SIZE_LEVELS。"""
    return tuple(_consts().SIZE_LEVELS.values())



def _default_features():
    return dict(_consts().FEATURE_DEFAULT_ON)


def _migrate_legacy_features(cfg, raw):
    """把旧开关迁进 features，避免同一开关存在两份。

    旧字段：
      - 顶层 hide_in_capture      -> features.capture_hide
      - seasonal_fx.enabled       -> features.seasonal_fx（seasonal_fx 只保留 auto）
    """
    feats_def = _consts().FEATURES
    feats = cfg.get("features")
    if not isinstance(feats, dict):
        feats = {}
    raw_feats = raw.get("features") if isinstance(raw, dict) else None
    if isinstance(raw_feats, dict):
        for k in feats_def:
            v = raw_feats.get(k)
            if isinstance(v, bool):
                feats[k] = v
    for k, spec in feats_def.items():
        if k not in feats:
            feats[k] = bool(spec["default"])
    return feats


def _default_usage():
    return {"prompt_cache_hit_tokens": 0, "prompt_cache_miss_tokens": 0,
            "completion_tokens": 0, "total_tokens": 0, "requests": 0}


def _default_reminders():
    c = _consts()
    return {k: {"on": True, "min": c.DEFAULT_REMIND_MIN_BY_KIND[k]} for k in c.REMINDERS}


def _default_remind_extras():
    """提醒系统的扩展配置（第 18 批新增，缺省自动补齐）。"""
    c = _consts()
    return {
        # 稍后提醒分钟数
        "snooze_min": c.REMIND_SNOOZE_MIN,
        # 免打扰
        "dnd": dict(c.DND_DEFAULT),
        # 待办提醒
        "todos": [],
        # 自定义定时提醒
        "schedules": [],
        # 今日已确认计数
        "done_today": {"date": "", "water": 0, "stand": 0, "eyes": 0, "todo": 0},
    }


def default_pet_name(index):
    """按序号生成默认名字：主宠物 / 小鱼 2 / 小鱼 3 …"""
    if index <= 0:
        return "主宠物"
    return "小鱼 %d" % (index + 1)


def _default_pet(pet_id="main", index=0, name=None):
    return {"id": pet_id, "name": name or default_pet_name(index),
            "size": 0.7, "x": None, "y": None,
            "mode": "wander", "display": True, "outfit": "",
            "perch_enabled": None, "perch_side": "",
            "perch_ratio": -1.0, "perch_corner_offset": None,
            "pos_locked": False}


def _default_voice_cfg():
    return {
        "enabled": False,
        "engine": "edge",
        "asr_backend": "sensevoice",
        "url": "http://127.0.0.1:9880",
        "vox_url": "http://127.0.0.1:9881",
        "gpt_url": "http://127.0.0.1:9882",
        "vox_steps": 24,
        "vox_control": "",
        "sovits_path": "",
        "gpt_path": "",
        "emotion_dir": "",
        "ref_text": "",
        "stream": True,
        "chat_voice_reply": False,
        "chat_voice_autoplay": True,
        "remind_voice": True,
        "wake_word_enabled": False,
        "speaker_lock_enabled": False,
        "speed": 0.96,
        "timeout": 25,
        "volume": 80,
        "cosy_url": "https://api.siliconflow.cn/v1/audio/speech",
        "cosy_api_key": "",
        "cosy_model": "FunAudioLLM/CosyVoice2-0.5B",
        "cosy_voice": "",
        "cosy_instruct": "",
        "indextts_url": "http://127.0.0.1:9883",
        "indextts_api_key": "",
        "indextts_ref_audio": "",
        "indextts_emo_alpha": 0.85,
        "minimax_url": "https://api.minimaxi.com",
        "minimax_api_key": "",
        "minimax_group_id": "",
        "minimax_model": "speech-2.8-hd",
        "minimax_voice_id": "lisy_pet_v1",
        "fish_url": "https://api.fish.audio/v1/tts",
        "fish_api_key": "",
        "fish_model": "s2.1-pro-free",
        "fish_reference_id": "",
        "fish_temperature": 0.68,
        "fish_top_p": 0.78,
        "fish_chunk_length": 300,
        "fish_prosody_prep": False,
        "moss_url": "https://api.moss.cn/v1/audio/speech",
        "moss_api_key": "",
        "moss_model": "moss-tts-2.0-flash-preview",
        "moss_voice_id": "",
        "moss_prosody_prep": True,
        "tts_mastering": True,
        "tts_real_breath": True,
        "tts_segmented_prosody": True,
        "call_barge_in_sensitivity": "normal",
    }


def default_config():
    """完整的默认配置（字段与旧版一致，额外加 config_version / pets）"""
    c = _consts()
    return {
        "config_version": CONFIG_VERSION,
        "topmost": True,
        "passthrough": False,
        "autostart": False,
        "pet_perch_enabled": False, "pet_perch_side": "auto", "pet_perch_ratio": -1.0, "pet_perch_corner_offset": None,
        "pet_outfit": "default", "pet_auto_social": True, "pet_screen_avoid": False, "ui_theme": "auto",
        "ds_api_key": "",
        "chat_base": "",          # 聊天接口地址（空则用 DS_BASE_URL）
        "chat_model": "",         # 聊天模型（空则用 DS_MODEL）
        "chat_migrated": False,   # 是否已完成旧配置迁移（只做一次）
        "city": "汕头",
        "birthday": "",
        "animation_mode": "auto",
        "animation_weights": dict(c.ACTION_CATEGORY_WEIGHTS),
        "physics": dict(c.DEFAULT_PHYSICS),
        "balance": {"provider": "auto", "last_value": None, "last_time": None},
        # 设置页可收缩区块的展开状态（只影响显示，不影响配置读写）
        "ui_sections": {"persona": True, "vision_rule": False,
                        "vision_advanced": False, "chat_model": True},
        # 上下文与感知（设置页「上下文与感知」管理）
        "context_inject": {
            "static_env": True,     # 城市/生日进 system（改设置才变，缓存安全）
            "dynamic_env": True,    # 时间/天气每轮追加在历史末尾
            "func_rules": "",       # 功能规则覆盖文本（空=代码默认）
            "lookback_write": True, # 看屏回复写回聊天历史
        },
        "seasonal_fx": {"auto": True},
        "features": _default_features(),
        "frame_anim": {"enabled": True, "max_cache": c.FRAME_ANIM_MAX_CACHE},
        # 播放速率（倍速）：1.0 = 原速
        "anim_rate": c.ANIM_RATE_DEFAULT,
        # 气泡文字缩放：1.0 = 100%
        "bubble_scale": c.BUBBLE_SCALE_DEFAULT,
        # 撞飞彩蛋（甩飞撞边缘时头部旋转）
        "smash_spin": True,
        # 旧「主动陪伴」（固定台词池）——保留字段兼容，不再使用
        "proactive": True,
        "proactive_cfg": {
            "idle_min": 10,
            "same_app_min": 20,
            "cooldown_min": 15,
            "daily_max": 8,
        },
        # 主动触达注意力门禁（手动安静 / 全局冷却 / 每小时预算 / 全屏自动安静）
        "attention_gate": {
            "min_gap_sec": 300,
            "max_per_hour": 4,
            "fullscreen_auto_quiet": True,
        },
        # 语音（引擎可选：Edge-TTS+RVC / VoxCPM2 / GPT-SoVITS 直出）
        "voice": _default_voice_cfg(),
        # 「主动搭话」（模型生成，工作时间段内发呆时触发）
        # 具体默认值由 proactive.default_cfg() 提供，这里只放最小占位
        "proactive_ai": {},
        # 「看看屏幕」配置
        "look_screen": {"vision_model": "", "vision_base": "", "vision_key": "",
                        "style": c.VISION_STYLE_DEFAULT,
                        "max_tokens": c.VISION_TOKENS_DEFAULT,
                        "vision_system": c.VISION_SYSTEM_DEFAULT,
                        "save_desc": False,
                        "save_shot": False,
                        "max_side": c.LOOK_SCREEN_SIDE_DEFAULT,
                        "quality": c.LOOK_SCREEN_QUALITY_DEFAULT,
                        "timeout": c.LOOK_SCREEN_TIMEOUT_DEFAULT},
        # 多服务多 Key（由 petcore.llm_services 校验；这里给空列表做默认）
        "chat_services": [],
        "chat_active_service": "",
        "chat_active_model": "",
        "vision_services": [],
        "vision_active_service": "",
        "vision_active_model": "",
        # reply_style 已移除：回复长度由人设控制
        "max_tokens": c.MAX_TOKENS_DEFAULT,
        "persona": "",          # 【已废弃】旧人设卡，会自动迁移进 partner
        # 记忆语义能力（留空 = 自动回落到第一个可用 chat 服务）
        "memory_embed_base": "",
        "memory_embed_key": "",
        "memory_embed_model": "embedding-3",
        # 睡眠整合用的模型（留空 = 用当前聊天模型）
        "memory_dream_model": "",
        "memory_last_dream": "",
        "pet_name": c.PET_NAME_DEFAULT,   # 显示名（聊天窗口顶栏可双击改）
        # 伙伴层：四层结构（宪法/声音/画像/自省），见 petcore.partner
        #   宪法：identity + personality + bottom_lines（AI 永不触碰）
        #   声音：speech + rules + dos/donts + examples
        #   画像：user_profile
        #   自省：self_model
        "partner": {},
        "persona_greeting": "", # 角色卡带来的开场白（新对话第一条）
        "history_msg_limit": 20,        # 上下文消息条数上限
        "temperature": None,            # 温度（None = 不传，用 API 默认）
        "top_p": None,                  # Top P（None = 不传）
        "stream_output": True,          # 流式输出
        "reasoning_effort": "",         # 推理等级："" = 不传
        "model_history": [],            # 用过的模型（最近在前，最多 10 个）
        "chat_sidebar_width": 220,      # 聊天侧栏宽度（可拖拽 160-400）
        "chat_sidebar_collapsed": False,  # 聊天侧栏是否折叠
        "animation_tiers": dict(c.ANIMATION_TIERS_DEFAULT),
        "turn_strength": c.TURN_STRENGTH_DEFAULT,
        "action_strength": c.ACTION_STRENGTH_DEFAULT,
        "usage": _default_usage(),
        "reminders": _default_reminders(),
        "pets": [_default_pet("main")],
    }
