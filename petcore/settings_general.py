# -*- coding: utf-8 -*-
"""现有SettingsWindow领域方法；配置/窗口/运行状态仍由宿主持有。

原模块全局通过宿主引用读取，保留主题更新与测试替换入口；不反向导入宿主。
"""

from petcore import ui_style

import time


class GeneralSettingsPage:

    def _build_general_page(self, lay):
        """通用页：生日、城市、开机自启、检查更新。

        控件创建顺序与拆分前逐行一致。
        """
        self._title(lay, "通用", "生日、城市、开机自启与版本更新。")
        self._build_general_birthday(lay)
        self._build_general_city(lay)
        lay.addWidget(self._hsep())
        self._build_general_autostart(lay)
        lay.addWidget(self._hsep())
        self._build_general_update(lay)
        lay.addWidget(self._hsep())
        self._build_general_health(lay)
        lay.addStretch(1)
        self._refresh_general_values()

    def _build_general_birthday(self, lay):
        """① 生日：按钮行 + 内联编辑区（月/日/保存/取消）。"""
        _BTN_W = 100
        _r1 = self._settings_runtime['QHBoxLayout']()
        self._birthday_btn = self._settings_runtime['QPushButton']("设置生日")
        self._birthday_btn.setFixedWidth(_BTN_W)
        self._birthday_btn.clicked.connect(self._toggle_birthday_editor)
        _r1.addWidget(self._birthday_btn)
        self._birthday_state_lab = self._settings_runtime['QLabel']("")
        self._birthday_state_lab.setStyleSheet(ui_style.HINT)
        _r1.addWidget(self._birthday_state_lab)
        _r1.addStretch(1)
        lay.addLayout(_r1)

        # 生日内联编辑区（默认隐藏，与按钮左对齐，上下各留 8px）
        self._birthday_editor = self._settings_runtime['QWidget']()
        _be = self._settings_runtime['QHBoxLayout'](self._birthday_editor)
        _be.setContentsMargins(0, 8, 0, 8)
        _be.setSpacing(8)
        _BD_H = 28
        self._bd_month = self._settings_runtime['QSpinBox']()
        self._bd_month.setRange(1, 12)
        self._bd_month.setSuffix(" 月")
        self._bd_month.setFixedWidth(84)      # 保证「12 月」完整显示
        self._bd_month.setMinimumHeight(_BD_H)
        self._bd_month.setAlignment(self._settings_runtime['Qt'].AlignmentFlag.AlignRight
                                    | self._settings_runtime['Qt'].AlignmentFlag.AlignVCenter)
        self._bd_month.valueChanged.connect(self._on_bd_month_changed)
        _be.addWidget(self._bd_month)
        self._bd_day = self._settings_runtime['QSpinBox']()
        self._bd_day.setRange(1, 31)
        self._bd_day.setSuffix(" 日")         # 与月对称
        self._bd_day.setFixedWidth(84)        # 保证「12 日」完整显示
        self._bd_day.setMinimumHeight(_BD_H)
        self._bd_day.setAlignment(self._settings_runtime['Qt'].AlignmentFlag.AlignRight
                                  | self._settings_runtime['Qt'].AlignmentFlag.AlignVCenter)
        _be.addWidget(self._bd_day)
        _bd_save = self._settings_runtime['QPushButton']("保存")
        _bd_save.setFixedWidth(64)
        _bd_save.setMinimumHeight(_BD_H)
        _bd_save.clicked.connect(self._save_birthday_inline)
        _be.addWidget(_bd_save)
        _bd_cancel = self._settings_runtime['QPushButton']("取消")
        _bd_cancel.setFixedWidth(64)
        _bd_cancel.setMinimumHeight(_BD_H)
        _bd_cancel.clicked.connect(self._hide_birthday_editor)
        _be.addWidget(_bd_cancel)
        _be.addStretch(1)
        self._birthday_editor.hide()
        # 键盘跳转：月在满两位或首位 2-9 时跳日；月回车跳日，日回车保存
        self._bd_month.lineEdit().textEdited.connect(self._on_bd_month_typed)
        self._bd_month.lineEdit().returnPressed.connect(self._focus_bd_day)
        self._bd_day.lineEdit().returnPressed.connect(self._save_birthday_inline)
        lay.addWidget(self._birthday_editor)

    def _build_general_city(self, lay):
        """② 城市：按钮 + 状态标签。"""
        _BTN_W = 100
        _r2 = self._settings_runtime['QHBoxLayout']()
        b2 = self._settings_runtime['QPushButton']("设置城市")
        b2.setFixedWidth(_BTN_W)
        b2.clicked.connect(self._open_city_dialog)
        _r2.addWidget(b2)
        _auto = self._settings_runtime['QPushButton']("自动定位")
        _auto.setFixedWidth(_BTN_W)
        _auto.setToolTip("按当前网络出口 IP 自动定位所在城市（ip-api.com）")
        _auto.clicked.connect(self._auto_locate_city)
        _r2.addWidget(_auto)
        self._city_state_lab = self._settings_runtime['QLabel']("")
        self._city_state_lab.setStyleSheet(ui_style.HINT)
        _r2.addWidget(self._city_state_lab)
        _r2.addStretch(1)
        lay.addLayout(_r2)

    def _build_general_autostart(self, lay):
        """③ 开机自启开关。"""
        cfg = self.app.cfg
        self._check(lay, "开机自启", bool(cfg.get("autostart", False)),
                    lambda on: self.app.set_autostart(on),
                    failure_message=lambda: getattr(self.app, "_autostart_error", ""))

    def _build_general_update(self, lay):
        """④ 检查更新：按钮 + 版本号 + 结果行 + 下载链接。"""
        _BTN_W = 100
        _r4 = self._settings_runtime['QHBoxLayout']()
        self._update_btn = self._settings_runtime['QPushButton']("检查更新")
        self._update_btn.setFixedWidth(_BTN_W)
        self._update_btn.clicked.connect(self._check_update)
        _r4.addWidget(self._update_btn)
        self._version_lab = self._settings_runtime['QLabel']("")
        self._version_lab.setStyleSheet(ui_style.HINT)
        _r4.addWidget(self._version_lab)
        _r4.addStretch(1)
        lay.addLayout(_r4)
        # 结果显示在按钮下方一行
        self._update_result = self._settings_runtime['QLabel']("")
        self._update_result.setWordWrap(True)
        self._update_result.setStyleSheet(ui_style.HINT)
        lay.addWidget(self._update_result)
        # 「前往下载」链接（默认隐藏，有新版本时才显示）
        self._update_link = self._settings_runtime['QLabel']("")
        self._update_link.setOpenExternalLinks(False)
        self._update_link.setStyleSheet("font-size:11px;")
        self._update_link.linkActivated.connect(self._on_update_link)
        self._update_link.hide()
        lay.addWidget(self._update_link)

    def _build_general_health(self, lay):
        """⑤ 运行健康体检：异步红绿灯检查 6 项核心能力，不卡界面。"""
        _r5 = self._settings_runtime['QHBoxLayout']()
        self._health_btn = self._settings_runtime['QPushButton']("运行健康体检")
        self._health_btn.setFixedWidth(112)
        self._health_btn.clicked.connect(self._run_health_check_async)
        _r5.addWidget(self._health_btn)
        _hint = self._settings_runtime['QLabel']("一键检查聊天、视觉、9882 语音、OCR、天气与缓存占用")
        _hint.setStyleSheet(ui_style.HINT)
        _r5.addWidget(_hint)
        _r5.addStretch(1)
        lay.addLayout(_r5)
        self._health_result = self._settings_runtime['QLabel']("")
        self._health_result.setWordWrap(True)
        self._health_result.setStyleSheet(ui_style.NOTE)
        lay.addWidget(self._health_result)

    def _run_health_check_async(self):
        import threading as _th
        self._health_btn.setEnabled(False)
        self._health_result.setText("正在后台体检 6 项运行状态…")

        def _job():
            try:
                from petcore.health_check import format_health_report, run_health_checks
                txt = format_health_report(run_health_checks(self.app))
            except Exception as ex:
                txt = "体检异常：%s" % ex
            try:
                self._settings_runtime['QTimer'].singleShot(
                    0, lambda t=txt: self._finish_health_check(t))
            except Exception:
                pass

        _th.Thread(target=_job, daemon=True, name="settings-health-check").start()

    def _finish_health_check(self, text: str):
        try:
            self._health_result.setText(text)
            self._health_btn.setEnabled(True)
        except Exception:
            pass

    def _toggle_birthday_editor(self):
        """展开/收起生日编辑区，展开时用当前值填好并聚焦月。"""
        if self._birthday_editor.isVisible():
            self._hide_birthday_editor()
            return
        self._fill_birthday_editor()
        self._birthday_editor.setVisible(True)
        # 自动聚焦月并全选
        try:
            self._bd_month.setFocus(self._settings_runtime['Qt'].FocusReason.OtherFocusReason)
            self._bd_month.lineEdit().selectAll()
        except Exception:
            pass

    def _hide_birthday_editor(self):
        self._birthday_editor.setVisible(False)

    def _fill_birthday_editor(self):
        """把配置里的生日解析进月/日控件（旧格式带年份时只取月和日）。"""
        raw = (self.app.cfg.get("birthday") or "").strip()
        _y, m, d = self._parse_birthday(raw)
        m = m if m and 1 <= m <= 12 else 1
        self._bd_month.blockSignals(True)
        self._bd_month.setValue(m)
        self._bd_month.blockSignals(False)
        # 先按月份夹好日范围，再填日
        self._apply_day_range(keep=d)

    def _days_in_month(self, month):
        """该月天数（2 月 29，4/6/9/11 月 30，其余 31）。"""
        try:
            m = int(month)
        except Exception:
            m = 1
        if m in (1, 3, 5, 7, 8, 10, 12):
            return 31
        if m in (4, 6, 9, 11):
            return 30
        return 29

    def _apply_day_range(self, keep=None):
        """日范围随月份联动；超出新范围时自动夹到上限（不弹错误）。"""
        try:
            if keep is None:
                keep = self._bd_day.value()
            n = self._days_in_month(self._bd_month.value())
            self._bd_day.blockSignals(True)
            self._bd_day.setRange(1, n)
            self._bd_day.setValue(min(max(1, int(keep or 1)), n))
            self._bd_day.blockSignals(False)
        except Exception as ex:
            self._settings_runtime['log']("[设置] 同步生日日数失败: %s: %s"
                % (type(ex).__name__, ex), self._settings_runtime['logging'].WARNING)

    def _on_bd_month_changed(self, _v):
        self._apply_day_range()

    def _on_bd_month_typed(self, text):
        """月输入满两位，或首位输入 2-9 → 自动跳到日。"""
        t = (text or "").strip()
        if not t:
            return
        if len(t) >= 2 or (len(t) == 1 and t[0] in "23456789"):
            self._focus_bd_day()

    def _focus_bd_day(self):
        try:
            self._bd_day.setFocus(self._settings_runtime['Qt'].FocusReason.OtherFocusReason)
            self._bd_day.lineEdit().selectAll()
        except Exception:
            pass

    def _save_birthday_inline(self):
        """保存生日（只存月日，不存年份）。存储格式 MM-DD，与旧读取方兼容。"""
        try:
            m = int(self._bd_month.value())
            d = int(self._bd_day.value())
            text = "%02d-%02d" % (m, d)
            if not self._save_settings({"birthday": text}):
                return False
            self._refresh_general_values()
            self._hide_birthday_editor()
            self.app.say_main("生日记住啦！到那天我会准时说生日快乐")
            return True
        except Exception as ex:
            self._settings_runtime['log']("[设置] 保存生日失败: %s: %s"
                % (type(ex).__name__, ex), self._settings_runtime['logging'].WARNING)

    def _open_city_dialog(self):
        """设置城市：子对话框，居中于设置窗口，中文按钮。"""
        try:
            cur = self.app.cfg.get("city", "汕头")
            dlg = self._settings_runtime['_CityDialog'](self, cur)
            dlg.exec()
        except Exception as ex:
            self._settings_runtime['log']("[设置] 打开城市对话框失败: %s: %s"
                % (type(ex).__name__, ex), self._settings_runtime['logging'].WARNING)

    def _auto_locate_city(self):
        """自动定位：按出口 IP 定位城市并保存。

        启动时已后台定位过一次（见 PetApp._init_services）——缓存
        1 小时内点击**秒回**；过期或没有才现场定位（后台线程，不卡界面）。
        """
        R = self._settings_runtime
        try:
            from petcore.geo_locate import locate_city
        except Exception as ex:
            self._settings_runtime['log']("[设置] 定位模块加载失败: %s: %s"
                % (type(ex).__name__, ex), R['logging'].WARNING)
            return
        # 缓存新鲜（1 小时内）→ 秒回
        try:
            _cache = getattr(self.app, "_located_city", None)
            if (_cache and _cache.get("city")
                    and time.time() - float(_cache.get("ts") or 0) < 3600):
                self._on_locate_done(_cache["city"])
                return
        except Exception:
            pass
        self._city_state_lab.setText("定位中…")

        def work():
            city = locate_city()
            # 回主线程更新（QTimer.singleShot(0) 是本项目 worker→UI 的惯用法）
            try:
                R['QTimer'].singleShot(0, lambda: self._on_locate_done(city))
            except Exception:
                pass

        try:
            import threading
            threading.Thread(target=work, daemon=True).start()
        except Exception as ex:
            self._settings_runtime['log']("[设置] 定位线程启动失败: %s: %s"
                % (type(ex).__name__, ex), R['logging'].WARNING)

    def _on_locate_done(self, city):
        """定位结果回主线程：保存城市 + 刷新标签 + 顺手拉一次天气。"""
        R = self._settings_runtime
        try:
            if not city:
                self._city_state_lab.setText("定位失败（网络或接口不可用），可手动输入")
                return
            if not self._save_settings({"city": city}):
                self._city_state_lab.setText("保存失败，原城市仍生效")
                return
            self._city_state_lab.setText(city)
            # 城市变了立刻拉一次天气，聊天注入马上有真数据
            try:
                _svc = getattr(self.app, "_weather_service", None)
                if _svc is not None:
                    _svc.request(city, lambda _snap, _msg: None)
            except Exception:
                pass
        except Exception as ex:
            self._settings_runtime['log']("[设置] 定位结果处理失败: %s: %s"
                % (type(ex).__name__, ex), R['logging'].WARNING)

    def _check_update(self):
        """检查 GitHub Releases latest，比较 tag 与 APP_VERSION。"""
        if getattr(self, "_updating", False):
            return
        self._updating = True
        self._update_btn.setEnabled(False)
        self._update_btn.setText("检查中…")
        self._update_result.setText("")
        self._update_result.setStyleSheet(ui_style.HINT)

        def work():
            tag = page = err = ""
            try:
                from petcore import http_client
                # 检查更新用 GitHub 专用 UA（非浏览器），故覆盖 http_client 默认 UA。
                r = http_client.get_json(
                    self._settings_runtime['UPDATE_LATEST_API'],
                    timeout=self._settings_runtime['UPDATE_TIMEOUT_SEC'],
                    extra_headers={"User-Agent": "dafeiyu-pet/%s" % self._settings_runtime['APP_VERSION'],
                                   "Accept": "application/vnd.github+json"})
                if r.status_code == 200:
                    d = r.json() or {}
                    tag = (d.get("tag_name") or "").strip()
                    page = (d.get("html_url") or "").strip()
                else:
                    err = "HTTP %d" % r.status_code
            except Exception as ex:
                err = "%s: %s" % (type(ex).__name__, ex)
            try:
                self._update_done.emit(tag, page, err)
            except Exception:
                pass

        import threading
        threading.Thread(target=work, daemon=True).start()

    def _on_update_done(self, tag, page, err):
        """检查更新结果回主线程。"""
        self._updating = False
        try:
            self._update_btn.setEnabled(True)
            self._update_btn.setText("检查更新")
        except Exception:
            pass
        self._update_link.hide()
        if err or not tag:
            self._update_result.setText("检查失败，请稍后再试")
            self._update_result.setStyleSheet(ui_style.ERROR)
            return
        if self._version_newer(tag, self._settings_runtime['APP_VERSION']):
            self._update_result.setText("发现新版本 %s" % tag)
            self._update_result.setStyleSheet(ui_style.OK)
            self._update_url = page or self._settings_runtime['UPDATE_RELEASES_PAGE']
            self._update_link.setText(
                '<a href="%s">前往下载</a>' % self._update_url)
            self._update_link.show()
        else:
            self._update_result.setText("已是最新版本")
            self._update_result.setStyleSheet(ui_style.HINT)

    def _on_update_link(self, url):
        """点「前往下载」：用默认浏览器打开发布页。"""
        self._open_url(url or getattr(self, "_update_url", self._settings_runtime['UPDATE_RELEASES_PAGE']))

    def _version_newer(self, remote, local):
        """remote 是否比 local 新。"""
        a, b = self._version_tuple(remote), self._version_tuple(local)
        if not a or not b:
            return False
        n = max(len(a), len(b))
        a = a + (0,) * (n - len(a))
        b = b + (0,) * (n - len(b))
        return a > b

    def _open_url(self, url):
        try:
            from PySide6.QtGui import QDesktopServices
            from PySide6.QtCore import QUrl
            QDesktopServices.openUrl(QUrl(url))
        except Exception as ex:
            self._settings_runtime['log']("[设置] 打开链接失败: %s: %s"
                % (type(ex).__name__, ex), self._settings_runtime['logging'].WARNING)

    def _refresh_general_values(self):
        """通用页当前值：生日、城市、版本号。"""
        try:
            self._birthday_state_lab.setText(self._birthday_display())
        except Exception:
            self._birthday_state_lab.setText("未设置")
        try:
            city = (self.app.cfg.get("city") or "").strip()
            self._city_state_lab.setText(city if city else "未设置")
        except Exception:
            self._city_state_lab.setText("未设置")
        try:
            self._version_lab.setText(self._settings_runtime['APP_VERSION'])
        except Exception:
            pass

    def _birthday_display(self):
        """生日显示成「3 月 12 日」（旧配置带年份时只取月和日）。"""
        raw = (self.app.cfg.get("birthday") or "").strip()
        if not raw:
            return "未设置"
        _y, m, d = self._parse_birthday(raw)
        if m is None:
            return raw          # 认不出的旧格式原样显示，不丢数据
        return "%d 月 %d 日" % (m, d)

    def _parse_birthday(self, raw):
        """解析生日字符串 → (year 或 None, month 或 None, day 或 None)。"""
        s = (raw or "").strip()
        if not s:
            return None, None, None
        m = self._BD_FULL_RE.match(s)
        if m:
            return m.group(1), int(m.group(2)), int(m.group(3))
        m = self._BD_MD_RE.match(s)
        if m:
            return None, int(m.group(1)), int(m.group(2))
        return None, None, None
