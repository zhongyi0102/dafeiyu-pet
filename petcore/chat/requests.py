from petcore.chat import call_fast_tools, cover_cancel, growth_reply, prompt_builder, stream_handler
# -*- coding: utf-8 -*-
"""现有ChatWindow领域方法；配置/窗口/运行状态仍由宿主持有。

原模块全局通过宿主引用读取，保留主题更新与测试替换入口；不反向导入宿主。
"""

import time


class ChatRequestDomain:

    def _voice_busy(self):
        from petcore.chat.chat_ops import is_voice_busy
        return is_voice_busy(self)

    def _cancel_pending_voice(self):
        from petcore.chat.chat_ops import cancel_pending_voice
        cancel_pending_voice(self)

    def _update_busy_ui(self):
        """生成中禁用切换/新建/重命名/删除/清空，重新生成完再放开。"""
        busy = bool(self.busy or self._voice_busy())
        text_busy = bool(self.busy)
        try:
            self.session_list.setEnabled(not text_busy)
            self.new_btn.setEnabled(not text_busy)
            for _n in ("rename_action", "delete_action", "clear_action"):
                _a = getattr(self, _n, None)
                if _a is not None:
                    _a.setEnabled(not busy)
            self.memory_action.setEnabled(True)
            self._update_send_button()
        except Exception:
            pass

    def _start_plain_chat(self, send_text, display_text=None):
        """走普通聊天流程（内部复用原有流式逻辑）。"""
        self._mem_after_user_message(display_text or send_text)
        try:
            if getattr(self.pet, "_care", None) is not None:
                self.pet._care.note_interaction()
        except Exception:
            pass
        self.busy = True
        self._stop_seen = False
        self._update_busy_ui()
        self.pet.chat_paused = True
        self.current_text = ""
        self.current_bubble = None
        # 每轮重置唱/念与纯语音模式缓存，避免沿用上轮状态或中途切换开关错乱
        self._turn_is_sing = self._resolve_turn_is_sing(
            display_text or send_text)
        self._turn_voice_mode = self._resolve_turn_voice_mode(self._turn_is_sing)
        self._set_usage_label("本次　生成中…")
        self._show_typing()
        _b0, key, _m0 = self.pet._chat_cfg()
        if not key:
            self._on_failed(
                "还没配置聊天 Key。去 设置 →「聊天」→「聊天模型」填一下就能对话了。")
            return
        if self._need_summary():
            self._summarize_then_chat()
        else:
            self._start_chat_stream()

    def send_message(self):
        try:
            getattr(self.pet, "_voice_coordinator", None).barge_in_voice()
        except Exception:
            pass
        text = self.input.toPlainText().strip()
        atts = list(getattr(self, "_pending_atts", []) or [])
        # 有附件时允许只发附件、不写字
        if (not text and not atts) or self.busy or self._current_session() is None:
            return
        # 有图片：首次确认一次
        if any(a.get("kind") == "image" for a in atts):
            if not self._ensure_image_privacy_ok():
                return
        self.input.clear()
        self._pending_atts = []
        self._refresh_attach_bar()

        if atts:
            self._send_with_attachments(text, atts)
            return

        from petcore.chat import composer_tools as _ct
        if _ct.dispatch_slash_command(self, text):
            return

        from petcore.chat.quote_reply_bar import record_user_turn_with_quote
        record_user_turn_with_quote(self, text)
        self.save_history()
        if growth_reply.maybe_handle_local_reply(self, text):
            return
        # 自动记忆与好感度
        self._mem_after_user_message(text)
        try:
            if getattr(self.pet, "_care", None) is not None:
                self.pet._care.note_interaction()
        except Exception:
            pass

        if cover_cancel.maybe_cancel_cover_on_text(self, text):
            return
        # 「提醒我 X 分钟后 xxx」→ 本地解析成待办（不调用模型）
        try:
            if self.pet.handle_remind_chat(text):
                self._add_notice("⏰ 已设置提醒")
                call_fast_tools.handle_call_reminder_voice(
                    self, call_fast_tools.resolve_reminder_reply(self, text))
                self._finish_busy()
                return
        except Exception as _ex:
            self._chat_runtime['log']("解析提醒指令失败: %s" % _ex, self._chat_runtime['logging'].WARNING)

        # 「记住 xxx」→ 写入长期记忆（会拼进 system 消息固定位置）
        mem_text = self._extract_memory(text)
        if mem_text:
            self.pet.memory.add(mem_text, cfg=self.pet.cfg)
            self._add_notice("✅ 已记住：" + mem_text)

        # 视觉工具意图：通话或已挂看屏图时直通多模态，否则走本地拦截
        if not (getattr(getattr(self, "call_engine", None), "active", False)
                or getattr(self, "_pending_call_screen_images", None)):
            try:
                from petcore.vision import intent as _VI
                _vi, _vt = _VI.detect_intent(text)
            except Exception:
                _vi, _vt = "", ""
            if _vi:
                self._run_vision_tool_async(_vi, _vt)
                return

        if call_fast_tools.maybe_handle_voice_control(self, text):
            self._finish_busy()
            return

        if call_fast_tools.maybe_start_quick_sing(self, text):
            self._finish_busy()
            return

        self.busy = True
        self._stop_seen = False
        self._update_busy_ui()
        self.pet.chat_paused = True
        self.current_text = ""
        self.current_bubble = None
        self._turn_is_sing = self._resolve_turn_is_sing(text)
        # 同上：回复形式一轮内固定，中途切开关不影响本轮
        self._turn_voice_mode = self._resolve_turn_voice_mode(self._turn_is_sing)
        self._set_usage_label("本次　生成中…")
        self._show_typing()

        _b0, key, _m0 = self.pet._chat_cfg()
        if not key:
            self._on_failed(
                "还没配置聊天 Key。去 设置 →「聊天」→「聊天模型」填一下就能对话了。")
            return

        if self._need_summary():
            self._summarize_then_chat()
        else:
            self._start_chat_stream()

    def stop_stream(self):
        """中断当前流式请求，保留已经收到的内容"""
        if not self.busy and not self._voice_busy():
            return
        self._cancel_pending_voice()
        self._stop_seen = True
        self._prep_seq = getattr(self, "_prep_seq", 0) + 1
        try:
            if self.worker is not None and hasattr(self.worker, "request_stop"):
                self.worker.request_stop()
        except Exception as ex:
            self._chat_runtime['log']("停止请求失败: %s" % ex, self._chat_runtime['logging'].WARNING)
        self._finalize_stop()

    def _finalize_stop(self):
        if not self.busy:
            return
        self._hide_typing()
        # 打字节奏：等待窗口内被中断时，攒下的流式文本也要保留
        text = self.current_text or ""
        if not self._pace_open and self._pace_pending:
            text += self._pace_pending
        text = text.strip()
        self._pace_reset()
        if self.current_bubble is None and text:
            self.current_bubble = self._add_bubble("assistant", text)
        if text:
            self.messages.append({"role": "assistant", "content": text, "ts": self._chat_runtime['time'].time()})
            self._turn_user_bubble = None
            self._turn_user_text = ""
            self.save_history()
        else:
            self._remove_bubble(self.current_bubble)
            self.current_bubble = None
        self.current_text = ""
        self._set_usage_label("")
        self._finish_busy()

    def _partner_cfg(self):
        return prompt_builder._partner_cfg(self)

    def _estimate_tokens(self):
        return prompt_builder._estimate_tokens(self)

    def _need_summary(self):
        return prompt_builder._need_summary(self)

    def _prepare_system_and_weather(self, sys_text, timeout_sec=1.2):
        return prompt_builder._prepare_system_and_weather(self, sys_text, timeout_sec)

    def _try_match_cached_cover(self, user_text, sing_query=''):
        return prompt_builder._try_match_cached_cover(self, user_text, sing_query)

    def _deliver_cached_cover(self, track):
        return prompt_builder._deliver_cached_cover(self, track)

    def _build_request_messages(self):
        return prompt_builder._build_request_messages(self)

    def _on_summary_done(self, text, cut):
        if text:
            self.summary = text
            self.summarized_upto = cut
            self.save_history()
        self._start_chat_stream()

    def _on_summary_failed(self, msg):
        self._chat_runtime['log']("摘要失败: %s" % msg, self._chat_runtime['logging'].WARNING)
        # 摘要失败不阻塞聊天，直接发（可能超长，接口会报错）
        self._add_notice("⚠️ 摘要失败，将发送完整历史")
        self._start_chat_stream()

    # ---------- 打字节奏：按字数延迟首段展示，由 typing_pace.enabled 控制 ----------

    def _pace_enabled(self):
        """读 typing_pace.enabled；配置缺失或键不存在时默认开启。"""
        try:
            cfg = self.pet.cfg.get("typing_pace") or {}
            if not isinstance(cfg, dict):
                return True
            return cfg.get("enabled", True) is not False
        except Exception:
            return True

    def _pace_reset(self):
        """清掉本轮打字节奏状态，并放行渲染（下一轮由 _pace_begin 重新关闭）。"""
        try:
            if self._pace_timer is not None:
                self._pace_timer.stop()
        except Exception as ex:
            self._chat_runtime['log']("停止打字节奏计时器失败: %s" % ex,
                                      self._chat_runtime['logging'].WARNING)
        self._pace_t0 = None
        self._pace_open = True
        self._pace_deadline = 0.0
        self._pace_pending = ""
        self._pace_deferred = None

    def _pace_begin(self):
        """新一轮开始：关闭渲染闸门并记下请求发出时刻（生成耗时的基准）。"""
        self._pace_pending = ""
        self._pace_deferred = None
        self._pace_deadline = 0.0
        self._pace_t0 = self._chat_runtime['time'].monotonic() * 1000.0
        self._pace_open = not self._pace_enabled()

    def _pace_hold(self, text, replace=False):
        """攒住待显示文本，顺延展示截止时刻并（重）上计时器；闸门已开则不动。

        每次调用都重上计时器：截止时刻没变时用同样的剩余毫秒重起，成本可忽略，
        但能保证「首 chunk 之前就完成、一个 chunk 都没来」的收尾也一定有计时器。

        返回 None → 仍在等待，调用方直接 return。
        返回字符串 → 立即渲染这个字符串（可能为空串）：typing_pace 缺失时是
        攒下的文本（不丢字）；零等待就地放行时是空串（_pace_open_gate 已经渲染过）。
        """
        if self._pace_open:
            return None
        try:
            from petcore.proactive import typing_pace as _TP
        except Exception as ex:
            self._chat_runtime['log']("加载 typing_pace 失败，跳过等待: %s" % ex,
                                      self._chat_runtime['logging'].WARNING)
            self._pace_open = True
            out = (text or "") if replace else (self._pace_pending + (text or ""))
            self._pace_pending = ""
            return out
        text = text or ""
        self._pace_pending = text if replace else (self._pace_pending + text)
        now = self._chat_runtime['time'].monotonic() * 1000.0
        if self._pace_t0 is None:
            self._pace_t0 = now
        elapsed = max(0.0, now - self._pace_t0)
        deadline = now + float(_TP.extra_wait_ms(self._pace_pending, elapsed))
        if deadline < self._pace_deadline:
            deadline = self._pace_deadline      # 截止时刻只向前，不回退
        self._pace_deadline = deadline
        self._pace_arm(deadline - now)
        if self._pace_open:
            # 零等待时就地放行了：攒下的文本已由 _pace_open_gate 渲染
            return ""
        return None

    def _pace_arm(self, ms):
        """启动一次性打字节奏计时器；ms<=0 且无收尾挂号时就地放行，Qt 不可用则直接放行。"""
        ms = int(max(0, min(60000, ms)))
        if ms <= 0 and self._pace_deferred is None:
            self._pace_open_gate()
            return
        try:
            from PySide6.QtCore import QTimer
        except Exception:
            self._pace_open = True
            return
        try:
            t = self._pace_timer
            if t is None:
                t = QTimer(self)
                t.setSingleShot(True)
                t.timeout.connect(self._pace_open_gate)
                self._pace_timer = t
            t.stop()
            t.start(ms)
        except Exception as ex:
            self._chat_runtime['log']("启动打字节奏计时器失败，直接显示: %s" % ex,
                                      self._chat_runtime['logging'].WARNING)
            self._pace_open = True

    def _pace_open_gate(self):
        """等待到点：把攒下的文本一次性放进气泡，之后 chunk 正常追加。"""
        self._pace_open = True
        self._pace_deadline = 0.0
        pending, self._pace_pending = self._pace_pending, ""
        # 语音回复模式或唱歌/念台词（is_sing）：语音没就绪前不提前建文字气泡，
        # 否则会把整段歌词/回复直接当纯文字弹上屏且翻唱收尾不会删掉。
        if (pending and self.busy
                and not self._is_voice_reply_mode()
                and not getattr(self, "_turn_is_sing", False)):
            try:
                self._hide_typing()
                if self.current_bubble is None:
                    self.current_bubble = self._add_bubble("assistant", "")
                self.current_text += pending
                self.current_bubble.set_text(self.current_text)
                self._scroll_bottom_if_follow()
            except Exception as ex:
                self._chat_runtime['log']("打字节奏放行渲染失败: %s" % ex,
                                          self._chat_runtime['logging'].WARNING)
        # 流式已完成但被等待窗口挡住的收尾：现在补上（闸门已开，_on_done 走正常路径）
        d, self._pace_deferred = self._pace_deferred, None
        if d is not None:
            try:
                self._on_done(d[0], d[1])
            except Exception as ex:
                self._chat_runtime['log']("打字节奏补收尾失败: %s" % ex,
                                          self._chat_runtime['logging'].WARNING)

    def _start_chat_stream(self):
        """异步构造请求消息（避免歌词/语义检索/天气 HTTP 阻塞 Enter 键与 UI 渲染）。"""
        _b0, key, _m0 = self.pet._chat_cfg()
        self._prep_seq = getattr(self, "_prep_seq", 0) + 1
        seq = self._prep_seq
        self._set_usage_label("本次　生成中…")
        try:
            from PySide6.QtCore import QObject, QThread, Signal
            if not isinstance(self, QObject):
                raise TypeError("non-QObject host")
        except Exception:
            messages = self._build_request_messages()
            self._launch_chat_stream(messages, key)
            return

        class _ReqPrepWorker(QThread):
            ready = Signal(int, object, object)

            def __init__(self, build_fn, req_seq, parent=None):
                super().__init__(parent)
                self._build_fn = build_fn
                self._req_seq = req_seq

            def run(self):
                try:
                    msgs = self._build_fn()
                    self.ready.emit(self._req_seq, msgs, None)
                except Exception as ex:
                    self.ready.emit(self._req_seq, None, ex)

        workers = getattr(self, "_prep_workers", None)
        if workers is None:
            workers = []
            self._prep_workers = workers
        w = _ReqPrepWorker(self._build_request_messages, seq, parent=self)
        workers.append(w)

        def _cleanup(worker=w):
            try:
                if worker in workers:
                    workers.remove(worker)
                worker.deleteLater()
            except Exception:
                pass

        w.ready.connect(lambda r_seq, msgs, err, k=key: self._on_req_prepared(r_seq, msgs, err, k))
        w.finished.connect(_cleanup)
        w.start()

    def _on_req_prepared(self, seq, messages, err, key):
        """后台构造请求完成后回到 GUI 线程发起流式/翻唱。"""
        if (seq != getattr(self, "_prep_seq", 0)
                or not self.busy
                or getattr(self, "_stop_seen", False)):
            return
        if err is not None:
            self._chat_runtime['log'](
                "构造请求失败: %s" % err, self._chat_runtime['logging'].WARNING)
            self._on_failed("构造请求失败：%s" % err)
            return
        self._launch_chat_stream(messages, key)

    def _launch_chat_stream(self, messages, key):
        # 新一轮流式回复开始：重置句首舞台动作缓冲与已触发动作记录
        self._stage_buf = None
        self._stage_triggered = []
        if getattr(self, "_cached_cover_track", None):
            _tr = self._cached_cover_track
            self._cached_cover_track = None
            self._pace_open = True
            self._deliver_cached_cover(_tr)
            return
        if getattr(self, "_sing_lyrics", None):
            _lyr = self._sing_lyrics
            self._sing_lyrics = None
            self._pace_open = True
            self._chat_runtime['log']("[歌词] 用搜到的歌词直接回复（不调模型）")
            try:
                from PySide6.QtCore import QTimer
                QTimer.singleShot(0, lambda: self._on_done(_lyr, None))
            except Exception:
                self._on_done(_lyr, None)
            return
        self._pace_begin()
        self._set_usage_label("本次　生成中…")
        _call_fast = bool(getattr(getattr(self, "call_engine", None), "active", False)) and not getattr(self, "_turn_is_sing", False)
        _think_filler = _call_fast and bool(self.pet.cfg.get("voice_think_filler", False))
        try:
            _lb = getattr(getattr(self.pet, "_voice_coordinator", None), "live_bridge", None)
            self._live_turn_id = (
                _lb.begin_turn(self._is_voice_reply_mode(), enable_think_filler=_think_filler)
                if _lb else None
            )
        except Exception:
            self._live_turn_id = None
        _base, _key2, _model = self.pet._chat_cfg()
        _mode = "voice" if _call_fast else "text"
        _lb_mr = getattr(getattr(self.pet, "_voice_coordinator", None), "live_bridge", None)
        self.worker = self._chat_runtime['ChatWorker'](
            messages, key,
            max_tokens=self.pet.cfg.get("max_tokens", self._chat_runtime['MAX_TOKENS_DEFAULT']),
            base_url=_base, model=_model,
            temperature=self.pet.cfg.get("temperature"),
            top_p=self.pet.cfg.get("top_p"),
            stream=bool(self.pet.cfg.get("stream_output", True)),
            reasoning_effort=self.pet.cfg.get("reasoning_effort") or None,
            cfg=self.pet.cfg,
            enable_agent=bool(self.pet.cfg.get("agent_brain_enabled", True)),
            dialogue_mode=_mode,
            on_micro_reaction=(getattr(_lb_mr, "play_micro_reaction", None) if _think_filler else None))
        self.pet.set_work_state("thinking")
        self.worker.chunk.connect(self._on_chunk)
        self.worker.done.connect(self._on_done)
        if hasattr(self.worker, "action_ready"):
            self.worker.action_ready.connect(self._on_agent_action)
        self.worker.failed.connect(self._on_failed)
        self.worker.start()

    def _on_chunk(self, text):
        return stream_handler._on_chunk(self, text)

    def _live_synth_async(self, turn_id, sentences):
        return stream_handler._live_synth_async(self, turn_id, sentences)
    def _on_agent_action(self, reply_text, action, usage):
        return stream_handler._on_agent_action(self, reply_text, action, usage)

    def _is_voice_reply_mode(self):
        return stream_handler._is_voice_reply_mode(self)

    def _resolve_turn_voice_mode(self, is_sing):
        return stream_handler._resolve_turn_voice_mode(self, is_sing)

    def _resolve_turn_is_sing(self, user_text):
        return stream_handler._resolve_turn_is_sing(self, user_text)

    def _on_done(self, full, usage):
        return stream_handler._on_done(self, full, usage)

    def _done_prepare_text(self, full, turn_user):
        return stream_handler._done_prepare_text(self, full, turn_user)

    def _done_voice_branch(self, full, usage, turn_user, is_sing, voice_reply_mode, turn_emotion):
        return stream_handler._done_voice_branch(self, full, usage, turn_user, is_sing, voice_reply_mode, turn_emotion)

    def _done_humanize(self, full):
        return stream_handler._done_humanize(self, full)

    def _done_text_branch(self, full, usage, turn_user, parts):
        return stream_handler._done_text_branch(self, full, usage, turn_user, parts)

    def _done_tail(self, full, usage, turn_user):
        return stream_handler._done_tail(self, full, usage, turn_user)

    def _burst_next(self):
        return stream_handler._burst_next(self)

    def _burst_fire(self):
        return stream_handler._burst_fire(self)

    def _burst_flush(self):
        return stream_handler._burst_flush(self)

    def _say_cover_busy(self):
        return stream_handler._say_cover_busy(self)

    def _rollback_user_turn(self):
        """失败时把这一轮已写盘的 user 消息撤回，避免历史里出现连续两条 user"""
        text = self._turn_user_text
        bubble = self._turn_user_bubble
        self._turn_user_bubble = None
        self._turn_user_text = ""
        if not text:
            return
        for i in range(len(self.messages) - 1, -1, -1):
            m = self.messages[i]
            if m.get("role") == "user" and m.get("content") == text:
                del self.messages[i]
                self.save_history()
                break
        self._remove_bubble(bubble)

    def _attach_retry_btn(self, bubble, retry_text):
        """在失败气泡底部挂一个轻量的「↻ 重试」按钮。"""
        if not bubble or not retry_text:
            return
        try:
            from PySide6.QtCore import Qt
            from PySide6.QtWidgets import QHBoxLayout, QPushButton
            lay = bubble.layout()
            if lay is None:
                return
            row = QHBoxLayout()
            row.setContentsMargins(0, 4, 0, 0)
            btn = QPushButton("↻ 重试", bubble)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(
                "QPushButton{background:#ffffff;border:1px solid #e6b8b8;"
                "border-radius:10px;padding:3px 10px;color:#b42318;font-size:12px;}"
                "QPushButton:hover{background:#fff1f1;}")

            def _do_retry(_checked=False, b=bubble, txt=retry_text):
                if getattr(self, "busy", False):
                    return
                try:
                    self._remove_bubble(b)
                except Exception:
                    pass
                try:
                    self.input.setPlainText(txt)
                    self.send_message()
                except Exception:
                    pass

            btn.clicked.connect(_do_retry)
            row.addWidget(btn)
            row.addStretch(1)
            lay.addLayout(row)
        except Exception:
            pass

    def _on_failed(self, msg):
        self.pet.set_work_state("error")
        self._pace_reset()
        if not self.busy:
            return
        self._hide_typing()
        retry_text = getattr(self, "_turn_user_text", "") or ""
        if self.current_bubble is None:
            self.current_bubble = self._add_bubble("error", "⚠️ " + msg)
        else:
            self.current_bubble.mark_error()
            self.current_bubble.set_text("⚠️ " + msg)
        self._attach_retry_btn(self.current_bubble, retry_text)
        self._rollback_user_turn()
        self._scroll_bottom()
        self._set_usage_label("")
        self._finish_busy()

    def _finish_busy(self):
        self.busy = False
        self._stop_seen = False
        self._pace_reset()
        self._hide_typing()
        self._update_busy_ui()
        self.pet.chat_paused = False
        self._update_empty_state()
        self._scroll_bottom()
