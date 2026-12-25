# -*- coding: utf-8 -*-
"""设置窗口 —— 语音页（从 settings_services.py 拆出）。"""

import os
from petcore import ui_style
from petcore.timeouts import PROBE_HTTP_SHORT


class VoiceSettingsPage:

    def _build_voice_page(self, lay):
        """语音设置页：按「基础与引擎 / 声音与联动 / 服务与测试」三张统一卡片分组排版。"""
        self._title(lay, "语音", "离线语音合成与翻唱配置；开启后可在聊天顶栏一键切语音/文字回复。")
        cfg = self.app.voice_cfg()
        c_engine = self._card(lay, "基础与引擎") if hasattr(self, "_card") else lay
        self._build_voice_enable(c_engine, cfg)
        self._build_voice_engine(c_engine, cfg)
        self._build_voice_voice(c_engine, cfg)
        self._build_voice_urls(c_engine, cfg)

        c_audio = self._card(lay, "声音与联动") if hasattr(self, "_card") else lay
        self._build_voice_volume(c_audio, cfg)

        from petcore.settings.voice_advanced import build_voice_advanced_section
        build_voice_advanced_section(self, lay)

        c_srv = self._card(lay, "服务与测试") if hasattr(self, "_card") else lay
        self._build_voice_actions(c_srv)
        lay.addStretch(1)
        # 测试结果从子线程切回主线程
        try:
            self._voice_test_done.connect(self._on_voice_test_done)
        except Exception:
            pass
        # 打开页面时拉一次服务端当前音色（异步，不阻塞）
        try:
            self._refresh_voice_loaded()
        except Exception:
            pass

    def _build_voice_enable(self, lay, cfg):
        """① 启用语音开关。"""
        self._voice_enabled = self._check(
            lay, "启用语音", bool(cfg.get("enabled")),
            lambda on: self._set_voice({"enabled": bool(on)}),
            "关闭时完全不请求语音服务，只显示气泡。")

    def _build_voice_engine(self, lay, cfg):
        """② 合成引擎选择（GPT-SoVITS 主力 / Edge-TTS 备用）。"""
        erow = self._settings_runtime['QHBoxLayout']()
        erow.setContentsMargins(22, 0, 0, 0)
        elab = self._settings_runtime['QLabel']("合成引擎")
        elab.setFixedWidth(76)
        erow.addWidget(elab)
        self._voice_engine = self._settings_runtime['QComboBox']()
        self._voice_engine.addItem(
            "Fish Audio（云端仿真人·克隆李诗雅）", "fish")
        self._voice_engine.addItem(
            "MOSS TTS（云端快速·克隆李诗雅）", "moss")
        self._voice_engine.addItem(
            "GPT-SoVITS（本地离线·李诗雅 S3 精修）", "yin1")
        _eng = cfg.get("engine") or "fish"
        for i in range(self._voice_engine.count()):
            if self._voice_engine.itemData(i) == _eng:
                self._voice_engine.setCurrentIndex(i)
                break
        self._voice_engine.currentIndexChanged.connect(
            lambda _i: self._on_voice_engine_changed())
        self._voice_engine.setMinimumHeight(30)
        self._voice_engine.setSizeAdjustPolicy(self._settings_runtime['QComboBox'].SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._voice_engine.setMinimumContentsLength(0)
        erow.addWidget(self._voice_engine, 1)
        lay.addLayout(erow)
        lay.addWidget(self._sub_hint(
            "Fish Audio（推荐）：云端高拟真李诗雅，断网或异常时自动无缝回退本地 GPT-SoVITS。\n"
            "MOSS TTS：云端极速合成，支持原生停顿控制，异常时自动两级回退 Fish Audio → 本地 GPT-SoVITS。\n"
            "GPT-SoVITS：本机离线直出，26 分钟微调李诗雅 + S3 母带精修，完全不依赖联网。"))

    def _build_voice_voice(self, lay, cfg):
        """③ 音色（.pth）选择：下拉扫描 + 浏览任意路径 + s1 配对显示。

        只有 engine=yin1（GPT-SoVITS）才用得上；其它引擎置灰。
        换音色必须重启服务才生效，所以这里只负责写配置 + 提示。
        """
        from petcore import voice_models as VM
        self._vm = VM

        QWidget = self._settings_runtime['QWidget']
        QVBoxLayout = self._settings_runtime['QVBoxLayout']
        self._voice_gpt_model_box = QWidget()
        mlay = QVBoxLayout(self._voice_gpt_model_box)
        mlay.setContentsMargins(0, 0, 0, 0)
        mlay.setSpacing(6)

        vrow = self._settings_runtime['QHBoxLayout']()
        vrow.setContentsMargins(22, 0, 0, 0)
        vlab = self._settings_runtime['QLabel']("音色")
        vlab.setFixedWidth(76)
        vrow.addWidget(vlab)

        self._voice_pth = self._settings_runtime['QComboBox']()
        self._voice_pth.setMinimumHeight(30)
        self._voice_pth.setSizeAdjustPolicy(
            self._settings_runtime['QComboBox']
            .SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._voice_pth.setMinimumContentsLength(0)
        vrow.addWidget(self._voice_pth, 1)

        self._voice_pth_scan_btn = self._settings_runtime['QPushButton']("刷新")
        self._voice_pth_scan_btn.setFixedWidth(56)
        self._voice_pth_scan_btn.setToolTip("重新扫描 voice-server\\refs\\models 下的 .pth")
        self._voice_pth_scan_btn.clicked.connect(self._voice_rescan_voices)
        vrow.addWidget(self._voice_pth_scan_btn)

        self._voice_pth_browse_btn = self._settings_runtime['QPushButton']("浏览…")
        self._voice_pth_browse_btn.setFixedWidth(72)
        self._voice_pth_browse_btn.setToolTip("手动指定任意 .pth 文件（含项目外路径）")
        self._voice_pth_browse_btn.clicked.connect(self._voice_browse_pth)
        vrow.addWidget(self._voice_pth_browse_btn)
        mlay.addLayout(vrow)

        # s1 语调模型：自动配对，也可手动改
        srow = self._settings_runtime['QHBoxLayout']()
        srow.setContentsMargins(22, 0, 0, 0)
        slab = self._settings_runtime['QLabel']("语调模型")
        slab.setFixedWidth(76)
        srow.addWidget(slab)
        self._voice_ckpt = self._settings_runtime['QComboBox']()
        self._voice_ckpt.setMinimumHeight(28)
        self._voice_ckpt.setSizeAdjustPolicy(
            self._settings_runtime['QComboBox']
            .SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._voice_ckpt.setMinimumContentsLength(0)
        srow.addWidget(self._voice_ckpt, 1)
        self._voice_ckpt_browse_btn = self._settings_runtime['QPushButton']("浏览…")
        self._voice_ckpt_browse_btn.setFixedWidth(72)
        self._voice_ckpt_browse_btn.setToolTip("手动指定 s1（.ckpt）语调模型")
        self._voice_ckpt_browse_btn.clicked.connect(self._voice_browse_ckpt)
        srow.addWidget(self._voice_ckpt_browse_btn)
        mlay.addLayout(srow)

        self._voice_pth_hint = self._sub_hint("")
        mlay.addWidget(self._voice_pth_hint)
        lay.addWidget(self._voice_gpt_model_box)

        self._voice_pth.currentIndexChanged.connect(self._on_voice_pth_changed)
        self._voice_ckpt.currentIndexChanged.connect(self._on_voice_ckpt_changed)
        self._voice_fill_voices(cfg)
        self._apply_voice_engine_state(cfg)

    def _voice_fill_voices(self, cfg):
        """填充音色下拉：扫描结果 + 当前配置（即使不在扫描结果里也要显示）。"""
        VM = self._vm
        app_dir = self._settings_runtime['APP_DIR']
        self._voice_scan_cache = VM.scan_voices(app_dir)

        self._voice_pth.blockSignals(True)
        self._voice_pth.clear()
        cur_pth = (cfg.get("sovits_path") or "").strip()
        cur_abs = cur_pth if os.path.isabs(cur_pth) else (
            os.path.join(app_dir, cur_pth) if cur_pth else "")

        seen = set()
        for v in self._voice_scan_cache:
            label = v["name"]
            if v["group"]:
                label = "%s　（%s）" % (v["name"], v["group"])
            if not v["ok"]:
                label += "　⚠ " + (v["reason"] or "不可用")
            self._voice_pth.addItem(label, v["pth"])
            seen.add(os.path.abspath(v["pth"]))

        # 当前配置若不在扫描结果里（如项目外路径），补一项
        if cur_abs and os.path.abspath(cur_abs) not in seen:
            self._voice_pth.addItem(
                "%s　（当前配置）" % os.path.basename(cur_pth), cur_abs)

        # 选中当前配置
        idx = -1
        if cur_abs:
            for i in range(self._voice_pth.count()):
                d = self._voice_pth.itemData(i) or ""
                if os.path.abspath(d) == os.path.abspath(cur_abs):
                    idx = i
                    break
        self._voice_pth.setCurrentIndex(idx if idx >= 0 else 0)
        self._voice_pth.blockSignals(False)

        self._voice_fill_ckpt(cfg, cur_abs)
        self._refresh_voice_pth_hint(cfg, cur_abs)

    def _voice_fill_ckpt(self, cfg, pth_abs):
        """填充语调模型下拉：当前配置 + 自动配对结果 + 同组其它候选。"""
        VM = self._vm
        app_dir = self._settings_runtime['APP_DIR']
        cur = (cfg.get("gpt_path") or "").strip()
        cur_abs = cur if os.path.isabs(cur) else (
            os.path.join(app_dir, cur) if cur else "")

        auto = ""
        if pth_abs:
            auto = VM.find_ckpt_for(pth_abs, app_dir)

        self._voice_ckpt.blockSignals(True)
        self._voice_ckpt.clear()
        seen = set()
        for label, path in (("（自动配对）", auto),
                            ("（当前配置）", cur_abs)):
            if not path:
                continue
            key = os.path.abspath(path)
            if key in seen:
                continue
            seen.add(key)
            self._voice_ckpt.addItem("%s　%s" % (label, os.path.basename(path)),
                                     path)
        if not self._voice_ckpt.count():
            self._voice_ckpt.addItem("（未找到，请浏览指定）", "")
        self._voice_ckpt.setCurrentIndex(0)
        self._voice_ckpt.blockSignals(False)

    def _refresh_voice_pth_hint(self, cfg, pth_abs):
        """音色提示行：显示当前选了谁、s1 配到谁、要不要重启。"""
        try:
            VM = self._vm
            app_dir = self._settings_runtime['APP_DIR']
            if not pth_abs:
                self._voice_pth_hint.setText(
                    "未指定音色 → 服务端用默认 yin1。选一个 .pth 才能用你自己的音色。")
                return
            ok, why = VM.check_pth(pth_abs)
            if not ok:
                self._voice_pth_hint.setText("⚠ %s：%s" % (
                    VM.display_path(pth_abs, app_dir), why))
                return
            auto = VM.find_ckpt_for(pth_abs, app_dir)
            bits = [VM.display_path(pth_abs, app_dir)]
            if auto:
                bits.append("s1 自动配对 → %s" % os.path.basename(auto))
            else:
                bits.append("⚠ 没找到配套 s1，请手动指定")
            self._voice_pth_hint.setText("　·　".join(bits))
        except Exception:
            pass

    def _on_voice_pth_changed(self, _i):
        """换音色：写 sovits_path，同时把自动配对的 s1 一起写进去。"""
        if getattr(self, "_voice_filling", False):
            return
        pth = self._voice_pth.currentData() or ""
        if not pth:
            return
        VM = self._vm
        app_dir = self._settings_runtime['APP_DIR']
        ok, why = VM.check_pth(pth)
        if not ok:
            self._voice_pth_hint.setText("⚠ 这个音色不可用：%s" % why)
            return
        auto = VM.find_ckpt_for(pth, app_dir)
        patch = {"sovits_path": VM.display_path(pth, app_dir)}
        if auto:
            patch["gpt_path"] = VM.display_path(auto, app_dir)
        self._set_voice(patch)
        # 下拉与提示按新配置重建
        cfg = self.app.voice_cfg()
        self._voice_filling = True
        try:
            self._voice_fill_ckpt(cfg, pth)
        finally:
            self._voice_filling = False
        self._refresh_voice_pth_hint(cfg, pth)
        self._voice_need_restart(True)

    def _on_voice_ckpt_changed(self, _i):
        """换 s1：写 gpt_path。"""
        if getattr(self, "_voice_filling", False):
            return
        ck = self._voice_ckpt.currentData() or ""
        if not ck:
            return
        VM = self._vm
        ok, why = VM.check_ckpt(ck)
        if not ok:
            self._voice_pth_hint.setText("⚠ 这个语调模型不可用：%s" % why)
            return
        self._set_voice({"gpt_path": VM.display_path(
            ck, self._settings_runtime['APP_DIR'])})
        self._voice_need_restart(True)

    def _voice_browse_pth(self):
        """浏览任意 .pth。"""
        p, _f = self._settings_runtime['QFileDialog'].getOpenFileName(
            self, "选择音色模型（.pth）",
            self._vm.models_root(self._settings_runtime['APP_DIR']),
            "SoVITS 音色模型 (*.pth)")
        if not p:
            return
        VM = self._vm
        ok, why = VM.check_pth(p)
        if not ok:
            self._voice_pth_hint.setText("⚠ %s：%s" % (os.path.basename(p), why))
            return
        auto = VM.find_ckpt_for(p, self._settings_runtime['APP_DIR'])
        patch = {"sovits_path": VM.display_path(
            p, self._settings_runtime['APP_DIR'])}
        if auto:
            patch["gpt_path"] = VM.display_path(
                auto, self._settings_runtime['APP_DIR'])
        self._set_voice(patch)
        cfg = self.app.voice_cfg()
        self._voice_filling = True
        try:
            self._voice_fill_voices(cfg)
        finally:
            self._voice_filling = False
        self._voice_need_restart(True)

    def _voice_browse_ckpt(self):
        """浏览任意 .ckpt（s1 语调模型）。"""
        p, _f = self._settings_runtime['QFileDialog'].getOpenFileName(
            self, "选择语调模型（.ckpt）",
            self._vm.models_root(self._settings_runtime['APP_DIR']),
            "GPT 语调模型 (*.ckpt)")
        if not p:
            return
        ok, why = self._vm.check_ckpt(p)
        if not ok:
            self._voice_pth_hint.setText("⚠ %s：%s" % (os.path.basename(p), why))
            return
        self._set_voice({"gpt_path": self._vm.display_path(
            p, self._settings_runtime['APP_DIR'])})
        cfg = self.app.voice_cfg()
        self._voice_filling = True
        try:
            self._voice_fill_ckpt(cfg, self._voice_pth.currentData() or "")
        finally:
            self._voice_filling = False
        self._voice_need_restart(True)

    def _voice_rescan_voices(self):
        """重新扫描音色目录。"""
        self._voice_filling = True
        try:
            self._voice_fill_voices(self.app.voice_cfg())
        finally:
            self._voice_filling = False

    def _on_voice_engine_changed(self):
        """引擎切换：存配置 + 音色区联动置灰。"""
        eng = self._voice_engine.currentData()
        self._set_voice({"engine": eng})
        self._apply_voice_engine_state(self.app.voice_cfg())
        self._voice_need_restart(True)

    def _apply_voice_engine_state(self, cfg):
        """只有 GPT-SoVITS 才需要选本地 .pth 音色；按引擎切换配置面板。"""
        eng = cfg.get("engine") or "edge"
        is_yin1 = eng == "yin1"
        for w in (getattr(self, "_voice_pth", None),
                  getattr(self, "_voice_ckpt", None)):
            if w is not None:
                w.setEnabled(is_yin1)
        for w in (getattr(self, "_voice_pth_scan_btn", None),
                  getattr(self, "_voice_pth_browse_btn", None),
                  getattr(self, "_voice_ckpt_browse_btn", None)):
            if w is not None:
                w.setEnabled(is_yin1)
        from petcore.settings.voice_expressive import sync_expressive_voice_boxes
        sync_expressive_voice_boxes(self, eng)

    def _voice_need_restart(self, flag):
        """标记「配置已改、需重启服务」。"""
        self._voice_restart_needed = bool(flag)
        self._refresh_voice_status()

    def _refresh_voice_loaded(self):
        """异步拉服务端 /health，拿到实际加载的音色名，写进状态行。"""
        cfg = self.app.voice_cfg()
        if (cfg.get("engine") or "edge") != "yin1":
            return
        url = (cfg.get("gpt_url") or "").strip()
        if not url:
            return

        import threading

        def work():
            name = ""
            try:
                import json as _json
                import urllib.request as _ur
                with _ur.urlopen(url.rstrip("/") + "/health", timeout=PROBE_HTTP_SHORT) as r:
                    d = _json.loads(r.read().decode("utf-8", "replace"))
                name = str(d.get("voice") or "")
            except Exception:
                name = ""
            self._voice_loaded_name = name

        threading.Thread(target=work, daemon=True).start()

    def _build_voice_urls(self, lay, cfg):
        """④ 服务地址（按当前引擎自动只显示对应地址框）。"""
        QWidget = self._settings_runtime['QWidget']
        QVBoxLayout = self._settings_runtime['QVBoxLayout']

        self._voice_rvc_url_box = QWidget()
        rlay = QVBoxLayout(self._voice_rvc_url_box)
        rlay.setContentsMargins(0, 0, 0, 0)
        rlay.setSpacing(4)
        row = self._settings_runtime['QHBoxLayout']()
        row.setContentsMargins(22, 0, 0, 0)
        lab = self._settings_runtime['QLabel']("服务地址")
        lab.setFixedWidth(76)
        row.addWidget(lab)
        self._voice_url = self._settings_runtime['QLineEdit'](str(cfg.get("url") or ""))
        self._voice_url.setMinimumHeight(30)
        self._voice_url.editingFinished.connect(
            lambda: self._set_voice({"url": self._voice_url.text().strip()}))
        row.addWidget(self._voice_url, 1)
        rlay.addLayout(row)
        rlay.addWidget(self._sub_hint(
            "默认 127.0.0.1:9880。服务在别的机器上就填那台的 IP。"))
        lay.addWidget(self._voice_rvc_url_box)

        # GPT-SoVITS（yin1）服务地址：仅当引擎选 yin1 时显示
        self._voice_gpt_url_box = QWidget()
        glay = QVBoxLayout(self._voice_gpt_url_box)
        glay.setContentsMargins(0, 0, 0, 0)
        glay.setSpacing(4)
        grow = self._settings_runtime['QHBoxLayout']()
        grow.setContentsMargins(22, 0, 0, 0)
        glab = self._settings_runtime['QLabel']("GPT 地址")
        glab.setFixedWidth(76)
        grow.addWidget(glab)
        self._voice_gpt_url = self._settings_runtime['QLineEdit'](str(cfg.get("gpt_url") or ""))
        self._voice_gpt_url.setMinimumHeight(30)
        self._voice_gpt_url.editingFinished.connect(
            lambda: self._set_voice(
                {"gpt_url": self._voice_gpt_url.text().strip()}))
        grow.addWidget(self._voice_gpt_url, 1)
        glay.addLayout(grow)
        glay.addWidget(self._sub_hint(
            "默认 127.0.0.1:9882。GPT-SoVITS 专用，本机离线推理，不需要 Edge-TTS。"))
        lay.addWidget(self._voice_gpt_url_box)
        from petcore.settings.voice_expressive import build_expressive_voice_boxes
        build_expressive_voice_boxes(self, lay, cfg)
        self._apply_voice_engine_state(cfg)

    def _build_voice_volume(self, lay, cfg):
        """④ 音量：滑块与数字框双向同步。"""
        vrow = self._settings_runtime['QHBoxLayout']()
        vrow.setContentsMargins(22, 0, 0, 0)
        vlab = self._settings_runtime['QLabel']("音量")
        vlab.setFixedWidth(76)
        vrow.addWidget(vlab)
        self._voice_vol = self._settings_runtime['QSlider'](self._settings_runtime['Qt'].Orientation.Horizontal)
        self._voice_vol.setRange(0, 100)
        self._voice_vol.setValue(int(cfg.get("volume") or 80))
        self._voice_vol.setMinimumWidth(200)
        vrow.addWidget(self._voice_vol, 1)
        self._voice_vol_box = self._settings_runtime['QSpinBox']()
        self._voice_vol_box.setRange(0, 100)
        self._voice_vol_box.setValue(int(cfg.get("volume") or 80))
        self._voice_vol_box.setFixedWidth(80)
        vrow.addWidget(self._voice_vol_box)
        lay.addLayout(vrow)
        lay.addWidget(self._sub_hint("0 静音，100 最大。"))

        def from_slider(v):
            if self._voice_vol_box.value() != v:
                self._voice_vol_box.blockSignals(True)
                self._voice_vol_box.setValue(int(v))
                self._voice_vol_box.blockSignals(False)
            self._set_voice({"volume": int(v)})

        def from_box(v):
            if self._voice_vol.value() != v:
                self._voice_vol.blockSignals(True)
                self._voice_vol.setValue(int(v))
                self._voice_vol.blockSignals(False)
            self._set_voice({"volume": int(v)})

        self._voice_vol.valueChanged.connect(from_slider)
        self._voice_vol_box.valueChanged.connect(from_box)

        # 语速微调（0.85x ~ 1.10x，实时透传 9882，免重启生效）
        srow = self._settings_runtime['QHBoxLayout']()
        srow.setContentsMargins(22, 4, 0, 0)
        slab = self._settings_runtime['QLabel']("语速")
        slab.setFixedWidth(76)
        srow.addWidget(slab)
        self._voice_speed = self._settings_runtime['QSlider'](
            self._settings_runtime['Qt'].Orientation.Horizontal)
        self._voice_speed.setRange(85, 110)
        cur_spd = int(round(float(cfg.get("speed") or 0.96) * 100))
        cur_spd = max(85, min(110, cur_spd))
        self._voice_speed.setValue(cur_spd)
        self._voice_speed.setMinimumWidth(200)
        srow.addWidget(self._voice_speed, 1)
        self._voice_speed_val = self._settings_runtime['QLabel']("%.2fx" % (cur_spd / 100.0))
        self._voice_speed_val.setFixedWidth(56)
        srow.addWidget(self._voice_speed_val)
        lay.addLayout(srow)
        lay.addWidget(self._sub_hint(
            "0.85x 偏慢从容，0.96x 默认自然，1.10x 偏快；调整后下一句立刻生效，无需重启服务。"))

        def _on_speed(iv):
            sp = round(int(iv) / 100.0, 2)
            self._voice_speed_val.setText("%.2fx" % sp)
            self._set_voice({"speed": sp})

        self._voice_speed.valueChanged.connect(_on_speed)

        # 收到聊天语音自动播放（开启时流式边合成边播，首音更快，播完保留语音条）
        self._voice_autoplay = self._settings_runtime['QCheckBox'](
            "收到聊天语音自动播放（流式边合成边播）")
        self._voice_autoplay.setChecked(bool(cfg.get("chat_voice_autoplay", True)))
        self._voice_autoplay.setStyleSheet("margin-left:22px;margin-top:4px;")
        self._voice_autoplay.toggled.connect(
            lambda checked: self._set_voice({"chat_voice_autoplay": bool(checked)}))
        lay.addWidget(self._voice_autoplay)
        lay.addWidget(self._sub_hint(
            "开启后聊天语音回复边生成边开口，播完仍保留语音条可随时回放；关闭则只生成语音条由你手动点播。"))

        # 提醒/待办语音轻播报（受免打扰时段自动保护）
        self._voice_remind = self._settings_runtime['QCheckBox'](
            "提醒与待办语音轻播报（免打扰时段自动静音）")
        self._voice_remind.setChecked(bool(cfg.get("remind_voice", True)))
        self._voice_remind.setStyleSheet("margin-left:22px;margin-top:4px;")
        self._voice_remind.toggled.connect(
            lambda checked: self._set_voice({"remind_voice": bool(checked)}))
        lay.addWidget(self._voice_remind)
        lay.addWidget(self._sub_hint(
            "喝水、久坐、待办与日程提醒触发时用宠物音色轻声念一句；免打扰时段内聊天与提醒均自动静音外放。"))

    def _build_voice_actions(self, lay):
        """⑤ 启动服务 / 测试语音 按钮 + 状态行。"""
        lay.addSpacing(8)
        trow = self._settings_runtime['QHBoxLayout']()
        trow.setContentsMargins(22, 0, 0, 0)
        self._voice_start_btn = self._settings_runtime['QPushButton']("启动语音服务")
        self._voice_start_btn.setToolTip(
            "按当前引擎拉起对应的本机语音服务（独立窗口）。"
            "启动后语音功能才能用。\n"
            "yin1 → GPT-SoVITS(9882)；edge → Edge-TTS + RVC(9880)。")
        self._voice_start_btn.clicked.connect(self._voice_start_server)
        trow.addWidget(self._voice_start_btn)
        self._voice_restart_btn = self._settings_runtime['QPushButton']("重启语音服务")
        self._voice_restart_btn.setToolTip(
            "换了音色 / 语调模型后必须重启，服务才会重新加载模型。\n"
            "只对 GPT-SoVITS(yin1) 有效。")
        self._voice_restart_btn.clicked.connect(self._voice_restart_server)
        trow.addWidget(self._voice_restart_btn)
        self._voice_test_btn = self._settings_runtime['QPushButton']("测试语音")
        self._voice_test_btn.setToolTip("让宠物念一句测试台词")
        self._voice_test_btn.clicked.connect(self._voice_test)
        trow.addWidget(self._voice_test_btn)
        trow.addStretch(1)
        lay.addLayout(trow)

        self._voice_status = self._settings_runtime['QLabel']("")
        self._voice_status.setWordWrap(True)
        self._voice_status.setStyleSheet(
            ui_style.hint_qss(22))
        lay.addWidget(self._voice_status)
        self._refresh_voice_status()

    def _set_voice(self, patch):
        try:
            saved = self.app.save_voice_cfg(patch)
            if saved is not False:
                cw = getattr(self.app, "chat_win", None)
                if cw is not None and hasattr(cw, "sync_voice_ui"):
                    try:
                        cw.sync_voice_ui()
                    except Exception:
                        pass
            if saved is False:
                cfg = self.app.voice_cfg()
                for widget, value in ((self._voice_enabled, cfg.get("enabled", False)),
                                      (self._voice_vol, cfg.get("volume", 80)),
                                      (self._voice_vol_box, cfg.get("volume", 80)),
                                      (getattr(self, "_voice_autoplay", None),
                                       cfg.get("chat_voice_autoplay", True)),
                                      (getattr(self, "_voice_remind", None),
                                       cfg.get("remind_voice", True)),
                                      (getattr(self, "_voice_wake_word", None),
                                       cfg.get("wake_word_enabled", False)),
                                      (getattr(self, "_voice_speaker_lock", None),
                                       cfg.get("speaker_lock_enabled", False))):
                    if widget is None:
                        continue
                    blocked = widget.blockSignals(True)
                    if isinstance(widget, self._settings_runtime['QCheckBox']):
                        widget.setChecked(bool(value))
                    else:
                        widget.setValue(int(value))
                    widget.blockSignals(blocked)
                blocked = self._voice_engine.blockSignals(True)
                self._voice_engine.setCurrentIndex(self._voice_engine.findData(cfg.get("engine", "edge")))
                self._voice_engine.blockSignals(blocked)
                self._voice_status.setText("保存失败，原语音设置仍生效；输入已保留，请重试。")
                return self._setting_feedback(False)
            self._refresh_voice_status()
            return self._setting_feedback(True)
        except Exception as ex:
            self._settings_runtime['log']("[设置] 保存语音配置失败: %s: %s"
                % (type(ex).__name__, ex), self._settings_runtime['logging'].WARNING)
            return self._setting_feedback(False)

    def _refresh_voice_status(self):
        try:
            cfg = self.app.voice_cfg()
            if not cfg.get("enabled"):
                self._voice_status.setText("未启用")
                return
            _eng = cfg.get("engine") or "fish"
            if _eng == "fish":
                _addr = cfg.get("fish_model") or "s3-pro-free"
            elif _eng == "moss":
                _addr = cfg.get("moss_model") or "moss-tts-2.0-flash-preview"
            elif _eng == "yin1":
                _addr = cfg.get("gpt_url")
            elif _eng == "voxcpm":
                _addr = cfg.get("vox_url")
            else:
                _addr = cfg.get("url")
            bits = ["已启用", str(_eng), str(_addr),
                    "音量 %d%%" % cfg.get("volume", 80)]
            # GPT-SoVITS：显示配置的音色 + 服务端实际加载的音色
            if _eng == "yin1":
                _pth = (cfg.get("sovits_path") or "").strip()
                _want = os.path.splitext(os.path.basename(_pth))[0] if _pth else ""
                if _want:
                    bits.append("音色 %s" % _want)
                _got = getattr(self, "_voice_loaded_name", "")
                if _got and _want and _got != _want:
                    # 配置与实际不符：多半是换了音色没重启
                    bits.append("⚠ 服务端仍加载 %s，需重启" % _got)
                elif _got and not _want:
                    bits.append("服务端 %s" % _got)
            if getattr(self, "_voice_restart_needed", False):
                bits.append("⚠ 配置已改，点「重启语音服务」生效")
            self._voice_status.setText(" · ".join(bits))
        except Exception:
            pass

    def _voice_restart_server(self):
        """重启语音服务：杀掉占端口的旧进程，再按当前配置重新拉起。

        换音色 / 语调模型后必须重启——服务只在启动时加载模型。
        """
        btn = getattr(self, "_voice_restart_btn", None)
        if btn is not None:
            btn.setEnabled(False)
        cfg = self.app.voice_cfg()
        _eng = cfg.get("engine") or "edge"
        self._voice_status.setText("…正在重启语音服务（换音色后必须重启）")

        import threading
        from petcore.voice import tts as V

        result = {}

        def work():
            try:
                if _eng == "yin1":
                    url = cfg.get("gpt_url") or "http://127.0.0.1:9882"
                elif _eng == "voxcpm":
                    url = cfg.get("vox_url") or "http://127.0.0.1:9881"
                else:
                    url = cfg.get("url") or "http://127.0.0.1:9880"
                killed, kmsg = V.stop_server(url)
                result["killed"] = killed
                result["kmsg"] = kmsg
                # 等端口真正释放（最多 10 秒）
                import time as _t
                for _ in range(20):
                    if not V.is_server_running(url):
                        break
                    _t.sleep(0.5)
                if _eng == "yin1":
                    ok, msg = V.start_gpt_server(url, wait=90)
                elif _eng == "voxcpm":
                    ok, msg = V.start_vox_server(url, wait=180)
                else:
                    ok, msg = V.start_server(url, wait=40)
                result["ok"] = ok
                result["msg"] = msg
            except Exception as ex:
                result["ok"] = False
                result["msg"] = "%s: %s" % (type(ex).__name__, ex)
            self._voice_srv_result = result

        threading.Thread(target=work, daemon=True).start()
        self._voice_srv_poll = self.startTimer(1000)

    def _voice_start_server(self):
        """启动语音服务：子线程拉起 + 轮询，结果写状态栏。

        按当前引擎选对应服务，避免选 yin1 却去拉 RVC。
        """
        btn = getattr(self, "_voice_start_btn", None)
        if btn is not None:
            btn.setEnabled(False)
        _eng = (self.app.voice_cfg().get("engine") or "edge")
        self._voice_status.setText("…正在启动语音服务（首次需加载模型）")

        import threading
        from petcore.voice import tts as V

        result = {}
        cfg = self.app.voice_cfg()

        def work():
            try:
                if _eng == "yin1":
                    ok, msg = V.start_gpt_server(
                        cfg.get("gpt_url") or "http://127.0.0.1:9882",
                        wait=60)
                elif _eng == "voxcpm":
                    ok, msg = V.start_vox_server(
                        cfg.get("vox_url") or "http://127.0.0.1:9881",
                        wait=180)
                else:
                    ok, msg = V.start_server(
                        cfg.get("url") or "http://127.0.0.1:9880",
                        wait=40)
                result["ok"] = ok
                result["msg"] = msg
            except Exception as ex:
                result["ok"] = False
                result["msg"] = "%s: %s" % (type(ex).__name__, ex)
            # 轮询标志位（QTimer 只能在主线程用）
            self._voice_srv_result = result

        threading.Thread(target=work, daemon=True).start()

        # 用现有测试结果信号轮询（1 秒一次，直到拿到结果）
        self._voice_srv_poll = self.startTimer(1000)

    def _voice_test(self):
        """测试语音：子线程走完整链路，成功则真的播放，失败给明确原因。

        按当前引擎选对应服务，避免选 yin1 却去测 RVC。
        """
        cfg = self.app.voice_cfg()
        if not cfg.get("enabled"):
            self._voice_status.setText("先勾选「启用语音」再测试")
            return
        _eng = cfg.get("engine") or "edge"
        if _eng == "yin1":
            url = (cfg.get("gpt_url") or "").strip()
            wait_hint = "首次约 20 秒"
        elif _eng == "voxcpm":
            url = (cfg.get("vox_url") or "").strip()
            wait_hint = "VoxCPM 较慢，可能要几分钟"
        else:
            url = (cfg.get("url") or "").strip()
            wait_hint = "首次约 12 秒"
        if not url:
            self._voice_status.setText("✗ 请先填服务地址")
            return
        btn = getattr(self, "_voice_test_btn", None)
        if btn is not None:
            btn.setEnabled(False)
        self._voice_status.setText("…正在生成（%s，请稍等）" % wait_hint)

        import threading

        def work():
            from petcore.voice import tts as V
            t0 = self._settings_runtime['time'].time()
            # 走当前引擎的合成路径，与日常使用完全一致
            out, err = V.synthesize(cfg, "哼，笨蛋主人，听见了吗？")
            dt = self._settings_runtime['time'].time() - t0
            self._voice_test_done.emit(out, err, dt)

        threading.Thread(target=work, daemon=True).start()

    def _on_voice_test_done(self, out, err, dt):
        """测试结果回主线程：成功播放，失败显示原因。"""
        btn = getattr(self, "_voice_test_btn", None)
        if btn is not None:
            btn.setEnabled(True)
        if err:
            hint = ""
            if "refused" in err or "ConnectionError" in err:
                hint = "语音服务没启动？请运行 tools\\启动语音服务.bat"
            elif "edge-tts" in err or "bing" in err:
                hint = "Edge-TTS 联网失败，检查网络/代理"
            # 错误本体可能已带提示，不重复拼接
            if hint and hint not in err:
                err = "%s（%s）" % (err.split("（")[0].rstrip("：: "), hint)
            self._voice_status.setText("✗ 失败：%s" % err[:140])
            return
        try:
            self.app._voice_player._play_bytes(
                out, self.app.voice_cfg().get("volume", 80))
            from petcore.voice.coordinator import _wav_duration_sec
            dur = _wav_duration_sec(out)
            cps = (9.0 / dur) if dur > 0.1 else 0.0
            vname = getattr(self, "_voice_loaded_name", "") or ""
            vtag = ("，音色 %s" % vname) if vname else ""
            self._voice_status.setText(
                "✓ 成功（耗时 %.1fs，音频 %.1fs / %.1f字/秒%s）"
                % (dt, dur, cps, vtag))
        except Exception as ex:
            self._voice_status.setText("✓ 生成成功，但播放失败：%s" % ex)
