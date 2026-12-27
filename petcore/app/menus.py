# -*- coding: utf-8 -*-
"""menus.py — 桌宠右键菜单、换装子菜单与系统托盘菜单构造（从 app/controls.py 拆出）。"""

def _add_quiet_mode_menu(self, menu):
    """安静模式子菜单：宿主没实现一键安静相关方法时静默跳过。

    菜单项：
      1) 安静 1 小时（只动不冒泡）→ set_quiet_hours(1.0)
      2) 安静到明天（08:00）    → set_quiet_until_tomorrow()
      3) 恢复主动陪伴            → clear_quiet_mode()
    """
    for _name in ("set_quiet_hours", "set_quiet_until_tomorrow", "clear_quiet_mode"):
        if not callable(getattr(self, _name, None)):
            return
    label = getattr(self, "quiet_mode_label", None)
    if callable(label):
        try:
            label = label()
        except Exception:
            label = None
    is_quiet = False
    checker = getattr(self, "is_quiet_mode", None)
    if callable(checker):
        try:
            is_quiet = bool(checker())
        except Exception:
            is_quiet = False
    title = "安静模式（%s）" % label if (is_quiet and label) else "安静模式"
    sub = menu.addMenu(title)
    a1 = sub.addAction("安静 1 小时（只动不冒泡）")
    a1.triggered.connect(lambda: self.set_quiet_hours(1.0))
    a2 = sub.addAction("安静到明天（08:00）")
    a2.triggered.connect(lambda: self.set_quiet_until_tomorrow())
    a3 = sub.addAction("恢复主动陪伴")
    a3.triggered.connect(lambda: self.clear_quiet_mode())
    if not is_quiet:
        a3.setEnabled(False)


def build_menu(self, pet=None):
    """宠物右键菜单：只保留常用项，其余全部进「设置…」。

    保持：模式 / 聊天 / 动作 / 看看屏幕 / 查看天气 / 查看余额 /
         时节特效 / 设置… / 退出
    """
    pet = pet or self.main_pet
    m = self._app_runtime['QMenu'](pet)
    try:
        from petcore import ui_style as _US
        from petcore.consts import apply_theme_mode
        t = apply_theme_mode(self.cfg.get("ui_theme", "auto"))
        m.setStyleSheet(_US.menu_qss(t))
    except Exception:
        pass

    mode_menu = m.addMenu("模式")
    for label, key in [("自由散步", "wander"), ("跟随鼠标", "follow"), ("原地待着", "still")]:
        a = mode_menu.addAction(label)
        a.setCheckable(True)
        a.setChecked(pet.mode == key)
        a.triggered.connect(lambda _, k=key, p=pet: p.set_mode(k))
    mode_menu.addSeparator()
    a_perch = mode_menu.addAction("趴在窗口上")
    a_perch.setCheckable(True)
    a_perch.setChecked(bool(getattr(pet, "perch_enabled", lambda: False)()))
    a_perch.triggered.connect(lambda on, p=pet: p.set_perch_enabled(on))

    side_menu = mode_menu.addMenu("趴窗方位")
    cur_side = pet.perch_side() if hasattr(pet, "perch_side") else "auto"
    for slabel, skey in (("自动（默认）", "auto"), ("上方", "top"), ("右侧", "right"), ("左侧", "left"), ("下方", "bottom")):
        sa = side_menu.addAction(slabel)
        sa.setCheckable(True)
        sa.setChecked(cur_side == skey)
        sa.triggered.connect(lambda _=False, s=skey, p=pet: p.set_perch_side(s))
    side_menu.addSeparator()
    side_menu.addAction("重置沿边位置", lambda p=pet: p.reset_perch_position())

    m.addAction("聊天", self._open_chat)
    m.addAction("成长日志", self.open_growth_journal)
    self._build_action_menu(m, pet)
    self._build_outfit_menu(m, pet)

    m.addSeparator()
    _add_quiet_mode_menu(self, m)
    m.addAction("设置…", lambda: self.open_settings())
    m.addAction("退出", self.quit_app)
    return m


def open_growth_journal(self):
    """打开聊天窗口并切换到「大肥鱼成长日志」会话。"""
    self._growth_journal_unread = False
    try:
        from petcore.island.companion_sync import refresh_island_companion_header
        refresh_island_companion_header(self)
    except Exception as exc:
        import logging
        logging.getLogger(__name__).debug("[app.menus] 打开成长日志刷新灵动岛失败: %s", exc)
    self._open_chat()
    cw = getattr(self, "chat_window", None)
    if cw is not None and hasattr(cw, "open_growth_journal"):
        return cw.open_growth_journal()
    return None

