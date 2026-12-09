# -*- coding: utf-8 -*-
"""现有SettingsWindow领域方法；配置/窗口/运行状态仍由宿主持有。

原模块全局通过宿主引用读取，保留主题更新与测试替换入口；不反向导入宿主。
"""

from petcore import ui_style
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
                        "color:#8a8f9c;font-size:11px;")
                elif ok_count == 0:
                    self._balance_result.setText("查询失败")
                    self._balance_result.setStyleSheet(
                        "color:#d93025;font-size:11px;")
                else:
                    self._balance_result.setText(" · ".join(parts))
                    self._balance_result.setStyleSheet(
                        "color:#2f3542;font-size:11px;")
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
        _cf.addRow("聊天模型", self.chat_model)

        _body.addLayout(_cf)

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
            "color:#8a8f9c;font-size:11px;margin-left:22px;")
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
        """读聊天服务列表（含旧配置迁移）。"""
        try:
            return self._settings_runtime['LS'].migrate_from_legacy(
                self.app.cfg, self._settings_runtime['LS'].CHAT)
        except Exception as ex:
            try:
                self._settings_runtime['log']("[聊天服务] 读取失败: %s: %s"
                    % (type(ex).__name__, ex))
            except Exception:
                pass
            return [], ""

    def _chat_services_save(self, services, active_id=None):
        try:
            LS = self._settings_runtime['LS']
            self.app.cfg["chat_services"] = LS.normalize_services(services)
            if active_id is not None:
                self.app.cfg["chat_active_service"] = active_id
            self.app.save_cfg()
            self._chat_services_refresh()
            return True
        except Exception as ex:
            try:
                self._settings_runtime['log']("[聊天服务] 保存失败: %s: %s"
                    % (type(ex).__name__, ex))
            except Exception:
                pass
            return False

    def _build_chat_service_row(self, body):
        """聊天服务下拉 + 新增 + 管理 Key。"""
        RT = self._settings_runtime
        services, active_id = self._chat_services()

        _box = RT['QWidget']()
        _h = RT['QHBoxLayout'](_box)
        _h.setContentsMargins(0, 0, 0, 6)
        _h.setSpacing(8)

        _h.addWidget(RT['QLabel']("聊天服务"))
        self._chat_svc_combo = RT['QComboBox']()
        self._chat_svc_combo.setMinimumHeight(30)
        self._chat_svc_combo.setSizePolicy(RT['QSizePolicy'].Policy.Expanding,
                                           RT['QSizePolicy'].Policy.Fixed)
        self._chat_svc_combo.currentIndexChanged.connect(self._on_chat_svc_changed)
        _h.addWidget(self._chat_svc_combo, 1)

        self._chat_svc_add = RT['QPushButton']("新增")
        self._chat_svc_add.setToolTip("添加一个新的聊天服务（可含多个 Key）")
        self._chat_svc_add.clicked.connect(self._chat_svc_add_dialog)
        _h.addWidget(self._chat_svc_add)

        self._chat_svc_edit = RT['QPushButton']("管理 Key")
        self._chat_svc_edit.setToolTip("管理当前聊天服务的多个 Key")
        self._chat_svc_edit.clicked.connect(self._chat_svc_manage_dialog)
        _h.addWidget(self._chat_svc_edit)

        # 删除整个服务（原先只能删 Key，删不掉服务本身）
        self._chat_svc_del = RT['QPushButton']("删除服务")
        self._chat_svc_del.setToolTip("删除当前选中的聊天服务（含它的所有 Key）")
        self._chat_svc_del.clicked.connect(self._chat_svc_delete)
        _h.addWidget(self._chat_svc_del)

        body.addWidget(_box)

        self._chat_svc_hint = RT['QLabel']("")
        self._chat_svc_hint.setWordWrap(True)
        self._chat_svc_hint.setStyleSheet(ui_style.HINT)
        body.addWidget(self._chat_svc_hint)

        self._chat_services_refresh(services, active_id)

    def _chat_svc_delete(self):
        """删除当前选中的聊天服务（含所有 Key）。

        原先「管理 Key」里只能删单个 Key，整个服务删不掉，
        只能手改 config.json。这里补上删除入口。
        """
        try:
            RT = self._settings_runtime
            sid = self._chat_svc_combo.currentData()
            if not sid:
                RT['QMessageBox'].information(self, "删除服务",
                                              "当前没有选中可删除的服务。")
                return
            services, active_id = self._chat_services()
            svc = RT['LS'].get_service(services, sid)
            if not svc:
                return
            label = svc.get("label") or sid
            nk = len(svc.get("keys") or [])
            ret = RT['QMessageBox'].question(
                self, "删除服务",
                "确定删除聊天服务「%s」吗？\n"
                "（它的 %d 个 Key 会一并删除，不可恢复）" % (label, nk),
                RT['QMessageBox'].StandardButton.Yes
                | RT['QMessageBox'].StandardButton.No,
                RT['QMessageBox'].StandardButton.No)
            if ret != RT['QMessageBox'].StandardButton.Yes:
                return
            left = RT['LS'].remove_service(services, sid)
            # 删的正好是当前激活服务 → 切到剩下的第一个（没有就清空）
            new_active = active_id
            if sid == active_id:
                new_active = (left[0].get("id") if left else "")
            self._chat_services_save(left, new_active)
            RT['log']("[聊天服务] 已删除服务 %s（剩 %d 个）" % (sid, len(left)))
        except Exception as ex:
            try:
                self._settings_runtime['log'](
                    "[聊天服务] 删除失败: %s: %s" % (type(ex).__name__, ex))
            except Exception:
                pass

    def _chat_services_refresh(self, services=None, active_id=None):
        try:
            RT = self._settings_runtime
            if services is None:
                services, active_id = self._chat_services()
            if active_id is None:
                active_id = self.app.cfg.get("chat_active_service") or ""

            self._chat_svc_combo.blockSignals(True)
            self._chat_svc_combo.clear()
            for s in services:
                nk = len(s.get("keys") or [])
                self._chat_svc_combo.addItem(
                    "%s（%d Key）" % (s.get("label") or s.get("id"), nk),
                    s.get("id"))
            if not services:
                self._chat_svc_combo.addItem("（未配置，用下方字段）", "")
            idx = self._chat_svc_combo.findData(active_id)
            self._chat_svc_combo.setCurrentIndex(max(0, idx))
            self._chat_svc_combo.blockSignals(False)

            if services:
                self._chat_svc_hint.setText(
                    RT['LS'].summarize(services, active_id))
            else:
                self._chat_svc_hint.setText(
                    "还没有聊天服务。点「新增」添加，或直接在下方填 Key / 地址 / 模型。")
        except Exception:
            pass

    def _on_chat_svc_changed(self, _idx=None):
        """切换聊天服务：填充 Key / 地址 / 模型。"""
        try:
            RT = self._settings_runtime
            sid = self._chat_svc_combo.currentData()
            if not sid:
                return
            services, _ = self._chat_services()
            svc = RT['LS'].get_service(services, sid)
            if not svc:
                return
            self.app.cfg["chat_active_service"] = sid
            self.app.cfg["chat_active_model"] = ""

            key = RT['LS'].primary_key(svc)
            if hasattr(self, "chat_key"):
                self.chat_key.blockSignals(True)
                self.chat_key.setText(key)
                self.chat_key.blockSignals(False)
            base = RT['LS'].ensure_v1(svc.get("base"), svc.get("api_format"))
            if hasattr(self, "chat_base"):
                self.chat_base.blockSignals(True)
                self.chat_base.setText(base)
                self.chat_base.blockSignals(False)
            models = svc.get("models") or []
            if models and hasattr(self, "chat_model"):
                self._chat_filling = True
                self.chat_model.blockSignals(True)
                self.chat_model.clear()
                for mo in models:
                    self.chat_model.addItem(mo)
                self.chat_model.setCurrentText(models[0])
                self.chat_model.blockSignals(False)
                self._chat_filling = False
                self.app.cfg["chat_active_model"] = models[0]
            self._chat_services_refresh(services, sid)
            self._refresh_chat_status()
        except Exception as ex:
            try:
                self._settings_runtime['log']("[聊天服务] 切换失败: %s: %s"
                    % (type(ex).__name__, ex))
            except Exception:
                pass

    def _chat_svc_add_dialog(self):
        try:
            RT = self._settings_runtime
            dlg = RT['QDialog'](self)
            dlg.setWindowTitle("新增聊天服务")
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
                RT['QMessageBox'].warning(self, "新增聊天服务",
                                          "接口地址和 Key 都必须填。")
                return

            services, _ = self._chat_services()
            services, sid = RT['LS'].add_service(services, label, base, key)
            if self._chat_services_save(services, sid):
                self._chat_services_refresh(services, sid)
                self._on_chat_svc_changed()
        except Exception as ex:
            try:
                self._settings_runtime['log']("[聊天服务] 新增失败: %s: %s"
                    % (type(ex).__name__, ex))
            except Exception:
                pass

    def _chat_svc_manage_dialog(self):
        try:
            RT = self._settings_runtime
            sid = self._chat_svc_combo.currentData()
            if not sid:
                RT['QMessageBox'].information(self, "管理 Key",
                                              "先选择或新增一个聊天服务。")
                return
            services, _ = self._chat_services()
            svc = RT['LS'].get_service(services, sid)
            if not svc:
                return

            dlg = RT['QDialog'](self)
            dlg.setWindowTitle("管理聊天 Key · %s" % (svc.get("label") or sid))
            dlg.resize(460, 300)
            _v = RT['QVBoxLayout'](dlg)

            _list = RT['QListWidget']()
            for k in svc.get("keys") or []:
                star = "★ " if k.get("primary") else "   "
                _list.addItem("%s%s  %s" % (star, k.get("label") or "（无标签）",
                    RT['LS'].mask_key(k.get("key"))))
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
                    RT['LS'].set_primary_key(svc, keys[i].get("key"))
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
                services = RT['LS'].normalize_services(services)
                self._chat_services_save(services, sid)
                self._chat_services_refresh(services, sid)
        except Exception as ex:
            try:
                self._settings_runtime['log']("[聊天服务] 管理 Key 失败: %s: %s"
                    % (type(ex).__name__, ex))
            except Exception:
                pass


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
        """复位聊天识别界面状态（完成/失败/取消/隐藏/关闭/超时都走这里）。"""
        self._chat_testing = False
        try:
            self._chat_deadline_timer.stop()
        except Exception as ex:
            self._settings_runtime['log']("[%s] %s 失败: %s: %s"
                % (__name__, "_reset_chat_test_ui", type(ex).__name__, ex),
                self._settings_runtime['logging'].WARNING)
        self._chat_token = getattr(self, "_chat_token", 0) + 1
        try:
            self._chat_test_btn.setEnabled(True)
            _lb = getattr(self, "_chat_list_btn", None)
            if _lb is not None:
                _lb.setEnabled(True)
            self._chat_cancel_btn.hide()
        except Exception as ex:
            self._settings_runtime['log']("[设置] 复位聊天识别 UI 失败: %s: %s"
                % (type(ex).__name__, ex), self._settings_runtime['logging'].WARNING)

    def _cancel_chat_test(self):
        """取消聊天识别：立刻复位，旧线程结果会被丢弃。"""
        self._reset_chat_test_ui()
        self._set_chat_status("已取消识别", "info")

    def _list_chat_models(self):
        """只列模型，不验证：仅调 /models 和 /models/{id}（都免费，0 token）。

        与 _test_chat 的区别：不发 chat/completions。
        适合「先看看服务商有哪些模型」的场景。
        """
        if getattr(self, "_chat_testing", False):
            return
        key = (self.chat_key.text() or "").strip()
        if not key:
            self._set_chat_status("✗ 请先填写聊天 Key", "err")
            return
        _cur = (self.chat_base.text() or "").strip()
        if not _cur:
            self._set_chat_status(
                "✗ 请先填写接口地址再测试（不自动探测服务商）", "err")
            return

        self._chat_testing = True
        self._chat_token = getattr(self, "_chat_token", 0) + 1
        token = self._chat_token
        self._chat_list_btn.setEnabled(False)
        self._chat_test_btn.setEnabled(False)
        self._set_chat_status("读取模型列表…（不验证，0 token）", "info")

        def stale():
            return getattr(self, "_chat_token", 0) != token

        def log2(m):
            self._settings_runtime['log']("[只列模型] " + str(m))

        def work():
            from petcore import vision as V
            try:
                base = _cur
                ok, models, err2 = V.list_models(base, key, timeout=PROBE_VISION)
                if stale():
                    return
                if not ok:
                    _why = str(err2 or "").strip()[:90]
                    self._cbus.test_done.emit(
                        stale, False,
                        _why or "取不到模型列表（检查接口地址和 Key）",
                        base, [], 0)
                    return

                EXCLUDE = ("embed", "rerank", "whisper", "tts", "asr", "audio",
                           "moderation", "dall", "flux", "video", "image",
                           "speech", "transcri")
                cand = [m for m in (models or [])
                        if not any(w in m.lower() for w in EXCLUDE)]
                try:
                    cand = V.filter_and_rank(cand, for_chat=True)
                except Exception:
                    pass

                if not cand:
                    self._cbus.test_done.emit(
                        stale, False, "服务商没返回可用的聊天模型",
                        base, [], 0)
                    return

                _show_max = self._settings_runtime.get('CHAT_META_SHOW_MAX', 8)
                ranked = cand[:_show_max]
                log2("共 %d 个候选，展示前 %d 个（未验证）：%s"
                     % (len(cand), len(ranked), ", ".join(ranked)))
                if stale():
                    return
                self._cbus.test_done.emit(
                    stale, True, "", base, ranked, len(ranked))
            except Exception as ex:
                self._cbus.test_done.emit(
                    stale, False, str(ex)[:80], "", [], None)

        import threading
        threading.Thread(target=work, daemon=True).start()

    def _test_chat(self):
        """点「测试」才识别：服务商/地址 + 可用模型（子线程，硬性总超时 30 秒）。

        流程分五段：前置检查 → 状态与定时器 → 线程主体（取列表 / 选模型 /
        并发验证 / 收尾）。
        """
        if getattr(self, "_chat_testing", False):
            return
        key = (self.chat_key.text() or "").strip()
        if not key:
            self._set_chat_status("✗ 请先填写聊天 Key", "err")
            return

        ctx = self._chat_test_begin()
        import threading
        threading.Thread(target=lambda: self._chat_test_work(ctx), daemon=True).start()

    def _chat_test_begin(self):
        """置测试态、起超时定时器。返回本次测试的上下文 dict。"""
        self._chat_testing = True
        self._chat_token = getattr(self, "_chat_token", 0) + 1
        token = self._chat_token
        # 记住用户当前选中的模型：测试只验证它一个（每个模型验证都要发一次
        # 真实 chat/completions 请求，遍历全部候选会烧掉十几次额度）
        keep_model = (self.chat_model.currentText() or "").strip()
        # 记开始时间，测完算耗时
        try:
            import time as _t
            self._chat_test_t0 = _t.time()
        except Exception:
            self._chat_test_t0 = 0
        self._chat_test_btn.setEnabled(False)
        self._chat_cancel_btn.show()
        self._set_chat_status("识别中…（正在取模型列表）", "info")

        # 硬性总超时：到点直接复位 UI 并提示，不等线程 join
        self._chat_deadline_timer = self._settings_runtime['QTimer'](self)
        self._chat_deadline_timer.setSingleShot(True)
        self._chat_deadline_timer.timeout.connect(
            lambda t=token: self._on_chat_timeout(t))
        self._chat_deadline_timer.start(30000)

        return {
            "token": token,
            "key": (self.chat_key.text() or "").strip(),
            "keep_model": keep_model,
        }

    def _chat_test_work(self, ctx):
        """线程主体：取模型列表 → 选模型 → 并发验证 → 报结果。"""
        import time as _t
        t0 = _t.time()
        token = ctx["token"]
        key = ctx["key"]
        keep_model = ctx["keep_model"]

        def stale():
            return getattr(self, "_chat_token", 0) != token

        def log2(m):
            self._settings_runtime['log']("[聊天识别] " + str(m))

        try:
            base = self._chat_test_resolve_base(stale)
            if base is None:
                return
            models = self._chat_test_fetch_models(base, key, stale)
            if models is None:
                return
            cand = self._chat_test_pick_model(models, keep_model, base, stale, log2)
            if cand is None:
                return
            found = self._chat_test_verify(base, key, cand, stale, t0, log2)
            if found is None:
                return
            self._cbus.test_done.emit(stale, True, "", base, list(found),
                                      len(cand))
        except Exception as ex:
            self._cbus.test_done.emit(stale, False, str(ex)[:80], "", [], None)

    def _chat_test_resolve_base(self, stale):
        """确认已填接口地址并报服务商。返回 base；None 表示已报错结束。"""
        from petcore import vision as V
        # 必须已填接口地址：不自动探测服务商（探测会连发多次请求，
        # 且容易撞到不认识的中转站）。让用户明确填好再测。
        _cur = (self.chat_base.text() or "").strip()
        if not _cur:
            self._cbus.test_done.emit(
                stale, False,
                "请先填写接口地址再测试（不自动探测服务商）",
                "", [], 0)
            return None
        base = _cur
        provider = V._provider_name(_cur)
        self._settings_runtime['log']("[聊天识别] 使用已填地址：%s（服务商：%s）"
                                      % (_cur, provider or "未知"))
        if stale():
            return None
        self._cbus.base_found.emit(base, provider, stale)
        return base

    def _chat_test_fetch_models(self, base, key, stale):
        """取模型列表。返回 list；None 表示已报错结束。"""
        import time as _t
        from petcore import vision as V
        ok, models, err2 = V.list_models(base, key, timeout=PROBE_VISION)
        if stale():
            return None
        if not ok:
            # 取模型列表失败 → 把真实原因报出去。
            # 原来只写 models = []，下游会显示「没有可验证的对话模型」，
            # 把「连不上 / Key 无效」这种真实原因吞掉，用户无法判断。
            _why = str(err2 or "").strip()
            # 截短，避免把整段异常栈塞进状态行
            if len(_why) > 90:
                _why = _why[:88] + "…"
            self._cbus.test_done.emit(
                stale, False,
                _why or "取不到模型列表（检查接口地址和 Key）",
                base, [], 0)
            return None
        return models or []

    def _chat_test_pick_model(self, models, keep_model, base, stale, log2):
        """过滤 + 排序 + 锁定用户选中的那一个。返回 [keep_model]；None 表示已报错。"""
        from petcore import vision as V
        EXCLUDE = ("embed", "rerank", "whisper", "tts", "asr", "audio",
                   "moderation", "dall", "flux", "video", "image",
                   "speech", "transcri")
        cand = [m for m in models
                if not any(w in m.lower() for w in EXCLUDE)]
        try:
            # for_chat=True：保留纯文本 GLM（glm-4.7/5.3 等），
            # 它们才是最适合聊天的。视觉场景才需要剔除。
            cand = V.filter_and_rank(cand, for_chat=True)
        except Exception as ex:
            self._settings_runtime['log']("[聊天识别] 排序失败: %s: %s"
                % (type(ex).__name__, ex), self._settings_runtime['logging'].WARNING)

        # 测试只验证用户已选中的那一个（省额度）：每个验证都要发一次
        # 真实 chat/completions。未选中就直接提示，不自动挑、不遍历。
        if not keep_model:
            self._cbus.test_done.emit(
                stale, False,
                "请先在「模型」下拉里选中一个再测试"
                "（不自动挑选，避免消耗额度）",
                base, [], 0)
            return None
        if cand and keep_model not in cand:
            self._cbus.test_done.emit(
                stale, False,
                "选中的模型 %s 不在服务商返回的列表里，无法验证"
                "（可用：%s）" % (keep_model, ", ".join(cand[:5])),
                base, [], 0)
            return None
        log2("只验证选中的模型：%s（跳过其余候选）" % keep_model)
        self._cbus.progress.emit(1, stale)
        return [keep_model]

    def _chat_test_verify(self, base, key, cand, stale, t0, log2):
        """并发验证候选模型。返回 found 列表；None 表示被取消。"""
        import threading as _th
        import time as _t
        found = []
        lock = _th.Lock()
        q = list(cand)
        qi = [0]

        def worker():
            while True:
                with lock:
                    if qi[0] >= len(q):
                        return
                    m = q[qi[0]]
                    qi[0] += 1
                if stale() or _t.time() - t0 > 60:
                    return
                if self._chat_probe_model(base, key, m, stale, log2):
                    with lock:
                        if m not in found:
                            found.append(m)
                    if not stale():
                        self._cbus.model_found.emit(m, stale)

        # 线程数按候选数决定：只测 1-2 个模型时开 4 个线程纯属空转
        _n_worker = max(1, min(len(q), 4))
        ths = [_th.Thread(target=worker, daemon=True) for _ in range(_n_worker)]
        for th in ths:
            th.start()
        for th in ths:
            th.join()
        if stale():
            return None
        return found

    def _chat_probe_model(self, base, key, m, stale, log2):
        """探一个模型是否真的可用。返回 True 表示可用。"""
        import requests as _rq
        from petcore.consts import vision_join
        try:
            r = _rq.post(
                vision_join(base, "chat/completions"),
                headers={"Authorization": "Bearer " + key,
                         "Content-Type": "application/json"},
                json={"model": m,
                      "messages": [{"role": "user", "content": "ok"}],
                      "max_tokens": 16},
                timeout=CHAT_PROBE)
            if r.status_code != 200:
                return False
            # 不能只看 200 —— thinking 模型会把 16 个 token
            # 全花在思考上，content 返回空串但 HTTP 仍是 200。
            # 实测（智谱）：
            #   glm-4.7        content='ok'  completion=13
            #   glm-5.3-flash  content=''    completion=16  ← 空
            #   glm-4.6v       content=''    completion=16  ← 空
            # 这种模型选了也用不了，不该判为「可用」。
            try:
                _d = r.json()
                _msg = ((_d.get("choices") or [{}])[0]
                        .get("message") or {})
                _txt = (_msg.get("content") or "").strip()
                _reason = (_msg.get("reasoning_content")
                           or _msg.get("reasoning") or "")
                if not _txt:
                    # content 空：要么被思考吃光，要么真不产出
                    log2("跳过 %s：返回空内容（%s）" % (
                        m,
                        "思考占满 max_tokens"
                        if str(_reason).strip()
                        else "无 content"))
                    return False
            except Exception:
                # 解析不了就按旧逻辑当可用
                pass
            return True
        except Exception:
            return False

    def _on_chat_timeout(self, token):
        """硬性总超时：保留已找到的模型，提示验证被中断。"""
        if getattr(self, "_chat_token", 0) != token:
            return
        found = [self.chat_model.itemText(i) for i in range(self.chat_model.count())]
        found = [m for m in found if m]
        self._reset_chat_test_ui()
        if found:
            self._set_chat_status(
                "⚠ 已找到 %d 个，验证被超时中断" % len(found), "err")
            # 已找到的保留在下拉框，并保存
            try:
                self._save_chat_cfg()
            except Exception as ex:
                self._settings_runtime['log']("[聊天识别] 超时后保存失败: %s: %s"
                    % (type(ex).__name__, ex), self._settings_runtime['logging'].WARNING)
        else:
            self._set_chat_status("✗ 识别超时（30 秒），未找到可用模型", "err")
        self._settings_runtime['log']("[聊天识别] 硬性总超时，保留 %d 个已找到的模型" % len(found))

    def _on_chat_base_found(self, base, provider, stale):
        if stale():
            return
        self.chat_base.setText(base)
        self._set_chat_status("识别中…（服务商：%s，正在取模型列表）" % provider, "info")
        # 取列表完成 → 验证阶段重新计 30 秒
        try:
            self._chat_deadline_timer.start(30000)
        except Exception as ex:
            self._settings_runtime['log']("[聊天识别] 重启超时定时器失败: %s: %s"
                % (type(ex).__name__, ex), self._settings_runtime['logging'].WARNING)

    def _on_chat_model_found(self, model, stale):
        if stale():
            return
        if self.chat_model.findText(model) < 0:
            self.chat_model.blockSignals(True)
            self.chat_model.addItem(model)
            self.chat_model.blockSignals(False)
        self._set_chat_status("识别中…（已验证 %d 个）" % self.chat_model.count(), "info")

    def _on_chat_progress(self, n, stale):
        if stale():
            return
        self._set_chat_status("识别中…（正在验证 %d 个候选模型）" % n, "info")

    def _show_last_check(self):
        """显示上次校验结果（Browser-Limit #38：存下来给下次看）。

        没有记录就不显示，不占空间。
        """
        try:
            from petcore import check_state as _CS
            key = (self.chat_key.text() or "").strip()
            rec = _CS.get(self._settings_runtime['APP_DIR'], "chat", key)
            line = _CS.summary_line(rec) if rec else ""
            if not line:
                return
            # 用 info 色显示，不覆盖「当前：…」那行
            lab = getattr(self, "_chat_last_check", None)
            if lab is None:
                # 必须给 parent：无父控件的 QLabel 是顶层窗口，
                # setVisible(True) 后会以带标题栏的迷你窗口弹到桌面上。
                lab = self._settings_runtime['QLabel']("")
                lab.setStyleSheet(ui_style.HINT)
                lab.setWordWrap(True)
                lab.hide()
                self._chat_last_check = lab
                try:
                    # _ChatModelGroup 只有 body_layout（没有 body_add）；
                    # 原先这里调 body_add 一直失败被吞，标签就一直是
                    # 无 parent 的游离窗口，每次打开设置都会弹出来。
                    self._chat_section.body_layout.addWidget(lab)
                except Exception:
                    self._chat_last_check = None
                    return
            lab.setText(line)
            lab.setVisible(True)
        except Exception:
            pass

    def _on_chat_test_done(self, stale, ok, err, base, found, total=None):
        if stale():
            return
        self._chat_testing = False
        self._chat_test_btn.setEnabled(True)
        self._chat_cancel_btn.hide()
        # 记录校验结果（成功/失败都记），供下次打开设置时显示
        try:
            from petcore import check_state as _CS
            _elapsed = 0
            _t0 = getattr(self, "_chat_test_t0", 0)
            if _t0:
                import time as _t
                _elapsed = int((_t.time() - _t0) * 1000)
            _CS.record(
                self._settings_runtime['APP_DIR'], "chat",
                (self.chat_key.text() or "").strip(),
                bool(ok and found), _elapsed,
                len(found or []), err or "")
        except Exception:
            pass
        # 刷新「上次校验」那一行
        try:
            self._show_last_check()
        except Exception:
            pass
        if not ok:
            # 测试失败 → 清空旧列表（旧模型不代表这个 Key 能用）
            try:
                self._chat_filling = True
                self.chat_model.blockSignals(True)
                self.chat_model.clear()
                self.chat_model.setCurrentText("")
                self.chat_model.blockSignals(False)
                self._chat_filling = False
            except Exception:
                pass
            self._set_chat_status("✗ " + (err or "识别失败"), "err")
            return
        n = len(found or [])
        if n == 0:
            try:
                self._chat_filling = True
                self.chat_model.blockSignals(True)
                self.chat_model.clear()
                self.chat_model.setCurrentText("")
                self.chat_model.blockSignals(False)
                self._chat_filling = False
            except Exception:
                pass
            self._set_chat_status("✗ 没有可用的对话模型", "err")
            return
        # 排序后填入
        try:
            from petcore.vision import filter_and_rank
            ranked = filter_and_rank(list(found))
        except Exception:
            ranked = list(found)
        if len(ranked) != n:
            ranked = list(found)
        # 填入新列表：不保留旧选中（旧模型可能不属于这个 Key）
        self._chat_filling = True
        self.chat_model.blockSignals(True)
        self.chat_model.clear()
        for m in ranked:
            self.chat_model.addItem(m)
        self.chat_model.setCurrentIndex(0)      # 默认选排序第一个
        self.chat_model.blockSignals(False)
        self._chat_filling = False
        if base:
            self.chat_base.setText(base)
        chosen = (self.chat_model.currentText() or "").strip()
        self._set_chat_status("✓ 找到 %d 个可用模型，已选 %s" % (n, chosen), "ok")
        self._save_chat_cfg()
        self._settings_runtime['log']("[聊天识别] 完成：%d 个可用，已选 %s" % (n, chosen))

    def _set_max_tokens(self, value):
        v = max(self._settings_runtime['MAX_TOKENS_MIN'], min(self._settings_runtime['MAX_TOKENS_MAX'], int(value)))
        self.app.cfg["max_tokens"] = v
        self.app.save_cfg()
        self._refresh_chat_hint()

    def _refresh_chat_hint(self):
        """聊天页已无提示行，保留空方法供旧调用点使用。"""
