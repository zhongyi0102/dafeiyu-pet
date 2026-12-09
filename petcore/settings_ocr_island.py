# -*- coding: utf-8 -*-
"""设置窗口 —— 本地取字与灵动岛页（从 settings_services.py 拆出）。"""


class OcrIslandSettingsPage:

    def _build_local_ocr_page(self, lay):
        R = self._settings_runtime
        self._title(lay, "本地取字", "原 F2 截图取字工具，与看看屏幕独立；保留 Tkinter 框选与结果窗口。")
        service = self.app._ocr_service
        c_main = self._card(lay, "基础开关")
        row_w = R['SettingToggleRow'](
            "启用本地取字",
            checked=service.enabled,
            desc="开启后按快捷键即可框选截图取字；关闭后停止取字服务并释放热键。")
        self._ocr_enabled = row_w.switch
        self._ocr_enabled.setAccessibleName("启用本地取字")
        self._ocr_enabled.toggled.connect(self._set_ocr_enabled)
        self._add_setting_row(c_main, row_w)
        self._ocr_capture_btn = None

        c_key = self._card(lay, "快捷键")
        hk_ctrl = R['QWidget']()
        hk_lay = R['QHBoxLayout'](hk_ctrl)
        hk_lay.setContentsMargins(0, 0, 0, 0)
        hk_lay.setSpacing(6)
        self._ocr_hotkey_edit = R['QLineEdit'](service.config()["hotkey"].upper())
        self._ocr_hotkey_edit.setAccessibleName("取字快捷键")
        self._ocr_hotkey_edit.setPlaceholderText("F2 或 Ctrl+Shift+O")
        self._ocr_hotkey_edit.setFixedWidth(150)
        hk_lay.addWidget(self._ocr_hotkey_edit)
        self._ocr_hotkey_save = R['QPushButton']("保存")
        self._ocr_hotkey_save.setProperty("btnRole", "primary")
        self._ocr_hotkey_save.setFixedWidth(68)
        self._ocr_hotkey_save.clicked.connect(self._save_ocr_hotkey)
        self._ocr_hotkey_edit.returnPressed.connect(self._save_ocr_hotkey)
        hk_lay.addWidget(self._ocr_hotkey_save)
        hk_row = R['SettingControlRow'](
            "取字快捷键", control=hk_ctrl,
            desc="开启后按快捷键取字；Ctrl+F2 退出并关闭取字开关")
        self._add_setting_row(c_key, hk_row)
        self._ocr_hotkey_status = self._sub_hint(service.status)
        self._ocr_hotkey_status.setContentsMargins(10, 2, 4, 2)
        c_key.addWidget(self._ocr_hotkey_status)
        service.hotkey_result.connect(self._ocr_hotkey_done)
        service.status_changed.connect(self._refresh_ocr_status)
        self._refresh_ocr_status(service.status)
        lay.addStretch(1)

    def _set_ocr_enabled(self, enabled):
        service = self.app._ocr_service
        service.set_enabled(enabled)
        self._refresh_ocr_status(service.status)

    def _refresh_ocr_status(self, text):
        service = self.app._ocr_service
        self._ocr_enabled.blockSignals(True)
        self._ocr_enabled.setChecked(service.enabled)
        self._ocr_enabled.blockSignals(False)
        self._ocr_hotkey_status.setText(text)
        btn = getattr(self, "_ocr_capture_btn", None)
        if btn is not None:
            label = "重新取字" if service.retryable else "开始取字"
            btn.setText(label)
            btn.setEnabled(service.enabled and not service.busy)
            btn.setToolTip(text if service.busy or not service.enabled else "重新框选，不重复使用上次截图")
            btn.setAccessibleName(label + "：本地截图取字")

    def _build_island_page(self, lay):
        """灵动岛设置页。

        按职责分五段，控件创建顺序与拆分前逐行一致：
          ① _build_island_switch   启用开关 + 打开按钮 + 说明
          ② _build_island_display  主题 / 停靠 / 屏 / 大小 / 位置
          ③ _build_island_avoid    避让开关 + 应用列表 + 三个按钮
          ④ _build_island_status   状态行 + 首次刷新
          ⑤ _bind_island_signals   全部信号接线
        """
        self._title(lay, "灵动岛", "由桌宠控制的屏幕边缘信息入口，不增加独立 EXE。")
        self._build_island_switch(self._card(lay, "基础开关"))
        self._build_island_display(self._card(lay, "显示与位置"))
        c_avoid = self._card(lay, "应用避让")
        self._build_island_avoid(c_avoid)
        self._build_island_status(c_avoid)
        self._bind_island_signals()
        lay.addStretch(1)

    def _build_island_switch(self, lay):
        """① 启用开关（开启即显示灵动岛，关闭后提醒回到原宠物气泡）。"""
        R = self._settings_runtime
        row_w = R['SettingToggleRow'](
            "启用灵动岛",
            checked=self.app._island.state.data["enabled"],
            desc="短按胶囊展开/收起，长按半秒后沿边拖动；关闭后提醒回到原宠物气泡。")
        self._island_enabled = row_w.switch
        self._island_enabled.setAccessibleName("启用灵动岛")
        self._island_enabled.toggled.connect(self._set_island_enabled)
        self._add_setting_row(lay, row_w)

    def _build_island_display(self, lay):
        """② 显示设置：主题 / 停靠位置 / 显示屏 / 岛体大小 / 水平位置。"""
        display_form = self._settings_runtime['QFormLayout']()
        display_form.setFieldGrowthPolicy(self._settings_runtime['QFormLayout'].FieldGrowthPolicy.AllNonFixedFieldsGrow)
        from petcore.island_theme import THEMES
        self._island_theme = self._settings_runtime['QComboBox']()
        for key, theme in THEMES.items():
            self._island_theme.addItem(theme.name, key)
        self._island_theme.setAccessibleName("灵动岛主题")
        self._island_theme.setToolTip("只影响灵动岛；保存成功立即生效，重启后保留。")
        display_form.addRow("主题", self._island_theme)
        self._island_dock = self._settings_runtime['QComboBox']()
        for label, value in (("顶部", "top"), ("左侧", "left"), ("右侧", "right")):
            self._island_dock.addItem(label, value)
        self._island_dock.setAccessibleName("灵动岛停靠位置")
        display_form.addRow("停靠位置", self._island_dock)
        self._island_screen = self._settings_runtime['QComboBox']()
        self._island_screen.setAccessibleName("灵动岛显示屏")
        self._island_screen.setSizeAdjustPolicy(self._settings_runtime['QComboBox'].SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._island_screen.setMinimumContentsLength(12)
        display_form.addRow("显示屏", self._island_screen)
        self._island_size = self._settings_runtime['QSpinBox']()
        self._island_size.setRange(80, 140)
        self._island_size.setSingleStep(5)
        self._island_size.setSuffix("%")
        self._island_size.setKeyboardTracking(False)
        self._island_size.setAccessibleName("灵动岛大小百分比")
        display_form.addRow("岛体大小", self._island_size)
        display_form.addRow(*self._build_island_position_row())
        lay.addLayout(display_form)
        self._island_display_hint = self._sub_hint("")
        lay.addWidget(self._island_display_hint)
        self._build_island_reset_row(lay)
        lay.addWidget(self._sub_hint("桌面上短按胶囊/标题展开或收起，长按半秒后沿边拖动，松手保存位置。顶部左右、侧边上下移动；这里仍可精细调整。"))
        lay.addWidget(self._sub_hint("侧边收起为竖胶囊，展开仍使用横向功能面板。大小只影响岛体，不改变设置窗口或宠物大小。"))

    def _build_island_position_row(self):
        """水平位置行：← 滑块 → 居中值。返回 (label, row) 供 addRow 用。"""
        position_row = self._settings_runtime['QHBoxLayout']()
        self._island_position_label = self._settings_runtime['QLabel']("水平位置")
        self._island_less = self._settings_runtime['QPushButton']("←")
        self._island_more = self._settings_runtime['QPushButton']("→")
        self._island_offset = self._settings_runtime['QSlider'](self._settings_runtime['Qt'].Orientation.Horizontal)
        self._island_offset.setRange(-100, 100)
        self._island_offset.setSingleStep(5)
        self._island_offset.setPageStep(10)
        self._island_position_label.setBuddy(self._island_offset)
        self._island_position_value = self._settings_runtime['QLabel']("居中")
        position_row.addWidget(self._island_less)
        position_row.addWidget(self._island_offset, 1)
        position_row.addWidget(self._island_more)
        position_row.addWidget(self._island_position_value)
        return self._island_position_label, position_row

    def _build_island_reset_row(self, lay):
        """恢复居中 / 恢复100% 两个按钮。"""
        reset_row = self._settings_runtime['QHBoxLayout']()
        center = self._settings_runtime['QPushButton']("恢复居中")
        center.clicked.connect(lambda _=False: self._save_island_display({"offset": 0}))
        size_default = self._settings_runtime['QPushButton']("恢复100%")
        size_default.clicked.connect(lambda _=False: self._save_island_display({"size": 100}))
        reset_row.addWidget(center)
        reset_row.addWidget(size_default)
        reset_row.addStretch(1)
        lay.addLayout(reset_row)

    def _build_island_avoid(self, lay):
        """③ 避让：开关 + 应用列表 + 选择运行中/选择EXE/移除 三个按钮 + 说明。"""
        self._island_avoid_enabled = self._settings_runtime['QCheckBox']("指定应用遮挡时，收成贴边细线")
        self._island_avoid_enabled.setAccessibleName("灵动岛指定应用自动避让")
        lay.addWidget(self._island_avoid_enabled)
        self._island_avoid_list = self._settings_runtime['QListWidget']()
        self._island_avoid_list.setAccessibleName("灵动岛避让应用列表，按完整 EXE 路径匹配")
        self._island_avoid_list.setMinimumHeight(80)
        self._island_avoid_list.setMaximumHeight(112)
        lay.addWidget(self._island_avoid_list)
        avoidance_row = self._settings_runtime['QHBoxLayout']()
        self._island_avoid_running = self._settings_runtime['QPushButton']("选择运行中的应用")
        self._island_avoid_file = self._settings_runtime['QPushButton']("选择 EXE")
        self._island_avoid_remove = self._settings_runtime['QPushButton']("移除选中项")
        for button in (self._island_avoid_running, self._island_avoid_file, self._island_avoid_remove):
            button.setAccessibleName(button.text())
            avoidance_row.addWidget(button)
        avoidance_row.addStretch(1)
        lay.addLayout(avoidance_row)
        lay.addWidget(self._sub_hint("仅当前台应用遮住岛的收起位置时避让；切换或移开后恢复，点击细线可临时展开。提醒已显示时先保留面板，细线不算提醒送达。"))

    def _build_island_status(self, lay):
        """④ 状态行 + 首次刷新。"""
        self._island_status = self._sub_hint("")
        lay.addWidget(self._island_status)
        self._refresh_island_controls()

    def _bind_island_signals(self):
        """⑤ 全部信号接线：显示项、位置按钮、避让项、外部 display_changed。"""
        self._island_theme.currentIndexChanged.connect(self._save_island_theme)
        self._island_dock.currentIndexChanged.connect(lambda _index: self._save_island_display(
            {"dock": self._island_dock.currentData(), "offset": 0}))
        self._island_screen.currentIndexChanged.connect(self._save_island_screen)
        self._island_size.valueChanged.connect(lambda value: self._save_island_display({"size": value}))
        self._island_offset.valueChanged.connect(self._island_offset_changed)
        self._island_offset.sliderReleased.connect(lambda: self._save_island_display({"offset": self._island_offset.value()}))
        self._island_less.clicked.connect(lambda _=False: self._save_island_display(
            {"offset": max(-100, self._island_offset.value() - 5)}))
        self._island_more.clicked.connect(lambda _=False: self._save_island_display(
            {"offset": min(100, self._island_offset.value() + 5)}))
        self.app._island.signals.display_changed.connect(self._refresh_island_controls)
        self._island_avoid_enabled.toggled.connect(lambda value: self._save_island_avoidance({"enabled": value}))
        self._island_avoid_running.clicked.connect(self._choose_island_running_app)
        self._island_avoid_file.clicked.connect(self._choose_island_app_file)
        self._island_avoid_remove.clicked.connect(self._remove_island_avoid_app)
        self._island_avoid_list.itemSelectionChanged.connect(self._update_island_avoid_remove)

    def _refresh_island_controls(self, message=None):
        if not hasattr(self, "_island_enabled"):
            return
        enabled = self.app._island.state.data["enabled"]
        self._island_enabled.blockSignals(True)
        self._island_enabled.setChecked(enabled)
        self._island_enabled.blockSignals(False)
        options = self.app._island.state.data["display"]
        for widget, value in ((self._island_theme, self.app._island.state.data["theme"]),
                              (self._island_dock, options["dock"]),
                              (self._island_size, options["size"]),
                              (self._island_offset, options["offset"])):
            widget.blockSignals(True)
            widget.setCurrentIndex(widget.findData(value)) if isinstance(widget, self._settings_runtime['QComboBox']) else widget.setValue(value)
            widget.blockSignals(False)
        choices = self.app._island.screen_choices()
        entries = [("跟随宠物所在屏幕", ["pet", ""]), ("跟随主屏", ["primary", ""])]
        entries += [(label, ["fixed", identity]) for identity, label in choices]
        missing = options["screen_mode"] == "fixed" and options["screen_id"] not in {identity for identity, _ in choices}
        if missing:
            entries.append(("所选显示器未连接", ["fixed", options["screen_id"]]))
        wanted = [options["screen_mode"], options["screen_id"] if options["screen_mode"] == "fixed" else ""]
        self._island_screen.blockSignals(True)
        self._island_screen.clear()
        for label, value in entries:
            self._island_screen.addItem(label, value)
        self._island_screen.setCurrentIndex(self._island_screen.findData(wanted))
        self._island_screen.blockSignals(False)
        side = options["dock"] != "top"
        self._island_position_label.setText("上下位置" if side else "水平位置")
        self._island_offset.setAccessibleName("灵动岛上下位置" if side else "灵动岛水平位置")
        self._island_less.setText("↑" if side else "←")
        self._island_more.setText("↓" if side else "→")
        self._island_less.setAccessibleName("向上微调" if side else "向左微调")
        self._island_more.setAccessibleName("向下微调" if side else "向右微调")
        self._island_less.setEnabled(options["offset"] > -100)
        self._island_more.setEnabled(options["offset"] < 100)
        self._update_island_position_text(options["offset"])
        self._island_display_hint.setText("所选显示器断开，暂时显示在主屏；重新连接后自动恢复。" if missing else
                                         "位置按可移动范围保存；换屏或调整大小后保持相对位置，展开面板不会越出工作区。")
        avoidance = self.app._island.state.data["avoidance"]
        self._island_avoid_enabled.blockSignals(True)
        self._island_avoid_enabled.setChecked(avoidance["enabled"])
        self._island_avoid_enabled.blockSignals(False)
        import ntpath
        selected = self._island_avoid_list.currentItem()
        selected_path = selected.data(self._settings_runtime['Qt'].ItemDataRole.UserRole) if selected else None
        self._island_avoid_list.clear()
        for path in avoidance["apps"]:
            item = self._settings_runtime['QListWidgetItem'](ntpath.basename(path))
            item.setData(self._settings_runtime['Qt'].ItemDataRole.UserRole, path)
            item.setData(self._settings_runtime['Qt'].ItemDataRole.AccessibleTextRole, path)
            item.setToolTip(path)
            self._island_avoid_list.addItem(item)
            if path == selected_path:
                self._island_avoid_list.setCurrentItem(item)
        self._update_island_avoid_remove()
        self._island_status.setText(message or ("已启用；全屏、锁屏或截图时可能暂时隐藏。" if enabled
                                                else "已关闭；原提醒功能仍保留。"))

    def _save_island_display(self, changes):
        saved = self.app._island.set_display_options(changes)
        self._refresh_island_controls("显示设置已保存。" if saved else "显示设置保存失败，未改变；请重试。")

    def _save_island_theme(self, _index):
        saved = self.app._island.set_theme(self._island_theme.currentData())
        self._refresh_island_controls("主题已保存。" if saved else "主题保存失败，未改变；请重试。")

    def _save_island_avoidance(self, changes):
        saved = self.app._island.set_avoidance_options(changes)
        self._refresh_island_controls("避让设置已保存。" if saved else "避让设置保存失败，未改变；请重试。")

    def _add_island_avoid_app(self, path):
        from petcore.island_avoidance import executable_path
        path = executable_path(path)
        paths = self.app._island.state.data["avoidance"]["apps"]
        if not path:
            self._island_status.setText("请选择有效的应用 EXE；未添加。")
        elif path in paths:
            self._island_status.setText("该应用已在列表中。")
        elif len(paths) >= 128:
            self._island_status.setText("最多128个应用，请先移除不需要的项。")
        else:
            self._save_island_avoidance({"apps": paths + [path]})

    def _choose_island_running_app(self):
        if self._settings_runtime['TEST_MODE']:
            return
        paths = self.app._island.avoidance.running_apps()
        if not paths:
            self._island_status.setText("未读取到可选应用；可以使用「选择 EXE」。")
            return
        import ntpath
        labels = ["%s — %s" % (ntpath.basename(path), path) for path in paths]
        selected, accepted = self._settings_runtime['QInputDialog'].getItem(self, "选择避让应用", "按完整 EXE 路径匹配：", labels, 0, False)
        if accepted and selected in labels:
            self._add_island_avoid_app(paths[labels.index(selected)])

    def _choose_island_app_file(self):
        if self._settings_runtime['TEST_MODE']:
            return
        from PySide6.QtWidgets import QFileDialog
        path, _filter = QFileDialog.getOpenFileName(self, "选择避让应用", "", "应用程序 (*.exe)")
        if path:
            self._add_island_avoid_app(path)

    def _update_island_avoid_remove(self):
        self._island_avoid_remove.setEnabled(self._island_avoid_list.currentItem() is not None)

    def _remove_island_avoid_app(self):
        selected = self._island_avoid_list.currentItem()
        if selected is not None:
            path = selected.data(self._settings_runtime['Qt'].ItemDataRole.UserRole)
            self._save_island_avoidance({"apps": [item for item in self.app._island.state.data["avoidance"]["apps"]
                                                  if item != path]})

    def _save_island_screen(self, _index):
        value = self._island_screen.currentData()
        if value is not None:
            mode, identity = value
            self._save_island_display({"screen_mode": mode, "screen_id": identity})

    def _island_offset_changed(self, value):
        self._update_island_position_text(value)
        # 鼠标拖动只改草稿，松手一次保存；键盘/点击轨道即时保存。
        if not self._island_offset.isSliderDown():
            self._save_island_display({"offset": value})

    def _set_island_enabled(self, enabled):
        controller = self.app._island
        if bool(enabled) != controller.state.data["enabled"]:
            controller.toggle_enabled()
        self._refresh_island_controls("开关保存失败，未改变。" if bool(enabled) != controller.state.data["enabled"] else None)

    def _save_ocr_hotkey(self):
        if not self._ocr_hotkey_save.isEnabled():
            return
        self._ocr_hotkey_save.setEnabled(False)
        self._ocr_hotkey_status.setText("正在验证并更换快捷键…")
        self.app._ocr_service.set_hotkey(self._ocr_hotkey_edit.text())

    def _ocr_hotkey_done(self, ok, key, message):
        self._ocr_hotkey_save.setEnabled(True)
        service = self.app._ocr_service
        self._ocr_hotkey_status.setText(message + ("\n" + service.status if service.busy else ""))
        if ok:
            self._ocr_hotkey_edit.setText(key.upper())
        else:
            self._ocr_hotkey_edit.setFocus()
