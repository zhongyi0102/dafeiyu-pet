# -*- coding: utf-8 -*-
"""chat_service_mgr.py — 聊天多服务与多 Key 管理模块（从 settings/chat.py 拆出）。"""
from petcore import ui_style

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

