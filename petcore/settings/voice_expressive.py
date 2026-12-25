# -*- coding: utf-8 -*-
"""voice_expressive.py — 设置页 CosyVoice 2/3 与 IndexTTS 2/2.5 专属配置区（从 settings/voice.py 拆出）。"""


def _add_line_row(owner, parent_lay, label_text, cfg_key, cur_val, *, placeholder="", secret=False):
    rt = owner._settings_runtime
    row = rt['QHBoxLayout']()
    row.setContentsMargins(22, 0, 0, 0)
    lab = rt['QLabel'](label_text)
    lab.setFixedWidth(76)
    row.addWidget(lab)
    edit = rt['QLineEdit'](str(cur_val or ""))
    edit.setMinimumHeight(30)
    if placeholder:
        edit.setPlaceholderText(placeholder)
    if secret:
        edit.setEchoMode(rt['QLineEdit'].EchoMode.Password)
    edit.editingFinished.connect(
        lambda _e=edit, _k=cfg_key: owner._set_voice({_k: _e.text().strip()}))
    row.addWidget(edit, 1)
    parent_lay.addLayout(row)
    return edit


def build_expressive_voice_boxes(owner, lay, cfg):
    """构建 CosyVoice 2/3 与 IndexTTS 2/2.5 配置面板，按当前引擎显隐。"""
    rt = owner._settings_runtime
    QWidget = rt['QWidget']
    QVBoxLayout = rt['QVBoxLayout']

    # --- CosyVoice 2 / 3 ---
    cosy_box = QWidget()
    clay = QVBoxLayout(cosy_box)
    clay.setContentsMargins(0, 0, 0, 0)
    clay.setSpacing(6)
    owner._voice_cosy_url = _add_line_row(
        owner, clay, "接口地址", "cosy_url", cfg.get("cosy_url"),
        placeholder="https://api.siliconflow.cn/v1/audio/speech",
    )
    owner._voice_cosy_key = _add_line_row(
        owner, clay, "API Key", "cosy_api_key", cfg.get("cosy_api_key"),
        placeholder="填写硅基流动 / 阿里云百炼 API Key", secret=True,
    )
    owner._voice_cosy_model = _add_line_row(
        owner, clay, "模型名", "cosy_model", cfg.get("cosy_model"),
        placeholder="FunAudioLLM/CosyVoice2-0.5B 或 cosyvoice-v3",
    )
    owner._voice_cosy_voice = _add_line_row(
        owner, clay, "克隆音色", "cosy_voice", cfg.get("cosy_voice"),
        placeholder="填上传参考音后拿到的 voice ID（留空用模型默认音色）",
    )
    owner._voice_cosy_instruct = _add_line_row(
        owner, clay, "默认语气", "cosy_instruct", cfg.get("cosy_instruct"),
        placeholder="可留空：由 AI 按每句话语境自动生成语气与语速指令",
    )
    clay.addWidget(owner._sub_hint(
        "CosyVoice 2/3（云端推荐）：本机无需独显，1–2 秒出声；支持用自然语言指令按语境动态控制语速与情绪。"))
    lay.addWidget(cosy_box)
    owner._voice_cosy_box = cosy_box

    # --- IndexTTS 2 / 2.5 ---
    idx_box = QWidget()
    ilay = QVBoxLayout(idx_box)
    ilay.setContentsMargins(0, 0, 0, 0)
    ilay.setSpacing(6)
    owner._voice_indextts_url = _add_line_row(
        owner, ilay, "服务地址", "indextts_url", cfg.get("indextts_url"),
        placeholder="http://127.0.0.1:9883（远程 GPU 填公网/内网地址）",
    )
    owner._voice_indextts_key = _add_line_row(
        owner, ilay, "鉴权 Key", "indextts_api_key", cfg.get("indextts_api_key"),
        placeholder="可选：远程反代鉴权令牌", secret=True,
    )
    owner._voice_indextts_ref = _add_line_row(
        owner, ilay, "参考音色", "indextts_ref_audio", cfg.get("indextts_ref_audio"),
        placeholder="服务端参考音频路径或音色名（留空用服务端默认）",
    )
    alpha_row = rt['QHBoxLayout']()
    alpha_row.setContentsMargins(22, 0, 0, 0)
    alab = rt['QLabel']("情感强度")
    alab.setFixedWidth(76)
    alpha_row.addWidget(alab)
    spin = rt['QDoubleSpinBox']()
    spin.setRange(0.0, 1.2)
    spin.setSingleStep(0.05)
    spin.setDecimals(2)
    spin.setValue(float(cfg.get("indextts_emo_alpha", 0.85)))
    spin.setMinimumHeight(30)
    spin.valueChanged.connect(
        lambda v: owner._set_voice({"indextts_emo_alpha": round(float(v), 2)}))
    alpha_row.addWidget(spin)
    alpha_row.addStretch(1)
    ilay.addLayout(alpha_row)
    owner._voice_indextts_alpha = spin
    ilay.addWidget(owner._sub_hint(
        "IndexTTS 2/2.5：音色与情绪完全解耦 + 精确时长控速。在云端或独显机运行 tools\\indextts2_server.py 后填入地址即可直连。"))
    lay.addWidget(idx_box)
    owner._voice_indextts_box = idx_box
    _build_minimax_box(owner, lay, cfg)
    _build_fish_box(owner, lay, cfg)
    _build_moss_box(owner, lay, cfg)
    build_asr_backend_row(owner, lay, cfg)


