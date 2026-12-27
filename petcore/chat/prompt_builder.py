# -*- coding: utf-8 -*-
"""prompt_builder.py — System Prompt、上下文/天气注入、历史裁剪与多模态消息组装（零 Qt，从 chat/requests.py 拆出）。"""
import threading
import time

from petcore.chat.chat_ops import filter_messages_for_llm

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

def _read_cached_weather(self):
    """只读本地已有天气快照缓存（不阻塞发起默认城市网络请求）。"""
    try:
        state = getattr(self.pet, "state", None)
        if state is not None:
            w = state.data("weather") or {}
            return w.get("snapshot")
    except Exception:
        pass
    return None


def _prepare_v2_runtime(self, timeout_sec=None):
    """V2 路径：只拉取动态记忆块并读取已有天气缓存，不改写静态 system 前缀，不发起默认城市天气盲注。"""
    from concurrent.futures import ThreadPoolExecutor
    from petcore.timeouts import PROBE_TCP

    wait_sec = PROBE_TCP if timeout_sec is None else timeout_sec
    query = self._current_user_query()
    sem_cfg = self._cfg_with_semantic()
    digest = self._digest_text()
    weather = _read_cached_weather(self)

    ex = ThreadPoolExecutor(max_workers=1)
    try:
        f_mem = ex.submit(
            self.pet.memory.block,
            query=query, cfg=sem_cfg, digest_text=digest)
        try:
            mem_block = f_mem.result(timeout=wait_sec) or ""
        except Exception:
            self._chat_runtime['log'](
                "[记忆] 语义检索超时或异常（>%.1fs），回退本地关键词匹配" % wait_sec,
                self._chat_runtime['logging'].WARNING)
            mem_block = self.pet.memory.block(
                query=query, cfg=None, digest_text=digest) or ""
    finally:
        ex.shutdown(wait=False)
    self._v2_runtime_memory = mem_block.strip()
    return weather


def _prepare_system_and_weather(self, sys_text, timeout_sec=None):
    """并行拉取语义记忆与过期天气（带短超时熔断），保留旧接口 100% 兼容。"""
    from concurrent.futures import ThreadPoolExecutor
    from petcore.timeouts import PROBE_TCP

    wait_sec = PROBE_TCP if timeout_sec is None else timeout_sec
    query = self._current_user_query()
    sem_cfg = self._cfg_with_semantic()
    digest = self._digest_text()

    weather = _read_cached_weather(self)
    need_weather = False
    svc = None
    city = ""
    try:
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

    # 发消息零阻塞：天气只读内存缓存，若过期则在 daemon 后台静默刷新，绝不阻塞当前回复
    if need_weather and svc is not None and city:
        def _bg_refresh_weather(_svc=svc, _city=city):
            try:
                _svc.refresh_blocking(_city, timeout=5.0)
            except Exception:
                pass
        threading.Thread(target=_bg_refresh_weather, daemon=True, name="dfy-weather-bg").start()

    ex = ThreadPoolExecutor(max_workers=1)
    try:
        f_sys = ex.submit(
            self.pet.memory.system_content,
            sys_text, query=query, cfg=sem_cfg, digest_text=digest)
        try:
            sys_content = f_sys.result(timeout=wait_sec)
        except Exception:
            self._chat_runtime['log'](
                "[记忆] 语义检索超时或异常（>%.1fs），回退本地关键词匹配" % wait_sec,
                self._chat_runtime['logging'].WARNING)
            sys_content = self.pet.memory.system_content(
                sys_text, query=query, cfg=None, digest_text=digest)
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

def _persona_anchor_app_dir(self):
    try:
        rt = getattr(self, "_chat_runtime", None)
        if isinstance(rt, dict) and rt.get("APP_DIR"):
            return str(rt["APP_DIR"])
        pet_rt = getattr(getattr(self, "pet", None), "_app_runtime", None)
        if isinstance(pet_rt, dict) and pet_rt.get("APP_DIR"):
            return str(pet_rt["APP_DIR"])
        from petcore.consts import APP_DIR
        return str(APP_DIR)
    except Exception:
        return ""


