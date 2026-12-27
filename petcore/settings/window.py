# -*- coding: utf-8 -*-
"""大肥鱼桌宠 —— 统一设置窗口（10 个分页）。

从 桌宠.py 拆分（第 23 批重构）。依赖 petcore.consts，
通过 `self.app`（PetApp）访问应用级功能。
"""
import datetime
import copy
import json
import logging
import math
import os
import random
import re
import sys
import io
import time

from PySide6.QtCore import (Qt, QTimer, QPoint, QPointF, QRectF, QThread, Signal,
                            QEvent, QObject, QBuffer, QIODevice)
from PySide6.QtGui import (QPainter, QPixmap, QFont, QColor, QIcon, QFontMetrics,
                           QPolygonF, QPalette, QPainterPath, QPen, QImage,
                           QRadialGradient, QCursor, QLinearGradient, QBrush)
from PySide6.QtWidgets import (QApplication, QWidget, QMenu, QSystemTrayIcon,
                               QMessageBox, QInputDialog, QLineEdit, QVBoxLayout,
                               QHBoxLayout, QPushButton, QFrame, QDialog, QToolButton,
                               QLabel, QScrollArea, QTextEdit, QListWidget,
                               QListWidgetItem, QSizePolicy, QComboBox, QCheckBox,
                               QSlider, QSpinBox, QDoubleSpinBox, QStackedWidget,
                               QAbstractItemView, QFormLayout, QTabWidget, QGridLayout, QLayout,
                               QDialogButtonBox)

from petcore.consts import *          # noqa: F401,F403
from petcore.form_layout import form_sizing_qss
from petcore.qss_settings import settings_qss
from petcore.settings.nav import SettingsNavPanel
from petcore.toggle_switch import ToggleSwitch, SettingControlRow, SettingToggleRow, ValuePill
from petcore.proactive import screen as PS  # noqa: F401  主动看屏配置（设置页要用）
from petcore.vision import services as VS  # noqa: F401  多服务多 Key（设置页要用）
import petcore.llm_services as LS       # noqa: F401  通用多服务（聊天侧要用）
from petcore import ui_style
from petcore.consts import (log, LOG, APP_DIR, BUNDLE_DIR, SPRITE_DIR,   # noqa: F401
                            CONFIG_PATH, CHAT_PATH, MEMORY_PATH, LOG_PATH,
                            _FRAME_CACHE, _CHAT_THEME, _CHAT_CODE_RE,
                            _LENGTH_LINE_RE, _RECT, _LOG_READY,
                            _coerce_pet, _default_features,
                            _default_pet, _default_remind_extras,
                            _default_reminders, _default_usage,
                            _excepthook, _html_escape_text, _is_number,
                            _merge_remind_extras, _migrate_legacy_features,
                            _setup_logging, _thread_excepthook, _valid_hhmm)

from petcore.settings.widgets import (  # noqa: F401
    _VisionBus, _ChatBus, CollapsibleSection, ChatGroupBox,
    _ChatModelGroup, _VisionGroup, _FieldDialog, _CityDialog, ReminderTabs,
)
from petcore.settings.core_pages import CoreSettingsPages
import petcore.settings.window_helpers as wh


from petcore.settings.partner import PartnerSettingsPage
from petcore.settings.chat import ChatSettingsPage
from petcore.settings.vision import VisionSettingsPage
from petcore.settings.persona import PersonaSettingsPage
from petcore.settings.proactive import ProactiveSettingsPage
from petcore.settings.pet_motion import PetMotionSettingsPage
from petcore.settings.services import ServiceSettingsPages
from petcore.settings.general import GeneralSettingsPage
from petcore.settings.data import DataSettingsPage
from petcore.settings.context import ContextSettingsPage

