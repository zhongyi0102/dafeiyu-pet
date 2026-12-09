# -*- coding: utf-8 -*-
"""现有SettingsWindow领域方法；配置/窗口/运行状态仍由宿主持有。

原模块全局通过宿主引用读取，保留主题更新与测试替换入口；不反向导入宿主。
"""

from petcore import ui_style
from petcore.timeouts import PROACTIVE_TEST, LOOK_VISION


class ProactiveSettingsPage:

    def _build_proactive_page(self, lay):
        """主动搭话设置页。

        按职责分六段，控件创建顺序与拆分前逐行一致：
          ① _build_pro_top      开关 + 状态摘要
          ② _build_pro_sessions 工作时间段
          ③ _build_pro_freq     触发与频率（含降频/静默/驱动权重）
          ④ _build_pro_content  内容标签页（提示词 / 欢迎语）
          ⑤ _build_pro_privacy  隐私与过滤
          ⑥ _build_pro_test     测试区 + 状态刷新 + 主动看屏
        """
        self._title(lay, "主动搭话", "工作时间段内发现你发呆，宠物会主动说一句；关闭后不检测、不调用模型。")
        cfg = self.app.proactive_cfg()
        self._build_pro_top(self._card(lay), cfg)
        self._build_screen_watch_section(self._card(lay))
        self._build_pro_sessions(self._card(lay), cfg)
        self._build_pro_freq(self._card(lay), cfg)
        self._build_pro_content(self._card(lay), cfg)
        self._build_pro_privacy(self._card(lay), cfg)
        self._build_pro_test(self._card(lay), cfg)

    def _build_pro_top(self, lay, cfg):
        """① 顶部：开关 + 状态摘要。"""
        _top = self._settings_runtime['QHBoxLayout']()
        _top.setSpacing(10)
        self._pro_enable_box = self._settings_runtime['QCheckBox']("启用主动搭话")
        self._pro_enable_box.setChecked(bool(cfg.get("enabled")))
        self._pro_enable_box.toggled.connect(
            lambda on: self._pro_save({"enabled": bool(on)}))
        _top.addWidget(self._pro_enable_box)
        self._pro_status = self._settings_runtime['QLabel']("")
        self._pro_status.setStyleSheet(ui_style.HINT)
        _top.addWidget(self._pro_status)
        _top.addStretch(1)
        lay.addLayout(_top)
        lay.addWidget(self._sub_hint(
            "工作时间段内发现你发呆，宠物会主动说一句。"
            "关闭后不检测、不调用模型"))

    def _build_pro_sessions(self, lay, cfg):
        """② 工作时间段：多段可加，只在选中星期与时段内检测。"""
        self._pro_line(lay)
        _sec = self._pro_section(lay, "工作时间段", expanded=True)
        self._pro_sessions_host = self._settings_runtime['QWidget']()
        self._pro_sessions_lay = self._settings_runtime['QVBoxLayout'](self._pro_sessions_host)
        self._pro_sessions_lay.setContentsMargins(0, 0, 0, 0)
        self._pro_sessions_lay.setSpacing(6)
        _sec.body_add(self._pro_sessions_host)
        self._pro_render_sessions(cfg.get("sessions") or [])
        _brow = self._settings_runtime['QHBoxLayout']()
        _brow.setContentsMargins(0, 0, 0, 0)
        _brow.setSpacing(8)
        _btn = self._settings_runtime['QPushButton']("添加时间段")
        _btn.clicked.connect(self._pro_add_session)
        _brow.addWidget(_btn)
        _btn_ew = self._settings_runtime['QPushButton']("+ 加上晚间与周末")
        _btn_ew.setToolTip("一键补上工作日 19:00-22:00 与周末 10:00-22:00（不重复添加）")
        _btn_ew.clicked.connect(self._pro_add_evening_weekend)
        _brow.addWidget(_btn_ew)
        _brow.addStretch(1)
        _sec.body_add_layout(_brow)
        _sec.body_add(self._sub_hint(
            "只在选中的星期、选中的时段内才检测。可加多段。"))

    def _build_pro_freq(self, lay, cfg):
        """③ 触发与频率：阈值 / 冷却 / 上限 / 掷骰 / 降频静默 / 驱动权重。"""
        self._pro_line(lay)
        _sec2 = self._pro_section(lay, "触发与频率", expanded=True)
        self._pro_idle, self._pro_away = self._pro_threshold_pair(_sec2, cfg)
        # 原「频率控制」控件原样放在下方（说明都收进 i 图标，不再单独占行）
        self._pro_cool = self._pro_spin_row(
            _sec2, "冷却时间", int(cfg.get("cooldown_min")), 1, 180, "分钟",
            "两次搭话之间至少隔多久", "cooldown_min")
        self._pro_daily = self._pro_spin_row(
            _sec2, "每日上限", int(cfg.get("daily_max")), 1, 30, "次",
            "一天最多主动几次，跨天自动重置", "daily_max")
        # 掷骰概率：满足条件后实际去问模型的概率，不中就完全不花 token
        self._pro_fire_prob = self._pro_pct_row(
            _sec2, "触发概率", float(cfg.get("fire_prob", 0.65)),
            "满足所有条件后再掷一次骰子；没中就直接跳过，不调用模型、不花 token。"
            "调低更省钱，调高更爱说话。")

        # ---- 降频与静默（都属频率控制，与上面三项同类）----
        _sec2.body_add(self._pro_sub_title("降频与静默"))
        self._pro_max_unans = self._pro_spin_row(
            _sec2, "未回应上限", int(cfg.get("max_unanswered") or 4), 1, 20, "次",
            "连续被无视这么多次后不再完全沉默，改为降低触发概率继续说话。"
            "设 1 表示被无视一次就降频。", "max_unanswered")
        self._pro_grace = self._pro_spin_row(
            _sec2, "启动后静默", int(cfg.get("startup_grace_min") or 5), 0, 120,
            "分钟",
            "程序启动后多久才开始主动，避免一开机就凑上来。0 = 不等待",
            "startup_grace_min")

        # 驱动权重：决定她「为什么想说话」
        _sec2.body_add(self._pro_sub_title("驱动权重（她为什么想说话）"))
        self._pro_drives = self._pro_drives_editor(
            _sec2, cfg.get("drives") or {})

    def _build_pro_content(self, lay, cfg):
        """④ 内容：搭话提示词 / 回来打招呼 两个标签页。"""
        self._pro_line(lay)
        _sec3 = self._pro_section(lay, "内容", expanded=False)
        _tabs = self._settings_runtime['QTabWidget']()
        _tabs.setDocumentMode(True)
        _tabs.addTab(self._build_pro_prompt_tab(cfg), "搭话提示词")
        _tabs.addTab(self._build_pro_welcome_tab(cfg), "回来打招呼")
        _sec3.body_add(_tabs)

    def _build_pro_prompt_tab(self, cfg):
        """④-1 搭话提示词页。"""
        _p1 = self._settings_runtime['QWidget']()
        _l1 = self._settings_runtime['QVBoxLayout'](_p1)
        _l1.setContentsMargins(8, 8, 8, 8)
        _l1.setSpacing(6)
        _l1.addWidget(self._sub_hint(
            "只写场景规则，说话风格由「聊天」页的人设决定"))
        self._pro_prompt = self._settings_runtime['QTextEdit']()
        self._pro_prompt.setMinimumHeight(110)
        self._pro_prompt.setPlainText(cfg.get("prompt") or "")
        self._pro_prompt.textChanged.connect(self._pro_on_prompt_edited)
        _l1.addWidget(self._pro_prompt)
        _prow = self._settings_runtime['QHBoxLayout']()
        _pb = self._settings_runtime['QPushButton']("恢复默认提示词")
        _pb.clicked.connect(self._pro_reset_prompt)
        _prow.addWidget(_pb)
        _prow.addStretch(1)
        _l1.addLayout(_prow)
        _l1.addStretch(1)
        return _p1

    def _build_pro_welcome_tab(self, cfg):
        """④-2 回来打招呼页。"""
        _p2 = self._settings_runtime['QWidget']()
        _l2 = self._settings_runtime['QVBoxLayout'](_p2)
        _l2.setContentsMargins(8, 8, 8, 8)
        _l2.setSpacing(6)
        self._pro_welcome = self._settings_runtime['QCheckBox']("从离开回来时打一声招呼")
        self._pro_welcome.setChecked(bool(cfg.get("welcome_enabled")))
        self._pro_welcome.toggled.connect(
            lambda on: self._pro_save({"welcome_enabled": bool(on)}))
        _l2.addWidget(self._pro_welcome)
        _l2.addWidget(self._sub_hint(
            "只调一次模型，同样受冷却与每日上限约束。"
            "说话风格由「聊天」页的人设决定"))
        self._pro_welcome_prompt = self._settings_runtime['QTextEdit']()
        self._pro_welcome_prompt.setMinimumHeight(72)
        self._pro_welcome_prompt.setPlainText(cfg.get("welcome_prompt") or "")
        self._pro_welcome_prompt.textChanged.connect(
            lambda: self._pro_save({"welcome_prompt":
                                    self._pro_welcome_prompt.toPlainText()}))
        _l2.addWidget(self._pro_welcome_prompt)
        _wrow = self._settings_runtime['QHBoxLayout']()
        _wb = self._settings_runtime['QPushButton']("恢复默认欢迎语")
        _wb.clicked.connect(self._pro_reset_welcome)
        _wrow.addWidget(_wb)
        _wrow.addStretch(1)
        _l2.addLayout(_wrow)
        _l2.addStretch(1)
        return _p2

    def _build_pro_privacy(self, lay, cfg):
        """⑤ 隐私与过滤（提到顶层）。

        从「内容 → 隐私与过滤」标签页提出：窗口标题外发和隐私黑名单
        属于敏感配置，藏在两层折叠里用户很难发现。
        """
        self._pro_line(lay)
        _sec_priv = self._pro_section(lay, "隐私与过滤", expanded=False)
        _l3 = _sec_priv.body_layout
        self._pro_send_title = self._settings_runtime['QCheckBox']("把前台窗口标题发给模型")
        self._pro_send_title.setChecked(bool(cfg.get("send_title")))
        self._pro_send_title.toggled.connect(
            lambda on: self._pro_save({"send_title": bool(on)}))
        _l3.addWidget(self._pro_send_title)
        _l3.addWidget(self._sub_hint("关闭后只发进程名，不发标题。"))
        _l3.addWidget(self._pro_sub_title("隐私黑名单"))
        _l3.addWidget(self._sub_hint("这些词的窗口不搭话，标题也不外发。"))
        self._pro_private = self._pro_word_editor(_l3, cfg.get("private_words") or [],
                                                 self._pro_set_private)
        _l3.addWidget(self._pro_sub_title("跳过关键词"))
        _l3.addWidget(self._sub_hint(
            "这些场景不搭话，也不调模型。"))
        self._pro_skip = self._pro_word_editor(_l3, cfg.get("skip_words") or [],
                                               self._pro_set_skip)
        _rst = self._settings_runtime['QPushButton']("恢复默认跳过词")
        _rst.clicked.connect(self._pro_reset_skip)
        _l3.addWidget(_rst)

    def _build_pro_test(self, lay, cfg):
        """⑥ 测试区（默认折叠）+ 状态刷新 + 主动看屏。"""
        self._pro_line(lay)
        _sec4 = self._pro_section(lay, "测试", expanded=False)
        _sec4.body_add(self._sub_hint(
            "跳过时段、阈值和冷却，立刻调一次模型。不计次数。\n"
            "⚠ 每点一次会真实调用模型一次，消耗 token。"))
        _trow = self._settings_runtime['QHBoxLayout']()
        self._pro_test_btn = self._settings_runtime['QPushButton']("测试搭话")
        self._pro_test_btn.setToolTip("立刻调一次模型，结果显示在下方")
        self._pro_test_btn.clicked.connect(
            lambda: self._pro_run_test(welcome=False))
        _trow.addWidget(self._pro_test_btn)
        self._pro_test_welcome_btn = self._settings_runtime['QPushButton']("测试回来打招呼")
        self._pro_test_welcome_btn.setToolTip("用欢迎语提示词调一次模型")
        self._pro_test_welcome_btn.clicked.connect(
            lambda: self._pro_run_test(welcome=True))
        _trow.addWidget(self._pro_test_welcome_btn)
        self._pro_test_cancel_btn = self._settings_runtime['QPushButton']("取消")
        self._pro_test_cancel_btn.clicked.connect(self._pro_cancel_test)
        self._pro_test_cancel_btn.hide()
        _trow.addWidget(self._pro_test_cancel_btn)
        _trow.addStretch(1)
        _sec4.body_add_layout(_trow)

        # 是否真实弹气泡
        self._pro_test_real = self._check(
            _sec4.body_layout, "同时在桌宠上弹气泡",
            bool((self.app.cfg.get("proactive_test_real") if
                  isinstance(self.app.cfg.get("proactive_test_real"), bool) else True)),
            lambda on: self._pro_set_test_real(bool(on)),
            "勾选时气泡真的会出现在桌宠上（8 秒后消失）。")

        # 结果区
        self._pro_test_out = self._settings_runtime['QLabel']("")
        self._pro_test_out.setWordWrap(True)
        self._pro_test_out.setTextInteractionFlags(
            self._settings_runtime['Qt'].TextInteractionFlag.TextSelectableByMouse)
        self._pro_test_out.setStyleSheet(
            "color:#2f3542;font-size:11px;background:#f5f7fb;"
            "border-radius:6px;padding:8px;")
        self._pro_test_out.hide()
        _sec4.body_add(self._pro_test_out)

        self._pro_refresh_status()
        self._build_mood_panel(lay)

    # ---------- 主动看屏 ----------

    def _build_screen_watch_section(self, lay):
        """主动看屏 + 她现在的状态。

        控件创建顺序与拆分前逐行一致：
          ① _build_sw_toggle  开关 + 说明
          ② _build_sw_mode    感知模式
          ③ _build_sw_limits  频控四项
          ④ _build_sw_whitelist 窗口白名单 + 黑名单展示
          ⑤ _build_sw_status  状态摘要
          ⑥ _build_mood_panel 她现在的状态（参考信息，非配置项）
        """
        try:
            cfg = self.app.screen_watch_cfg()
        except Exception:
            cfg = self._settings_runtime['PS'].normalize_cfg(None)

        _sec = self._pro_section(lay, "主动看屏", expanded=False)
        self._build_sw_toggle(_sec, cfg)
        self._build_sw_mode(_sec, cfg)
        self._build_sw_limits(_sec, cfg)
        self._build_sw_whitelist(_sec, cfg)
        self._build_sw_status(_sec)

    def _build_sw_toggle(self, sec, cfg):
        """① 启用开关 + 说明。"""
        self._sw_enable = self._settings_runtime['QCheckBox']("启用主动看屏")
        self._sw_enable.setChecked(bool(cfg.get("enabled")))
        self._sw_enable.toggled.connect(
            lambda on: self._sw_save({"enabled": bool(on)}))
        sec.body_add(self._sw_enable)
        sec.body_add(self._sub_hint(
            "默认关闭。开启后她会在你停手时自己看一眼屏幕，"
            "变化够大才说话。会消耗视觉模型 token（每天上限封顶）。"))

    def _build_sw_mode(self, sec, cfg):
        """② 感知模式：被动 / 主动 / 安静 + 两条说明。"""
        _mrow = self._settings_runtime['QHBoxLayout']()
        _mrow.setSpacing(8)
        _mrow.addWidget(self._settings_runtime['QLabel']("感知模式"))
        self._sw_mode = self._settings_runtime['QComboBox']()
        for _val, _label in (("passive", "被动（只存不看）"),
                             ("active", "主动（变化就说话）"),
                             ("quiet", "安静（完全不看）")):
            self._sw_mode.addItem(_label, _val)
        _idx = self._sw_mode.findData(cfg.get("mode", "passive"))
        self._sw_mode.setCurrentIndex(max(0, _idx))
        self._sw_mode.currentIndexChanged.connect(
            lambda _i: self._sw_save({"mode": self._sw_mode.currentData()}))
        _mrow.addWidget(self._sw_mode)
        _mrow.addStretch(1)
        sec.body_add_layout(_mrow)
        sec.body_add(self._sub_hint(
            "被动：截图先存着，不自动触发（等主动搭话取用）；"
            "主动：检测到变化就自动看并说话；安静：完全不看，只记录历史。"))
        # 视觉模型配置在「视觉」页，这里只做说明，避免用户到处找
        sec.body_add(self._sub_hint(
            "看屏用的视觉模型 / Key / 地址取「视觉」页的配置；"
            "这里只管「什么时候看」。"))

    def _build_sw_limits(self, sec, cfg):
        """③ 频控四项：冷却 / 每日上限 / 停留门限 / 闲置门限。"""
        self._sw_cool = self._pro_spin_row(
            sec, "冷却时间", int(cfg.get("cooldown_sec", 300) // 60), 1, 120, "分钟",
            "两次自动看屏之间至少隔多久", "cooldown_sec_min")
        self._sw_daily = self._pro_spin_row(
            sec, "每日上限", int(cfg.get("daily_cap", 15)), 1, 100, "次",
            "一天最多自动看几次，跨天自动重置", "daily_cap")
        self._sw_dwell = self._pro_spin_row(
            sec, "停留门限", int(cfg.get("dwell_sec", 60)), 5, 600, "秒",
            "同一个窗口连续停留多久才看（切窗口太频繁不看）", "dwell_sec")
        self._sw_idle = self._pro_spin_row(
            sec, "闲置门限", int(cfg.get("min_idle_sec", 30)), 5, 600, "秒",
            "你多久没动键鼠才看（正在打字时别打扰）", "min_idle_sec")
        sec.body_add(self._sub_hint(
            "注意：以上是「主动看屏」独立的频控，与上方「主动搭话」的"
            "冷却/每日上限互不影响。"))

    def _build_sw_whitelist(self, sec, cfg):
        """④ 窗口白名单输入 + 黑名单只读展示。"""
        _wlrow = self._settings_runtime['QHBoxLayout']()
        _wlrow.setSpacing(8)
        _wlrow.addWidget(self._settings_runtime['QLabel']("只看这些窗口"))
        self._sw_white = self._settings_runtime['QLineEdit'](
            ", ".join(cfg.get("whitelist") or []))
        self._sw_white.setPlaceholderText("留空 = 不限制；例如 code.exe, *bilibili*")
        self._sw_white.editingFinished.connect(self._sw_save_whitelist)
        _wlrow.addWidget(self._sw_white, 1)
        sec.body_add_layout(_wlrow)
        sec.body_add(self._sub_hint(
            "逗号分隔。支持通配符 * 和 ?；写「标题:关键词」可只匹配窗口标题。"))

        # 黑名单（只读展示，敏感词不建议用户改掉）
        _bl = cfg.get("blacklist") or []
        if _bl:
            sec.body_add(self._sub_hint(
                "已自动跳过这些窗口：" + "、".join(str(x) for x in _bl[:8])))

    def _build_sw_status(self, sec):
        """⑤ 状态摘要行。"""
        self._sw_status = self._settings_runtime['QLabel']("")
        self._sw_status.setStyleSheet(ui_style.HINT)
        sec.body_add(self._sw_status)
        self._sw_refresh_status()

    def _build_mood_panel(self, lay):
        """⑥ 她现在的状态（放最后：参考信息，非配置项）。"""
        self._pro_line(lay)
        _msec = self._pro_section(lay, "她现在的状态", expanded=False)
        _msec.body_add(self._sub_hint("仅展示当前状态，不可修改。"))
        self._pro_mood = self._settings_runtime['QLabel']("")
        self._pro_mood.setTextFormat(
            self._settings_runtime['Qt'].TextFormat.RichText)
        self._pro_mood.setWordWrap(True)
        self._pro_mood.setStyleSheet(
            "background:#fafbfc;border:1px solid #eef1f6;"
            "border-radius:8px;padding:10px;")
        _msec.body_add(self._pro_mood)
        _mbtn = self._settings_runtime['QPushButton']("刷新")
        _mbtn.setFixedWidth(64)
        _mbtn.clicked.connect(self._pro_refresh_mood)
        _msec.body_add(_mbtn)
        _msec.body_add(self._sub_hint(
            "想念 / 社交 / 好奇 是驱动她开口的三个需求，随时间累积；"
            "你和她互动会降低。冲动值超过阈值她才会考虑说话。"))
        self._pro_refresh_mood()

    def _sw_refresh_status(self):
        """状态摘要：已关闭 / 今日 N/M 次 / 冷却剩余。"""
        try:
            cfg = self.app.screen_watch_cfg()
            st = getattr(self.app, "_sw_state", None)
            if not cfg.get("enabled"):
                self._sw_status.setText("已关闭")
                self._sw_status.setStyleSheet(ui_style.HINT)
                return
            used = int(getattr(st, "used_today", 0) or 0)
            mx = int(cfg.get("daily_cap") or 0)
            mode = cfg.get("mode", "passive")
            _mname = {"passive": "被动", "active": "主动", "quiet": "安静"}.get(mode, mode)
            if mode == "quiet":
                self._sw_status.setText("安静模式 · 不会自动看屏")
                self._sw_status.setStyleSheet(ui_style.HINT)
                return
            self._sw_status.setText("模式：%s · 今日 %d/%d 次" % (_mname, used, mx))
            self._sw_status.setStyleSheet(ui_style.OK)
        except Exception:
            pass

    def _sw_save(self, patch):
        """保存主动看屏配置（秒/分钟换算在这里处理）。"""
        try:
            cur = self.app.screen_watch_cfg()
            # 分钟字段换算成秒
            if "cooldown_sec_min" in patch:
                patch = dict(patch)
                patch["cooldown_sec"] = int(patch.pop("cooldown_sec_min")) * 60
            cur.update(patch)
            self.app.cfg["proactive_screen"] = self._settings_runtime['PS'].normalize_cfg(cur)
            self.app.save_cfg()
            self._sw_refresh_status()
            # 开/关时立即启停定时器，不用重启程序
            self._sw_sync_timer()
            return True
        except Exception as ex:
            try:
                self._settings_runtime['log']("[主动看屏] 保存失败: %s: %s"
                    % (type(ex).__name__, ex))
            except Exception:
                pass
            return False

    def _sw_save_whitelist(self):
        """白名单单独保存（逗号分隔 → list）。"""
        try:
            raw = (self._sw_white.text() or "").strip()
            items = [x.strip() for x in raw.replace("，", ",").split(",") if x.strip()]
            self._sw_save({"whitelist": items})
        except Exception:
            pass

    def _sw_sync_timer(self):
        """配置变化后立即同步定时器状态。"""
        try:
            timer = getattr(self.app, "_screen_watch_timer", None)
            if timer is None:
                return
            on = bool(self.app.screen_watch_cfg().get("enabled"))
            if on and not timer.isActive():
                timer.start(8000)
            elif not on and timer.isActive():
                timer.stop()
        except Exception:
            pass

    def _pro_refresh_mood(self):
        """刷新情绪状态面板（P2）。

        数据来源：needs_engine 的实时快照 + RuntimeState 的渴望度/计数。
        任何一步取不到都渲染空串，不影响设置页。
        """
        try:
            from petcore import proactive_mood_panel as MP
            snap = {}
            impulse = None
            desire = None
            used = None
            dmax = None
            cooldown = None

            # ① 需求快照（引擎可能在首次 tick 前还不存在）
            try:
                eng = getattr(self.app, "_pro_needs_engine", None)
                if eng is not None:
                    snap = eng.snapshot()
            except Exception:
                snap = {}

            # ② 渴望度 / 今日计数
            try:
                st = getattr(self.app, "_pro_state", None)
                if st is not None:
                    desire = float(getattr(st, "desire", 0.0) or 0.0)
            except Exception:
                pass
            try:
                if getattr(self.app, "_care", None) is not None:
                    used = self.app._care.used_today("chat")
            except Exception:
                pass

            # ③ 配置里的上限与冷却
            try:
                cfg = self.app.proactive_cfg()
                dmax = int(cfg.get("daily_max") or 0)
                cooldown = self.app._proactive_cooldown_left(cfg)
            except Exception:
                pass

            # ④ 冲动值：优先用上次 tick 记下的，没有就不显示
            try:
                info = getattr(self.app, "_pro_last_impulse", None)
                if info is not None:
                    impulse = float(info)
            except Exception:
                pass

            html = MP.render(snap, impulse=impulse, desire=desire,
                             cooldown_left=cooldown, used_today=used,
                             daily_max=dmax)
            if not html:
                html = ('<span style="color:#8a8f9c;font-size:11px;">'
                        '暂无数据（她还没开始计时，或主动搭话未启用）</span>')
            self._pro_mood.setText(html)
        except Exception as ex:
            try:
                self._settings_runtime['log'](
                    "[主动] 刷新情绪面板失败: %s: %s"
                    % (type(ex).__name__, ex),
                    self._settings_runtime['logging'].DEBUG)
            except Exception:
                pass

    def _pro_line(self, lay):
        """各段已由独立卡片分隔，不再额外插入横线。"""
        return

    def _pro_section(self, lay, title, expanded=True):
        sec = self._settings_runtime['CollapsibleSection'](title, expanded=expanded)
        lay.addWidget(sec)
        return sec

    def _pro_sub_title(self, text):
        w = self._settings_runtime['QLabel'](text)
        fg = self._theme().get("fg", "#2c3040")
        w.setStyleSheet("color:%s;font-size:12px;font-weight:600;margin-top:4px;" % fg)
        return w

    def _pro_threshold_pair(self, sec, cfg):
        """发呆 / 离开阈值：只保留数字框，两者联动。

        离开阈值必须大于发呆阈值：改发呆导致冲突时把离开顶到 发呆+5；
        改离开导致冲突时把发呆压到 离开-5（不小于 1）。
        返回 (发呆框, 离开框)。
        """
        idle = self._settings_runtime['QSpinBox']()
        idle.setRange(1, 60)
        idle.setSuffix(" 分钟")
        idle.setFixedWidth(110)
        idle.setAlignment(self._settings_runtime['Qt'].AlignmentFlag.AlignRight | self._settings_runtime['Qt'].AlignmentFlag.AlignVCenter)
        idle.setValue(max(1, int(cfg.get("idle_min") or 10)))
        sec.body_add(self._pro_form_row(
            "发呆阈值", idle, "多久没动算发呆（实际有 ±20% 浮动）"))

        away = self._settings_runtime['QSpinBox']()
        away.setRange(2, 180)
        away.setSuffix(" 分钟")
        away.setFixedWidth(110)
        away.setAlignment(self._settings_runtime['Qt'].AlignmentFlag.AlignRight | self._settings_runtime['Qt'].AlignmentFlag.AlignVCenter)
        away.setValue(max(2, int(cfg.get("away_min") or 20)))
        sec.body_add(self._pro_form_row(
            "离开阈值", away, "多久没动算离开。必须大于发呆阈值，改一个会自动调整另一个。"))

        GAP = 5
        guard = {"busy": False}

        def on_idle(v):
            if guard["busy"]:
                return
            guard["busy"] = True
            try:
                if away.value() <= v:
                    away.setValue(min(away.maximum(), v + GAP))
                self._pro_save({"idle_min": int(v),
                                "away_min": int(away.value())})
            finally:
                guard["busy"] = False

        def on_away(v):
            if guard["busy"]:
                return
            guard["busy"] = True
            try:
                if v <= idle.value():
                    idle.setValue(max(1, v - GAP))
                self._pro_save({"idle_min": int(idle.value()),
                                "away_min": int(v)})
            finally:
                guard["busy"] = False

        idle.valueChanged.connect(on_idle)
        away.valueChanged.connect(on_away)
        return idle, away

    # 驱动权重：四个维度，改一个自动归一化其余三个
    _DRIVE_SPECS = (
        ("relatedness", "想连接", "有多想和你说话。拆给「想念」和「社交」两个需求"),
        ("curiosity", "想理解", "对你正在做什么的好奇心"),
        ("play", "想尝试", "想逗你、想玩闹的冲动"),
        ("meaning", "想明白", "想搞懂自己存在的意义（占比越高越容易说深沉的话）"),
    )

    def _pro_drives_editor(self, sec, drives):
        """四维驱动权重编辑器。

        权重是相对值，保存前自动归一化到和为 1，用户怎么调都不会坏。
        下方实时显示归一化后的「想念/社交/好奇」实际生效值。
        """
        cur = dict(drives or {})
        sliders = {}
        labels = {}

        for key, name, desc in self._DRIVE_SPECS:
            try:
                v0 = float(cur.get(key, 0.25))
            except Exception:
                v0 = 0.25
            wrap = self._settings_runtime['QWidget']()
            h = self._settings_runtime['QHBoxLayout'](wrap)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(8)
            s = self._settings_runtime['QSlider'](
                self._settings_runtime['Qt'].Orientation.Horizontal)
            s.setRange(0, 100)
            s.setSingleStep(5)
            s.setPageStep(10)
            s.setValue(int(round(max(0.0, min(1.0, v0)) * 100)))
            s.setMinimumWidth(150)
            lab = self._settings_runtime['QLabel']("%d%%" % s.value())
            lab.setFixedWidth(44)
            lab.setAlignment(self._settings_runtime['Qt'].AlignmentFlag.AlignRight
                             | self._settings_runtime['Qt'].AlignmentFlag.AlignVCenter)
            lab.setStyleSheet(ui_style.LINK)
            h.addWidget(s, 1)
            h.addWidget(lab, 0)
            sec.body_add(self._pro_form_row(name, wrap, desc))
            sliders[key] = s
            labels[key] = lab

        # 归一化结果提示
        self._pro_drives_hint = self._settings_runtime['QLabel']("")
        self._pro_drives_hint.setWordWrap(True)
        self._pro_drives_hint.setStyleSheet(
            "color:#8a8f9c;font-size:11px;margin-left:2px;")
        sec.body_add(self._pro_drives_hint)

        def _collect():
            """收集并归一化（和为 0 时回落默认）。"""
            raw = {}
            for key, _n, _d in self._DRIVE_SPECS:
                raw[key] = max(0.0, min(1.0, sliders[key].value() / 100.0))
            tot = sum(raw.values())
            if tot <= 0:
                return {"relatedness": 0.45, "curiosity": 0.30,
                        "play": 0.15, "meaning": 0.10}
            return {k: round(v / tot, 3) for k, v in raw.items()}

        def _refresh():
            """刷新实际生效的想念/社交/好奇（与 needs_engine 同算法）。"""
            try:
                d = _collect()
                rel = d["relatedness"]
                miss = rel * 0.625
                social = rel * 0.375
                curious = (d["curiosity"] + d["play"] + d["meaning"]) * 0.4
                tot = miss + social + curious
                if tot > 0:
                    miss, social, curious = miss / tot, social / tot, curious / tot
                _raw_sum = sum(max(0, sliders[k].value())
                               for k, _n, _d in self._DRIVE_SPECS)
                self._pro_drives_hint.setText(
                    "实际生效：想念 %.0f%% · 社交 %.0f%% · 好奇 %.0f%%"
                    "\n四个滑块是相对值（当前合计 %d%%），"
                    "按比例折算成上面三项；调高一个等于相对压低其余三个。"
                    % (miss * 100, social * 100, curious * 100, _raw_sum))
            except Exception:
                pass

        def _on(_v):
            for key, _n, _d in self._DRIVE_SPECS:
                labels[key].setText("%d%%" % sliders[key].value())
            self._pro_save({"drives": _collect()})
            _refresh()

        for key, _n, _d in self._DRIVE_SPECS:
            sliders[key].valueChanged.connect(_on)
        _refresh()
        return sliders

    def _pro_pct_row(self, sec, label, value, desc):
        """百分比滑块（0~100%）+ i 说明图标。用于 fire_prob 这类 0~1 的小数配置。"""
        wrap = self._settings_runtime['QWidget']()
        h = self._settings_runtime['QHBoxLayout'](wrap)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        s = self._settings_runtime['QSlider'](self._settings_runtime['Qt'].Orientation.Horizontal)
        s.setRange(0, 100)
        s.setSingleStep(5)
        s.setPageStep(10)
        s.setValue(int(round(float(value) * 100)))
        s.setMinimumWidth(160)
        lab = self._settings_runtime['QLabel']("%d%%" % s.value())
        lab.setFixedWidth(44)
        lab.setAlignment(self._settings_runtime['Qt'].AlignmentFlag.AlignRight
                         | self._settings_runtime['Qt'].AlignmentFlag.AlignVCenter)
        lab.setStyleSheet(ui_style.LINK)
        self._pro_fire_prob_label = lab
        h.addWidget(s, 1)
        h.addWidget(lab, 0)
        sec.body_add(self._pro_form_row(label, wrap, desc))

        # 实际开口概率提示：fire_prob 只是两道闸中的一道，
        # 还要过「冲动阈值」才有机会真发。用户调 50% 以为是一半，
        # 实际远低于此 —— 这行把真实概率算给他看。
        self._pro_real_prob_hint = self._settings_runtime['QLabel']("")
        self._pro_real_prob_hint.setWordWrap(True)
        self._pro_real_prob_hint.setStyleSheet(
            "color:#8a8f9c;font-size:11px;margin-left:2px;")
        sec.body_add(self._pro_real_prob_hint)
        self._pro_refresh_real_prob(s.value())

        def _on(v):
            lab.setText("%d%%" % v)
            self._pro_save({"fire_prob": max(0.0, min(1.0, v / 100.0))})
            self._pro_refresh_real_prob(v)

        s.valueChanged.connect(_on)
        return s

    def _pro_refresh_real_prob(self, fire_pct):
        """显示「实际开口概率」= fire_prob × 过冲动阈值的概率估算。"""
        try:
            # 冲动值近似均匀分布在 0~1（needs_engine 的权重归一后大致如此），
            # 阈值 T 的通过率约为 (1 - T)。
            th = 0.0
            try:
                th = float((self.app.cfg.get("proactive_ai") or {})
                           .get("impulse_threshold") or 0.0)
            except Exception:
                th = 0.0
            if th <= 0:
                th = 0.45        # needs_engine 的默认阈值
            pass_rate = max(0.0, min(1.0, 1.0 - th))
            real = (fire_pct / 100.0) * pass_rate
            self._pro_real_prob_hint.setText(
                "实际开口概率约 %.0f%%（还要过冲动阈值 %.0f%%）"
                % (real * 100, th * 100))
        except Exception:
            pass

    def _pro_spin_row(self, sec, label, value, lo, hi, suffix, desc, key):
        """数字框 + i 说明图标（原「频率控制」控件，去掉滑条）。返回数字框。"""
        box = self._settings_runtime['QSpinBox']()
        box.setRange(lo, hi)
        box.setSingleStep(1)
        box.setValue(int(value))
        box.setFixedWidth(110)
        box.setSuffix(" " + suffix)
        box.setAlignment(self._settings_runtime['Qt'].AlignmentFlag.AlignRight | self._settings_runtime['Qt'].AlignmentFlag.AlignVCenter)
        sec.body_add(self._pro_form_row(label, box, desc))
        box.valueChanged.connect(lambda v: self._pro_save({key: int(v)}))
        return box

    def _pro_form_row(self, label, widget, desc=""):
        """一行：左标签（固定宽）+ 左对齐控件 + 柔和说明。"""
        R = self._settings_runtime
        row = R['QWidget']()
        h = R['QHBoxLayout'](row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(10)
        lab = R['QLabel'](label)
        lab.setFixedWidth(96)
        lab.setAlignment(R['Qt'].AlignmentFlag.AlignLeft | R['Qt'].AlignmentFlag.AlignVCenter)
        h.addWidget(lab)
        fixed_w = widget.maximumWidth() < 1000000
        h.addWidget(widget, 0 if fixed_w else 1)
        if desc:
            if fixed_w:
                hint = self._sub_hint(desc)
                h.addWidget(hint, 1)
            else:
                h.addWidget(self._info_btn(label, desc), 0)
        elif fixed_w:
            h.addStretch(1)
        return row

    def _pro_word_editor(self, lay, words, on_save):
        """多行关键词编辑（一行一个）。lay 可以是布局或 CollapsibleSection。

        返回 QPlainTextEdit。
        """
        ed = self._settings_runtime['QTextEdit']()
        ed.setMinimumHeight(64)
        ed.setPlainText("\n".join(str(w) for w in words))
        ed.textChanged.connect(lambda: on_save(
            [x.strip() for x in ed.toPlainText().split("\n") if x.strip()]))
        if hasattr(lay, "body_add"):
            lay.body_add(ed)
        else:
            lay.addWidget(ed)
        return ed

    def _pro_render_sessions(self, sessions):
        while self._pro_sessions_lay.count():
            it = self._pro_sessions_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()
        self._pro_sessions = self._settings_runtime['copy'].deepcopy(sessions)
        self._pro_session_controls = []
        for idx, s in enumerate(self._pro_sessions):
            row = self._settings_runtime['QWidget']()
            h = self._settings_runtime['QHBoxLayout'](row)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(4)

            # ---- 时间框（固定宽度，保证 09:00 完整显示）----
            st = self._settings_runtime['QLineEdit'](str(s.get("start") or "09:00"))
            st.setFixedWidth(72)
            st.setAlignment(self._settings_runtime['Qt'].AlignmentFlag.AlignCenter)
            en = self._settings_runtime['QLineEdit'](str(s.get("end") or "18:00"))
            en.setFixedWidth(72)
            en.setAlignment(self._settings_runtime['Qt'].AlignmentFlag.AlignCenter)
            h.addWidget(self._settings_runtime['QLabel']("从"))
            h.addWidget(st)
            h.addWidget(self._settings_runtime['QLabel']("到"))
            h.addWidget(en)

            # ---- 跨夜 / 非法提示（灰字「次日」或标红）----
            st_txt = (st.text() or "").strip()
            en_txt = (en.text() or "").strip()
            oob = self._pro_time_state(st_txt, en_txt)
            tip = self._settings_runtime['QLabel'](oob[1])
            tip.setFixedWidth(46)
            if oob[0] == "cross":
                tip.setStyleSheet(ui_style.HINT)
            elif oob[0] == "equal":
                tip.setStyleSheet(ui_style.ERROR)
            else:
                tip.setStyleSheet(ui_style.HINT)
            h.addWidget(tip)
            if oob[0] == "equal":
                for w2 in (st, en):
                    w2.setStyleSheet("border:1px solid #d93025;border-radius:4px;")
            else:
                for w2 in (st, en):
                    w2.setStyleSheet("")

            # ---- 星期：7 个紧凑切换按钮 ----
            days = set(s.get("days") or [])
            day_buttons = []
            for di, dn in enumerate(("一", "二", "三", "四", "五", "六", "日")):
                b = self._settings_runtime['QPushButton'](dn)
                b.setCheckable(True)
                b.setFixedSize(28, 24)
                b.setChecked(di in days)
                b.setCursor(self._settings_runtime['Qt'].CursorShape.PointingHandCursor)
                b.setStyleSheet(
                    "QPushButton{border:1px solid #dfe3ec;border-radius:4px;"
                    "font-size:11px;background:#ffffff;color:#5a6070;padding:0;}"
                    "QPushButton:checked{background:#5686fe;color:#ffffff;"
                    "border:1px solid #5686fe;}")
                b.toggled.connect(
                    lambda on, i=idx, d=di: self._pro_toggle_day(i, d, on))
                day_buttons.append(b)
                h.addWidget(b)

            h.addStretch(1)
            rm = self._settings_runtime['QPushButton']("删除")
            rm.setFixedWidth(56)
            rm.clicked.connect(lambda _=False, i=idx: self._pro_del_session(i))
            h.addWidget(rm)

            st.editingFinished.connect(
                lambda i=idx, w=st: self._pro_set_session_time(i, "start", w.text()))
            en.editingFinished.connect(
                lambda i=idx, w=en: self._pro_set_session_time(i, "end", w.text()))
            self._pro_sessions_lay.addWidget(row)
            self._pro_session_controls.append((st, en, day_buttons))

    def _pro_add_evening_weekend(self):
        """一键追加工作日晚上（19:00-22:00）与周末（10:00-22:00），已有则跳过。"""
        presets = [
            {"start": "19:00", "end": "22:00", "days": [0, 1, 2, 3, 4]},
            {"start": "10:00", "end": "22:00", "days": [5, 6]},
        ]
        existing = list(getattr(self, "_pro_sessions", []) or [])
        added = False
        for p in presets:
            dup = any(
                s.get("start") == p["start"] and s.get("end") == p["end"]
                and sorted(s.get("days") or []) == p["days"]
                for s in existing
            )
            if not dup:
                existing.append(dict(p))
                added = True
        if added:
            self._pro_sessions = existing
            self._pro_save({"sessions": self._pro_sessions})
            self._pro_render_sessions(self._pro_sessions)

    def _pro_toggle_day(self, idx, day, on):
        if idx >= len(getattr(self, "_pro_sessions", [])):
            return
        sessions = self._settings_runtime['copy'].deepcopy(self._pro_sessions)
        days = set(sessions[idx].get("days") or [])
        if on:
            days.add(day)
        else:
            days.discard(day)
        sessions[idx]["days"] = sorted(days)
        if not self._pro_save({"sessions": sessions}):
            return False
        self._pro_sessions = self._settings_runtime['copy'].deepcopy(self.app.proactive_cfg()["sessions"])
        return True

    def _pro_set_session_time(self, idx, key, text):
        if idx >= len(getattr(self, "_pro_sessions", [])):
            return
        t = (text or "").strip()
        if not self._settings_runtime['re'].match(r"^\d{1,2}:\d{2}$", t):
            self._pro_save_error("时间格式应为 HH:MM，输入已保留。")
            return False
        hh, mm = t.split(":")
        if int(hh) > 23 or int(mm) > 59:
            self._pro_save_error("时间应为 00:00–23:59，输入已保留。")
            return False
        t = "%02d:%02d" % (int(hh), int(mm))
        # 结束时间 == 开始时间：禁止保存（检测逻辑会跳过该段）
        other_key = "end" if key == "start" else "start"
        other = str(self._pro_sessions[idx].get(other_key) or "")
        if t == other:
            self._pro_save_error("开始和结束时间不能相同，输入已保留。")
            return False
        sessions = self._settings_runtime['copy'].deepcopy(self._pro_sessions)
        sessions[idx][key] = t
        if not self._pro_save({"sessions": sessions}):
            return False
        self._pro_sessions = self._settings_runtime['copy'].deepcopy(self.app.proactive_cfg()["sessions"])
        self._pro_render_sessions(self._pro_sessions)
        return True

    def _pro_add_session(self):
        cur = self._settings_runtime['copy'].deepcopy(getattr(self, "_pro_sessions", []) or [])
        cur.append({"start": "09:00", "end": "18:00", "days": [0, 1, 2, 3, 4]})
        if not self._pro_save({"sessions": cur}):
            return False
        self._pro_render_sessions(self.app.proactive_cfg()["sessions"])
        return True

    def _pro_del_session(self, idx):
        cur = self._settings_runtime['copy'].deepcopy(getattr(self, "_pro_sessions", []) or [])
        if 0 <= idx < len(cur):
            cur.pop(idx)
        if not cur:
            cur = [{"start": "09:00", "end": "18:00", "days": [0, 1, 2, 3, 4]}]
        if not self._pro_save({"sessions": cur}):
            return False
        self._pro_render_sessions(self.app.proactive_cfg()["sessions"])
        return True

    def _pro_save(self, patch):
        try:
            saved = self.app.save_proactive_cfg(patch)
            if saved is False:
                self._pro_sync_values()
                self._pro_save_error()
                return False
            self._setting_feedback(True)
            self._pro_refresh_status()
            return True
        except Exception as ex:
            self._settings_runtime['log']("[设置] 保存主动搭话配置失败: %s" % type(ex).__name__, self._settings_runtime['logging'].WARNING)
            self._pro_sync_values()
            self._pro_save_error()
            return False

    def _pro_save_error(self, message="保存失败，原主动搭话设置仍生效；文本输入已保留，请重试。"):
        self._setting_feedback(False, message)
        self._pro_status.setText(message)
        self._pro_status.setStyleSheet("color:#c0392b;font-size:11px;")
        self._pro_status.setWordWrap(True)

    def _pro_sync_values(self):
        """失败只恢复开关/数值/星期，不重建时间行或覆盖文本草稿。"""
        cfg = self.app.proactive_cfg()
        controls = [(self._pro_enable_box, cfg["enabled"], "setChecked"),
                    (self._pro_welcome, cfg["welcome_enabled"], "setChecked"),
                    (self._pro_send_title, cfg["send_title"], "setChecked"),
                    (self._pro_idle, cfg["idle_min"], "setValue"),
                    (self._pro_away, cfg["away_min"], "setValue"),
                    (self._pro_cool, cfg["cooldown_min"], "setValue"),
                    (self._pro_daily, cfg["daily_max"], "setValue"),
                    (self._pro_fire_prob, round(cfg["fire_prob"] * 100), "setValue"),
                    (self._pro_test_real, self.app.cfg.get("proactive_test_real")
                     if isinstance(self.app.cfg.get("proactive_test_real"), bool) else True, "setChecked")]
        for session, (_start, _end, buttons) in zip(cfg["sessions"], self._pro_session_controls):
            controls.extend((button, day in session["days"], "setChecked") for day, button in enumerate(buttons))
        for widget, value, setter in controls:
            blocked = widget.blockSignals(True)
            getattr(widget, setter)(value)
            widget.blockSignals(blocked)
        self._pro_fire_prob_label.setText("%d%%" % self._pro_fire_prob.value())

    def _pro_set_private(self, words):
        return self._pro_save({"private_words": words})

    def _pro_set_skip(self, words):
        return self._pro_save({"skip_words": words})

    def _pro_on_prompt_edited(self):
        return self._pro_save({"prompt": self._pro_prompt.toPlainText()})

    def _pro_reset_skip(self):
        import proactive as _P
        if not self._pro_save({"skip_words": list(_P.DEFAULT_SKIP_WORDS)}):
            return False
        self._pro_skip.blockSignals(True)
        self._pro_skip.setPlainText("\n".join(_P.DEFAULT_SKIP_WORDS))
        self._pro_skip.blockSignals(False)
        return True

    def _pro_reset_prompt(self):
        import proactive as _P
        if not self._pro_save({"prompt": _P.DEFAULT_PROMPT}):
            return False
        self._pro_prompt.blockSignals(True)
        self._pro_prompt.setPlainText(_P.DEFAULT_PROMPT)
        self._pro_prompt.blockSignals(False)
        return True

    def _pro_reset_welcome(self):
        import proactive as _P
        if not self._pro_save({"welcome_prompt": _P.DEFAULT_WELCOME_PROMPT}):
            return False
        self._pro_welcome_prompt.blockSignals(True)
        self._pro_welcome_prompt.setPlainText(_P.DEFAULT_WELCOME_PROMPT)
        self._pro_welcome_prompt.blockSignals(False)
        return True

    def _pro_set_test_real(self, on):
        if not self._save_settings({"proactive_test_real": bool(on)}):
            self._pro_sync_values()
            self._pro_save_error()
            return False
        self._pro_refresh_status()
        return True

    def _pro_set_test_out(self, text, color="#2f3542"):
        try:
            self._pro_test_out.setText(text)
            self._pro_test_out.setStyleSheet(
                "color:%s;font-size:11px;background:#f5f7fb;"
                "border-radius:6px;padding:8px;" % color)
            self._pro_test_out.setVisible(bool(text))
        except Exception:
            pass

    def _pro_run_test(self, welcome=False):
        """测试：忽略时间段/阈值/冷却，直接调一次模型。

        分四段：前置检查 → 组装消息 → 置测试态 → 起线程。
        """
        if getattr(self, "_pro_testing", False):
            return
        cfg = self.app.proactive_cfg()
        ready, base, key, model = self.app._proactive_chat_ready()
        if not ready:
            self._pro_set_test_out(
                "✗ 聊天 Key / 地址 / 模型还没配好，先去「聊天」页配置并点「测试」。",
                "#c0392b")
            return

        req = self._pro_build_test_messages(cfg, welcome)
        self._pro_test_begin(req["info"])
        shot_img = self._pro_test_shot()

        self._pro_test_seq = getattr(self, "_pro_test_seq", 0) + 1
        seq = self._pro_test_seq
        import threading
        threading.Thread(
            target=lambda: self._pro_test_work(
                seq, req, shot_img, base, key, model), daemon=True).start()

    def _pro_build_test_messages(self, cfg, welcome):
        """取前台窗口 + 组装 system/user。返回 dict。"""
        import proactive as _P
        # 取当前前台窗口（测试不看时间段）
        try:
            _h, _proc, _title = _P.foreground_window()
            info = {"proc": _proc, "title": _title, "hwnd": _h}
        except Exception:
            info = {"proc": "", "title": "", "hwnd": 0}

        # 组装消息：用当前配置的提示词与阈值（假装刚发呆到阈值）
        idle_sec = max(60, int(cfg.get("idle_min") or 10) * 60)
        recent = []
        try:
            recent = list(getattr(self.app._pro_state, "recent", []) or [])
        except Exception:
            pass
        if welcome:
            system, user = _P.build_welcome_messages(cfg, info, recent)
        else:
            system, user = _P.build_messages(cfg, info, idle_sec, recent)
        # 预览要发送的内容（可折叠显示在结果里）
        preview = user if len(user) <= 300 else user[:300] + "…"
        return {"info": info, "system": system, "user": user,
                "preview": preview, "welcome": welcome}

    def _pro_test_begin(self, info):
        """置测试态：禁用按钮、显示取消、写提示。"""
        self._pro_testing = True
        self._pro_test_btn.setEnabled(False)
        self._pro_test_welcome_btn.setEnabled(False)
        self._pro_test_cancel_btn.show()
        self._pro_test_cancel_btn.setEnabled(True)
        self._pro_set_test_out(
            "…正在调用模型（前台：%s）" % (info.get("proc") or "未知"), "#8a8f9c")

    def _pro_test_shot(self):
        """截全屏（与正式触发一致）。失败返回 None。"""
        shot_img = None
        try:
            from PySide6.QtCore import QBuffer, QIODevice
            from PySide6.QtWidgets import QApplication as _QA
            screen = _QA.screenAt(_QA.primaryScreen().geometry().center()) or \
                _QA.primaryScreen()
            pix = screen.grabWindow(0)
            if pix and not pix.isNull():
                buf = QBuffer()
                buf.open(QIODevice.OpenModeFlag.WriteOnly)
                pix.save(buf, "PNG")
                from PIL import Image as _PIL
                shot_img = _PIL.open(
                    self._settings_runtime['io'].BytesIO(
                        bytes(buf.data()))).convert("RGB")
                buf.close()
        except Exception:
            shot_img = None
        return shot_img

    def _pro_test_work(self, seq, req, shot_img, base, key, model):
        """线程主体：可选视觉观察 → 调聊天模型 → 回报结果。"""
        import proactive as _P
        t0 = self._settings_runtime['time'].time()
        observe_text = self._pro_test_observe(shot_img, req["info"], _P)
        user2 = req["user"] + ("\n\n【屏幕观察】\n" + observe_text
                               if observe_text else "")
        text, err = _P.call_chat(base, key, model, req["system"], user2,
                                 timeout=PROACTIVE_TEST)
        dt = self._settings_runtime['time'].time() - t0
        if seq != getattr(self, "_pro_test_seq", 0):
            return          # 已取消/作废
        self._pro_test_done.emit(seq, text, err, dt, req["preview"],
                                 req["welcome"],
                                 bool(self._pro_test_real.isChecked()))

    def _pro_test_observe(self, shot_img, info, _P):
        """用视觉页配置做一次观察。返回观察文本（失败为空串）。"""
        if shot_img is None:
            return ""
        try:
            _ls = self.app.cfg.get("look_screen") or {}
            _vb = (_ls.get("vision_base") or "").strip()
            _vk = (_ls.get("vision_key") or "").strip()
            _vm = (_ls.get("vision_model") or "").strip()
            if not (_vb and _vk and _vm):
                return ""
            from petcore.consts import LOOK_SCREEN_QUALITY_DEFAULT
            du = _P.shrink_for_vision(
                shot_img, max_side=1024,
                quality=int(_ls.get("quality") or LOOK_SCREEN_QUALITY_DEFAULT))
            omsg = _P.build_observe_messages(info, du)
            if not omsg:
                return ""
            obs, _oerr = _P.call_chat(
                _vb, _vk, _vm, "", omsg,
                timeout=LOOK_VISION, max_tokens=200, temperature=0.2)
            return obs.strip() if obs else ""
        except Exception:
            return ""

    def _pro_cancel_test(self):
        self._pro_test_seq = getattr(self, "_pro_test_seq", 0) + 1
        self._pro_testing = False
        self._pro_test_btn.setEnabled(True)
        self._pro_test_welcome_btn.setEnabled(True)
        self._pro_test_cancel_btn.hide()
        self._pro_set_test_out("已取消（已发出的请求无法中断，结果会被丢弃）",
                               "#8a8f9c")

    def _pro_refresh_status(self):
        """顶部状态摘要：已关闭 / 当前不在工作时间段 / 工作时间内 · 今日 N/M 次。"""
        try:
            cfg = self.app.proactive_cfg()
            if not cfg.get("enabled"):
                self._pro_status.setText("已关闭")
                self._pro_status.setStyleSheet(ui_style.HINT)
                return
            inside = False
            try:
                import proactive as _P
                inside, _seg = _P.in_work_session(cfg)
            except Exception:
                pass
            if not inside:
                self._pro_status.setText("当前不在工作时间段")
                self._pro_status.setStyleSheet(ui_style.HINT)
                return
            st = getattr(self.app, "_pro_state", None)
            used = int(getattr(st, "used", 0) or 0)
            mx = int(cfg.get("daily_max") or 0)
            self._pro_status.setText("工作时间内 · 今日 %d/%d 次" % (used, mx))
            self._pro_status.setStyleSheet(ui_style.OK)
        except Exception:
            pass
