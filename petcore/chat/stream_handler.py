# -*- coding: utf-8 -*-
"""stream_handler.py — 聊天流式回复、情绪/语气分流、分句播报与连发缓冲（从 chat/requests.py 拆出）。"""

def _live_bridge(self):
    try:
        return getattr(getattr(self.pet, "_voice_coordinator", None), "live_bridge", None)
    except Exception:
        return None


def _ensure_live_synth_worker(self, turn_id):
    """按 turn_id 获取或创建本轮串行后台合成队列。"""
    worker = getattr(self, "_live_synth_worker", None)
    if worker is not None and getattr(worker, "turn_id", None) == turn_id:
        return worker
    lb = _live_bridge(self)
    if lb is None or turn_id is None:
        return None
    import os
    from petcore.voice.live_playback import LiveTurnSynthWorker, stream_fish_to_player

    def _clean(sent):
        try:
            from petcore.vision.screen_hud import extract_hud_regions
            sent, _ = extract_hud_regions(sent)
        except Exception:
            pass
        return (sent or "").strip()

    def _synth(sent):
        cfg = self.pet.voice_cfg()
        if not cfg.get("enabled"):
            return None, "disabled"
        sent = _clean(sent)
        return (self.pet._voice_coordinator.voice.synthesize(cfg, sent, emotion="")
                if sent else (None, "empty"))

    def _stream(sent, stop):
        cfg = self.pet.voice_cfg()
        if (os.environ.get("DFY_TEST_MODE") == "1" or not cfg.get("enabled")
                or cfg.get("engine") != "fish" or not cfg.get("chat_voice_autoplay", True)):
            return None, "", False
        sent = _clean(sent)
        if not sent:
            return None, "empty", False
        getter = getattr(getattr(self.pet, "_voice_coordinator", None), "_get_live_player", None)
        player = getter() if callable(getter) else None
        return stream_fish_to_player(cfg, sent, player, stop) if player is not None else (None, "", False)

    worker = LiveTurnSynthWorker(
        turn_id, lb, _synth, stream_synth_fn=_stream, stream_first_only=True,
    )
    self._live_synth_worker = worker
    return worker


def _live_synth_async(self, turn_id, sentences):
    try:
        worker = _ensure_live_synth_worker(self, turn_id)
        if worker is not None:
            worker.enqueue(list(sentences or []))
    except Exception:
        pass


def _live_finish_async(self, turn_id):
    try:
        lb = _live_bridge(self)
        if lb is None or turn_id is None:
            return
        tail = lb.finish_turn(turn_id) or []
        worker = getattr(self, "_live_synth_worker", None)
        if tail and self._is_voice_reply_mode() and not getattr(self, "_turn_is_sing", False):
            worker = _ensure_live_synth_worker(self, turn_id)
        if worker is not None and getattr(worker, "turn_id", None) == turn_id:
            worker.finish(tail if (self._is_voice_reply_mode() and not getattr(self, "_turn_is_sing", False)) else [])
    except Exception:
        pass


