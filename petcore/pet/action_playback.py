# -*- coding: utf-8 -*-
"""现有动作职责，保持宿主状态、调用入口及原动画行为。"""


class ActionPlayback:

    def _start_combo(self, name):
        spec = self._pet_runtime['COMBOS'].get(name)
        if not spec:
            return False
        steps = spec.get("steps") or []
        if not steps:
            return False
        self._combo = name
        self._combo_step = 0
        self._combo_t = 0.0
        durs = spec.get("duration") or []
        self._combo_durs = [float(durs[i]) if i < len(durs) else 1.2
                            for i in range(len(steps))]
        self._play_combo_step()
        self._pet_runtime['log']("[待机] 连招开始：%s（%s）" % (name, spec.get("label", "")))
        return True

    def _play_combo_step(self):
        steps = (self._pet_runtime['COMBOS'].get(self._combo) or {}).get("steps") or []
        if self._combo_step >= len(steps):
            self._combo = None
            return
        name = steps[self._combo_step]
        dur = self._combo_durs[self._combo_step]
        # 有素材就播素材，没有就用同名代码动作代替
        if name in self._pet_runtime['ACTIONS']:
            self._begin_action_transition()
            self.chain_action = name
            self.chain_dur = dur
            self.chain_elapsed = 0.0
            self.prev_action_key = self._sprite_key()
            if not self._start_frame_anim(name, transition=False):
                self._stop_frame_anim(transition=False)
        else:
            self._play_temp(name, total=dur)

    def _step_combo(self, dt):
        if self._combo is None:
            return
        self._combo_t += dt
        dur = self._combo_durs[self._combo_step] if self._combo_step < len(self._combo_durs) else 1.2
        if self._combo_t >= dur:
            self._combo_t = 0.0
            self._combo_step += 1
            steps = (self._pet_runtime['COMBOS'].get(self._combo) or {}).get("steps") or []
            if self._combo_step >= len(steps):
                self._pet_runtime['log']("[待机] 连招结束：%s" % self._combo)
                self._combo = None
            else:
                self._play_combo_step()

    def _interrupt_combo(self):
        """被拖拽/点击打断：立即终止连招。"""
        if self._combo is None:
            return
        self._pet_runtime['log']("[待机] 连招被打断：%s" % self._combo)
        self._combo = None
        self._combo_step = 0
        self._combo_t = 0.0

    def _proc_fallback_for(self, name, duration=None):
        """非默认套装缺专属帧时，把帧动作名映射成全皮肤通用程序化动作播放。"""
        try:
            from petcore import proc_actions as _PA
            from petcore.pet import outfits as _OF
            cur = getattr(self, "current_outfit_id", None)
            if not callable(cur) or cur() == _OF.DEFAULT_OUTFIT_ID:
                return
            if not hasattr(self, "play_proc_action"):
                return
            proc = _PA.map_action_to_proc(name)
            if not proc:
                return
            dur = float(_PA.PROC_ACTIONS.get(proc, {}).get("duration", 1.5))
            if duration:
                dur = max(0.6, min(dur * 1.4, float(duration)))
            self.play_proc_action(proc, duration=dur)
        except Exception:
            pass

    def _start_chain_action(self, name):
        spec = self._pet_runtime['ACTIONS'].get(name, {"duration": 1.0, "moves": False})
        self._begin_action_transition()
        self._interrupt_combo()
        self._turn_interrupt(transition=False)
        self.action = None
        self.action_t = 0.0
        self._squash_pending = False
        self._temp_resume_frame = None
        self.prev_action_key = self._sprite_key()
        self.chain_action = name
        _raw_dur = spec.get("duration", 1.0)
        if isinstance(_raw_dur, (list, tuple)) and len(_raw_dur) == 2:
            _raw_dur = self._pet_runtime['random'].uniform(float(_raw_dur[0]), float(_raw_dur[1]))
        self.chain_dur = max(0.1, float(_raw_dur))
        self.chain_elapsed = 0.0
        # 有帧序列就用帧播放，没有则沿用代码变形（非默认套装改播语义程序化动作）
        if not self._start_frame_anim(name, transition=False):
            self._stop_frame_anim(transition=False)
            self._proc_fallback_for(name, duration=self.chain_dur)
        # 待机时偶尔冒一句（替代原来 _maybe_idle_action 的说话分支）
        if (self._is_autonomous_speaker() and name.startswith("idle_")
                and self.t - self.last_speak_tick >= 1500
                and self.app.is_enabled("idle_talk")):
            if self._pet_runtime['random'].random() < 0.06:
                self.last_speak_tick = self.t
                if self._pet_runtime['random'].random() < 0.6:
                    self.say(self._pet_runtime['random'].choice(self._pet_runtime['INNER_LINES']), inner=True)
                else:
                    self.say(self._pet_runtime['random'].choice(
            self.app._persona_pool("LINES", self._pet_runtime['LINES']) or self._pet_runtime['LINES']))
        # 记录调度历史（用于冷却与调试面板）
        self._record_action(name)
        # 转向类动作（若旧配置里还有）仍会改朝向
        if name in self._pet_runtime['TURN_DIRS']:
            d, f = self._pet_runtime['TURN_DIRS'][name]
            self._set_dir(d, f)
        # 只有「自由散步」才会因为 move 类动作去挑目标点；
        # 「原地待着」和「跟随鼠标」不允许被动画链推着走。
        if spec.get("moves") and self.mode == "wander":
            self._pick_move_target()

    def _play_temp(self, name, total=1.0, squash=False):
        """临时动作（摸头/戳脸/抚摸/单击回应），结束后回到动画链。

        squash=True 时在动作**结束时**做一次 Q 弹挤压（由 tick 触发）。"""
        self._begin_action_transition()
        self._interrupt_combo()
        self._turn_interrupt(transition=False)
        if self.action_t <= 0:
            index = self._frame_index if self._frame_action == self.chain_action else 0
            elapsed = self._frame_elapsed if self._frame_action == self.chain_action else 0.0
            self._temp_resume_frame = (self.chain_action, index, elapsed)
        self.target = None
        self.action = name
        self.action_total = max(0.001, float(total))
        self.action_t = self.action_total
        self._squash_pending = bool(squash)
        # 临时动作同样优先用帧序列（非默认套装缺专属帧时改播语义程序化动作）
        if not self._start_frame_anim(name, transition=False):
            self._stop_frame_anim(transition=False)
            self._proc_fallback_for(name, duration=self.action_total)

    def _finish_temp_action(self):
        self._begin_action_transition()
        self.action = None
        self.action_t = 0.0
        saved = self._temp_resume_frame
        self._temp_resume_frame = None
        index = saved[1] if saved and saved[0] == self.chain_action else 0
        if not self._start_frame_anim(self.chain_action, start_index=index, transition=False):
            self._stop_frame_anim(transition=False)
        elif saved and saved[0] == self.chain_action:
            self._frame_elapsed = saved[2]

    def _anim_enabled(self):
        """手动开关优先；auto 时读 Windows「显示动画」设置"""
        mode = self.app.cfg.get("animation_mode", "auto")
        if mode == "on":
            return True
        if mode == "off":
            return False
        return self._system_animations_on()

    def _system_animations_on(self):
        if self._sys_anim_cache is not None:
            return self._sys_anim_cache
        val = 1
        try:
            buf = self._pet_runtime['ctypes'].c_int(1)
            ok = self._pet_runtime['ctypes'].windll.user32.SystemParametersInfoW(
                self._pet_runtime['SPI_GETCLIENTAREAANIMATION'], 0, self._pet_runtime['ctypes'].byref(buf), 0)
            if ok:
                val = 1 if buf.value else 0
        except Exception:
            val = 1
        self._sys_anim_cache = bool(val)
        return self._sys_anim_cache
