# -*- coding: utf-8 -*-
"""现有SettingsWindow领域方法；配置/窗口/运行状态仍由宿主持有。

原模块全局通过宿主引用读取，保留主题更新与测试替换入口；不反向导入宿主。
"""


class PersonaSettingsPage:

    def _init_persona_widgets(self):
        """预先创建台词状态标签。

        人设编辑框已随「人设」入口一起移除：风格唯一来源是伙伴页的
        声音层。本类只保留台词池生成能力，供伙伴页「台词…」调用。

        这些标签此刻还没进任何布局，**必须显式给 parent 并保持隐藏**：
        无父控件的 QLabel 是顶层窗口，一旦 setVisible(True) 就会以
        带标题栏的迷你窗口弹到桌面上（_chat_last_check 曾因此出过）。
        """
        R = self._settings_runtime
        self._persona_hint = R['QLabel']("", self)
        self._persona_hint.setWordWrap(True)
        self._persona_hint.setStyleSheet(
            "color:#d08a00;font-size:11px;margin-left:2px;")
        self._persona_hint.hide()

        self._persona_lines_status = R['QLabel']("", self)
        self._persona_lines_status.setWordWrap(True)
        self._persona_lines_status.setStyleSheet(
            "color:#8a8f9c;font-size:11px;")
        self._persona_lines_status.hide()

        self._persona_reasons = R['QLabel']("", self)
        self._persona_reasons.setWordWrap(True)
        self._persona_reasons.setStyleSheet(
            "color:#8a8f9c;font-size:11px;background:#f7f8fa;"
            "border-radius:6px;padding:8px;")
        self._persona_reasons.hide()

        # 动作按钮（弹窗里显示，写进设置页也能用）
        self._persona_retry_btn = self._settings_runtime['QPushButton']("重试")
        self._persona_retry_btn.setFixedWidth(64)
        self._persona_retry_btn.clicked.connect(self._regen_persona_lines)
        self._persona_retry_btn.hide()
        self._persona_retry_failed_btn = self._settings_runtime['QPushButton']("重试失败项")
        self._persona_retry_failed_btn.setFixedWidth(96)
        self._persona_retry_failed_btn.clicked.connect(
            self._retry_failed_persona_pools)
        self._persona_retry_failed_btn.hide()
        self._persona_reason_btn = self._settings_runtime['QPushButton']("查看原因")
        self._persona_reason_btn.setFixedWidth(84)
        self._persona_reason_btn.setCheckable(True)
        self._persona_reason_btn.hide()
        self._persona_reset_lines_btn = self._settings_runtime['QPushButton']("恢复默认台词")
        self._persona_reset_lines_btn.clicked.connect(
            self._reset_persona_lines)
        self._persona_regen_btn = self._settings_runtime['QPushButton']("重新生成")
        self._persona_regen_btn.clicked.connect(self._regen_persona_lines)
        # 状态位（原折叠组，已移除；保留占位避免方法报错）
        self._persona_section = None

    def _generate_persona_lines(self, persona_text, only_pools=None):
        """后台按人设生成台词池，完成后写缓存并提示。

        only_pools 非空时只生成这些池（「重试失败项」用）。
        """
        import threading
        try:
            from petcore import persona_lines as PL
        except Exception as ex:
            self._persona_hint.setText("生成失败：%s" % ex)
            return
        _b, _k, _m = self.app._chat_cfg()
        if not (_b and _k and _m):
            self._set_persona_status(
                "未配置聊天模型 Key，请先到「聊天模型」填写", "#d93025")
            return

        # 生成中再次保存：取消上一次
        self._cancel_persona_gen()
        self._persona_gen_seq = getattr(self, "_persona_gen_seq", 0) + 1
        seq = self._persona_gen_seq
        self._persona_gen_busy = True
        self._persona_gen_only = list(only_pools or [])
        self._set_persona_status("生成中… 0/%d" % max(1, len(
            only_pools) if only_pools else len(PL.POOL_SPECS)), "#8a8f9c")
        self._refresh_persona_btns()

        def progress(done, total, msg):
            try:
                if seq != getattr(self, "_persona_gen_seq", 0):
                    return
                self._set_persona_status("生成中… %d/%d" % (done, total),
                                         "#8a8f9c")
            except Exception:
                pass

        def cancelled():
            return seq != getattr(self, "_persona_gen_seq", 0)

        def work():
            try:
                res = PL.generate_all(
                    persona_text, (_b, _k, _m), self._settings_runtime['APP_DIR'],
                    on_progress=progress, only_pools=only_pools,
                    cancel_check=cancelled)
            except Exception as ex:
                self._settings_runtime['log']("[台词] 生成线程异常: %s: %s"
                    % (type(ex).__name__, ex), self._settings_runtime['logging'].ERROR)
                res = {"ok": False, "status": "fail",
                       "reason": "生成失败，已使用默认台词",
                       "total": 0, "done": 0, "failed_pools": [], "pools": {}}
            if seq != getattr(self, "_persona_gen_seq", 0):
                return
            try:
                self._persona_gen_result.emit(res)
            except Exception:
                pass

        threading.Thread(target=work, daemon=True).start()

    def _cancel_persona_gen(self):
        """让进行中的生成作废（结果会被丢弃）。"""
        self._persona_gen_seq = getattr(self, "_persona_gen_seq", 0) + 1
        self._persona_gen_busy = False

    def _set_persona_status(self, text, color="#8a8f9c"):
        try:
            self._persona_lines_status.setText(text or "")
            self._persona_lines_status.setStyleSheet(
                "color:%s;font-size:11px;" % color)
        except Exception:
            pass

    def _refresh_persona_btns(self):
        busy = bool(getattr(self, "_persona_gen_busy", False))
        for name in ("_persona_regen_btn", "_persona_retry_btn",
                     "_persona_retry_failed_btn", "_persona_reason_btn"):
            b = getattr(self, name, None)
            if b is None:
                continue
            try:
                b.setEnabled(not busy)
            except Exception:
                pass
        failed = list(getattr(self, "_persona_failed_pools", []) or [])
        try:
            self._persona_retry_failed_btn.setVisible(bool(failed))
        except Exception:
            pass
        try:
            self._persona_reason_btn.setVisible(bool(failed))
            if not failed:
                self._persona_reasons.hide()
                self._persona_reason_btn.setChecked(False)
        except Exception:
            pass

    def _on_persona_gen_result(self, res):
        """生成完成（主线程）：更新状态行 + 一次性气泡。"""
        self._persona_gen_busy = False
        status = (res or {}).get("status") or "fail"
        done = int((res or {}).get("done") or 0)
        total = int((res or {}).get("total") or 0)
        failed = list((res or {}).get("failed_pools") or [])
        self._persona_failed_pools = failed
        self._refresh_persona_btns()

        if status == "ok":
            self._set_persona_status(
                "台词已按当前人设生成 · %d 个池 · 刚刚" % done, "#1a7f37")
        elif status == "partial":
            self._set_persona_status(
                "已生成 %d/%d 个池 · %d 个使用默认台词"
                % (done, total, len(failed)), "#d08a00")
        elif status == "nokey":
            self._set_persona_status(
                "未配置聊天模型 Key，请先到「聊天模型」填写", "#d93025")
        elif status == "empty":
            self._set_persona_status("未设置人设，使用默认台词", "#8a8f9c")
        else:
            self._set_persona_status(
                res.get("reason") or "生成失败，已使用默认台词", "#d93025")

        # 失败原因改为直接拼进状态行（原因面板随人设入口一起移除）
        if failed:
            try:
                names = "、".join(
                    f.get("pool") if isinstance(f, dict) else str(f)
                    for f in failed)
                self._set_persona_status(
                    "%s（失败池：%s）"
                    % (res.get("reason") or "部分台词生成失败", names),
                    "#d93025")
            except Exception:
                pass

        self._settings_runtime['log']("[台词] 生成结果：%s done=%d/%d failed=%d"
            % (status, done, total, len(failed)))

        # 一次性气泡：设置窗口开着且停在聊天页时不弹
        if status == "ok":
            msg = "新人设的台词准备好啦"
        elif status == "partial":
            msg = "大部分台词好了，有几个没成功"
        else:
            msg = "台词生成失败了，先用默认的"
        self._maybe_persona_bubble(msg)

    def _maybe_persona_bubble(self, msg):
        """按规则决定是否在桌宠上弹一次气泡（程序固定文字，0 token）。"""
        try:
            if not msg:
                return
            # 设置窗口打开且停在聊天页 → 只更新状态行
            if self.isVisible():
                try:
                    row = self.list.currentRow()
                    if 0 <= row < len(self.PAGES) and \
                            self.PAGES[row][0] == "chat":
                        return
                except Exception:
                    pass
            app = self.app
            # 免打扰 / 全屏 → 不弹
            try:
                if app._in_dnd() or app._notification_paused():
                    return
            except Exception:
                pass
            pet = app.main_pet
            if pet is None:
                return
            pet.bubble_inner = False
            pet.bubble_text = msg
            pet.bubble_until = pet.t * self._settings_runtime['TICK'] / 1000.0 + 5.0
            pet.last_line = msg
            pet.update()
        except Exception as ex:
            self._settings_runtime['log']("[台词] 气泡提示失败: %s: %s"
                % (type(ex).__name__, ex), self._settings_runtime['logging'].WARNING)

    def _refresh_persona_lines_status(self, force_text=None):
        """重新打开设置窗口时恢复上次结果。"""
        try:
            from petcore import persona_lines as PL
            from petcore.consts import persona_from_cfg
            p = persona_from_cfg(self.app.cfg)
            if force_text:
                self._set_persona_status(force_text, "#8a8f9c")
                self._persona_failed_pools = []
                self._refresh_persona_btns()
                return
            if not p:
                self._set_persona_status("未设置人设，使用默认台词", "#8a8f9c")
                self._persona_failed_pools = []
                self._refresh_persona_btns()
                return
            lr = PL.load_last_result(self._settings_runtime['APP_DIR'], p)
            if not lr:
                self._set_persona_status("尚未生成台词，点「重新生成」", "#8a8f9c")
                self._persona_failed_pools = []
                self._refresh_persona_btns()
                return
            st = lr.get("status")
            failed = list(lr.get("failed_pools") or [])
            self._persona_failed_pools = failed
            if st == "ok":
                n = len(PL.get_persona_pools(self._settings_runtime['APP_DIR'], p))
                self._set_persona_status(
                    "台词已按当前人设生成 · %d 个池 · %s"
                    % (n, lr.get("time") or ""), "#1a7f37")
            elif st == "partial":
                self._set_persona_status(
                    "已生成 %d/%d 个池 · %d 个使用默认台词"
                    % (lr.get("done") or 0, lr.get("total") or 0, len(failed)),
                    "#d08a00")
            elif st == "cleared":
                self._set_persona_status("已恢复默认台词", "#8a8f9c")
            else:
                self._set_persona_status(
                    lr.get("reason") or "生成失败，已使用默认台词", "#d93025")
            self._refresh_persona_btns()
        except Exception as ex:
            self._settings_runtime['log']("[台词] 恢复状态失败: %s: %s"
                % (type(ex).__name__, ex), self._settings_runtime['logging'].WARNING)

    def _retry_failed_persona_pools(self):
        """只重试失败的池，成功的池保持不动。"""
        failed = list(getattr(self, "_persona_failed_pools", []) or [])
        names = []
        for f in failed:
            if isinstance(f, dict) and f.get("pool"):
                names.append(f["pool"])
            elif isinstance(f, str):
                names.append(f)          # 兼容旧结构
        if not names:
            return
        from petcore.consts import persona_from_cfg
        text = persona_from_cfg(self.app.cfg)
        if not text:
            return
        self._generate_persona_lines(text, only_pools=names)

    def _reset_persona_lines(self):
        """「恢复默认台词」：清缓存，回落中性池（不调模型）。"""
        try:
            from petcore import persona_lines as PL
            from petcore.consts import persona_from_cfg
            p = persona_from_cfg(self.app.cfg)
            if p:
                PL.clear_persona_pools(self._settings_runtime['APP_DIR'], p)
            self._persona_failed_pools = []
            self._set_persona_status("已恢复默认台词", "#8a8f9c")
            self._refresh_persona_btns()
            self.app.say_main("台词已恢复默认")
        except Exception as ex:
            self._settings_runtime['log']("[台词] 恢复默认失败: %s: %s"
                % (type(ex).__name__, ex), self._settings_runtime['logging'].WARNING)

    def _regen_persona_lines(self):
        """按当前伙伴声音层重新生成台词池。"""
        from petcore.consts import persona_from_cfg
        text = persona_from_cfg(self.app.cfg)
        if not text:
            self._set_persona_status(
                "伙伴声音层为空，使用默认台词", "#8a8f9c")
            return
        self._generate_persona_lines(text)