def _sync_call_overlay_subtitle(self):
    ov = getattr(self, "call_overlay", None)
    if ov is not None and callable(getattr(ov, "set_assistant_subtitle", None)):
        try:
            if ov.isVisible():
                txt = self.current_text
                try:
                    from petcore.vision.screen_hud import extract_hud_regions
                    txt, _ = extract_hud_regions(txt)
                except Exception:
                    pass
                ov.set_assistant_subtitle(txt)
        except Exception:
            pass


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
        _sync_call_overlay_subtitle(self)
        # live 桥接：喂入分句器（首句到达即取消 1.2s 思考垫词），所有就绪句连续按序异步合成
        try:
            _lb = _live_bridge(self)
            _tid = getattr(self, "_live_turn_id", None)
            if _lb is not None and _tid is not None:
                _sents = _lb.on_stream_chunk(_tid, text)
                if _sents:
                    _syn = getattr(self, "_live_synth_async", None)
                    if callable(_syn):
                        _syn(_tid, _sents)
                    else:
                        _live_synth_async(self, _tid, _sents)
        except Exception:
            pass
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
    _sync_call_overlay_subtitle(self)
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
    # live 桥接：本轮即将收尾 → flush 剩余句 + 取消垫词定时器（防御，绝不影响文字路径）
    try:
        _fin = getattr(self, "_live_finish_async", None)
        if callable(_fin):
            _fin(getattr(self, "_live_turn_id", None))
        else:
            _live_finish_async(self, getattr(self, "_live_turn_id", None))
    except Exception:
        pass
    # 打字节奏：语音回复/通话快路径跳过打字等待窗，立即进入语音合成。
    _voice_fast = (
        self._is_voice_reply_mode()
        or bool(getattr(getattr(self, "call_engine", None), "active", False))
    )
    if not self._pace_open:
        if _voice_fast:
            if hasattr(self, "_pace_reset"):
                self._pace_reset()
            else:
                self._pace_open = True
                self._pace_deferred = None
        else:
            self._pace_deferred = (full, usage)
            self._pace_hold(full or "", replace=True)
            return
    self._hide_typing()

    prepared = self._done_prepare_text(full, _turn_user)
    full = prepared["full"]
    turn_emotion = prepared["emotion"]
    is_sing = prepared["is_sing"]
    voice_reply_mode = prepared["voice_reply_mode"]
    hud_regions = prepared.get("hud_regions") or []
    if hud_regions:
        from petcore.chat.voice_call_helpers import show_screen_hud_regions
        show_screen_hud_regions(self, hud_regions, duration_ms=3500)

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


def _emit_agent_prefix(self, prefix: str):
    if not prefix:
        return
    self._add_bubble("assistant", prefix)
    self.messages.append({
        "role": "assistant", "content": prefix,
        "ts": self._chat_runtime['time'].time(),
    })
    self.save_history()


def _agent_handle_read_aloud(self, action: dict, usage: dict):
    read_text = (action.get("text") or "").strip()
    emotion = (action.get("emotion") or "").strip()
    instruct = (action.get("instruct") or "").strip()
    raw_sp = action.get("speed")
    speed = float(raw_sp) if (raw_sp is not None and float(raw_sp or 0) > 0) else None
    segments = action.get("segments") or None
    prefix = (action.get("reply_prefix") or "").strip()
    if not read_text:
        self._finish_busy()
        return
    self._chat_runtime['log'](
        "[Agent] 命中原样朗读 read_aloud: len=%d emotion=%r speed=%s instruct=%r prefix=%d字"
        % (len(read_text), emotion, speed, instruct[:24], len(prefix)))
    _emit_agent_prefix(self, prefix)
    self._pending_voice_text = read_text
    self._pending_voice_user = self._turn_user_text or ""
    self._pending_voice_usage = usage
    self._pending_voice_is_sing = False
    self._turn_is_sing = False
    self._turn_voice_mode = True
    self._turn_user_bubble = None
    self._turn_user_text = ""
    self._stream_bubble_for_sing = self.current_bubble
    self.current_bubble = None
    self.current_text = ""
    self._n_chunk = 0
    try:
        self._voice_round_mark = self.msg_layout.count()
    except Exception:
        self._voice_round_mark = 0
    self._finish_busy()
    try:
        self._gen_voice_bubble(
            read_text, emotion=emotion, instruct=instruct,
            speed=speed, segments=segments)
    except TypeError:
        self._gen_voice_bubble(read_text, emotion=emotion)


