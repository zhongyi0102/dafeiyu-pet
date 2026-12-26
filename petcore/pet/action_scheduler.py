# -*- coding: utf-8 -*-
"""现有动作职责，保持宿主状态、调用入口及原动画行为。"""


class ActionScheduler:

    def _category_weights(self):
        raw = self.app.cfg.get("animation_weights")
        out = dict(self._pet_runtime['ACTION_CATEGORY_WEIGHTS'])
        if isinstance(raw, dict):
            for k in out:
                v = raw.get(k)
                if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0:
                    out[k] = float(v)
        # 若加载了自定义动作包，给 custom 分类默认权重使其自然参与待机轮播
        if "custom" not in out:
            if any((s or {}).get("custom") for s in self._pet_runtime['ACTIONS'].values()):
                out["custom"] = 1.2
        return out

    def _tier_weights(self):
        raw = self.app.cfg.get("animation_tiers")
        out = dict(self._pet_runtime['ANIMATION_TIERS_DEFAULT'])
        if isinstance(raw, dict):
            for k in out:
                v = raw.get(k)
                if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0:
                    out[k] = float(v)
        total = sum(out.values())
        if total <= 0:
            out = dict(self._pet_runtime['ANIMATION_TIERS_DEFAULT'])
            total = sum(out.values())
        return {k: v / total for k, v in out.items()}

    def _now_s(self):
        return self.t * self._pet_runtime['TICK'] / 1000.0

    def _tier_of(self, name):
        spec = self._pet_runtime['ACTIONS'].get(name) or {}
        tier = spec.get("tier") or "small"
        return tier if tier in self._pet_runtime['VALID_TIERS'] else "small"

    def _cooldown_of(self, name):
        spec = self._pet_runtime['ACTIONS'].get(name) or {}
        v = spec.get("cooldown")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return max(0.0, float(v))
        return self._pet_runtime['TIER_COOLDOWN'].get(self._tier_of(name), 0.0)

    def _action_ready(self, name, now):
        """冷却是否已过（同动作冷却 + tier 全局间隔）。"""
        cd = self._cooldown_of(name)
        if cd > 0:
            last = self._action_last.get(name)
            if last is not None and now - last < cd:
                return False
        tier = self._tier_of(name)
        gap = self._pet_runtime['TIER_GLOBAL_GAP'].get(tier, 0.0)
        if gap > 0:
            last_t = self._tier_last.get(tier)
            if last_t is not None and now - last_t < gap:
                return False
        return True

    def _time_weight(self, name):
        """时段只提高权重，不强制。"""
        spec = self._pet_runtime['ACTIONS'].get(name) or {}
        tod = spec.get("time_of_day") or "any"
        if tod == "any":
            return 1.0
        return 2.2 if self._pet_runtime['time_matches'](tod) else 1.0

    def _context_action_weight(self, name):
        """情境动作联动加权：播歌→音乐/跳舞、写代码→敲键盘、深夜→犯困睡觉。"""
        try:
            from petcore import custom_actions as _CA
            mul = 1.0
            # 1) 灵动岛「歌单」正在播歌 → 音乐/跳舞类大幅加权
            isl = getattr(self.app, "_island", None)
            mp = getattr(getattr(isl, "window", None), "music_page", None)
            music_playing = bool(mp is not None and getattr(mp, "_playing", False))
            if music_playing:
                if name in _CA.slot_actions("music", ("idle_music", "idle_dance", "idle_hum")):
                    mul *= 5.0
            # 2) 前台在写代码/终端 → idle_code 加权
            fg = self._foreground_title_lower()
            if fg and any(k in fg for k in (
                "visual studio code", "vscode", "cursor", "pycharm",
                "windsurf", "intellij", "powershell", "windows terminal",
            )):
                if name in _CA.slot_actions("coding", ("idle_code",)):
                    mul *= 3.5
            # 3) 深夜 23:00–05:00 → 犯困/揉眼/睡觉加权
            hour = int(self._pet_runtime['time'].localtime().tm_hour)
            if hour >= 23 or hour < 5:
                if name in _CA.slot_actions("night", ("idle_yawn", "idle_rubeye", "idle_sleep")):
                    mul *= 3.5
            # 4) 雨天天气联动 → rain 槽位加权
            st = getattr(self.app, "state", None)
            wdata = (st.data("weather") or {}) if st is not None and hasattr(st, "data") else {}
            wsnap = wdata.get("snapshot") if isinstance(wdata, dict) else None
            wdesc = str((wsnap or {}).get("description") or "") if isinstance(wsnap, dict) else ""
            if "雨" in wdesc and name in _CA.slot_actions("rain", ()):
                mul *= 4.0
            # 5) 日常生活线情绪权重微调（内存缓存按天气/日期/小时复用，零每帧读盘）
            try:
                from petcore.pet.companion_motion import daily_living_action_bias
                app_dir = str(
                    getattr(self.app, "app_dir", "")
                    or (getattr(self.app, "_app_runtime", None) or {}).get("APP_DIR", "")
                )
                bias = daily_living_action_bias(
                    app_dir,
                    weather_snap=wsnap or getattr(self.app, "_weather_snap", None),
                    hour=hour,
                )
                b_mul = bias.get(name)
                if isinstance(b_mul, (int, float)) and not isinstance(b_mul, bool):
                    mul *= float(b_mul)
            except Exception as exc:
                import logging as _logging
                _logging.getLogger(__name__).debug("[action_scheduler] 生活线权重微调失败: %s", exc)
            # 6) 协同静陪态场景感知加权（写代码/听歌/视频/深夜，严控 [1.0, 1.5]，零每帧读盘）
            try:
                from petcore.pet.perch_still import still_perch_scene_bias
                mul *= still_perch_scene_bias(
                    self,
                    name,
                    fg_title_lower=fg,
                    music_playing=music_playing,
                    hour=hour,
                )
            except Exception as exc:
                import logging as _logging
                _logging.getLogger(__name__).debug("[action_scheduler] 静陪场景加权失败: %s", exc)
            return mul
        except Exception:
            return 1.0

    def _foreground_title_lower(self):
        """低开销读取当前前台窗口标题（小写），测试模式/异常返回空串。"""
        try:
            import os as _os
            if _os.environ.get("DFY_TEST_MODE") == "1":
                return getattr(self, "_test_fg_title", "")
            import ctypes as _ct
            u32 = _ct.windll.user32
            hwnd = u32.GetForegroundWindow()
            if not hwnd:
                return ""
            buf = _ct.create_unicode_buffer(256)
            u32.GetWindowTextW(hwnd, buf, 256)
            return (buf.value or "").lower()
        except Exception:
            return ""

    def _idle_weight(self, name):
        """久无互动时提高犯困/坐下/睡觉类权重。"""
        stage = self._idle_stage
        if stage == "normal":
            return 1.0
        if name in self._pet_runtime['IDLE_SLEEP_ACTIONS']:
            return 4.0 if stage in ("sit", "sleep") else 1.0
        if name in self._pet_runtime['IDLE_SIT_ACTIONS']:
            return 3.0 if stage in ("sit", "sleep") else 1.0
        if name in self._pet_runtime['IDLE_TIRED_ACTIONS']:
            return self._pet_runtime['IDLE_BORED_BOOST'] if stage in ("bored", "sit", "sleep") else 1.0
        return 1.0

    def _idle_seconds(self):
        return max(0.0, self._pet_runtime['time'].time() - float(self.last_interact or 0))

    def _is_autonomous_speaker(self):
        """主宠负责自发冒泡；不限制 say，副宠的直接互动仍正常回应。"""
        main = getattr(self.app, "main_pet", None)
        return (self is main if main is not None else self.pet_id == "main")

    def _visible_peer_actions(self):
        """自动选动作时读取可见同伴；不加载帧、不新增轮询计时器。"""
        actions, combos = set(), set()
        for peer in getattr(self.app, "pets", []):
            if peer is self or peer._paused_for_hidden or not peer.isVisible():
                continue
            # 临时回应正在播放时，不把底下暂停的待机动作当成当前表现。
            current = peer.action if peer.action_t > 0 else peer.chain_action
            if current:
                actions.add(current)
            if peer._frame_action:
                actions.add(peer._frame_action)
            if peer._combo:
                combos.add(peer._combo)
                steps = (self._pet_runtime['COMBOS'].get(peer._combo) or {}).get("steps") or []
                actions.update(steps[peer._combo_step:])
        return actions, combos

    def _update_idle_stage(self):
        """按久无互动时长升级状态：normal → bored → sit → sleep。"""
        sec = self._idle_seconds()
        if sec >= self._pet_runtime['IDLE_SLEEP_AFTER']:
            stage = "sleep"
        elif sec >= self._pet_runtime['IDLE_SIT_AFTER']:
            stage = "sit"
        elif sec >= self._pet_runtime['IDLE_BORED_AFTER']:
            stage = "bored"
        else:
            stage = "normal"
        if stage != self._idle_stage:
            self._idle_stage = stage
            self._pet_runtime['log']("[待机] 状态 → %s（已静默 %.0f 秒）" % (stage, sec))
            if stage == "sleep":
                # 睡觉：停下 + Zzz 气泡
                self.target = None
                self.rest_until = self._now_s() + 9999
                if self._is_autonomous_speaker():
                    self.say(self._pet_runtime['random'].choice(self._pet_runtime['SLEEP_ZZZ_LINES']))
            elif stage == "normal":
                self.rest_until = 0

    def mark_interact(self):
        """记录一次互动（点击/拖拽/聊天/喂食），会唤醒睡觉。"""
        self.last_interact = self._pet_runtime['time'].time()
        if self._idle_stage != "normal":
            self._idle_stage = "normal"
            self.rest_until = 0
            self._pet_runtime['log']("[待机] 互动唤醒 → normal")

    def _pick_tier(self):
        w = self._tier_weights()
        tiers = [t for t in self._pet_runtime['VALID_TIERS'] if w.get(t, 0) > 0]
        if not tiers:
            return "small"
        return self._pet_runtime['random'].choices(tiers, weights=[w[t] for t in tiers], k=1)[0]

    def _pick_next_action(self):
        """保留权重和冷却，自动中、大动作避开可见同伴的当前表现。"""
        cats = self._category_weights()
        now = self._now_s()
        still = (self.mode == "still")
        still_perch = False
        try:
            from petcore.pet.perch_still import is_still_perch_active
            still_perch = is_still_perch_active(self)
        except Exception as exc:
            import logging as _logging
            _logging.getLogger(__name__).debug("[action_scheduler] 检查协同静陪态失败: %s", exc)
        stationary = bool(
            (getattr(self, "perch_enabled", lambda: False)() and getattr(self, "_perch_active", False))
            or still_perch
            or getattr(self, "pos_locked", lambda: False)()
            or (
                self.mode == "wander"
                and hasattr(getattr(self, "app", None), "screen_avoid_enabled")
                and self.app.screen_avoid_enabled()
            )
        )
        peer_actions, _peer_combos = self._visible_peer_actions()

        def pool_for(tier):
            pool, weights = [], []
            for name, spec in self._pet_runtime['ACTIONS'].items():
                if name == self.chain_action:
                    continue
                if still and spec.get("category") == "turn":
                    continue
                if stationary and spec.get("moves"):
                    continue
                if self._tier_of(name) != tier:
                    continue
                if tier != "small" and name in peer_actions:
                    continue
                cw = cats.get(spec["category"], 0)
                if cw <= 0:
                    continue
                if not self._action_ready(name, now):
                    continue
                w = cw * float(spec.get("weight", 1))
                # 有帧动画的动作加权优先；无帧动画的代码变形版本权重打折
                if self._pet_runtime['action_has_frames'](name):
                    w *= 2.2
                else:
                    w *= self._pet_runtime['FRAME_CODE_WEIGHT']
                w *= (self._time_weight(name)
                      * self._idle_weight(name)
                      * self._context_action_weight(name))
                pool.append(name)
                weights.append(w)
            return pool, weights

        # 按 tier 概率顺序尝试，空层就换下一个
        order = sorted(self._pet_runtime['VALID_TIERS'], key=lambda t: -self._tier_weights().get(t, 0))
        for _ in range(3):
            tier = self._pick_tier()
            pool, weights = pool_for(tier)
            if pool:
                return self._pet_runtime['random'].choices(pool, weights=weights, k=1)[0]
            order = [t for t in order if t != tier]
            if not order:
                break
        # 兜底：任意可用动作
        for tier in self._pet_runtime['VALID_TIERS']:
            pool, weights = pool_for(tier)
            if pool:
                return self._pet_runtime['random'].choices(pool, weights=weights, k=1)[0]
        return "idle_breath"

    def _record_action(self, name):
        now = self._now_s()
        self._action_last[name] = now
        self._tier_last[self._tier_of(name)] = now
        self._action_history.append((round(self._pet_runtime['time'].time(), 2), name))
        if len(self._action_history) > 20:
            self._action_history = self._action_history[-20:]

    def _pick_combo(self):
        """按 tier 概率挑一个连招（large 动作整体播放，带冷却、去重与睡觉态保护）。"""
        if not self._pet_runtime['COMBOS']:
            return None
        if getattr(self, "_idle_stage", "normal") == "sleep":
            return None
        now = self._now_s()
        peer_actions, peer_combos = self._visible_peer_actions()
        last_combo = getattr(self, "_last_combo", None)
        avail = []
        for name, spec in self._pet_runtime['COMBOS'].items():
            if name in peer_combos or peer_actions.intersection(spec.get("steps") or []):
                continue
            tier = spec.get("tier", "large")
            gap = self._pet_runtime['TIER_GLOBAL_GAP'].get(tier, 0.0)
            last_t = self._tier_last.get(tier)
            if gap > 0 and last_t is not None and now - last_t < gap:
                continue
            cd = max(180.0, float(spec.get("cooldown", 180.0)))
            last_c = self._action_last.get(name)
            if last_c is not None and now - last_c < cd:
                continue
            avail.append((name, spec))
        if not avail:
            return None
        if self._pet_runtime['random'].random() > self._tier_weights().get("large", 0.05):
            return None
        non_repeat = [it for it in avail if it[0] != last_combo]
        name, spec = self._pet_runtime['random'].choice(non_repeat or avail)
        self._action_last[name] = now
        self._tier_last[spec.get("tier", "large")] = now
        self._last_combo = name
        return name
