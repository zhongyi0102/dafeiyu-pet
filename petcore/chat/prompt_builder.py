# -*- coding: utf-8 -*-
"""prompt_builder.py — System Prompt、上下文/天气注入、历史裁剪与多模态消息组装（零 Qt，从 chat/requests.py 拆出）。"""
import time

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

def _apply_voice_emotion_hint(self, msgs):
    """每轮仅消费一次语音语气提示与静默看屏图像，只注入发给模型的末尾用户消息（不污染 system 与气泡）。"""
    hint = (getattr(self, "_pending_voice_emotion_hint", "") or "").strip()
    if hasattr(self, "_pending_voice_emotion_hint"):
        self._pending_voice_emotion_hint = ""
    screen_paths = list(getattr(self, "_pending_call_screen_images", None) or [])
    if hasattr(self, "_pending_call_screen_images"):
        self._pending_call_screen_images = []
    if not hint and not screen_paths:
        return
    for i in range(len(msgs) - 1, -1, -1):
        if msgs[i].get("role") != "user":
            continue
        base = msgs[i].get("content") or ""
        if hint and isinstance(base, str):
            base = (base + "\n" + hint) if base else hint
            msgs[i]["content"] = base
        if screen_paths:
            parts = (
                list(msgs[i]["content"])
                if isinstance(msgs[i].get("content"), list)
                else [{"type": "text", "text": str(msgs[i].get("content") or "")}]
            )
            try:
                from petcore import image_b64
                for p in screen_paths:
                    try:
                        url, _mime = image_b64.to_data_url(p)
                        if url:
                            parts.append({"type": "image_url", "image_url": {"url": url}})
                    except Exception:
                        continue
            except Exception:
                pass
            if len(parts) > 1:
                msgs[i]["content"] = parts
        return


def _build_request_messages(self):
    # 开头固定 system（伙伴+人设+规则+记忆）保持前缀缓存稳定
    persona = self._chat_runtime['persona_from_cfg'](self.pet.cfg)
    sys_text = self._chat_runtime['build_system_prompt'](
        persona, self._partner_cfg(),
        app_dir=self._chat_runtime['APP_DIR'], cfg=self.pet.cfg)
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
    _apply_voice_emotion_hint(self, msgs)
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