def _agent_handle_reminder(self, action: dict, reply_text: str):
    expr = (action.get("text") or "").strip()
    prefix = (action.get("reply_prefix") or "").strip()
    ok = False
    try:
        ok = bool(self.pet.handle_remind_chat(expr))
        if not ok and expr and not expr.startswith("提醒我"):
            ok = bool(self.pet.handle_remind_chat("提醒我" + expr))
    except Exception as ex:
        self._chat_runtime['log']("[Agent] set_reminder 失败: %s" % ex,
                                  self._chat_runtime['logging'].WARNING)
    if ok:
        self._add_notice("⏰ 已设置提醒")
        _emit_agent_prefix(self, prefix or "好哒，记下啦，到点提醒你～")
    else:
        _emit_agent_prefix(self, prefix or reply_text or "没听清具体时间呢，可以说比如「30分钟后提醒我喝水」～")
    self._finish_busy()


def _agent_handle_memory(self, action: dict):
    fact = (action.get("text") or "").strip()
    prefix = (action.get("reply_prefix") or "").strip()
    if fact:
        try:
            self.pet.memory.add(fact, cfg=self.pet.cfg)
            self._add_notice("✅ 已记住：" + fact)
        except Exception as ex:
            self._chat_runtime['log']("[Agent] save_memory 失败: %s" % ex,
                                      self._chat_runtime['logging'].WARNING)
    _emit_agent_prefix(self, prefix or "记住啦～")
    self._finish_busy()


def _agent_handle_sing(self, action: dict, usage: dict):
    song = (action.get("text") or "").strip()
    prefix = (action.get("reply_prefix") or "").strip()
    if not song:
        self._finish_busy()
        return
    _emit_agent_prefix(self, prefix)
    track = None
    try:
        track = self._try_match_cached_cover(song, song)
    except Exception:
        track = None
    if track:
        self._deliver_cached_cover(track)
        return
    self._pending_voice_text = song
    self._pending_voice_user = self._turn_user_text or ""
    self._pending_voice_usage = usage
    self._pending_voice_is_sing = True
    self._turn_is_sing = True
    self._turn_voice_mode = False
    self._turn_user_bubble = None
    self._turn_user_text = ""
    self._stream_bubble_for_sing = self.current_bubble
    self.current_bubble = None
    self.current_text = ""
    self._n_chunk = 0
    self._finish_busy()
    self._gen_voice_bubble(song, sing_query=song)


def _agent_handle_vision(self, action: dict):
    v_act = (action.get("text") or "").strip()
    target = (action.get("target") or "").strip()
    self._finish_busy()
    if v_act and hasattr(self, "_run_vision_tool_async"):
        self._run_vision_tool_async(v_act, target)


def _on_agent_action(self, reply_text, action, usage):
    """统一分发 pydantic-ai 意图大脑返回的工具行动。"""
    kind = (action or {}).get("kind") or ""
    if kind not in ("read_aloud", "set_reminder", "save_memory", "sing_song", "vision_tool"):
        self._on_done(reply_text or "", usage)
        return
    self.pet.set_work_state("success")
    if not self.busy:
        return
    self._pace_open = True
    self._pace_deferred = None
    self._hide_typing()
    if kind == "read_aloud":
        _agent_handle_read_aloud(self, action, usage)
    elif kind == "set_reminder":
        _agent_handle_reminder(self, action, reply_text or "")
    elif kind == "save_memory":
        _agent_handle_memory(self, action)
    elif kind == "sing_song":
        _agent_handle_sing(self, action, usage)
    elif kind == "vision_tool":
        _agent_handle_vision(self, action)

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
    hud_regions = []
    try:
        from petcore.vision.screen_hud import extract_hud_regions
        full, hud_regions = extract_hud_regions(full)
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
            "voice_reply_mode": voice_reply_mode, "hud_regions": hud_regions}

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
    # 情绪反馈
    try:
        self.pet._mood_action(turn_user, full)
    except Exception:
        pass
    try:
        if hasattr(self.pet, "self_on_turn"):
            self.pet.self_on_turn()
        from petcore.dialogue.runtime_hooks import on_turn_completed_async
        on_turn_completed_async(
            self._chat_runtime.get("APP_DIR", ""), str(getattr(self, "cur_sid", "") or "default"),
            turn_user or "", full or "",
        )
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