def _build_outfit_menu(self, menu, pet):
    """右键「换装与形态」子菜单：一键切换 Q 版↔成人版，按形态分组展示衣橱套装。"""
    try:
        from petcore import consts as _C
        from petcore.pet import outfits as _OF
        om = menu.addMenu("换装与形态")
        cur = pet.current_outfit_id() if hasattr(pet, "current_outfit_id") else _OF.DEFAULT_OUTFIT_ID
        cur_form = pet.current_form() if hasattr(pet, "current_form") else _OF.FORM_CHIBI
        items = _OF.list_outfits(_C.SPRITE_DIR)
        has_other = any(it["form"] != cur_form for it in items)
        toggle_lbl = "切换回 Q 版形态" if cur_form == _OF.FORM_ADULT else "切换为成人形态"
        tact = om.addAction(toggle_lbl, lambda p=pet: p.toggle_form())
        tact.setEnabled(has_other)
        for fkey in (_OF.FORM_CHIBI, _OF.FORM_ADULT):
            group = [it for it in items if it["form"] == fkey]
            if not group:
                continue
            om.addSeparator()
            hdr = om.addAction("── %s ──" % _OF.FORM_LABELS[fkey])
            hdr.setEnabled(False)
            for item in group:
                act = om.addAction(item["label"])
                act.setCheckable(True)
                act.setChecked(item["id"] == cur)
                act.triggered.connect(lambda _=False, oid=item["id"], p=pet: p.set_outfit(oid))
        om.addSeparator()
        om.addAction("打开衣橱目录", lambda p=pet: p.open_outfits_dir())
    except Exception:
        pass

def _add_tray_ocr_action(self, menu):
    """托盘里显示本地取字状态，点它直接取字。

    为什么要放托盘：OCR 就绪状态原先只有设置页能看到，
    用户每次都得进设置确认「F2 到底能不能用」。放到托盘后
    右键一眼就知道，而且能直接点它取字。

    菜单项文字随状态变：
      开关关着        → 「本地取字（已关闭）」
      已就绪          → 「本地取字（F2）」        点击 → 直接取字
      启动中/重启中   → 「本地取字（启动中…）」
      出错            → 「本地取字（失败，点此重试）」
    """
    try:
        svc = getattr(self, "_ocr_service", None)
        if svc is None:
            return
        key = "F2"
        try:
            key = (svc.config() or {}).get("hotkey", "f2").upper()
        except Exception:
            pass
        if not svc.enabled:
            label, tip, enabled = "本地取字（已关闭）", "到 设置 →「本地取字」里开启", False
        elif svc.ready:
            label, tip, enabled = ("本地取字（%s）" % key,
                                   "按 %s 框选取字；点这里也可以" % key, True)
        elif svc.phase in ("starting", "pending"):
            label, tip, enabled = ("本地取字（启动中…）",
                                   "取字服务正在启动，稍等就好", False)
        elif svc.phase == "error":
            label, tip, enabled = ("本地取字（失败，点此重试）",
                                   svc.status or "取字服务异常", True)
        elif svc.phase == "blocked":
            label, tip, enabled = ("本地取字（被占用）",
                                   svc.status or "原 F2 工具仍在运行", False)
        else:
            # idle 但没 ready：可能刚好在退避重启
            label, tip, enabled = ("本地取字（未就绪，点此启动）",
                                   svc.status or "取字服务未启动", True)

        act = menu.addAction(label, self.open_local_ocr)
        act.setEnabled(enabled)
        if tip:
            act.setToolTip(tip)
    except Exception as ex:
        # 托盘菜单不能因为这一项失败就整个建不出来
        try:
            self._app_runtime['log'](
                "[取字] 托盘状态项构建失败: %s: %s"
                % (type(ex).__name__, ex),
                self._app_runtime['logging'].WARNING)
        except Exception:
            pass

def build_tray_menu(self):
    """托盘菜单：显示/隐藏、本地取字、回到屏幕内、设置…、退出。"""
    pet = self.main_pet
    m = self._app_runtime['QMenu'](pet)
    m.addAction("显示/隐藏", lambda: self.toggle_visible(self.main_pet))
    # 本地取字：一眼看到状态，点它直接取字（不用先进设置页确认）
    self._add_tray_ocr_action(m)
    m.addAction("回到屏幕内", lambda: pet.snap_into_screen())
    _add_quiet_mode_menu(self, m)
    m.addSeparator()
    # 「别吵我」：全局静默，不影响待办/日程（那是约定）
    _mute_left = 0
    try:
        if self._care is not None:
            _mute_left = int(self._care.global_muted_left() // 60)
    except Exception:
        pass
    if _mute_left > 0:
        m.addAction("取消静默（还剩 %d 分钟）" % _mute_left,
                     self._clear_care_mute)
    else:
        m.addAction("别吵我（4 小时）", lambda: self.mute_care_all(4))
    m.addSeparator()
    m.addAction("设置…", lambda: self.open_settings())
    # 「重启」：重新加载代码，调试时免去手动开关
    m.addAction("重启", self.restart_app)
    m.addAction("退出", self.quit_app)
    return m

