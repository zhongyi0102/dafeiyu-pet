# -*- coding: utf-8 -*-
"""视觉设置页异步测速、列模型与试拍 Mixin（从 settings_vision.py 拆出）。"""



class VisionTestMixin:

    def _reset_vision_test_ui(self):
        """复位识别中的界面状态（完成/失败/取消/隐藏/关闭都走这里）。"""
        self._vision_testing = False
        # 定时器只在 _test_vision 里创建；窗口在测试前就被隐藏/关闭时
        # 这个属性还不存在，用 getattr 取而不是直接访问。
        _timer = getattr(self, "_vision_deadline_timer", None)
        if _timer is not None:
            try:
                _timer.stop()
            except Exception as ex:
                self._settings_runtime['log']("[%s] %s 失败: %s: %s"
                    % (__name__, "_reset_vision_test_ui", type(ex).__name__, ex),
                    self._settings_runtime['logging'].WARNING)
        self._vision_token = getattr(self, "_vision_token", 0) + 1
        try:
            self._vision_test_btn.setEnabled(True)
            _lb = getattr(self, "_vision_list_btn", None)
            if _lb is not None:
                _lb.setEnabled(True)
            self._vision_cancel_btn.hide()
        except Exception as ex:
            self._settings_runtime['log']("[%s] %s 失败: %s: %s"
                % (__name__, "_reset_vision_test_ui", type(ex).__name__, ex),
                self._settings_runtime['logging'].WARNING)

    def _cancel_vision_test(self):
        """取消识别：立刻复位，旧线程结果会被丢弃。"""
        self._reset_vision_test_ui()
        self._set_vision_status("已取消识别", "info")

    def _clear_vision_cfg(self):
        """清空 Key、地址、模型；**不重置**规则/风格/上限/三项限制。"""
        _side, _qual, _tout = self._limits_from_widget()
        ls = self._vision_cfg_dict()
        ls.update({
            "vision_key": "", "vision_base": "", "vision_model": "",
            # 这些不重置（识别规则也不清）
            "vision_system": self._rule_from_widget(),
            "style": self._style_from_widget(),
            "max_tokens": self._tokens_from_widget(),
            "max_side": _side,
            "quality": _qual,
            "timeout": _tout,
        })
        if not self._save_vision_changes(ls):
            return False
        if getattr(self, "_vision_testing", False):
            self._reset_vision_test_ui()
        self._vision_filling = True
        self.vision_key.clear()
        self.vision_base.clear()
        self._fill_vision_models([])
        self._vision_filling = False
        self._set_vision_status("已清空 Key/地址/模型（规则与其余设置保留）", "info")
        self._refresh_vision_summary()
        return True

    def _reset_vision_defaults(self):
        """恢复默认：高级设置四项 + 识别规则，一起恢复（不动 Key / 地址 / 模型）。

        原来「识别规则」子折叠里有个独立的「恢复默认」，视觉组底部还有一个，
        两个同名按钮容易点错，现合并成一个。
        """
        ans = self._settings_runtime['QMessageBox'].question(
            self, "恢复默认",
            "确定把「高级设置」四项和「识别规则」都恢复成内置默认吗？\n"
            "（不影响视觉 Key / 接口地址 / 模型）",
            self._settings_runtime['QMessageBox'].StandardButton.Yes | self._settings_runtime['QMessageBox'].StandardButton.No,
            self._settings_runtime['QMessageBox'].StandardButton.No)
        if ans != self._settings_runtime['QMessageBox'].StandardButton.Yes:
            return
        ls = self._vision_cfg_dict()
        ls.update(max_tokens=self._settings_runtime['VISION_TOKENS_DEFAULT'], max_side=self._settings_runtime['LOOK_SCREEN_SIDE_DEFAULT'],
                  quality=self._settings_runtime['LOOK_SCREEN_QUALITY_DEFAULT'], timeout=self._settings_runtime['LOOK_SCREEN_TIMEOUT_DEFAULT'],
                  vision_system="")
        if not self._save_vision_changes(ls):
            return False
        self._sync_vision_value_controls()
        blocked = self.vision_rule_edit.blockSignals(True)
        self.vision_rule_edit.setPlainText(self._settings_runtime['VISION_SYSTEM_DEFAULT'])
        self.vision_rule_edit.blockSignals(blocked)
        self._on_vision_rule_edited()
        self._set_vision_status(
            "✓ 高级设置与识别规则均已恢复默认（Key / 地址 / 模型保留）", "ok")
        return True

    def _list_vision_models(self):
        """只列模型，不验证：仅调 /models 和 /models/{id}（都免费，0 token）。

        与 _test_vision 的区别：不发图、不发 chat/completions。
        适合「先看看服务商有哪些模型」的场景。

        分四段：前置检查 → 置态 → 线程主体（取列表 / 排序 / 汇报）。
        """
        if getattr(self, "_vision_testing", False):
            return
        key = (self.vision_key.text() or "").strip()
        if not key:
            self._set_vision_status("✗ 请先填写视觉 Key", "err")
            return
        base = (self.vision_base.text() or "").strip()
        if not base:
            self._set_vision_status(
                "✗ 请先填写接口地址再测试（不自动探测服务商）", "err")
            return

        token = self._vision_list_begin()
        import threading
        threading.Thread(
            target=lambda: self._vision_list_work(base, key, token),
            daemon=True).start()

    def _vision_list_begin(self):
        """置测试态并返回本次 token。"""
        self._vision_testing = True
        self._vision_token = getattr(self, "_vision_token", 0) + 1
        token = self._vision_token
        self._vision_list_btn.setEnabled(False)
        self._vision_test_btn.setEnabled(False)
        self._set_vision_status("读取模型列表…（不发图，0 token）", "info")
        return token

    def _vision_list_work(self, base, key, token):
        """线程主体：取列表 → 排序 → 汇报。"""
        from petcore import vision as V

        def stale():
            return getattr(self, "_vision_token", 0) != token

        try:
            ok, models, err2 = V.list_models(base, key)
            if stale():
                return
            if not ok:
                _why = str(err2 or "").strip()[:90]
                self._vbus.test_done.emit(
                    stale, False,
                    _why or "取不到模型列表（检查接口地址和 Key）",
                    base, [], None)
                return

            caps_models = self._vision_list_caps(base, key, V)
            ranked = self._vision_list_rank(caps_models, models, V)
            if stale():
                return
            if not ranked:
                self._vbus.test_done.emit(
                    stale, False, "服务商没返回可用的视觉模型",
                    base, [], None)
                return
            # 标记为「未验证」：ok=False 但带 found，让下游仍填下拉框
            self._vbus.test_done.emit(
                stale, True, "", base, ranked, len(ranked))
        except Exception as ex:
            self._vbus.test_done.emit(
                stale, False, str(ex)[:80], "", [], None)

    def _vision_list_caps(self, base, key, V):
        """读模型元数据（免费）。失败返回空列表。"""
        caps_models = []
        try:
            cok, details, _ = V.list_model_details(base, key)
            if cok:
                caps_models = details
        except Exception:
            pass
        return caps_models

    def _vision_list_rank(self, caps_models, models, V):
        """排序：能看图的排前面并带能力标签；元数据不可用则退回纯列表。"""
        if not caps_models:
            # 元数据不可用：退回纯列表
            ranked = V.filter_and_rank(models or [])
            self._vision_caps = {}
            self._settings_runtime['log'](
                "[只列模型] 元数据不可用，列出 %d 个（未验证）：%s"
                % (len(ranked), ", ".join(ranked[:8])))
            return ranked

        # 能看图的排前面，并带上能力标签
        vis, other = [], []
        caps_map = {}
        for _m in caps_models:
            _caps = V.model_caps(_m)
            _mid = _m.get("id") or ""
            if not _mid:
                continue
            caps_map[_mid] = V.caps_label(_m)
            if _caps["vision"]:
                vis.append(_mid)
            else:
                other.append(_mid)
        self._vision_caps = caps_map
        # 只列模型：能看图的优先，最多展示 VISION_CAPS_SHOW_MAX
        _show_max = self._settings_runtime.get('VISION_CAPS_SHOW_MAX', 8)
        ranked = (vis + other)[:_show_max]
        self._settings_runtime['log'](
            "[只列模型] 共 %d 个（能看图 %d 个），展示 %d 个：%s"
            % (len(caps_models), len(vis), len(ranked), ", ".join(ranked)))
        return ranked

    def _test_vision(self):
        """识别：服务商 → 模型列表 → 真实图片验证（全程后台线程）。

        流程分六段：前置检查 → 置态 → 取地址/列表 → 元数据直判 →
        锁定选中模型 → 实发图验证。
        """
        if getattr(self, "_vision_testing", False):
            return
        key = (self.vision_key.text() or "").strip()
        if not key:
            self._set_vision_status("✗ 请先填写视觉 Key", "err")
            return

        ctx = self._vision_test_begin(key)
        import threading
        threading.Thread(target=lambda: self._vision_test_work(ctx),
                         daemon=True).start()

    def _vision_test_begin(self, key):
        """置测试态、起超时定时器、清空上次结果。返回上下文 dict。"""
        # 记住用户当前选择，识别后若仍在可用列表里就保持
        keep = (self.vision_model.currentText() or "").strip()
        self._vision_testing = True
        self._vision_token = getattr(self, "_vision_token", 0) + 1
        token = self._vision_token

        # 硬性总超时：到点直接复位 UI 并提示，不等线程 join
        self._vision_deadline_timer = self._settings_runtime['QTimer'](self)
        self._vision_deadline_timer.setSingleShot(True)
        self._vision_deadline_timer.timeout.connect(
            lambda t=token: self._on_vision_timeout(t))
        self._vision_deadline_timer.start(30000)
        self._vision_test_btn.setEnabled(False)
        self._vision_cancel_btn.show()
        # 注意：不清空接口地址 —— 测试要求「已填地址」才能开始（L1283 起），
        # 清掉会让用户刚填的地址消失（自动探测时代的残留逻辑，已废弃）。
        self._fill_vision_models([])
        self._set_vision_status("识别中…（正在取模型列表）", "info")
        self._vision_models_found = []
        return {"token": token, "key": key, "keep": keep}

    def _vision_test_work(self, ctx):
        """线程主体：串起各阶段，任一阶段返回 None 就结束。"""
        token = ctx["token"]
        key = ctx["key"]
        keep = ctx["keep"]

        def stale():
            """本批是否已作废（取消 / 关闭 / 重新测试）"""
            return getattr(self, "_vision_token", 0) != token

        def on_found(model):
            if stale():
                return
            self._vbus.model_found.emit(model, stale)

        self._settings_runtime['log']("===== 视觉识别开始（token=%s）=====" % token)
        base = self._vision_test_resolve_base(stale)
        if base is None:
            return
        ok, models, err2, caps_models, provider = self._vision_test_fetch(
            base, key, stale)
        if ok is None:
            return
        if self._vision_test_from_caps(caps_models, base, stale):
            return
        self._vision_test_verify(base, key, models, err2, keep, provider,
                                 stale, on_found)

    def _vision_test_resolve_base(self, stale):
        """确认已填接口地址并报服务商。返回 base；None 表示已结束。"""
        from petcore import vision as V
        # 必须已填接口地址：不自动探测服务商（探测会连发多次请求，
        # 且容易撞到不认识的中转站）。让用户明确填好再测。
        _cur = (self.vision_base.text() or "").strip()
        if not _cur:
            self._vbus.test_done.emit(
                stale, False,
                "请先填写接口地址再测试（不自动探测服务商）",
                "", [], None)
            return None
        base = _cur
        provider = V._provider_name(_cur)
        self._settings_runtime['log']("使用已填地址：%s（服务商：%s）"
            % (_cur, provider or "未知"))
        if stale():
            self._settings_runtime['log']("识别已作废，丢弃结果（服务商阶段）")
            return None
        self._vbus.base_found.emit(base, provider, stale)
        return base

    def _vision_test_fetch(self, base, key, stale):
        """取模型列表 + 元数据能力标签。

        返回 (ok, models, err2, caps_models, provider)；ok 为 None 表示已作废结束。
        """
        from petcore import vision as V
        provider = V._provider_name(base)
        ok, models, err2 = V.list_models(base, key)
        if stale():
            self._settings_runtime['log']("识别已作废，丢弃结果（模型列表阶段）")
            return None, None, None, None, None

        # 优先用元数据筛「能看图」的模型，省掉逐个实发图的验证
        # （实测某网关 76 个模型里 64 个带 modalities.input，直接可判）
        caps_models = []
        if ok:
            try:
                cok, details, _cerr = V.list_model_details(base, key)
                if cok:
                    for _m in details:
                        _caps = V.model_caps(_m)
                        # 元数据/名字命中 → 直接用；都没有（vision_unknown）
                        # 也先放进来，靠后续实发图验证兜底，避免
                        # 「/models 不返回 modalities」的服务商一个都进不来。
                        if _caps["vision"] or _caps.get("vision_unknown"):
                            caps_models.append(_m)
                    if caps_models:
                        self._settings_runtime['log'](
                            "[能力标签] 元数据筛出 %d 个能看图的模型（共 %d）"
                            % (len(caps_models), len(details)))
            except Exception as _ex:
                self._settings_runtime['log'](
                    "[能力标签] 读元数据失败，回退实发图验证: %s"
                    % type(_ex).__name__)

        if not ok:
            # 有些服务商（如智谱）/models 不可用或不列出视觉模型：
            # 不直接失败，改用内置已知列表继续验证
            self._settings_runtime['log']("/models 不可用（%s），尝试内置已知列表" % err2)
            models = []
        return ok, models, err2, caps_models, provider

    def _vision_test_from_caps(self, caps_models, base, stale):
        """元数据直判路径。返回 True 表示已处理完（调用方应结束）。"""
        from petcore import vision as V
        if not caps_models:
            return False
        # 注意：test_done 的 found 必须是「模型名字符串列表」，
        # 下游 _on_vision_test_done 会拿去做 pick_vision_model / 填下拉框。
        # 能力标签单独走 self._vision_caps 传给 UI，不混进 found。
        names = [m["id"] for m in caps_models]
        self._vision_caps = {m["id"]: V.caps_label(m) for m in caps_models}
        # 元数据直判不发任何请求（0 成本），但下拉框塞几十个模型
        # 会让用户选择困难。取前 VISION_CAPS_SHOW_MAX 个，
        # 其余只记日志（用户仍可手动填名字）。
        _show_max = self._settings_runtime.get('VISION_CAPS_SHOW_MAX', 8)
        ranked = names[:_show_max]
        self._settings_runtime['log'](
            "候选 %d 个（元数据直判，无需实发图，展示前 %d 个）：%s%s"
            % (len(names), len(ranked), ", ".join(ranked[:8]),
               "…" if len(names) > len(ranked) else ""))
        if len(names) > len(ranked):
            self._settings_runtime['log'](
                "另有 %d 个能看图的模型未展示（可手动填写模型名）"
                % (len(names) - len(ranked)))
        if stale():
            return True
        self._vbus.progress.emit(len(ranked), stale)
        self._vbus.test_done.emit(
            stale, True, "", base, ranked, len(ranked))
        return True

    def _vision_test_verify(self, base, key, models, err2, keep, provider,
                            stale, on_found):
        """无元数据时的实发图验证路径。"""
        from petcore import vision as V
        self._vision_caps = {}
        ranked, from_known = V.suggest_models(provider, models)
        if from_known:
            self._settings_runtime['log'](
                "（/models 无可用视觉模型，改用内置已知列表：%s）"
                % provider)
        self._settings_runtime['log'](
            "候选 %d 个（列出 %d）：%s"
            % (len(ranked), len(models), ", ".join(ranked[:8])))

        to_verify = self._vision_test_pick(ranked, keep, base, err2, stale)
        if to_verify is None:
            return
        self._vbus.progress.emit(len(to_verify), stale)
        found, _stopped = V.verify_all(base, key, to_verify,
                                       on_found=on_found,
                                       log=self._settings_runtime['log'],
                                       should_stop=stale)
        if stale():
            self._settings_runtime['log']("识别已作废，丢弃结果（验证阶段）")
            return
        # 验证失败：只提示，不自动烧额度去试其他候选
        if not found:
            self._settings_runtime['log'](
                "未通过验证：%s（候选里还有 %d 个未测，不自动验证）"
                % (", ".join(to_verify), max(0, len(ranked) - len(to_verify))))
            self._vbus.test_done.emit(
                stale, False,
                self._vision_fail_msg(keep, to_verify, ranked),
                base, [], len(to_verify))
            return
        self._vbus.test_done.emit(stale, True, "", base, found, len(to_verify))

    def _vision_test_pick(self, ranked, keep, base, err2, stale):
        """锁定用户选中的模型。返回 [picked]；None 表示已报错结束。"""
        # 测试只验证用户已选中的那一个（省额度）：每个验证都要发一次
        # 真实图片请求。未选中就直接提示，不自动挑、不遍历。
        _picked = (keep or "").strip()
        if not _picked:
            self._vbus.test_done.emit(
                stale, False,
                "请先在「模型」下拉里选中一个再测试"
                "（不自动挑选，避免消耗额度）",
                base, [], None)
            return None
        if ranked and _picked not in ranked:
            self._vbus.test_done.emit(
                stale, False,
                "选中的模型 %s 不在服务商返回的列表里，无法验证"
                "（可用：%s）" % (_picked, ", ".join(ranked[:5])),
                base, [], None)
            return None
        self._settings_runtime['log'](
            "只验证选中的模型：%s（跳过其余 %d 个候选）"
            % (_picked, max(0, len(ranked) - 1)))
        to_verify = [_picked]
        if not to_verify:
            self._vbus.test_done.emit(
                stale, False,
                "没有可验证的视觉模型（%s）" % (err2 or "列表为空"),
                base, [], None)
            return None
        return to_verify

    def _vision_fail_msg(self, keep, to_verify, ranked):
        """验证失败时的提示文案（区分「用户选中的」与「自动挑的」）。"""
        _picked = (keep or "").strip()
        # 自动挑的模型失败时，文案不能说「选中的模型」（用户没选）
        if _picked:
            return ("选中的模型 %s 未通过视觉验证"
                    "（可用候选：%s，请改选后重测）"
                    % (_picked, ", ".join(ranked[:5]) or "无"))
        return ("自动测试的 %d 个模型都没通过视觉验证"
                "（候选：%s，请手动选一个再测）"
                % (len(to_verify), ", ".join(ranked[:5]) or "无"))

    def _on_vision_timeout(self, token):
        """硬性总超时：保留已找到的模型，提示验证被中断。"""
        if getattr(self, "_vision_token", 0) != token:
            return
        found = [self.vision_model.itemText(i) for i in range(self.vision_model.count())]
        found = [m for m in found if m]
        self._reset_vision_test_ui()
        if found:
            self._set_vision_status(
                "⚠ 已找到 %d 个，验证被超时中断" % len(found), "err")
        else:
            self._set_vision_status("✗ 识别超时（60 秒），未找到可用模型", "err")
        self._settings_runtime['log']("[视觉识别] 硬性总超时，保留 %d 个已找到的模型" % len(found))

    def _on_vision_progress(self, n, stale):
        if stale():
            return
        self._set_vision_status("识别中…（正在验证 %d 个候选模型）" % n, "info")

    def _on_vision_base_found(self, base, provider, stale):
        if stale():
            return
        self.vision_base.setText(base)
        self._set_vision_status("识别中…（服务商：%s，正在取模型列表）" % provider, "info")
        # 探测完成 → 验证阶段重新计 30 秒
        try:
            self._vision_deadline_timer.start(30000)
        except Exception as ex:
            self._settings_runtime['log']("[视觉识别] 重启超时定时器失败: %s: %s"
                % (type(ex).__name__, ex), self._settings_runtime['logging'].WARNING)

    def _on_vision_model_found(self, model, stale):
        if stale():
            return
        cur = [self.vision_model.itemText(i) for i in range(self.vision_model.count())]
        if model not in cur:
            self._vision_filling = True
            self.vision_model.blockSignals(True)
            self.vision_model.addItem(model)
            self.vision_model.blockSignals(False)
            self._vision_filling = False
            self._vision_models_found.append(model)
        n = len(getattr(self, "_vision_models_found", []))
        self._set_vision_status("识别中…（已验证可用 %d 个）" % n, "info")

    def _on_vision_test_done(self, stale, ok, err, base, found, total=None):
        """识别结束：按规则重排、复位 UI、自动保存、真实试拍。"""
        if stale():
            self._settings_runtime['log']("识别已作废，忽略结果")
            return
        self._reset_vision_test_ui()
        if not ok:
            self._set_vision_status("✗ " + (err or "识别失败"), "err")
            self._settings_runtime['log']("===== 视觉识别失败：%s =====" % err)
            return
        raw_found = list(found or [])
        n = len(raw_found)
        if n == 0:
            self._set_vision_status(
                "✗ 这个 Key 下没有可用的视觉模型（已试 %s 个）" % (total or 0), "err")
            return

        # ★ 并行验证的到达顺序是随机的，这里按规则重排一次。
        # 优先用 screen_vision.pick_vision_model（识别 glm-4.6v / glm-5v 等），
        # 失败则退回 petcore.vision.filter_and_rank。
        ranked_found = raw_found
        try:
            from petcore.vision import screen_vision as _SV
            ranked_found = _SV.pick_vision_model(list(raw_found))
            # pick_vision_model 会把非视觉模型也保留（-1 分排最后），
            # 这里只保留它认为能用的（分数 >= 0 的排前面部分）
            if not ranked_found:
                ranked_found = list(raw_found)
        except Exception as ex:
            self._settings_runtime['log']("[设置] pick_vision_model 失败，退回 filter_and_rank: %s: %s"
                % (type(ex).__name__, ex), self._settings_runtime['logging'].WARNING)
            try:
                from petcore.vision import filter_and_rank
                ranked_found = filter_and_rank(raw_found)
            except Exception:
                ranked_found = list(raw_found)
        if len(ranked_found) != n:
            ranked_found = raw_found
        self._settings_runtime['log']("验证通过 %d 个，排序后：%s" % (n, ", ".join(ranked_found)))

        # 恢复选择：原选择仍在列表里就用它，否则选第一个（排序后的）
        cur = (self.vision_model.currentText() or "").strip()
        if cur and cur in ranked_found:
            chosen = cur
        else:
            chosen = ranked_found[0]
        self._vision_filling = True
        self._fill_vision_models(ranked_found, keep=chosen)
        self._vision_filling = False
        tip = "，可在上方选择" if n > 1 else ""
        self._set_vision_status("✓ 找到 %d 个可用视觉模型%s" % (n, tip), "ok")
        # 自动保存（不管几个）
        if not self._save_vision_cfg():
            return  # 保存失败保留已识别模型草稿，不用旧Key/新模型继续试拍。
        # 试拍改为手动：原来这里会自动发一次 64×64 图片 + 用户 max_tokens
        # 的请求，属于静默消耗。现在只提示用户可手动点「试拍」。
        self._settings_runtime['log'](
            "===== 视觉识别完成：%d 个可用，已选 %s（试拍需手动点）====="
            % (n, chosen))

    def _manual_vision_real_test(self):
        """手动试拍：用当前风格/上限/超时发一次真实视觉请求。

        与自动试拍的区别：只在用户点按钮时执行，不静默消耗 token。
        前置检查：Key、地址、模型都要有。
        """
        key = (self.vision_key.text() or "").strip()
        if not key:
            self._set_vision_status("✗ 请先填写视觉 Key", "err")
            return
        base = (self.vision_base.text() or "").strip()
        if not base:
            self._set_vision_status("✗ 请先填写接口地址", "err")
            return
        model = (self.vision_model.currentText() or "").strip()
        if not model:
            self._set_vision_status("✗ 请先在「模型」下拉里选中一个", "err")
            return
        mt = self._tokens_from_widget()
        # 明确告知消耗
        self._set_vision_status(
            "试拍中…（发一次真实请求，上限 %d tokens，会消耗额度）" % mt,
            "info")
        self._vision_real_btn.setEnabled(False)
        self._settings_runtime['log'](
            "[试拍] 手动触发：model=%s max_tokens=%d" % (model, mt))

        # 用一个「永不作废」的 stale：试拍结果不该被识别 token 影响
        _rtoken = getattr(self, "_vision_rtoken", 0) + 1
        self._vision_rtoken = _rtoken
        self._vision_real_test(base, key, model, lambda: False)

    def _vision_real_test(self, base, key, model, stale):
        # 试拍用独立 token：_on_vision_test_done 已把识别 token +1，
        # 若继续用它会让 stale() 立刻为真、结果被丢弃。
        _rtoken = getattr(self, "_vision_rtoken", 0) + 1
        self._vision_rtoken = _rtoken
        """用当前描述风格、单次上限、超时发一次真实请求，报告耗时与 tokens。"""
        import threading
        import time as _time

        suffix = self._settings_runtime['vision_style_suffix'](self._style_from_widget())
        mt = self._tokens_from_widget()
        _side, _qual, _tout = self._limits_from_widget()
        prompt = ("这是一张测试图。请按下面的要求描述它。" + chr(10) + suffix)
        self._set_vision_status(
            "识别完成，正在用当前风格试拍（上限 %d tokens）…" % mt, "info")

        def work():
            from petcore import vision as V
            from petcore import image_b64
            from petcore.consts import vision_join
            import requests as _rq
            t0 = _time.time()
            try:
                png = V.make_test_png(64)
                url, _mime = image_b64.to_data_url(png)
                payload = {
                    "model": model,
                    "messages": [{"role": "user", "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url",
                         "image_url": {"url": url}},
                    ]}],
                    "max_tokens": mt,
                }
                r = _rq.post(vision_join(base, "chat/completions"),
                             headers={"Authorization": "Bearer " + key,
                                      "Content-Type": "application/json"},
                             json=payload, timeout=_tout)
                elapsed = _time.time() - t0
                if r.status_code != 200:
                    self._vbus.real_done.emit(
                        stale, False, "HTTP %s" % r.status_code,
                        "", 0, mt, None, "", elapsed, None)
                    return
                d = r.json()
                ch = d["choices"][0]
                msg = ch.get("message") or {}
                text = (msg.get("content") or "").strip()
                reason = (msg.get("reasoning_content") or "").strip()
                finish = ch.get("finish_reason")
                usage = d.get("usage") or {}
                used = usage.get("completion_tokens", 0) or 0
                ptok = usage.get("prompt_tokens")
                self._vbus.real_done.emit(
                    stale, True, "", text, used, mt, finish, reason, elapsed, ptok)
            except Exception as ex:
                elapsed = _time.time() - t0
                self._vbus.real_done.emit(
                    stale, False, str(ex)[:80], "", 0, mt, None, "", elapsed, None)

        threading.Thread(target=work, daemon=True).start()

    def _vision_real_test_done(self, stale, ok, err, text, used, mt,
                               finish=None, reason="", elapsed=None,
                               prompt_tokens=None, _rtoken=None):
        """真实试拍结果：报告耗时、输入/输出 tokens（取不到就只报耗时）。"""
        # 恢复「试拍」按钮（手动触发后要能再点）
        try:
            _rb = getattr(self, "_vision_real_btn", None)
            if _rb is not None:
                _rb.setEnabled(True)
        except Exception:
            pass
        if _rtoken is not None and getattr(self, "_vision_rtoken", 0) != _rtoken:
            return
        if not ok:
            self._set_vision_status("✗ 试拍失败：%s" % (err or "未知"), "err")
            return
        n = len(text or "")
        t_part = ("耗时 %.1fs" % elapsed) if elapsed else ""
        u_part = ""
        bits = []
        if prompt_tokens is not None:
            bits.append("输入 %d" % prompt_tokens)
        if used:
            bits.append("输出 %d" % used)
        if bits:
            u_part = " / ".join(bits) + " tokens"
        if n == 0 and finish == "length":
            self._set_vision_status(
                "⚠ 模型只输出了思考过程，没给出正文（%s）。请把「单次上限」调大。"
                % (t_part or "耗时未知"), "err")
            return
        if n == 0:
            self._set_vision_status(
                "⚠ 模型没返回内容（%s）。可换模型或调大上限。"
                % (t_part or "耗时未知"), "err")
            return
        parts = [x for x in (t_part, u_part) if x]
        tail = ("（" + "，".join(parts) + "）") if parts else ""
        self._set_vision_status(
            "✓ 识别完成。试拍输出 %d 字%s" % (n, tail), "ok")
