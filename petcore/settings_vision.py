# -*- coding: utf-8 -*-
"""现有SettingsWindow领域方法；配置/窗口/运行状态仍由宿主持有。

原模块全局通过宿主引用读取，保留主题更新与测试替换入口；不反向导入宿主。
"""


class VisionSettingsPage:

    def _build_vision_into(self, lay):
        """把原「视觉」页的全部控件原样填进给定布局（聊天页第 ④ 组）。

        按职责分五段，**控件创建顺序与拆分前逐行一致**（Qt 布局对插入
        顺序敏感，重排会改外观）：
          ① _build_vision_services  服务管理（多服务多 Key）
          ② _build_vision_form      基础表单（Key / 地址 / 模型 / 风格）
          ③ _build_vision_rule      识别规则（创建但不入布局）
          ④ _build_vision_advanced  高级设置（上限 / 清晰度 / 超时 / 存图）
          ⑤ _build_vision_actions   分隔线 + 按钮行 + 状态栏 + 明文 Key 提示
        """
        self._build_vision_services(lay)
        self._build_vision_form(lay)
        self._build_vision_rule()
        self._build_vision_advanced()
        self._build_vision_actions(lay)

    def _build_vision_services(self, lay):
        """① 服务管理（多服务多 Key）。

        设计来源：API Key Manager（MIT）——同一供应商可挂多个 Key，
        按服务分组，切换服务不用重填。放在原有三字段之前，
        选服务会自动填充下面的 Key / 地址 / 模型。
        """
        self._build_service_picker(lay)

    def _build_vision_form(self, lay):
        """② 基础表单：视觉 Key / 接口地址 / 视觉模型 / 描述风格。"""
        _rowh = 30

        # 全部基础字段放进同一个 QFormLayout
        form = self._settings_runtime['QFormLayout']()
        form.setLabelAlignment(self._settings_runtime['Qt'].AlignmentFlag.AlignRight | self._settings_runtime['Qt'].AlignmentFlag.AlignVCenter)
        form.setFormAlignment(self._settings_runtime['Qt'].AlignmentFlag.AlignLeft | self._settings_runtime['Qt'].AlignmentFlag.AlignTop)
        form.setFieldGrowthPolicy(self._settings_runtime['QFormLayout'].FieldGrowthPolicy.ExpandingFieldsGrow)
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(6)
        form.setContentsMargins(22, 0, 0, 0)

        # 1) 视觉 Key（占满整行，右侧只留「显示/隐藏」）
        self.vision_key = self._settings_runtime['QLineEdit']()
        self.vision_key.setEchoMode(self._settings_runtime['QLineEdit'].EchoMode.Password)
        self.vision_key.setMinimumHeight(_rowh)
        self.vision_key.textChanged.connect(self._on_vision_key_changed)

        _keywrap = self._settings_runtime['QWidget']()
        _kh = self._settings_runtime['QHBoxLayout'](_keywrap)
        _kh.setContentsMargins(0, 0, 0, 0)
        _kh.setSpacing(6)
        _kh.addWidget(self.vision_key, 1)
        self._eye_btn = self._settings_runtime['QPushButton']("显示")
        self._eye_btn.setFixedWidth(52)
        self._eye_btn.setMinimumHeight(_rowh)
        self._eye_btn.resize(52, _rowh)  # 未布局时保持原初始尺寸，显示后仍允许字体驱动增高。
        self._eye_btn.setToolTip("显示 / 隐藏 Key")
        self._eye_btn.clicked.connect(self._toggle_vision_key)
        _kh.addWidget(self._eye_btn, 0, self._settings_runtime['Qt'].AlignmentFlag.AlignVCenter)
        form.addRow("视觉 Key", _keywrap)

        # 2) 接口地址（可编辑：留空自动识别，填了就用填的）
        self.vision_base = self._settings_runtime['QLineEdit']()
        self.vision_base.setPlaceholderText(
            "留空自动识别，或用中转站/自定义地址（如 https://xxx.com/v1）")
        self.vision_base.setMinimumHeight(_rowh)
        self.vision_base.editingFinished.connect(self._on_vision_base_edited)
        form.addRow("接口地址", self.vision_base)

        # 3) 视觉模型
        self.vision_model = self._settings_runtime['QComboBox']()
        self.vision_model.setEditable(True)   # 允许手填模型名
        self.vision_model.setInsertPolicy(self._settings_runtime['QComboBox'].InsertPolicy.NoInsert)
        self.vision_model.setMinimumHeight(_rowh)
        self.vision_model.setSizePolicy(self._settings_runtime['QSizePolicy'].Policy.Expanding, self._settings_runtime['QSizePolicy'].Policy.Fixed)
        self.vision_model.setSizeAdjustPolicy(
            self._settings_runtime['QComboBox'].SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.vision_model.setMinimumContentsLength(0)
        self.vision_model.currentIndexChanged.connect(self._on_vision_model_changed)
        # 可编辑：手输模型名时也要立即保存
        self.vision_model.editTextChanged.connect(self._on_vision_model_changed)
        form.addRow("视觉模型", self.vision_model)

        # 4) 描述风格
        self.vision_style = self._settings_runtime['QComboBox']()
        self.vision_style.setMinimumHeight(_rowh)
        for _txt, _val in self._settings_runtime['VISION_STYLE_CHOICES']:
            self.vision_style.addItem(_txt, _val)
        self.vision_style.currentIndexChanged.connect(self._on_vision_style_changed)
        form.addRow("描述风格", self.vision_style)

        lay.addLayout(form)

        # 描述风格说明：改为可点击图标（内容动态生成）
        self._vision_style_hint = self._info_btn("描述风格", "…")

    def _build_vision_rule(self):
        """③ 识别规则：控件仍创建，但**不加入任何布局**，界面上看不见。

        为什么移除：
          原逻辑是 `system = vision_system_override or scene_prompt` ——
          用户一填自定义规则，就会**完全替换**掉按场景自动选的提示词，
          代价是丢掉各场景的专业优化，尤其：
            · music 场景 732 字，专门要求 歌名/歌手/歌词/播放状态/意境
            · chat 场景 151 字，含「严禁转述聊天内容/人名/群名」的隐私保护
          而通用默认规则（693 字）没有这些字段。
          这个功能当前配置值为空（没人用），一用却有实质风险，所以删掉。

        做法：控件仍然创建（避免 40+ 处引用报 AttributeError），
             但**不加入任何布局**，所以界面上看不见。
             look_screen.vision_system 字段保留，老配置不炸。
        """
        self._rule_section = self._settings_runtime['CollapsibleSection'](
            "识别规则", expanded=False, state_key="vision_rule", app=self.app)

        self.vision_rule_edit = self._settings_runtime['QTextEdit']()
        self.vision_rule_edit.setFixedHeight(120)
        self.vision_rule_edit.setPlaceholderText("留空则使用内置默认规则")
        self.vision_rule_edit.textChanged.connect(self._on_vision_rule_edited)

        self._vision_rule_save = self._settings_runtime['QPushButton']("保存规则")
        self._vision_rule_save.clicked.connect(self._save_vision_rule)

        # 注意：这里**故意不** lay.addWidget(self._rule_section)
        self._refresh_rule_state()

    def _build_vision_advanced(self):
        """④ 高级设置（可收缩）：单次上限 / 清晰度 / 请求超时 / 存图开关。"""
        _a_exp = bool((self.app.cfg.get("ui_sections") or {}).get("vision_advanced", False))
        self._advanced_section = self._settings_runtime['CollapsibleSection']("高级设置", expanded=_a_exp, state_key="vision_advanced", app=self.app)
        self._advanced_section.toggled.connect(
            lambda on: self._save_section_state("vision_advanced", on))

        # 四项放进同一个 QFormLayout：标签列同宽 → 滑块起点、数字框左边缘自动对齐
        _af = self._settings_runtime['QFormLayout']()
        _af.setLabelAlignment(self._settings_runtime['Qt'].AlignmentFlag.AlignRight | self._settings_runtime['Qt'].AlignmentFlag.AlignVCenter)
        _af.setFormAlignment(self._settings_runtime['Qt'].AlignmentFlag.AlignLeft | self._settings_runtime['Qt'].AlignmentFlag.AlignTop)
        _af.setFieldGrowthPolicy(self._settings_runtime['QFormLayout'].FieldGrowthPolicy.ExpandingFieldsGrow)
        _af.setHorizontalSpacing(10)
        _af.setVerticalSpacing(8)
        _af.setContentsMargins(22, 0, 0, 0)

        self._build_vision_limits(_af)
        self._build_vision_tier(_af)
        self._build_vision_timeout(_af)
        self._advanced_section.body_add_layout(_af)

        self._build_vision_save_toggles()

        # 高级设置先不加入页面：放到按钮之后（见 _build_vision_actions）。
        # 原因：高级设置展开时会把「保存/测试」等按钮挤到很下面，
        # 用户得滚动才能找到。按钮必须紧跟主表单，始终可见。

    def _build_vision_limits(self, form):
        """⑤ 单次上限（识别结果最多写多少字）。"""
        self._vision_tokens_field, self.vision_tokens_slider, self.vision_tokens_spin = \
            self._tokens_field(
                int(self.app.cfg.get("look_screen", {}).get("max_tokens")
                    or self._settings_runtime['VISION_TOKENS_DEFAULT']),
                self._settings_runtime['VISION_TOKENS_MIN'], self._settings_runtime['VISION_TOKENS_MAX'], 50,
                lambda v: self._on_vision_tokens_changed(int(v)), "")
        form.addRow("单次上限", self._vision_tokens_field)
        self._add_hint(form, "识别结果最多写多少字。太小会截断。")

    def _build_vision_tier(self, form):
        """⑥ 清晰度（三档，替代原来的「最长边 + 图片质量」两个滑块）。

        依据 pixelbudget / webrain：
          token 按像素格计费，max_side 决定 token，quality 只影响上传体积。
          用户调 quality 没有收益感，所以打包成三档。
        """
        _ls = self.app.cfg.get("look_screen") or {}
        _tier = self._settings_runtime['vision_tier_of'](
            _ls.get("max_side"), _ls.get("quality"))
        self._vision_tier_combo = self._settings_runtime['QComboBox']()
        for _i, (_s, _q, _n, _d) in enumerate(
                self._settings_runtime['VISION_QUALITY_TIERS']):
            self._vision_tier_combo.addItem(
                "%s（最长边 %d）" % (_n, _s), _i)
        self._vision_tier_combo.setCurrentIndex(_tier)
        self._vision_tier_combo.setMinimumHeight(26)
        self._vision_tier_combo.currentIndexChanged.connect(
            lambda _i: self._on_vision_tier_changed())
        form.addRow("清晰度", self._vision_tier_combo)

        self._vision_tier_hint = self._add_hint(
            form, self._settings_runtime['vision_tier_desc'](_tier))

    def _build_vision_timeout(self, form):
        """⑧ 请求超时（宽度与数字框一致）。"""
        self.vision_timeout_spin = self._settings_runtime['QSpinBox']()
        self.vision_timeout_spin.setRange(self._settings_runtime['LOOK_SCREEN_TIMEOUT_MIN'], self._settings_runtime['LOOK_SCREEN_TIMEOUT_MAX'])
        self.vision_timeout_spin.setSingleStep(5)
        self.vision_timeout_spin.setSuffix(" 秒")
        self.vision_timeout_spin.setFixedWidth(96)
        self.vision_timeout_spin.setValue(
            int((self.app.cfg.get("look_screen") or {}).get("timeout")
                or self._settings_runtime['LOOK_SCREEN_TIMEOUT_DEFAULT']))
        self.vision_timeout_spin.valueChanged.connect(
            lambda v: self._on_vision_limit_changed("timeout", int(v)))
        form.addRow("请求超时", self.vision_timeout_spin)
        self._add_hint(form, "等多久没反应就放弃。慢模型可以调大。")

    def _build_vision_save_toggles(self):
        """高级设置底部：是否把描述/截图写进聊天记录。"""
        # ── 保存到聊天记录（小标题，让这组复选框有归属）──
        _save_title = self._settings_runtime['QLabel']("保存到聊天记录")
        _save_title.setStyleSheet(
            "color:#2f3542;font-size:11px;font-weight:bold;margin-top:6px;")
        try:
            self._advanced_section.body_add(_save_title)
        except Exception:
            pass

        # 总闸（来自「上下文与感知」页，2026-12 移来这里与子开关同组）：
        # 关闭时整个组失效——看屏回复只在气泡显示一次
        self._check(
            self._advanced_section.body_layout,
            "看屏回复写回聊天历史（总开关）",
            bool((self.app.cfg.get("context_inject") or {}).get(
                "lookback_write", True)),
            lambda on: self._set_lookback_write(bool(on)),
            "总开关：关闭时看屏回复只在气泡显示一次，不写聊天记录，\n"
            "下面两个开关随之失效。")

        # 保存屏幕描述到聊天记录（默认关闭）
        self._vision_save_desc = self._check(
            self._advanced_section.body_layout, "保存屏幕描述到聊天记录",
            bool((self.app.cfg.get("look_screen") or {}).get("save_desc", False)),
            lambda on: self._set_vision_save_desc(bool(on)),
            "关闭时只用于这一次回复，不写入聊天记录。")

        # 把截图原图也存进聊天记录（默认关闭）
        self._vision_save_shot = self._check(
            self._advanced_section.body_layout, "把截图原图也存进聊天记录",
            bool((self.app.cfg.get("look_screen") or {}).get("save_shot", False)),
            lambda on: self._set_vision_save_shot(bool(on)),
            "开启后聊天记录里会显示这次框选的截图（缩略图，点击可看大图）。")

    def _build_vision_actions(self, lay):
        """⑤ 分隔线 + 按钮行 + 状态栏 + 明文 Key 提示 + 高级设置归位。"""
        # 按钮：保存 / 测试 / 取消 / 清空
        # 加一条分隔线，让这排按钮明确「作用于整个视觉页」
        try:
            _btn_sep = self._settings_runtime['QFrame']()
            _btn_sep.setFrameShape(self._settings_runtime['QFrame'].Shape.HLine)
            lay.addWidget(_btn_sep)
        except Exception:
            pass
        # 第一行：常用操作（保存 / 测试 / 只列模型 / 试拍）
        vbtn_row = self._settings_runtime['QHBoxLayout']()
        vbtn_row.addSpacing(22)
        self._vision_save_btn = self._settings_runtime['QPushButton']("保存")
        self._vision_save_btn.clicked.connect(self._save_vision_cfg)
        vbtn_row.addWidget(self._vision_save_btn)
        self._vision_test_btn = self._settings_runtime['QPushButton']("测试")
        self._vision_test_btn.setToolTip(
            "识别服务商并验证选中的视觉模型\n"
            "（会发一张 32×32 测试图给模型，消耗图片 token）")
        self._vision_test_btn.clicked.connect(self._test_vision)
        vbtn_row.addWidget(self._vision_test_btn)
        # 只列模型：只调 /models 和 /models/{id}（都免费），不发图、不消耗 token
        self._vision_list_btn = self._settings_runtime['QPushButton']("只列模型")
        self._vision_list_btn.setToolTip(
            "只读取服务商的模型列表，不验证、不发图\n"
            "（/models 接口免费，不消耗 token）")
        self._vision_list_btn.clicked.connect(self._list_vision_models)
        vbtn_row.addWidget(self._vision_list_btn)
        # 试拍：手动触发（原来测试成功后自动跑，静默消耗较多 token）
        self._vision_real_btn = self._settings_runtime['QPushButton']("试拍")
        self._vision_real_btn.setToolTip(
            "用当前描述风格/上限/超时发一次真实视觉请求\n"
            "报告耗时和 token 消耗（会消耗图片 token）")
        self._vision_real_btn.clicked.connect(self._manual_vision_real_test)
        vbtn_row.addWidget(self._vision_real_btn)
        self._vision_cancel_btn = self._settings_runtime['QPushButton']("取消")
        self._vision_cancel_btn.setToolTip("停止识别（已发出的请求无法中断，结果会被丢弃）")
        self._vision_cancel_btn.clicked.connect(self._cancel_vision_test)
        self._vision_cancel_btn.hide()
        vbtn_row.addWidget(self._vision_cancel_btn)
        self._vision_clear_btn = self._settings_runtime['QPushButton']("清除 Key")
        self._vision_clear_btn.setToolTip("清掉 Key、地址、模型（不影响高级设置）")
        self._vision_clear_btn.clicked.connect(self._clear_vision_cfg)
        vbtn_row.addWidget(self._vision_clear_btn)
        self._vision_reset_btn = self._settings_runtime['QPushButton']("恢复默认")
        self._vision_reset_btn.setToolTip(
            "把高级设置四项和识别规则恢复为默认值（不影响 Key / 地址 / 模型）")
        self._vision_reset_btn.clicked.connect(self._reset_vision_defaults)
        vbtn_row.addWidget(self._vision_reset_btn)
        vbtn_row.addStretch(1)
        lay.addLayout(vbtn_row)

        # 状态栏
        self._vision_hint = self._settings_runtime['QLabel']("")
        self._vision_hint.setWordWrap(True)
        self._vision_hint.setStyleSheet(
            "color:#8a8f9c;font-size:11px;margin-left:22px;")
        lay.addWidget(self._vision_hint)
        self._vision_fill_from_cfg()
        self._refresh_advanced_summary()

        # 明文 Key 提示（灰色小字，不用警告色）
        _keywarn = self._settings_runtime['QLabel']("配置文件（config.json）含明文 Key，请勿分享该文件")
        _keywarn.setWordWrap(True)
        _keywarn.setStyleSheet(
            "color:#8a8f9c;font-size:11px;margin-left:22px;")
        lay.addWidget(_keywarn)

        # 高级设置放最后：展开时只影响它自己下方的区域，
        # 不会把上面的「保存/测试」按钮挤出可视区。
        lay.addWidget(self._advanced_section)

    # ---------- 服务管理（多服务多 Key） ----------

    def _vs_services(self):
        """读服务列表（含旧配置迁移）。"""
        try:
            svcs, aid = self._settings_runtime['VS'].migrate_from_legacy(self.app.cfg)
            return svcs, aid
        except Exception as ex:
            try:
                self._settings_runtime['log']("[视觉服务] 读取失败: %s: %s"
                    % (type(ex).__name__, ex))
            except Exception:
                pass
            return [], ""

    def _vs_save(self, services, active_id=None):
        """写回服务列表。"""
        try:
            self.app.cfg["vision_services"] = self._settings_runtime['VS'].normalize_services(services)
            if active_id is not None:
                self.app.cfg["vision_active_service"] = active_id
            self.app.save_cfg()
            self._vs_refresh()
            return True
        except Exception as ex:
            try:
                self._settings_runtime['log']("[视觉服务] 保存失败: %s: %s"
                    % (type(ex).__name__, ex))
            except Exception:
                pass
            return False

    def _build_service_picker(self, lay):
        """服务下拉 + 管理按钮。选中服务自动填充下方三字段。"""
        RT = self._settings_runtime
        services, active_id = self._vs_services()

        _box = RT['QWidget']()
        _h = RT['QHBoxLayout'](_box)
        _h.setContentsMargins(22, 0, 0, 6)
        _h.setSpacing(8)

        _h.addWidget(RT['QLabel']("视觉服务"))
        self._vs_combo = RT['QComboBox']()
        self._vs_combo.setMinimumHeight(30)
        self._vs_combo.setSizePolicy(RT['QSizePolicy'].Policy.Expanding,
                                     RT['QSizePolicy'].Policy.Fixed)
        self._vs_combo.currentIndexChanged.connect(self._on_vs_changed)
        _h.addWidget(self._vs_combo, 1)

        self._vs_add_btn = RT['QPushButton']("新增")
        self._vs_add_btn.setToolTip("添加一个新服务（可含多个 Key）")
        self._vs_add_btn.clicked.connect(self._vs_add_dialog)
        _h.addWidget(self._vs_add_btn)

        self._vs_edit_btn = RT['QPushButton']("管理 Key")
        self._vs_edit_btn.setToolTip("管理当前服务的多个 Key（主 Key / 备用 / 删除）")
        self._vs_edit_btn.clicked.connect(self._vs_manage_keys_dialog)
        _h.addWidget(self._vs_edit_btn)

        # 删除整个服务（原先只能删 Key，删不掉服务本身）
        self._vs_del_btn = RT['QPushButton']("删除服务")
        self._vs_del_btn.setToolTip("删除当前选中的视觉服务（含它的所有 Key）")
        self._vs_del_btn.clicked.connect(self._vs_delete_service)
        _h.addWidget(self._vs_del_btn)

        lay.addWidget(_box)

        self._vs_hint = RT['QLabel']("")
        self._vs_hint.setWordWrap(True)
        self._vs_hint.setStyleSheet("color:#8a8f9c;font-size:11px;padding-left:22px;")
        lay.addWidget(self._vs_hint)

        self._vs_refresh(services, active_id)

    def _vs_refresh(self, services=None, active_id=None):
        """刷新服务下拉与摘要。"""
        try:
            RT = self._settings_runtime
            if services is None:
                services, active_id = self._vs_services()
            if active_id is None:
                active_id = self.app.cfg.get("vision_active_service") or ""

            self._vs_combo.blockSignals(True)
            self._vs_combo.clear()
            for s in services:
                nk = len(s.get("keys") or [])
                label = "%s（%d Key）" % (s.get("label") or s.get("id"), nk)
                self._vs_combo.addItem(label, s.get("id"))
            if not services:
                self._vs_combo.addItem("（未配置，用下方字段）", "")
            idx = self._vs_combo.findData(active_id)
            self._vs_combo.setCurrentIndex(max(0, idx))
            self._vs_combo.blockSignals(False)

            if services:
                cur = self._settings_runtime['VS'].active_service(services, active_id)
                self._vs_hint.setText(
                    self._settings_runtime['VS'].summarize(services, active_id))
            else:
                self._vs_hint.setText(
                    "还没有服务。点「新增」添加，或直接在下方填 Key / 地址 / 模型。")
        except Exception:
            pass

    def _vs_delete_service(self):
        """删除当前选中的视觉服务（含所有 Key）。

        原先「管理 Key」里只能删单个 Key，整个服务删不掉，
        只能手改 config.json。这里补上删除入口。
        """
        try:
            RT = self._settings_runtime
            sid = self._vs_combo.currentData()
            if not sid:
                RT['QMessageBox'].information(self, "删除服务",
                                              "当前没有选中可删除的服务。")
                return
            services, active_id = self._vs_services()
            svc = RT['VS'].get_service(services, sid)
            if not svc:
                return
            label = svc.get("label") or sid
            nk = len(svc.get("keys") or [])
            ret = RT['QMessageBox'].question(
                self, "删除服务",
                "确定删除视觉服务「%s」吗？\n"
                "（它的 %d 个 Key 会一并删除，不可恢复）" % (label, nk),
                RT['QMessageBox'].StandardButton.Yes
                | RT['QMessageBox'].StandardButton.No,
                RT['QMessageBox'].StandardButton.No)
            if ret != RT['QMessageBox'].StandardButton.Yes:
                return
            left = RT['VS'].remove_service(services, sid)
            new_active = active_id
            if sid == active_id:
                new_active = (left[0].get("id") if left else "")
            self._vs_save(left, new_active)
            RT['log']("[视觉服务] 已删除服务 %s（剩 %d 个）" % (sid, len(left)))
        except Exception as ex:
            try:
                self._settings_runtime['log'](
                    "[视觉服务] 删除失败: %s: %s" % (type(ex).__name__, ex))
            except Exception:
                pass

    def _on_vs_changed(self, _idx=None):
        """切换服务：把该服务的 Key / 地址 / 模型填进下方字段。"""
        try:
            sid = self._vs_combo.currentData()
            if not sid:
                return
            services, _ = self._vs_services()
            svc = self._settings_runtime['VS'].get_service(services, sid)
            if not svc:
                return
            self.app.cfg["vision_active_service"] = sid

            # 填 Key（主 Key）
            key = self._settings_runtime['VS'].primary_key(svc)
            if hasattr(self, "vision_key"):
                self.vision_key.blockSignals(True)
                self.vision_key.setText(key)
                self.vision_key.blockSignals(False)
            # 填地址
            if hasattr(self, "vision_base"):
                self.vision_base.blockSignals(True)
                self.vision_base.setText(svc.get("base") or "")
                self.vision_base.blockSignals(False)
            # 填模型（优先该服务勾选的第一个）
            models = svc.get("models") or []
            if models and hasattr(self, "vision_model"):
                self._vision_caps = getattr(self, "_vision_caps", {}) or {}
                self._fill_vision_models(models, keep=models[0])
            self._vs_refresh(services, sid)
        except Exception as ex:
            try:
                self._settings_runtime['log']("[视觉服务] 切换失败: %s: %s"
                    % (type(ex).__name__, ex))
            except Exception:
                pass

    def _vs_add_dialog(self):
        """新增服务对话框：名称 + 地址 + Key。"""
        try:
            RT = self._settings_runtime
            dlg = RT['QDialog'](self)
            dlg.setWindowTitle("新增视觉服务")
            _f = RT['QFormLayout'](dlg)

            e_label = RT['QLineEdit']()
            e_label.setPlaceholderText("例如：A 中转站")
            _f.addRow("名称", e_label)

            e_base = RT['QLineEdit']()
            e_base.setPlaceholderText("例如：https://api-119.supxh.xin")
            _f.addRow("接口地址", e_base)

            e_key = RT['QLineEdit']()
            e_key.setPlaceholderText("sk-...")
            e_key.setEchoMode(RT['QLineEdit'].EchoMode.Password)
            _f.addRow("Key", e_key)

            _btns = RT['QDialogButtonBox'](
                RT['QDialogButtonBox'].StandardButton.Ok
                | RT['QDialogButtonBox'].StandardButton.Cancel)
            _btns.accepted.connect(dlg.accept)
            _btns.rejected.connect(dlg.reject)
            _f.addRow(_btns)

            if dlg.exec() != RT['QDialog'].DialogCode.Accepted:
                return
            label = (e_label.text() or "").strip()
            base = (e_base.text() or "").strip()
            key = (e_key.text() or "").strip()
            if not base or not key:
                RT['QMessageBox'].warning(self, "新增服务",
                                          "接口地址和 Key 都必须填。")
                return

            services, _ = self._vs_services()
            services, sid = RT['VS'].add_service(services, label, base, key)
            if self._vs_save(services, sid):
                self._vs_refresh(services, sid)
                self._on_vs_changed()
        except Exception as ex:
            try:
                self._settings_runtime['log']("[视觉服务] 新增失败: %s: %s"
                    % (type(ex).__name__, ex))
            except Exception:
                pass

    def _vs_manage_keys_dialog(self):
        """管理当前服务的 Key：设主 Key / 删除。"""
        try:
            RT = self._settings_runtime
            sid = self._vs_combo.currentData()
            if not sid:
                RT['QMessageBox'].information(self, "管理 Key",
                                              "先选择或新增一个服务。")
                return
            services, _ = self._vs_services()
            svc = RT['VS'].get_service(services, sid)
            if not svc:
                return

            dlg = RT['QDialog'](self)
            dlg.setWindowTitle("管理 Key · %s" % (svc.get("label") or sid))
            dlg.resize(460, 300)
            _v = RT['QVBoxLayout'](dlg)

            _list = RT['QListWidget']()
            for k in svc.get("keys") or []:
                star = "★ " if k.get("primary") else "   "
                lab = k.get("label") or "（无标签）"
                _list.addItem("%s%s  %s" % (star, lab,
                    RT['VS'].mask_key(k.get("key"))))
            _v.addWidget(_list)

            _row = RT['QHBoxLayout']()
            b_primary = RT['QPushButton']("设为主 Key")
            b_del = RT['QPushButton']("删除选中")
            _row.addWidget(b_primary)
            _row.addWidget(b_del)
            _row.addStretch(1)
            _v.addLayout(_row)

            e_add = RT['QLineEdit']()
            e_add.setPlaceholderText("再加一个 Key（sk-...）")
            e_add.setEchoMode(RT['QLineEdit'].EchoMode.Password)
            _v.addWidget(e_add)
            b_add = RT['QPushButton']("添加这个 Key")
            _v.addWidget(b_add)

            _state = {"changed": False}

            def _do_primary():
                i = _list.currentRow()
                keys = svc.get("keys") or []
                if 0 <= i < len(keys):
                    RT['VS'].set_primary_key(svc, keys[i].get("key"))
                    _state["changed"] = True
                    dlg.accept()

            def _do_del():
                i = _list.currentRow()
                keys = svc.get("keys") or []
                if 0 <= i < len(keys):
                    if len(keys) <= 1:
                        RT['QMessageBox'].warning(self, "删除 Key",
                                                  "至少要保留一个 Key。")
                        return
                    keys.pop(i)
                    svc["keys"] = keys
                    _state["changed"] = True
                    dlg.accept()

            def _do_add():
                k = (e_add.text() or "").strip()
                if not k:
                    return
                keys = svc.get("keys") or []
                keys.append({"key": k, "label": "", "primary": False})
                svc["keys"] = keys
                _state["changed"] = True
                dlg.accept()

            b_primary.clicked.connect(_do_primary)
            b_del.clicked.connect(_do_del)
            b_add.clicked.connect(_do_add)

            dlg.exec()
            if _state["changed"]:
                # 用规范化重建（保证恰好一个 primary）
                services = RT['VS'].normalize_services(services)
                self._vs_save(services, sid)
                self._vs_refresh(services, sid)
        except Exception as ex:
            try:
                self._settings_runtime['log']("[视觉服务] 管理 Key 失败: %s: %s"
                    % (type(ex).__name__, ex))
            except Exception:
                pass


    def _rule_from_widget(self):
        """从文本框读规则（空则回落默认）。"""
        try:
            t = (self.vision_rule_edit.toPlainText() or "").strip()
        except Exception:
            t = ""
        return t or self._settings_runtime['VISION_SYSTEM_DEFAULT']

    def _on_vision_rule_edited(self):
        """实时刷新规则区块的状态小字。"""
        self._refresh_rule_state()

    def _refresh_rule_state(self):
        """规则状态：默认（跟随代码） / 已自定义。"""
        from petcore.consts import is_default_vision_system
        try:
            cur = (self.vision_rule_edit.toPlainText() or "").strip()
        except Exception as ex:
            self._settings_runtime['log']("[设置] 读规则文本框失败: %s: %s"
                % (type(ex).__name__, ex), self._settings_runtime['logging'].WARNING)
            return
        saved = (self.app.cfg.get("look_screen") or {}).get("vision_system") or ""
        # 配置里有副本且不是默认 → 已自定义
        if saved.strip() and not is_default_vision_system(saved):
            if cur == saved.strip():
                self._rule_section.set_state("已自定义", "#1a7f37")
            else:
                self._rule_section.set_state("未保存", "#d08a00")
        else:
            # 配置里没副本 → 默认
            if not cur or is_default_vision_system(cur):
                self._rule_section.set_state("默认", "#8a8f9c")
            else:
                self._rule_section.set_state("未保存", "#d08a00")

    def _refresh_advanced_summary(self):
        """高级设置收起时显示的摘要：上限 · 清晰度 · 超时。"""
        try:
            mt = int(round(self.vision_tokens_spin.value()))
            tout = int(self.vision_timeout_spin.value())
            _tier = self._vision_tier_combo.currentData()
            _name = self._settings_runtime['vision_tier_label'](_tier)
            self._advanced_section.set_summary(
                "上限 %d · 清晰度%s · 超时 %d 秒" % (mt, _name, tout))
        except Exception as ex:
            self._settings_runtime['log']("[%s] %s 失败: %s: %s"
                % (__name__, "_refresh_advanced_summary", type(ex).__name__, ex),
                self._settings_runtime['logging'].WARNING)

    def _refresh_vision_summary(self):
        """看屏幕 / 视觉组：标题右侧显示「模型名 已配置」或「未配置」。"""
        try:
            ls = self.app.cfg.get("look_screen") or {}
            model = (ls.get("vision_model") or "").strip()
            base = (ls.get("vision_base") or "").strip()
            key = (ls.get("vision_key") or "").strip()
            if model and base and key:
                self._vision_section.set_summary("%s 已配置" % model)
            elif model:
                self._vision_section.set_summary("%s 未配置" % model)
            else:
                self._vision_section.set_summary("未配置")
        except Exception as ex:
            self._settings_runtime['log']("[%s] %s 失败: %s: %s"
                % (__name__, "_refresh_vision_summary", type(ex).__name__, ex),
                self._settings_runtime['logging'].WARNING)

    def _save_vision_rule(self):
        """保存规则：等于任一默认值就存空串（不存副本），否则存自定义文本。"""
        from petcore.consts import is_default_vision_system
        text = (self.vision_rule_edit.toPlainText() or "").strip()
        if not text or is_default_vision_system(text):
            saved = ""          # 不存副本，跟随默认
        else:
            saved = text[:8000]
        ls = self._vision_cfg_dict()
        ls["vision_system"] = saved
        if not self._save_vision_changes(ls):
            return False
        self._on_vision_rule_edited()
        self._set_vision_status(
            "✓ 已保存（跟随默认）" if not saved else "✓ 已保存自定义规则", "ok")
        return True

    def _on_vision_base_edited(self):
        """手动改视觉接口地址：立即写配置。"""
        try:
            base = (self.vision_base.text() or "").strip()
            ls = self._vision_cfg_dict()
            ls["vision_base"] = base[:300]
            if not self._save_vision_changes(ls):
                return False
            self._settings_runtime['log']("[视觉] 接口地址改为：%s" % (base or "(留空自动识别)"))
            return True
        except Exception as ex:
            self._settings_runtime['log']("[视觉] 保存地址失败: %s: %s"
                % (type(ex).__name__, ex), self._settings_runtime['logging'].WARNING)

    def _vision_cfg_dict(self):
        """取 look_screen 配置（缺失时补空）。"""
        ls = self.app.cfg.get("look_screen")
        if not isinstance(ls, dict):
            ls = {}
        else:
            ls = self._settings_runtime['copy'].deepcopy(ls)  # 待写副本：补字段/改值不能污染原对象。
        for k in ("vision_key", "vision_base", "vision_model"):
            if not isinstance(ls.get(k), str):
                ls[k] = ""
        return ls

    def _save_vision_changes(self, ls):
        if not self._save_settings({"look_screen": ls}):
            self._sync_vision_value_controls()
            self._set_vision_status("保存失败，原视觉设置仍生效；文本输入已保留，请重试。", "err")
            return False
        # 多服务支持：把当前字段同步进选中的服务，否则切换服务后界面会回旧值
        self._vision_sync_to_service(ls)
        return True

    def _vision_sync_to_service(self, ls):
        """把 look_screen 的 Key/地址/模型同步到当前选中的视觉服务。"""
        try:
            combo = getattr(self, "_vs_combo", None)
            sid = combo.currentData() if combo is not None else None
            if not sid:
                return
            services, _ = self._vs_services()
            svc = self._settings_runtime['VS'].get_service(services, sid)
            if not svc:
                return
            key = (ls.get("vision_key") or "").strip()
            base = (ls.get("vision_base") or "").strip()
            model = (ls.get("vision_model") or "").strip()
            if not svc.get("keys"):
                svc["keys"] = [{"key": "", "label": "默认", "primary": True}]
            if key:
                svc["keys"][0]["key"] = key
                svc["keys"][0]["primary"] = True
            if base:
                svc["base"] = base.rstrip("/")
            if model:
                ms = list(svc.get("models") or [])
                if model not in ms:
                    ms.insert(0, model)
                svc["models"] = ms[:20]
            self.app.cfg["vision_services"] = \
                self._settings_runtime['VS'].normalize_services(services)
            self.app.cfg["vision_active_service"] = sid
            if model:
                self.app.cfg["vision_active_model"] = model
            self.app.save_cfg()
            if hasattr(self, "_vs_refresh"):
                self._vs_refresh()
        except Exception as ex:
            try:
                self._settings_runtime['log']("[视觉] 同步服务失败: %s: %s"
                    % (type(ex).__name__, ex))
            except Exception:
                pass

    def _sync_vision_value_controls(self):
        """只回填已确认的值控件，不覆盖Key/地址/模型/规则草稿。"""
        filling = getattr(self, "_vision_filling", False)
        self._vision_filling = True
        try:
            ls = self._vision_cfg_dict()
            index = self.vision_style.findData(self._vision_style_value())
            controls = [(self.vision_style, index, "setCurrentIndex")]
            side, quality, timeout = self.app._vision_limits()
            # 清晰度三档：按当前 max_side/quality 反查档位
            _tier = self._settings_runtime['vision_tier_of'](side, quality)
            for slider, box, value in ((self.vision_tokens_slider, self.vision_tokens_spin, self._vision_tokens_value()),):
                controls.extend(((slider, value, "setValue"), (box, value, "setValue")))
            controls.append((self._vision_tier_combo, _tier, "setCurrentIndex"))
            controls.extend(((self.vision_timeout_spin, timeout, "setValue"),
                             (self._vision_save_desc, bool(ls.get("save_desc", False)), "setChecked"),
                             (self._vision_save_shot, bool(ls.get("save_shot", False)), "setChecked")))
            for widget, value, setter in controls:
                blocked = widget.blockSignals(True)
                getattr(widget, setter)(value)
                widget.blockSignals(blocked)
            self._refresh_vision_style_hint()
            self._refresh_advanced_summary()
        finally:
            self._vision_filling = filling

    def _style_from_widget(self):
        """从下拉框读当前风格 key（保存时用这个，不能用配置里的旧值）。"""
        try:
            v = self.vision_style.currentData()
            if v in self._settings_runtime['VISION_STYLE_SUFFIXES']:
                return v
        except Exception as ex:
            self._settings_runtime['log']("[%s] %s 失败: %s: %s"
                % (__name__, "_style_from_widget", type(ex).__name__, ex),
                self._settings_runtime['logging'].WARNING)
        return self._vision_style_value()

    def _set_lookback_write(self, on):
        """总闸：看屏回复写回聊天历史（context_inject.lookback_write）。"""
        try:
            cur = self.app.cfg.get("context_inject")
            if not isinstance(cur, dict):
                cur = {}
            cur["lookback_write"] = bool(on)
            return self._save_settings({"context_inject": cur})
        except Exception:
            return False

    def _set_vision_save_desc(self, on):
        """保存「是否把屏幕描述写进聊天记录」。"""
        ls = self._vision_cfg_dict()
        ls["save_desc"] = bool(on)
        return self._save_vision_changes(ls)

    def _set_vision_save_shot(self, on):
        """保存截图原图开关：写入 look_screen.save_shot。"""
        ls = self._vision_cfg_dict()
        ls["save_shot"] = bool(on)
        if not self._save_vision_changes(ls):
            return False
        self._set_vision_status(
            "✓ 已%s把截图原图存进聊天记录" % ("开启" if on else "关闭"), "ok")
        return True

    def _on_vision_limit_changed(self, key, value):
        """三项限制（最长边/质量/超时）改动后立即保存。"""
        if getattr(self, "_vision_filling", False):
            return
        ls = self._vision_cfg_dict()
        ls[key] = int(value)
        if not self._save_vision_changes(ls):
            return False
        self._refresh_advanced_summary()
        return True

    def _on_vision_tier_changed(self):
        """清晰度档位改变：写 max_side + quality，并刷新说明。"""
        try:
            if getattr(self, "_vision_filling", False):
                return
            _tier = self._vision_tier_combo.currentData()
            _side, _qual = self._settings_runtime['vision_tier_values'](_tier)
            ls = self._vision_cfg_dict()
            ls["max_side"] = int(_side)
            ls["quality"] = int(_qual)
            if not self._save_vision_changes(ls):
                return
            # 刷新说明文字
            try:
                self._vision_tier_hint.setText(
                    self._settings_runtime['vision_tier_desc'](_tier))
            except Exception:
                pass
            self._refresh_advanced_summary()
        except Exception as ex:
            self._settings_runtime['log']("[%s] %s 失败: %s: %s"
                % (__name__, "_on_vision_tier_changed",
                   type(ex).__name__, ex),
                self._settings_runtime['logging'].WARNING)

    def _limits_from_widget(self):
        """从控件读三项限制（保存时用）。

        max_side / quality 现在由「清晰度」三档决定，不再有独立控件。
        """
        try:
            _tier = self._vision_tier_combo.currentData()
            _side, _qual = self._settings_runtime['vision_tier_values'](_tier)
            return (_side, _qual, int(self.vision_timeout_spin.value()))
        except Exception:
            ls = self._vision_cfg_dict()
            return (int(ls.get("max_side") or self._settings_runtime['LOOK_SCREEN_SIDE_DEFAULT']),
                    int(ls.get("quality") or self._settings_runtime['LOOK_SCREEN_QUALITY_DEFAULT']),
                    int(ls.get("timeout") or self._settings_runtime['LOOK_SCREEN_TIMEOUT_DEFAULT']))

    def _tokens_from_widget(self):
        """从滑块/数字框读当前上限（保存时用这个）。"""
        try:
            _s, box = self.vision_tokens_slider, self.vision_tokens_spin
            v = int(round(box.value()))
            return max(self._settings_runtime['VISION_TOKENS_MIN'], min(self._settings_runtime['VISION_TOKENS_MAX'], v))
        except Exception:
            return self._vision_tokens_value()

    def _vision_style_value(self):
        """当前配置里的描述风格 key。"""
        ls = self._vision_cfg_dict()
        s = ls.get("style") or self._settings_runtime['VISION_STYLE_DEFAULT']
        return s if s in self._settings_runtime['VISION_STYLE_SUFFIXES'] else self._settings_runtime['VISION_STYLE_DEFAULT']

    def _vision_tokens_value(self):
        """当前配置里的视觉单次上限。"""
        ls = self._vision_cfg_dict()
        try:
            v = int(ls.get("max_tokens") or self._settings_runtime['VISION_TOKENS_DEFAULT'])
        except Exception:
            v = self._settings_runtime['VISION_TOKENS_DEFAULT']
        return max(self._settings_runtime['VISION_TOKENS_MIN'], min(self._settings_runtime['VISION_TOKENS_MAX'], v))

    def _refresh_vision_model_hint(self):
        """模型控件的悬停提示：未配置 / 已选。"""
        try:
            cur = (self.vision_model.currentText() or "").strip()
            if cur:
                tip = "当前模型：%s（可下拉选择或直接手填）" % cur
            else:
                tip = "尚未选择模型，点「测试」自动识别"
            self.vision_model.setToolTip(tip)
        except Exception as ex:
            self._settings_runtime['log']("[设置] 刷新视觉模型提示失败: %s: %s"
                % (type(ex).__name__, ex), self._settings_runtime['logging'].WARNING)

    def _refresh_vision_style_hint(self):
        """刷新「描述风格」说明按钮的 tooltip。"""
        try:
            suffix = self._settings_runtime['vision_style_suffix'](self._style_from_widget())
            self._vision_style_hint.setToolTip(
                "当前风格下，视觉请求 system 末尾会追加：「%s」" % suffix)
        except Exception as ex:
            self._settings_runtime['log']("[%s] %s 失败: %s: %s"
                % (__name__, "_refresh_vision_style_hint", type(ex).__name__, ex),
                self._settings_runtime['logging'].WARNING)

    def _vision_fill_from_cfg(self):
        """从配置把 Key / 地址 / 模型填进控件（不触发识别、不触发保存）。"""
        ls = self._vision_cfg_dict()
        for w in (self.vision_key, self.vision_base):
            w.blockSignals(True)
        self.vision_key.setText(ls["vision_key"])
        self.vision_base.setText(ls["vision_base"])
        for w in (self.vision_key, self.vision_base):
            w.blockSignals(False)
        # 模型为空就留空（不预填默认值）
        _cur_model = (ls["vision_model"] or "").strip()
        models = [_cur_model] if _cur_model else []
        self._fill_vision_models(models, keep=_cur_model or None)
        # 描述风格与单次上限：独立于聊天页，各自填
        _st = self._vision_style_value()
        self.vision_style.blockSignals(True)
        for _k in range(self.vision_style.count()):
            if self.vision_style.itemData(_k) == _st:
                self.vision_style.setCurrentIndex(_k)
                break
        self.vision_style.blockSignals(False)
        _vs, _vb = (self.vision_tokens_slider, self.vision_tokens_spin)
        _vs.blockSignals(True)
        _vb.blockSignals(True)
        _vs.setValue(int(self._vision_tokens_value()))
        _vb.setValue(float(self._vision_tokens_value()))
        _vs.blockSignals(False)
        _vb.blockSignals(False)
        # 清晰度三档 + 超时
        _ls2 = self._vision_cfg_dict()
        _side = int(_ls2.get("max_side") or self._settings_runtime['LOOK_SCREEN_SIDE_DEFAULT'])
        _qual = int(_ls2.get("quality") or self._settings_runtime['LOOK_SCREEN_QUALITY_DEFAULT'])
        _tout = int(_ls2.get("timeout") or self._settings_runtime['LOOK_SCREEN_TIMEOUT_DEFAULT'])
        _tier = self._settings_runtime['vision_tier_of'](_side, _qual)
        self._vision_tier_combo.blockSignals(True)
        self._vision_tier_combo.setCurrentIndex(_tier)
        self._vision_tier_combo.blockSignals(False)
        self.vision_timeout_spin.blockSignals(True)
        self.vision_timeout_spin.setValue(_tout)
        self.vision_timeout_spin.blockSignals(False)
        self._refresh_vision_style_hint()
        # 识别规则（与请求共用配置里的 vision_system）
        _rule = (ls.get("vision_system") or "").strip() or self._settings_runtime['VISION_SYSTEM_DEFAULT']
        self.vision_rule_edit.blockSignals(True)
        self.vision_rule_edit.setPlainText(_rule)
        self.vision_rule_edit.blockSignals(False)
        self._on_vision_rule_edited()
        self._restore_vision_status()

        self._refresh_vision_model_hint()
        self._refresh_vision_summary()

    def _toggle_vision_key(self):
        """显示 / 隐藏 Key。"""
        if self.vision_key.echoMode() == self._settings_runtime['QLineEdit'].EchoMode.Password:
            self.vision_key.setEchoMode(self._settings_runtime['QLineEdit'].EchoMode.Normal)
            self._eye_btn.setText("隐藏")
        else:
            self.vision_key.setEchoMode(self._settings_runtime['QLineEdit'].EchoMode.Password)
            self._eye_btn.setText("显示")

    def _on_vision_key_changed(self, _txt=None):
        """Key 变化：只清空地址与模型，不自动识别。"""
        if getattr(self, "_vision_filling", False):
            return
        self.vision_base.clear()
        self._fill_vision_models([])
        self._set_vision_status("Key 已改，点「测试」重新识别", "info")

    def _fill_vision_models(self, models, keep=None):
        """把模型填进下拉框；keep 在列表里就选中它。不触发保存。

        能力标签（[识图][思考:low/high/max][1M]）挂在 tooltip 上，
        **不改 currentText()**——下游大量代码靠它取纯模型名。
        """
        caps = getattr(self, "_vision_caps", None) or {}
        self.vision_model.blockSignals(True)
        self.vision_model.clear()
        for m in models or []:
            if m:
                self.vision_model.addItem(m)
                label = caps.get(m)
                if label:
                    # 显示名仍是纯模型名，能力标签放悬浮提示
                    self.vision_model.setItemData(
                        self.vision_model.count() - 1,
                        "%s\n%s" % (m, label),
                        self._settings_runtime['Qt'].ItemDataRole.ToolTipRole)
        if keep and keep in (models or []):
            self.vision_model.setCurrentText(keep)
        elif models:
            self.vision_model.setCurrentIndex(0)
        self.vision_model.blockSignals(False)

    def _on_vision_style_changed(self, _idx=None):
        """切换描述风格：立即保存并刷新灰字。"""
        if getattr(self, "_vision_filling", False):
            return
        ls = self._vision_cfg_dict()
        ls["style"] = self._style_from_widget()
        if not self._save_vision_changes(ls):
            return False
        self._refresh_vision_style_hint()
        return True

    def _on_vision_tokens_changed(self, value):
        """改单次上限：立即保存。"""
        if getattr(self, "_vision_filling", False):
            return
        ls = self._vision_cfg_dict()
        ls["max_tokens"] = self._tokens_from_widget()
        if not self._save_vision_changes(ls):
            return False
        self._refresh_advanced_summary()
        return True

    def _on_vision_model_changed(self, *_a):
        """切换/手填模型后立即保存，并刷新默认/自定义提示。"""
        if getattr(self, "_vision_filling", False):
            return
        if getattr(self, "_vision_testing", False):
            return
        model = (self.vision_model.currentText() or "").strip()
        key = (self.vision_key.text() or "").strip()
        base = (self.vision_base.text() or "").strip()
        # 有模型名就存（不强制要求 base/key 已就绪，方便先选模型）
        if model:
            ls = self._vision_cfg_dict()
            ls["vision_model"] = model[:200]
            if key:
                ls["vision_key"] = key[:300]
            if base:
                ls["vision_base"] = base[:300]
            if not self._save_vision_changes(ls):
                return False
            self._set_vision_status("✓ 模型已保存：%s" % model, "ok")
        self._refresh_vision_model_hint()
        return True

    def _restore_vision_status(self):
        """按已保存配置显示状态（不动网络）。"""
        ls = self._vision_cfg_dict()
        key, base, model = ls["vision_key"], ls["vision_base"], ls["vision_model"]
        if not key:
            self._set_vision_status("填入视觉 Key 后点「测试」自动识别", "info")
        elif not (base and model):
            self._set_vision_status("已填 Key，点「测试」识别服务商与模型", "info")
        else:
            self._set_vision_status("已配置：%s @ %s" % (model, base), "ok")

    def _set_vision_status(self, text, kind="info"):
        """状态栏文字 + 颜色。kind: info(灰) / ok(绿) / err(红)"""
        colors = {
            "info": "color:#8a8f9c;font-size:11px;margin-left:22px;",
            "ok": "color:#1a7f37;font-size:11px;margin-left:22px;",
            "err": "color:#c0392b;font-size:11px;margin-left:22px;",
        }
        self._vision_hint.setText(text)
        self._vision_hint.setStyleSheet(colors.get(kind, colors["info"]))

    def _save_vision_cfg(self):
        """保存 Key + 地址 + 模型；地址或模型为空时提示先点测试。"""
        if getattr(self, "_vision_testing", False):
            self._set_vision_status("识别中…，请等结束或点「取消」", "info")
            return False
        key = (self.vision_key.text() or "").strip()
        base = (self.vision_base.text() or "").strip()
        model = (self.vision_model.currentText() or "").strip()
        if not key:
            self._set_vision_status("✗ 请先填写视觉 Key", "err")
            return False
        if not base or not model:
            self._set_vision_status("✗ 请先点「测试」完成识别", "err")
            return False
        ls = self._vision_cfg_dict()
        ls["vision_key"] = key[:300]
        ls["vision_base"] = base[:300]
        ls["vision_model"] = model[:200]
        ls["style"] = self._style_from_widget()
        ls["max_tokens"] = self._tokens_from_widget()
        _side, _qual, _tout = self._limits_from_widget()
        ls["max_side"] = _side
        ls["quality"] = _qual
        ls["timeout"] = _tout
        if not self._save_vision_changes(ls):
            return False
        self._set_vision_status("✓ 已保存：%s @ %s" % (model, base), "ok")
        self.app.say_main("视觉配置已保存")
        self._refresh_vision_summary()
        return True

    def _reset_vision_test_ui(self):
        """复位识别中的界面状态（完成/失败/取消/隐藏/关闭都走这里）。"""
        self._vision_testing = False
        # 定时器只在 _test_vision 里创建；窗口在测试前就被隐藏/关闭时
        # 这个属性还不存在，用 getattr 取而不是直接访问。
        _timer = getattr(self, "_vision_deadline_timer", None)
        if _timer is not None:
            try:
                _timer.stop()
            except Exception as ex:
                self._settings_runtime['log']("[%s] %s 失败: %s: %s"
                    % (__name__, "_reset_vision_test_ui", type(ex).__name__, ex),
                    self._settings_runtime['logging'].WARNING)
        self._vision_token = getattr(self, "_vision_token", 0) + 1
        try:
            self._vision_test_btn.setEnabled(True)
            _lb = getattr(self, "_vision_list_btn", None)
            if _lb is not None:
                _lb.setEnabled(True)
            self._vision_cancel_btn.hide()
        except Exception as ex:
            self._settings_runtime['log']("[%s] %s 失败: %s: %s"
                % (__name__, "_reset_vision_test_ui", type(ex).__name__, ex),
                self._settings_runtime['logging'].WARNING)

    def _cancel_vision_test(self):
        """取消识别：立刻复位，旧线程结果会被丢弃。"""
        self._reset_vision_test_ui()
        self._set_vision_status("已取消识别", "info")

    def _clear_vision_cfg(self):
        """清空 Key、地址、模型；**不重置**规则/风格/上限/三项限制。"""
        _side, _qual, _tout = self._limits_from_widget()
        ls = self._vision_cfg_dict()
        ls.update({
            "vision_key": "", "vision_base": "", "vision_model": "",
            # 这些不重置（识别规则也不清）
            "vision_system": self._rule_from_widget(),
            "style": self._style_from_widget(),
            "max_tokens": self._tokens_from_widget(),
            "max_side": _side,
            "quality": _qual,
            "timeout": _tout,
        })
        if not self._save_vision_changes(ls):
            return False
        if getattr(self, "_vision_testing", False):
            self._reset_vision_test_ui()
        self._vision_filling = True
        self.vision_key.clear()
        self.vision_base.clear()
        self._fill_vision_models([])
        self._vision_filling = False
        self._set_vision_status("已清空 Key/地址/模型（规则与其余设置保留）", "info")
        self._refresh_vision_summary()
        return True

    def _reset_vision_defaults(self):
        """恢复默认：高级设置四项 + 识别规则，一起恢复（不动 Key / 地址 / 模型）。

        原来「识别规则」子折叠里有个独立的「恢复默认」，视觉组底部还有一个，
        两个同名按钮容易点错，现合并成一个。
        """
        ans = self._settings_runtime['QMessageBox'].question(
            self, "恢复默认",
            "确定把「高级设置」四项和「识别规则」都恢复成内置默认吗？\n"
            "（不影响视觉 Key / 接口地址 / 模型）",
            self._settings_runtime['QMessageBox'].StandardButton.Yes | self._settings_runtime['QMessageBox'].StandardButton.No,
            self._settings_runtime['QMessageBox'].StandardButton.No)
        if ans != self._settings_runtime['QMessageBox'].StandardButton.Yes:
            return
        ls = self._vision_cfg_dict()
        ls.update(max_tokens=self._settings_runtime['VISION_TOKENS_DEFAULT'], max_side=self._settings_runtime['LOOK_SCREEN_SIDE_DEFAULT'],
                  quality=self._settings_runtime['LOOK_SCREEN_QUALITY_DEFAULT'], timeout=self._settings_runtime['LOOK_SCREEN_TIMEOUT_DEFAULT'],
                  vision_system="")
        if not self._save_vision_changes(ls):
            return False
        self._sync_vision_value_controls()
        blocked = self.vision_rule_edit.blockSignals(True)
        self.vision_rule_edit.setPlainText(self._settings_runtime['VISION_SYSTEM_DEFAULT'])
        self.vision_rule_edit.blockSignals(blocked)
        self._on_vision_rule_edited()
        self._set_vision_status(
            "✓ 高级设置与识别规则均已恢复默认（Key / 地址 / 模型保留）", "ok")
        return True

    def _list_vision_models(self):
        """只列模型，不验证：仅调 /models 和 /models/{id}（都免费，0 token）。

        与 _test_vision 的区别：不发图、不发 chat/completions。
        适合「先看看服务商有哪些模型」的场景。

        分四段：前置检查 → 置态 → 线程主体（取列表 / 排序 / 汇报）。
        """
        if getattr(self, "_vision_testing", False):
            return
        key = (self.vision_key.text() or "").strip()
        if not key:
            self._set_vision_status("✗ 请先填写视觉 Key", "err")
            return
        base = (self.vision_base.text() or "").strip()
        if not base:
            self._set_vision_status(
                "✗ 请先填写接口地址再测试（不自动探测服务商）", "err")
            return

        token = self._vision_list_begin()
        import threading
        threading.Thread(
            target=lambda: self._vision_list_work(base, key, token),
            daemon=True).start()

    def _vision_list_begin(self):
        """置测试态并返回本次 token。"""
        self._vision_testing = True
        self._vision_token = getattr(self, "_vision_token", 0) + 1
        token = self._vision_token
        self._vision_list_btn.setEnabled(False)
        self._vision_test_btn.setEnabled(False)
        self._set_vision_status("读取模型列表…（不发图，0 token）", "info")
        return token

    def _vision_list_work(self, base, key, token):
        """线程主体：取列表 → 排序 → 汇报。"""
        from petcore import vision as V

        def stale():
            return getattr(self, "_vision_token", 0) != token

        try:
            ok, models, err2 = V.list_models(base, key)
            if stale():
                return
            if not ok:
                _why = str(err2 or "").strip()[:90]
                self._vbus.test_done.emit(
                    stale, False,
                    _why or "取不到模型列表（检查接口地址和 Key）",
                    base, [], None)
                return

            caps_models = self._vision_list_caps(base, key, V)
            ranked = self._vision_list_rank(caps_models, models, V)
            if stale():
                return
            if not ranked:
                self._vbus.test_done.emit(
                    stale, False, "服务商没返回可用的视觉模型",
                    base, [], None)
                return
            # 标记为「未验证」：ok=False 但带 found，让下游仍填下拉框
            self._vbus.test_done.emit(
                stale, True, "", base, ranked, len(ranked))
        except Exception as ex:
            self._vbus.test_done.emit(
                stale, False, str(ex)[:80], "", [], None)

    def _vision_list_caps(self, base, key, V):
        """读模型元数据（免费）。失败返回空列表。"""
        caps_models = []
        try:
            cok, details, _ = V.list_model_details(base, key)
            if cok:
                caps_models = details
        except Exception:
            pass
        return caps_models

    def _vision_list_rank(self, caps_models, models, V):
        """排序：能看图的排前面并带能力标签；元数据不可用则退回纯列表。"""
        if not caps_models:
            # 元数据不可用：退回纯列表
            ranked = V.filter_and_rank(models or [])
            self._vision_caps = {}
            self._settings_runtime['log'](
                "[只列模型] 元数据不可用，列出 %d 个（未验证）：%s"
                % (len(ranked), ", ".join(ranked[:8])))
            return ranked

        # 能看图的排前面，并带上能力标签
        vis, other = [], []
        caps_map = {}
        for _m in caps_models:
            _caps = V.model_caps(_m)
            _mid = _m.get("id") or ""
            if not _mid:
                continue
            caps_map[_mid] = V.caps_label(_m)
            if _caps["vision"]:
                vis.append(_mid)
            else:
                other.append(_mid)
        self._vision_caps = caps_map
        # 只列模型：能看图的优先，最多展示 VISION_CAPS_SHOW_MAX
        _show_max = self._settings_runtime.get('VISION_CAPS_SHOW_MAX', 8)
        ranked = (vis + other)[:_show_max]
        self._settings_runtime['log'](
            "[只列模型] 共 %d 个（能看图 %d 个），展示 %d 个：%s"
            % (len(caps_models), len(vis), len(ranked), ", ".join(ranked)))
        return ranked

    def _test_vision(self):
        """识别：服务商 → 模型列表 → 真实图片验证（全程后台线程）。

        流程分六段：前置检查 → 置态 → 取地址/列表 → 元数据直判 →
        锁定选中模型 → 实发图验证。
        """
        if getattr(self, "_vision_testing", False):
            return
        key = (self.vision_key.text() or "").strip()
        if not key:
            self._set_vision_status("✗ 请先填写视觉 Key", "err")
            return

        ctx = self._vision_test_begin(key)
        import threading
        threading.Thread(target=lambda: self._vision_test_work(ctx),
                         daemon=True).start()

    def _vision_test_begin(self, key):
        """置测试态、起超时定时器、清空上次结果。返回上下文 dict。"""
        # 记住用户当前选择，识别后若仍在可用列表里就保持
        keep = (self.vision_model.currentText() or "").strip()
        self._vision_testing = True
        self._vision_token = getattr(self, "_vision_token", 0) + 1
        token = self._vision_token

        # 硬性总超时：到点直接复位 UI 并提示，不等线程 join
        self._vision_deadline_timer = self._settings_runtime['QTimer'](self)
        self._vision_deadline_timer.setSingleShot(True)
        self._vision_deadline_timer.timeout.connect(
            lambda t=token: self._on_vision_timeout(t))
        self._vision_deadline_timer.start(30000)
        self._vision_test_btn.setEnabled(False)
        self._vision_cancel_btn.show()
        # 注意：不清空接口地址 —— 测试要求「已填地址」才能开始（L1283 起），
        # 清掉会让用户刚填的地址消失（自动探测时代的残留逻辑，已废弃）。
        self._fill_vision_models([])
        self._set_vision_status("识别中…（正在取模型列表）", "info")
        self._vision_models_found = []
        return {"token": token, "key": key, "keep": keep}

    def _vision_test_work(self, ctx):
        """线程主体：串起各阶段，任一阶段返回 None 就结束。"""
        token = ctx["token"]
        key = ctx["key"]
        keep = ctx["keep"]

        def stale():
            """本批是否已作废（取消 / 关闭 / 重新测试）"""
            return getattr(self, "_vision_token", 0) != token

        def on_found(model):
            if stale():
                return
            self._vbus.model_found.emit(model, stale)

        self._settings_runtime['log']("===== 视觉识别开始（token=%s）=====" % token)
        base = self._vision_test_resolve_base(stale)
        if base is None:
            return
        ok, models, err2, caps_models, provider = self._vision_test_fetch(
            base, key, stale)
        if ok is None:
            return
        if self._vision_test_from_caps(caps_models, base, stale):
            return
        self._vision_test_verify(base, key, models, err2, keep, provider,
                                 stale, on_found)

    def _vision_test_resolve_base(self, stale):
        """确认已填接口地址并报服务商。返回 base；None 表示已结束。"""
        from petcore import vision as V
        # 必须已填接口地址：不自动探测服务商（探测会连发多次请求，
        # 且容易撞到不认识的中转站）。让用户明确填好再测。
        _cur = (self.vision_base.text() or "").strip()
        if not _cur:
            self._vbus.test_done.emit(
                stale, False,
                "请先填写接口地址再测试（不自动探测服务商）",
                "", [], None)
            return None
        base = _cur
        provider = V._provider_name(_cur)
        self._settings_runtime['log']("使用已填地址：%s（服务商：%s）"
            % (_cur, provider or "未知"))
        if stale():
            self._settings_runtime['log']("识别已作废，丢弃结果（服务商阶段）")
            return None
        self._vbus.base_found.emit(base, provider, stale)
        return base

    def _vision_test_fetch(self, base, key, stale):
        """取模型列表 + 元数据能力标签。

        返回 (ok, models, err2, caps_models, provider)；ok 为 None 表示已作废结束。
        """
        from petcore import vision as V
        provider = V._provider_name(base)
        ok, models, err2 = V.list_models(base, key)
        if stale():
            self._settings_runtime['log']("识别已作废，丢弃结果（模型列表阶段）")
            return None, None, None, None, None

        # 优先用元数据筛「能看图」的模型，省掉逐个实发图的验证
        # （实测某网关 76 个模型里 64 个带 modalities.input，直接可判）
        caps_models = []
        if ok:
            try:
                cok, details, _cerr = V.list_model_details(base, key)
                if cok:
                    for _m in details:
                        _caps = V.model_caps(_m)
                        # 元数据/名字命中 → 直接用；都没有（vision_unknown）
                        # 也先放进来，靠后续实发图验证兜底，避免
                        # 「/models 不返回 modalities」的服务商一个都进不来。
                        if _caps["vision"] or _caps.get("vision_unknown"):
                            caps_models.append(_m)
                    if caps_models:
                        self._settings_runtime['log'](
                            "[能力标签] 元数据筛出 %d 个能看图的模型（共 %d）"
                            % (len(caps_models), len(details)))
            except Exception as _ex:
                self._settings_runtime['log'](
                    "[能力标签] 读元数据失败，回退实发图验证: %s"
                    % type(_ex).__name__)

        if not ok:
            # 有些服务商（如智谱）/models 不可用或不列出视觉模型：
            # 不直接失败，改用内置已知列表继续验证
            self._settings_runtime['log']("/models 不可用（%s），尝试内置已知列表" % err2)
            models = []
        return ok, models, err2, caps_models, provider

    def _vision_test_from_caps(self, caps_models, base, stale):
        """元数据直判路径。返回 True 表示已处理完（调用方应结束）。"""
        from petcore import vision as V
        if not caps_models:
            return False
        # 注意：test_done 的 found 必须是「模型名字符串列表」，
        # 下游 _on_vision_test_done 会拿去做 pick_vision_model / 填下拉框。
        # 能力标签单独走 self._vision_caps 传给 UI，不混进 found。
        names = [m["id"] for m in caps_models]
        self._vision_caps = {m["id"]: V.caps_label(m) for m in caps_models}
        # 元数据直判不发任何请求（0 成本），但下拉框塞几十个模型
        # 会让用户选择困难。取前 VISION_CAPS_SHOW_MAX 个，
        # 其余只记日志（用户仍可手动填名字）。
        _show_max = self._settings_runtime.get('VISION_CAPS_SHOW_MAX', 8)
        ranked = names[:_show_max]
        self._settings_runtime['log'](
            "候选 %d 个（元数据直判，无需实发图，展示前 %d 个）：%s%s"
            % (len(names), len(ranked), ", ".join(ranked[:8]),
               "…" if len(names) > len(ranked) else ""))
        if len(names) > len(ranked):
            self._settings_runtime['log'](
                "另有 %d 个能看图的模型未展示（可手动填写模型名）"
                % (len(names) - len(ranked)))
        if stale():
            return True
        self._vbus.progress.emit(len(ranked), stale)
        self._vbus.test_done.emit(
            stale, True, "", base, ranked, len(ranked))
        return True

    def _vision_test_verify(self, base, key, models, err2, keep, provider,
                            stale, on_found):
        """无元数据时的实发图验证路径。"""
        from petcore import vision as V
        self._vision_caps = {}
        ranked, from_known = V.suggest_models(provider, models)
        if from_known:
            self._settings_runtime['log'](
                "（/models 无可用视觉模型，改用内置已知列表：%s）"
                % provider)
        self._settings_runtime['log'](
            "候选 %d 个（列出 %d）：%s"
            % (len(ranked), len(models), ", ".join(ranked[:8])))

        to_verify = self._vision_test_pick(ranked, keep, base, err2, stale)
        if to_verify is None:
            return
        self._vbus.progress.emit(len(to_verify), stale)
        found, _stopped = V.verify_all(base, key, to_verify,
                                       on_found=on_found,
                                       log=self._settings_runtime['log'],
                                       should_stop=stale)
        if stale():
            self._settings_runtime['log']("识别已作废，丢弃结果（验证阶段）")
            return
        # 验证失败：只提示，不自动烧额度去试其他候选
        if not found:
            self._settings_runtime['log'](
                "未通过验证：%s（候选里还有 %d 个未测，不自动验证）"
                % (", ".join(to_verify), max(0, len(ranked) - len(to_verify))))
            self._vbus.test_done.emit(
                stale, False,
                self._vision_fail_msg(keep, to_verify, ranked),
                base, [], len(to_verify))
            return
        self._vbus.test_done.emit(stale, True, "", base, found, len(to_verify))

    def _vision_test_pick(self, ranked, keep, base, err2, stale):
        """锁定用户选中的模型。返回 [picked]；None 表示已报错结束。"""
        # 测试只验证用户已选中的那一个（省额度）：每个验证都要发一次
        # 真实图片请求。未选中就直接提示，不自动挑、不遍历。
        _picked = (keep or "").strip()
        if not _picked:
            self._vbus.test_done.emit(
                stale, False,
                "请先在「模型」下拉里选中一个再测试"
                "（不自动挑选，避免消耗额度）",
                base, [], None)
            return None
        if ranked and _picked not in ranked:
            self._vbus.test_done.emit(
                stale, False,
                "选中的模型 %s 不在服务商返回的列表里，无法验证"
                "（可用：%s）" % (_picked, ", ".join(ranked[:5])),
                base, [], None)
            return None
        self._settings_runtime['log'](
            "只验证选中的模型：%s（跳过其余 %d 个候选）"
            % (_picked, max(0, len(ranked) - 1)))
        to_verify = [_picked]
        if not to_verify:
            self._vbus.test_done.emit(
                stale, False,
                "没有可验证的视觉模型（%s）" % (err2 or "列表为空"),
                base, [], None)
            return None
        return to_verify

    def _vision_fail_msg(self, keep, to_verify, ranked):
        """验证失败时的提示文案（区分「用户选中的」与「自动挑的」）。"""
        _picked = (keep or "").strip()
        # 自动挑的模型失败时，文案不能说「选中的模型」（用户没选）
        if _picked:
            return ("选中的模型 %s 未通过视觉验证"
                    "（可用候选：%s，请改选后重测）"
                    % (_picked, ", ".join(ranked[:5]) or "无"))
        return ("自动测试的 %d 个模型都没通过视觉验证"
                "（候选：%s，请手动选一个再测）"
                % (len(to_verify), ", ".join(ranked[:5]) or "无"))

    def _on_vision_timeout(self, token):
        """硬性总超时：保留已找到的模型，提示验证被中断。"""
        if getattr(self, "_vision_token", 0) != token:
            return
        found = [self.vision_model.itemText(i) for i in range(self.vision_model.count())]
        found = [m for m in found if m]
        self._reset_vision_test_ui()
        if found:
            self._set_vision_status(
                "⚠ 已找到 %d 个，验证被超时中断" % len(found), "err")
        else:
            self._set_vision_status("✗ 识别超时（60 秒），未找到可用模型", "err")
        self._settings_runtime['log']("[视觉识别] 硬性总超时，保留 %d 个已找到的模型" % len(found))

    def _on_vision_progress(self, n, stale):
        if stale():
            return
        self._set_vision_status("识别中…（正在验证 %d 个候选模型）" % n, "info")

    def _on_vision_base_found(self, base, provider, stale):
        if stale():
            return
        self.vision_base.setText(base)
        self._set_vision_status("识别中…（服务商：%s，正在取模型列表）" % provider, "info")
        # 探测完成 → 验证阶段重新计 30 秒
        try:
            self._vision_deadline_timer.start(30000)
        except Exception as ex:
            self._settings_runtime['log']("[视觉识别] 重启超时定时器失败: %s: %s"
                % (type(ex).__name__, ex), self._settings_runtime['logging'].WARNING)

    def _on_vision_model_found(self, model, stale):
        if stale():
            return
        cur = [self.vision_model.itemText(i) for i in range(self.vision_model.count())]
        if model not in cur:
            self._vision_filling = True
            self.vision_model.blockSignals(True)
            self.vision_model.addItem(model)
            self.vision_model.blockSignals(False)
            self._vision_filling = False
            self._vision_models_found.append(model)
        n = len(getattr(self, "_vision_models_found", []))
        self._set_vision_status("识别中…（已验证可用 %d 个）" % n, "info")

    def _on_vision_test_done(self, stale, ok, err, base, found, total=None):
        """识别结束：按规则重排、复位 UI、自动保存、真实试拍。"""
        if stale():
            self._settings_runtime['log']("识别已作废，忽略结果")
            return
        self._reset_vision_test_ui()
        if not ok:
            self._set_vision_status("✗ " + (err or "识别失败"), "err")
            self._settings_runtime['log']("===== 视觉识别失败：%s =====" % err)
            return
        raw_found = list(found or [])
        n = len(raw_found)
        if n == 0:
            self._set_vision_status(
                "✗ 这个 Key 下没有可用的视觉模型（已试 %s 个）" % (total or 0), "err")
            return

        # ★ 并行验证的到达顺序是随机的，这里按规则重排一次。
        # 优先用 screen_vision.pick_vision_model（识别 glm-4.6v / glm-5v 等），
        # 失败则退回 petcore.vision.filter_and_rank。
        ranked_found = raw_found
        try:
            import screen_vision as _SV
            ranked_found = _SV.pick_vision_model(list(raw_found))
            # pick_vision_model 会把非视觉模型也保留（-1 分排最后），
            # 这里只保留它认为能用的（分数 >= 0 的排前面部分）
            if not ranked_found:
                ranked_found = list(raw_found)
        except Exception as ex:
            self._settings_runtime['log']("[设置] pick_vision_model 失败，退回 filter_and_rank: %s: %s"
                % (type(ex).__name__, ex), self._settings_runtime['logging'].WARNING)
            try:
                from petcore.vision import filter_and_rank
                ranked_found = filter_and_rank(raw_found)
            except Exception:
                ranked_found = list(raw_found)
        if len(ranked_found) != n:
            ranked_found = raw_found
        self._settings_runtime['log']("验证通过 %d 个，排序后：%s" % (n, ", ".join(ranked_found)))

        # 恢复选择：原选择仍在列表里就用它，否则选第一个（排序后的）
        cur = (self.vision_model.currentText() or "").strip()
        if cur and cur in ranked_found:
            chosen = cur
        else:
            chosen = ranked_found[0]
        self._vision_filling = True
        self._fill_vision_models(ranked_found, keep=chosen)
        self._vision_filling = False
        tip = "，可在上方选择" if n > 1 else ""
        self._set_vision_status("✓ 找到 %d 个可用视觉模型%s" % (n, tip), "ok")
        # 自动保存（不管几个）
        if not self._save_vision_cfg():
            return  # 保存失败保留已识别模型草稿，不用旧Key/新模型继续试拍。
        # 试拍改为手动：原来这里会自动发一次 64×64 图片 + 用户 max_tokens
        # 的请求，属于静默消耗。现在只提示用户可手动点「试拍」。
        self._settings_runtime['log'](
            "===== 视觉识别完成：%d 个可用，已选 %s（试拍需手动点）====="
            % (n, chosen))

    def _manual_vision_real_test(self):
        """手动试拍：用当前风格/上限/超时发一次真实视觉请求。

        与自动试拍的区别：只在用户点按钮时执行，不静默消耗 token。
        前置检查：Key、地址、模型都要有。
        """
        key = (self.vision_key.text() or "").strip()
        if not key:
            self._set_vision_status("✗ 请先填写视觉 Key", "err")
            return
        base = (self.vision_base.text() or "").strip()
        if not base:
            self._set_vision_status("✗ 请先填写接口地址", "err")
            return
        model = (self.vision_model.currentText() or "").strip()
        if not model:
            self._set_vision_status("✗ 请先在「模型」下拉里选中一个", "err")
            return
        mt = self._tokens_from_widget()
        # 明确告知消耗
        self._set_vision_status(
            "试拍中…（发一次真实请求，上限 %d tokens，会消耗额度）" % mt,
            "info")
        self._vision_real_btn.setEnabled(False)
        self._settings_runtime['log'](
            "[试拍] 手动触发：model=%s max_tokens=%d" % (model, mt))

        # 用一个「永不作废」的 stale：试拍结果不该被识别 token 影响
        _rtoken = getattr(self, "_vision_rtoken", 0) + 1
        self._vision_rtoken = _rtoken
        self._vision_real_test(base, key, model, lambda: False)

    def _vision_real_test(self, base, key, model, stale):
        # 试拍用独立 token：_on_vision_test_done 已把识别 token +1，
        # 若继续用它会让 stale() 立刻为真、结果被丢弃。
        _rtoken = getattr(self, "_vision_rtoken", 0) + 1
        self._vision_rtoken = _rtoken
        """用当前描述风格、单次上限、超时发一次真实请求，报告耗时与 tokens。"""
        import threading
        import time as _time

        suffix = self._settings_runtime['vision_style_suffix'](self._style_from_widget())
        mt = self._tokens_from_widget()
        _side, _qual, _tout = self._limits_from_widget()
        prompt = ("这是一张测试图。请按下面的要求描述它。" + chr(10) + suffix)
        self._set_vision_status(
            "识别完成，正在用当前风格试拍（上限 %d tokens）…" % mt, "info")

        def work():
            from petcore import vision as V
            from petcore import image_b64
            from petcore.consts import vision_join
            import requests as _rq
            t0 = _time.time()
            try:
                png = V.make_test_png(64)
                url, _mime = image_b64.to_data_url(png)
                payload = {
                    "model": model,
                    "messages": [{"role": "user", "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url",
                         "image_url": {"url": url}},
                    ]}],
                    "max_tokens": mt,
                }
                r = _rq.post(vision_join(base, "chat/completions"),
                             headers={"Authorization": "Bearer " + key,
                                      "Content-Type": "application/json"},
                             json=payload, timeout=_tout)
                elapsed = _time.time() - t0
                if r.status_code != 200:
                    self._vbus.real_done.emit(
                        stale, False, "HTTP %s" % r.status_code,
                        "", 0, mt, None, "", elapsed, None)
                    return
                d = r.json()
                ch = d["choices"][0]
                msg = ch.get("message") or {}
                text = (msg.get("content") or "").strip()
                reason = (msg.get("reasoning_content") or "").strip()
                finish = ch.get("finish_reason")
                usage = d.get("usage") or {}
                used = usage.get("completion_tokens", 0) or 0
                ptok = usage.get("prompt_tokens")
                self._vbus.real_done.emit(
                    stale, True, "", text, used, mt, finish, reason, elapsed, ptok)
            except Exception as ex:
                elapsed = _time.time() - t0
                self._vbus.real_done.emit(
                    stale, False, str(ex)[:80], "", 0, mt, None, "", elapsed, None)

        threading.Thread(target=work, daemon=True).start()

    def _vision_real_test_done(self, stale, ok, err, text, used, mt,
                               finish=None, reason="", elapsed=None,
                               prompt_tokens=None, _rtoken=None):
        """真实试拍结果：报告耗时、输入/输出 tokens（取不到就只报耗时）。"""
        # 恢复「试拍」按钮（手动触发后要能再点）
        try:
            _rb = getattr(self, "_vision_real_btn", None)
            if _rb is not None:
                _rb.setEnabled(True)
        except Exception:
            pass
        if _rtoken is not None and getattr(self, "_vision_rtoken", 0) != _rtoken:
            return
        if not ok:
            self._set_vision_status("✗ 试拍失败：%s" % (err or "未知"), "err")
            return
        n = len(text or "")
        t_part = ("耗时 %.1fs" % elapsed) if elapsed else ""
        u_part = ""
        bits = []
        if prompt_tokens is not None:
            bits.append("输入 %d" % prompt_tokens)
        if used:
            bits.append("输出 %d" % used)
        if bits:
            u_part = " / ".join(bits) + " tokens"
        if n == 0 and finish == "length":
            self._set_vision_status(
                "⚠ 模型只输出了思考过程，没给出正文（%s）。请把「单次上限」调大。"
                % (t_part or "耗时未知"), "err")
            return
        if n == 0:
            self._set_vision_status(
                "⚠ 模型没返回内容（%s）。可换模型或调大上限。"
                % (t_part or "耗时未知"), "err")
            return
        parts = [x for x in (t_part, u_part) if x]
        tail = ("（" + "，".join(parts) + "）") if parts else ""
        self._set_vision_status(
            "✓ 识别完成。试拍输出 %d 字%s" % (n, tail), "ok")