def _append_persona_drift_anchor(self, msgs):
    """长对话或存在近期微调时，仅在最后一条 user 消息末尾追加口吻锚点（绝不改 msgs[0]）。"""
    try:
        if not msgs:
            return
        turns = sum(
            1 for m in msgs
            if isinstance(m, dict) and m.get("role") in ("user", "assistant")
        )
        recent = ""
        try:
            from petcore.memory.persona_evolution import PersonaEvolutionStore
            app_dir = _persona_anchor_app_dir(self)
            if app_dir:
                ctx = PersonaEvolutionStore(app_dir).format_runtime_context(limit=4) or ""
                bullets = [
                    ln.strip().lstrip("- ").strip()
                    for ln in ctx.splitlines()
                    if ln.strip() and not ln.strip().endswith(("：", ":"))
                ]
                recent = "；".join(bullets)[:80]
        except Exception:
            recent = ""
        idx = -1
        for i in range(len(msgs) - 1, -1, -1):
            if isinstance(msgs[i], dict) and msgs[i].get("role") == "user":
                idx = i
                break
        if idx < 0:
            return
        content = msgs[idx].get("content")
        user_plain = (
            " ".join(str(p.get("text") or "") for p in content if isinstance(p, dict) and p.get("type") == "text")
            if isinstance(content, list) else str(content or "")
        )
        empathy, warmth = "", ""
        try:
            from petcore.dialogue.empathy_bridge import (
                build_cross_session_warmth,
                build_empathy_guidance,
            )
            empathy = build_empathy_guidance(user_plain)
            warmth = build_cross_session_warmth(
                getattr(self, "sessions", None),
                getattr(self, "current_id", ""),
                current_msg_count=turns,
            )
        except Exception:
            empathy, warmth = "", ""

        if turns < 6 and not recent and not empathy and not warmth:
            return

        bits = ["保持你的短句口语与性格，别变AI客服腔"]
        if recent:
            bits.append("近期微调：" + recent)
        if empathy:
            bits.append(empathy)
        if warmth:
            bits.append(warmth)
        anchor = "\n[口吻锚点：" + "；".join(bits) + "]"

        if isinstance(content, list):
            if any(isinstance(p, dict) and "[口吻锚点：" in str(p.get("text") or "") for p in content):
                return
            for part in reversed(content):
                if isinstance(part, dict) and part.get("type") == "text":
                    part["text"] = (str(part.get("text") or "") + anchor)
                    return
            content.append({"type": "text", "text": anchor.lstrip("\n")})
            return
        if isinstance(content, str):
            if "[口吻锚点：" in content:
                return
            msgs[idx]["content"] = content + anchor
    except Exception:
        return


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


def _collect_v2_runtime_context(self, weather):
    """汇总 V2 末尾 `<runtime_context>`（环境/缓存天气/动态记忆/有效事实/ESM/风格提示）。"""
    from petcore.dialogue.context_builder import build_runtime_context

    env_text = ""
    try:
        from petcore.context_env import dynamic_env_text
        env_text = dynamic_env_text(self.pet.cfg, weather=weather) or ""
    except Exception as ex:
        try:
            self._chat_runtime['log'](
                "[环境] 动态块注入失败: %s: %s" % (type(ex).__name__, ex),
                self._chat_runtime['logging'].WARNING)
        except Exception:
            pass
    mem_text = getattr(self, "_v2_runtime_memory", "") or ""
    facts_text = ""
    esm_tag = ""
    style_hint = ""
    intent_hint = ""
    mind_state_tag = ""
    try:
        from petcore.dialogue.runtime_hooks import build_turn_runtime_context
        _app_dir = self._chat_runtime.get("APP_DIR", "")
        _sid = str(getattr(self, "cur_sid", "") or "default")
        _q = self._current_user_query() if hasattr(self, "_current_user_query") else ""
        _eng = getattr(self, "call_engine", None)
        _mode = "voice" if getattr(_eng, "active", False) else "text"
        _rt = build_turn_runtime_context(_app_dir, _sid, _q, mode=_mode)
        facts_text = _rt.get("facts_text") or ""
        esm_tag = _rt.get("esm_tag") or ""
        mind_state_tag = _rt.get("mind_state_tag") or ""
        style_hint = _rt.get("style_hint") or ""
        intent_hint = _rt.get("intent_hint") or ""
        _spine = _rt.get("topic_spine") or ""
        if _spine:
            env_text = ("\n".join(x for x in (env_text, _spine) if x)).strip()
    except Exception:
        pass
    try:
        recall_fn = getattr(self, "_get_v2_active_facts_text", None)
        if callable(recall_fn):
            facts_text = recall_fn() or facts_text
    except Exception:
        pass
    try:
        esm_fn = getattr(self, "_get_v2_esm_tag", None)
        if callable(esm_fn):
            esm_tag = esm_fn() or esm_tag
    except Exception:
        pass
    try:
        style_fn = getattr(self, "_get_v2_style_hint", None)
        if callable(style_fn):
            style_hint = style_fn() or style_hint
    except Exception:
        pass
    try:
        mind_fn = getattr(self, "_get_v2_mind_state_tag", None)
        if callable(mind_fn):
            mind_state_tag = mind_fn() or mind_state_tag
    except Exception:
        pass
    return build_runtime_context(
        env_text=env_text,
        memory_text=mem_text,
        facts_text=facts_text,
        esm_tag=esm_tag,
        style_hint=style_hint,
        intent_hint=intent_hint,
        mind_state_tag=mind_state_tag,
    )


