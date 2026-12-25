# -*- coding: utf-8 -*-
"""大肥鱼桌宠 —— 聊天窗口、消息气泡、记忆存储与后台请求线程。

从 桌宠.py 拆分（第 23 批重构）。
"""
import base64
import datetime
import html
import json
import logging
import math
import os
import random
import re
import shutil
import sys
import threading
import time
import traceback

import requests

from PySide6.QtCore import (Qt, QTimer, QPoint, QRectF, QThread, Signal,
                            QEvent, QObject, QBuffer, QIODevice)
from PySide6.QtGui import (QPainter, QPixmap, QFont, QColor, QIcon, QFontMetrics,
                           QPolygonF, QPalette, QPainterPath, QImage,
                           QRadialGradient, QCursor, QLinearGradient, QBrush,
                           QTextDocument)
from PySide6.QtWidgets import (QApplication, QWidget, QMenu, QSystemTrayIcon,
                               QMessageBox, QInputDialog, QLineEdit, QVBoxLayout,
                               QHBoxLayout, QPushButton, QFrame, QDialog, QToolButton,
                               QLabel, QScrollArea, QTextEdit, QListWidget,
                               QListWidgetItem, QSizePolicy, QComboBox, QCheckBox,
                               QSlider, QSpinBox, QDoubleSpinBox, QStackedWidget,
                               QAbstractItemView)

from petcore.consts import *          # noqa: F401,F403
from petcore.wrapped_text import WrappedPlainLabel, WrappedListDelegate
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

# 兼容原导入入口；存储与后台请求不再依赖窗口。
from petcore.memory.store import MemoryStore  # noqa: F401
from petcore.chat.workers import ChatWorker, SummaryWorker  # noqa: F401
from petcore import ui_style
from petcore.chat.voice_card import VoiceCardMixin, WaveBar  # noqa: F401


# ===== 格式化工具（已拆分到 chat_format）=====
# 这些函数只做时间/大小/文案/HTML 转换，与窗口交互无关。
# chat_requests / chat_sessions 也引用其中 4 个，故保留同名 re-export。
from petcore.chat.format import (          # noqa: F401
    build_sing_hint,
    _wav_duration,
    _fmt_time,
    _fmt_time_with_day,
    _is_proactive_placeholder,
    _proactive_label_text,
    _fmt_size,
    _needs_time_divider,
    _md_escape_unsafe_tags,
    _md_split_segments,
    _md_doc_body,
    chat_render_markdown,
)

from petcore.chat.dialogs import (  # noqa: F401
    LinesDialog, DialogParamsDialog, MemoryDialog,
)
from petcore.chat.widgets import (  # noqa: F401
    SendButton, SidebarDragHandle, ChatBubble,
    ColorSwatchRow, ColorCard, TimeDivider,
)
from petcore.chat import layout_ui, message_view, model_picker, scroll_theme


from petcore.chat.memory import ChatMemoryDomain
from petcore.chat.sessions import ChatSessionDomain
from petcore.chat.requests import ChatRequestDomain
from petcore.chat.attachments import ChatAttachmentDomain
from petcore.chat.audio import ChatAudioDomain