def build_asr_backend_row(owner, lay, cfg):
    """构建本地语音识别（ASR）后端选择下拉框（SenseVoice / Paraformer-zh）。"""
    rt = owner._settings_runtime
    row = rt['QHBoxLayout']()
    row.setContentsMargins(22, 4, 0, 0)
    lab = rt['QLabel']("语音识别")
    lab.setFixedWidth(76)
    row.addWidget(lab)
    combo = rt['QComboBox']()
    combo.addItem("SenseVoice（0.14s·带情绪与标点）", "sensevoice")
    combo.addItem("Paraformer-zh（0.09s·纯普通话极稳）", "paraformer")
    cur = str((cfg or {}).get("asr_backend") or "sensevoice").strip().lower()
    idx = combo.findData(cur)
    combo.setCurrentIndex(idx if idx >= 0 else 0)
    combo.setMinimumHeight(30)
    combo.setSizeAdjustPolicy(
        rt['QComboBox'].SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(0)
    combo.currentIndexChanged.connect(
        lambda _i, _c=combo: owner._set_voice({"asr_backend": _c.currentData() or "sensevoice"}))
    row.addWidget(combo, 1)
    lay.addLayout(row)
    lay.addWidget(owner._sub_hint(
        "离线本地识别引擎：SenseVoice 支持情绪/标点与多语种；Paraformer-zh 纯中文极速稳定，切换后下一轮语音自动生效。"))
    owner._voice_asr_backend = combo


def _build_fish_box(owner, lay, cfg):
    """构建 Fish Audio 云端李诗雅配置面板。"""
    rt = owner._settings_runtime
    fbox = rt['QWidget']()
    flay = rt['QVBoxLayout'](fbox)
    flay.setContentsMargins(0, 0, 0, 0)
    flay.setSpacing(6)
    owner._voice_fish_key = _add_line_row(
        owner, flay, "API Key", "fish_api_key", cfg.get("fish_api_key"),
        placeholder="填写 Fish Audio API Key", secret=True,
    )
    owner._voice_fish_model = _add_line_row(
        owner, flay, "模型名", "fish_model", cfg.get("fish_model"),
        placeholder="s3-pro-free（不可用自动回退 s2.1-pro-free）",
    )
    owner._voice_fish_ref = _add_line_row(
        owner, flay, "音色 ID", "fish_reference_id", cfg.get("fish_reference_id"),
        placeholder="克隆的李诗雅音色 ID",
    )
    flay.addWidget(owner._sub_hint(
        "Fish Audio：云端仿真人李诗雅，断网或不可用时自动无缝回退本地 GPT-SoVITS。"))
    lay.addWidget(fbox)
    owner._voice_fish_box = fbox


def _build_moss_box(owner, lay, cfg):
    """构建 MOSS TTS 云端配置面板。"""
    rt = owner._settings_runtime
    mbox = rt['QWidget']()
    mlay = rt['QVBoxLayout'](mbox)
    mlay.setContentsMargins(0, 0, 0, 0)
    mlay.setSpacing(6)
    owner._voice_moss_key = _add_line_row(
        owner, mlay, "API Key", "moss_api_key", cfg.get("moss_api_key"),
        placeholder="填写 MOSS 开放平台 API Key", secret=True,
    )
    owner._voice_moss_model = _add_line_row(
        owner, mlay, "模型名", "moss_model", cfg.get("moss_model"),
        placeholder="moss-tts-2.0-flash-preview（或 moss-tts-2.0-pro-preview）",
    )
    owner._voice_moss_voice = _add_line_row(
        owner, mlay, "音色 ID", "moss_voice_id", cfg.get("moss_voice_id"),
        placeholder="克隆的李诗雅私有音色 ID",
    )
    mlay.addWidget(owner._sub_hint(
        "MOSS TTS：支持原生 [pause] 停顿控制，异常时自动两级回退 Fish Audio → 本地 GPT-SoVITS。"))
    lay.addWidget(mbox)
    owner._voice_moss_box = mbox


def _build_minimax_box(owner, lay, cfg):
    """构建 MiniMax Speech 2.8 配置面板。"""
    rt = owner._settings_runtime
    mm_box = rt['QWidget']()
    mlay = rt['QVBoxLayout'](mm_box)
    mlay.setContentsMargins(0, 0, 0, 0)
    mlay.setSpacing(6)
    owner._voice_minimax_url = _add_line_row(
        owner, mlay, "接口地址", "minimax_url", cfg.get("minimax_url"),
        placeholder="https://api.minimaxi.com",
    )
    owner._voice_minimax_key = _add_line_row(
        owner, mlay, "API Key", "minimax_api_key", cfg.get("minimax_api_key"),
        placeholder="填写 MiniMax 开放平台 API Key", secret=True,
    )
    owner._voice_minimax_gid = _add_line_row(
        owner, mlay, "GroupId", "minimax_group_id", cfg.get("minimax_group_id"),
        placeholder="填写 MiniMax 账户 GroupId",
    )
    owner._voice_minimax_model = _add_line_row(
        owner, mlay, "模型名", "minimax_model", cfg.get("minimax_model"),
        placeholder="speech-2.8-hd 或 speech-2.8-turbo",
    )
    owner._voice_minimax_voice = _add_line_row(
        owner, mlay, "音色 ID", "minimax_voice_id", cfg.get("minimax_voice_id"),
        placeholder="克隆的李诗雅音色 ID（如 lisy_pet_v1）",
    )
    mlay.addWidget(owner._sub_hint(
        "MiniMax Speech 2.8：电影级连续情绪与气声，延迟 <1 秒；断网或不可用时自动无缝回退本地 GPT-SoVITS。"))
    lay.addWidget(mm_box)
    owner._voice_minimax_box = mm_box


def sync_expressive_voice_boxes(owner, eng: str):
    """按当前引擎精确控制各引擎配置盒的显隐。"""
    if getattr(owner, "_voice_gpt_model_box", None) is not None:
        owner._voice_gpt_model_box.setVisible(eng == "yin1")
    if getattr(owner, "_voice_rvc_url_box", None) is not None:
        owner._voice_rvc_url_box.setVisible(eng == "edge")
    if getattr(owner, "_voice_gpt_url_box", None) is not None:
        owner._voice_gpt_url_box.setVisible(eng == "yin1")
    if getattr(owner, "_voice_cosy_box", None) is not None:
        owner._voice_cosy_box.setVisible(eng == "cosyvoice")
    if getattr(owner, "_voice_indextts_box", None) is not None:
        owner._voice_indextts_box.setVisible(eng == "indextts")
    if getattr(owner, "_voice_minimax_box", None) is not None:
        owner._voice_minimax_box.setVisible(eng == "minimax")
    if getattr(owner, "_voice_fish_box", None) is not None:
        owner._voice_fish_box.setVisible(eng == "fish")
    if getattr(owner, "_voice_moss_box", None) is not None:
        owner._voice_moss_box.setVisible(eng == "moss")
