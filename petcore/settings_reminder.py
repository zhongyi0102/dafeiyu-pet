# -*- coding: utf-8 -*-
"""设置窗口 —— 提醒页（从 settings_services.py 拆出）。"""


class ReminderSettingsPage:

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
        """① 标题 + 提醒总开关卡片（左标题+实时状态，右对齐滑动开关）。"""
        R = self._settings_runtime
        self._title(lay, "提醒", "健康提醒、待办、定时与免打扰设置。")
        c_top = self._card(lay)
        row_w = R['SettingToggleRow'](
            "提醒总开关",
            checked=bool(self.app.is_enabled("reminders")),
            desc="当前提醒投递状态")
        self._rem_master_cb = row_w.switch
        self._rem_master_cb.setAccessibleName("提醒总开关")
        self._rem_master_cb.toggled.connect(
            lambda checked: self._on_rem_feature_changed("reminders", checked))
        self._rem_delivery = row_w._desc_lab
        self._rem_delivery.setObjectName("ReminderStatus")
        self._rem_delivery.setWordWrap(True)
        self._rem_delivery.setTextFormat(R['Qt'].TextFormat.PlainText)
        self._add_setting_row(c_top, row_w)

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
