# -*- coding: utf-8 -*-
"""现有PetApp领域方法；配置/窗口/运行状态仍由宿主持有。

原模块全局通过宿主引用读取，保留主题更新与测试替换入口；不反向导入宿主。
"""
from petcore.consts import REMIND_ACK_HOLD

# 记忆回访实时生成禁词：出现即判定不合格，回落自然短句模板。
_REVISIT_BANNED_WORDS = (
    "作为AI", "作为一个AI", "人工智能", "语言模型", "AI助手",
    "提示词", "系统提示",
)


from petcore.todo.app_reminder_delivery import ReminderDeliveryMixin


class ReminderDomain(ReminderDeliveryMixin):

    def _publish_reminder_domains(self):
        """原提醒信号的唯一投影点；不保存、不推进调度。"""
        status = dict(self.reminder_status())
        # 当前时刻本身不是界面状态，避免每秒制造无意义版本。
        status.pop("now", None)
        status["snooze_minutes"] = self.reminder_snooze_minutes()
        dnd = (self.cfg.get("remind_extras") or {}).get("dnd") or self._app_runtime['DND_DEFAULT']
        status["dnd_window"] = {"start": dnd.get("start", self._app_runtime['DND_DEFAULT']["start"]),
                                "end": dnd.get("end", self._app_runtime['DND_DEFAULT']["end"])}
        status["schedule_on"] = self.is_enabled("remind_schedule")
        self.state.publish("reminder", status)
        extras = self.cfg.get("remind_extras") or {}
        self.state.publish("todo", {
            "todos": extras.get("todos") or (),
            "schedules": extras.get("schedules") or (),
            "max": self._app_runtime['TODO_MAX'],
        })

    def _install_remind_key_filter(self):
        """装应用级事件过滤器：提醒气泡出现时 Enter/Esc 优先给提醒。

        不抢焦点（避免打断聊天打字），而是在事件到达任何控件之前拦下来。
        只拦「有提醒气泡」的情况，其余按键原样放行。
        """
        try:
            app = self._app_runtime['QApplication'].instance()
            if app is None:
                return
            app.installEventFilter(self)
            self._key_filter_installed = True
            self._app_runtime['log']("[提醒] 已安装全局键盘过滤器")
        except Exception as ex:
            self._app_runtime['log']("[提醒] 安装键盘过滤器失败: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].WARNING)

    def _remind_key_active(self):
        """当前是否有正在显示的提醒气泡。"""
        try:
            pet = self.main_pet
            if pet is None:
                return False
            return bool(pet.remind_text) and pet._remind_active()
        except Exception:
            return False

    def set_reminder_on(self, kind, on):
        if kind not in self._app_runtime['REMINDERS']:
            return False
        reminders = {k: dict(v) for k, v in self.cfg["reminders"].items()}
        reminders[kind]["on"] = bool(on)
        if not self._save_reminder_changes({"reminders": reminders}):
            return False
        if on:
            self._rem_next[kind] = self._app_runtime['time'].time() + self._rem_minutes(kind) * 60
            self.say_main(f"{self._app_runtime['REMINDERS'][kind]}已打开（每 {self._rem_minutes(kind)} 分钟）")
        else:
            self.say_main(f"{self._app_runtime['REMINDERS'][kind]}已关闭")
        self.reminder_state_changed.emit()
        return True

    def set_reminder_min(self, kind, mins):
        """设置某一类的独立间隔。"""
        mins = max(1, min(600, int(mins)))
        if kind not in self._app_runtime['REMINDERS']:
            return False
        reminders = {k: dict(v) for k, v in self.cfg["reminders"].items()}
        reminders[kind]["min"] = mins
        if not self._save_reminder_changes({"reminders": reminders}):
            return False
        self._rem_next[kind] = self._app_runtime['time'].time() + mins * 60
        self.say_main("%s 间隔改成 %d 分钟" % (self._app_runtime['REMINDERS'][kind], mins))
        self.reminder_state_changed.emit()
        return True

    def set_all_reminder_min(self, mins):
        """全部统一设置（快捷项）。"""
        mins = max(1, min(600, int(mins)))
        reminders = {k: dict(v) for k, v in self.cfg["reminders"].items()}
        for k in self._app_runtime['REMINDERS']:
            reminders[k]["min"] = mins
        if not self._save_reminder_changes({"reminders": reminders}):
            return False
        self._reset_reminder_clock()
        self.say_main("全部提醒间隔改成 %d 分钟" % mins)
        self.reminder_state_changed.emit()
        return True

    def set_reminder_dnd(self, key, value):
        if key not in ("enabled", "start", "end"):
            return False
        extras = dict(self.cfg.get("remind_extras") or {})
        dnd = dict(extras.get("dnd") or self._app_runtime['DND_DEFAULT'])
        if key in ("start", "end"):
            value = self._app_runtime['_valid_hhmm'](str(value).strip(), "")
            if not value:
                return False
        else:
            value = bool(value)
        dnd[key] = value
        extras["dnd"] = dnd
        changes = {"remind_extras": extras}
        if key == "enabled":
            features = dict(self.cfg.get("features") or {})
            features["remind_dnd"] = value
            changes["features"] = features
        if not self._save_reminder_changes(changes):
            return False
        self.reminder_state_changed.emit()
        return True

    def _care_busy(self):
        """复用原忙碌检查，把结果供界面只读；不为显示新增系统扫描。"""
        blocked, reason = self._care_busy_reason()
        previous = getattr(self, "_reminder_busy_snapshot", None)
        self._reminder_busy_snapshot = (self._app_runtime['time'].monotonic(), blocked, reason)
        if previous is None or previous[1:] != (blocked, reason):
            self.reminder_state_changed.emit()
        return blocked, reason

    def _care_busy_reason(self):
        """统一静默判断：返回 (是否忙碌, 原因)。只写类型，不写内容。

        顺序：锁屏 → 空闲/离开 → 全屏/游戏/演示 → 勿扰时段
              → 翻唱中 → 语音播放中 → 聊天窗口输入中
        """
        # 1) 锁屏
        try:
            if self._app_runtime['PRO'].screen_locked():
                return True, "锁屏"
        except Exception:
            pass
        # 2) 空闲/离开（用户不活跃时不打扰）
        try:
            idle = self._app_runtime['PRO'].input_idle_seconds()
            cfg = self.proactive_cfg()
            idle_min = max(1, int(cfg.get("idle_min") or 10))
            if idle >= idle_min * 60:
                return True, "空闲/离开"
        except Exception:
            pass
        # 3) 全屏 / 游戏 / 演示模式
        try:
            if self._notification_paused():
                return True, "全屏/演示模式"
        except Exception:
            pass
        # 4) 勿扰时段
        try:
            if self._in_dnd():
                return True, "免打扰时段"
        except Exception:
            pass
        return self._reminder_interaction_busy()

    def _reminder_interaction_busy(self):
        """原本地交互拦截共用一处；不查询系统、不写数据。"""
        # 4.5) 已有提醒气泡在显示 → 本轮直接跳过，不排队重试
        try:
            island = getattr(self, "_island", None)
            if island is not None and island._editing:
                return True, "提醒编辑中"
            if island is not None and island.active:
                return True, "已有提醒显示中"
            pet = self.main_pet
            if pet is not None and getattr(pet, "remind_text", ""):
                return True, "已有提醒显示中"
        except Exception:
            pass
        # 5) 正在翻唱
        try:
            cw = self.chat_window
            if cw is not None and getattr(cw, "_cover_session_id", None):
                return True, "翻唱中"
        except Exception:
            pass
        # 6) 正在播放语音（_voice_player 是属性，不是方法）
        try:
            pl = getattr(self, "_voice_player", None)
            if pl is not None and hasattr(pl, "is_playing"):
                if pl.is_playing():
                    return True, "语音播放中"
        except Exception:
            pass
        # 7) 聊天窗口正在输入
        try:
            cw = self.chat_window
            if cw is not None and cw.isVisible():
                inp = getattr(cw, "input", None)
                if inp is not None and inp.hasFocus():
                    if (inp.toPlainText() or "").strip():
                        return True, "聊天输入中"
        except Exception:
            pass
        return False, ""

    def _remind_blocked(self):
        """返回 (是否阻塞, 原因)。保留签名，内部走统一静默判断。"""
        if not self.is_enabled("reminders"):
            return True, "功能关闭"
        return self._care_busy()

    def mute_care_kind(self, kind):
        """「别提这个」：该类当天不再出现；连续多天则提示是否关闭。"""
        self._care_last_acked = True     # 已处理，不算忽略
        try:
            if self._care is None:
                return
            days = self._care.mute_kind_today(kind)
            name = self._app_runtime['CARE_KINDS'].get(kind, {}).get("name") or kind
            self.say_main("好，今天不提%s了。" % name)
            if days >= 3:
                # 连续多天：提示可以永久关闭
                self.say_main("连着 %d 天都不想提%s……"
                              "要不要去设置里把它关掉？" % (days, name))
                self._app_runtime['log']("[关心] %s 连续 %d 天被别提，已提示关闭" % (kind, days))
            # 关掉当前气泡
            if self.main_pet is not None:
                self.main_pet.hide_remind_bubble()
            # 不管哪种回复，都要回原位
            self._return_pet_after_remind()
        except Exception as ex:
            self._app_runtime['log']("[关心] mute 失败: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].WARNING)

    def _clear_care_mute(self):
        """取消全局静默。"""
        try:
            if self._care is not None:
                self._care.clear_mute_all()
            self.say_main("好，那我又可以啰嗦了。")
        except Exception as ex:
            self._app_runtime['log']("[关心] 取消静默失败: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].WARNING)

    def mute_care_all(self, hours=4):
        """「别吵我」：全局静默 N 小时。"""
        try:
            if self._care is None:
                return
            self._care.mute_all(hours)
            self.say_main("好，%d 小时内不吵你。" % int(hours))
            if self.main_pet is not None:
                self.main_pet.hide_remind_bubble()
            # 不管哪种回复，都要回原位
            self._return_pet_after_remind()
        except Exception as ex:
            self._app_runtime['log']("[关心] 全局静默失败: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].WARNING)

    def _care_candidates(self, now_dt=None):
        """构造引擎候选列表：[(kind, cooldown_sec, daily_max)]。

        water/stand/eyes 的冷却沿用用户在设置里配的间隔
        （cfg["reminders"][kind]["min"]），不用新默认值。
        记忆回访也作为普通候选交给 pick_next 统一判定（静音/连续忽略/顺延）。
        """
        out = []
        # 记忆回访（阶段④）：模板拼接，每天最多 2 次，冷却 240 分钟。
        # 只在确实有待回访记忆时才作为候选，避免它挤占优先级高于健康类。
        # 主动搭话不在此处独立产出候选，避免与关心提醒双发打扰；
        # "chat" 冷却桶仍保留在 _care 中供主动搭话共享使用。
        try:
            if self.memory is not None and self.memory.pending_revisits():
                spec_m = self._app_runtime['CARE_KINDS'].get("memory") or {}
                out.append(("memory", 240 * 60, int(spec_m.get("daily_max") or 2)))
        except Exception:
            pass
        for kind in self._app_runtime['REMINDERS']:
            try:
                if not self._rem_on(kind):
                    continue
            except Exception:
                continue
            spec = self._app_runtime['CARE_KINDS'].get(kind) or {}
            try:
                mins = int(self._rem_minutes(kind))
                cd = max(60, mins * 60)
            except Exception:
                mins = self._app_runtime['DEFAULT_REMIND_MIN_BY_KIND'].get(kind, 45)
                cd = mins * 60
            # 方案 B：每日上限按「可用时长 / 间隔」自动算，不再写死
            try:
                ex = self._rem_extras()
                dnd = ex.get("dnd") or {}
                dmax = self._app_runtime['calc_daily_max'](kind, mins, dnd,
                                      bool(dnd.get("enabled", True)))
            except Exception:
                dmax = int(spec.get("daily_max") or 0)
            out.append((kind, cd, int(dmax)))
        return out

    def _care_revisit_tick(self, now=None):
        """选出今天该回访的记忆并拼好台词（只选料，不自行触发）。

        准入判定（每日上限/全局静默/全局互斥/启动保护/冷却/
        「今天别再提」/连续忽略保护/顺延）全部由 _care.pick_next 统一做，
        这里不再自己检查，避免绕过统一冷却引擎。
        返回 (line, mem_item) 或 None；真正写入由 _care_tick 调用
        _care_revisit_say 完成。
        """
        try:
            if self.memory is None:
                return None
            pend = self.memory.pending_revisits()
            if not pend:
                return None
            import datetime as _dt
            today = _dt.date.today()
            for m in pend:
                try:
                    d = _dt.date.fromisoformat(m.get("event_date") or "")
                except Exception:
                    self.memory.mark_revisited(m.get("id"))
                    continue
                delta = (today - d).days
                what = self._revisit_what(m.get("text") or "")
                if not what:
                    # 抽不出像样的事件名：标记跳过，别用占位词硬凑
                    self.memory.mark_revisited(m.get("id"))
                    self._app_runtime['log']("[记忆] 记忆 #%s 抽不出事件名，跳过回访" % m.get("id"))
                    continue
                pool = (self._app_runtime['REVISIT_TODAY_LINES'] if delta == 0
                        else self._app_runtime['REVISIT_YESTERDAY_LINES'])
                line = self._care_revisit_live_line(what, delta)
                if not line:
                    line = self._pick_line(
                        pool, "revisit",
                        pool_name=("REVISIT_TODAY_LINES" if delta == 0
                                   else "REVISIT_YESTERDAY_LINES"),
                    ).replace("{what}", what)
                return (line, m)
            return None
        except Exception as ex:
            self._app_runtime['log']("[记忆] 回访选取失败: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].WARNING)
            return None

    def _care_revisit_live_line(self, what, delta):
        """按人设实时生成一句记忆回访；失败返回空串。"""
        try:
            if not self.is_enabled("care_live_generate"):
                return ""
            from petcore import persona_lines as PL
            from petcore.consts import persona_from_cfg
            p = persona_from_cfg(self.cfg)
            _b, _k, _m = self._chat_cfg()
            if not (p and _b and _k and _m):
                return ""
            when = "今天" if delta == 0 else "昨天"
            kind = "REVISIT_TODAY_LINES" if delta == 0 else "REVISIT_YESTERDAY_LINES"
            scene = "用户%s的经历是「%s」，自然问一句%s怎么样，必须保留「%s」" % (when, what, when, what)
            ok, line, why = PL.live_generate_one(
                kind, p, (_b, _k, _m), self._app_runtime['APP_DIR'],
                scene=scene, required_info=what, timeout=10.0)
            line = (line or "").strip() if ok else ""
            bad_word = bool(line) and any(w.lower() in line.lower() for w in _REVISIT_BANNED_WORDS)
            if not line or what not in line or bad_word:
                reason = why if not ok else ("含禁词" if bad_word else "缺事件关键词")
                tag = "回落" if not ok else "校验未通过"
                self._app_runtime['log']("[记忆] 回访实时生成%s（%s）" % (tag, reason))
                return ""
            return line
        except Exception as ex:
            self._app_runtime['log']("[记忆] 回访实时生成异常: %s: %s" % (type(ex).__name__, ex),
                self._app_runtime['logging'].WARNING)
            return ""

    def _care_revisit_say(self, line, mem_item):
        """把回访消息写进最近活跃的会话。"""
        try:
            sid = self._most_recent_session_id()
            if not sid:
                return False
            self.memory.mark_revisited(mem_item.get("id"))
            cw = self.chat_window
            if cw is not None:
                cw.append_external_to_session(sid, "assistant", line)
            else:
                self._append_to_session_file(sid, line)
            try:
                self._care.mark_fired("memory")
            except Exception:
                pass
            self._app_runtime['log']("[记忆] 已回访记忆 #%s（会话 %s）" % (mem_item.get("id"), sid))
            try:
                self.say_main(self._first_sentence(line))
            except Exception:
                pass
            return True
        except Exception as ex:
            self._app_runtime['log']("[记忆] 回访写入失败: %s: %s" % (type(ex).__name__, ex),
                self._app_runtime['logging'].WARNING)
            return False

    def _care_live_line(self, kind):
        """实时生成一句提醒台词；失败返回空串。"""
        try:
            if not self.is_enabled("care_live_generate"):
                return ""
            from petcore import persona_lines as PL
            from petcore.consts import persona_from_cfg, LIVE_GEN_DAILY_MAX
            p = persona_from_cfg(self.cfg)
            if not p:
                return ""
            if self._care is not None and self._care.live_gen_left(daily_max=LIVE_GEN_DAILY_MAX) <= 0:
                self._app_runtime['log']("[提醒] 实时生成已达今日上限，回落固定台词")
                return ""
            _b, _k, _m = self._chat_cfg()
            if not (_b and _k and _m):
                return ""
            okk, line, why = PL.live_generate_one(
                "%s_LINES" % kind.upper(), p, (_b, _k, _m), self._app_runtime['APP_DIR'],
                scene=self._app_runtime['REMINDERS'].get(kind, kind), timeout=10.0)
            if not okk:
                self._app_runtime['log']("[提醒] 实时生成回落（%s）" % why)
                return ""
            if self._care is not None:
                self._care.note_live_generate()
            self._app_runtime['log']("[提醒] 实时生成成功（今日第 %d 次）"
                % (self._care.live_gen_used_today() if self._care is not None else 0))
            return line
        except Exception as ex:
            self._app_runtime['log']("[提醒] 实时生成异常: %s: %s" % (type(ex).__name__, ex),
                self._app_runtime['logging'].WARNING)
            return ""

    def _care_check_ignored(self, now=None):
        """检查上一条关心气泡是否超时未被处理（= 忽略）。

        健康提醒超时只结束本次显示，不参与未点击降频；
        主动搭话与记忆回访保留原降频，待办/日程不算忽略。
        """
        try:
            island = getattr(self, "_island", None)
            if island is not None and island.active:
                return  # 悬停延长时不能把仍显示的岛提醒提前判为忽略。
            kind = getattr(self, "_care_last_kind", None)
            if not kind or kind not in self._app_runtime['CARE_KINDS']:
                return
            if getattr(self, "_care_last_acked", True):
                return
            ts = float(getattr(self, "_care_last_ts", 0) or 0)
            if ts <= 0:
                return
            cur = float(now if now is not None else self._app_runtime['time'].time())
            # 气泡 12 秒后消失，再留 3 秒余量判定
            if cur - ts < self._app_runtime['REMIND_BUBBLE_HOLD'] + 3:
                return
            # 已超时未处理 → 记忽略（只记一次）
            self._care_last_acked = True
            self._care_last_kind = None
            if self._care is not None:
                self._care.note_ignored(kind)
        except Exception as ex:
            self._app_runtime['log']("[关心] 忽略检测失败: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].DEBUG)

    def _care_tick(self, now=None, blocked=False):
        """每个检查周期调用一次：最多挑一条触发。

        计数规则：只有气泡显示成功回调才 mark_fired；
        被拦住时 mark_deferred（不消耗次数、不进入正式冷却）。
        """
        try:
            if getattr(self, "_care", None) is None:
                return
            if self._remind_firing:
                return
            cur = float(now if now is not None else self._app_runtime['time'].time())
            self._care.roll_day(cur)
            # 上一次提醒气泡已超时且未处理 → 记为「忽略」
            self._care_check_ignored(cur)
            # 记忆回访（阶段④）：准入交给 pick_next 统一判定
            # （is_kind_muted_today / is_streak_blocked / defer_left 都在里面），
            # 这里只在它被选中时把台词拼出来。
            # 时间窗口（sleep/meal）按真实本地时间判断
            now_dt = self._app_runtime['datetime'].datetime.fromtimestamp(cur)
            cands = self._care_candidates(now_dt)
            if not cands:
                return
            kind, why = self._care.pick_next(cur, cands)
            if kind is None:
                return
            # 统一静默判断（引擎外再确认一次，双闸门）
            busy, reason = self._care_busy()
            if busy:
                # 气泡显示中：直接跳过本轮，不算顺延（否则会排队堆积）
                if reason == "已有提醒显示中":
                    return
                self._app_runtime['log']("[关心] %s 顺延（%s）" % (kind, reason))
                self._care.mark_deferred(kind, cur)
                return
            if blocked:
                self._app_runtime['log']("[关心] %s 顺延（提醒总开关阻塞）" % kind)
                self._care.mark_deferred(kind, cur)
                return
            if kind == "memory":
                # 记忆回访：走统一调度后落到原来的 _care_revisit_say
                revisit = self._care_revisit_tick(cur)
                if revisit is None:
                    return
                if not self._care_revisit_say(revisit[0], revisit[1]):
                    # 写不进会话（没有活跃会话等）：下个周期再试
                    self._care.mark_deferred(kind, cur)
                return
            # 真正触发；_fire_reminder 内部还有 _in_dnd 二次判断
            fired = False

            def _on_shown(k=kind):
                shown_at = self._app_runtime['time'].time()
                self._care.mark_fired(k, shown_at)
                # 同步旧的 _rem_next，保持设置界面显示一致。
                self._rem_next[k] = shown_at + self._rem_minutes(k) * 60
                self.reminder_state_changed.emit()

            try:
                fired = bool(self._fire_reminder(kind, on_shown=_on_shown))
            except Exception as ex:
                self._app_runtime['log']("[关心] %s 触发异常: %s: %s"
                    % (kind, type(ex).__name__, ex), self._app_runtime['logging'].WARNING)
            if not fired:
                # 被 _fire_reminder 二次判断拦住：不消耗次数
                self._app_runtime['log']("[关心] %s 被二次判断拦住，顺延（pet=%s remind_text=%r）"
                    % (kind, self.main_pet is not None,
                       getattr(self.main_pet, "remind_text", None)))
                self._care.mark_deferred(kind, cur)
        except Exception as ex:
            self._app_runtime['log']("[关心] 调度异常: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].ERROR)

