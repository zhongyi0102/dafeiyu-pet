# -*- coding: utf-8 -*-
"""现有ChatWindow领域方法；配置/窗口/运行状态仍由宿主持有。

原模块全局通过宿主引用读取，保留主题更新与测试替换入口；不反向导入宿主。
"""


class ChatAudioDomain:

    def _add_voice_pending_bubble(self):
        """插入「正在生成语音」占位卡片。返回气泡对象（失败返回 None）。

        纯 UI 过渡：灰色波形 + 「正在生成…」+ 00:00，不可播放。
        生成完成后由 _on_voice_ready 移除并换成真实语音条。
        """
        try:
            b = self._add_bubble("assistant", "")
            if b is None:
                return None
            # 让气泡显示成「生成中」形态
            try:
                b.show_voice_pending("正在生成…")
            except Exception:
                # 气泡不支持时退化成文字提示（不影响链路）
                try:
                    b.set_text("🎵 正在生成语音…")
                except Exception:
                    pass
            # 启动 1 秒计时器实时跳秒，让用户确认合成正在推进
            self._voice_pending_t0 = self._chat_runtime['time'].time()
            try:
                from PySide6.QtCore import QTimer as _QT
                pt = getattr(self, "_voice_pending_timer", None)
                if pt is None:
                    pt = _QT(self)
                    pt.timeout.connect(self._on_voice_pending_tick)
                    self._voice_pending_timer = pt
                pt.start(1000)
            except Exception:
                pass
            self._scroll_bottom_if_follow()
            return b
        except Exception as ex:
            self._chat_runtime['log']("[语音] 占位卡片构建失败: %s" % ex,
                                      self._chat_runtime['logging'].WARNING)
            return None

    def _on_voice_pending_tick(self):
        """每秒刷新语音占位卡的已用秒数。"""
        b = getattr(self, "_voice_pending_bubble", None)
        if b is None:
            return
        try:
            import shiboken6 as _sb
            if not _sb.isValid(b):
                return
            sec = max(0, int(self._chat_runtime['time'].time()
                             - getattr(self, "_voice_pending_t0",
                                       self._chat_runtime['time'].time())))
            mm, ss = divmod(sec, 60)
            if getattr(b, "voice_time", None) is not None:
                b.voice_time.setText("%02d:%02d  正在生成…" % (mm, ss))
        except Exception:
            pass

    def _drop_voice_pending_bubble(self):
        """移除生成中占位卡片整行（含头像，避免完成后或失败时残留空头像）。"""
        try:
            pt = getattr(self, "_voice_pending_timer", None)
            if pt is not None:
                pt.stop()
        except Exception:
            pass
        b = getattr(self, "_voice_pending_bubble", None)
        self._voice_pending_bubble = None
        if b is None:
            return
        try:
            import shiboken6 as _sb
            if _sb.isValid(b):
                self._remove_bubble(b)
        except Exception:
            try:
                b.deleteLater()
            except Exception:
                pass

    def _gen_voice_bubble(self, text, sing_query="", emotion="", instruct="", speed=None, segments=None):
        """后台生成语音。

        sing_query 非空 = 唱歌场景：走完整翻唱流水线
        （搜歌 -> 下载 -> UVR5 分离 -> RVC 换音色 -> 混音），
        产出真旋律的翻唱。否则用普通 TTS。
        emotion：情绪名（happy/sad/...），决定 TTS 用哪套参考音频。
        """
        import threading
        self._hide_typing()
        # 无论翻唱还是普通念台词，都记录发起时的会话
        # （完成回调写回这个会话，期间用户可能切走）
        self._voice_session_id = self.current_id

        if sing_query:
            self._start_cover_task(sing_query)
            return

        # 生成中占位卡片：必须在主线程创建（Qt 控件不能跨线程建）。
        # 纯 UI 过渡，不参与音频链路（音频仍由 make_voice_file 生成）。
        try:
            self._voice_pending_bubble = self._add_voice_pending_bubble()
            self._chat_runtime['log'](
                "[语音] 占位卡片已创建: %s"
                % ("有" if self._voice_pending_bubble is not None else "无"))
        except Exception as ex:
            self._voice_pending_bubble = None
            self._chat_runtime['log'](
                "[语音] 占位卡片创建失败: %s: %s" % (type(ex).__name__, ex),
                self._chat_runtime['logging'].WARNING)

        live_worker = getattr(self, "_live_synth_worker", None)
        live_tid = getattr(self, "_live_turn_id", None)
        self._live_synth_worker = None
        reuse_w = (
            live_worker if (
                live_worker is not None
                and getattr(live_worker, "turn_id", None) == live_tid
                and not instruct and speed is None and segments is None
            ) else None
        )

        def work():
            path, sec, err = "", 0.0, ""
            speak_text = self._tts_speak_text(text)
            if reuse_w and self._emit_reused_live_wav(reuse_w, text):
                return
            try:
                autoplay = bool(self.pet.voice_cfg().get("chat_voice_autoplay", True))
                in_dnd = getattr(self.pet, "_in_dnd", None)
                if autoplay and callable(in_dnd) and in_dnd():
                    autoplay = False
                    self._chat_runtime['log']("[语音] 免打扰时段，仅生成语音条不外放")
            except Exception:
                autoplay = True
            try:
                path, sec, err = self.pet.make_voice_file(speak_text, emotion=emotion, stream_play=autoplay, instruct=instruct, speed=speed, segments=segments)
            except TypeError:
                try:
                    path, sec, err = self.pet.make_voice_file(speak_text, emotion=emotion, stream_play=autoplay)
                except TypeError:
                    try:
                        path, sec, err = self.pet.make_voice_file(speak_text, emotion=emotion)
                    except Exception as ex:
                        err = "%s: %s" % (type(ex).__name__, ex)
                except Exception as ex:
                    err = "%s: %s" % (type(ex).__name__, ex)
            except Exception as ex:
                err = "%s: %s" % (type(ex).__name__, ex)
            self._voice_ready.emit(path or "", float(sec or 0.0),
                                   err or "", text)

        threading.Thread(target=work, daemon=True).start()

    def _emit_reused_live_wav(self, live_worker, text):
        """等待流式分句合成队列收尾并复用拼接后的完整 WAV 落盘（避免二次合成）。"""
        try:
            self._last_voice_reused_live = False
            from petcore.timeouts import TTS_GPT
            wav, ok = live_worker.wait_and_collect(timeout=TTS_GPT)
            vc = getattr(self.pet, "_voice_coordinator", None)
            if ok and wav and vc is not None and hasattr(vc, "save_wav_bytes"):
                path, sec, err = vc.save_wav_bytes(wav)
                if path and not err:
                    self._last_voice_reused_live = True
                    self._voice_ready.emit(path, float(sec or 0.0), "", text)
                    return True
        except Exception:
            pass
        return False

    def _start_cover_task(self, sing_query):
        """启动后台翻唱任务（含并发保护与状态气泡计时器）。"""
        import threading
        if getattr(self, "_cover_session_id", None):
            self._chat_runtime['log']("[翻唱] 已有翻唱任务进行中（会话 %s），忽略本次请求《%s》"
                % (self._cover_session_id, sing_query), self._chat_runtime['logging'].INFO)
            try:
                self._say_cover_busy()
            except Exception as ex:
                self._chat_runtime['log']("[翻唱] 忙碌提示写入失败: %s: %s"
                    % (type(ex).__name__, ex), self._chat_runtime['logging'].WARNING)
            return
        self._cover_query = sing_query
        self._cover_stage = "[1/4] 准备搜索并下载原曲…"
        try:
            self._cover_status_bubble = self._add_bubble(
                "note", "🎵 正在翻唱《%s》…\n%s" % (sing_query, self._cover_stage))
        except Exception:
            self._cover_status_bubble = None
        self._cover_session_id = self.current_id
        self._cover_started = self._chat_runtime['time'].time()
        self._cover_timer = getattr(self, "_cover_timer", None)
        if self._cover_timer is None:
            from PySide6.QtCore import QTimer as _QT
            self._cover_timer = _QT(self)
            self._cover_timer.timeout.connect(self._on_cover_tick)
        self._cover_timer.start(2000)

        def work_cover():
            from petcore.voice import cover as _CV
            def prog(msg):
                try:
                    self._cover_progress.emit(msg)
                except Exception:
                    pass
            try:
                path, name, artist, err = _CV.make_cover(sing_query, progress=prog)
            except Exception as ex:
                path, name, artist, err = "", "", "", "%s: %s" % (type(ex).__name__, ex)
            self._cover_ready.emit(path or "", name or "", artist or "", err or "")
        threading.Thread(target=work_cover, daemon=True).start()

    def _tts_speak_text(self, text):
        """TTS 前置净化：只影响念出来的音频，气泡/历史/记忆仍用原文。

        `*叹气*`、`（微笑）`、`**粗体**`、emoji 这些在文字里有意义，
        但直接送进 TTS 会被逐字念出来（"星号叹气星号"）。
        净化失败或净化后为空时一律回退原文，保证一定有东西可念。
        """
        try:
            from petcore.vision.screen_hud import extract_hud_regions
            stripped, _ = extract_hud_regions(text)
        except Exception:
            stripped = text
        try:
            from petcore import humanize as _HZ
            speak_text = _HZ.tts_clean_or_raw(stripped)
            if speak_text != text:
                self._chat_runtime['log'](
                    "[语音] TTS 净化: %d字 → %d字"
                    % (len(text or ""), len(speak_text)))
            return speak_text
        except Exception as ex:
            self._chat_runtime['log'](
                "[语音] TTS 净化失败，按原文合成: %s: %s"
                % (type(ex).__name__, ex),
                self._chat_runtime['logging'].WARNING)
            return stripped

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
            self._cover_status_bubble = self._add_bubble("note", "🎵 正在翻唱…")
            self._update_cover_status()
            self._chat_runtime['log']("[翻唱] 切回发起会话 %s，恢复状态气泡" % sid)
        except Exception as ex:
            self._chat_runtime['log']("[翻唱] 恢复状态气泡失败（会话 %s）: %s: %s"
                % (getattr(self, "_cover_session_id", None),
                   type(ex).__name__, ex), self._chat_runtime['logging'].WARNING)

    def _update_cover_status(self, msg=None):
        """刷新「正在翻唱」状态气泡与灵动岛顶部摘要（保留真实阶段 + 已用时间）。"""
        if msg:
            self._cover_stage = msg
            self._sync_island_cover(msg)
        b = getattr(self, "_cover_status_bubble", None)
        if b is None:
            return
        try:
            import time as _t
            sec = max(0, int(_t.time() - getattr(self, "_cover_started", _t.time())))
            stage = getattr(self, "_cover_stage", "") or "正在处理"
            title = getattr(self, "_cover_query", "")
            head = ("🎵 正在翻唱《%s》…" % title) if title else "🎵 正在翻唱…"
            mm, ss = divmod(sec, 60)
            elapsed = ("%d分%02d秒" % (mm, ss)) if mm else ("%d秒" % ss)
            b.set_text("%s\n%s（已用 %s）" % (head, stage, elapsed))
            self._scroll_bottom()
        except Exception:
            pass

    def _sync_island_cover(self, stage_text=None):
        """把翻唱阶段同步到灵动岛顶部摘要；stage_text 为 None 时恢复原摘要。"""
        try:
            island = getattr(self.pet, "_island", None)
            if island is None:
                return
            target = island if hasattr(island, "set_header_summary") else getattr(island, "pill", None)
            if target is None or not hasattr(target, "set_header_summary"):
                return
            if stage_text:
                if getattr(self, "_island_prev_summary", None) is None:
                    self._island_prev_summary = getattr(target, "_header_summary", "大肥鱼")
                target.set_header_summary("🎵 " + str(stage_text)[:28])
            else:
                prev = getattr(self, "_island_prev_summary", None)
                self._island_prev_summary = None
                if prev is not None:
                    target.set_header_summary(prev)
        except Exception:
            pass

    def _on_cover_tick(self):
        """每 2 秒刷新一次已用时间（保留上次上报的真实阶段文案）。"""
        if getattr(self, "_cover_status_bubble", None) is not None:
            self._update_cover_status()

    def _close_cover_status(self):
        """翻唱结束：移除状态气泡、停计时器、清任务标记。"""
        # 先清 _cover_session_id，标记任务已结束：
        # 这样之后任何 _render_current_session 都不会再重建状态气泡。
        self._cover_session_id = None
        self._cover_stage = ""
        self._cover_query = ""
        self._sync_island_cover(None)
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

    def _record_cover_library(self, path, name, artist, lyrics):
        """把刚翻唱好的成品（含歌词）登记进「她的歌单」并刷新灵动岛。"""
        try:
            from petcore import consts as _C
            from petcore.voice import cover_library as _cl
            _cl.register_track(
                _C.DATA_VOICE_COVER_DIR, path,
                title=name or "", artist=artist or "",
                lyrics=lyrics or "", dedup=True,
            )
            _isl = getattr(self.pet, "_island", None)
            if _isl is not None and hasattr(_isl, "refresh_music"):
                _isl.refresh_music()
        except Exception:
            pass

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
                self._record_cover_library(path, name, artist, pending)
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
                # 尽力回到用户原会话，避免界面卡在错误状态。
                # 这一步再失败就真的卡住了——必须留日志，否则用户
                # 看到「界面停在错误会话」但日志里查不到任何原因。
                try:
                    self._activate_session(user_sid)
                    self._render_current_session()
                except Exception as ex2:
                    self._chat_runtime['log'](
                        "[翻唱] 回退到用户会话 %s 也失败，界面可能停留在错误会话: "
                        "%s: %s" % (user_sid, type(ex2).__name__, ex2),
                        self._chat_runtime['logging'].ERROR)
        else:
            _write_to_origin()

    def _on_voice_ready(self, path, sec, err, text):
        """语音文件就绪（主线程）：先插语音条，再按模式补文字并同步自动播报态。"""
        pending = getattr(self, "_pending_voice_text", "")
        self._pending_voice_text = ""
        usage = getattr(self, "_pending_voice_usage", None)
        self._pending_voice_usage = None
        # 先撤掉「正在生成」占位卡片（不论成功失败都要撤）
        self._drop_voice_pending_bubble()
        # 写回发起语音的会话（期间用户可能切走）
        origin = getattr(self, "_voice_session_id", None)
        user_now = self.current_id
        switched = self._voice_switch_to_origin(origin, user_now)

        if err or not path:
            self._voice_fail_fallback(pending, err)
            return

        try:
            show_text, sing_req = self._voice_show_text_decision()
            # 1) 先插语音条：只有真正点歌/念台词才显示「🎵 唱给你听」，普通语音回复保持干净无多余标题
            card_title = "\U0001F3B5 唱给你听" if sing_req else ""
            inserted = self.append_external("assistant", card_title,
                                            voice_path=path, voice_sec=sec,
                                            voice_text=pending or text or "")
            if inserted is None:
                self._chat_runtime['log'](
                    "[语音] 语音条未写入（append_external 返回 None）：%s" % path,
                    self._chat_runtime['logging'].WARNING)
            else:
                self._chat_runtime['log']("[语音] 语音条已插入：%s（%.1f 秒）" % (path, sec))
                from petcore.chat.voice_call_helpers import sync_inserted_voice_autoplay
                sync_inserted_voice_autoplay(self, inserted, sing_req)
            # 2) 文字回复是否补上：
            #    明确要求（唱/念）→ 语音条+文字都要（老行为）
            #    顶栏开关切到语音 → 只出语音条（互斥，文字点语音条上的
            #    Aa 按钮可以看），不出文字气泡
            self._chat_runtime['log'](
                "[语音] 收尾判定: pending=%d字 is_sing=%s show_text=%s"
                % (len(pending or ""), sing_req, show_text))
            if pending and show_text:
                self._voice_append_text(pending, usage)
            elif pending and not show_text:
                self._voice_text_mode_only(pending, usage)
            self._stream_bubble_for_sing = None
        except Exception as ex:
            self._chat_runtime['log']("[语音] 插入语音条失败: %s: %s"
                % (type(ex).__name__, ex), self._chat_runtime['logging'].WARNING)
        finally:
            # 写完了：切回用户所在的会话
            self._voice_restore_user_session(switched, user_now)

    def _voice_switch_to_origin(self, origin, user_now):
        """切到发起语音的会话。返回是否切过（供事后切回）。"""
        if not (origin and origin != user_now and self._find_session(origin)):
            return False
        try:
            self._sync_session(touch=False)
            self._activate_session(origin)
            return True
        except Exception:
            return False

    def _voice_restore_user_session(self, switched, user_now):
        """切回用户原本所在的会话并重绘。"""
        if not switched:
            return
        try:
            self._sync_session(touch=False)
            self._activate_session(user_now)
            self._render_current_session()
        except Exception:
            pass

    def _voice_fail_fallback(self, pending, err):
        """语音生成失败：把文字回复补上，不能什么都不显示。"""
        self._chat_runtime['log']("[语音] 语音条生成失败：%s" % (err or "空路径"))
        # 复用流式气泡（已在屏上显示同一段文字），没有才新建，
        # 否则同一句回复会出现两条气泡。
        if pending:
            try:
                self._voice_append_text(pending, None)
            except Exception as ex:
                self._chat_runtime['log']("[语音] 补文字失败: %s" % ex,
                                          self._chat_runtime['logging'].WARNING)
        self._stream_bubble_for_sing = None

    def _voice_show_text_decision(self):
        """文字是否要出气泡。返回 (show_text, sing_req)。

        读轮次开始时算好的 `_turn_voice_mode`（不是实时读配置）——
        保证流式阶段和收尾阶段对「本轮是不是纯语音模式」的判断一致。
        用户生成中途切换顶栏开关，不该影响这一轮。
        """
        try:
            sing_req = bool(getattr(self, "_pending_voice_is_sing", False))
            if sing_req:
                return True, sing_req
            mode = getattr(self, "_turn_voice_mode", None)
            if mode is None:
                # 兜底：没走过轮次初始化时才实时读
                mode = bool(self.pet.voice_cfg().get("chat_voice_reply"))
            return (not bool(mode), sing_req)
        except Exception:
            return True, False

    def _voice_reusable_bubble(self):
        """取可复用的流式气泡；已销毁或不是气泡则返回 None。"""
        reuse = getattr(self, "_stream_bubble_for_sing", None)
        if reuse is None:
            return None
        try:
            import shiboken6 as _sb
            if not _sb.isValid(reuse):
                return None
        except Exception:
            return None
        return reuse

    def _voice_append_text(self, pending, usage):
        """把文字回复并进气泡/历史/记账（失败与成功两条路径共用）。"""
        reuse = self._voice_reusable_bubble()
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
        if usage:
            self._update_usage(usage, pending)

    def _voice_text_mode_only(self, pending, usage):
        """语音模式：文字不进气泡，但仍要进历史和记账。

        否则模型下一轮看不到自己说过什么；用户点 Aa 也能看到文字。
        """
        self._chat_runtime['log'](
            "[语音] 语音模式：只保留语音条，移除文字气泡（pending=%d字）"
            % len(pending))
        self.messages.append({"role": "assistant",
                              "content": pending,
                              "ts": self._chat_runtime['time'].time()})
        self.save_history()
        first = self._first_sentence(pending)
        if first:
            self.pet.say(first)
        if usage:
            self._update_usage(usage, pending)
        # 流式期间已上屏的文字气泡撤掉（互斥：只留语音条）
        self._voice_drop_stream_bubble()
        self._voice_count_bubbles()

    def _voice_drop_stream_bubble(self):
        """撤掉流式期间上屏的文字气泡（确认它不是语音条，避免误删）。"""
        reuse = getattr(self, "_stream_bubble_for_sing", None)
        self._chat_runtime['log'](
            "[语音] 流式气泡引用: %s" % ("有" if reuse is not None else "无"))
        if reuse is None:
            return
        try:
            import shiboken6 as _sb
            if not _sb.isValid(reuse):
                self._chat_runtime['log']("[语音] 流式气泡已失效，跳过移除")
                return
            # 只删文字气泡：确认它不是刚插入的语音条
            is_voice_card = bool(getattr(reuse, "_voice_path", None))
            _txt = ""
            try:
                _txt = (reuse.plain_text() or "")[:20]
            except Exception:
                pass
            self._chat_runtime['log'](
                "[语音] 待删对象: type=%s is_voice=%s text=%r"
                % (type(reuse).__name__, is_voice_card, _txt))
            if is_voice_card:
                self._chat_runtime['log']("[语音] 引用是语音条，跳过移除（避免误删）")
            else:
                reuse.deleteLater()
                self._chat_runtime['log']("[语音] 文字气泡已移除")
        except Exception as ex:
            self._chat_runtime['log']("[语音] 移除文字气泡失败: %s" % ex)

    def _voice_count_bubbles(self):
        """兜底统计：确认语音条在、本轮没有多余的文字气泡。

        注意统计口径：只数**本轮新增**（_voice_round_mark 之后追加的），
        不是整个消息区。整个消息区里必然有历史文字气泡，把历史一起数
        会打出「语音条=2 文字气泡=3」这种看着像 bug、其实正常的日志。
        """
        try:
            n_voice = 0
            n_text = 0
            mark = getattr(self, "_voice_round_mark", 0)
            for _i in range(mark, self.msg_layout.count()):
                _it = self.msg_layout.itemAt(_i)
                _w = _it.widget() if _it is not None else None
                if _w is None:
                    continue
                # msg_layout 里放的是 wrap(QWidget)，ChatBubble 在
                # wrap 的 layout 里；直接按类型名找
                _b = None
                try:
                    _lay = _w.layout()
                    if _lay is not None:
                        for _j in range(_lay.count()):
                            _c = _lay.itemAt(_j).widget()
                            if _c is not None and type(_c).__name__ == "ChatBubble":
                                _b = _c
                                break
                except Exception:
                    pass
                if _b is None:
                    continue
                if getattr(_b, "_voice_path", None):
                    n_voice += 1
                elif hasattr(_b, "plain_text"):
                    n_text += 1
            self._chat_runtime['log'](
                "[语音] 本轮校验: 语音条=%d 文字气泡=%d（自第 %d 项起）"
                % (n_voice, n_text, mark))
        except Exception as _ex:
            self._chat_runtime['log']("[语音] 校验统计失败: %s" % _ex)
