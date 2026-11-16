# -*- coding: utf-8 -*-
"""现有ChatWindow领域方法；配置/窗口/运行状态仍由宿主持有。

原模块全局通过宿主引用读取，保留主题更新与测试替换入口；不反向导入宿主。
"""


class ChatAudioDomain:

    def _gen_voice_bubble(self, text, sing_query=""):
        """后台生成语音。

        sing_query 非空 = 唱歌场景：走完整翻唱流水线
        （搜歌 -> 下载 -> UVR5 分离 -> RVC 换音色 -> 混音），
        产出真旋律的翻唱。否则用普通 TTS。
        """
        import threading
        self._hide_typing()
        # 无论翻唱还是普通念台词，都记录发起时的会话
        # （完成回调写回这个会话，期间用户可能切走）
        self._voice_session_id = self.current_id

        if sing_query:
            # 并发保护：上一首还没唱完就不再启动第二个任务
            # （否则两个翻唱并行跑，回调会互相覆盖状态、结果写错会话）
            if getattr(self, "_cover_session_id", None):
                self._chat_runtime['log']("[翻唱] 已有翻唱任务进行中（会话 %s），忽略本次请求《%s》"
                    % (self._cover_session_id, sing_query), self._chat_runtime['logging'].INFO)
                try:
                    self._say_cover_busy()
                except Exception as ex:
                    self._chat_runtime['log']("[翻唱] 忙碌提示写入失败: %s: %s"
                        % (type(ex).__name__, ex), self._chat_runtime['logging'].WARNING)
                return
            # 先在聊天流里放一条「正在翻唱」状态气泡（实时刷新已用秒数）
            try:
                self._cover_status_bubble = self._add_bubble(
                    "note", "🎵 正在翻唱《%s》…\n启动语音服务与下载伴奏中（约 5 分钟）"
                    % sing_query)
            except Exception:
                self._cover_status_bubble = None
            # 记住发起翻唱的会话：完成时写回这个会话（期间用户可能切走）
            self._cover_session_id = self.current_id
            self._cover_started = self._chat_runtime['time'].time()
            # 计时器：每 2 秒刷新已用时间，让用户确认没有卡死
            self._cover_timer = getattr(self, "_cover_timer", None)
            if self._cover_timer is None:
                from PySide6.QtCore import QTimer as _QT
                self._cover_timer = _QT(self)
                self._cover_timer.timeout.connect(self._on_cover_tick)
            self._cover_timer.start(2000)

            def work_cover():
                import cover as _CV
                def prog(msg):
                    try:
                        self._cover_progress.emit(msg)
                    except Exception:
                        pass
                try:
                    path, name, artist, err = _CV.make_cover(
                        sing_query, progress=prog)
                except Exception as ex:
                    path, name, artist, err = "", "", "", "%s: %s" % (
                        type(ex).__name__, ex)
                self._cover_ready.emit(path or "", name or "",
                                       artist or "", err or "")
            threading.Thread(target=work_cover, daemon=True).start()
            return

        def work():
            path, sec, err = "", 0.0, ""
            try:
                path, sec, err = self.pet.make_voice_file(text)
            except Exception as ex:
                err = "%s: %s" % (type(ex).__name__, ex)
            self._voice_ready.emit(path or "", float(sec or 0.0),
                                   err or "", text)

        threading.Thread(target=work, daemon=True).start()

    def _on_cover_progress(self, msg):
        """翻唱进度（主线程）：更新状态气泡 + 输入框上方提示。"""
        try:
            self._set_usage_label(msg)
        except Exception:
            pass
        self._update_cover_status(msg)

    def _restore_cover_status(self):
        """翻唱任务进行中、且当前会话是发起会话时，重建状态气泡。

        切换会话会销毁所有气泡（含状态气泡），切回时必须补回来，
        否则用户看不到「还在跑」的反馈。
        任务已完成（_cover_session_id 已清）时不重建，避免残留。
        """
        try:
            sid = getattr(self, "_cover_session_id", None)
            if not sid or sid != self.current_id:
                return
            # 已有有效气泡就不重复建
            b = getattr(self, "_cover_status_bubble", None)
            if b is not None:
                try:
                    import shiboken6 as _sb
                    if _sb.isValid(b):
                        return
                except Exception:
                    pass
            self._cover_status_bubble = self._add_bubble(
                "note", "🎵 正在翻唱…\n恢复显示中（已用 %d 秒）"
                % int(self._chat_runtime['time'].time() - getattr(self, "_cover_started",
                                            self._chat_runtime['time'].time())))
            self._chat_runtime['log']("[翻唱] 切回发起会话 %s，恢复状态气泡" % sid)
        except Exception as ex:
            self._chat_runtime['log']("[翻唱] 恢复状态气泡失败（会话 %s）: %s: %s"
                % (getattr(self, "_cover_session_id", None),
                   type(ex).__name__, ex), self._chat_runtime['logging'].WARNING)

    def _update_cover_status(self, msg=None):
        """刷新「正在翻唱」状态气泡的文字（含已用秒数）。"""
        b = getattr(self, "_cover_status_bubble", None)
        if b is None:
            return
        try:
            import time as _t
            sec = int(_t.time() - getattr(self, "_cover_started", _t.time()))
            stage = msg or "正在处理"
            mm, ss = divmod(sec, 60)
            b.set_text("🎵 正在翻唱…\n%s（已用 %d分%02d 秒，全程约 5 分钟）"
                       % (stage, mm, ss))
            self._scroll_bottom()
        except Exception:
            pass

    def _on_cover_tick(self):
        """每 2 秒刷新一次已用时间（没有新 stage 文案也刷新秒数）。"""
        if getattr(self, "_cover_status_bubble", None) is not None:
            self._update_cover_status()

    def _close_cover_status(self):
        """翻唱结束：移除状态气泡、停计时器、清任务标记。"""
        # 先清 _cover_session_id，标记任务已结束：
        # 这样之后任何 _render_current_session 都不会再重建状态气泡。
        self._cover_session_id = None
        try:
            t = getattr(self, "_cover_timer", None)
            if t is not None:
                t.stop()
        except Exception as ex:
            self._chat_runtime['log']("[翻唱] 停止状态计时器失败: %s: %s"
                % (type(ex).__name__, ex), self._chat_runtime['logging'].WARNING)
        b = getattr(self, "_cover_status_bubble", None)
        self._cover_status_bubble = None
        if b is not None:
            try:
                import shiboken6 as _sb
                if _sb.isValid(b):
                    self._remove_bubble(b)
            except Exception as ex:
                # 对象已被销毁属正常（会话切换重渲染），不刷屏
                self._chat_runtime['log']("[翻唱] 移除状态气泡跳过: %s: %s"
                    % (type(ex).__name__, ex), self._chat_runtime['logging'].DEBUG)

    def _say_cover_line(self, song="", fail=False):
        """翻唱结束后发一句本地人设短评（不调模型、不入语音链路）。"""
        try:
            pool = self._chat_runtime['COVER_FAIL_LINES'] if fail else self._chat_runtime['COVER_DONE_LINES']
            line = self._chat_runtime['random'].choice(pool)
            if "{song}" in line:
                s = (song or "").strip()
                if s:
                    line = line.replace("{song}", s)
                else:
                    # 没有歌名时退化成不带书名号的句子
                    line = line.replace("《{song}》", "这首歌")
                    line = line.replace("{song}", "这首歌")
            self.append_external("assistant", line)
            # 桌宠气泡也顺带说一句
            try:
                self.pet.say(self._first_sentence(line))
            except Exception:
                pass
        except Exception as ex:
            self._chat_runtime['log']("[翻唱] 短评发送失败: %s: %s" % (type(ex).__name__, ex),
                self._chat_runtime['logging'].WARNING)

    def _on_cover_ready(self, path, name, artist, err):
        """翻唱完成（主线程）：写回发起翻唱的那个会话。

        翻唱约 5 分钟，期间用户可能切换 / 新建会话。
        完成时：先记下用户当前在哪，切回发起会话写入，
        再把界面切回用户所在的会话（如果用户已切走）。
        """
        # 先取发起会话 id，再关闭状态气泡：
        # _close_cover_status 会把 _cover_session_id 清成 None（标记任务结束），
        # 顺序反了就取不到发起会话，结果会写错地方。
        origin_sid = getattr(self, "_cover_session_id", None)
        user_sid = self.current_id          # 用户当前所在会话
        need_switch_back = bool(origin_sid) and origin_sid != user_sid

        self._close_cover_status()
        pending = getattr(self, "_pending_voice_text", "")
        self._pending_voice_text = ""
        self._pending_voice_usage = None
        try:
            self._set_usage_label("")
        except Exception:
            pass

        def _write_to_origin():
            """在发起会话里写入语音卡片 + 一句人设短评（不再发歌词）。"""
            if err or not path:
                self._chat_runtime['log']("[翻唱] 失败（会话 %s）：%s"
                    % (self.current_id, err or "空路径"), self._chat_runtime['logging'].WARNING)
                # 失败也只发一句短评，不再把错误详情/歌词甩到聊天里
                try:
                    self._say_cover_line(fail=True)
                except Exception as ex:
                    self._chat_runtime['log']("[翻唱] 失败短评写入失败（会话 %s）: %s: %s"
                        % (self.current_id, type(ex).__name__, ex),
                        self._chat_runtime['logging'].ERROR)
                return
            try:
                import wave as _wave
                sec = 0.0
                try:
                    with _wave.open(path, "rb") as w:
                        sec = w.getnframes() / float(w.getframerate() or 1)
                except Exception:
                    pass
                title = ("🎵 %s - %s" % (name, artist)) if artist else (
                    "🎵 %s" % (name or "翻唱"))
                # voice_text 仍传歌词：卡片「转文字」靠它工作
                self.append_external("assistant", title,
                                     voice_path=path, voice_sec=sec,
                                     voice_text=pending)
                self._chat_runtime['log']("[翻唱] 完成：%s（%.1f 秒）" % (title, sec))
                # 卡片之后补一句本地短评（不调模型）
                self._say_cover_line(song=(name or ""))
            except Exception as ex:
                self._chat_runtime['log']("[翻唱] 插入失败（会话 %s）: %s: %s"
                    % (self.current_id, type(ex).__name__, ex),
                    self._chat_runtime['logging'].ERROR)

        if need_switch_back:
            # 同步用户当前会话 → 切回发起会话写入 → 再切回用户会话
            try:
                self._sync_session(touch=False)
                if not self._activate_session(origin_sid):
                    # 发起会话已被删除：退化为写当前会话，别丢结果
                    self._chat_runtime['log']("[翻唱] 发起会话 %s 已不存在，写入当前会话 %s"
                        % (origin_sid, self.current_id), self._chat_runtime['logging'].WARNING)
                    _write_to_origin()
                else:
                    _write_to_origin()
                    self._sync_session(touch=False)
                    self._activate_session(user_sid)
                    self._render_current_session()
                    self._chat_runtime['log']("[翻唱] 已写回发起会话 %s（用户当前在 %s）"
                        % (origin_sid, user_sid))
            except Exception as ex:
                self._chat_runtime['log']("[翻唱] 写回发起会话 %s 失败: %s: %s"
                    % (origin_sid, type(ex).__name__, ex), self._chat_runtime['logging'].ERROR)
                # 尽力回到用户原会话，避免界面卡在错误状态
                try:
                    self._activate_session(user_sid)
                    self._render_current_session()
                except Exception:
                    pass
        else:
            _write_to_origin()

    def _on_voice_ready(self, path, sec, err, text):
        """语音文件就绪（主线程）：先插可点语音条，再补文字回复。

        唱歌场景的顺序要求：语音条先出现（点了才播，不自动播放），
        文字回复随后补上——语音没就绪前不显示文字。
        """
        pending = getattr(self, "_pending_voice_text", "")
        self._pending_voice_text = ""
        _usage = getattr(self, "_pending_voice_usage", None)
        self._pending_voice_usage = None
        # 写回发起语音的会话（期间用户可能切走）
        _origin = getattr(self, "_voice_session_id", None)
        _user_now = self.current_id
        _switched = False
        if _origin and _origin != _user_now and self._find_session(_origin):
            self._sync_session(touch=False)
            self._activate_session(_origin)
            _switched = True

        if err or not path:
            self._chat_runtime['log']("[语音] 语音条生成失败：%s" % (err or "空路径"))
            # 失败也要把文字回复补上，不能什么都不显示。
            # 复用流式气泡（已在屏上显示同一段文字），没有才新建，
            # 否则同一句回复会出现两条气泡。
            if pending:
                try:
                    reuse = getattr(self, "_stream_bubble_for_sing", None)
                    if reuse is not None:
                        try:
                            import shiboken6 as _sb
                            if not _sb.isValid(reuse):
                                reuse = None
                        except Exception:
                            reuse = None
                    if reuse is not None:
                        reuse.set_text(pending)
                    else:
                        self._add_bubble("assistant", pending)
                    self.messages.append({"role": "assistant",
                                          "content": pending,
                                          "ts": self._chat_runtime['time'].time()})
                    self.save_history()
                    first = self._first_sentence(pending)
                    if first:
                        self.pet.say(first)
                except Exception as ex:
                    self._chat_runtime['log']("[语音] 补文字失败: %s" % ex, self._chat_runtime['logging'].WARNING)
            self._stream_bubble_for_sing = None
            return
        try:
            # 1) 先插语音条（不自动播放，用户点了才播）
            self.append_external("assistant", "\U0001F3B5 唱给你听",
                                 voice_path=path, voice_sec=sec)
            self._chat_runtime['log']("[语音] 语音条已插入：%s（%.1f 秒）" % (path, sec))
            # 2) 再补文字回复（复用流式气泡，避免两条相同文字）
            if pending:
                reuse = getattr(self, "_stream_bubble_for_sing", None)
                if reuse is not None:
                    try:
                        import shiboken6 as _sb
                        if not _sb.isValid(reuse):
                            reuse = None
                    except Exception:
                        reuse = None
                if reuse is not None:
                    reuse.set_text(pending)
                else:
                    self._add_bubble("assistant", pending)
                self.messages.append({"role": "assistant",
                                      "content": pending,
                                      "ts": self._chat_runtime['time'].time()})
                self.save_history()
                first = self._first_sentence(pending)
                if first:
                    self.pet.say(first)
                if _usage:
                    self._update_usage(_usage, pending)
            self._stream_bubble_for_sing = None
        except Exception as ex:
            self._chat_runtime['log']("[语音] 插入语音条失败: %s: %s"
                % (type(ex).__name__, ex), self._chat_runtime['logging'].WARNING)
        # 写完了：切回用户所在的会话
        if _switched:
            try:
                self._sync_session(touch=False)
                self._activate_session(_user_now)
                self._render_current_session()
            except Exception:
                pass
