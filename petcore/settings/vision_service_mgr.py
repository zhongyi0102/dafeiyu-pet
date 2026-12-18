# -*- coding: utf-8 -*-
"""vision_service_mgr.py — 视觉多服务与多 Key 管理模块（从 settings/vision.py 拆出）。"""
from petcore import ui_style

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
    self._vs_hint.setStyleSheet(ui_style.hint_qss(22))
    lay.addWidget(self._vs_hint)

    self._vs_refresh(services, active_id)

def _vs_refresh(self, services=None, active_id=None):
    """刷新服务下拉与摘要。"""
    try:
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
            self._settings_runtime['VS'].active_service(services, active_id)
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

