# -*- coding: utf-8 -*-
"""大肥鱼桌宠 —— 聊天气泡里的语音播放卡片。

从 petcore/chat.py 的 ChatBubble 抽出（语音播放职责从气泡渲染职责剥离）：

  · WaveBar        —— 语音波形控件（播放进度高亮 + 点击/拖动定位）
  · VoiceCardMixin —— 给 ChatBubble 提供播放 / 暂停 / 倍速 / 转文字 /
                      进度同步 / 主题刷新 / 多卡片互斥复位等能力

VoiceCardMixin 不带 __init__：气泡里的控件（voice_ctrl / wave_bar /
voice_time / voice_* 状态）仍由 ChatBubble.__init__ 创建。方法签名与原
实现完全一致，靠 self 访问气泡自身的属性与其它方法。
"""
import logging
import os

from PySide6.QtCore import Qt, QRectF, Signal
from PySide6.QtWidgets import (QWidget, QLabel, QPushButton, QHBoxLayout,
                               QSizePolicy)

from petcore.consts import _CHAT_THEME, log


def _cur_theme():
    """实时取当前聊天主题。

    _CHAT_THEME 定义在 petcore.consts，chat.py 的 _apply_theme() 用
    global _CHAT_THEME 重新绑定；petcore.chat 运行期也会给同模块全局
    重新赋值。所以这里不改缓存，每次按运行期模块值取，避免主题切换后
    语音卡片/波形还停在旧配色。
    """
    try:
        import petcore.chat as _chat_mod
        t = getattr(_chat_mod, "_CHAT_THEME", None)
        if t:
            return t
    except Exception:
        pass
    return _CHAT_THEME


