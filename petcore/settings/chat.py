# -*- coding: utf-8 -*-
"""现有SettingsWindow领域方法；配置/窗口/运行状态仍由宿主持有。

原模块全局通过宿主引用读取，保留主题更新与测试替换入口；不反向导入宿主。
"""

from petcore import ui_style
from petcore.settings import chat_service_mgr, chat_tester, model_picker_dialog
from petcore.timeouts import PROBE_VISION, CHAT_PROBE


class ChatSettingsPage:

    def _set_balance_provider(self, value):
        """切换余额来源：auto / deepseek / zhipu。"""
        v = str(value or "auto").lower()
        if v not in ("auto", "deepseek", "zhipu"):
            v = "auto"
        b = self.app.cfg.get("balance")
        if not isinstance(b, dict):
            b = {}
        else:
            b = dict(b)
        b["provider"] = v
        return self._save_settings({"balance": b})

    def _on_balance_click(self):
        """点「立即查询」：禁用按钮、显示查询中…，结果回同一行。"""
        if getattr(self, "_balance_busy", False):
            return
        self._balance_busy = True
        try:
            self._balance_btn.setEnabled(False)
            self._balance_btn.setText("查询中…")
            self._balance_result.setText("")
        except Exception:
            pass

        def done(parts, ok_count, total):
            self._balance_busy = False
            try:
                self._balance_btn.setEnabled(True)
                self._balance_btn.setText("立即查询")
            except Exception:
                pass
            try:
                if not parts:
                    self._balance_result.setText("未配置")
                    self._balance_result.setStyleSheet(
                        ui_style.hint_qss())
                elif ok_count == 0:
                    self._balance_result.setText("查询失败")
                    self._balance_result.setStyleSheet(
                        ui_style.err_qss())
                else:
                    self._balance_result.setText(" · ".join(parts))
                    self._balance_result.setStyleSheet(
                        ui_style.fg_qss())
            except Exception:
                pass

        try:
            self.app.query_balance(True, on_done=done)
        except Exception as ex:
            self._settings_runtime['log']("[设置] 查询余额失败: %s: %s"
                % (type(ex).__name__, ex), self._settings_runtime['logging'].WARNING)
            done([], 0, 0.0)

    def _build_chat_page(self, lay):
        """聊天设置页。

        按职责分五段，控件创建顺序与拆分前逐行一致：
          ① _build_chat_group   分组容器 + 服务选择行
          ② _build_chat_fields  Key / 地址 / 模型 三行
          ③ _build_chat_buttons 保存 / 测试 / 只列模型 / 取消 / 清空
          ④ _build_chat_tokens  状态行 + 缓存提示 + 单次输出上限
          ⑤ 收尾：入布局 + 刷新提示
        """
        self._title(lay, "聊天", "选模型、写人设、配视觉。人设决定说话风格。")
        self._build_chat_group()
        self._build_chat_fields()
        self._build_chat_buttons()
        self._build_chat_tokens()
        self._card(lay).addWidget(self._chat_section)
        # 长期记忆入口已移到聊天窗口的「设置」菜单
        # 视觉已拆成独立导航页（见 _build_vision_page）
        # 人设保留在聊天页（已有聊天窗口的「人设…」弹窗做快捷入口）
        lay.addStretch(1)
        self._refresh_chat_hint()

    def _build_chat_group(self):
        """① 聊天模型分组 + 服务选择行。"""
        self._chat_section = self._settings_runtime['_ChatModelGroup'](app=self.app)
        _body = self._chat_section.body_layout
        self._chat_body = _body

        # 0) 聊天服务（多服务多 Key）—— 与视觉侧同一套模型
        self._build_chat_service_row(_body)

    def _build_chat_fields(self):
        """② Key / 接口地址 / 聊天模型 三行（含 Key 格式提示）。"""
        _body = self._chat_body
        _rowh = 30
        _cf = self._settings_runtime['QFormLayout']()
        _cf.setLabelAlignment(self._settings_runtime['Qt'].AlignmentFlag.AlignRight | self._settings_runtime['Qt'].AlignmentFlag.AlignVCenter)
        _cf.setFormAlignment(self._settings_runtime['Qt'].AlignmentFlag.AlignLeft | self._settings_runtime['Qt'].AlignmentFlag.AlignTop)
        _cf.setFieldGrowthPolicy(self._settings_runtime['QFormLayout'].FieldGrowthPolicy.ExpandingFieldsGrow)
        _cf.setHorizontalSpacing(10)
        _cf.setVerticalSpacing(6)
        _cf.setContentsMargins(22, 0, 0, 0)

        # 1) 聊天 Key（密码 + 显示/隐藏）
        self.chat_key = self._settings_runtime['QLineEdit']()
        self.chat_key.setEchoMode(self._settings_runtime['QLineEdit'].EchoMode.Password)
        self.chat_key.setMinimumHeight(_rowh)
        self.chat_key.textChanged.connect(self._on_chat_key_changed)
        _ckw = self._settings_runtime['QWidget']()
        _ckh = self._settings_runtime['QHBoxLayout'](_ckw)
        _ckh.setContentsMargins(0, 0, 0, 0)
        _ckh.setSpacing(6)
        _ckh.addWidget(self.chat_key, 1)
        self._chat_eye_btn = self._settings_runtime['QPushButton']("显示")
        self._chat_eye_btn.setFixedWidth(52)
        self._chat_eye_btn.setMinimumHeight(_rowh)
        self._chat_eye_btn.setToolTip("显示 / 隐藏 Key")
        self._chat_eye_btn.clicked.connect(self._toggle_chat_key)
        _ckh.addWidget(self._chat_eye_btn, 0, self._settings_runtime['Qt'].AlignmentFlag.AlignVCenter)
        _cf.addRow("聊天 Key", _ckw)

        # Key 格式提示（明显问题即时提示，不判断真假）
        self._chat_key_hint = self._settings_runtime['QLabel']("")
        self._chat_key_hint.setWordWrap(True)
        self._chat_key_hint.setStyleSheet(ui_style.WARN)
        self._chat_key_hint.setVisible(False)
        _cf.addRow("", self._chat_key_hint)

        # 2) 接口地址（可编辑：留空自动识别，填了就用填的）
        self.chat_base = self._settings_runtime['QLineEdit']()
        self.chat_base.setPlaceholderText(
            "留空自动识别，或用中转站/自定义地址（如 https://xxx.com/v1）")
        self.chat_base.setMinimumHeight(_rowh)
        self.chat_base.editingFinished.connect(self._on_chat_base_edited)
        _cf.addRow("接口地址", self.chat_base)

        # 3) 聊天模型（可编辑）
        self.chat_model = self._settings_runtime['QComboBox']()
        self.chat_model.setEditable(True)
        self.chat_model.setInsertPolicy(self._settings_runtime['QComboBox'].InsertPolicy.NoInsert)
        self.chat_model.setMinimumHeight(_rowh)
        self.chat_model.setSizePolicy(self._settings_runtime['QSizePolicy'].Policy.Expanding, self._settings_runtime['QSizePolicy'].Policy.Fixed)
        self.chat_model.setSizeAdjustPolicy(
            self._settings_runtime['QComboBox'].SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.chat_model.setMinimumContentsLength(0)
        self.chat_model.currentIndexChanged.connect(self._on_chat_model_changed)
        self.chat_model.editTextChanged.connect(self._on_chat_model_changed)
        # 「选择模型…」：打开 Cherry Studio 风可搜索弹窗（默认「全部」）
        self._chat_pick_btn = self._settings_runtime['QPushButton']("选择模型…")
        self._chat_pick_btn.setCursor(
            self._settings_runtime['Qt'].CursorShape.PointingHandCursor)
        self._chat_pick_btn.clicked.connect(self._open_chat_picker)
        _mrow = self._settings_runtime['QHBoxLayout']()
        _mrow.setContentsMargins(0, 0, 0, 0)
        _mrow.addWidget(self.chat_model, 1)
        _mrow.addWidget(self._chat_pick_btn, 0)
        _cf.addRow("聊天模型", _mrow)

        _body.addLayout(_cf)

    def _open_chat_picker(self):
        """聊天页「选择模型…」入口（薄挂载，逻辑全在 model_picker_dialog）。"""
        model_picker_dialog.open_chat_model_picker(self)

    def _build_chat_buttons(self):
        """③ 按钮行：保存 / 测试 / 只列模型 / 取消 / 清空。"""
        _body = self._chat_body
        _cbtn = self._settings_runtime['QHBoxLayout']()
        _cbtn.addSpacing(22)
        self._chat_save_btn = self._settings_runtime['QPushButton']("保存")
        self._chat_save_btn.setProperty("btnRole", "primary")
        self._chat_save_btn.clicked.connect(self._save_chat_cfg)
        _cbtn.addWidget(self._chat_save_btn)
        self._chat_test_btn = self._settings_runtime['QPushButton']("测试")
        self._chat_test_btn.setToolTip(
            "识别服务商并验证可用的聊天模型\n"
            "（会发一次 chat/completions 验证，消耗少量 token）")
        self._chat_test_btn.clicked.connect(self._test_chat)
        _cbtn.addWidget(self._chat_test_btn)
        # 只列模型：只调 /models 和 /models/{id}（都免费），不验证、不消耗 token
        self._chat_list_btn = self._settings_runtime['QPushButton']("只列模型")
        self._chat_list_btn.setToolTip(
            "只读取服务商的模型列表，不验证\n"
            "（/models 接口免费，不消耗 token）")
        self._chat_list_btn.clicked.connect(self._list_chat_models)
        _cbtn.addWidget(self._chat_list_btn)
        self._chat_cancel_btn = self._settings_runtime['QPushButton']("取消")
        self._chat_cancel_btn.clicked.connect(self._cancel_chat_test)
        self._chat_cancel_btn.hide()
        _cbtn.addWidget(self._chat_cancel_btn)
        self._chat_clear_btn = self._settings_runtime['QPushButton']("清空")
        self._chat_clear_btn.setProperty("btnRole", "danger")
        self._chat_clear_btn.setToolTip("清掉 Key、地址、模型")
        self._chat_clear_btn.clicked.connect(self._clear_chat_cfg)
        _cbtn.addWidget(self._chat_clear_btn)
        _cbtn.addStretch(1)
        _body.addLayout(_cbtn)

    def _build_chat_tokens(self):
        """④ 状态行 + 缓存提示 + 单次输出上限。"""
        _body = self._chat_body

        # 状态行
        self._chat_status = self._settings_runtime['QLabel']("")
        self._chat_status.setWordWrap(True)
        self._chat_status.setStyleSheet(
            ui_style.hint_qss(22))
        _body.addWidget(self._chat_status)

        # 缓存提示
        _body.addWidget(self._hint_label("更换模型后缓存失效一次属正常"))
        self._chat_fill_from_cfg()

        # 回复长度由人设控制，此处不再提供风格下拉框
        _sep = self._settings_runtime['QFrame']()
        _sep.setFrameShape(self._settings_runtime['QFrame'].Shape.HLine)
        _body.addWidget(_sep)

        # ---- 单次输出上限（滑块 + 数字框）----
        self._max_tokens_field, self.max_tokens_slider, self.max_tokens_spin = \
            self._tokens_field(
                int(self.app.cfg.get("max_tokens", self._settings_runtime['MAX_TOKENS_DEFAULT'])),
                self._settings_runtime['MAX_TOKENS_MIN'], self._settings_runtime['MAX_TOKENS_MAX'], 50,
                lambda v: self._set_max_tokens(int(v)), "tokens")
        _mt_row = self._settings_runtime['QHBoxLayout']()
        _mt_row.addWidget(self._settings_runtime['QLabel']("单次输出上限"))
        _mt_row.addWidget(self._max_tokens_field, 1)
        _mt_row.addWidget(self._info_btn(
            "单次输出上限",
            "模型单次最多输出多少 token（中文约 1.5 字/token）。\n"
            "人设决定说话风格和长短，这个值只是硬性截断，"
            "防止一次回复过长消耗过多额度。"), 0)
        _mt_row.addStretch(0)
        _body.addLayout(_mt_row)

        # 余额查询已移除（用户要求：设置页不显示余额）。
        # _set_balance_provider / _on_balance_click 等方法保留，
        # 但不再创建 UI 控件 —— 主界面状态行仍会显示余额。

    # ---------- 视觉页（从聊天页拆出） ----------

    def _build_vision_page(self, lay):
        """视觉：看看屏幕 + 视觉模型配置。独立成页，内容量大。"""
        self._title(
            lay, "视觉",
            "看看屏幕用的视觉模型。支持多服务多 Key，切换服务自动填充。")
        self._vision_section = self._settings_runtime['_VisionGroup'](app=self.app)
        self._build_vision_into(self._vision_section.body_layout)
        self._card(lay).addWidget(self._vision_section)
        lay.addStretch(1)
        try:
            self._refresh_vision_summary()
        except Exception:
            pass
        # 显示上次 Key 校验结果（如果测过）
        try:
            self._show_last_check()
        except Exception:
            pass

    # ---------- 聊天服务（多服务多 Key） ----------

    def _chat_services(self):
        return chat_service_mgr._chat_services(self)

    def _chat_services_save(self, services, active_id=None):
        return chat_service_mgr._chat_services_save(self, services, active_id)

    def _build_chat_service_row(self, body):
        return chat_service_mgr._build_chat_service_row(self, body)

    def _chat_svc_delete(self):
        return chat_service_mgr._chat_svc_delete(self)

    def _chat_services_refresh(self, services=None, active_id=None):
        return chat_service_mgr._chat_services_refresh(self, services, active_id)

    def _on_chat_svc_changed(self, _idx=None):
        return chat_service_mgr._on_chat_svc_changed(self, _idx)

    def _chat_svc_add_dialog(self):
        return chat_service_mgr._chat_svc_add_dialog(self)

    def _chat_svc_manage_dialog(self):
        return chat_service_mgr._chat_svc_manage_dialog(self)


    def _chat_cfg_dict(self):
        """从配置读聊天三项（空则回落内置默认，供迁移带入）。"""
        base, key, model = self.app._chat_cfg_raw()
        return {"chat_key": key, "chat_base": base, "chat_model": model}

    def _chat_fill_from_cfg(self):
        """把聊天 Key/地址/模型填进控件（不触发识别、不触发保存）。"""
        d = self._chat_cfg_dict()
        for w in (self.chat_key, self.chat_base):
            w.blockSignals(True)
        self.chat_key.setText(d["chat_key"])
        self.chat_base.setText(d["chat_base"])
        for w in (self.chat_key, self.chat_base):
            w.blockSignals(False)
        self._chat_filling = True
        self.chat_model.blockSignals(True)
        self.chat_model.clear()
        if d["chat_model"]:
            self.chat_model.addItem(d["chat_model"])
            self.chat_model.setCurrentText(d["chat_model"])
        self.chat_model.blockSignals(False)
        self._chat_filling = False
        self._refresh_chat_status()

    def _refresh_chat_status(self):
        """状态行：未配置 / 已配置。"""
        try:
            key = (self.chat_key.text() or "").strip()
            model = (self.chat_model.currentText() or "").strip()
            base = (self.chat_base.text() or "").strip()
            if not key:
                self._set_chat_status("尚未配置聊天 Key，点「测试」前请先填写", "info")
            elif not model:
                self._set_chat_status("已填 Key，点「测试」识别可用模型", "info")
            else:
                self._set_chat_status("当前：%s @ %s" % (model, base), "ok")
        except Exception as ex:
            self._settings_runtime['log']("[%s] %s 失败: %s: %s"
                % (__name__, "_refresh_chat_status", type(ex).__name__, ex),
                self._settings_runtime['logging'].WARNING)

    def _set_chat_status(self, text, kind="info"):
        color = {"ok": "#1a7f37", "err": "#c0392b", "info": "#8a8f9c"}.get(kind, "#8a8f9c")
        self._chat_status.setText(text or "")
        self._chat_status.setStyleSheet(
            "color:%s;font-size:11px;margin-left:22px;" % color)

    def _toggle_chat_key(self):
        if self.chat_key.echoMode() == self._settings_runtime['QLineEdit'].EchoMode.Password:
            self.chat_key.setEchoMode(self._settings_runtime['QLineEdit'].EchoMode.Normal)
            self._chat_eye_btn.setText("隐藏")
        else:
            self.chat_key.setEchoMode(self._settings_runtime['QLineEdit'].EchoMode.Password)
            self._chat_eye_btn.setText("显示")

    def _on_chat_key_changed(self):
        if getattr(self, "_chat_filling", False):
            return
        self._refresh_chat_status()
        self._check_key_format()
        # Key 变了 → 旧模型列表不再适用，清空下拉（等重新测试）
        try:
            cur_key = (self.chat_key.text() or "").strip()
            saved_key = (self.app.cfg.get("ds_api_key") or "").strip()
            if cur_key != saved_key and self.chat_model.count() > 0:
                self._chat_filling = True
                self.chat_model.blockSignals(True)
                self.chat_model.clear()
                self.chat_model.setCurrentText("")
                self.chat_model.blockSignals(False)
                self._chat_filling = False
                self._set_chat_status(
                    "Key 已变，点「测试」查看这个 Key 支持的模型", "info")
        except Exception as ex:
            self._settings_runtime['log']("[聊天] 清空模型列表失败: %s: %s"
                % (type(ex).__name__, ex), self._settings_runtime['logging'].WARNING)

    def _check_key_format(self):
        """Key 格式即时校验（不点按钮就能看出明显问题）。

        只做「明显错误」的提示，不判断真假 ——
        真假要靠点「测试」实际请求才知道。
        依据：settings-design「validation before saving」。
        """
        try:
            lab = getattr(self, "_chat_key_hint", None)
            raw = (self.chat_key.text() or "").strip()
            if lab is None:
                return
            if not raw:
                lab.setText("")
                lab.setVisible(False)
                return
            # 去掉首尾空白后再判断（粘贴时常带换行/空格）
            issues = []
            if raw != (self.chat_key.text() or ""):
                pass  # 已 strip，不算问题
            if any(c in raw for c in (" ", "\n", "\t", "\r")):
                issues.append("含空格或换行，粘贴时可能多带了字符")
            if len(raw) < 8:
                issues.append("太短了，正常的 Key 一般 20 位以上")
            if raw.startswith("Bearer "):
                issues.append("不要带「Bearer 」前缀，只填 Key 本身")
            if raw.count(".") > 3:
                issues.append("点号太多，可能粘错了内容")
            if issues:
                lab.setText("⚠ " + "；".join(issues))
                lab.setStyleSheet(ui_style.WARN)
                lab.setVisible(True)
            else:
                lab.setText("")
                lab.setVisible(False)
        except Exception:
            pass

    def _on_chat_model_changed(self, *_a):
        """切换/手填模型后立即保存。"""
        if getattr(self, "_chat_filling", False):
            return
        if getattr(self, "_chat_testing", False):
            return
        model = (self.chat_model.currentText() or "").strip()
        key = (self.chat_key.text() or "").strip()
        base = (self.chat_base.text() or "").strip()
        if model:
            self.app.cfg["chat_model"] = model[:300]
            if key:
                self.app.cfg["ds_api_key"] = key[:300]
            if base:
                self.app.cfg["chat_base"] = base[:300]
            self.app.save_cfg()
            self._set_chat_status("✓ 模型已保存：%s" % model, "ok")

    def _on_chat_base_edited(self):
        """手动改接口地址：立即写配置（不必等点保存）。"""
        try:
            base = (self.chat_base.text() or "").strip()
            self.app.cfg["chat_base"] = base[:300]
            self.app.save_cfg()
            self._settings_runtime['log']("[聊天] 接口地址改为：%s" % (base or "(留空自动识别)"))
        except Exception as ex:
            self._settings_runtime['log']("[聊天] 保存地址失败: %s: %s"
                % (type(ex).__name__, ex), self._settings_runtime['logging'].WARNING)

    def _save_chat_cfg(self):
        """三项一起写入配置。

        多服务支持：如果当前有选中的服务，把 Key/地址/模型**同步写进该服务**，
        否则下次切换服务或重开设置时，界面显示的是服务里的旧值，
        和这里写的平铺字段打架。
        """
        key = (self.chat_key.text() or "").strip()
        base = (self.chat_base.text() or "").strip()
        model = (self.chat_model.currentText() or "").strip()
        self.app.cfg["ds_api_key"] = key[:300]
        self.app.cfg["chat_base"] = base[:300]
        self.app.cfg["chat_model"] = model[:300]

        # 同步进当前服务（有服务时才做）
        try:
            sid = self._chat_svc_combo.currentData() if hasattr(self, "_chat_svc_combo") else None
            if sid:
                services, _ = self._chat_services()
                svc = self._settings_runtime['LS'].get_service(services, sid)
                if svc:
                    if not svc.get("keys"):
                        svc["keys"] = [{"key": "", "label": "默认", "primary": True}]
                    svc["keys"][0]["key"] = key
                    svc["keys"][0]["primary"] = True
                    if base:
                        svc["base"] = base.rstrip("/")
                    if model:
                        ms = list(svc.get("models") or [])
                        if model not in ms:
                            ms.insert(0, model)
                        svc["models"] = ms[:20]
                    self.app.cfg["chat_services"] = \
                        self._settings_runtime['LS'].normalize_services(services)
                    self.app.cfg["chat_active_service"] = sid
                    self.app.cfg["chat_active_model"] = model
        except Exception as ex:
            try:
                self._settings_runtime['log']("[聊天] 同步服务失败: %s: %s"
                    % (type(ex).__name__, ex))
            except Exception:
                pass

        self.app.save_cfg()
        self._set_chat_status("✓ 已保存", "ok")
        self._settings_runtime['log']("[聊天] 已保存 Key/地址/模型")
        # 保存后刷新服务摘要，让用户看到 Key 数/模型数变化
        try:
            if hasattr(self, "_chat_services_refresh"):
                self._chat_services_refresh()
        except Exception:
            pass

    def _clear_chat_cfg(self):
        """清空 Key / 地址 / 模型。

        破坏性操作，加二次确认（settings-design：
        「Warning before destructive settings」）。
        原来点了就清、还立刻写配置，误触代价高。
        """
        # 三项都空的话没什么可清，直接返回（避免无谓弹窗）
        _k = (self.chat_key.text() or "").strip()
        _b = (self.chat_base.text() or "").strip()
        _m = (self.chat_model.currentText() or "").strip()
        if not (_k or _b or _m):
            self._set_chat_status("已经是空的了", "info")
            return
        QMB = self._settings_runtime['QMessageBox']
        ret = QMB.question(
            self, "清空聊天配置",
            "确定清空聊天 Key、接口地址和模型吗？\n"
            "（清空后需要重新填写并测试才能聊天）",
            QMB.StandardButton.Yes | QMB.StandardButton.No,
            QMB.StandardButton.No)
        if ret != QMB.StandardButton.Yes:
            self._set_chat_status("已取消", "info")
            return
        self._chat_filling = True
        self.chat_key.clear()
        self.chat_base.clear()
        self.chat_model.blockSignals(True)
        self.chat_model.clear()
        self.chat_model.blockSignals(False)
        self._chat_filling = False
        self.app.cfg["ds_api_key"] = ""
        self.app.cfg["chat_base"] = ""
        self.app.cfg["chat_model"] = ""
        self.app.save_cfg()
        # 清空后旧校验记录也没意义了
        try:
            from petcore import check_state as _CS
            _CS.clear(self._settings_runtime['APP_DIR'], "chat", _k)
        except Exception:
            pass
        self._set_chat_status(
            "已清空。尚未配置聊天 Key，点「测试」前请先填写", "info")

    def _reset_chat_test_ui(self):
        return chat_tester._reset_chat_test_ui(self)

    def _cancel_chat_test(self):
        return chat_tester._cancel_chat_test(self)

    def _list_chat_models(self):
        return chat_tester._list_chat_models(self)

    def _test_chat(self):
        return chat_tester._test_chat(self)

    def _chat_test_begin(self):
        return chat_tester._chat_test_begin(self)

    def _chat_test_work(self, ctx):
        return chat_tester._chat_test_work(self, ctx)

    def _chat_test_resolve_base(self, stale):
        return chat_tester._chat_test_resolve_base(self, stale)

    def _chat_test_fetch_models(self, base, key, stale):
        return chat_tester._chat_test_fetch_models(self, base, key, stale)

    def _chat_test_pick_model(self, models, keep_model, base, stale, log2):
        return chat_tester._chat_test_pick_model(self, models, keep_model, base, stale, log2)

    def _chat_test_verify(self, base, key, cand, stale, t0, log2):
        return chat_tester._chat_test_verify(self, base, key, cand, stale, t0, log2)

    def _chat_probe_model(self, base, key, m, stale, log2):
        return chat_tester._chat_probe_model(self, base, key, m, stale, log2)

    def _on_chat_timeout(self, token):
        return chat_tester._on_chat_timeout(self, token)

    def _on_chat_base_found(self, base, provider, stale):
        return chat_tester._on_chat_base_found(self, base, provider, stale)

    def _on_chat_model_found(self, model, stale):
        return chat_tester._on_chat_model_found(self, model, stale)

    def _on_chat_progress(self, n, stale):
        return chat_tester._on_chat_progress(self, n, stale)

    def _show_last_check(self):
        return chat_tester._show_last_check(self)

    def _on_chat_test_done(self, stale, ok, err, base, found, total=None):
        return chat_tester._on_chat_test_done(self, stale, ok, err, base, found, total)

    def _set_max_tokens(self, value):
        v = max(self._settings_runtime['MAX_TOKENS_MIN'], min(self._settings_runtime['MAX_TOKENS_MAX'], int(value)))
        self.app.cfg["max_tokens"] = v
        self.app.save_cfg()
        self._refresh_chat_hint()

    def _refresh_chat_hint(self):
        """聊天页已无提示行，保留空方法供旧调用点使用。"""