class SettingsWindow(CoreSettingsPages, PartnerSettingsPage, ChatSettingsPage, VisionSettingsPage, PersonaSettingsPage, ProactiveSettingsPage, PetMotionSettingsPage, ServiceSettingsPages, GeneralSettingsPage, DataSettingsPage, ContextSettingsPage, QDialog):
    """统一设置窗口：左侧分页，右侧内容。所有入口都从这里进（右键「设置…」/ 托盘）。"""

    # 主动搭话测试结果回主线程（worker 线程只 emit）
    _pro_test_done = Signal(object, str, str, float, str, bool, bool)
    _voice_test_done = Signal(object, str, float)   # 测试语音：wav, err, 耗时
    _update_done = Signal(str, str, str)            # 检查更新：tag, page, err

    PAGES = [
        ("features", "功能开关"),
        ("pet", "宠物"),
        ("motion", "物理·动画"),
        ("reminder", "提醒"),
        ("partner", "伙伴"),
        ("chat", "聊天"),
        ("vision", "视觉"),
        ("proactive", "主动搭话"),
        ("voice", "语音"),
        ("general", "通用"),
        ("context", "上下文与感知"),
        ("local_ocr", "本地取字"),
        ("island", "灵动岛"),
        ("data", "数据管理"),
    ]

    # 人设台词生成完成: 成功, 消息, 池数量
    _persona_gen_result = Signal(object)   # 台词池生成结果（dict）

    def __init__(self, app, page=None):
        self._settings_runtime = dict(globals())
        self._settings_runtime["QCheckBox"] = ToggleSwitch
        super().__init__(app.main_pet)
        self.app = app
        self.pet = app.main_pet
        self.setObjectName("SettingsWindow")
        self.setWindowTitle("大肥鱼桌宠 · 设置")
        self.setMinimumSize(760, 560)
        # 恢复上次的位置/尺寸（多屏安全，不合法则居中 860x640）
        restore_window_geometry(app.cfg, "win_settings", self, 860, 640,
                                min_w=760, min_h=560)
        # 先同步当前主题模式（确保未开聊天窗口时也能正确跟随系统或用户偏好）
        apply_theme_mode(app.cfg.get("ui_theme", "auto"))
        # P2-1：应用全局基础控件 QSS（theme_qss）+ 窗口专属规则。
        # theme_qss 不含 objectName 选择器，不会覆盖下面的 #DialogInfoBtn。
        self._apply_window_qss()
        self._init_persona_widgets()
        self._build_ui()
        # 视觉识别的跨线程信号（替代在线程里用 QTimer.singleShot）
        self._vbus = _VisionBus(self)
        self._vbus.base_found.connect(self._on_vision_base_found)
        self._vbus.model_found.connect(self._on_vision_model_found)
        self._vbus.progress.connect(self._on_vision_progress)
        self._vbus.test_done.connect(self._on_vision_test_done)
        self._vbus.real_done.connect(self._vision_real_test_done)

        # 聊天 Key 识别的跨线程信号
        self._cbus = _ChatBus(self)
        self._cbus.base_found.connect(self._on_chat_base_found)
        self._cbus.model_found.connect(self._on_chat_model_found)
        self._cbus.progress.connect(self._on_chat_progress)
        self._cbus.test_done.connect(self._on_chat_test_done)
        if page:
            self._select_page(page)
        self.reload()
        self.setStyleSheet(self.styleSheet() + form_sizing_qss())
        # 分领域只读快照：无关功能变化不刷新当前设置页。
        try:
            self.app.state.pet_changed.connect(self._on_pet_state_snapshot)
        except Exception:
            pass
        self.app.state.reminder_changed.connect(self._on_reminder_state_changed)
        if hasattr(self, "_nav_panel") and hasattr(self._nav_panel, "search_edit"):
            self._nav_panel.search_edit.textChanged.connect(self._expand_cards_for_search)

    def _theme(self):
        """取当前主题字典（P2-1：设置窗口统一的取色入口）。"""
        try:
            return _CHAT_THEME or {}
        except Exception:
            return {}

    def _apply_window_qss(self):
        """窗口级样式：统一使用 petcore.qss_settings（支持亮/暗双主题）。"""
        t = self._theme()
        if not t:
            try:
                t = CHAT_THEME_LIGHT
            except Exception:
                t = {}
        try:
            base = theme_qss(t) if callable(globals().get("theme_qss")) else ""
        except Exception:
            base = ""
        self.setStyleSheet((base or "") + "\n" + settings_qss(t) + "\n" + form_sizing_qss())

    def _on_ui_theme_changed(self, mode):
        """切换外观主题（跟随系统 / 浅色 / 深色）并跨窗口实时热刷新。"""
        mode = mode if mode in ("auto", "light", "dark") else "auto"
        if not self._save_settings({"ui_theme": mode}):
            return False
        apply_theme_mode(mode)
        self._apply_window_qss()
        if hasattr(self, "_nav_panel"):
            self._nav_panel.refresh_icons()
        for sec in self.findChildren(CollapsibleSection):
            sec._apply_header_qss()
        for sw in self.findChildren(ToggleSwitch):
            sw.update()
        cw = getattr(self.app, "chat_window", None)
        if cw is not None and hasattr(cw, "_apply_theme"):
            try:
                cw._apply_theme()
            except Exception:
                pass
        return True

    def _remember_geometry(self):
        """记住窗口位置/尺寸（closeEvent / hideEvent 共用）。"""
        try:
            save_window_geometry(self.app.cfg, "win_settings", self)
            self.app.save_cfg()
        except Exception as ex:
            log("[窗口] 保存设置窗口位置失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)


    # ---------- 骨架 ----------
    def _build_ui(self):
        root = QHBoxLayout(self)
        # 小逻辑屏由页面原滚动区承接，不能让布局重新抬高已夹取的整窗下限。
        root.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(14)

        # 隐藏的索引列表与 PAGES 保持 1:1 映射，兼容外部/测试调用 setCurrentRow()
        self.list = QListWidget(self)
        self.list.setObjectName("SettingsNav")
        for key, label in self.PAGES:
            self.list.addItem(label)
        self.list.currentRowChanged.connect(self._on_page_changed)
        self.list.hide()

        self._nav_panel = SettingsNavPanel(self.PAGES, self)
        self._nav_panel.page_selected.connect(self._select_page)
        root.addWidget(self._nav_panel)

        right = QVBoxLayout()
        right.setSpacing(10)
        self.stack = QStackedWidget(self)
        self._pages = {}
        # 主动搭话测试结果（一次性连接，避免重复触发）
        self._pro_test_done.connect(self._on_pro_test_done)
        # 检查更新结果（后台线程 → 主线程）
        self._update_done.connect(self._on_update_done)
        # 台词池生成结果（后台线程 → 主线程）
        self._persona_gen_result.connect(self._on_persona_gen_result)
        for key, _label in self.PAGES:
            page_w, lay = self._make_page_container()
            self._pages[key] = lay
            self.stack.addWidget(page_w)
        right.addWidget(self.stack, 1)

        footer_sep = QFrame()
        footer_sep.setObjectName("SettingsFooterSep")
        footer_sep.setFrameShape(QFrame.Shape.HLine)
        right.addWidget(footer_sep)

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(4, 2, 4, 0)
        btn_row.setSpacing(10)
        self._settings_save_hint = QLabel("")
        self._settings_save_hint.setObjectName("SettingsSaveHint")
        self._settings_save_hint.setProperty("saveState", "idle")
        self._settings_save_hint.setWordWrap(True)
        self._settings_save_hint.setAccessibleName("设置保存结果")
        self._settings_save_hint.setTextFormat(Qt.TextFormat.PlainText)
        btn_row.addWidget(self._settings_save_hint, 1)
        close = QPushButton("关闭")
        close.setMinimumWidth(80)
        close.clicked.connect(self.close)
        btn_row.addWidget(close)
        right.addLayout(btn_row)
        root.addLayout(right, 1)

        # ---- 懒加载：只建当前页，其余等第一次切过去再建 ----
        # 12 个页面一次性建完是 1012 个控件 / 约 128 MB，
        # 打开设置要 0.69 秒。改成按需构建后只剩当前页的开销。
        self._page_builders = {
            "features": self._build_features_page,
            "pet": self._build_pet_page,
            "motion": self._build_motion_page,
            "reminder": self._build_reminder_page,
            "partner": self._build_partner_page,
            "chat": self._build_chat_page,
            "vision": self._build_vision_page,
            "proactive": self._build_proactive_page,
            "voice": self._build_voice_page,
            "general": self._build_general_page,
            "context": self._build_context_page,
            "local_ocr": self._build_local_ocr_page,
            "island": self._build_island_page,
            "data": self._build_data_page,
        }
        self._built_pages = set()
        # 先建默认页（列表第一项），其余懒加载
        first_key = self.PAGES[0][0] if self.PAGES else ""
        if first_key:
            self._ensure_page_built(first_key)
            self._nav_panel.set_active_key(first_key)
            self.list.blockSignals(True)
            self.list.setCurrentRow(0)
            self.list.blockSignals(False)

    @staticmethod
    def _make_page_container():
        return wh.make_page_container()


    def _ensure_page_built(self, key):
        """首次访问某页时才构建它的控件树。已建过直接返回。"""
        if not key or key in self._built_pages:
            return
        builder = getattr(self, "_page_builders", {}).get(key)
        lay = getattr(self, "_pages", {}).get(key)
        if builder is None or lay is None:
            return
        # 先标记再构建：构建过程中若再次触发（比如内部 setCurrentIndex），
        # 不会递归进来重复建一遍。
        self._built_pages.add(key)
        try:
            builder(lay)
        except Exception as ex:
            self._built_pages.discard(key)      # 失败允许下次重试
            try:
                log("[设置] 构建页面 %s 失败: %s: %s"
                    % (key, type(ex).__name__, ex), logging.WARNING)
            except Exception:
                pass

    def _select_page(self, key):
        for i, (k, _label) in enumerate(self.PAGES):
            if k == key:
                self.list.setCurrentRow(i)
                return

    def _on_page_changed(self, row):
        if 0 <= row < self.stack.count():
            # 懒加载：切到哪页才建哪页
            key = self.PAGES[row][0] if row < len(self.PAGES) else ""
            self._ensure_page_built(key)
            self.stack.setCurrentIndex(row)
            if hasattr(self, "_nav_panel"):
                self._nav_panel.set_active_key(key)
        # 切到宠物页时刷新一次（列表状态可能已变）
        try:
            if row >= 0 and self.PAGES[row][0] == "pet":
                self.refresh_pet_page()
        except Exception:
            pass

        if 0 <= row < len(self.PAGES) and self.PAGES[row][0] == "island":
            self._refresh_island_controls()
        if 0 <= row < len(self.PAGES) and self.PAGES[row][0] == "reminder" and hasattr(self, "_rem_tabs"):
            self._refresh_reminder_controls()
            self._refresh_remind_lists()

    # ---------- 通用小组件 ----------
    def _setting_feedback(self, saved, message=None):
        if hasattr(self, "_settings_save_hint"):
            lab = self._settings_save_hint
            text = message or ("已保存" if saved else
                "保存失败，原设置仍生效；输入未清空，可重试。")
            lab.setText(text)
            lab.setProperty("saveState", "ok" if saved else "error")
            st = lab.style()
            if st is not None:
                st.unpolish(lab)
                st.polish(lab)
        return saved

    def _save_settings(self, changes):
        return self._setting_feedback(self.app.save_settings_changes(changes))

    def _sync_setting_values(self):
        for sync in getattr(self, "_setting_sync", []):
            sync()

    def _run_setting(self, callback, value, restore, failure_message=None):
        """原生值控件失败回填；文本表单由保存函数保留原输入。"""
        try:
            saved = callback(value)
        except Exception as error:
            log("[设置] 修改失败: %s" % type(error).__name__, logging.WARNING)
            saved = False
        if saved is False:
            restore()
            self._setting_feedback(False, failure_message() if failure_message else None)
            return False
        if saved is True:
            self._setting_feedback(True)
        return True  # 尚未迁移的旧回调返回None，保留兼容，不猜已落盘。

    def _title(self, lay, text, desc=None): return wh.build_title(self, lay, text, desc)
    def _expand_cards_for_search(self, text): return wh.expand_cards_for_search(self, text)
    def _card(self, lay, title="", collapsible=True, expanded=True, state_key=None): return wh.build_card(self, lay, title, collapsible, expanded, state_key)
    def _add_setting_row(self, lay, row_w): return wh.add_setting_row(lay, row_w)
    def _check(self, lay, label, checked, on_toggle, desc=None, note=None, indent=0, failure_message=None): return wh.build_check(self, lay, label, checked, on_toggle, desc, note, indent, failure_message)
    def _slider_row(self, lay, label, value, lo, hi, step, fmt, on_change, suffix=""): return wh.build_slider_row(self, lay, label, value, lo, hi, step, fmt, on_change, suffix)
    def _sep_line(self): return wh.build_sep_line()
    def _hint_label(self, text): return wh.build_hint_label(self, text)
    def _sub_hint(self, text): return wh.build_sub_hint(self, text)
    def _add_hint(self, form, text): return wh.add_hint(self, form, text)
    def _tokens_field(self, value, lo, hi, step, on_change, suffix="tokens"): return wh.build_tokens_field(value, lo, hi, step, on_change, suffix)
    def _combo_row(self, lay, label, items, current, on_change, desc=None): return wh.build_combo_row(self, lay, label, items, current, on_change, desc)


    # ---------- 功能开关页 ----------

    # ---------- 提醒页 ----------


    # ---- 提醒页辅助 ----


    # ---------- 余额页 ----------


    # ---------- 聊天页 ----------

    # ---------- 看看屏幕：视觉配置 ----------


    # ---------- 识别规则（视觉 system） ----------


    def _save_section_state(self, name, expanded): return wh.save_section_state(self, name, expanded)




    # ---- 生日：页内内联编辑 ----


    def keyPressEvent(self, e):
        """快捷键：Ctrl+F 聚焦搜索；Esc 优先清空搜索或收起生日编辑区。"""
        try:
            if (e.key() == Qt.Key.Key_F
                    and e.modifiers() & Qt.KeyboardModifier.ControlModifier
                    and hasattr(self, "_nav_panel")):
                self._nav_panel.search_edit.setFocus()
                self._nav_panel.search_edit.selectAll()
                e.accept()
                return
            if (e.key() == Qt.Key.Key_Escape
                    and hasattr(self, "_nav_panel")
                    and self._nav_panel.clear_search()):
                e.accept()
                return
            if (e.key() == Qt.Key.Key_Escape
                    and getattr(self, "_birthday_editor", None) is not None
                    and self._birthday_editor.isVisible()):
                self._hide_birthday_editor()
                e.accept()
                return
        except Exception:
            pass
        super().keyPressEvent(e)

    # ---- 城市：子对话框（父窗口 = 设置窗口）----

    # ---- 检查更新（只在点击时联网，0 token）----


    @staticmethod
    def _version_tuple(v):
        return wh.version_tuple(v)


    # 生日解析：带年份 / 只有月日 两种格式分开匹配
    _BD_FULL_RE = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$")
    _BD_MD_RE = re.compile(r"^(\d{1,2})[-/.](\d{1,2})$")


    # ---------- 语音页 ----------


    def timerEvent(self, ev):
        return wh.poll_voice_timer(self, ev)


    # ---------- 主动搭话页 ----------

    # ---- 主动搭话页的小工具 ----


    # ---- 时间段渲染 ----

    @staticmethod
    def _pro_time_state(start, end):
        return wh.pro_time_state(start, end)


    # ---- 保存 ----


    # ---- 测试按钮 ----


    def _on_pro_test_done(self, seq, text, err, dt, preview, welcome, real):
        return wh.on_pro_test_done(self, seq, text, err, dt, preview, welcome, real)


    # ---------- 刷新 ----------
    def reload(self):
        """重新读取配置并刷新所有控件（外部改了配置后调用）。

        懒加载后：未构建的页面没有控件，刷新会 AttributeError。
        所以每段刷新都先确认对应页面已建；未建的等切过去时
        _on_page_changed 会先建页、再走这里的刷新逻辑。
        """
        def _built(key):
            return key in getattr(self, "_built_pages", set())

        self._refresh_island_controls()
        for key, cb in getattr(self, "_feature_boxes", {}).items():
            cb.blockSignals(True)
            cb.setChecked(self.app.is_enabled(key))
            cb.blockSignals(False)

        # 宠物页统一走 refresh_pet_page（列表与按钮共用同一套状态逻辑）
        if _built("pet"):
            self.refresh_pet_page()
            # 宠物页物理组联动（甩抛物理 / 互撞 置灰状态）
            self._refresh_pet_physics_state()
        # 通用页三个当前值
        try:
            if _built("general"):
                self._refresh_general_values()
        except Exception:
            pass

        # 提醒页：列表 / 标签条数 / 每行今日次数 / 间隔框
        try:
            if _built("reminder"):
                self._refresh_reminder_controls()
                self._refresh_remind_lists()
        except Exception as ex:
            log("[%s] %s 失败: %s: %s"
                % (__name__, "reload", type(ex).__name__, ex),
                logging.WARNING)

        # 台词池状态行（重新打开窗口时恢复上次结果）
        try:
            if _built("partner"):
                self._refresh_persona_lines_status()
        except Exception:
            pass

        # 视觉字段：复用窗口时重新填，避免输入框变空
        try:
            if _built("vision") and not getattr(self, "_vision_testing", False):
                self._vision_filling = True
                self._vision_fill_from_cfg()
                self._vision_filling = False
        except Exception as ex:
            log("[%s] %s 失败: %s: %s"
                % (__name__, "reload", type(ex).__name__, ex),
                logging.WARNING)
        # 单次输出上限跟着配置走（聊天页懒加载尚未构建时跳过）
        try:
            spin = getattr(self, "max_tokens_spin", None)
            if spin is not None:
                mt = int(self.app.cfg.get("max_tokens", MAX_TOKENS_DEFAULT))
                spin.blockSignals(True)
                spin.setValue(mt)
                spin.blockSignals(False)
                slider = getattr(self, "max_tokens_slider", None)
                if slider is not None:
                    slider.blockSignals(True)
                    slider.setValue(mt)
                    slider.blockSignals(False)
        except Exception as ex:
            log("[%s] %s 失败: %s: %s"
                % (__name__, "reload", type(ex).__name__, ex),
                logging.WARNING)
        self._refresh_chat_hint()

    def show_page(self, page=None):
        if page:
            self._select_page(page)
        self.reload()
        self._sync_setting_values()
        self.show()
        self.raise_()
        self.activateWindow()
        dbg_sec = getattr(self, "_debug_section", None)
        dbg_tm = getattr(self, "_debug_timer", None)
        if dbg_sec is not None and dbg_tm is not None and dbg_sec.is_expanded() and not dbg_tm.isActive():
            dbg_tm.start()

    # ---------- 生命周期：识别状态必须复位 ----------
    def hideEvent(self, e):
        """隐藏（含关闭）时取消识别 + 记住窗口位置。"""
        try:
            if getattr(self, "_vision_testing", False):
                self._reset_vision_test_ui()
                self._set_vision_status("已取消识别（窗口已关闭）", "info")
        except Exception as ex:
            log("[设置] hideEvent 复位视觉识别失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
        try:
            if getattr(self, "_chat_testing", False):
                self._reset_chat_test_ui()
                self._set_chat_status("已取消识别（窗口已关闭）", "info")
        except Exception as ex:
            log("[设置] hideEvent 复位聊天识别失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
        dbg_tm = getattr(self, "_debug_timer", None)
        if dbg_tm is not None and dbg_tm.isActive():
            dbg_tm.stop()
        self._remember_geometry()
        super().hideEvent(e)

    def closeEvent(self, e):
        """关闭时同样复位（视觉 + 聊天）+ 记住窗口位置。"""
        try:
            if getattr(self, "_vision_testing", False):
                self._reset_vision_test_ui()
        except Exception as ex:
            log("[设置] closeEvent 复位视觉识别失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
        try:
            if getattr(self, "_chat_testing", False):
                self._reset_chat_test_ui()
        except Exception as ex:
            log("[设置] closeEvent 复位聊天识别失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
        self._remember_geometry()
        super().closeEvent(e)
