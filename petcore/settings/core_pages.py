# -*- coding: utf-8 -*-
"""设置窗口核心页：功能开关 / 宠物 / 物理·动画（从 settings.py 拆出）。"""
import logging
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QListWidget, QMessageBox, QPushButton, QSpinBox,
)
from petcore.consts import (
    ACTION_CATEGORY_WEIGHTS, ACTION_STRENGTH_CHOICES, ACTION_STRENGTH_DEFAULT,
    ANIM_RATE_CHOICES, ANIM_RATE_DEFAULT,
    ANIMATION_MODE_CHOICES, ANIMATION_TIERS_DEFAULT, DEFAULT_PHYSICS,
    FEATURES, FEATURE_GROUP_ORDER, FEATURE_HIDDEN_IN_LIST, FONT_SIZE,
    SIZE_LEVELS, SPACE, TURN_STRENGTH_CHOICES, TURN_STRENGTH_DEFAULT,
    _CHAT_THEME, log,
)
from petcore.settings.presets import (
    COMPANION_PRESETS, apply_preset_to_app, detect_active_preset, get_preset,
)
from petcore.settings.widgets import CollapsibleSection
from petcore.toggle_switch import SettingToggleRow

class CoreSettingsPages:

    def _build_live_gen_row(self, lay):
        try:
            from petcore.consts import LIVE_GEN_DAILY_MAX
            used = 0
            try:
                if getattr(self.app, "_care", None) is not None:
                    used = self.app._care.live_gen_used_today()
            except Exception:
                pass
            _lg_desc = (
                "开启后弹提醒时现场生成一句（每天最多 %d 次，今日已用 %d 次），"
                "关闭时只从缓存池抽取（0 token）。"
                % (LIVE_GEN_DAILY_MAX, used))
            row_w = SettingToggleRow(
                "提醒也实时生成（耗 token）",
                checked=bool(self.app.is_enabled("care_live_generate")),
                desc=_lg_desc)
            cb = row_w.switch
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
            lay.addWidget(row_w)
        except Exception as ex:
            log("[设置] 实时生成开关失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _info_btn(self, title, text, size=18):
        b = QPushButton("i")
        b.setObjectName("DialogInfoBtn")
        t = _CHAT_THEME or {}
        b.setStyleSheet(
            "QPushButton#DialogInfoBtn { padding: 0; font-size: 12px; font-weight: 700;"
            "border: 1px solid %s; border-radius: %dpx; background: %s; color: %s; }"
            "QPushButton#DialogInfoBtn:hover { background: %s; color: %s; }"
            % (t.get("border", "#e4e7ef"), size // 2, t.get("focus_bg", "#eef0fd"),
               t.get("sub", "#8a8f9c"), t.get("accent", "#5686fe"), t.get("accent_fg", "#ffffff")))
        b.setFixedSize(size, size)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setToolTip(text)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b.clicked.connect(
            lambda _=False, t=text, n=title:
            QMessageBox.information(self, n, t))
        return b

    def _build_features_page(self, lay):
        self._title(lay, "功能开关",
                    "关掉的功能不会再触发。带「重启生效」的要重启程序。")
        self._feature_boxes = {}
        self._build_preset_card(lay)
        groups = {}
        for key, spec in FEATURES.items():
            if key in FEATURE_HIDDEN_IN_LIST:
                continue        # 只在专属页显示，不在总开关页重复
            groups.setdefault(spec.get("group", "其它"), []).append((key, spec))
        order = [g for g in FEATURE_GROUP_ORDER if g in groups]
        order += [g for g in groups if g not in order]
        for idx, gname in enumerate(order):
            card_lay = self._card(lay, gname, expanded=(idx == 0))
            for key, spec in groups[gname]:
                if key == "care_live_generate":
                    continue        # 已由 _build_live_gen_row 显示（带今日计数），不重复
                note = "重启生效" if spec.get("needs_restart") else None
                cb = self._check(
                    card_lay, spec["name"], self.app.is_enabled(key),
                    lambda on, k=key: self.app.set_feature(k, on),
                    spec.get("desc"), note)
                self._feature_boxes[key] = cb
        live_card = self._card(lay, "实时台词", expanded=False)
        self._build_live_gen_row(live_card)
        self._refresh_preset_highlight()
        lay.addStretch(1)

    def _build_preset_card(self, lay):
        card_lay = self._card(lay, "一键陪伴预设", collapsible=False)
        row = QHBoxLayout()
        row.setSpacing(SPACE[2])
        self._preset_buttons = {}
        for spec in COMPANION_PRESETS:
            label = spec.title + ("（%s）" % spec.badge if spec.badge == "推荐" else "")
            btn = QPushButton(label)
            btn.setToolTip(spec.summary)
            btn.setMinimumHeight(32)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(
                lambda _=False, pid=spec.preset_id: self._on_preset_clicked(pid))
            row.addWidget(btn)
            self._preset_buttons[spec.preset_id] = btn
        row.addStretch(1)
        card_lay.addLayout(row)
        self._preset_status_lab = QLabel("")
        self._preset_status_lab.setWordWrap(True)
        card_lay.addWidget(self._preset_status_lab)

    def _on_preset_clicked(self, preset_id):
        ok, msg = apply_preset_to_app(self.app, preset_id)
        if ok:
            for key, cb in getattr(self, "_feature_boxes", {}).items():
                cb.blockSignals(True)
                cb.setChecked(self.app.is_enabled(key))
                cb.blockSignals(False)
        self._refresh_preset_highlight()
        self._setting_feedback(ok, msg)

    def _refresh_preset_highlight(self):
        active = detect_active_preset(getattr(self.app, "cfg", None))
        for pid, btn in getattr(self, "_preset_buttons", {}).items():
            btn.setProperty("btnRole", "primary" if pid == active else "")
            st = btn.style()
            if st is not None:
                st.unpolish(btn)
                st.polish(btn)
            btn.update()
        lab = getattr(self, "_preset_status_lab", None)
        if lab is not None:
            spec = get_preset(active)
            lab.setText(("当前：%s —— %s" % (spec.title, spec.summary))
                        if spec else "当前：自定义配置")

    def _build_pet_page(self, lay):
        from petcore.settings.wardrobe import WardrobeSection
        self._title(lay, "宠物管理", "可以养多只。至少要留一只。")
        self._build_pet_list_group(self._card(lay, "已养宠物"))
        self._build_pet_selected_group(self._card(lay, "选中的宠物"))
        wardrobe_lay = self._card(lay, "形态与衣橱")
        self.wardrobe_section = WardrobeSection(self)
        wardrobe_lay.addWidget(self.wardrobe_section)
        self._build_pet_physics_group(self._card(lay, "物理与重力", expanded=False))
        self._build_pet_window_group(self._card(lay, "窗口显示", expanded=False))
        lay.addStretch(1)
        self._refresh_pet_physics_state()

    def _build_pet_list_group(self, lay):
        from PySide6.QtCore import QSize
        self.pet_list = QListWidget()
        self.pet_list.setObjectName("SettingsNav")
        self.pet_list.setIconSize(QSize(34, 34))
        self.pet_list.setSpacing(2)
        self.pet_list.setFixedHeight(176)
        self.pet_list.currentRowChanged.connect(lambda _r: self.refresh_pet_page())
        lay.addWidget(self.pet_list)

        row = QHBoxLayout()
        add = QPushButton("添加宠物")
        add.setProperty("btnRole", "primary")
        add.clicked.connect(self._on_add_pet)
        rm = QPushButton("删除选中")
        rm.setProperty("btnRole", "danger")
        rm.clicked.connect(self._delete_selected_pet)
        spread = QPushButton("一键散开")
        spread.setToolTip("把多只桌宠横向整齐排开，防止重叠")
        spread.clicked.connect(self._on_spread_pets)
        row.addWidget(add)
        row.addWidget(rm)
        row.addWidget(spread)
        row.addStretch(1)
        lay.addLayout(row)

    def _build_pet_selected_group(self, lay):
        from PySide6.QtWidgets import QAbstractSpinBox, QCheckBox, QComboBox, QLineEdit

        nm_row = QHBoxLayout()
        nm_lbl = QLabel("名称")
        nm_lbl.setFixedWidth(96)
        nm_row.addWidget(nm_lbl)
        self.pet_name_edit = QLineEdit()
        self.pet_name_edit.setPlaceholderText("给这只宠物起个名字（最多 24 字）")
        self.pet_name_edit.setMaxLength(24)
        self.pet_name_edit.returnPressed.connect(self._on_rename_selected_pet)
        nm_save = QPushButton("保存名字")
        nm_save.clicked.connect(self._on_rename_selected_pet)
        nm_row.addWidget(self.pet_name_edit, 1)
        nm_row.addWidget(nm_save)
        lay.addLayout(nm_row)

        self._pet_size_row = QHBoxLayout()
        self.pet_size_box = self._combo_row(
            lay, "大小", [(k, v) for k, v in SIZE_LEVELS.items()], 0.7,
            lambda v: self._apply_to_selected("size", v))
        self.pet_mode_box = self._combo_row(
            lay, "模式",
            [("自由散步", "wander"), ("跟随鼠标", "follow"), ("原地待着", "still")], "wander",
            lambda v: self._apply_to_selected("mode", v))

        from petcore.toggle_switch import ToggleSwitch
        perch_row = QHBoxLayout()
        p_lbl = QLabel("趴在窗边")
        p_lbl.setFixedWidth(96)
        perch_row.addWidget(p_lbl)
        self.pet_perch_sw = ToggleSwitch("")
        self.pet_perch_sw.setChecked(False)
        self.pet_perch_sw.toggled.connect(self._on_selected_perch_toggled)
        perch_row.addWidget(self.pet_perch_sw)
        self.pet_perch_side_box = QComboBox()
        for lbl, skey in (("自动环绕", "auto"), ("上方", "top"), ("右侧", "right"), ("左侧", "left"), ("下方", "bottom")):
            self.pet_perch_side_box.addItem(lbl, skey)
        self.pet_perch_side_box.currentIndexChanged.connect(self._on_selected_perch_side_changed)
        perch_row.addWidget(self.pet_perch_side_box)
        perch_rst = QPushButton("重置沿边")
        perch_rst.clicked.connect(self._on_selected_perch_reset)
        perch_row.addWidget(perch_rst)
        perch_row.addStretch(1)
        lay.addLayout(perch_row)

        vis_row = QHBoxLayout()
        act_lbl = QLabel("快捷操作")
        act_lbl.setFixedWidth(96)
        vis_row.addWidget(act_lbl)
        self.pet_locate_btn = QPushButton("找一下")
        self.pet_locate_btn.setToolTip("让这只宠物在屏幕上跳一下并打招呼")
        self.pet_locate_btn.clicked.connect(self._on_locate_selected_pet)
        vis_row.addWidget(self.pet_locate_btn)
        self.pet_vis_btn = QPushButton("隐藏这只")
        self.pet_vis_btn.clicked.connect(self._toggle_selected_visible)
        vis_row.addWidget(self.pet_vis_btn)
        center = QPushButton("居中")
        center.clicked.connect(lambda _=False: self._apply_position(center=True))
        vis_row.addWidget(center)
        snap = QPushButton("回到屏幕内")
        snap.clicked.connect(lambda _=False: self._apply_position(snap=True))
        vis_row.addWidget(snap)
        self.pet_lock_cb = QCheckBox("锁定位置")
        self.pet_lock_cb.setToolTip("开启后，看屏自动避让不会挪动这只宠物")
        self.pet_lock_cb.toggled.connect(self._on_selected_lock_toggled)
        vis_row.addWidget(self.pet_lock_cb)
        vis_row.addStretch(1)
        lay.addLayout(vis_row)

        pos = QHBoxLayout()
        name = QLabel("精确坐标")
        name.setFixedWidth(96)
        pos.addWidget(name)
        self.pos_x = QSpinBox()
        self.pos_x.setRange(-10000, 10000)
        self.pos_x.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.pos_x.setFixedWidth(72)
        self.pos_y = QSpinBox()
        self.pos_y.setRange(-10000, 10000)
        self.pos_y.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.pos_y.setFixedWidth(72)
        pos.addWidget(QLabel("X"))
        pos.addWidget(self.pos_x)
        pos.addWidget(QLabel("Y"))
        pos.addWidget(self.pos_y)
        apply_pos = QPushButton("应用坐标")
        apply_pos.clicked.connect(self._apply_position)
        pos.addWidget(apply_pos)
        pos.addStretch(1)
        lay.addLayout(pos)

    def _build_pet_physics_group(self, lay):

        _ph = self.app._physics_cfg()
        self._feature_boxes["physics"] = self._check(
            lay, "甩抛物理", self.app.is_enabled("physics"),
            lambda on: self._on_physics_toggle(on),
            "拖拽用弹簧跟随、松手按速度甩抛、落地反弹与挤压")

        self._top_bounce_box = self._check(
            lay, "顶部反弹", bool(_ph.get("top_bounce", True)),
            lambda on: self.app.set_physics("top_bounce", bool(on)),
            "撞到屏幕顶部时反弹；关闭则贴顶停住",
            indent=22)
        self._smash_spin_box = self._check(
            lay, "撞飞彩蛋", bool(self.app.cfg.get("smash_spin", True)),
            lambda on: self._set_anim_cfg("smash_spin", bool(on)),
            "高速甩飞撞到屏幕边缘时，头部跟随速度方向旋转，停稳后回正",
            indent=22)

        self._pet_collision_box = self._check(
            lay, "宠物互撞", bool(_ph.get("pet_collision", False)),
            lambda on: self.app.set_physics("pet_collision", bool(on)),
            "多只宠物碰到会互相弹开（只有一只宠物时不可用）",
            note="多只时生效",
            indent=22)
        self._collision_hint = QLabel("")
        self._collision_hint.hide()

    def _build_pet_window_group(self, lay):

        cfg = self.app.cfg
        self._check(lay, "窗口置顶", bool(cfg.get("topmost", True)),
                    lambda on: self.app.set_topmost(on))
        self._check(lay, "鼠标穿透（点不到它）", bool(cfg.get("passthrough", False)),
                    lambda on: self.app.set_passthrough(on),
                    "开启后只能从托盘菜单取消")
        self._feature_boxes["capture_hide"] = self._check(
            lay, "截屏时隐藏",
            self.app.is_enabled("capture_hide"),
            lambda on: self.app.set_feature("capture_hide", bool(on)),
            "从系统截图 / 录屏里排除，并在截图工具出现时自动隐藏（关闭后就能被拍到）")
        self._check(
            lay, "看屏自动避让（0 token）",
            bool(cfg.get("pet_screen_avoid", False)),
            lambda on: self.app.set_screen_avoid_enabled(bool(on)),
            "本地分析屏幕留白（< 15ms），自动把多只宠物挪到不挡文字和按钮的空位")
        self._check(
            lay, "多宠自动聊天（0 token）",
            bool(cfg.get("pet_auto_social", True)),
            lambda on: self.app.set_auto_social_enabled(bool(on)),
            "多只宠物偶遇或靠近时自动面对面聊两句（带冷却防刷屏）")

    def _hint_style(self):
        t = self._theme()
        return "color:%s;font-size:%dpx;" % (
            t.get("sub", "#8a8f9c"), FONT_SIZE["2xs"])

    def _refresh_pet_physics_state(self):
        try:
            physics_on = self.app.is_enabled("physics")
            for w in (getattr(self, "_top_bounce_box", None),
                      getattr(self, "_smash_spin_box", None)):
                if w is not None:
                    w.setEnabled(physics_on)
            box = getattr(self, "_pet_collision_box", None)
            hint = getattr(self, "_collision_hint", None)
            if box is not None:
                n = len(self.app.cfg.get("pets") or [])
                multi = n > 1
                box.setEnabled(physics_on and multi)
                if hint is not None:
                    if not multi:
                        hint.setText("多只时生效")
                        hint.setStyleSheet(self._hint_style())
                    elif not physics_on:
                        hint.setText("需先开启甩抛物理")
                        hint.setStyleSheet(self._hint_style())
                    else:
                        hint.setText("多只时生效")
                        hint.setStyleSheet(self._hint_style())
        except Exception as ex:
            log("[设置] 刷新物理组状态失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    # 兼容旧名字（别处可能还在调）

    def _build_motion_page(self, lay):
        self._title(lay, "物理 · 动画", "物理：拖拽手感和反弹。动画：动作频率和帧素材。改完立即生效。\n"
                    "「顶部反弹 / 宠物互撞 / 隐藏时暂停动画 / 撞飞彩蛋」在「宠物」页。")
        self._build_motion_physics(self._card(lay, "物理参数"))
        self._build_motion_anim(self._card(lay, "动画与气泡"))
        self._build_motion_frame(self._card(lay))
        self._build_motion_strength(self._card(lay))
        self._build_motion_tiers(self._card(lay))
        self._build_motion_debug(self._card(lay))

    def _build_motion_physics(self, lay):
        ph = self.app._physics_cfg()
        self._physics_sliders = {}
        specs = [
            ("gravity", "重力", 200, 6000, 50, "像素/秒²"),
            ("elasticity", "弹性", 0.0, 1.0, 0.05, "0~1"),
            ("friction", "摩擦", 0.0, 20.0, 0.5, ""),
            ("power", "总力度", 0.2, 3.0, 0.1, "倍率"),
            ("spring_stiffness", "弹簧刚度", 20, 1200, 20, ""),
            ("spring_damping", "弹簧阻尼", 2, 120, 2, ""),
        ]
        for key, label, lo, hi, step, suffix in specs:
            cur = ph.get(key, DEFAULT_PHYSICS.get(key, lo))
            self._physics_sliders[key] = self._slider_row(
                lay, label, cur, lo, hi, step, None,
                lambda v, k=key: self.app.set_physics(k, v), suffix)

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 4, 0, 0)
        btn = QPushButton("恢复默认（物理）")
        btn.clicked.connect(self._reset_physics)
        btn_row.addWidget(btn)
        btn_row.addStretch(1)
        lay.addLayout(btn_row)

    def _build_motion_anim(self, lay):
        self._anim_sliders = {}
        weights = self.app.cfg.get("animation_weights") or {}
        labels = {"idle": "待机权重", "turn": "转向权重", "move": "移动权重"}
        for key in ("idle", "turn", "move"):
            cur = weights.get(key, ACTION_CATEGORY_WEIGHTS.get(key, 5))
            self._anim_sliders[key] = self._slider_row(
                lay, labels[key], cur, 0, 50, 1, None,
                lambda v, k=key: self._set_anim_weight(k, v), "")

        lay.addWidget(self._sep_line())
        self._combo_row(
            lay, "减少动效",
            [(label, key) for label, key in ANIMATION_MODE_CHOICES],
            self.app.cfg.get("animation_mode", "auto"),
            lambda v: self.app.set_animation_mode(str(v)))

        lay.addWidget(self._sep_line())
        self._combo_row(
            lay, "播放速率",
            [("%.2gx" % r, r) for r in ANIM_RATE_CHOICES],
            self.app.cfg.get("anim_rate", ANIM_RATE_DEFAULT),
            lambda v: self._set_anim_rate(float(v)))

        self._bubble_scale_row = self._slider_row(
            lay, "气泡文字", int(round(float(self.app.cfg.get("bubble_scale", 1.0)) * 100)),
            50, 300, 10, None,
            lambda v: self._set_bubble_scale(int(v)), "%")

    def _build_motion_frame(self, lay):
        fa = self.app.cfg.get("frame_anim")
        if not isinstance(fa, dict):
            fa = {}
        self._frame_section = CollapsibleSection("帧序列动画", expanded=True, state_key="sec_frame", app=self.app)
        _fbody = self._frame_section.body_layout

        self._frame_anim_box = self._check(
            _fbody, "启用帧序列动画", bool(fa.get("enabled", True)),
            lambda on: self._set_frame_anim(on),
            "桌宠有两套动画引擎：\n"
            "· 代码变形——实时拉伸/旋转一张图，省内存但略僵。\n"
            "· 帧序列动画——每个动作一整套手绘 PNG 逐帧播放（12 fps），"
            "像看动画一样流畅。\n"
            "动作目录 sprites/anim/<动作名>/ 里有 png 就走帧序列，"
            "没有的仍用代码变形。\n\n"
            "关掉后所有动作退回代码变形，画面变糙但能省内存"
            "（缓存 4 个动作约 92 MB）。")

        row = QHBoxLayout()
        row.addSpacing(22)
        reload_btn = QPushButton("重新扫描帧目录")
        reload_btn.setToolTip("往 sprites/anim/ 加了新动作文件夹后点这里，不用重启")
        reload_btn.clicked.connect(lambda _=False: self._reload_frames())
        row.addWidget(reload_btn)
        clear_btn = QPushButton("释放帧缓存")
        clear_btn.setToolTip("立刻清空内存里的帧图，下次播放时再从磁盘加载")
        clear_btn.clicked.connect(lambda _=False: self._clear_frames())
        row.addWidget(clear_btn)
        row.addStretch(1)
        _fbody.addLayout(row)

        lay.addWidget(self._frame_section)

    def _build_motion_strength(self, lay):
        self._combo_row(
            lay, "转向强度",
            [(label, v) for label, v in TURN_STRENGTH_CHOICES],
            self.app.cfg.get("turn_strength", TURN_STRENGTH_DEFAULT),
            lambda v: self._set_strength("turn_strength", v))
        self._combo_row(
            lay, "代码动作强度",
            [(label, v) for label, v in ACTION_STRENGTH_CHOICES],
            self.app.cfg.get("action_strength", ACTION_STRENGTH_DEFAULT),
            lambda v: self._set_strength("action_strength", v))

    def _build_motion_tiers(self, lay):
        tiers = self.app.cfg.get("animation_tiers") or {}
        self._tier_sliders = {}
        tier_labels = {"small": "小动作概率", "medium": "中动作概率", "large": "大动作概率"}
        for key in ("small", "medium", "large"):
            cur = float(tiers.get(key, ANIMATION_TIERS_DEFAULT.get(key, 0)) or 0) * 100.0
            self._tier_sliders[key] = self._slider_row(
                lay, tier_labels[key], cur, 0, 100, 5, None,
                lambda v, k=key: self._set_tier_weight(k, v), "%")

    def _build_motion_debug(self, lay):
        self._debug_section = CollapsibleSection(
            "当前状态", expanded=False, state_key="sec_debug", app=self.app)
        _dbgbody = self._debug_section.body_layout
        self._idle_state = QLabel("")
        self._idle_state.setWordWrap(True)
        _t = self._theme()
        self._idle_state.setStyleSheet(
            "color:%s;font-size:%dpx;margin-left:%dpx;"
            % (_t.get("sub", "#8a8f9c"), FONT_SIZE["2xs"], SPACE[2]))
        _dbgbody.addWidget(self._idle_state)
        self._action_log = QLabel("")
        self._action_log.setWordWrap(True)
        self._action_log.setStyleSheet(
            "color:%s;font-size:%dpx;margin-left:%dpx;"
            "font-family:Consolas,monospace;"
            % (_t.get("sub", "#8a8f9c"), FONT_SIZE["2xs"], SPACE[2]))
        _dbgbody.addWidget(self._action_log)
        lay.addWidget(self._debug_section)

        self._debug_timer = QTimer(self)
        self._debug_timer.setInterval(2000)
        self._debug_timer.timeout.connect(self._refresh_debug)
        self._debug_section.toggled.connect(self._on_debug_toggled)

        btn = QPushButton("恢复默认（动画）")
        btn.clicked.connect(self._reset_anim)
        lay.addWidget(btn)
        self._refresh_frame_stat()
        self._refresh_debug()

    def _set_bubble_scale(self, percent):
        v = max(50, min(150, int(percent))) / 100.0
        if not self._save_settings({"bubble_scale": v}):
            return False
        for w in self.app.pets:
            try:
                w.apply_bubble_scale()
            except Exception:
                pass
        return True