class VoiceCardMixin:
    """给 ChatBubble 提供语音播放能力。混入到 ChatBubble 上。

    依赖宿主（ChatBubble）在 __init__ 里已经创建好的属性：
    voice_ctrl / voice_pause_btn / voice_time / voice_rate_btn /
    voice_text_btn / wave_bar / voice_song_label / voice_text_area，
    以及 _voice_path / _voice_text / _voice_sec / _voice_error /
    _voice_rates / _voice_rate_i / _voice_card_max / _song_line_src /
    _voice_watch / _playing_now / _paused_now。
    """

    # ===== 从 ChatBubble 抽出的语音播放方法（原 chat.py:1218-1271 / 1417-1872）=====
    def _refresh_voice_theme(self, theme=None):
        """主题切换后刷新语音卡片的内联样式与波形配色。"""
        try:
            vc = getattr(self, "voice_ctrl", None)
            if vc is None:
                return
            # chat.py 的 _apply_theme() 会重绑模块级 _CHAT_THEME，
            # 从那里实时取，避免本模块缓存旧主题
            _CT = _cur_theme()
            _t = theme if theme is not None else _CT
            vc.setStyleSheet(
                "QWidget#VoiceCard{"
                "background:transparent;"
                "border:none;}"
                "QPushButton#VoicePlayBtn{"
                "background:%(vc_play_bg)s;color:%(vc_play_fg)s;"
                "border:none;border-radius:18px;font-size:13px;}"
                "QLabel#VoiceTime{color:%(vc_time_fg)s;font-size:12px;}"
                "QPushButton#VoiceRateBtn{"
                "background:%(vc_rate_bg)s;color:%(vc_rate_fg)s;"
                "border:1px solid %(vc_rate_border)s;"
                "border-radius:12px;padding:0 8px;font-size:12px;}"
                "QPushButton#VoiceTextBtn{"
                "background:%(vc_rate_bg)s;color:%(vc_rate_fg)s;"
                "border:1px solid %(vc_rate_border)s;"
                "border-radius:12px;font-size:10px;font-weight:bold;"
                "padding:0;}" % {
                    "vc_play_bg": _t["vc_play_bg"],
                    "vc_play_fg": _t["vc_play_fg"],
                    "vc_time_fg": _t["vc_time_fg"],
                    "vc_rate_bg": _t["vc_rate_bg"],
                    "vc_rate_fg": _t["vc_rate_fg"],
                    "vc_rate_border": _t["vc_rate_border"],
                })
            lab = getattr(self, "voice_song_label", None)
            if lab is not None:
                # 错误提示态保留红字，不覆盖成歌名色
                if getattr(self, "_voice_error", None):
                    lab.setStyleSheet(
                        "QLabel#VoiceSong{color:%s;font-size:12px;"
                        "background:transparent;padding:2px 0 0 2px;}"
                        % _t.get("vc_error_fg", "#c42b31"))
                else:
                    lab.setStyleSheet(
                        "QLabel#VoiceSong{color:%s;font-size:13px;"
                        "background:transparent;padding:0;}"
                        % _t["vc_song_fg"])
            wb = getattr(self, "wave_bar", None)
            if wb is not None:
                wb.update()
        except Exception as ex:
            log("[聊天] 语音卡片主题刷新失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _reset_other_voice_bubbles(self):
        """复位除自己外、处于播放中/暂停中的其他语音气泡。

        播放器是全局单例，同一时刻只有一条语音在播；
        新播放开始前必须让旧卡片停下并复位 UI，否则多张卡片
        同时显示暂停图标、共享同一进度，界面错乱。
        """
        try:
            owner = self
            while owner is not None and not hasattr(owner, "pet"):
                owner = owner.parent()
            if owner is None:
                return
            from petcore.chat import ChatBubble as _B
            reset = 0
            for b in owner.findChildren(_B):
                if b is self:
                    continue
                if not (getattr(b, "_playing_now", False)
                        or getattr(b, "_paused_now", False)):
                    continue
                b._playing_now = False
                b._paused_now = False
                try:
                    w = getattr(b, "_voice_watch", None)
                    if w is not None:
                        w.stop()
                except Exception:
                    pass
                try:
                    b.voice_time.setText(
                        b._fmt_pos(0, b._voice_sec))
                    if getattr(b, "wave_bar", None) is not None:
                        b.wave_bar.set_progress(0.0)
                    # 直接设 ▶：该卡片已停止播放。
                    # 不能调 _sync_pause_btn()——那看的是全局
                    # 播放器状态（此刻正在播新的音源），
                    # 会错误地把这张已停的卡片也显示成暂停图标。
                    b.voice_pause_btn.setText("▶")
                    b.voice_pause_btn.setToolTip("播放")
                except Exception:
                    pass
                reset += 1
            if reset:
                log("[语音] 已复位 %d 张其他卡片的播放状态" % reset)
        except Exception as ex:
            log("[语音] 复位其他卡片失败: %s: %s"
                % (type(ex).__name__, ex), logging.DEBUG)

    def _audio_arbiter(self):
        """查找宿主 ChatWindow 的 AudioArbiter（短语音播放时自动降音/仲裁翻唱音乐）。"""
        w = self.parentWidget()
        while w is not None:
            arb = getattr(w, "audio_arbiter", None)
            if arb is not None:
                return arb
            w = w.parentWidget()
        return None

    def _voice_player(self):
        """找到全局 VoicePlayer（气泡本身没有 pet，往上找 ChatWindow）。"""
        try:
            owner = self
            while owner is not None and not hasattr(owner, "pet"):
                owner = owner.parent()
            pet = getattr(owner, "pet", None) if owner is not None else None
            return getattr(pet, "_voice_player", None) if pet else None
        except Exception:
            return None

    def _apply_voice_card_width(self):
        """卡片宽度 = min(340, 可用宽度)，窗口变窄时只压缩波形。"""
        try:
            cap = getattr(self, "_voice_card_max", 340)
            avail = 16777215
            # 可用宽度：父滚动区视口宽 - 两侧留白
            p = self.parent()
            while p is not None:
                vp = getattr(p, "viewport", None)
                if callable(vp):
                    avail = max(180, vp().width() - 24)
                    break
                p = p.parent()
            target = min(cap, avail)
            if getattr(self, "voice_ctrl", None) is not None:
                vc = self.voice_ctrl
                vc.setSizePolicy(QSizePolicy.Policy.Fixed,
                                 QSizePolicy.Policy.Fixed)
                vc.setMinimumWidth(target)
                vc.setMaximumWidth(target)
                vc.resize(target, vc.height())
                # 让波形吃掉剩余宽度（按钮都是 Fixed，只有它 Expanding）
                try:
                    vc.layout().activate()
                    vc.updateGeometry()
                except Exception:
                    pass
            # 歌名行同步宽度（省略号按新宽度重算）
            if getattr(self, "voice_song_label", None) is not None:
                self.voice_song_label.setMaximumWidth(target)
                self._refresh_song_label()
        except Exception:
            pass

    def _show_voice_error(self, msg, disable_play=True):
        """在卡片歌名行位置显示一行红色提示；播放键置灰。

        纯文字，不用 emoji/符号。转文字按钮保持可点。
        """
        try:
            if disable_play and getattr(self, "voice_pause_btn", None):
                self.voice_pause_btn.setEnabled(False)
                self.voice_pause_btn.setToolTip(msg)
                self.voice_pause_btn.setStyleSheet(
                    "QPushButton#VoicePlayBtn{"
                    "background:#c9ccd6;color:#ffffff;border:none;"
                    "border-radius:16px;font-size:13px;}")
            lab = getattr(self, "voice_song_label", None)
            if lab is None:
                from PySide6.QtWidgets import QLabel as _QL
                self.voice_song_label = _QL()
                self.voice_song_label.setObjectName("VoiceSong")
                self.voice_song_label.setWordWrap(False)
                self.voice_song_label.setMinimumWidth(0)
                self.voice_song_label.setSizePolicy(
                    QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                try:
                    lay = self.layout()
                    lay.insertWidget(lay.indexOf(self.voice_ctrl) + 1,
                                     self.voice_song_label)
                    lay.setSpacing(0)
                except Exception:
                    self.layout().addWidget(self.voice_song_label)
                lab = self.voice_song_label
            _t = _cur_theme()
            lab.setText(msg)
            lab.setToolTip(msg)
            lab.setStyleSheet(
                "QLabel#VoiceSong{color:%s;font-size:12px;"
                "background:transparent;padding:2px 0 0 2px;}"
                % _t.get("vc_error_fg", "#c42b31"))
            lab.show()
            self._voice_error = msg
        except Exception as ex:
            log("[聊天] 语音错误提示失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)

    def _fmt_pos(self, pos_s, dur_s):
        """播放进度显示：00:12 / 03:58"""
        try:
            pos_s = max(0.0, float(pos_s or 0.0))
            dur_s = max(0.0, float(dur_s or 0.0))
            m1, s1 = divmod(int(pos_s), 60)
            m2, s2 = divmod(int(round(dur_s)), 60)
            return "%02d:%02d / %02d:%02d" % (m1, s1, m2, s2)
        except Exception:
            return "00:00 / 00:00"

    def _refresh_song_label(self):
        """用正文里的「🎵 歌名」更新歌名小字行；没有就隐藏。"""
        lab = getattr(self, "voice_song_label", None)
        if lab is None:
            # 首次：根据来源创建（正文优先，其次歌词首行）
            if not getattr(self, "_song_line_src", ""):
                return
            from PySide6.QtWidgets import QLabel as _QL
            _t = _cur_theme()
            self.voice_song_label = _QL()
            self.voice_song_label.setObjectName("VoiceSong")
            self.voice_song_label.setStyleSheet(
                "QLabel#VoiceSong{color:%(vc_song_fg)s;font-size:13px;"
                "background:transparent;padding:0;}"
                % {"vc_song_fg": _t["vc_song_fg"]})
            # 单行 + 超长省略号（任何长度都不换行、不裁切）
            self.voice_song_label.setWordWrap(False)
            self.voice_song_label.setMinimumWidth(0)
            self.voice_song_label.setSizePolicy(
                QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            self.voice_song_label.setCursor(
                Qt.CursorShape.PointingHandCursor)
            self.voice_song_label.mousePressEvent = (
                lambda e: self._toggle_voice_text())
            try:
                lay = self.layout()
                lay.insertWidget(lay.indexOf(self.voice_ctrl) + 1,
                                 self.voice_song_label)
                lay.setSpacing(0)
            except Exception:
                self.layout().addWidget(self.voice_song_label)
            lab = self.voice_song_label
        # 提取歌名：正文「🎵 XXX - YYY」优先
        import re as _re
        name = ""
        try:
            m = _re.search(r"🎵\s*([^\n]+?)\s*$",
                           (self._plain or "").strip(),
                           _re.MULTILINE)
            if m:
                name = m.group(1).strip()
        except Exception:
            pass
        if not name:
            # 退化：歌词首行（不是路径）
            src = (getattr(self, "_song_line_src", "") or "").strip()
            first = src.splitlines()[0].strip() if src else ""
            if first and ":" not in first and ":" not in first \
                    and "/" not in first and "\\" not in first:
                name = first
        if name:
            full = "🎵 %s" % name
            # 单行省略：按卡片宽度用 QFontMetrics 截断
            try:
                from PySide6.QtGui import QFontMetrics as _FM
                cap = max(80, getattr(self, "_voice_card_max", 340) - 32)
                fm = _FM(lab.font())
                shown = fm.elidedText(full, Qt.TextElideMode.ElideRight, cap)
            except Exception:
                shown = full
            lab.setText(shown)
            lab.setToolTip(full)          # 悬停显示完整歌名
            lab.show()
        else:
            lab.hide()

    def _play_voice(self):
        """播放这条语音。三态：未播 → 播放；播放中 → 暂停；暂停中 → 继续。"""
        try:
            # 诊断日志：确认点击真的进来了（排查「点了没反应」用）
            try:
                log("[语音] 点击播放: path=%r exists=%s player=%s"
                    % (getattr(self, "_voice_path", ""),
                       os.path.exists(getattr(self, "_voice_path", "") or ""),
                       type(self._voice_player()).__name__
                       if self._voice_player() is not None else None))
            except Exception:
                pass
            player = self._voice_player()
            if player is None:
                self._show_voice_error("播放组件缺失，暂时无法播放")
                return
            # 播放器是全局单例：同一时间只有一条语音真正在播。
            # 若别的气泡处于「播放中/暂停中」，先复位它们，
            # 否则两张卡片会同时显示暂停图标、抢同一个进度，
            # 出现「进度超过自身总时长」这类错乱。
            self._reset_other_voice_bubbles()
            # 播放器存在但后端不可用（_player 为 False）
            if getattr(player, "_player", None) is False:
                self._show_voice_error("播放组件缺失，暂时无法播放")
                return

            # 绑定了后台流式/自动播报：点 ⏸ 立即平滑暂停/停播
            if getattr(self, "_live_bound", False):
                from petcore.chat.voice_call_helpers import stop_live_bound_card
                stop_live_bound_card(self, player)
                return

            # 正在播这条 → 暂停
            if getattr(self, "_playing_now", False) and player.is_playing():
                if player.pause():
                    self._playing_now = False
                    self._paused_now = True
                    self._sync_pause_btn()
                return

            # 暂停中 → 继续
            if getattr(self, "_paused_now", False) and player.is_paused():
                if player.resume():
                    self._playing_now = True
                    self._paused_now = False
                    self._sync_pause_btn()
                    self._start_voice_watch()
                return

            # 全新播放
            p = getattr(self, "_voice_path", "")
            if not p or not os.path.exists(p):
                self._show_voice_error("音频文件已丢失")
                return
            with open(p, "rb") as f:
                data = f.read()
            # 临时置零冷却，允许连点重播
            old_cd = getattr(player, "_cooldown", 0.0)
            old_ts = getattr(player, "_last_ok_ts", 0.0)
            player._cooldown = 0.0
            player._last_ok_ts = 0.0
            try:
                arb = self._audio_arbiter()
                if arb is not None:
                    arb.on_tts_start()
                player._play_bytes(data, player._cfg_getter().get("volume", 80))
            finally:
                player._cooldown = old_cd
                player._last_ok_ts = old_ts
            self._playing_now = True
            self._paused_now = False
            if getattr(self, "wave_bar", None) is not None:
                self.wave_bar.set_progress(0.0)
            self._sync_pause_btn()
            self._start_voice_watch()
        except Exception as ex:
            log("[聊天] 语音播放失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)
            self._show_voice_error("播放失败")

    def _seek_voice(self, ms):
        """波形条拖动定位。"""
        log("[语音] 点击波形条 seek -> %d ms" % ms)
        player = self._voice_player()
        if player is None:
            return
        player.seek_ms(ms)

    def _cycle_voice_rate(self):
        """循环切换倍速。"""
        try:
            log("[语音] 点击倍速按钮（不是播放键）")
            self._voice_rate_i = (self._voice_rate_i + 1) % len(
                self._voice_rates)
            rate = self._voice_rates[self._voice_rate_i]
            # 0.75x / 1.25x 两位小数；1.0x / 1.5x / 2.0x 一位
            self.voice_rate_btn.setText(
                ("%.2fx" % rate) if abs(rate * 10 - int(rate * 10)) > 0.01
                else ("%.1fx" % rate))
            player = self._voice_player()
            if player is not None:
                try:
                    from PySide6.QtCore import QTimer as _QT
                    _QT.singleShot(0, lambda: self._apply_rate(rate))
                except Exception:
                    pass
        except Exception as ex:
            log("[聊天] 倍速切换失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)

    def _apply_rate(self, rate):
        """把倍速应用到播放器。"""
        player = self._voice_player()
        if player is None:
            return
        try:
            player.set_rate(rate)
        except Exception as ex:
            log("[聊天] 应用倍速失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)

    def _toggle_voice_text(self):
        """展开 / 收起文字内容。"""
        try:
            if getattr(self, "voice_text_area", None) is not None:
                vis = self.voice_text_area.isVisible()
                self.voice_text_area.setVisible(not vis)
                return
            # 首次展开：创建
            text = ""
            # 优先用气泡自带的原文（TTS 念的内容 / 歌词）
            text = getattr(self, "_voice_text", "") or ""
            if not text:
                # 兜底：从消息列表里找
                try:
                    owner = self
                    while owner is not None and not hasattr(owner, "pet"):
                        owner = owner.parent()
                    cw = owner
                except Exception:
                    cw = None
                if cw is not None and hasattr(cw, "messages"):
                    vp = getattr(self, "_voice_path", "")
                    msgs = cw.messages
                    for idx in range(len(msgs) - 1, -1, -1):
                        if msgs[idx].get("voice") == vp:
                            for j in range(idx + 1, min(idx + 3, len(msgs))):
                                if (msgs[j].get("role") == "assistant"
                                        and not msgs[j].get("voice")):
                                    text = msgs[j].get("content") or ""
                                    break
                            if text:
                                break
            if not text:
                text = "（这条语音没有保存文字内容）"
            from PySide6.QtWidgets import QPlainTextEdit
            area = QPlainTextEdit()
            area.setPlainText(text)
            area.setReadOnly(True)
            area.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
            area.setHorizontalScrollBarPolicy(
                Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            area.setVerticalScrollBarPolicy(
                Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            area.setStyleSheet(
                "QPlainTextEdit{background:#f7f8fb;border:1px solid #e3e7f0;"
                "border-radius:8px;padding:6px 8px;color:#2f3542;font-size:12px;}"
                "QPlainTextEdit QScrollBar:vertical{width:6px;background:transparent;margin:4px 1px;}"
                "QPlainTextEdit QScrollBar::handle:vertical{background:#c5cddb;border-radius:3px;min-height:24px;}"
                "QPlainTextEdit QScrollBar::handle:vertical:hover{background:#9aa6bc;}"
                "QPlainTextEdit QScrollBar::add-line:vertical,"
                "QPlainTextEdit QScrollBar::sub-line:vertical{height:0px;}")
            # 按内容行数自适应高度，长歌词封顶 220px 并允许滚轮滑动
            line_h = max(18, area.fontMetrics().lineSpacing())
            est_lines = sum(max(1, (len(ln) + 17) // 18) for ln in text.splitlines()) or 1
            h = max(44, min(220, est_lines * line_h + 20))
            area.setFixedHeight(h)
            self.voice_text_area = area
            # 插到控制条后面
            lay = self.layout()
            lay.insertWidget(lay.indexOf(self.voice_ctrl) + 1,
                             self.voice_text_area)
            self.voice_text_area.show()
        except Exception as ex:
            log("[聊天] 转文字失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)

    def attach_live_playback(self):
        """绑定正在自动播报的后台音频：按钮直接显示 ⏸（可点暂停）并同步进度。"""
        self._reset_other_voice_bubbles()
        self._live_bound = True
        self._playing_now = True
        self._paused_now = False
        b = getattr(self, "voice_pause_btn", None)
        if b is not None:
            b.setText("⏸")
            b.setToolTip("暂停")
        self._start_voice_watch()

    def _sync_pause_btn(self):
        """播放钮图标跟随状态：待播/播放中=⏸（可暂停），暂停中=▶。"""
        b = getattr(self, "voice_pause_btn", None)
        if b is None:
            return
        player = self._voice_player()
        playing = bool(player is not None and player.is_playing())
        b.setText("⏸" if playing else "▶")
        b.setToolTip("暂停" if playing else "播放")

    def _stop_voice(self):
        """停止播放并复位 UI。"""
        player = self._voice_player()
        if player is not None:
            player.stop()
        self._playing_now = False
        self._paused_now = False
        arb = self._audio_arbiter()
        if arb is not None:
            arb.on_tts_end()
        try:
            self.voice_time.setText(self._fmt_pos(0, self._voice_sec))
            if getattr(self, "wave_bar", None) is not None:
                self.wave_bar.set_progress(0.0)
            self._sync_pause_btn()
        except Exception:
            pass

    def _start_voice_watch(self):
        """播放期间每 500ms 同步一次 UI，播完自动复位。"""
        from PySide6.QtCore import QTimer as _QT
        t = getattr(self, "_voice_watch", None)
        if t is None:
            t = _QT(self)
            t.timeout.connect(self._on_voice_watch)
            self._voice_watch = t
        t.start(500)

    def _on_voice_watch(self):
        player = self._voice_player()
        if player is None:
            return
        if getattr(self, "_live_bound", False):
            from petcore.chat.voice_call_helpers import tick_live_bound_card
            tick_live_bound_card(self, player)
            return
        st = player.state()
        # 实时刷新进度和时间
        try:
            pos = max(0, player.position_ms())
            dur = max(0.2, float(getattr(self, "_voice_sec", 1.0)))
            if getattr(self, "wave_bar", None) is not None:
                self.wave_bar.set_progress(min(1.0, pos / (dur * 1000.0)))
            if getattr(self, "voice_time", None) is not None:
                self.voice_time.setText(
                    self._fmt_pos(pos / 1000.0, dur))
        except Exception:
            pass
        if st == "stopped":
            # 播完了：复位
            try:
                self._voice_watch.stop()
            except Exception:
                pass
            self._playing_now = False
            self._paused_now = False
            arb = self._audio_arbiter()
            if arb is not None:
                arb.on_tts_end()
            try:
                self.voice_time.setText(
                    self._fmt_pos(0, self._voice_sec))
                if getattr(self, "wave_bar", None) is not None:
                    self.wave_bar.set_progress(0.0)
                self._sync_pause_btn()
            except Exception:
                pass
        else:
            self._sync_pause_btn()


# ===== 原 chat.py:1875-1983：WaveBar =====

    # ---------- 气泡右键菜单（含语音文件复制） ----------

    def contextMenuEvent(self, e):
        """气泡任意位置的右键菜单。

        为什么放在气泡级而不是只放文字标签：
        语音条是一整块卡片（波形/时长/倍速/文字按钮），用户右键
        多半点在卡片上而不是那行小字上。放这里点哪儿都能出菜单。
        """
        try:
            menu = self._bubble_menu()
            if menu is not None and menu.actions():
                menu.exec(e.globalPos())
        except Exception as ex:
            log("[聊天] 气泡右键菜单失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _bubble_menu(self):
        """构造气泡右键菜单。没有可用项时返回 None。"""
        from PySide6.QtWidgets import QMenu
        from PySide6.QtGui import QGuiApplication
        menu = QMenu(self)
        clip = QGuiApplication.clipboard()

        # ① 文字相关
        sel = ""
        try:
            sel = self.label.selectedText() if hasattr(self, "label") else ""
        except Exception:
            pass
        if sel and sel != self._plain:
            menu.addAction("复制选中", lambda: clip.setText(sel))
        if self._plain:
            menu.addAction("复制这条消息", lambda: clip.setText(self._plain))

        # ② 语音文件：复制成「文件」而不是文字，粘贴到 QQ/微信可直接发
        vp = getattr(self, "_voice_path", None)
        if vp:
            import os as _os
            exists = _os.path.isfile(vp)
            if menu.actions():
                menu.addSeparator()
            if exists:
                menu.addAction("复制语音文件", lambda: self._copy_voice_file(vp))
                menu.addAction("另存语音为…", lambda: self._save_voice_as(vp))
            else:
                act = menu.addAction("复制语音文件（文件已丢失）")
                act.setEnabled(False)
            # 播放控制
            menu.addAction("播放 / 暂停", self._play_voice)
            menu.addAction("停止", self._stop_voice)
            if getattr(self, "_voice_text", ""):
                menu.addAction("显示文字内容", self._toggle_voice_text)
        return menu

    def _copy_voice_file(self, path):
        """把语音文件放到剪贴板（可粘贴到 QQ/微信/资源管理器）。"""
        import os as _os
        from PySide6.QtCore import QMimeData, QUrl
        from PySide6.QtGui import QGuiApplication
        try:
            if not path or not _os.path.isfile(path):
                self._toast("语音文件不在了，无法复制")
                return False
            # 用绝对路径 + 正斜杠：Qt 在 Windows 上认这个格式
            url = QUrl.fromLocalFile(_os.path.abspath(path))
            mime = QMimeData()
            mime.setUrls([url])
            # 同时带上文本形式，某些程序只认 text/uri-list
            mime.setText(url.toString())
            QGuiApplication.clipboard().setMimeData(mime)
            self._toast("已复制语音文件，可直接粘贴发送")
            try:
                log("[聊天] 已复制语音文件到剪贴板: %s" % _os.path.basename(path))
            except Exception:
                pass
            return True
        except Exception as ex:
            self._toast("复制失败：%s" % type(ex).__name__)
            log("[聊天] 复制语音文件失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
            return False

    def _save_voice_as(self, path):
        """把语音另存到用户选的位置（复制文件到剪贴板失败时的备选）。"""
        import os as _os
        import shutil
        from PySide6.QtWidgets import QFileDialog
        try:
            src = _os.path.abspath(path)
            ext = _os.path.splitext(src)[1] or ".wav"
            default = _os.path.basename(src)
            out, _f = QFileDialog.getSaveFileName(
                self, "另存语音", default, "音频 (*%s);;所有文件 (*)" % ext)
            if not out:
                return False
            if not _os.path.splitext(out)[1]:
                out += ext
            shutil.copy2(src, out)
            self._toast("已保存到 %s" % _os.path.basename(out))
            return True
        except Exception as ex:
            self._toast("保存失败：%s" % type(ex).__name__)
            return False

    def _toast(self, text):
        """气泡内的轻提示：优先用窗口的状态行，没有就写日志。"""
        try:
            win = self.window()
            fn = getattr(win, "_set_usage_label", None)
            if callable(fn):
                fn(text)
                return
        except Exception:
            pass
        try:
            log("[聊天] %s" % text)
        except Exception:
            pass
class WaveBar(QWidget):
    """QQ 风格波形图：播放进度用亮色竖条表示，可点击/拖动定位。"""

    seekRequested = Signal(int)   # 请求跳到毫秒

    def __init__(self, wav_path=None, duration=1.0, parent=None):
        super().__init__(parent)
        self._peaks = self._sample_peaks(wav_path)
        self._duration = max(0.2, float(duration or 1.0))
        self._progress = 0.0          # 0~1
        self._dragging = False
        self.setMinimumHeight(24)
        self.setMaximumHeight(24)
        # 最小宽度 0：窗口变窄时只让波形收缩，不挤掉两侧按钮
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    # ---- 采样：读 WAV 转 N 个峰值 ----
    def _sample_peaks(self, path, bars=36):
        try:
            import wave as _w
            import struct as _s
            with _w.open(path, "rb") as w:
                sr = w.getframerate() or 22050
                n = w.getnframes()
                raw = w.readframes(n)
            width = w.getsampwidth()
            ch = w.getnchannels() or 1
            if width != 2 or n <= 0:
                return [0.2] * bars
            step = max(1, n // (bars * 8))
            samples = _s.unpack("<%dh" % (len(raw) // 2),
                                raw[:len(raw) // 2 * 2])
            if ch > 1:
                samples = samples[::ch]
            peaks = []
            per = max(1, len(samples) // bars)
            for i in range(bars):
                seg = samples[i * per:(i + 1) * per:step]
                if not seg:
                    peaks.append(0.1)
                    continue
                peak = max(abs(x) for x in seg) / 32768.0
                peaks.append(max(0.08, min(1.0, peak)))
            mx = max(peaks) or 1.0
            return [p / mx for p in peaks]
        except Exception:
            return [0.3] * bars

    def set_progress(self, ratio):
        self._progress = max(0.0, min(1.0, ratio))
        self.update()

    # ---- 交互 ----
    def mousePressEvent(self, e):
        self._dragging = True
        self._seek_to(e.position().x())

    def mouseMoveEvent(self, e):
        if self._dragging:
            self._seek_to(e.position().x())

    def mouseReleaseEvent(self, e):
        self._dragging = False

    def _seek_to(self, x):
        w = max(1, self.width())
        ratio = max(0.0, min(1.0, x / w))
        self._progress = ratio
        self.update()
        self.seekRequested.emit(int(ratio * self._duration * 1000))

    # ---- 绘制 ----
    def paintEvent(self, _):
        from PySide6.QtGui import QPainter, QColor
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        if w <= 2:
            p.end()
            return
        mid = h / 2
        n = len(self._peaks)
        # 条宽 + 固定 2px 间距；宽度不足时自动减少条数（绝不溢出裁切）
        gap = 2
        bw = max(1, (w - 2 - gap * (n - 1)) // max(1, n))
        if bw < 2:
            n = max(1, (w - 2 + gap) // (2 + gap))
            bw = 2
            peaks = self._peaks[:n]
        else:
            peaks = self._peaks
        total = bw * len(peaks) + gap * max(0, len(peaks) - 1)
        x = max(0, (w - total) // 2)
        played = self._progress
        _CT = _cur_theme()
        on = QColor(_CT["vc_wave_on"])
        off = QColor(_CT["vc_wave_off"])
        p.setPen(Qt.PenStyle.NoPen)
        for i, pk in enumerate(peaks):
            bh = max(3, int(pk * (h - 4)))
            p.setBrush(on if (i + 1) / len(peaks) <= played + 1e-9 else off)
            p.drawRoundedRect(QRectF(x, mid - bh / 2, bw, bh), 1.0, 1.0)
            x += bw + gap
        p.end()
