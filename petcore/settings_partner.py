# -*- coding: utf-8 -*-
"""settings_partner.py — 「伙伴」设置页

四层结构（见 petcore.partner）：

  ① 宪法层（只有用户能改，AI 永不触碰）
     identity / personality / bottom_lines
  ② 声音层（用户可改，AI 可建议）
     speech / rules / dos / donts / examples
  ③ 画像层
     user_profile
  ④ 自省层（AI 写，可回滚）
     self_model

设计依据：openclaw-soul 的四层建造法 + 四层人格模型的「宪法保护方向」。
"""

from petcore import ui_style


class PartnerSettingsPage:
    """伙伴页（mixin 到 SettingsWindow）。"""

    def _build_partner_page(self, lay):
        """构建「伙伴」页。

        lay：SettingsWindow 传入的页面容器（**QVBoxLayout**，
             和其他 _build_xxx_page 一样）。

        按四层结构分四段 + 底部工具行，控件创建顺序与拆分前一致：
          ① 宪法（她是谁）② 声音（怎么说话）③ 画像（她了解你）
          ④ 自省（她自己的积累）⑤ 底部保存行
        """
        from petcore import partner as PT
        R = self._settings_runtime

        outer = lay
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)

        # 宿主已经提供了滚动容器（scroll → inner → lay），
        # 这里直接往 lay 里加分组，不再套第二层 scroll。
        inner = R['QWidget']()
        ilay = R['QVBoxLayout'](inner)
        ilay.setContentsMargins(0, 0, 0, 0)
        ilay.setSpacing(8)
        lay.addWidget(inner)

        self._pt = PT.normalize(self.app.cfg.get("partner") or {})

        self._build_pt_identity(ilay)
        self._build_pt_voice(ilay)
        self._build_pt_profile(ilay)
        self._build_pt_self(ilay)
        self._build_pt_footer(outer, ilay)

    def _build_pt_identity(self, ilay):
        """① 宪法层：身份、性格、底线。"""
        _c = self._pt_group(ilay, "① 宪法（只有你能改，AI 永不触碰）",
                            "身份、性格、底线 —— 这三样决定「她是谁」，"
                            "改动会改变她的根本。")

        self._pt_name = self._pt_line(_c, "名字", self._pt["identity"].get("name", ""),
                                      "她的名字（也是聊天窗口顶栏显示名）")
        self._pt_nature = self._pt_line(_c, "本质", self._pt["identity"].get("nature", ""),
                                        "一句话说明她是什么，如「主人电脑桌面上的鲸鱼娘桌宠」")
        self._pt_oneliner = self._pt_line(_c, "一句话定位",
                                          self._pt["identity"].get("one_liner", ""),
                                          "她的气质概括，如「嘴硬不过三秒，撒娇才是本体」")
        self._pt_personality = self._pt_text(_c, "性格", self._pt["personality"],
                                             "性格核心（不是说话方式）。如「九分撒娇 + 一分傲娇 + 打直球」")
        self._pt_bottom = self._pt_text(_c, "底线", "\n".join(self._pt["bottom_lines"]),
                                        "绝对红线，一行一条。最后一条「不修改自己的身份、性格和底线」"
                                        "是系统保护，删了也会自动加回。")

    def _build_pt_voice(self, ilay):
        """② 声音层：说话方式、规则、要/不要、示例。"""
        _v = self._pt_group(ilay, "② 声音（她怎么说话）",
                            "说话方式、规则、示例 —— 改这些只影响「怎么说」，不改变「她是谁」。")

        self._pt_speech = self._pt_text(_v, "说话方式", self._pt["speech"],
                                        "如「短句为主，口语化，偶尔用呜/哼/嘿嘿」")
        self._pt_rules = self._pt_text(_v, "规则", self._pt["rules"],
                                       "拟人化规则，如「每条最多 2-4 个语气词」「不用破折号」")
        self._pt_dos = self._pt_text(_v, "要这样说话", "\n".join(self._pt["dos"]),
                                     "一行一句，会渲染成「要这样说话」的示例")
        self._pt_donts = self._pt_text(_v, "不要这样", "\n".join(self._pt["donts"]),
                                       "一行一句，会渲染成「不要这样」的反例")
        self._pt_examples = self._pt_text(_v, "示例对话", "\n".join(self._pt["examples"]),
                                          "最能教出声音的东西。2-3 句就够，一行一句。")

    def _build_pt_profile(self, ilay):
        """③ 画像层：关于主人。"""
        _u = self._pt_group(ilay, "③ 主人画像（她了解你）",
                            "你是什么样的人。写在这里她会一直记得。")
        self._pt_profile = self._pt_text(_u, "关于你", self._pt["user_profile"],
                                         "如「程序员，常熬夜，喜欢冰美式」。"
                                         "也可以留空，以后让她自己慢慢学。")

    def _build_pt_self(self, ilay):
        """④ 自省层：她自己积累的认识 + 回滚/清空按钮。"""
        R = self._settings_runtime
        _s = self._pt_group(ilay, "④ 自我认知（她自己积累的）",
                            "她在对话中慢慢发现的「关于我自己的事」。"
                            "每条要重复出现才采信，可回滚。")
        self._pt_self = self._pt_text(_s, "她对自己的认识", self._pt["self_model"],
                                      "可以手写，也会被自动反思补充。")

        _swrap = R['QWidget']()
        _srow = R['QHBoxLayout'](_swrap)
        _srow.setContentsMargins(0, 0, 0, 0)
        _srow.setSpacing(8)
        self._pt_self_status = R['QLabel']("")
        self._pt_self_status.setStyleSheet(ui_style.HINT)
        _srow.addWidget(self._pt_self_status, 1)
        _rb = R['QPushButton']("回滚一条")
        _rb.setFixedWidth(88)
        _rb.clicked.connect(self._pt_rollback_self)
        _srow.addWidget(_rb, 0)
        _cl = R['QPushButton']("清空自省")
        _cl.setFixedWidth(88)
        _cl.clicked.connect(self._pt_clear_self)
        _srow.addWidget(_cl, 0)
        _s.body_add(_swrap)
        self._pt_refresh_self_status()

    def _build_pt_footer(self, outer, ilay):
        """⑤ 底部：字数统计 + 台词… + 保存。"""
        R = self._settings_runtime
        ilay.addStretch(1)

        _foot = R['QHBoxLayout']()
        _foot.setSpacing(8)
        self._pt_stats = R['QLabel']("")
        self._pt_stats.setStyleSheet(ui_style.HINT)
        _foot.addWidget(self._pt_stats, 1)
        _lines = R['QPushButton']("台词…")
        _lines.setFixedWidth(80)
        _lines.setToolTip("查看 / 编辑按当前伙伴配置生成的台词池")
        _lines.clicked.connect(self._pt_open_lines)
        _foot.addWidget(_lines, 0)
        _save = R['QPushButton']("保存")
        _save.setFixedWidth(80)
        _save.clicked.connect(self._pt_save)
        _foot.addWidget(_save, 0)
        outer.addLayout(_foot)
        self._pt_refresh_stats()

    # ── 控件工厂 ────────────────────────────────────────────────

    def _pt_group(self, parent_lay, title, desc):
        """一个可折叠分组（复用项目已有的 CollapsibleSection）。"""
        R = self._settings_runtime
        sec = R['CollapsibleSection'](title, expanded=True)
        parent_lay.addWidget(sec)
        if desc:
            d = R['QLabel'](desc)
            d.setWordWrap(True)
            d.setStyleSheet(ui_style.HINT)
            sec.body_add(d)
        return sec

    def _pt_line(self, sec, label, value, desc):
        R = self._settings_runtime
        wrap = R['QWidget']()
        row = R['QHBoxLayout'](wrap)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        lb = R['QLabel'](label)
        lb.setFixedWidth(88)
        row.addWidget(lb, 0)
        ed = R['QLineEdit'](value or "")
        ed.setPlaceholderText(desc or "")
        row.addWidget(ed, 1)
        sec.body_add(wrap)
        return ed

    def _pt_text(self, sec, label, value, desc):
        R = self._settings_runtime
        wrap = R['QWidget']()
        v = R['QVBoxLayout'](wrap)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(3)
        lb = R['QLabel'](label)
        lb.setStyleSheet("font-size:12px;")
        v.addWidget(lb)
        ed = R['QTextEdit']()
        ed.setPlainText(value or "")
        ed.setFixedHeight(72)
        ed.setPlaceholderText(desc or "")
        v.addWidget(ed)
        sec.body_add(wrap)
        return ed

    # ── 保存 ────────────────────────────────────────────────────

    def _pt_collect(self):
        """从控件收集成 partner dict。"""
        def _lines(w):
            return [x.strip() for x in (w.toPlainText() or "").split("\n")
                    if x.strip()]

        return {
            "identity": {
                "name": (self._pt_name.text() or "").strip(),
                "nature": (self._pt_nature.text() or "").strip(),
                "one_liner": (self._pt_oneliner.text() or "").strip(),
            },
            "personality": (self._pt_personality.toPlainText() or "").strip(),
            "bottom_lines": _lines(self._pt_bottom),
            "speech": (self._pt_speech.toPlainText() or "").strip(),
            "rules": (self._pt_rules.toPlainText() or "").strip(),
            "dos": _lines(self._pt_dos),
            "donts": _lines(self._pt_donts),
            "examples": _lines(self._pt_examples),
            "user_profile": (self._pt_profile.toPlainText() or "").strip(),
            "self_model": (self._pt_self.toPlainText() or "").strip(),
        }

    def _pt_save(self):
        """保存伙伴配置。"""
        try:
            from petcore import partner as PT
            raw = self._pt_collect()
            # 宪法层保护：用户改可以（这是用户界面），
            # 但元约束底线会被 normalize 自动补回
            norm = PT.normalize(raw)
            self.app.cfg["partner"] = norm
            # 名字同步到 pet_name（聊天窗口顶栏用）
            if norm["identity"].get("name"):
                self.app.cfg["pet_name"] = norm["identity"]["name"]
            self.app.save_cfg()
            self._pt = norm
            self._pt_refresh_stats()
            self._pt_refresh_self_status()
            try:
                self._set_status("伙伴设置已保存", "#1a9e5c")
            except Exception:
                pass
        except Exception as ex:
            try:
                self._set_status("保存失败: %s" % str(ex)[:60], "#d9534f")
            except Exception:
                pass

    def _pt_refresh_stats(self):
        """刷新字数统计。"""
        try:
            from petcore import partner as PT
            s = PT.stats(self._pt_collect())
            self._pt_stats.setText(
                "身份 %d · 性格 %d · 底线 %d · 说话 %d · 规则 %d · "
                "要/不要 %d · 示例 %d · 画像 %d · 自省 %d　｜　合计 %d / 预算 %d 字"
                % (s["identity"], s["personality"], s["bottom_lines"],
                   s["speech"], s["rules"], s["dos_donts"], s["examples"],
                   s["user_profile"], s["self_model"],
                   s["total"], s["budget_total"]))
        except Exception:
            pass

    # ── 自省层 ──────────────────────────────────────────────────

    def _pt_refresh_self_status(self):
        """刷新自省状态（显示自动积累了几条）。"""
        try:
            from petcore import self_model as SM
            st = SM.load_state(self._settings_runtime['APP_DIR'])
            n = len(st.get("items") or [])
            h = len(st.get("history") or [])
            self._pt_self_status.setText(
                "自动积累 %d 条 · 可回滚 %d 个版本" % (n, h) if n or h
                else "还没有自动积累的自省")
        except Exception:
            pass

    def _pt_rollback_self(self):
        """回滚一条自省。"""
        try:
            from petcore import self_model as SM
            ok, msg = SM.rollback(self._settings_runtime['APP_DIR'])
            self._pt_refresh_self_status()
            st = SM.load_state(self._settings_runtime['APP_DIR'])
            self._pt_self.setPlainText(SM.render_text(st))
            try:
                self._set_status(msg, "#1a9e5c" if ok else "#8a8f9c")
            except Exception:
                pass
        except Exception:
            pass

    def _pt_clear_self(self):
        """清空自省。"""
        try:
            from petcore import self_model as SM
            SM.clear(self._settings_runtime['APP_DIR'])
            self._pt_self.setPlainText("")
            self._pt_refresh_self_status()
            try:
                self._set_status("已清空自省（历史保留，可回滚）", "#1a9e5c")
            except Exception:
                pass
        except Exception:
            pass

    # ── 外部调用 ────────────────────────────────────────────────

    def _pt_open_lines(self):
        """打开台词查看 / 编辑（台词池按伙伴声音层生成）。"""
        try:
            from petcore.chat import LinesDialog
            dlg = LinesDialog(self.app.main_pet, self.app)
            dlg.exec()
        except Exception as ex:
            try:
                R = self._settings_runtime
                R['log']("[伙伴] 打开台词失败: %s: %s"
                         % (type(ex).__name__, ex), R['logging'].WARNING)
            except Exception:
                pass

    def _pt_reload(self):
        """设置窗口刷新时重新载入。"""
        try:
            from petcore import partner as PT
            p = PT.normalize(self.app.cfg.get("partner") or {})
            self._pt_name.setText(p["identity"].get("name", ""))
            self._pt_nature.setText(p["identity"].get("nature", ""))
            self._pt_oneliner.setText(p["identity"].get("one_liner", ""))
            self._pt_personality.setPlainText(p["personality"])
            self._pt_bottom.setPlainText("\n".join(p["bottom_lines"]))
            self._pt_speech.setPlainText(p["speech"])
            self._pt_rules.setPlainText(p["rules"])
            self._pt_dos.setPlainText("\n".join(p["dos"]))
            self._pt_donts.setPlainText("\n".join(p["donts"]))
            self._pt_examples.setPlainText("\n".join(p["examples"]))
            self._pt_profile.setPlainText(p["user_profile"])
            self._pt_self.setPlainText(p["self_model"])
            self._pt_refresh_stats()
            self._pt_refresh_self_status()
        except Exception:
            pass
