# -*- coding: utf-8 -*-
"""settings_context.py — 「上下文与感知」设置页

管理四件与环境/感知相关的事：

  ① 静态环境注入：城市、生日当天提示 → 进 system（改设置才变，缓存安全）
  ② 动态环境注入：当前时间、城市、天气 → 每轮追加在对话末尾（不进 system）
  ③ 功能规则文案：覆盖 PERSONA_FUNC_RULES（留空用代码默认）
  ④ 看屏回复回写：看屏生成的回复写回聊天历史（关了只显示气泡）
  ⑤ 提醒实时生成：引用「功能开关」页同一个开关（care_live_generate）

mixin 到 SettingsWindow，页面键 "context"。
"""

from petcore import ui_style


class ContextSettingsPage:
    """上下文与感知页（mixin 到 SettingsWindow）。"""

    def _build_context_page(self, lay):
        """构建「上下文与感知」页。"""
        self._title(lay, "上下文与感知",
                    "城市、时间、天气怎么喂给聊天模型：静态信息进系统提示词，"
                    "动态信息每轮追加在对话末尾（不破坏前缀缓存）。")
        self._build_ctx_static(lay)
        self._build_ctx_dynamic(lay)
        self._build_ctx_rules(lay)
        self._build_ctx_lookback(lay)
        self._build_ctx_livegen(lay)

    # ── 读取 / 保存 ─────────────────────────────────────────────

    def _ctx_cfg(self):
        """读 context_inject 段（异常回落空 dict）。"""
        try:
            v = self.app.cfg.get("context_inject")
            return v if isinstance(v, dict) else {}
        except Exception:
            return {}

    def _ctx_save(self, changes):
        """合并保存 context_inject 段。"""
        try:
            cur = self._ctx_cfg()
            cur.update(changes)
            return self._save_settings({"context_inject": cur})
        except Exception:
            return False

    def _ctx_checkbox(self, lay, title, desc, key, default=True):
        """一行开关：复选框 + 右侧说明图标。"""
        R = self._settings_runtime
        _row = R['QHBoxLayout']()
        _row.setContentsMargins(0, 0, 0, 0)
        cb = R['QCheckBox'](title)
        cb.setChecked(bool(self._ctx_cfg().get(key, default)))
        confirmed = [cb.isChecked()]

        def changed(on):
            saved = self._ctx_save({key: on})
            if not saved:
                blocked = cb.blockSignals(True)
                cb.setChecked(confirmed[0])
                cb.blockSignals(blocked)
            else:
                confirmed[0] = cb.isChecked()

        cb.toggled.connect(changed)
        _row.addWidget(cb)
        _row.addStretch(1)
        _row.addWidget(self._info_btn(title, desc))
        lay.addLayout(_row)

    # ── ① 静态环境 ──────────────────────────────────────────────

    def _build_ctx_static(self, lay):
        """① 静态环境块：城市、生日当天提示（进 system）。"""
        lay.addWidget(self._group_hdr("静态环境（进系统提示词）"))
        lay.addWidget(self._hint_label(
            "城市与「今天是主人生日」这类几乎不变的信息，拼进系统提示词。"
            "只有改设置才会变，不破坏前缀缓存。"))
        self._ctx_checkbox(
            lay, "把城市等静态信息注入聊天",
            "开启后，她聊天时知道主人常在城市（如重庆），\n"
            "而不是说「我看不到窗外」。生日当天会自动加一句提示。",
            "static_env", True)
        lay.addWidget(self._sep_line())

    # ── ② 动态环境 ──────────────────────────────────────────────

    def _build_ctx_dynamic(self, lay):
        """② 动态环境块：时间/城市/天气（每轮追加在对话末尾）。"""
        lay.addWidget(self._group_hdr("动态环境（每轮追加在对话末尾）"))
        lay.addWidget(self._hint_label(
            "当前时间、主人所在城市、今日天气摘要，每轮作为一条"
            "「环境背景」消息追加在对话历史末尾（用完即弃，不写入长期记忆）。"
            "不进系统提示词——那里一变整个前缀缓存就没了。"))
        self._ctx_checkbox(
            lay, "每轮注入时间 / 城市 / 天气",
            "开启后她知道现在几点、在哪个城市、外面天气如何；\n"
            "凌晨两点能自然催你睡觉，聊天气不再是瞎猜。\n"
            "天气来自「通用」页设置的城市（wttr.in）。",
            "dynamic_env", True)
        lay.addWidget(self._sep_line())

    # ── ③ 功能规则文案 ──────────────────────────────────────────

    def _build_ctx_rules(self, lay):
        """③ 功能规则：覆盖默认规则文案。"""
        R = self._settings_runtime
        lay.addWidget(self._group_hdr("功能规则文案"))
        lay.addWidget(self._hint_label(
            "拼在系统提示词末尾的功能性规则。留空 = 用代码默认"
            "（「陪在主人电脑屏幕这一端，没被告知的事不要编造」）。"
            "想微调措辞直接改这里。"))
        _wrap = R['QWidget']()
        _v = R['QVBoxLayout'](_wrap)
        _v.setContentsMargins(0, 0, 0, 0)
        _v.setSpacing(3)
        self._ctx_rules = R['QTextEdit']()
        self._ctx_rules.setPlainText(
            str(self._ctx_cfg().get("func_rules") or ""))
        self._ctx_rules.setFixedHeight(96)
        self._ctx_rules.setPlaceholderText(
            "留空用默认规则；例如「你陪在主人电脑屏幕这一端，"
            "基于主人告诉你的和系统提供的环境信息自然回应；"
            "没有被告知的事不要编造。」")
        _v.addWidget(self._ctx_rules)
        _save = R['QPushButton']("保存文案")
        _save.setFixedWidth(88)
        _save.clicked.connect(self._ctx_save_rules)
        _v.addWidget(_save)
        lay.addWidget(_wrap)
        lay.addWidget(self._sep_line())

    def _ctx_save_rules(self):
        """保存功能规则覆盖文本（空串 = 回落默认）。"""
        try:
            text = (self._ctx_rules.toPlainText() or "").strip()
            return self._ctx_save({"func_rules": text})
        except Exception:
            return False

    # ── ④ 看屏回写 ──────────────────────────────────────────────

    def _build_ctx_lookback(self, lay):
        """④ 看屏回复写回聊天历史。"""
        self._ctx_checkbox(
            lay, "看屏回复写回聊天历史",
            "开启时，她看完屏幕说的那句话会写进聊天记录，\n"
            "下一轮你能接着聊（她不记得自己刚说过什么就是这里关了）。\n"
            "关闭时看屏回复只在气泡显示一次。",
            "lookback_write", True)
        lay.addWidget(self._sep_line())

    # ── ⑤ 提醒实时生成（引用现有开关）──────────────────────────

    def _build_ctx_livegen(self, lay):
        """⑤ 提醒实时生成：引用「功能开关」页的同一开关。"""
        try:
            from petcore.consts import LIVE_GEN_DAILY_MAX
            used = 0
            try:
                if getattr(self.app, "_care", None) is not None:
                    used = self.app._care.live_gen_used_today()
            except Exception:
                pass
            _lg_tip = (
                "关闭时固定台词只从缓存池或中性池抽取（0 token）。\n"
                "开启后弹提醒时现场生成一句，每天最多 %d 次，"
                "超时 3 秒或失败自动回落。\n今日已用 %d 次。"
                % (LIVE_GEN_DAILY_MAX, used))
            _row = self._settings_runtime['QHBoxLayout']()
            _row.setContentsMargins(0, 0, 0, 0)
            cb = self._settings_runtime['QCheckBox'](
                "提醒也实时生成（耗 token）")
            cb.setChecked(bool(self.app.is_enabled("care_live_generate")))
            confirmed = [cb.isChecked()]

            def changed(on):
                saved = self.app.set_feature("care_live_generate", on)
                if not saved:
                    blocked = cb.blockSignals(True)
                    cb.setChecked(confirmed[0])
                    cb.blockSignals(blocked)
                else:
                    confirmed[0] = cb.isChecked()
                self._setting_feedback(bool(saved))

            cb.toggled.connect(changed)
            _row.addWidget(cb)
            _row.addStretch(1)
            _row.addWidget(self._info_btn("提醒也实时生成", _lg_tip))
            lay.addLayout(_row)
        except Exception as ex:
            try:
                self._settings_runtime['log'](
                    "[设置] 实时生成开关失败: %s: %s"
                    % (type(ex).__name__, ex),
                    self._settings_runtime['logging'].WARNING)
            except Exception:
                pass
