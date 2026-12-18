# -*- coding: utf-8 -*-
"""现有ChatWindow领域方法；配置/窗口/运行状态仍由宿主持有。

原模块全局通过宿主引用读取，保留主题更新与测试替换入口；不反向导入宿主。
"""

import time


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
        # 每轮必须重置：_on_chunk 靠它判断「本轮是不是唱/念」，
        # 而它原先只在一轮结束时（_done_prepare_text）赋值，
        # 不重置就沿用上一轮残留值——上轮唱歌、这轮普通聊天时，
        # 流式阶段会误判成非语音模式去建文字气泡，收尾再删，
        # 导致「语音条=2 文字气泡=3」这种该互斥却并存的错乱。
        self._turn_is_sing = self._resolve_turn_is_sing(
            display_text or send_text)
        # 回复形式也在轮次开始时定死：流式阶段和收尾阶段都读这个缓存。
        # 否则用户在生成中途切换顶栏开关，会让前半段按语音、收尾按文字，
        # 出现「气泡该建没建 / 建了又被删」。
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
            self.pet.memory.add(mem_text, cfg=self.pet.cfg)
            self._add_notice("✅ 已记住：" + mem_text)

        # 视觉工具意图（找元素/列元素/主色/对比/长图OCR/抠图）
        # 本地关键词识别，命中才触发，不命中继续走普通聊天
        try:
            from petcore.vision import intent as _VI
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
        # 每轮必须重置：_on_chunk 靠它判断「本轮是不是唱/念」，
        # 而它原先只在一轮结束时（_done_prepare_text）赋值，
        # 不重置就沿用上一轮残留值——上轮唱歌、这轮普通聊天时，
        # 流式阶段会误判成非语音模式去建文字气泡，收尾再删，
        # 导致「语音条=2 文字气泡=3」这种该互斥却并存的错乱。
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
        if not self.busy:
            return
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
        """取伙伴层配置（未配置时返回 None，保持向后兼容）。"""
        try:
            raw = self.pet.cfg.get("partner")
            if not raw:
                return None
            from petcore import partner as _PT
            p = _PT.normalize(raw)
            # 全空就别加进 prompt，免得输出空段
            if (not p["identity"].get("name") and not p["identity"].get("nature")
                    and not p["user_profile"] and not p["self_model"]):
                return None
            return p
        except Exception:
            return None

    def _estimate_tokens(self):
        _persona = self._chat_runtime['persona_from_cfg'](self.pet.cfg)
        total = len(self._chat_runtime['build_system_prompt'](
            _persona, self._partner_cfg(), app_dir=self._chat_runtime['APP_DIR'])) + len(self.summary)
        for m in self.messages[self.summarized_upto:]:
            total += len(m.get("content") or "")
        return int(total / 1.6)

    def _need_summary(self):
        return (self._estimate_tokens() > self._chat_runtime['SUMMARIZE_AT_TOKENS'] or
                self._estimate_tokens() > self._chat_runtime['CONTEXT_LIMIT_TOKENS'] * 0.7)

    def _prepare_system_and_weather(self, sys_text, timeout_sec=1.2):
        """并行拉取语义记忆与过期天气（带短超时熔断），避免串行拖慢首字响应。

        任一外部请求超时或失败立即回退本地关键词记忆 / 已有天气缓存，绝不卡住聊天。
        """
        from concurrent.futures import ThreadPoolExecutor

        query = self._current_user_query()
        sem_cfg = self._cfg_with_semantic()
        digest = self._digest_text()

        # 读取现有天气缓存并判断是否过期
        weather = None
        need_weather = False
        svc = None
        city = ""
        try:
            state = getattr(self.pet, "state", None)
            if state is not None:
                w = state.data("weather") or {}
                weather = w.get("snapshot")
            ci = (self.pet.cfg.get("context_inject") or {})
            if ci.get("dynamic_env"):
                svc = getattr(self.pet, "_weather_service", None)
                city = str(self.pet.cfg.get("city") or "").strip()
                stale = True
                if weather is not None:
                    try:
                        age = time.time() - float(weather.get("fetched_at") or 0)
                        stale = not (0 <= age < 21600)
                    except Exception:
                        stale = True
                need_weather = bool(stale and svc is not None and city)
        except Exception:
            need_weather = False

        ex = ThreadPoolExecutor(max_workers=2)
        try:
            f_sys = ex.submit(
                self.pet.memory.system_content,
                sys_text, query=query, cfg=sem_cfg, digest_text=digest)
            f_weather = (
                ex.submit(svc.refresh_blocking, city, timeout=timeout_sec)
                if need_weather else None
            )

            try:
                sys_content = f_sys.result(timeout=timeout_sec)
            except Exception:
                self._chat_runtime['log'](
                    "[记忆] 语义检索超时或异常（>%.1fs），回退本地关键词匹配" % timeout_sec,
                    self._chat_runtime['logging'].WARNING)
                sys_content = self.pet.memory.system_content(
                    sys_text, query=query, cfg=None, digest_text=digest)

            if f_weather is not None:
                try:
                    w_wait = (0.05 if f_sys.done() else timeout_sec)
                    fresh = f_weather.result(timeout=w_wait)
                    if fresh:
                        weather = fresh
                except Exception:
                    # 后台继续更新缓存供下轮用，本轮直接用旧缓存不等待
                    pass
        finally:
            ex.shutdown(wait=False)

        return sys_content, weather

    def _try_match_cached_cover(self, user_text, sing_query=""):
        """若用户点播/想听的歌已在「她的歌单」中且未要求重唱，直接命中曲库秒播。"""
        try:
            from petcore import consts as _C
            from petcore.voice import cover_library as _cl
            if _cl.is_force_recover(user_text):
                return None
            matched_play, q = _cl.parse_play_cached_request(user_text)
            if matched_play:
                return _cl.find_track(_C.DATA_VOICE_COVER_DIR, q)
            if sing_query:
                return _cl.find_track(_C.DATA_VOICE_COVER_DIR, sing_query)
        except Exception:
            pass
        return None

    def _deliver_cached_cover(self, track):
        """把命中的已翻唱曲目直接发出语音卡片并触发播放（不调模型、不重跑翻唱）。"""
        try:
            path = track.get("path") or ""
            title = track.get("title") or "翻唱"
            artist = track.get("artist") or ""
            sec = float(track.get("duration") or 0.0)
            lyrics = track.get("lyrics") or ""
            label = ("🎵 %s - %s" % (title, artist)) if artist else ("🎵 %s" % title)
            self._finish_busy()
            self.append_external("assistant", label, voice_path=path,
                                 voice_sec=sec, voice_text=lyrics)
            self.append_external("assistant", "《%s》之前唱过啦，直接放给你听～" % title)
            # 若灵动岛正在运行，同步交由灵动岛歌单或语音卡片播放
            try:
                _isl = getattr(self.pet, "_island", None)
                if _isl is not None and hasattr(_isl, "play_track"):
                    _isl.play_track(track.get("id") or path)
                else:
                    # 自动播放最新一条语音卡片
                    for i in range(self.msg_layout.count() - 1, -1, -1):
                        it = self.msg_layout.itemAt(i)
                        w = it.widget() if it else None
                        if w is not None and hasattr(w, "play_voice") and getattr(w, "_voice_path", "") == path:
                            w.play_voice()
                            break
            except Exception:
                pass
            self._chat_runtime['log']("[歌单] 聊天秒播命中：《%s》(%s)" % (title, path))
        except Exception as ex:
            self._finish_busy()
            self._chat_runtime['log']("[歌单] 聊天秒播失败: %s" % ex, self._chat_runtime['logging'].WARNING)

    def _build_request_messages(self):
        # 开头永远是同一段 system（伙伴 + 人设 + 功能规则 + 长期记忆）。
        # 伙伴层和人设不变则 system 恒定 → 前缀缓存稳定。
        persona = self._chat_runtime['persona_from_cfg'](self.pet.cfg)
        sys_text = self._chat_runtime['build_system_prompt'](
            persona, self._partner_cfg(),
            app_dir=self._chat_runtime['APP_DIR'], cfg=self.pet.cfg)
        # 唱歌场景：**联网搜真实歌词**，搜到就直接用（跳过模型）
        # 搜不到才回退到"让模型写歌词"
        self._sing_lyrics = None
        self._sing_title = ""
        self._sing_query = ""
        self._cached_cover_track = None
        try:
            _last_user = next(
                (m.get("content") or "" for m in reversed(self.messages) if m.get("role") == "user"),
                "",
            )
            _hit = self._try_match_cached_cover(_last_user)
            if _hit is not None:
                self._cached_cover_track = _hit
                return [{"role": "user", "content": _last_user}]
            from petcore.voice import tts as _V
            # 只有「唱歌」意图才搜歌词走翻唱；
            # 「用语言说X」「念一下X」是说话，走普通 TTS（模型正常回复）
            if _V.is_sing_request(_last_user) and _V.is_cover_request(_last_user):
                from petcore.island import lyrics as _LY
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
                    # 曲库里已有这首歌且用户没说「重唱」→ 秒播缓存，不重跑 5 分钟翻唱
                    _hit2 = self._try_match_cached_cover(_last_user, sing_query=_q)
                    if _hit2 is not None:
                        self._cached_cover_track = _hit2
                        return [{"role": "user", "content": _last_user}]
                    self._sing_query = _q
                    _text, _name, _artist = _LY.build_sing_text(_q)
                    if _text:
                        self._sing_lyrics = _text
                        self._sing_title = ("%s - %s" % (_name, _artist)
                                            if _artist else _name)
                        # 同步把优先匹配到的歌手（如女声原唱）带给翻唱下载，避免下载到男声翻唱
                        if _artist and _artist.lower() not in _q.lower():
                            self._sing_query = "%s %s" % (_name or _q, _artist)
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
        _sys_content, _weather = self._prepare_system_and_weather(sys_text)
        msgs = [{"role": "system", "content": _sys_content}]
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
        # 动态环境块（时间/城市/天气）：追加在历史**末尾**（稳定前缀不动，易变内容殿后）
        try:
            from petcore.context_env import dynamic_env_text
            _dyn = dynamic_env_text(self.pet.cfg, weather=_weather)
            if _dyn:
                msgs.append({"role": "user", "content": _dyn})
        except Exception as ex:
            try:
                self._chat_runtime['log'](
                    "[环境] 动态块注入失败: %s: %s" % (type(ex).__name__, ex),
                    self._chat_runtime['logging'].WARNING)
            except Exception:
                pass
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

    # ---------- 打字节奏：按字数算等待，避免回复瞬间蹦出来 ----------
    #
    # 流程（方案一：在首个 chunk 之前插入等待，只发生一次）：
    #   请求发出 → _show_typing()（现有点动画继续）
    #   首 chunk 到达 → 不渲染，累计到 _pace_pending，按当前字数重算展示截止时刻
    #   截止时刻到 → 一次性把攒下的文本放进气泡
    #   之后的 chunk 正常逐字追加（流式体验不受影响）
    #
    # 截止时刻 = max(now + extra_wait_ms(已累计文本, 已耗时))：
    # 文本越长目标时长越长，截止时刻随之顺延；短回复（模型本来就慢）不会被额外拖住。
    # 配置键 typing_pace.enabled（consts.py 不在本模块写作用域，用 .get 兜底，缺失即开启）。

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
        """（重新）启动一次性计时器；Qt 不可用时直接放行，不影响聊天。

        ms <= 0（模型已超出目标时长）时就地放行，不再等一个事件循环——
        否则短回复会白闪一帧「正在想…」。收尾挂号期间例外：_on_done 正在
        栈上，同步放行会重入 _on_done，改用 0 毫秒计时器延到下一拍。
        """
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
        # 命中「她的歌单」已翻唱曲目：直接秒播，不调模型、不重跑翻唱
        if getattr(self, "_cached_cover_track", None):
            _tr = self._cached_cover_track
            self._cached_cover_track = None
            self._pace_open = True
            self._deliver_cached_cover(_tr)
            return
        # 搜到真实歌词：直接走翻唱/语音分支，不走打字节奏等待（否则会先弹一段纯文字歌词气泡）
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
        # 语音回复模式：流式阶段不建文字气泡（否则会先闪一段文字再被删）。
        # 只累积文本，收尾时直接出语音条。明确要求「唱/念」时仍保留
        # 文字气泡（那条路径本来就要语音条 + 文字）。
        if self._is_voice_reply_mode():
            self._n_chunk = getattr(self, "_n_chunk", 0) + 1
            self.current_text += text
            if self._n_chunk <= 3 or self._n_chunk % 20 == 0:
                self._chat_runtime['log'](
                    "[语音] chunk#%d len=%d 累计=%d字"
                    % (self._n_chunk, len(text or ""),
                       len(self.current_text or "")))
            self._scroll_bottom_if_follow()
            return
        # 打字节奏：等待窗口内只攒不渲染（「正在想…」继续转）。
        # _pace_hold 返回 None = 继续等；返回字符串 = 立即渲染这段（可能为空）。
        if not self._pace_open:
            _r = self._pace_hold(text)
            if _r is None:
                return
            text = _r
        if self.current_bubble is None:
            self._hide_typing()
            self.current_bubble = self._add_bubble("assistant", "")
        self.current_text += text
        self.current_bubble.set_text(self.current_text)
        self._scroll_bottom_if_follow()

    def _is_voice_reply_mode(self):
        """当前是否处于「只语音、不文字」的聊天回复模式。

        条件：顶栏开关打开（chat_voice_reply=True）且本轮不是明确
        要求唱歌/念台词（那种情况语音条和文字都要）。

        **一轮内必须稳定**：本方法在流式阶段（_on_chunk）与收尾阶段
        （_done_prepare_text）都会被调用。如果每次都去读
        `voice_cfg().chat_voice_reply`，用户在回复生成中途切换开关，
        就会前半段按语音、收尾按文字 → 气泡该建没建 / 建了又被删。

        所以轮次开始时（_start_plain_chat / send_message）就把结果
        算好存进 `_turn_voice_mode`，这里只读缓存。
        """
        cached = getattr(self, "_turn_voice_mode", None)
        if cached is not None:
            return bool(cached)
        # 兜底：没走过轮次初始化（理论上不该发生）时才实时读
        try:
            if bool(getattr(self, "_turn_is_sing", False)):
                return False
            return bool(self.pet.voice_cfg().get("chat_voice_reply"))
        except Exception:
            return False

    def _resolve_turn_voice_mode(self, is_sing):
        """轮次开始时算一次「本轮走纯语音模式吗」，供全程复用。

        与 _is_voice_reply_mode 的兜底逻辑同源，区别只是「算一次」。
        """
        if is_sing:
            return False
        try:
            return bool(self.pet.voice_cfg().get("chat_voice_reply"))
        except Exception:
            return False

    def _resolve_turn_is_sing(self, user_text):
        """轮次开始时判定「本轮是不是明确要求唱/念」。

        与 _done_prepare_text 里的判定同源（都用 pet_voice.is_sing_request），
        提前算一次，让流式阶段就能走对分支。
        """
        try:
            from petcore.voice import tts as _V
            return bool(_V.is_sing_request(user_text or ""))
        except Exception:
            return False

    def _on_done(self, full, usage):
        """一轮回复结束：分语音/文字两条收尾路径。

        流程：打字节奏挂起 → 文本预处理（剥情绪标签/判唱歌）→
        语音分支 或 文字分支（含分条）→ 收尾记账。
        """
        _turn_user = self._turn_user_text or ""
        self.pet.set_work_state("success")
        if not self.busy:
            return
        # 打字节奏：还在等待窗口内就把收尾挂起，等 _pace_open_gate 放行后再走。
        # 用 full 覆盖攒下的流式文本（full 是最终权威全文），避免重复累计。
        if not self._pace_open:
            self._pace_deferred = (full, usage)
            self._pace_hold(full or "", replace=True)
            return
        self._hide_typing()

        prepared = self._done_prepare_text(full, _turn_user)
        full = prepared["full"]
        turn_emotion = prepared["emotion"]
        is_sing = prepared["is_sing"]
        voice_reply_mode = prepared["voice_reply_mode"]

        if is_sing or voice_reply_mode:
            # 语音分支也要过去 AI 痕迹：pending 会进历史、气泡（唱/念时）、
            # 以及被 TTS 念出来。之前只有文字分支调 _done_humanize，
            # 语音模式（chat_voice_reply=True）下 AI 腔调会原样保留。
            #
            # 注意：分条对语音没意义（语音整段合成），所以只取第一条文本，
            # 保留去标记 + 填充音规整的效果。
            try:
                _vparts = self._done_humanize(full)
                if _vparts:
                    full = "".join(p[0] for p in _vparts)
            except Exception as _hz_ex:
                self._chat_runtime['log'](
                    "[拟人化] 语音分支处理失败，按原文: %s: %s"
                    % (type(_hz_ex).__name__, _hz_ex),
                    self._chat_runtime['logging'].WARNING)
            self._done_voice_branch(full, usage, _turn_user, is_sing,
                                    voice_reply_mode, turn_emotion)
            return

        parts = self._done_humanize(full)
        self._done_text_branch(full, usage, _turn_user, parts)
        self._done_tail(full, usage, _turn_user)

    def _done_prepare_text(self, full, turn_user):
        """剥情绪标签、兜底空文本、判是否唱歌、读回复形式开关。"""
        full = (full or "").strip()
        # 情绪标签：[emo:happy] 这类标记只用于合成语音，不显示给用户。
        # 在一切文本处理之前先剥掉，避免它进入气泡/历史/记忆。
        turn_emotion = ""
        try:
            from petcore.consts import split_emotion_tag as _split_emo
            full, turn_emotion = _split_emo(full)
        except Exception:
            pass
        if not full:
            full = "（这轮没有返回内容）"

        # 唱歌/念台词：语音没就绪前**不显示文字回复**，等语音条好了
        # 再一起显示（"先用语音回复，然后才是文字"）
        # 与轮次开始时的判定同源（_resolve_turn_is_sing），避免
        # 「流式阶段认为不是唱歌、收尾认为是在唱歌」的分叉。
        is_sing = self._resolve_turn_is_sing(turn_user)
        # 供 _on_chunk 判断：本轮是明确要求（唱/念）还是纯语音模式
        self._turn_is_sing = is_sing

        # 顶栏回复形式开关（语音/文字二选一）：
        #   开（chat_voice_reply=True）→ 日常回复也走语音条，不出文字气泡
        #   关 → 只出文字气泡
        # 「唱/念」等明确要求不受开关限制，永远走语音。
        #
        # 读轮次开始时算好的缓存（_turn_voice_mode），不在这里重新读配置——
        # 否则用户生成中途切开关，流式阶段按旧值、收尾按新值，两者分叉。
        voice_reply_mode = self._is_voice_reply_mode()
        return {"full": full, "emotion": turn_emotion, "is_sing": is_sing,
                "voice_reply_mode": voice_reply_mode}

    def _done_voice_branch(self, full, usage, turn_user, is_sing,
                           voice_reply_mode, turn_emotion):
        """语音分支：暂存文字，等语音条就绪后由 _on_voice_ready 收尾。"""
        self._chat_runtime['log'](
            "[语音] 进入语音分支: full=%d字 is_sing=%s mode=%s current_text=%d字"
            % (len(full), is_sing, voice_reply_mode,
               len(self.current_text or "")))
        # 暂存文字，等语音条就绪后再处理
        self._pending_voice_text = full
        self._pending_voice_user = turn_user
        self._pending_voice_usage = usage
        # 记录是「明确要求」还是「开关开的语音模式」：
        # 决定语音条就绪后要不要补文字气泡
        self._pending_voice_is_sing = is_sing
        self._turn_user_bubble = None
        self._turn_user_text = ""
        # 流式期间若已建过文字气泡，记下它（收尾时按模式决定删/留）。
        # 语音模式下 _on_chunk 不会建气泡，这里通常是 None。
        self._stream_bubble_for_sing = self.current_bubble
        self.current_bubble = None
        self.current_text = ""
        self._n_chunk = 0
        # 记下进入语音分支时的消息区长度：收尾校验只数这之后新增的气泡，
        # 否则会把历史文字气泡也算进来（日志里「语音条=2 文字气泡=3」
        # 就是口径错误，不是真残留）。
        try:
            self._voice_round_mark = self.msg_layout.count()
        except Exception:
            self._voice_round_mark = 0
        self._finish_busy()
        # 唱歌：走完整翻唱流水线（有旋律）；翻唱卡片自带「转文字」，不保留流式纯文字歌词气泡
        _q = getattr(self, "_sing_query", "") or ""
        if _q:
            if self._stream_bubble_for_sing is not None:
                try:
                    self._remove_bubble(self._stream_bubble_for_sing)
                except Exception:
                    pass
                self._stream_bubble_for_sing = None
            self._gen_voice_bubble(full, sing_query=_q)
        else:
            # 情绪标签来自模型回复（[emo:xxx]），决定 TTS 用哪套参考音频
            self._gen_voice_bubble(full, emotion=turn_emotion)

    def _done_humanize(self, full):
        """拟人化：去 AI 标记 + 填充音规整 + 分条。

        对比 Lowkey / dsh-huoren / characteristic-voice 的做法。
        返回 [(文本, 延迟秒), ...]，至少一条。
        """
        parts = [(full, 0)]
        try:
            from petcore import humanize as _HZ
            parts, info = _HZ.humanize_reply(full)
            if not parts:
                parts = [(full, 0)]
            if info.get("tells") or info.get("parts", 1) > 1:
                self._chat_runtime['log'](
                    "[拟人化] 去标记=%s 分%d条" % (info.get("tells"), len(parts)))
        except Exception as _hz_ex:
            self._chat_runtime['log']("[拟人化] 处理失败，按原文显示: %s: %s"
                % (type(_hz_ex).__name__, _hz_ex),
                self._chat_runtime['logging'].WARNING)
            parts = [(full, 0)]
        return parts

    def _done_text_branch(self, full, usage, turn_user, parts):
        """文字分支：单条直接上屏，多条先上第一条再用定时器追加。"""
        if len(parts) <= 1:
            # 单条：保持原逻辑
            if self.current_bubble is None:
                self.current_bubble = self._add_bubble("assistant", parts[0][0])
            else:
                self.current_bubble.set_text(parts[0][0])
            return
        # 多条：先显示第一条，其余用定时器逐条追加
        self._burst_parts = list(parts[1:])
        self._burst_full = full
        self._burst_usage = usage
        self._burst_user = turn_user
        if self.current_bubble is None:
            self.current_bubble = self._add_bubble("assistant", parts[0][0])
        else:
            self.current_bubble.set_text(parts[0][0])
        self._burst_next()

    def _done_tail(self, full, usage, turn_user):
        """收尾：记历史、清轮次态、更新用量、说首句、情绪动作、自省。"""
        self.messages.append({"role": "assistant", "content": full,
                              "ts": self._chat_runtime['time'].time()})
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
            self.pet._mood_action(turn_user, full)
        except Exception:
            pass
        # 自我认知：每 N 轮在后台跑一次反思（不阻塞对话）
        try:
            if hasattr(self.pet, "self_on_turn"):
                self.pet.self_on_turn()
        except Exception:
            pass

    def _burst_next(self):
        """分条发送：等延迟后追加下一条。"""
        try:
            parts = getattr(self, "_burst_parts", None)
            if not parts:
                return
            text, delay = parts[0]
            timer = getattr(self, "_burst_timer", None)
            if timer is None:
                timer = self._chat_runtime['QTimer']()
                timer.setSingleShot(True)
                self._burst_timer = timer
                timer.timeout.connect(self._burst_fire)
            timer.start(max(200, int(delay or 800)))
        except Exception as ex:
            self._chat_runtime['log']("[拟人化] 分条调度失败: %s: %s"
                % (type(ex).__name__, ex), self._chat_runtime['logging'].WARNING)
            self._burst_flush()

    def _burst_fire(self):
        """定时器到点：追加一条，还有就继续排。"""
        try:
            parts = getattr(self, "_burst_parts", None)
            if not parts:
                return
            text, _delay = parts.pop(0)
            bubble = self.current_bubble
            if bubble is not None:
                try:
                    cur = bubble.plain_text() if callable(getattr(bubble, "plain_text", None)) else ""
                except Exception:
                    cur = ""
                # 把已有文本 + 新的一条拼起来（视觉上像连发）
                bubble.set_text((cur + "\n" + text).strip())
            if parts:
                self._burst_next()
            else:
                self._burst_flush()
        except Exception as ex:
            self._chat_runtime['log']("[拟人化] 分条追加失败: %s: %s"
                % (type(ex).__name__, ex), self._chat_runtime['logging'].WARNING)
            self._burst_flush()

    def _burst_flush(self):
        """收尾：清状态、停定时器。"""
        try:
            timer = getattr(self, "_burst_timer", None)
            if timer is not None:
                try:
                    timer.stop()
                except Exception:
                    pass
            self._burst_parts = []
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
