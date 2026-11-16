# -*- coding: utf-8 -*-
"""现有ChatWindow领域方法；配置/窗口/运行状态仍由宿主持有。

原模块全局通过宿主引用读取，保留主题更新与测试替换入口；不反向导入宿主。
"""


class ChatRequestDomain:

    def _update_busy_ui(self):
        """生成中禁用切换/新建/重命名/删除/清空，重新生成完再放开。"""
        busy = bool(self.busy)
        try:
            self.session_list.setEnabled(not busy)
            self.new_btn.setEnabled(not busy)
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
        self._set_usage_label("本次　生成中…")
        self._show_typing()
        key = (self.pet.cfg.get("ds_api_key") or "").strip()
        if not key:
            self._on_failed(
                "还没配置聊天 Key。去 设置 →「聊天」→「聊天模型」填一下就能对话了。")
            return
        if self._need_summary():
            self._summarize_then_chat()
        else:
            self._start_chat_stream()

    def send_message(self):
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

        self.messages.append({"role": "user", "content": text, "ts": self._chat_runtime['time'].time()})
        self._maybe_auto_title(text)
        self._turn_user_bubble = self.render_message("user", text)
        self._turn_user_text = text
        self.save_history()
        # 自动记忆：重置空闲计时 + 累计条数检查（点歌类内部会跳过）
        self._mem_after_user_message(text)
        # 好感度：记一次互动（+1，每天最多 +10）
        try:
            if getattr(self.pet, "_care", None) is not None:
                self.pet._care.note_interaction()
        except Exception:
            pass

        # 「提醒我 X 分钟后 xxx」→ 本地解析成待办（不调用模型）
        try:
            if self.pet.handle_remind_chat(text):
                self._add_notice("⏰ 已设置提醒")
                self._finish_busy()
                return
        except Exception as _ex:
            self._chat_runtime['log']("解析提醒指令失败: %s" % _ex, self._chat_runtime['logging'].WARNING)

        # 「记住 xxx」→ 写入长期记忆（会拼进 system 消息固定位置）
        mem_text = self._extract_memory(text)
        if mem_text:
            self.pet.memory.add(mem_text)
            self._add_notice("✅ 已记住：" + mem_text)

        # 视觉工具意图（找元素/列元素/主色/对比/长图OCR/抠图）
        # 本地关键词识别，命中才触发，不命中继续走普通聊天
        try:
            from petcore import vision_intent as _VI
            _vi, _vt = _VI.detect_intent(text)
        except Exception:
            _vi, _vt = "", ""
        if _vi:
            self._run_vision_tool_async(_vi, _vt)
            return

        self.busy = True
        self._stop_seen = False
        self._update_busy_ui()
        self.pet.chat_paused = True
        self.current_text = ""
        self.current_bubble = None
        self._set_usage_label("本次　生成中…")
        self._show_typing()

        key = (self.pet.cfg.get("ds_api_key") or "").strip()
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
        if not self.busy:
            return
        self._stop_seen = True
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
        text = (self.current_text or "").strip()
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

    def _estimate_tokens(self):
        _persona = self._chat_runtime['persona_from_cfg'](self.pet.cfg)
        total = len(self._chat_runtime['build_system_prompt'](_persona)) + len(self.summary)
        for m in self.messages[self.summarized_upto:]:
            total += len(m.get("content") or "")
        return int(total / 1.6)

    def _need_summary(self):
        return (self._estimate_tokens() > self._chat_runtime['SUMMARIZE_AT_TOKENS'] or
                self._estimate_tokens() > self._chat_runtime['CONTEXT_LIMIT_TOKENS'] * 0.7)

    def _build_request_messages(self):
        # 开头永远是同一段 system（人设 + 功能规则 + 长期记忆）。
        # 回复长短由人设决定：人设不变则 system 恒定 → 前缀缓存稳定。
        persona = self._chat_runtime['persona_from_cfg'](self.pet.cfg)
        sys_text = self._chat_runtime['build_system_prompt'](persona)
        # 唱歌场景：**联网搜真实歌词**，搜到就直接用（跳过模型）
        # 搜不到才回退到"让模型写歌词"
        self._sing_lyrics = None
        self._sing_title = ""
        self._sing_query = ""
        try:
            _last_user = ""
            for m in reversed(self.messages):
                if m.get("role") == "user":
                    _last_user = m.get("content") or ""
                    break
            import pet_voice as _V
            # 只有「唱歌」意图才搜歌词走翻唱；
            # 「用语言说X」「念一下X」是说话，走普通 TTS（模型正常回复）
            if _V.is_sing_request(_last_user) and _V.is_cover_request(_last_user):
                import lyrics as _LY
                # 从用户话里提取歌名（去掉"唱""给我听"等）
                _q = _V.strip_actions(_last_user)
                # 先剥长词组，再剥单字动词，避免「唱指纹」把"唱"留在 query 里
                for w in ("唱一首", "唱个", "唱一段", "唱首", "唱一曲",
                          "来一首", "来首", "来一曲",
                          "哼一首", "哼一段", "哼个", "哼一句", "哼一下",
                          "唱唱歌", "唱歌", "唱唱", "清唱", "翻唱",
                          "给我听", "给我", "放一首", "放首",
                          "念一下", "念一段", "放一下", "看一下", "一下",
                          "吧", "好吗", "好不好", "可以吗", "行吗",
                          "一首", "一曲", "一句",
                          "唱", "哼", "听", "来"):
                    _q = _q.replace(w, " ")
                _q = " ".join(_q.split()).strip()
                if _q:
                    self._sing_query = _q
                    _text, _name, _artist = _LY.build_sing_text(_q)
                    if _text:
                        self._sing_lyrics = _text
                        self._sing_title = ("%s - %s" % (_name, _artist)
                                            if _artist else _name)
                        self._chat_runtime['log']("[歌词] 搜到《%s》%d 行，跳过模型"
                            % (self._sing_title, len(_text.splitlines())))
                    else:
                        self._chat_runtime['log']("[歌词] 没搜到 %r 的歌词，回退让模型写" % _q)
                        sys_text = sys_text + self._chat_runtime['build_sing_hint']("")
                else:
                    sys_text = sys_text + self._chat_runtime['build_sing_hint']("")
        except Exception as ex:
            self._sing_lyrics = None
            self._chat_runtime['log']("[歌词] 搜索异常: %s" % ex, self._chat_runtime['logging'].WARNING)
        msgs = [{"role": "system",
                 "content": self.pet.memory.system_content(
                     sys_text, query=self._current_user_query())}]
        if self.summary:
            msgs.append({"role": "system",
                         "content": "以下是你和用户更早的聊天摘要（原始记录保留在本地，不再重复发送）：\n" + self.summary})
        # 当前会话的历史按原顺序追加，但受「上下文消息条数上限」约束
        try:
            limit = int(self.pet.cfg.get("history_msg_limit",
                                         self._chat_runtime['HISTORY_MSG_LIMIT']) or self._chat_runtime['HISTORY_MSG_LIMIT'])
        except Exception:
            limit = self._chat_runtime['HISTORY_MSG_LIMIT']
        limit = max(self._chat_runtime['HISTORY_MSG_MIN'], min(self._chat_runtime['HISTORY_MSG_MAX'], limit))
        hist = self.messages[self.summarized_upto:]
        if len(hist) > limit:
            # 只保留最近 limit 条；条数对齐到偶数，避免把一问一答拆开
            keep = limit if limit % 2 == 0 else limit - 1
            keep = max(self._chat_runtime['HISTORY_MSG_MIN'], keep)
            hist = hist[-keep:]
        for m in hist:
            msgs.append({"role": m["role"], "content": m["content"]})
        return msgs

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

    def _start_chat_stream(self):
        key = (self.pet.cfg.get("ds_api_key") or "").strip()
        messages = self._build_request_messages()
        # 搜到真实歌词：跳过模型，直接用歌词当回复
        if getattr(self, "_sing_lyrics", None):
            _lyr = self._sing_lyrics
            self._sing_lyrics = None
            self._chat_runtime['log']("[歌词] 用搜到的歌词直接回复（不调模型）")
            try:
                from PySide6.QtCore import QTimer
                QTimer.singleShot(0, lambda: self._on_done(_lyr, None))
            except Exception:
                self._on_done(_lyr, None)
            return
        self._set_usage_label("本次　生成中…")
        _base, _key2, _model = self.pet._chat_cfg()
        self.worker = self._chat_runtime['ChatWorker'](
            messages, key,
            max_tokens=self.pet.cfg.get("max_tokens", self._chat_runtime['MAX_TOKENS_DEFAULT']),
            base_url=_base, model=_model,
            temperature=self.pet.cfg.get("temperature"),
            top_p=self.pet.cfg.get("top_p"),
            stream=bool(self.pet.cfg.get("stream_output", True)),
            reasoning_effort=self.pet.cfg.get("reasoning_effort") or None)
        self.pet.set_work_state("thinking")
        self.worker.chunk.connect(self._on_chunk)
        self.worker.done.connect(self._on_done)
        self.worker.failed.connect(self._on_failed)
        self.worker.start()

    def _on_chunk(self, text):
        if self.pet._work_state == "thinking":
            self.pet.set_work_state("working")
        if not self.busy:
            return
        if self.current_bubble is None:
            self._hide_typing()
            self.current_bubble = self._add_bubble("assistant", "")
        self.current_text += text
        self.current_bubble.set_text(self.current_text)
        self._scroll_bottom_if_follow()

    def _on_done(self, full, usage):
        _turn_user = self._turn_user_text or ""
        self.pet.set_work_state("success")
        if not self.busy:
            return
        self._hide_typing()
        full = (full or "").strip()
        if not full:
            full = "（这轮没有返回内容）"

        # 唱歌/念台词：语音没就绪前**不显示文字回复**，等语音条好了
        # 再一起显示（"先用语音回复，然后才是文字"）
        _is_sing = False
        try:
            import pet_voice as _V
            _is_sing = _V.is_sing_request(_turn_user)
        except Exception:
            pass
        if _is_sing:
            # 暂存文字，等语音条就绪后再补上
            self._pending_voice_text = full
            self._pending_voice_user = _turn_user
            self._pending_voice_usage = usage
            self._turn_user_bubble = None
            self._turn_user_text = ""
            # 流式期间 _on_chunk 已创建了文字气泡。记下它，
            # 成功路径里随语音条一起处理（语音条在前、文字在后），
            # 失败路径里复用它显示文字，避免出现两条相同回复。
            self._stream_bubble_for_sing = self.current_bubble
            self.current_bubble = None
            self._finish_busy()
            # 唱歌：走完整翻唱流水线（有旋律）
            _q = getattr(self, "_sing_query", "") or ""
            if _q:
                self._gen_voice_bubble(full, sing_query=_q)
            else:
                self._gen_voice_bubble(full)
            return

        if self.current_bubble is None:
            self.current_bubble = self._add_bubble("assistant", full)
        else:
            self.current_bubble.set_text(full)
        self.messages.append({"role": "assistant", "content": full, "ts": self._chat_runtime['time'].time()})
        self._turn_user_bubble = None
        self._turn_user_text = ""
        self.save_history()
        self._finish_busy()
        self._update_usage(usage, full)
        first = self._first_sentence(full)
        if first:
            self.pet.say(first)
        # 情绪反馈：按这轮对话内容播一个对应动作
        # （_mood_action 内部会停掉 work_hold_timer 并重置 work_state，
        #   所以能覆盖掉 work_ok）
        try:
            self.pet._mood_action(_turn_user, full)
        except Exception:
            pass

    def _say_cover_busy(self):
        """翻唱进行中又来请求：回一句傲娇短话，不启动新任务。"""
        try:
            line = self._chat_runtime['random'].choice(self._chat_runtime['COVER_BUSY_LINES'])
            self.append_external("assistant", line)
            try:
                self.pet.say(self._first_sentence(line))
            except Exception as ex:
                self._chat_runtime['log']("[翻唱] 忙碌提示桌宠气泡失败: %s: %s"
                    % (type(ex).__name__, ex), self._chat_runtime['logging'].DEBUG)
        except Exception as ex:
            self._chat_runtime['log']("[翻唱] 忙碌提示失败（会话 %s）: %s: %s"
                % (self.current_id, type(ex).__name__, ex), self._chat_runtime['logging'].WARNING)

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

    def _on_failed(self, msg):
        self.pet.set_work_state("error")
        if not self.busy:
            return
        self._hide_typing()
        if self.current_bubble is None:
            self.current_bubble = self._add_bubble("error", "⚠️ " + msg)
        else:
            self.current_bubble.mark_error()
            self.current_bubble.set_text("⚠️ " + msg)
        self._rollback_user_turn()
        self._scroll_bottom()
        self._set_usage_label("")
        self._finish_busy()

    def _finish_busy(self):
        self.busy = False
        self._stop_seen = False
        self._hide_typing()
        self._update_busy_ui()
        self.pet.chat_paused = False
        self._update_empty_state()
        self._scroll_bottom()
