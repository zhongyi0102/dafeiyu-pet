# -*- coding: utf-8 -*-
"""现有SettingsWindow领域方法；配置/窗口/运行状态仍由宿主持有。

原模块全局通过宿主引用读取，保留主题更新与测试替换入口；不反向导入宿主。
"""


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
        self._title(lay, "聊天", "选模型、写人设、配视觉。人设决定说话风格。四组可点标题展开。")

        # ================= ① 聊天模型（默认展开）=================
        self._chat_section = self._settings_runtime['_ChatModelGroup'](app=self.app)
        _body = self._chat_section.body_layout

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

        # 按钮：保存 / 测试 / 取消 / 清空
        _cbtn = self._settings_runtime['QHBoxLayout']()
        _cbtn.addSpacing(22)
        self._chat_save_btn = self._settings_runtime['QPushButton']("保存")
        self._chat_save_btn.clicked.connect(self._save_chat_cfg)
        _cbtn.addWidget(self._chat_save_btn)
        self._chat_test_btn = self._settings_runtime['QPushButton']("测试")
        self._chat_test_btn.setToolTip("识别服务商并验证可用的聊天模型")
        self._chat_test_btn.clicked.connect(self._test_chat)
        _cbtn.addWidget(self._chat_test_btn)
        self._chat_cancel_btn = self._settings_runtime['QPushButton']("取消")
        self._chat_cancel_btn.clicked.connect(self._cancel_chat_test)
        self._chat_cancel_btn.hide()
        _cbtn.addWidget(self._chat_cancel_btn)
        self._chat_clear_btn = self._settings_runtime['QPushButton']("清空")
        self._chat_clear_btn.setToolTip("清掉 Key、地址、模型")
        self._chat_clear_btn.clicked.connect(self._clear_chat_cfg)
        _cbtn.addWidget(self._chat_clear_btn)
        _cbtn.addStretch(1)
        _body.addLayout(_cbtn)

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

        # ---- 余额（原「余额」页迁入，一行）----
        _bsep = self._settings_runtime['QFrame']()
        _bsep.setFrameShape(self._settings_runtime['QFrame'].Shape.HLine)
        _body.addWidget(_bsep)
        _brow = self._settings_runtime['QHBoxLayout']()
        _brow.setSpacing(6)
        _brow.addWidget(self._settings_runtime['QLabel']("余额"))
        bc = self.app._balance_cfg()
        self._balance_provider_box = self._settings_runtime['QComboBox']()
        self._balance_provider_box.setMinimumHeight(26)
        for _txt, _val in (("两家同时查", "auto"),
                           ("只查 DeepSeek", "deepseek"),
                           ("只查智谱", "zhipu")):
            self._balance_provider_box.addItem(_txt, _val)
        for _i in range(self._balance_provider_box.count()):
            if self._balance_provider_box.itemData(_i) == bc.get("provider", "auto"):
                self._balance_provider_box.setCurrentIndex(_i)
                break
        self._balance_provider_box.currentIndexChanged.connect(
            lambda _i: self._set_balance_provider(
                self._balance_provider_box.currentData()))
        _brow.addWidget(self._balance_provider_box)
        self._balance_btn = self._settings_runtime['QPushButton']("立即查询")
        self._balance_btn.setFixedWidth(84)
        self._balance_btn.clicked.connect(self._on_balance_click)
        _brow.addWidget(self._balance_btn)
        self._balance_result = self._settings_runtime['QLabel']("")
        self._balance_result.setStyleSheet("color:#8a8f9c;font-size:11px;")
        _brow.addWidget(self._balance_result, 1)
        _body.addLayout(_brow)

        lay.addWidget(self._chat_section)

        # 长期记忆入口已移到聊天窗口的「设置」菜单
        # ================= ④ 看屏幕 / 视觉（默认折叠）=================
        self._vision_section = self._settings_runtime['_VisionGroup'](app=self.app)
        self._build_vision_into(self._vision_section.body_layout)
        lay.addWidget(self._vision_section)

        lay.addStretch(1)
        self._refresh_chat_hint()
        self._refresh_vision_summary()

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
        """三项一起写入配置。"""
        key = (self.chat_key.text() or "").strip()
        base = (self.chat_base.text() or "").strip()
        model = (self.chat_model.currentText() or "").strip()
        self.app.cfg["ds_api_key"] = key[:300]
        self.app.cfg["chat_base"] = base[:300]
        self.app.cfg["chat_model"] = model[:300]
        self.app.save_cfg()
        self._set_chat_status("✓ 已保存", "ok")
        self._settings_runtime['log']("[聊天] 已保存 Key/地址/模型")

    def _clear_chat_cfg(self):
        """清空三项。"""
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
            self._chat_cancel_btn.hide()
        except Exception as ex:
            self._settings_runtime['log']("[设置] 复位聊天识别 UI 失败: %s: %s"
                % (type(ex).__name__, ex), self._settings_runtime['logging'].WARNING)

    def _cancel_chat_test(self):
        """取消聊天识别：立刻复位，旧线程结果会被丢弃。"""
        self._reset_chat_test_ui()
        self._set_chat_status("已取消识别", "info")

    def _test_chat(self):
        """点「测试」才识别：服务商/地址 + 可用模型（子线程，硬性总超时 60 秒）。"""
        if getattr(self, "_chat_testing", False):
            return
        key = (self.chat_key.text() or "").strip()
        if not key:
            self._set_chat_status("✗ 请先填写聊天 Key", "err")
            return
        self._chat_testing = True
        self._chat_token = getattr(self, "_chat_token", 0) + 1
        token = self._chat_token
        self._chat_test_btn.setEnabled(False)
        self._chat_cancel_btn.show()
        self._set_chat_status("识别中…（正在探测服务商）", "info")

        def stale():
            return getattr(self, "_chat_token", 0) != token

        # 硬性总超时：到点直接复位 UI 并提示，不等线程 join
        self._chat_deadline_timer = self._settings_runtime['QTimer'](self)
        self._chat_deadline_timer.setSingleShot(True)
        self._chat_deadline_timer.timeout.connect(
            lambda t=token: self._on_chat_timeout(t))
        self._chat_deadline_timer.start(60000)

        def log2(m):
            self._settings_runtime['log']("[聊天识别] " + str(m))

        def work():
            import time as _t
            t0 = _t.time()
            from petcore import vision as V
            try:
                # 用户已填地址 -> 直接用，跳过服务商探测（支持中转站）
                _cur = (self.chat_base.text() or "").strip()
                if _cur:
                    base = _cur
                    provider = V._provider_name(_cur)
                    err = ""
                    log2("使用已填地址：%s（服务商：%s，跳过探测）"
                         % (_cur, provider or "未知"))
                else:
                    base, provider, err = V.detect_provider(key, log=log2)
                if stale():
                    return
                if not base:
                    self._cbus.test_done.emit(stale, False, err or "无法识别服务商",
                                              "", [], None)
                    return
                self._cbus.base_found.emit(base, provider, stale)
                if _t.time() - t0 > 60 or stale():
                    return
                ok, models, err2 = V.list_models(base, key, timeout=4)
                if stale():
                    return
                if not ok:
                    models = []
                EXCLUDE = ("embed", "rerank", "whisper", "tts", "asr", "audio",
                           "moderation", "dall", "flux", "video", "image",
                           "speech", "transcri")
                cand = [m for m in (models or [])
                        if not any(w in m.lower() for w in EXCLUDE)]
                try:
                    cand = V.filter_and_rank(cand)
                except Exception as ex:
                    self._settings_runtime['log']("[聊天识别] 排序失败: %s: %s"
                        % (type(ex).__name__, ex), self._settings_runtime['logging'].WARNING)
                cand = cand[:12]
                if not cand:
                    self._cbus.test_done.emit(stale, False,
                                              "没有可验证的对话模型", base, [], 0)
                    return
                self._cbus.progress.emit(len(cand), stale)

                found = []
                lock = __import__("threading").Lock()
                q = list(cand)
                qi = [0]

                def worker():
                    import requests as _rq
                    from petcore.consts import vision_join
                    while True:
                        with lock:
                            if qi[0] >= len(q):
                                return
                            m = q[qi[0]]
                            qi[0] += 1
                        if stale() or _t.time() - t0 > 60:
                            return
                        try:
                            r = _rq.post(
                                vision_join(base, "chat/completions"),
                                headers={"Authorization": "Bearer " + key,
                                         "Content-Type": "application/json"},
                                json={"model": m,
                                      "messages": [{"role": "user",
                                                    "content": "回复 ok"}],
                                      "max_tokens": 16},
                                timeout=40)
                            if r.status_code == 200:
                                with lock:
                                    if m not in found:
                                        found.append(m)
                                if not stale():
                                    self._cbus.model_found.emit(m, stale)
                        except Exception:
                            continue

                import threading as _th
                ths = [_th.Thread(target=worker, daemon=True) for _ in range(4)]
                for th in ths:
                    th.start()
                for th in ths:
                    th.join()
                if stale():
                    return
                self._cbus.test_done.emit(stale, True, "", base, list(found),
                                          len(cand))
            except Exception as ex:
                self._cbus.test_done.emit(stale, False, str(ex)[:80], "", [], None)

        import threading
        threading.Thread(target=work, daemon=True).start()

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
            self._set_chat_status("✗ 识别超时（60 秒），未找到可用模型", "err")
        self._settings_runtime['log']("[聊天识别] 硬性总超时，保留 %d 个已找到的模型" % len(found))

    def _on_chat_base_found(self, base, provider, stale):
        if stale():
            return
        self.chat_base.setText(base)
        self._set_chat_status("识别中…（服务商：%s，正在取模型列表）" % provider, "info")
        # 探测完成 → 验证阶段重新计 60 秒
        try:
            self._chat_deadline_timer.start(60000)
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

    def _on_chat_test_done(self, stale, ok, err, base, found, total=None):
        if stale():
            return
        self._chat_testing = False
        self._chat_test_btn.setEnabled(True)
        self._chat_cancel_btn.hide()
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
