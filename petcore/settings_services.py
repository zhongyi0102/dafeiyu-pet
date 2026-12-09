# -*- coding: utf-8 -*-
"""现有SettingsWindow领域方法；配置/窗口/运行状态仍由宿主持有。

原模块全局通过宿主引用读取，保留主题更新与测试替换入口；不反向导入宿主。
"""

import os
from petcore.timeouts import PROBE_HTTP_SHORT


class ServiceSettingsPages:

    def _build_reminder_page(self, lay):
        """提醒设置页。

        按职责分五段，控件创建顺序与拆分前逐行一致：
          ① _build_rem_header   标题 + 送达状态行 + 面板样式
          ② _build_rem_health   健康提醒（三行间隔 + 统一间隔按钮）
          ③ _build_rem_todo     待办与定时（两个标签页）
          ④ _build_rem_dnd      免打扰时段
          ⑤ _build_rem_tail     保存提示 + 列表刷新 + 页面样式
        """
        ex = self.app._rem_extras()
        self._build_rem_header(lay)
        self._build_rem_health(lay)
        self._build_rem_todo(lay)
        self._build_rem_dnd(lay, ex)
        self._build_rem_tail(lay)

    def _rem_panel(self, section):
        """提醒页所有折叠面板共用的内边距/间距/标题字号。"""
        section.setObjectName("ReminderPanel")
        section.setAttribute(
            self._settings_runtime['Qt'].WidgetAttribute.WA_StyledBackground, True)
        section.layout().setContentsMargins(
            self._settings_runtime['SPACE'][3], self._settings_runtime['SPACE'][2],
            self._settings_runtime['SPACE'][3], self._settings_runtime['SPACE'][3])
        section.body_layout.setSpacing(self._settings_runtime['SPACE'][2])
        heading_font = self._settings_runtime['QFont']()
        heading_font.setPixelSize(self._settings_runtime['FONT_SIZE']["md"])
        heading_font.setBold(True)
        section._title_lab.setFont(heading_font)

    def _build_rem_header(self, lay):
        """① 标题 + 提醒总开关 + 实时状态汇总行。"""
        self._title(lay, "提醒")
        hrow = self._settings_runtime['QHBoxLayout']()
        hrow.setContentsMargins(0, 0, 0, 0)
        hrow.setSpacing(10)
        self._rem_master_cb = self._settings_runtime['QCheckBox']("提醒总开关")
        self._rem_master_cb.setChecked(bool(self.app.is_enabled("reminders")))
        self._rem_master_cb.toggled.connect(
            lambda checked: self._on_rem_feature_changed("reminders", checked))
        hrow.addWidget(self._rem_master_cb)
        self._rem_delivery = self._settings_runtime['QLabel']()
        self._rem_delivery.setObjectName("ReminderStatus")
        self._rem_delivery.setWordWrap(True)
        self._rem_delivery.setTextFormat(
            self._settings_runtime['Qt'].TextFormat.PlainText)
        hrow.addWidget(self._rem_delivery, 1)
        lay.addLayout(hrow)

    def _build_rem_health(self, lay):
        """② 健康提醒：喝水 / 起身 / 护眼 三行开关 + 间隔。"""
        self._health_section = self._settings_runtime['CollapsibleSection'](
            "健康提醒", expanded=True, state_key="sec_health", app=self.app)
        self._rem_panel(self._health_section)
        _hbody = self._health_section.body_layout

        _uni = self._settings_runtime['QPushButton']("统一间隔…")
        _uni.setStyleSheet("QPushButton { padding: 2px 8px; }")
        _uni.setToolTip("把喝水 / 起身 / 护眼三个间隔一次改成同一个值")
        _uni.clicked.connect(self._unify_reminder_interval)
        self._health_section._header.layout().addWidget(_uni)

        grid = self._settings_runtime['QGridLayout']()
        grid.setHorizontalSpacing(self._settings_runtime['SPACE'][2])
        grid.setVerticalSpacing(self._settings_runtime['SPACE'][2])
        for column, label in enumerate(("提醒", "提醒间隔")):
            heading = self._sub_hint(label)
            heading.setObjectName("ReminderSecondary")
            grid.addWidget(heading, 0, column)
        grid.setColumnStretch(0, 1)
        _hbody.addLayout(grid)

        # 桌宠只调整规则；统计与运行状态由灵动岛展示。
        self._rem_boxes = {}
        self._rem_spins = {}
        for index, (kind, label) in enumerate(
                self._settings_runtime['REMINDERS'].items()):
            self._build_rem_health_row(grid, index + 1, kind, label)

        lay.addWidget(self._health_section)

    def _build_rem_health_row(self, grid, line, kind, label):
        """健康提醒的一行：开关（左列）+ 间隔（右列）。"""
        cb = self._settings_runtime['QCheckBox'](label)
        cb.setChecked(self.app._rem_on(kind))
        cb.setToolTip("开启 / 关闭%s" % label)
        cb.setAccessibleName(label + "开关")
        cb.toggled.connect(lambda on, k=kind: self._on_rem_on_changed(k, on))
        grid.addWidget(cb, line, 0)
        sp = self._settings_runtime['QSpinBox']()
        sp.setRange(1, 600)
        sp.setKeyboardTracking(False)
        sp.setAccessibleName(label + "间隔分钟")
        sp.setValue(self.app._rem_minutes(kind))
        sp.setSuffix(" 分钟")
        sp.setFixedWidth(110)       # 保证「120 分钟」不被截断
        sp.setAlignment(self._settings_runtime['Qt'].AlignmentFlag.AlignRight
                        | self._settings_runtime['Qt'].AlignmentFlag.AlignVCenter)
        sp.valueChanged.connect(
            lambda v, k=kind: self._on_rem_min_changed(k, int(v)))
        sp.editingFinished.connect(lambda k=kind: self._sync_reminder_interval(k))
        sp.setToolTip("间隔修改后自动保存；仍遵守免打扰和每日上限。")
        grid.addWidget(sp, line, 1)

        self._rem_boxes[kind] = cb
        self._rem_spins[kind] = sp

    def _build_rem_todo(self, lay):
        """③ 待办与定时：两个标签页，各带开关与管理入口。"""
        self._todo_section = self._settings_runtime['CollapsibleSection'](
            "待办与定时", expanded=True, state_key="sec_todo", app=self.app)
        self._rem_panel(self._todo_section)
        _tbody = self._todo_section.body_layout

        self._rem_tabs = self._settings_runtime['ReminderTabs']()
        self._rem_tabs.setObjectName("ReminderSettingsTabs")
        self._rem_tabs.setDocumentMode(True)
        self._rem_tabs.addTab(self._build_rem_todo_tab(), "待办")
        self._rem_tabs.addTab(self._build_rem_schedule_tab(), "定时")

        _tbody.addWidget(self._rem_tabs)
        lay.addWidget(self._todo_section)

    def _build_rem_todo_tab(self):
        """③-1 「待办」标签页。"""
        _todo_page = self._settings_runtime['QWidget']()
        _tl = self._settings_runtime['QVBoxLayout'](_todo_page)
        _tl.setContentsMargins(8, 8, 8, 8)
        _tl.setSpacing(6)
        self._feature_boxes["remind_todo"] = self._settings_runtime['QCheckBox']("启用待办提醒")
        self._feature_boxes["remind_todo"].setChecked(
            self.app.is_enabled("remind_todo"))
        self._feature_boxes["remind_todo"].toggled.connect(
            lambda on: self._on_rem_feature_changed("remind_todo", on))
        _trow = self._settings_runtime['QHBoxLayout']()
        _trow.addWidget(self._feature_boxes["remind_todo"])
        _trow.addStretch(1)
        self._open_todos_btn = self._settings_runtime['QPushButton']("管理待办")
        self._open_todos_btn.setToolTip(
            "直接管理待办，不必启用灵动岛；不改变待办提醒开关")
        self._open_todos_btn.clicked.connect(
            lambda _=False: self.app._island.open_todo_manager())
        _trow.addWidget(self._open_todos_btn)
        _tl.addLayout(_trow)
        return _todo_page

    def _build_rem_schedule_tab(self):
        """③-2 「定时」标签页。"""
        _sch_page = self._settings_runtime['QWidget']()
        _sl = self._settings_runtime['QVBoxLayout'](_sch_page)
        _sl.setContentsMargins(8, 8, 8, 8)
        _sl.setSpacing(6)
        self._feature_boxes["remind_schedule"] = self._settings_runtime['QCheckBox']("启用定时提醒")
        self._feature_boxes["remind_schedule"].setChecked(
            self.app.is_enabled("remind_schedule"))
        self._feature_boxes["remind_schedule"].toggled.connect(
            lambda on: self._on_rem_feature_changed("remind_schedule", on))
        _srow = self._settings_runtime['QHBoxLayout']()
        _srow.addWidget(self._feature_boxes["remind_schedule"])
        _srow.addStretch(1)
        self._open_schedules_btn = self._settings_runtime['QPushButton']("管理定时")
        self._open_schedules_btn.setToolTip(
            "复用待办管理中的定时分类；不改变原定时开关与气泡提醒")
        self._open_schedules_btn.clicked.connect(
            lambda _=False: self.app._island.open_todo_manager(kind="schedule"))
        _srow.addWidget(self._open_schedules_btn)
        _sl.addLayout(_srow)
        return _sch_page

    def _build_rem_dnd(self, lay, ex):
        """④ 免打扰时段：开关 + 起止时刻 + 概览。"""
        self._rule_rem_section = self._settings_runtime['CollapsibleSection'](
            "免打扰", expanded=True, state_key="sec_rule_rem", app=self.app)
        self._rem_panel(self._rule_rem_section)
        _rbody = self._rule_rem_section.body_layout

        dnd = ex.get("dnd") or {}
        _dnd_row = self._settings_runtime['QHBoxLayout']()
        _dnd_row.setSpacing(6)
        self._feature_boxes["remind_dnd"] = self._settings_runtime['QCheckBox']("免打扰时段")
        self._feature_boxes["remind_dnd"].setChecked(bool(dnd.get("enabled", True)))
        self._feature_boxes["remind_dnd"].toggled.connect(
            lambda on: self._set_dnd("enabled", bool(on)))
        _dnd_row.addWidget(self._feature_boxes["remind_dnd"])
        _dnd_row.addSpacing(8)
        _dnd_row.addWidget(self._settings_runtime['QLabel']("从"))
        self.dnd_start = self._settings_runtime['QLineEdit'](dnd.get("start", "22:00"))
        self.dnd_start.setFixedWidth(72)
        self.dnd_start.setAccessibleName("免打扰开始时间，HH:MM")
        self.dnd_start.setAlignment(self._settings_runtime['Qt'].AlignmentFlag.AlignCenter)
        self.dnd_start.editingFinished.connect(
            lambda: self._set_dnd("start", self.dnd_start.text()))
        _dnd_row.addWidget(self.dnd_start)
        _dnd_row.addWidget(self._settings_runtime['QLabel']("到"))
        self.dnd_end = self._settings_runtime['QLineEdit'](dnd.get("end", "08:00"))
        self.dnd_end.setFixedWidth(72)
        self.dnd_end.setAccessibleName("免打扰结束时间，HH:MM")
        self.dnd_end.setAlignment(self._settings_runtime['Qt'].AlignmentFlag.AlignCenter)
        self.dnd_end.editingFinished.connect(
            lambda: self._set_dnd("end", self.dnd_end.text()))
        _dnd_row.addWidget(self.dnd_end)
        _dnd_row.addStretch(1)
        _rbody.addLayout(_dnd_row)
        self._dnd_overview = self._settings_runtime['QLabel']()
        self._dnd_overview.setWordWrap(True)
        self._dnd_overview.setTextFormat(
            self._settings_runtime['Qt'].TextFormat.PlainText)
        _rbody.addWidget(self._dnd_overview)
        self._meeting_quiet_cb = self._settings_runtime['QCheckBox'](
            "会议 / 游戏自动静默（腾讯会议、Zoom、钉钉、飞书或全屏游戏时自动静音与暂缓提醒）")
        self._meeting_quiet_cb.setChecked(bool(self.app.cfg.get("meeting_auto_quiet", True)))
        self._meeting_quiet_cb.toggled.connect(
            lambda on: self._save_settings({"meeting_auto_quiet": bool(on)}))
        _rbody.addWidget(self._meeting_quiet_cb)
        self._daily_ritual_cb = self._settings_runtime['QCheckBox'](
            "早安 / 晚安轻问候（每天各一次，早安播报今日天气与待办条数）")
        self._daily_ritual_cb.setChecked(bool(self.app.cfg.get("daily_ritual_enabled", True)))
        self._daily_ritual_cb.toggled.connect(
            lambda on: self._save_settings({"daily_ritual_enabled": bool(on)}))
        _rbody.addWidget(self._daily_ritual_cb)

        lay.addWidget(self._rule_rem_section)

    def _build_rem_tail(self, lay):
        """⑤ 保存提示 + 列表刷新 + 页面样式 + 底部留白。"""
        self._rem_save_hint = self._sub_hint("")
        self._rem_save_hint.setWordWrap(True)
        lay.addWidget(self._rem_save_hint)

        self._refresh_remind_lists()
        self._apply_reminder_qss()
        lay.addStretch(1)

    def _apply_reminder_qss(self):
        """提醒页专用语义样式，不改其他页面或原主题系统。"""
        t = self._settings_runtime['_CHAT_THEME'] or {}
        fg, sub = t.get("fg", "#2c3040"), t.get("sub", "#8a8f9c")
        card, border = t.get("card", "#ffffff"), t.get("border", "#e4e7ef")
        accent = t.get("accent", "#5686fe")
        content = self._pages["reminder"].parentWidget()
        content.setObjectName("ReminderContent")
        content.setAttribute(self._settings_runtime['Qt'].WidgetAttribute.WA_StyledBackground, True)
        scroll = next((area for area in self.findChildren(self._settings_runtime['QScrollArea'])
                       if area.widget() is content), None)
        if scroll is not None:
            scroll.viewport().setObjectName("ReminderViewport")
        style = (
            f"QWidget#ReminderContent, QWidget#ReminderViewport {{ background: {t.get('window', '#f7f8fb')}; color: {fg}; }}"
            f"QWidget#ReminderPanel {{ background: {card}; border: 1px solid {border}; border-radius: {self._settings_runtime['RADIUS']['xl']}px; }}"
            f"QWidget#ReminderPanel QLabel {{ color: {fg}; }}"
            f"QWidget#ReminderPanel QLabel#ReminderSecondary {{ color: {sub}; font-size: {self._settings_runtime['FONT_SIZE']['xs']}px; }}"
            f"QWidget#ReminderPanel QSpinBox {{ background: {t.get('input_bg', card)}; color: {fg}; border: 1px solid {border}; border-radius: {self._settings_runtime['RADIUS']['sm']}px; padding: 4px; }}"
            f"QWidget#ReminderPanel QSpinBox:focus {{ border-color: {accent}; }}"
            f"QLabel#ReminderStatus {{ color: {fg}; font-size: {self._settings_runtime['FONT_SIZE']['sm']}px; }}"
            f"QTabWidget#ReminderSettingsTabs::pane {{ border: none; }}"
            f"QTabWidget#ReminderSettingsTabs QTabBar::tab {{ background: transparent; color: {sub}; padding: 4px 10px; }}"
            f"QTabWidget#ReminderSettingsTabs QTabBar::tab:selected {{ background: {t.get('focus_bg', card)}; color: {fg}; border-bottom: 2px solid {accent}; }}"
            f"QTabWidget#ReminderSettingsTabs QTabBar::tab:focus {{ border: 1px solid {accent}; }}"
        )
        self.setStyleSheet(self.styleSheet() + "\n" + style)

    def _set_dnd(self, key, value):
        invalid = key in ("start", "end") and not self._settings_runtime['_valid_hhmm'](str(value).strip(), "")
        saved = self.app.set_reminder_dnd(key, value)
        self._rem_save_hint.setText("提醒设置已保存。" if saved else (
            "时间格式无效，请输入 HH:MM（如 22:00）；已恢复原值。" if invalid
            else "保存失败，已恢复原设置，请重试。"))
        self._refresh_reminder_controls()
        if key in ("start", "end"):
            dnd = (self.app.cfg.get("remind_extras") or {}).get("dnd") or self._settings_runtime['DND_DEFAULT']
            field = self.dnd_start if key == "start" else self.dnd_end
            field.setText(dnd.get(key, self._settings_runtime['DND_DEFAULT'][key]))

    def _unify_reminder_interval(self):
        cur = self.app._rem_minutes("water")
        v, ok = self._settings_runtime['QInputDialog'].getInt(self, "全部统一设置", "所有提醒统一为多少分钟？",
                                    cur, 1, 600, 5)
        if ok:
            saved = self.app.set_all_reminder_min(v)
            self._rem_save_hint.setText("三个提醒间隔已保存。" if saved else "保存失败，已恢复原间隔，请重试。")
            for kind in self._rem_spins:
                self._sync_reminder_interval(kind)
            self._refresh_reminder_controls()

    def _on_rem_on_changed(self, kind, on):
        saved = self.app.set_reminder_on(kind, on)
        self._rem_save_hint.setText("提醒设置已保存。" if saved else "保存失败，已恢复原开关，请重试。")
        self._refresh_reminder_controls()

    def _on_rem_feature_changed(self, key, on):
        saved = self.app.set_feature(key, bool(on))
        self._rem_save_hint.setText("提醒设置已保存。" if saved else "保存失败，已恢复原开关，请重试。")
        # 同步「功能开关」页同名复选框，保持两页完全一致
        fb = (getattr(self, "_feature_boxes", None) or {}).get(key)
        if fb is not None:
            fb.blockSignals(True)
            fb.setChecked(bool(self.app.is_enabled(key)))
            fb.blockSignals(False)
        self._refresh_reminder_controls()

    def _on_rem_min_changed(self, kind, mins):
        """改间隔：沿用原保存流程，保存成功才同步规则。"""
        saved = self.app.set_reminder_min(kind, int(mins))
        self._rem_save_hint.setText("提醒间隔已保存。" if saved else "保存失败，已恢复原间隔，请重试。")
        self._sync_reminder_interval(kind)
        self._refresh_reminder_controls()

    def _sync_reminder_interval(self, kind):
        sp = self._rem_spins[kind]
        sp.blockSignals(True)
        sp.setValue(self.app._rem_minutes(kind))
        sp.lineEdit().setModified(False)
        sp.blockSignals(False)

    def _on_reminder_state_changed(self, _snapshot=None):
        row = self.list.currentRow()
        if (self.isVisible() and 0 <= row < len(self.PAGES)
                and self.PAGES[row][0] == "reminder"):
            self._refresh_reminder_controls()

    def _refresh_reminder_controls(self):
        """只同步提醒控件，不重建列表、不打断其他页面输入。"""
        status = self.app.state.data("reminder")
        mcb = getattr(self, "_rem_master_cb", None)
        if mcb is not None:
            mcb.blockSignals(True)
            mcb.setChecked(bool(status.get("enabled")))
            mcb.blockSignals(False)
        health = status.get("health") or {}
        for kind, cb in getattr(self, "_rem_boxes", {}).items():
            cb.blockSignals(True)
            cb.setChecked(bool((health.get(kind) or {}).get("on")))
            cb.blockSignals(False)
        for kind, sp in getattr(self, "_rem_spins", {}).items():
            # 状态事件只能同步已提交值，不能覆盖正在输入的数字。
            if not sp.hasFocus() and not sp.lineEdit().hasFocus() and not sp.lineEdit().isModified():
                value = int((health.get(kind) or {}).get("minutes") or self.app._rem_minutes(kind))
                sp.blockSignals(True)
                sp.setValue(value)
                sp.lineEdit().setModified(False)
                sp.blockSignals(False)
        for key in ("remind_todo", "remind_schedule", "remind_dnd"):
            cb = self._feature_boxes[key]
            cb.blockSignals(True)
            cb.setChecked(bool(status["todo_on"] if key == "remind_todo" else
                               status["schedule_on"] if key == "remind_schedule" else status["dnd"]))
            cb.blockSignals(False)
        dnd = status.get("dnd_window") or self._settings_runtime['DND_DEFAULT']
        for key, field in (("start", self.dnd_start), ("end", self.dnd_end)):
            if not field.hasFocus():
                field.setText(dnd.get(key, self._settings_runtime['DND_DEFAULT'][key]))
        self._refresh_reminder_summary()

    def _refresh_reminder_summary(self):
        """更新提醒总开关实时汇总和免打扰说明（同步语音静音提示）。"""
        status = self.app.state.data("reminder")
        health = status.get("health") or {}
        h_on = sum(1 for k in ("water", "stand", "eyes") if (health.get(k) or {}).get("on"))
        todo_s = "待办已开" if status.get("todo_on") else "待办已关"
        if status.get("enabled"):
            self._rem_delivery.setText("已开启 · 健康提醒 %d/3 · %s" % (h_on, todo_s))
        else:
            self._rem_delivery.setText("已关闭（健康/待办/定时提醒均已暂停）")
        self._dnd_overview.setText(
            "时段内暂停提醒并自动静音语音外放；全屏 / 演示模式也会暂停。" if status["dnd"]
            else "免打扰已关闭；全屏 / 演示模式仍会暂停。")
        self._rem_tabs.fit_content()

    def focus_reminder(self, kind):
        self._health_section.set_expanded(True, remember=False)
        control = self._rem_spins.get(kind)
        if control is not None:
            control.setFocus(self._settings_runtime['Qt'].FocusReason.OtherFocusReason)
            control.selectAll()

    def _refresh_remind_lists(self):
        """只刷新分类条数；所有记录在同一个管理窗口编辑。"""
        try:
            ex = self.app._rem_extras()
            schs = ex.get("schedules") or []

            # 标签标题带条数
            try:
                self._rem_tabs.setTabText(1, "定时 %d" % len(schs))
            except Exception:
                pass

            self._refresh_reminder_summary()
        except Exception as ex:
            self._settings_runtime['log']("刷新定时列表/提醒设置失败: %s" % ex, self._settings_runtime['logging'].WARNING)

    def _build_local_ocr_page(self, lay):
        self._title(lay, "本地取字", "原 F2 截图取字工具，与看看屏幕独立；保留 Tkinter 框选与结果窗口。")
        service = self.app._ocr_service
        self._ocr_enabled = self._settings_runtime['QCheckBox']("启用本地取字")
        self._ocr_enabled.setAccessibleName("启用本地取字")
        self._ocr_enabled.setToolTip("开启后取字快捷键可用；关闭后停止取字服务并释放热键。")
        self._ocr_enabled.setChecked(service.enabled)
        self._ocr_enabled.toggled.connect(self._set_ocr_enabled)
        lay.addWidget(self._ocr_enabled)
        self._ocr_capture_btn = self._settings_runtime['QPushButton']("开始取字")
        self._ocr_capture_btn.setAccessibleName("开始本地截图取字")
        self._ocr_capture_btn.clicked.connect(lambda _=False: self.app.open_local_ocr())
        row = self._settings_runtime['QHBoxLayout']()
        row.addWidget(self._ocr_capture_btn)
        row.addStretch(1)
        lay.addLayout(row)
        row = self._settings_runtime['QHBoxLayout']()
        label = self._settings_runtime['QLabel']("取字快捷键")
        self._ocr_hotkey_edit = self._settings_runtime['QLineEdit'](service.config()["hotkey"].upper())
        self._ocr_hotkey_edit.setAccessibleName("取字快捷键")
        self._ocr_hotkey_edit.setPlaceholderText("F2 或 Ctrl+Shift+O")
        self._ocr_hotkey_edit.setMaximumWidth(210)
        label.setBuddy(self._ocr_hotkey_edit)
        row.addWidget(label)
        row.addWidget(self._ocr_hotkey_edit)
        self._ocr_hotkey_save = self._settings_runtime['QPushButton']("保存快捷键")
        self._ocr_hotkey_save.clicked.connect(self._save_ocr_hotkey)
        self._ocr_hotkey_edit.returnPressed.connect(self._save_ocr_hotkey)
        row.addWidget(self._ocr_hotkey_save)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(self._sub_hint("开启后按 F2 取字（或已保存的快捷键）；Ctrl+F2 退出并关闭取字开关。修改快捷键不改变原复制方式。"))
        self._ocr_hotkey_status = self._sub_hint(service.status)
        lay.addWidget(self._ocr_hotkey_status)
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
        label = "重新取字" if service.retryable else "开始取字"
        self._ocr_capture_btn.setText(label)
        self._ocr_capture_btn.setEnabled(service.enabled and not service.busy)
        self._ocr_capture_btn.setToolTip(text if service.busy or not service.enabled else "重新框选，不重复使用上次截图")
        self._ocr_capture_btn.setAccessibleName(label + "：本地截图取字")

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
        self._build_island_switch(lay)
        lay.addWidget(self._hsep())
        self._build_island_display(lay)
        lay.addWidget(self._hsep())
        self._build_island_avoid(lay)
        self._build_island_status(lay)
        self._bind_island_signals()
        lay.addStretch(1)

    def _build_island_switch(self, lay):
        """① 启用开关 + 打开灵动岛按钮 + 两条说明。"""
        self._island_enabled = self._settings_runtime['QCheckBox']("启用灵动岛")
        self._island_enabled.setChecked(self.app._island.state.data["enabled"])
        self._island_enabled.toggled.connect(self._set_island_enabled)
        lay.addWidget(self._island_enabled)
        self._island_open_btn = self._settings_runtime['QPushButton']("打开灵动岛")
        self._island_open_btn.setAccessibleName("打开灵动岛")
        self._island_open_btn.setToolTip("关闭时会先启用；不改变待办或健康提醒开关")
        self._island_open_btn.clicked.connect(self._open_island)
        row = self._settings_runtime['QHBoxLayout']()
        row.addWidget(self._island_open_btn)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(self._sub_hint("短按胶囊展开/收起，长按半秒后沿边拖动；悬停不展开。天气只主动查询。"))
        lay.addWidget(self._sub_hint("关闭岛后，待办和健康提醒回到原宠物气泡；间隔与免打扰仍在「提醒」页设置。"))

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

    def _open_island(self):
        self.app._island.open()
        self._refresh_island_controls(None if self.app._island.state.data["enabled"] else "启用保存失败，请重试。")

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
            "GPT-SoVITS（推荐·离线直出，支持情绪与自定义音色）", "yin1")
        self._voice_engine.addItem(
            "Edge-TTS + RVC（备用·联网快速）", "edge")
        _eng = cfg.get("engine") or "yin1"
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
            "GPT-SoVITS（默认推荐）：本机离线直出，支持李诗雅音色与 6 种情绪，不依赖联网。\n"
            "Edge-TTS + RVC：联网快速备用引擎。"))

    def _build_voice_voice(self, lay, cfg):
        """③ 音色（.pth）选择：下拉扫描 + 浏览任意路径 + s1 配对显示。

        只有 engine=yin1（GPT-SoVITS）才用得上；其它引擎置灰。
        换音色必须重启服务才生效，所以这里只负责写配置 + 提示。
        """
        from petcore import voice_models as VM
        self._vm = VM
        app_dir = self._settings_runtime['APP_DIR']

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
        lay.addLayout(vrow)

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
        lay.addLayout(srow)

        self._voice_pth_hint = self._sub_hint("")
        lay.addWidget(self._voice_pth_hint)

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
        """只有 GPT-SoVITS 才需要选音色；其它引擎置灰。"""
        is_yin1 = (cfg.get("engine") or "edge") == "yin1"
        for w in (getattr(self, "_voice_pth", None),
                  getattr(self, "_voice_ckpt", None)):
            if w is not None:
                w.setEnabled(is_yin1)
        for w in (getattr(self, "_voice_pth_scan_btn", None),
                  getattr(self, "_voice_pth_browse_btn", None),
                  getattr(self, "_voice_ckpt_browse_btn", None)):
            if w is not None:
                w.setEnabled(is_yin1)
        if getattr(self, "_voice_rvc_url_box", None) is not None:
            self._voice_rvc_url_box.setVisible(not is_yin1)
        if getattr(self, "_voice_gpt_url_box", None) is not None:
            self._voice_gpt_url_box.setVisible(is_yin1)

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
            "color:#8a8f9c;font-size:11px;margin-left:22px;")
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
                                       cfg.get("remind_voice", True))):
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
            _eng = cfg.get("engine") or "edge"
            if _eng == "yin1":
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
        import pet_voice as V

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
        import pet_voice as V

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
            import pet_voice as V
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
            from petcore.voice_coordinator import _wav_duration_sec
            dur = _wav_duration_sec(out)
            cps = (9.0 / dur) if dur > 0.1 else 0.0
            vname = getattr(self, "_voice_loaded_name", "") or ""
            vtag = ("，音色 %s" % vname) if vname else ""
            self._voice_status.setText(
                "✓ 成功（耗时 %.1fs，音频 %.1fs / %.1f字/秒%s）"
                % (dt, dur, cps, vtag))
        except Exception as ex:
            self._voice_status.setText("✓ 生成成功，但播放失败：%s" % ex)