class ChatWindow(ChatMemoryDomain, ChatSessionDomain, ChatRequestDomain, ChatAttachmentDomain, ChatAudioDomain, QWidget):
    _voice_ready = Signal(str, float, str, object)   # 语音文件就绪: path, 秒, 原文, 消息
    _cover_ready = Signal(str, str, str, str)        # 翻唱完成: 路径, 歌名, 歌手, 错误
    _vision_tool_done = Signal(bool, str, str)         # 视觉工具完成: 成功, 文字, 附图路径
    _cover_progress = Signal(str)                    # 翻唱进度文本
    _vision_attach_done = Signal()                   # 附件图片视觉描述完成
    _voice_srv_state = Signal(str)                   # 顶栏语音服务状态: ''/ready/loading/offline
    """聊天窗口：多会话（sessions）+ 气泡列表 + 流式回复；请求/摘要/缓存逻辑沿用原实现。

    self.pet 指向 PetApp（全局控制器），不是单只宠物。"""


    def __init__(self, app):
        self._chat_runtime = globals()
        super().__init__(None)
        global _CHAT_THEME
        self.pet = app
        self._bind_signals()
        self.setObjectName("ChatRoot")
        # 窗口标题跟随宠物显示名（顶栏双击改名后同步）
        self.setWindowTitle("%s · 聊天" % pet_name_from_cfg(app.cfg))
        self.setMinimumSize(CHAT_MIN_WIDTH, 460)
        self._init_state()
        t = apply_theme_mode(app.cfg.get("ui_theme", "auto"))
        self.setStyleSheet(chat_qss(t))
        self._avatar_pix = self._load_avatar()
        self._avatar_small = self._round_icon(self._avatar_pix, CHAT_AVATAR_SIZE)
        self._build_layout()
        self._init_timers()
        self._after_build()

    def _bind_signals(self):
        """把跨线程信号接到本窗口的处理函数。"""
        try:
            self._voice_ready.connect(self._on_voice_ready)
            self._cover_ready.connect(self._on_cover_ready)
            self._vision_tool_done.connect(self._on_vision_tool_done)
            self._vision_attach_done.connect(self._on_vision_attach_done)
            self._cover_progress.connect(self._on_cover_progress)
        except Exception:
            pass

    def _init_state(self):
        """运行期状态字段：工作线程 / 记忆 / 会话 / 打字节奏 / 滚动 / 多选。"""
        self.worker = None
        self.summary_worker = None

        # 自动记忆：已提取位置 / 待处理计数 / 提取线程
        self._mem_extracted_upto = 0
        self._mem_pending = 0
        self._mem_worker = None
        self._mem_worker_sid = None
        self._mem_worker_upto = 0
        self.busy = False
        self.sessions = []
        self.current_id = None
        self.messages = []
        self.summary = ""
        self.summarized_upto = 0
        self.current_bubble = None
        self.current_text = ""
        self._turn_user_bubble = None
        self._turn_user_text = ""
        self._typing_bubble = None
        self._typing_dots = 0
        # 打字节奏（见 requests.ChatRequestDomain._pace_*）
        self._pace_timer = None
        self._pace_t0 = None
        self._pace_open = True
        self._pace_deadline = 0.0
        self._pace_pending = ""
        self._pace_deferred = None
        self._stop_seen = False
        self._rebuilding = False
        self._render_limit = 50
        self._render_from = 0
        self._sidebar_collapsed = False
        # 流式渲染节流（60ms 批量刷）
        self._stream_buf = ""
        self._flush_timer = None
        # 滚动跟随
        self._follow_tail = True
        self._last_scroll_value = 0
        self._multi_select = False

    def _init_timers(self):
        """打字点动画定时器 + 语音服务健康状态定时刷新。"""
        self._typing_timer = QTimer(self)
        self._typing_timer.setInterval(420)
        self._typing_timer.timeout.connect(self._tick_typing)
        self._voice_health_timer = QTimer(self)
        self._voice_health_timer.setInterval(15000)
        self._voice_health_timer.timeout.connect(self._probe_voice_service_async)

    def _after_build(self):
        """构造收尾：恢复几何、加载历史、刷新各区块、订阅主题变化。"""
        self._restore_geometry()
        self.load_history()
        self._after_load_cleanup()
        self._refresh_combo()
        self._render_current_session()
        self._update_busy_ui()
        self._autosize_input()
        try:
            QApplication.instance().paletteChanged.connect(self._apply_theme)
        except Exception:
            pass

    # ---------- 会话数据 ----------
    def _new_id(self):
        base = time.strftime("%Y%m%d%H%M%S")
        existing = {s.get("id") for s in self.sessions}
        for i in range(1000):
            sid = "%s%03d" % (base, i)
            if sid not in existing:
                return sid
        return base + str(random.randint(0, 999999))


    def _next_default_title(self):
        used = set()
        for s in self.sessions:
            m = re.match(r"^新对话\s*(\d+)$", (s.get("title") or "").strip())
            if m:
                used.add(int(m.group(1)))
        n = 1
        while n in used:
            n += 1
        return "新对话 %d" % n


    # 消息里要保留的附加字段（voice/图片/原文/时间戳等）
    _MSG_KEEP_FIELDS = ("voice", "voice_sec", "voice_text", "image", "ts")


    def _backup_chats(self, reason=""):
        try:
            if os.path.exists(CHAT_PATH):
                shutil.copy2(CHAT_PATH, CHAT_PATH + ".bak")
                log("chats.json 已备份（%s）：%s.bak" % (reason, CHAT_PATH), logging.WARNING)
        except Exception as ex:
            log("备份 chats.json 失败: %s" % ex, logging.ERROR)


    def _after_load_cleanup(self):
        """启动加载完历史后清理多余空会话（只保留最近一个）。"""
        try:
            if self._trim_empty_sessions():
                self._write_sessions()
                self._refresh_combo()
        except Exception as ex:
            log("清理空会话失败: %s" % ex, logging.WARNING)

    # ---------- 历史持久化（新格式 + 旧格式迁移） ----------


    # ---------- 会话栏 ----------
    # ---------- 左栏：会话列表 ----------
    def _refresh_combo(self):
        """把会话按最近更新排序刷进左侧列表（保留方法名，内部已改为 QListWidget）。

        按时间分组（enterprise-ai 的做法）：今天 / 昨天 / 近 7 天 / 更早。
        分组标签是不可选中的标题行，视觉上把会话列表分段。
        """
        try:
            self._rebuilding = True
            self.session_list.blockSignals(True)
            self.session_list.clear()
            ordered = sorted(self.sessions, key=lambda s: s.get("updated") or "", reverse=True)
            _q = self.session_search.text().strip() if hasattr(self, "session_search") else ""
            from petcore.chat.search_export import search_sessions as _search_sessions
            matched = _search_sessions(ordered, _q)
            cur_row = -1
            # 侧栏可用宽度 → 单行省略号（保留完整标题在 tooltip）
            _avail = max(80, CHAT_LEFT_WIDTH - 34)
            _fm = self.session_list.fontMetrics()
            _last_group = None
            _row = 0
            for s, _hit in matched:
                # 分组标题
                _grp = self._session_group(s.get("updated") or "")
                if _grp != _last_group:
                    _last_group = _grp
                    _hdr = QListWidgetItem(_grp)
                    _hdr.setFlags(Qt.ItemFlag.NoItemFlags)      # 不可选、不可点
                    _hdr.setData(Qt.ItemDataRole.UserRole + 2, "header")
                    _f = _hdr.font()
                    _f.setPointSize(max(8, _f.pointSize() - 1))
                    _hdr.setFont(_f)
                    from PySide6.QtGui import QBrush as _QB, QColor as _QC
                    _hdr.setForeground(_QB(_QC("#9aa0ad")))
                    self.session_list.addItem(_hdr)
                    _row += 1
                _full = s.get("title") or "未命名"
                _shown = _fm.elidedText(_full, Qt.TextElideMode.ElideRight,
                                        _avail)
                item = QListWidgetItem("  " + _shown)
                item.setData(Qt.ItemDataRole.UserRole, s.get("id"))
                item.setData(Qt.ItemDataRole.UserRole + 1, _full)
                item.setToolTip(f"{_full}\n{_hit}" if _hit else _full)
                self.session_list.addItem(item)
                if s.get("id") == self.current_id:
                    cur_row = _row
                _row += 1
            if cur_row >= 0:
                self.session_list.setCurrentRow(cur_row)
            self.session_list.blockSignals(False)
        except Exception as ex:
            log("刷新会话列表失败: %s" % ex, logging.WARNING)
        finally:
            self._rebuilding = False

    @staticmethod
    def _session_group(updated):
        """按 updated 时间戳判断分组标签。无法解析时归「更早」。"""
        try:
            import datetime as _dt
            ts = str(updated or "").strip()
            if not ts:
                return "更早"
            # 支持 ISO 与 "YYYY-MM-DD HH:MM:SS"
            ts2 = ts.replace("T", " ").replace("Z", "")
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
                try:
                    d = _dt.datetime.strptime(ts2[:len(fmt) + 4].strip(), fmt)
                    break
                except Exception:
                    d = None
            if d is None:
                return "更早"
            today = _dt.date.today()
            delta = (today - d.date()).days
            if delta <= 0:
                return "今天"
            if delta == 1:
                return "昨天"
            if delta <= 7:
                return "近 7 天"
            return "更早"
        except Exception:
            return "更早"


    def _on_pet_name_changed(self, name):
        """顶栏双击改名：写配置 + 同步窗口标题。"""
        try:
            n = (name or "").strip()[:20]
            if not n:
                return
            self.pet.cfg["pet_name"] = n
            self.pet.save_cfg()
            self.setWindowTitle("%s · 聊天" % n)
            log("[聊天] 显示名改为：%s" % n)
        except Exception as ex:
            log("[聊天] 保存显示名失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _on_reply_mode_changed(self, voice: bool):
        """顶栏切换回复形式：写进 voice 配置并持久化。"""
        try:
            self.pet.save_voice_cfg({"chat_voice_reply": bool(voice)})
            log("[聊天] 回复形式切换为：%s" % ("语音" if voice else "文字"))
            self._probe_voice_service_async()
        except Exception as ex:
            log("[聊天] 保存回复形式失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _on_autoplay_changed(self, on: bool):
        """顶栏快捷切换语音自动播放，与设置页双向同步。"""
        try:
            self.pet.save_voice_cfg({"chat_voice_autoplay": bool(on)})
            log("[聊天] 语音自动播放切换为：%s" % ("开" if on else "关"))
        except Exception as ex:
            log("[聊天] 保存自动播放失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _on_voice_status_clicked(self):
        """点击顶栏「语音未启动（点此启动）」时后台拉起 9882 并切换为预热中。"""
        try:
            self.top_bar.set_voice_service_state("loading")
            vc = getattr(self.pet, "_voice_coordinator", None)
            if vc is not None and hasattr(vc, "ensure_voice_service_async"):
                vc.ensure_voice_service_async(
                    on_ready=lambda ok: self._voice_srv_state.emit("ready" if ok else "offline"))
        except Exception:
            pass

    def _probe_voice_service_async(self):
        """后台轻探 GPT-SoVITS(9882) /health，刷新顶栏语音就绪状态（不阻塞 UI）。"""
        try:
            vcfg = self.pet.voice_cfg() if hasattr(self.pet, "voice_cfg") else {}
            need = bool(
                vcfg.get("enabled")
                and vcfg.get("chat_voice_reply")
                and (vcfg.get("engine") or "yin1") == "yin1"
            )
            if not need:
                self.top_bar.set_voice_service_state("")
                return
            if TEST_MODE or not self.isVisible():
                return
            if getattr(self, "_voice_probing", False):
                return
            self._voice_probing = True
            url = (vcfg.get("gpt_url") or "http://127.0.0.1:9882").rstrip("/") + "/health"

            def _job():
                state = "offline"
                try:
                    import urllib.request
                    from petcore.timeouts import PROBE_HTTP_SHORT
                    with urllib.request.urlopen(url, timeout=PROBE_HTTP_SHORT) as r:
                        data = json.loads(r.read().decode("utf-8", errors="ignore") or "{}")
                    if data.get("ok"):
                        state = "ready" if data.get("loaded") else "loading"
                except Exception:
                    state = "offline"
                finally:
                    self._voice_probing = False
                try:
                    self._voice_srv_state.emit(state)
                except Exception:
                    pass

            threading.Thread(target=_job, daemon=True, name="voice-health-probe").start()
        except Exception:
            self._voice_probing = False

    def sync_voice_ui(self):
        """把设置页 voice 配置同步到聊天顶栏按钮状态。"""
        try:
            vcfg = self.pet.voice_cfg()
            self.top_bar.set_voice_enabled(bool(vcfg.get("enabled", False)))
            self.top_bar.set_reply_mode(bool(vcfg.get("chat_voice_reply", False)))
            self.top_bar.set_autoplay(bool(vcfg.get("chat_voice_autoplay", True)))
            if vcfg.get("enabled") and (vcfg.get("engine") or "") == "fish":
                self.top_bar.set_voice_service_state("fish_ready")
            else:
                self._probe_voice_service_async()
        except Exception:
            pass

    def _cfg_with_semantic(self):
        """返回用于记忆的 cfg 视图：语义开关关闭时抹掉 embedding 配置。

        这样 memory_vector.available() 返回 False，自动回落字符串匹配。
        """
        try:
            cfg = self.pet.cfg
            feats = cfg.get("features") or {}
            if feats.get("memory_semantic", True):
                return cfg
            v = dict(cfg)
            v["memory_embed_base"] = ""
            v["memory_embed_key"] = ""
            return v
        except Exception:
            return self.pet.cfg

    def _digest_text(self):
        """取层级摘要（长期印象）。失败返回空串，不影响对话。"""
        try:
            fn = getattr(self.pet, "digest_text", None)
            return fn() if callable(fn) else ""
        except Exception:
            return ""

    def _current_user_query(self):
        """本轮用于记忆相关性匹配的用户问题（最近一条 user 消息）。"""
        try:
            for m in reversed(self.messages or []):
                if m.get("role") == "user":
                    t = (m.get("content") or "").strip()
                    if t and not _is_proactive_placeholder(t):
                        return t[:500]
            return ""
        except Exception:
            return ""


    @staticmethod
    def _session_is_empty(sess):
        """该会话是否一条消息都没有。"""
        return not (sess and (sess.get("messages") or []))


    def _inject_greeting(self, sess):
        """新会话开头插入一条宠物开场白（来自导入的角色卡）。

        只在新会话为空时插入，避免重复或覆盖已有内容。
        """
        try:
            greet = (self.pet.cfg.get("persona_greeting") or "").strip()
            if not greet:
                return
            if not self._session_is_empty(sess):
                return
            msg = {
                "role": "assistant",
                "content": greet,
                "ts": time.time(),
            }
            msgs = sess.setdefault("messages", [])
            msgs.append(msg)
            self.messages = msgs
            log("[聊天] 已插入开场白（%d 字）" % len(greet))
        except Exception as ex:
            log("[聊天] 插入开场白失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)



    # ---------- 左栏收起/展开 ----------
    def _save_sidebar_width(self, w):
        return model_picker._save_sidebar_width(self, w)

    def _set_sidebar_collapsed(self, collapsed):
        return model_picker._set_sidebar_collapsed(self, collapsed)

    def _set_sidebar_collapsed_quiet(self, collapsed):
        return model_picker._set_sidebar_collapsed_quiet(self, collapsed)

    def _exec_menu_in_window(self, menu, anchor_widget):
        return model_picker._exec_menu_in_window(self, menu, anchor_widget)

    def _open_dialog_params(self):
        return model_picker._open_dialog_params(self)

    def _known_models(self):
        return model_picker._known_models(self)

    def _show_model_menu(self):
        return model_picker._show_model_menu(self)

    def _set_model(self, name):
        return model_picker._set_model(self, name)

    def _set_reasoning(self, key):
        return model_picker._set_reasoning(self, key)

    def _refresh_model_label(self):
        return model_picker._refresh_model_label(self)

    def _autosize_input(self):
        return model_picker._autosize_input(self)

    def _maybe_auto_title(self, text):
        return model_picker._maybe_auto_title(self, text)

    # ---------- 流式渲染节流 ----------
    # 每个 chunk 都 set_text 会反复重排长文本，长回复时肉眼可见地卡。
    # 这里把 chunk 先攒进 _stream_buf，60ms 批量刷一次；done/失败/停止
    # 立刻 flush，保证不丢字。
    #
    # 与 typing_pace 的关系：节流只作用在「已经通过节奏闸门、要落到屏幕」
    # 的那一段文本上。节奏闸门没开时 chat_requests._on_chunk 会直接 return，
    # 根本不会进到这里的缓冲区，所以节奏的等待时长/截止时刻完全不受影响；
    # 闸门打开后（_pace_open_gate）它自己也直接 set_text 渲染，同样绕过缓冲。
    _STREAM_FLUSH_MS = 60

    def _ensure_flush_timer(self):
        return message_view._ensure_flush_timer(self)

    def _on_chunk(self, text):
        return message_view._on_chunk(self, text)

    def _flush_stream(self):
        return message_view._flush_stream(self)

    def _stream_throttle_reset(self):
        return message_view._stream_throttle_reset(self)

    def _on_done(self, full, usage):
        return message_view._on_done(self, full, usage)

    def _on_failed(self, msg):
        return message_view._on_failed(self, msg)

    def _finalize_stop(self):
        return message_view._finalize_stop(self)

    def _add_bubble(self, role, text, image_path=None, voice_path=None, voice_sec=0.0, ts=None, voice_text='', attachments=None, **kwargs):
        return message_view._add_bubble(self, role, text, image_path, voice_path, voice_sec, ts, voice_text, attachments, **kwargs)

    def _is_grouped_with_prev(self, role, ts):
        return message_view._is_grouped_with_prev(self, role, ts)

    def _remove_bubble(self, b):
        return message_view._remove_bubble(self, b)

    def render_message(self, role, text, image_path=None, voice_path=None, voice_sec=0.0, ts=None, voice_text='', attachments=None, **kwargs):
        return message_view.render_message(self, role, text, image_path, voice_path, voice_sec, ts, voice_text, attachments, **kwargs)

    def append_external(self, role, text, notice=None, image_path=None, voice_path=None, voice_sec=0.0, ts=None, voice_text=''):
        return message_view.append_external(self, role, text, notice, image_path, voice_path, voice_sec, ts, voice_text)

    def _clear_bubbles(self):
        return message_view._clear_bubbles(self)

    def _empty_greetings(self):
        return message_view._empty_greetings(self)


    # ---------- 窗口 ----------
    def show_window(self):
        self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()
        if hasattr(self, "_voice_health_timer") and not self._voice_health_timer.isActive():
            self._voice_health_timer.start()
        self.input.setFocus()
        self._refresh_combo()
        self._update_empty_state()
        QTimer.singleShot(50, self._scroll_bottom)

    def hideEvent(self, e):
        if hasattr(self, "_voice_health_timer") and self._voice_health_timer.isActive():
            self._voice_health_timer.stop()
        super().hideEvent(e)

    def closeEvent(self, e):
        # 关闭只是隐藏，内容和历史都保留；隐藏期间暂停语音健康轮询避免后台空转
        if hasattr(self, "_voice_health_timer") and self._voice_health_timer.isActive():
            self._voice_health_timer.stop()
        for _a, _m in (("ptt_ctrl", "shutdown"), ("call_engine", "stop")):
            if getattr(self, _a, None) is not None:
                getattr(getattr(self, _a), _m)()
        self._save_geometry()
        self._sync_session(touch=False)
        self._write_sessions()
        e.ignore()
        self.hide()

    def shutdown(self):
        """退出前调用：保存会话与窗口位置、停掉后台请求线程"""
        for _a, _m in (("ptt_ctrl", "shutdown"), ("call_engine", "stop")):
            if getattr(self, _a, None) is not None:
                getattr(getattr(self, _a), _m)()
        try:
            self._sync_session(touch=False)
            self._write_sessions()
        except Exception as ex:
            log("[%s] %s 失败: %s: %s"
                % (__name__, "shutdown", type(ex).__name__, ex),
                logging.WARNING)
        self._save_geometry()
        for w in (self.worker, self.summary_worker):
            if w is None:
                continue
            try:
                if hasattr(w, "request_stop"):
                    w.request_stop()
                if w.isRunning():
                    w.wait(1500)
                if w.isRunning():
                    w.terminate()
                    w.wait(500)
            except Exception as ex:
                log("终止聊天线程失败: %s" % ex, logging.WARNING)
        self.worker = None
        self.summary_worker = None

    def eventFilter(self, obj, event):
        et = event.type()
        # 输入框聚焦/失焦 → 输入卡片边框高亮
        if obj is self.input and et in (QEvent.Type.FocusIn,
                                        QEvent.Type.FocusOut):
            try:
                focused = (et == QEvent.Type.FocusIn)
                self.input_card.setProperty("focused",
                                            "true" if focused else "false")
                self.input_card.style().unpolish(self.input_card)
                self.input_card.style().polish(self.input_card)
            except Exception:
                pass
        if obj is self.input and et == QEvent.Type.KeyPress:
            from petcore.chat.composer_tools import handle_slash_key
            if handle_slash_key(self, event):
                return True
            key = event.key()
            mods = event.modifiers()
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if mods & Qt.KeyboardModifier.ShiftModifier:
                    return False
                self._on_send_clicked()
                return True
            if key == Qt.Key.Key_V and (mods & Qt.KeyboardModifier.ControlModifier):
                if self._paste_image_from_clipboard():
                    return True
        return super().eventFilter(obj, event)

    # ---------- 发送 / 停止 ----------


    @staticmethod
    def _extract_memory(text):
        """识别「记住:xxx」「记住 xxx」这种指令，返回要记住的内容"""
        t = (text or "").strip()
        for prefix in ("记住：", "记住:", "记住 "):
            if t.startswith(prefix):
                return t[len(prefix):].strip()
        if t.startswith("记住") and len(t) > 2:
            return t[2:].strip(" :：,，。")
        return ""

    def _add_notice(self, text):
        return self._add_bubble("note", text)


    def _on_send_clicked(self):
        if getattr(self, "_voice_busy", None) and self._voice_busy():
            self.stop_stream()
        elif self.busy:
            self.stop_stream()
        else:
            self.send_message()

    def _update_send_button(self):
        """圆形按钮：空闲时上箭头，生成中（含语音生成/翻唱）变成停止方块。"""
        try:
            busy = bool(self.busy) or bool(
                getattr(self, "_voice_busy", None) and self._voice_busy())
            self.send_btn.set_busy(busy)
            self.send_btn.setToolTip("停止生成" if busy else "发送")
        except Exception as ex:
            log("[%s] %s 失败: %s: %s"
                % (__name__, "_update_send_button", type(ex).__name__, ex),
                logging.WARNING)

    # ---------- 附件：添加 / 移除 / 渲染缩略条 ----------


    def dragEnterEvent(self, e):
        try:
            if e.mimeData().hasUrls():
                e.acceptProposedAction()
                return
        except Exception:
            pass
        super().dragEnterEvent(e)

    def dropEvent(self, e):
        """拖拽文件到聊天窗口。"""
        try:
            urls = e.mimeData().urls()
            for u in (urls or []):
                p = u.toLocalFile()
                if p:
                    self._add_attachment_path(p)
            e.acceptProposedAction()
        except Exception as ex:
            log("[附件] 拖拽处理失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)


    def _set_usage_label(self, line):
        """用量行：没有数据时整行隐藏，有过带用量的回复后再显示。"""
        try:
            if not line:
                self.token_label.setText("")
                self.token_label.setVisible(False)
                return
            self.token_label.setText(line)
            self.token_label.setToolTip(self._usage_tooltip())
            self.token_label.setVisible(True)
        except Exception:
            pass


    # ---------- 生成中提示 ----------
    def _show_typing(self):
        self._hide_typing()
        self._typing_dots = 0
        self._typing_bubble = self._add_bubble("note", "正在想…")
        self._typing_timer.start()

    def _tick_typing(self):
        if self._typing_bubble is None:
            return
        self._typing_dots = (self._typing_dots % 5) + 1
        self._typing_bubble.set_text("正在想" + "…" * self._typing_dots)

    def _hide_typing(self):
        try:
            self._typing_timer.stop()
        except Exception as ex:
            log("[%s] %s 失败: %s: %s"
                % (__name__, "_hide_typing", type(ex).__name__, ex),
                logging.WARNING)
        if self._typing_bubble is not None:
            self._remove_bubble(self._typing_bubble)
            self._typing_bubble = None

    # ---------- 请求（保持原逻辑，只使用当前会话数据） ----------


    # ---------- 自动记忆（遗忘曲线 + 提取） ----------


    MEM_TRIGGER_COUNT = 8        # 累计多少条用户消息触发
    MEM_IDLE_MS = 10 * 60 * 1000  # 空闲多久触发（10 分钟）


    @staticmethod
    def _mem_is_sing_text(text):
        """点歌 / 翻唱类消息不计数、不送提取。"""
        try:
            from petcore.voice import tts as _V
            return bool(_V.is_sing_request(text or ""))
        except Exception:
            return False


    def _summarize_then_chat(self):
        key = (self.pet.cfg.get("ds_api_key") or "").strip()
        cut = max(0, len(self.messages) - KEEP_RECENT_MESSAGES)
        old = self.messages[self.summarized_upto:cut]
        if cut <= self.summarized_upto:
            self._start_chat_stream()
            return
        self._set_usage_label("正在整理前情摘要…")
        _b2, _k3, _m2 = self.pet._chat_cfg()
        # 摘要线程的 system 跟当前人设走（不再用 consts 里的静态默认人设）
        from petcore.consts import persona_from_cfg
        _persona = persona_from_cfg(self.pet.cfg)
        self.summary_worker = SummaryWorker(
            self.summary, old, key, base_url=_b2, model=_m2, persona=_persona)
        self.summary_worker.done.connect(lambda text, c=cut: self._on_summary_done(text, c))
        self.summary_worker.failed.connect(self._on_summary_failed)
        self.summary_worker.start()


    # ---------- 用量 ----------
    def _usage_tooltip(self):
        u = self.pet.cfg.get("usage") or {}
        try:
            hit = int(u.get("prompt_cache_hit_tokens", 0) or 0)
            miss = int(u.get("prompt_cache_miss_tokens", 0) or 0)
            comp = int(u.get("completion_tokens", 0) or 0)
            tot = int(u.get("total_tokens", 0) or 0)
            req = int(u.get("requests", 0) or 0)
        except Exception:
            hit = miss = comp = tot = req = 0
        denom = hit + miss
        rate = "%.0f%%" % (hit / denom * 100.0) if denom else "-"
        return ("累计：输入 %d · 输出 %d · 合计 %d tokens · 缓存命中率 %s · 共 %d 次"
                % (hit + miss, comp, tot, rate, req))

    @staticmethod
    def _fmt_tokens(n):
        """token 数 → 4.2K / 5.4M 这种缩写。"""
        try:
            n = int(n or 0)
        except Exception:
            return "0"
        if n >= 1_000_000:
            return "%.1fM" % (n / 1_000_000.0)
        if n >= 1_000:
            return "%.1fK" % (n / 1_000.0)
        return str(n)

    def _update_usage(self, usage, text=None):
        usage = usage or {}
        try:
            hit = int(usage.get("prompt_cache_hit_tokens") or 0)
            miss = int(usage.get("prompt_cache_miss_tokens") or 0)
            comp = int(usage.get("completion_tokens") or 0)
            prompt = int(usage.get("prompt_tokens") or (hit + miss))
        except Exception:
            hit = miss = comp = prompt = 0
        if usage:
            self.pet.add_usage(usage)
            denom = hit + miss
            # 命中率只在**真的有缓存命中**时才显示。
            # 0% 也是「没命中」，显示出来没意义（截图里那个「命中 -」就是这个坑）。
            rate = ("%.1f%%" % (hit / denom * 100.0)) if (denom and hit > 0) else ""
            if prompt or comp:
                # 底部状态行：只显示**有值的项**，空值不占位（截图里「命中 -」就是空占位）。
                # 余额单独一段，用不同视觉权重（它和 token 不是一回事）。
                _parts = ["本会话 ¥%.4f" % self._session_cost()]
                if rate:
                    _parts.append("命中 %s" % rate)
                if prompt:
                    _parts.append("输入 %s" % self._fmt_tokens(prompt))
                if hit:
                    _parts.append("缓存 %s" % self._fmt_tokens(hit))
                if comp:
                    _parts.append("输出 %s" % self._fmt_tokens(comp))
                line = " · ".join(_parts)
                _bal = self._balance_short()
                if _bal:
                    line += "　｜　余额 %s" % _bal
            else:
                line = ""
        else:
            line = ""
        self._set_usage_label(line)


    def _balance_short(self):
        """账户余额（上次查询结果），没有则返回空串。"""
        try:
            b = self.pet.cfg.get("balance") or {}
            v = b.get("last_value")
            if v is None:
                return ""
            return "≈¥%.2f" % float(v)
        except Exception:
            return ""

    @staticmethod
    def _first_sentence(text):
        for i, ch in enumerate(text):
            if ch in "。！？!?\n":
                s = text[:i + 1].strip()
                return s if s else ""
        return text.strip()[:60]

    # ---------- 清空（只清当前会话内容，标题保留） ----------
    def clear_chat(self):
        if self.busy:
            return
        ret = QMessageBox.question(self, "清空对话", "确定清空当前对话吗？（只清空这个会话的消息）",
                                   QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                   QMessageBox.StandardButton.No)
        if ret != QMessageBox.StandardButton.Yes:
            return
        s = self._current_session()
        if s is None:
            return
        self.messages = []
        self.summary = ""
        self.summarized_upto = 0
        # 清空后消息重新从 0 开始，自动记忆的已提取位置也要归零，
        # 否则索引会指向不存在的消息、或漏掉重新发的消息。
        self._mem_extracted_upto = 0
        s["mem_extracted_upto"] = 0
        self._mem_pending = 0
        self.current_bubble = None
        self._turn_user_bubble = None
        self._turn_user_text = ""
        self._hide_typing()
        self.save_history()
        self._render_current_session()
        self._set_usage_label("")
        self.input.clear()

    # ---- 原 ChatUiMixin 布局/主题/滚底委托 ----
    def _build_layout(self):
        return layout_ui._build_layout(self)

    def _build_sidebar(self, root):
        return layout_ui._build_sidebar(self, root)

    def _build_sidebar_head(self, side):
        return layout_ui._build_sidebar_head(self, side)

    def _build_session_list(self, side):
        return layout_ui._build_session_list(self, side)

    def _build_sidebar_foot(self, side):
        return layout_ui._build_sidebar_foot(self, side)

    def _apply_menu_shadow(self):
        return layout_ui._apply_menu_shadow(self)

    def _build_sidebar_mini(self, root):
        return layout_ui._build_sidebar_mini(self, root)

    def _build_right_pane(self):
        return layout_ui._build_right_pane(self)

    def _build_top_bar(self, right, rlay):
        return layout_ui._build_top_bar(self, right, rlay)

    def _build_message_area(self, right, rlay):
        return layout_ui._build_message_area(self, right, rlay)

    def _build_input_card(self, right, rlay):
        return layout_ui._build_input_card(self, right, rlay)

    def _build_input_tool_row(self):
        return layout_ui._build_input_tool_row(self)

    def _build_look_button(self):
        return layout_ui._build_look_button(self)

    def _build_usage_row(self, rlay):
        return layout_ui._build_usage_row(self, rlay)

    def _show_settings_menu(self):
        return layout_ui._show_settings_menu(self)

    def _restore_settings_btn_style(self):
        return layout_ui._restore_settings_btn_style(self)

    def _refresh_settings_menu(self):
        return layout_ui._refresh_settings_menu(self)

    def _apply_theme(self):
        return scroll_theme._apply_theme(self)

    def _load_avatar(self):
        return scroll_theme._load_avatar(self)

    def _round_icon(self, pix, size):
        return scroll_theme._round_icon(self, pix, size)

    def _build_empty_state(self):
        return scroll_theme._build_empty_state(self)

    def _show_full_image(self, path):
        return scroll_theme._show_full_image(self, path)

    def _update_empty_state(self):
        return scroll_theme._update_empty_state(self)

    def _fit_empty_state(self):
        return scroll_theme._fit_empty_state(self)

    def _restore_geometry(self):
        return scroll_theme._restore_geometry(self)

    def _save_geometry(self):
        return scroll_theme._save_geometry(self)

    def resizeEvent(self, e):
        return scroll_theme.resizeEvent(self, e)

    def showEvent(self, e):
        return scroll_theme.showEvent(self, e)

    def _is_at_bottom(self, threshold=40):
        return scroll_theme._is_at_bottom(self, threshold)
    def _scroll_bottom(self):
        return scroll_theme._scroll_bottom(self)
    def _on_scroll_range_changed(self, _min_v, max_v):
        return scroll_theme._on_scroll_range_changed(self, _min_v, max_v)
    def _on_scroll_changed(self, value):
        return scroll_theme._on_scroll_changed(self, value)
    def _scroll_bottom_if_follow(self):
        return scroll_theme._scroll_bottom_if_follow(self)
    def _scroll_bottom_force(self):
        return scroll_theme._scroll_bottom_force(self)

    def _update_scroll_btn(self):
        return scroll_theme._update_scroll_btn(self)

    def _build_scroll_bottom_btn(self, parent):
        return scroll_theme._build_scroll_bottom_btn(self, parent)

    def _on_scroll_bottom_clicked(self):
        return scroll_theme._on_scroll_bottom_clicked(self)

    def _place_scroll_bottom_btn(self):
        return scroll_theme._place_scroll_bottom_btn(self)