def _trim_history_window(self):
    """按配置截取当前会话历史窗口（偶数对齐，不拆开问答对）。"""
    try:
        limit = int(self.pet.cfg.get(
            "history_msg_limit",
            self._chat_runtime['HISTORY_MSG_LIMIT'],
        ) or self._chat_runtime['HISTORY_MSG_LIMIT'])
    except Exception:
        limit = self._chat_runtime['HISTORY_MSG_LIMIT']
    limit = max(self._chat_runtime['HISTORY_MSG_MIN'],
                min(self._chat_runtime['HISTORY_MSG_MAX'], limit))
    cut = getattr(self, "_regen_history_cut", None)
    base_msgs = self.messages[:cut] if isinstance(cut, int) and cut >= 0 else self.messages
    hist, has_break = filter_messages_for_llm(base_msgs)
    self._context_break_active = has_break
    if has_break:
        return hist
    hist = base_msgs[self.summarized_upto:]
    if len(hist) > limit:
        keep = limit if limit % 2 == 0 else limit - 1
        keep = max(self._chat_runtime['HISTORY_MSG_MIN'], keep)
        hist = hist[-keep:]
    return hist


def _prepare_sing_or_cover(self, sys_text):
    """处理点歌/翻唱秒播与歌词检索；命中缓存曲库时返回短消息列表，否则返回 (None, sys_text)。"""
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
            return [{"role": "user", "content": _last_user}], sys_text
        from petcore.voice import tts as _V
        if _V.is_sing_request(_last_user) and _V.is_cover_request(_last_user):
            from petcore.island import lyrics as _LY
            _q = _V.strip_actions(_last_user)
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
                _hit2 = self._try_match_cached_cover(_last_user, sing_query=_q)
                if _hit2 is not None:
                    self._cached_cover_track = _hit2
                    return [{"role": "user", "content": _last_user}], sys_text
                self._sing_query = _q
                _text, _name, _artist = _LY.build_sing_text(_q)
                if _text:
                    self._sing_lyrics = _text
                    self._sing_title = ("%s - %s" % (_name, _artist)
                                        if _artist else _name)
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
    return None, sys_text


def _build_request_messages(self):
    # 开头固定 system（伙伴+人设+规则）保持前缀缓存稳定
    persona = self._chat_runtime['persona_from_cfg'](self.pet.cfg)
    sys_text = self._chat_runtime['build_system_prompt'](
        persona, self._partner_cfg(),
        app_dir=self._chat_runtime['APP_DIR'], cfg=self.pet.cfg)
    early, sys_text = _prepare_sing_or_cover(self, sys_text)
    if early is not None:
        return early

    from petcore.dialogue.context_builder import assemble_messages, is_v2_context_enabled

    hist = _trim_history_window(self)
    context_break_active = bool(getattr(self, "_context_break_active", False))
    summary_for_llm = "" if context_break_active else (self.summary or "")
    if is_v2_context_enabled():
        self._v2_runtime_memory = ""
        if hasattr(getattr(self.pet, "memory", None), "block"):
            _sys_content = sys_text
            _weather = _prepare_v2_runtime(self)
        else:
            _sys_content, _weather = self._prepare_system_and_weather(sys_text)
        msgs = assemble_messages(
            static_system=_sys_content,
            history=hist,
            summary=summary_for_llm,
            runtime_context="",
        )
        _apply_voice_emotion_hint(self, msgs)
        rt_ctx = _collect_v2_runtime_context(self, _weather)
        if rt_ctx:
            msgs.append({"role": "user", "content": rt_ctx})
        _append_persona_drift_anchor(self, msgs)
        return msgs

    _sys_content, _weather = self._prepare_system_and_weather(sys_text)

    msgs = [{"role": "system", "content": _sys_content}]
    if summary_for_llm:
        msgs.append({"role": "system",
                     "content": "以下是你和用户更早的聊天摘要（原始记录保留在本地，不再重复发送）：\n" + self.summary})
    for m in hist:
        msgs.append({"role": m["role"], "content": m["content"]})
    _apply_voice_emotion_hint(self, msgs)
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
    _append_persona_drift_anchor(self, msgs)
    # 交互卡意图按需动态注入（置于尾部，绝不改动 system 静态前缀）
    try:
        from petcore.cards.schema import build_card_protocol_hint, detect_card_intent
        last_user = ""
        for m in reversed(msgs):
            if isinstance(m, dict) and m.get("role") == "user":
                c = m.get("content", "")
                last_user = c if isinstance(c, str) else ""
                break
        card_intent = detect_card_intent(last_user)
        if card_intent:
            hint = build_card_protocol_hint(card_intent)
            if hint:
                msgs.append({"role": "system", "content": hint})
    except Exception:
        pass
    return msgs

