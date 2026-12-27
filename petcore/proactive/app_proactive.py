from petcore.timeouts import PROACTIVE_TEST
# -*- coding: utf-8 -*-
"""现有PetApp领域方法；配置/窗口/运行状态仍由宿主持有。

原模块全局通过宿主引用读取，保留主题更新与测试替换入口；不反向导入宿主。
"""


class ProactiveDomain:

    # ── 冲动引擎接入 ────────────────────────────────────────────────
    # 与 care.pick_next 的七层保护是 AND 关系：这里只回答「值不值得开口」，
    # 冷却 / 每日上限 / 静默 / 连击保护仍由 pick_next 在 local_filter 里负责。

    def _pro_needs(self):
        """惰性创建冲动引擎实例（持久化在 pet 上，跨 tick 复用）。"""
        eng = getattr(self, "_pro_needs_engine", None)
        if eng is None:
            from petcore.proactive.needs_engine import NeedsEngine
            eng = NeedsEngine()
            # 从存档恢复（若之前存过）
            try:
                st = self.cfg.get("proactive_needs") or {}
                eng.restore(st)
            except Exception:
                pass
            self._pro_needs_engine = eng
        return eng

    def _pro_impulse(self, cfg):
        """推进需求并返回冲动值。返回 None 表示引擎不可用（跳过本关）。"""
        try:
            eng = self._pro_needs()
            now = self._app_runtime['time'].time()

            # 把 partner 的驱动配置写进引擎（原 partner.drives 的落点）。
            # 每次 tick 同步一次，用户改配置后立即生效。
            try:
                _pt = self.cfg.get("partner") or {}
                _dr = _pt.get("drives") if isinstance(_pt, dict) else None
                if _dr:
                    eng.set_weights(_dr)
                else:
                    # drives 已移出 partner，改从 proactive_ai.drives 取
                    _dr2 = cfg.get("drives") if isinstance(cfg, dict) else None
                    eng.set_weights(_dr2)
            except Exception:
                pass

            # 用户最近一次互动（点击/拖拽/聊天/喂食），作为「想念」的满足信号
            pet = getattr(self, "main_pet", None)
            last_interact = float(getattr(pet, "last_interact", 0) or 0)
            # 上次 tick 时记录的用户互动时间，用于判断「刚才有没有说话」
            prev = getattr(self, "_pro_needs_last_user", 0.0)
            if last_interact > prev:
                eng.on_user_spoke(now)
                self._pro_needs_last_user = last_interact

            # 她上次开口时间（走 care 的唯一事实来源）
            spoke_at = None
            try:
                if self._care is not None:
                    spoke_at = self._care.last_fire.get("chat")
            except Exception:
                pass

            # 是否安静时段：「DND 免打扰」与「她正在睡觉」性质相同，都不该开口。
            # 注意 bored / sit 不抑制——她坐着发呆时正是想找人说话的时机。
            quiet = False
            quiet_reasons = []
            try:
                if self._in_dnd():
                    quiet = True
                    quiet_reasons.append("DND 免打扰时段")
            except Exception:
                pass
            try:
                if self.is_quiet_mode():
                    quiet = True
                    quiet_reasons.append("手动安静")
            except Exception:
                pass
            try:
                if pet is not None and getattr(pet, "_idle_stage", "normal") == "sleep":
                    quiet = True
                    quiet_reasons.append("待机睡觉")
            except Exception:
                pass
            if quiet:
                try:
                    self._app_runtime['log']("[主动] 安静时段：%s" % " + ".join(quiet_reasons),
                        self._app_runtime['logging'].DEBUG)
                except Exception:
                    pass

            # 对方刚有动静：用空闲秒数是否很短来判断（< 20 秒）
            peer_active = False
            try:
                idle = self._app_runtime['PRO'].input_idle_seconds()
                peer_active = 0 < idle < 20
            except Exception:
                pass

            val = eng.tick(now=now, spoke_at=spoke_at,
                           peer_active=peer_active, quiet=quiet)
            # 存档（每次 tick 后写，轻量）
            try:
                self.cfg["proactive_needs"] = eng.snapshot()
            except Exception:
                pass
            return val
        except Exception as ex:
            self._app_runtime['log']("[主动] 冲动引擎不可用，跳过判断: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].DEBUG)
            return None

    def proactive_cfg(self):
        """读「主动搭话」配置（补齐/夹紧，旧配置也兼容）。"""
        try:
            return self._app_runtime['PRO'].normalize_cfg(self.cfg.get("proactive_ai"))
        except Exception as ex:
            self._app_runtime['log']("[主动] 读配置失败: %s: %s" % (type(ex).__name__, ex),
                self._app_runtime['logging'].WARNING)
            return self._app_runtime['PRO'].default_cfg()

    def save_proactive_cfg(self, patch=None):
        """写「主动搭话」配置（patch 为要合并的字段）。"""
        cur = self._app_runtime['copy'].deepcopy(self.proactive_cfg())
        if isinstance(patch, dict):
            cur.update(self._app_runtime['copy'].deepcopy(patch))
        if not self.save_settings_changes({"proactive_ai": self._app_runtime['PRO'].normalize_cfg(cur)}):
            return False
        return self.cfg["proactive_ai"]

    def _proactive_own_hwnds(self):
        """桌宠自己的窗口句柄集合（这些不算「用户切换窗口」）。"""
        out = []
        try:
            for w in self.pets:
                try:
                    out.append(int(w.winId()))
                except Exception:
                    pass
            for attr in ("settings_window", "chat_window", "memory_dialog"):
                w = getattr(self, attr, None)
                if w is not None:
                    try:
                        out.append(int(w.winId()))
                    except Exception:
                        pass
        except Exception:
            pass
        return tuple(out)

    def _proactive_chat_ready(self):
        """聊天 Key/地址/模型是否可用。返回 (ok, base, key, model)。"""
        try:
            base, key, model = self._chat_cfg()
        except Exception:
            return False, "", "", ""
        ok = bool((key or "").strip() and (base or "").strip()
                  and (model or "").strip())
        return ok, base, key, model

    def _proactive_cooldown_left(self, cfg):
        """冷却剩余秒数。计数以关心引擎为准（不再用 proactive 自己的）。

        引擎未初始化时退化为 0（不阻塞）。
        """
        try:
            if self._care is None:
                return 0.0
            base = max(60, int(float(cfg.get("cooldown_min") or 20) * 60))
            return self._care.cooldown_left("chat", self._app_runtime['time'].time(), base)
        except Exception:
            return 0.0

    def _proactive_tick(self):
        """定时轮询（只在工作时间段内真正工作，段外直接返回）。

        三段式：门控（_pro_tick_gate）→ 决策（_pro_tick_decide）→ 执行。
        任何一段判否都直接返回，后续段不再执行。
        """
        if hasattr(self, "tick_auto_pet_social"):
            try:
                self.tick_auto_pet_social()
            except Exception:
                pass
        cfg = self.proactive_cfg()
        if not cfg.get("enabled"):
            return
        if not self._pro_tick_gate(cfg):
            return
        if self._run_companion_bridge_tick(cfg):
            return
        if not self._pro_tick_session(cfg):
            return
        state, idle_sec, info = self._pro_tick_track(cfg)
        if state is None:
            return
        if not self._pro_tick_decide(cfg, state, info):
            return
        self._pro_tick_fire(cfg, info, idle_sec, state)

    def _run_companion_bridge_tick(self, cfg):
        """过门禁后尝试触发 CompanionProactiveBridge；命中返回 True 避免同 tick 双发。"""
        try:
            from petcore.proactive.companion_tick import run_companion_tick
            return bool(run_companion_tick(self, cfg, info=getattr(self, "_pro_last_info", None)))
        except Exception as exc:
            self._app_runtime['log']("[主动] companion_bridge 跳过: %s: %s" % (type(exc).__name__, exc),
                self._app_runtime['logging'].DEBUG)
            return False

    def _pro_tick_gate(self, cfg):
        """⓪② 门控：启动宽限 / 暂停条件 / 宠物可见（companion 桥不受工作时段限制）。

        返回 True 表示可以继续往下走。
        """
        # ⓪ 启动宽限期：刚开机不主动，避免一启动就凑上来（P0-2）
        try:
            _grace = int(cfg.get("startup_grace_min") or 0)
            if _grace > 0:
                _t0 = getattr(self, "_pro_start_ts", None)
                if _t0 is None:
                    import time as _t
                    _t0 = _t.time()
                    self._pro_start_ts = _t0
                if _t.time() - _t0 < _grace * 60:
                    return False
        except Exception:
            pass

        # ② 其他暂停条件：统一走 _care_busy（阶段⑤）
        # 但「空闲/离开」不适用——主动搭话正是要捕捉发呆状态，
        # 所以这里只取 busy 的非空闲类原因。
        try:
            _busy, _why = self._care_busy()
            if _busy and _why != "空闲/离开":
                return False
        except Exception:
            if self.chat_paused or self._in_dnd():
                return False
        pet = self.main_pet
        if pet is None or not pet.isVisible():
            return False
        return True

    def _pro_tick_session(self, cfg):
        """① 工作时间段进出处理：进段清零计时，出段作废计时。"""
        inside, _seg = self._app_runtime['PRO'].in_work_session(cfg)
        if not inside:
            if getattr(self, "_pro_inside", False):
                # 刚离开时间段：进行中的计时作废
                self._pro_inside = False
                if getattr(self, "_pro_tracker", None) is not None:
                    self._pro_tracker.reset()
                self._app_runtime['log']("[主动] 离开工作时间段，计时作废")
            return False
        if not getattr(self, "_pro_inside", False):
            # 刚进入时间段：计时清零
            self._pro_inside = True
            if getattr(self, "_pro_tracker", None) is None:
                self._pro_tracker = self._app_runtime['PRO'].StateTracker()
            else:
                self._pro_tracker.reset()
            self._app_runtime['log']("[主动] 进入工作时间段，计时清零")
        return True

    def _pro_tick_track(self, cfg):
        """③ 更新空闲追踪；④ 回来打招呼。

        返回 (state, idle_sec, info)；state 为 None 表示本轮已处理完
        （打过招呼），调用方应直接返回。
        """
        tracker = self._pro_tracker
        state, idle_sec, info = tracker.tick(
            cfg["idle_min"], cfg["away_min"], self._proactive_own_hwnds())
        self._pro_last_info = dict(info or {})

        # ④ 回来打招呼
        if (cfg.get("welcome_enabled")
                and state == self._app_runtime['PRO'].ACTIVE
                and tracker.was_away()):
            if self._pro_can_welcome(cfg):
                _, pil = self._pro_grab_fullscreen_jpg()
                self._pro_fire(cfg, info, 0, welcome=True, shot_img=pil)
                return None, 0, info

        if state != self._app_runtime['PRO'].IDLE:
            return None, idle_sec, info
        if not tracker.can_fire():
            return None, idle_sec, info      # 这次发呆已经搭过话
        return state, idle_sec, info

    def _pro_tick_decide(self, cfg, state, info):
        """⑤ 本地过滤 → 未回应静默 → 冲动引擎 → 掷骰。

        返回 True 表示「可以真的调模型了」。
        """
        from petcore.proactive.needs_engine import should_speak as _should_speak
        tracker = self._pro_tracker
        st = self._pro_state

        if not self._pro_filter(cfg, info, st):
            return False
        if not self._pro_respect_silence(cfg, st, tracker):
            return False
        if not self._pro_impulse_ok(cfg, st, tracker, _should_speak):
            return False
        if not self._pro_roll_dice(cfg, st, tracker):
            return False
        return True

    def _pro_filter(self, cfg, info, st):
        """⑤ 本地过滤（命中就不调模型）+ 计数归日。"""
        ready, base, key, model = self._proactive_chat_ready()
        st.roll_day()
        # 计数以引擎为准：把引擎的今日次数传给 local_filter
        reason = self._app_runtime['PRO'].local_filter(
            info, cfg, self._proactive_cooldown_left(cfg),
            (self._care.used_today("chat") if self._care is not None else 0),
            ready)
        if reason:
            self._app_runtime['log']("[主动] 跳过：%s" % reason)
            return False
        return True

    def _pro_respect_silence(self, cfg, st, tracker):
        """⑤.2 未回应静默：上次主动后主人一直没互动就保持安静。

        这一条独立于冷却：冷却过了也不发。它同时覆盖「防独白」——
        两者判断的是同一件事，所以不需要单独的门控。
        """
        try:
            if st.awaiting_reply(max_unanswered=None):
                # 判定「上一条被无视」：未回应就算无视一次。
                # 这里只在「从有回应变成没回应」的边界记一次，
                # 靠 last_user_act_ts 已经前移来判断是否重复记。
                _last_fire = float(getattr(st, "last_fire_ts", 0) or 0)
                _marked = float(getattr(st, "ignored_marked_for", 0) or 0)
                if _last_fire and _last_fire != _marked:
                    try:
                        st.mark_ignored("chat")
                        st.ignored_marked_for = _last_fire
                        self._app_runtime['log'](
                            "[主动] 上一条被无视（连续 %d 次）"
                            % st.ignored_count("chat"))
                    except Exception:
                        pass
                self._app_runtime['log']("[主动] 上次主动后主人未回应，保持安静")
                tracker.mark_skipped()
                return False
        except Exception:
            pass
        return True

    def _pro_impulse_ok(self, cfg, st, tracker, should_speak):
        """⑤.4 冲动引擎：决定「此刻她有多想开口」。

        与 ⑤.5 的掷骰是两个独立过滤，任一不过就不请求模型。
        注意：这里只是「软触发」，care.pick_next 的七层保护已在上一步
        （local_filter 里的 cooldown/每日上限）走过，不重复也不绕过。
        """
        impulse = self._pro_impulse(cfg)
        # P2：记下本轮冲动值，供设置页「她现在的状态」面板读取
        try:
            self._pro_last_impulse = impulse
        except Exception:
            pass
        if impulse is None:
            return True
        # 阈值现在已在 normalize_cfg 白名单里，直接从 cfg 读即可。
        # 0 表示「用 needs_engine 的默认阈值」。
        _th = None
        try:
            _raw_th = float(cfg.get("impulse_threshold") or 0.0)
            _th = _raw_th if _raw_th > 0 else None
        except Exception:
            _th = None
        if not should_speak(impulse, _th):
            self._app_runtime['log'](
                "[主动] 冲动不足（%.2f < %s），本轮不请求模型"
                % (impulse, _th if _th is not None else "默认阈值"))
            tracker.mark_skipped()   # 本次发呆不再重试
            return False
        self._app_runtime['log']("[主动] 冲动足够（%.2f），继续" % impulse)
        return True

    def _pro_roll_dice(self, cfg, st, tracker):
        """⑤.5 本地掷骰：决定这次要不要真的问模型（0 token）。

        借鉴 dsh-speak-up 的做法——先掷骰，不中直接放弃，
        避免「每次都请求、模型说 SKIP」白花 token。

        渴望度（revive-companion）：每次「考虑但放弃」就累加，
        最终概率取 max(fire_prob, desire)。憋得越久越容易开口，
        真的开口后清零。
        """
        try:
            _p = float(cfg.get("fire_prob", self._app_runtime['PRO'].DEFAULT_FIRE_PROB))
        except Exception:
            _p = self._app_runtime['PRO'].DEFAULT_FIRE_PROB
        _p = max(0.0, min(1.0, _p))
        _p_eff = st.effective_fire_prob(_p)
        # P0-1：连续被无视超过上限后降频（但不归零），避免「忙一天回来她一句不说」
        try:
            _pen = st.reply_penalty(cfg.get("max_unanswered"))
            if _pen < 1.0:
                _p_eff = max(0.0, min(1.0, _p_eff * _pen))
                self._app_runtime['log'](
                    "[主动] 未回应降频 ×%.2f → %.0f%%" % (_pen, _p_eff * 100))
        except Exception:
            pass
        if _p_eff >= 1.0:
            return True
        import random as _rnd
        _roll = _rnd.random()
        if _roll >= _p_eff:
            self._app_runtime['log'](
                "[主动] 掷骰未中（%.0f%% < %.0f%%＝基础%.0f%%/渴望%.0f%%），本轮不请求模型"
                % (_roll * 100, _p_eff * 100, _p * 100, (st.desire or 0) * 100))
            # 考虑了但放弃 → 渴望度 +1 步
            try:
                st.bump_desire()
            except Exception:
                pass
            tracker.mark_skipped()   # 本次发呆不再重试
            return False
        self._app_runtime['log'](
            "[主动] 掷骰命中（%.0f%% < %.0f%%＝基础%.0f%%/渴望%.0f%%），继续"
            % (_roll * 100, _p_eff * 100, _p * 100, (st.desire or 0) * 100))
        return True

    def _pro_tick_fire(self, cfg, info, idle_sec, state):
        """⑥ 调模型（先在主线程截全屏，发给视觉模型观察）。"""
        tracker = self._pro_tracker
        tracker.mark_fired()
        # 计数记入关心引擎（唯一事实来源）
        try:
            if self._care is not None:
                self._care.mark_fired("chat")
        except Exception as ex:
            self._app_runtime['log']("[主动] 引擎计数失败: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].DEBUG)
        _, pil = self._pro_grab_fullscreen_jpg()
        self._pro_fire(cfg, info, idle_sec, welcome=False, shot_img=pil)

    def _chat_supports_vision(self, model):
        """聊天模型是否支持看图（决定要不要走「合并成一次请求」）。

        合并能省一半时间，但只对多模态模型有效 —— 纯文本模型会直接 400，
        白等一轮超时反而更慢。所以先判能力。

        用 petcore.vision 的名字启发式（_vision_by_name）：
        它能认出 glm-4v / gpt-4o / *-vl / gemini 这类多模态命名。
        注意不能用 model_caps() —— 那个要传 /models 返回的元数据 dict，
        离线或没查过 /models 时一律返回 vision=False。

        判定不出来时返回 False（保守：走两步流程，一定能跑）。
        """
        try:
            from petcore import vision as V
            return bool(V._vision_by_name(model or ""))
        except Exception:
            return False

    def _merge_observe_into_chat(self, system, user, observe_msgs):
        """把「截图观察」的图片并进「聊天说话」的 messages，合成一次请求。

        原来两步：
          ① 视觉模型看图 → 输出一段文字观察
          ② 聊天模型读观察 → 说话
        总耗时 2-6 秒。

        合并后：直接把图片放进聊天请求，一次搞定（1-3 秒）。
        代价是聊天模型必须支持看图；不支持时会 400，调用方退回两步流程。

        返回 OpenAI 兼容的 messages（含 image_url）。
        """
        # 从 observe_msgs 里取出图片
        data_url = ""
        try:
            for m in (observe_msgs or []):
                content = m.get("content")
                if not isinstance(content, list):
                    continue
                for part in content:
                    if isinstance(part, dict) and part.get("type") == "image_url":
                        data_url = ((part.get("image_url") or {}).get("url") or "")
                        break
                if data_url:
                    break
        except Exception:
            data_url = ""
        if not data_url:
            raise ValueError("observe_msgs 里没有图片")

        # 组装：system + user(文本 + 图片)
        merged_user = [
            {"type": "text", "text": user},
            {"type": "image_url", "image_url": {"url": data_url}},
        ]
        return [
            {"role": "system", "content": system},
            {"role": "user", "content": merged_user},
        ]

    def _pro_partner(self):
        """取伙伴层配置（主动搭话用）。

        主动说话时也要知道自己是谁 —— 原来 system 里只有人设和任务规则，
        没有身份和底线。
        """
        try:
            raw = self.cfg.get("partner")
            if not raw:
                return None
            from petcore import partner as _PT
            return _PT.normalize(raw)
        except Exception:
            return None

    def _pro_core_memories(self):
        """取核心记忆（手动记忆 + ★ 核心），供主动搭话当引子。

        记忆系统里 core_items() 已经区分了 pinned：
          source != "auto"（用户手动加的）或 pinned=True（★ 核心）
        短期心事（kind="mood"）不在里面，走 block() 的另一条通道。

        返回文本列表；拿不到就返回空列表（不影响搭话）。
        """
        out = []
        try:
            mem = getattr(self, "memory", None)
            if mem is not None:
                for m in (mem.core_items() or []):
                    t = str((m or {}).get("text") or "").strip()
                    if t:
                        out.append(t)
        except Exception as ex:
            self._app_runtime['log']("[主动] 读取核心记忆失败（忽略）: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].DEBUG)
        call_ctx = self._pro_recent_call_mood()
        if call_ctx:
            out.append(call_ctx)
        return out

    def _pro_recent_call_mood(self, max_age_sec=24 * 3600):
        """读取最近 24h 语音通话情绪上下文（不反向依赖 petcore.chat）。"""
        mood = None
        st = getattr(self, "state", None)
        if isinstance(st, dict) and isinstance(st.get("last_call_mood"), dict):
            mood = st.get("last_call_mood")
        elif isinstance(getattr(self, "_last_call_mood", None), dict):
            mood = getattr(self, "_last_call_mood", None)
        if not mood:
            return ""
        try:
            ts = float(mood.get("ts") or 0.0)
            rt = getattr(self, "_app_runtime", None) or {}
            tm = rt.get("time")
            now_ts = tm.time() if tm is not None else __import__("time").time()
            if ts <= 0.0 or (now_ts - ts) > float(max_age_sec) or (now_ts - ts) < 0.0:
                return ""
        except Exception:
            return ""
        emo = str(mood.get("emotion") or "").strip()
        snip = str(mood.get("snippet") or "").strip()
        if emo and snip:
            return "最近一次语音通话中，用户语气偏%s，提到：「%s」" % (emo, snip)
        if emo:
            return "最近一次语音通话中，用户语气偏%s" % emo
        if snip:
            return "最近一次语音通话中，用户提到：「%s」" % snip
        return ""

    def _pro_can_welcome(self, cfg):
        """回来打招呼是否允许。

        注意：welcome 分支在 tick 里是**独立于 ⑤ local_filter 的**
        （它在判 IDLE 之前就走），所以这里必须自己把「Key / 每日上限 /
        冷却」再查一遍 —— 不算重复检查。

        统一用 _care 作为事实来源（与主流程一致），不再混用 st.used。
        """
        ready, _b, _k, _m = self._proactive_chat_ready()
        if not ready:
            return False
        try:
            used = (self._care.used_today("chat") if self._care is not None else 0)
        except Exception:
            used = 0
        if used >= int(cfg.get("daily_max") or 0):
            return False
        if self._proactive_cooldown_left(cfg) > 0:
            return False
        return True

    def _pro_fallback_line(self, welcome=False):
        """搭话/回来打招呼的模型请求失败时，从对应兜底池抽一句。

        兜底池同样受人设控制（由「保存人设」时批量生成并缓存），
        运行时 0 token。人设为空或该池未生成时用中性池。
        """
        try:
            from petcore import persona_lines as PL
            from petcore.consts import persona_from_cfg
            name = ("WELCOME_FALLBACK_LINES" if welcome
                    else "PROACTIVE_FALLBACK_LINES")
            lines = PL.get_pool(name, persona_from_cfg(self.cfg), self._app_runtime['APP_DIR'])
            if not lines:
                return ""
            key = "pro_fallback_" + ("welcome" if welcome else "chat")
            return self._pick_line(lines, key, pool_name=name)
        except Exception as ex:
            self._app_runtime['log']("[主动] 兜底池抽取失败: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].WARNING)
            return ""

    def _pro_grab_fullscreen_jpg(self):
        """截当前屏幕全屏，返回 (QPixmap, PIL.Image)。失败返回 (None, None)。

        只在内存里，不落盘。截图前桌宠会短暂隐藏，避免拍到宠物自己。
        """
        try:
            screen = self._screen_under_cursor()
            pix, dpr = self._grab_screen_pixmap(screen)
            if pix is None or pix.isNull():
                return None, None
            buf = self._app_runtime['QBuffer']()
            buf.open(self._app_runtime['QIODevice'].OpenModeFlag.WriteOnly)
            pix.save(buf, "PNG")
            raw = bytes(buf.data())
            buf.close()
            from PIL import Image as _PILImage
            img = _PILImage.open(self._app_runtime['io'].BytesIO(raw)).convert("RGB")
            return pix, img
        except Exception as ex:
            self._app_runtime['log']("[主动] 截屏失败: %s: %s" % (type(ex).__name__, ex),
                self._app_runtime['logging'].WARNING)
            return None, None

    def _pro_fire(self, cfg, info, idle_sec, welcome=False, shot_img=None):
        """真正调用模型（后台线程），成功后弹气泡。

        shot_img: PIL.Image（主线程截好的全屏图）。None 则不发截图。
        流程：视觉模型先「看」→ 把观察结果并进聊天消息 → 聊天模型说话。

        三段式：组装请求（_pro_fire_compose）→ 后台线程（_pro_fire_work）
        → 主线程弹气泡（_on_proactive_say，原有）。
        """
        _allow = getattr(self, "allow_proactive_attention", None)
        if callable(_allow) and not _allow("proactive_chat").allowed:
            return
        ready, base, key, model = self._proactive_chat_ready()
        if not ready:
            return
        ctx = self._pro_fire_compose(cfg, info, idle_sec, welcome, shot_img,
                                     base, key, model)
        if ctx is None:
            return
        self._pro_req_id = getattr(self, "_pro_req_id", 0) + 1
        rid = self._pro_req_id

        import threading
        threading.Thread(
            target=lambda: self._pro_fire_work(rid, ctx, welcome), daemon=True).start()

    def _pro_fire_compose(self, cfg, info, idle_sec, welcome, shot_img,
                          base, key, model):
        """组装本次请求：system/user 消息 + 截图观察消息。

        返回 dict 上下文；返回 None 表示无需请求。
        """
        st = self._pro_state
        recent = list(getattr(st, "recent", []) or [])
        # 伙伴层：主动搭话也要知道自己是谁（身份/底线/性格/声音）
        _pt = self._pro_partner()
        if welcome:
            system, user = self._app_runtime['PRO'].build_welcome_messages(
                cfg, info, recent,
                persona=self._app_runtime['persona_from_cfg'](self.cfg),
                partner=_pt)
        else:
            system, user = self._app_runtime['PRO'].build_messages(
                cfg, info, idle_sec, recent,
                persona=self._app_runtime['persona_from_cfg'](self.cfg),
                memories=self._pro_core_memories(),
                partner=_pt)

        observe_msgs = self._pro_build_observe(cfg, info, shot_img)
        timeout = PROACTIVE_TEST
        vtimeout = min(45, int((self.cfg.get("look_screen") or {})
                               .get("timeout") or 30))
        vbase, vkey, vmodel = self._pro_vision_target()
        return {
            "cfg": cfg, "info": info, "idle_sec": idle_sec, "welcome": welcome,
            "system": system, "user": user, "observe_msgs": observe_msgs,
            "base": base, "key": key, "model": model,
            "vbase": vbase, "vkey": vkey, "vmodel": vmodel,
            "timeout": timeout, "vtimeout": vtimeout,
        }

    def _pro_vision_target(self):
        """取视觉模型连接参数（base/key/model）。缺失时返回空串。"""
        _ls = self.cfg.get("look_screen") or {}
        return ((_ls.get("vision_base") or "").strip(),
                (_ls.get("vision_key") or "").strip(),
                (_ls.get("vision_model") or "").strip())

    def _pro_build_observe(self, cfg, info, shot_img):
        """截图观察消息（聊天场景/黑名单再兜底一次：微信/QQ 等不发截图）。

        _proactive_tick 的本地过滤已拦过一遍，这里是第二道闸。
        """
        if shot_img is None:
            return None
        try:
            proc_low = (info.get("proc") or "").lower()
            private_hit = self._app_runtime['PRO']._hit(
                "%s %s" % (info.get("proc") or "", info.get("title") or ""),
                cfg.get("private_words") or [])
            if private_hit or any(k in proc_low for k in
                                  ("wechat", "weixin", "qq", "telegram",
                                   "dingtalk", "feishu", "lark", "discord")):
                return None
            vbase, vkey, vmodel = self._pro_vision_target()
            if not (vbase and vkey and vmodel):
                return None
            from petcore.consts import LOOK_SCREEN_QUALITY_DEFAULT
            _ls = self.cfg.get("look_screen") or {}
            data_url = self._app_runtime['PRO'].shrink_for_vision(
                shot_img, max_side=1024,
                quality=int(_ls.get("quality") or LOOK_SCREEN_QUALITY_DEFAULT))
            return self._app_runtime['PRO'].build_observe_messages(info, data_url)
        except Exception as ex:
            self._app_runtime['log']("[主动] 组装截图观察失败: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].WARNING)
            return None

    def _pro_fire_work(self, rid, ctx, welcome):
        """后台线程主体：看图 + 说话（能合并就合并，否则两步）。"""
        text, err, user2, merged_ok = self._pro_call_model(ctx)
        if err:
            self._app_runtime['log']("[主动] 调用失败，静默放弃：%s" % err)
            self._pro_mark_fire_silent()
            return
        line = self._app_runtime['PRO'].clean_reply(text)
        if not line:
            # 判 SKIP：一个字都不发，但**照样消耗这次机会**
            # （qq-bridge 的教训：不扣的话 SKIP 会变成「再来一次」，
            #   每次检查都重新掷骰，开口频率直接失控）
            self._app_runtime['log']("[主动] 模型返回 SKIP（静默，本次机会已消耗）")
            self._pro_mark_fire_silent()
            return
        line = self._pro_fix_hallucination(ctx, line, user2)
        if not line:
            return
        if rid != getattr(self, "_pro_req_id", 0):
            return
        self.pro_active_say.emit(line, bool(welcome))

    def _pro_call_model(self, ctx):
        """一次调用完成「看 + 说」，不支持看图则退回两步。

        原来：视觉模型观察（1-3s）→ 聊天模型说话（1-3s），总 2-6s。
        现在：把图片直接放进聊天请求的 messages，一次搞定。
        只有「聊天模型支持看图」时才走合并，否则直接两步流程 ——
        不做无谓的失败尝试（纯文本模型必然 400，白等一轮超时）。

        返回 (text, err, user2, merged_ok)。
        """
        system, user = ctx["system"], ctx["user"]
        observe_msgs = ctx["observe_msgs"]
        base, key, model = ctx["base"], ctx["key"], ctx["model"]
        timeout, vtimeout = ctx["timeout"], ctx["vtimeout"]
        vbase, vkey, vmodel = ctx["vbase"], ctx["vkey"], ctx["vmodel"]

        # 幻觉检测要用的「实际发出去的 user 文本」。
        # 必须在两个分支都有定义 —— 否则合并成功时这里会 NameError。
        user2 = user
        if observe_msgs and self._chat_supports_vision(model):
            try:
                _merged = self._merge_observe_into_chat(system, user, observe_msgs)
                text, err = self._app_runtime['PRO'].call_chat(
                    base, key, model, system, user,
                    timeout=max(timeout, vtimeout), messages=_merged)
                if not err:
                    self._app_runtime['log']("[主动] 一次调用完成（看图+说话）")
                    return text, err, user2, True
                self._app_runtime['log'](
                    "[主动] 合并调用失败（%s），退回两步流程" % err)
            except Exception as ex:
                self._app_runtime['log']("[主动] 合并调用异常（%s），退回两步流程"
                    % type(ex).__name__)
        elif observe_msgs:
            self._app_runtime['log'](
                "[主动] 聊天模型 %s 不支持看图，直接走两步流程" % model)

        # 退回原来的两步：先观察，再说话
        observe_text = ""
        if observe_msgs:
            obs, oerr = self._app_runtime['PRO'].call_chat(
                vbase, vkey, vmodel, "", "",
                timeout=vtimeout, max_tokens=200,
                temperature=0.2, top_p=1.0, messages=observe_msgs)
            if obs:
                observe_text = obs.strip()
            elif oerr:
                self._app_runtime['log']("[主动] 截图观察失败（降级为无观察继续）：%s" % oerr)
        # 把观察并进聊天 user 消息
        if observe_text:
            user2 = user + "\n\n【屏幕观察】\n" + observe_text
        text, err = self._app_runtime['PRO'].call_chat(
            base, key, model, system, user2, timeout=timeout)
        return text, err, user2, False

    def _pro_fix_hallucination(self, ctx, line, user2):
        """防幻觉：书名号里的专有名词若不在观察/窗口信息里，重生成一次。"""
        base, key, model = ctx["base"], ctx["key"], ctx["model"]
        system, timeout = ctx["system"], ctx["timeout"]
        bad, words = self._app_runtime['PRO'].looks_hallucinated(line, user2)
        if not bad:
            return line
        self._app_runtime['log']("[主动] 疑似幻觉（%s），重生成一次" % "、".join(words[:3]))
        retry_hint = ("\n\n【重要】上一次你提到了"
                      + "、".join(words[:3])
                      + "，但提供的画面信息里没有这些。"
                      "不要编造作品名/歌名/游戏名，只用上面出现过的内容，"
                      "或者只描述你确实看到的部分。")
        text2, err2 = self._app_runtime['PRO'].call_chat(
            base, key, model, system, user2 + retry_hint, timeout=timeout)
        if err2:
            # 重试失败：保留原回复并中性化
            return self._app_runtime['PRO'].strip_hallucinated(line, words)
        line2 = self._app_runtime['PRO'].clean_reply(text2)
        if not line2:
            self._app_runtime['log']("[主动] 重试返回 SKIP，本次不搭话（机会已消耗）")
            self._pro_mark_fire_silent()
            return ""
        bad2, _w2 = self._app_runtime['PRO'].looks_hallucinated(line2, user2)
        if not bad2:
            return line2        # 重试干净就采用
        # 还编：把可疑书名号换成中性词
        self._app_runtime['log']("[主动] 重试仍有幻觉，已做中性化处理")
        return self._app_runtime['PRO'].strip_hallucinated(line2, _w2)

    def _pro_mark_fire_silent(self):
        """静默消耗一次机会（SKIP / 兜底池为空时用）。"""
        try:
            self._pro_state.mark_fire("")
        except Exception:
            pass

    def _dispatch_to_main(self, fn):
        """安全切回主线程执行；仅在无 Qt 宿主时同步执行，绝不跨线程回退。"""
        if not callable(fn):
            return
        rt = getattr(self, "_app_runtime", None) or {}
        qobj, qtimer = rt.get("QObject"), rt.get("QTimer")
        if qobj is None or not isinstance(self, qobj):
            fn()
            return
        try:
            if qtimer is not None:
                qtimer.singleShot(0, self, fn)
        except Exception as exc:
            rt.get("log", lambda *_: None)("[主动] 主线程派发跳过: %s" % exc, rt["logging"].DEBUG)

    def _on_chat_open(self):
        from petcore.proactive.companion_tick import sync_proactive_unread_on_chat_open
        sync_proactive_unread_on_chat_open(self)

    def _on_proactive_say(self, line, welcome, quick_options=None):
        """主线程：显示气泡（15s）+ 留痕 + 记录。"""
        pet = self.main_pet
        if pet is None:
            return
        _quiet = getattr(self, "is_quiet_mode", None)
        if callable(_quiet) and _quiet():
            return
        try:
            pet.say(line)
            pet.bubble_until = pet.t * self._app_runtime['TICK'] / 1000.0 + 15.0
            mark_fn = getattr(pet, "mark_proactive_unread", None)
            if callable(mark_fn):
                mark_fn(line)
            pet.update()
        except Exception as ex:
            self._app_runtime['log']("[主动] 显示失败: %s: %s" % (type(ex).__name__, ex),
                self._app_runtime['logging'].WARNING)
            return
        _rec = getattr(self, "record_proactive_attention", None)
        if callable(_rec):
            _rec("proactive_chat")
        st = self._pro_state
        try:
            st.roll_day()
        except Exception:
            pass
        st.mark_fire(line)
        try:
            st.mark_shown()
        except Exception:
            pass
        opts = [str(x).strip() for x in (quick_options or []) if str(x).strip()]
        self._pro_pending = {"line": line, "info": self._pro_last_info,
                             "ts": self._app_runtime['time'].time(), "welcome": welcome,
                             "quick_options": opts}
        # 写入聊天（与「看看屏幕」一致：聊天窗口开着就实时追加，否则写文件）
        try:
            label = "[主动打招呼]" if welcome else "[主动搭话]"
            pairs = [("user", label), ("assistant", line)]
            cw = self.chat_window
            if cw is not None:
                for role, content in pairs:
                    cw.append_external(role, content)
            else:
                self._append_pairs_to_chat_file(pairs)
        except Exception as ex:
            self._app_runtime['log']("[主动] 写聊天失败: %s: %s" % (type(ex).__name__, ex),
                self._app_runtime['logging'].WARNING)
        self._maybe_speak_proactive(line)
        self._app_runtime['log']("[主动] %s -> %s（今日第 %d 次）"
            % ("打招呼" if welcome else "搭话", line[:30], st.used))

    def _maybe_speak_proactive(self, line):
        """主动搭话/打招呼显示后顺口轻声朗读（严格受免打扰/自动播/翻唱互斥保护）。"""
        if not line or self._app_runtime.get("TEST_MODE"):
            return
        try:
            in_dnd = getattr(self, "_in_dnd", None)
            if callable(in_dnd) and in_dnd():
                return
            vcfg = self.voice_cfg()
            if not (vcfg.get("enabled") and vcfg.get("chat_voice_autoplay", True)):
                return
            cw = getattr(self, "chat_window", None) or getattr(self, "chat_win", None)
            if cw is not None and getattr(cw, "_cover_session_id", None):
                return
            self.speak_voice(line)
        except Exception as ex:
            self._app_runtime['log']("[主动] 语音轻播报跳过: %s" % ex,
                                     self._app_runtime['logging'].DEBUG)

    def _on_user_chat_replied(self):
        """用户在聊天框发消息或点快捷回复：解锁未回应刹车。"""
        try:
            self._pro_state.mark_clicked()
        except Exception:
            pass
        try:
            from petcore.proactive.companion_tick import notify_companion_reaction
            notify_companion_reaction(self, True)
        except Exception:
            pass

    def _on_proactive_clicked(self):
        """用户点了主动搭话气泡/留痕：消痕、进聊天页并带入短选项。"""
        from petcore.proactive.companion_tick import handle_proactive_clicked
        return handle_proactive_clicked(self)
