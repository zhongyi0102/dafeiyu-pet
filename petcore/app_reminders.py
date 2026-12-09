# -*- coding: utf-8 -*-
"""现有PetApp领域方法；配置/窗口/运行状态仍由宿主持有。

原模块全局通过宿主引用读取，保留主题更新与测试替换入口；不反向导入宿主。
"""
from petcore.consts import REMIND_ACK_HOLD


class ReminderDomain:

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
        # 主动搭话（阶段⑤）：由 proactive 自己判断时段/状态，
        # 这里只提供候选以便引擎统一冷却与上限。
        try:
            if self.proactive_cfg().get("enabled"):
                spec_c = self._app_runtime['CARE_KINDS'].get("chat") or {}
                cd_c = max(60, int(float(self.proactive_cfg().get(
                    "cooldown_min") or 20) * 60))
                out.append(("chat", cd_c, int(spec_c.get("daily_max") or 8)))
        except Exception:
            pass
        # 记忆回访（阶段④）：模板拼接，每天最多 2 次，冷却 240 分钟。
        # 只在确实有待回访记忆时才作为候选，避免它挤占优先级高于健康类。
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

    def _care_revisit_say(self, line, mem_item):
        """把回访消息写进最近活跃的会话。成功返回 True。"""
        try:
            sid = self._most_recent_session_id()
            if not sid:
                return False
            # 标记已回访（先标记，避免失败后重复）
            self.memory.mark_revisited(mem_item.get("id"))
            cw = self.chat_window
            if cw is not None:
                cw.append_external_to_session(sid, "assistant", line)
            else:
                # 聊天窗口没开：直接写文件
                self._append_to_session_file(sid, line)
            try:
                self._care.mark_fired("memory")
            except Exception:
                pass
            self._app_runtime['log']("[记忆] 已回访记忆 #%s（会话 %s）"
                % (mem_item.get("id"), sid))
            try:
                self.say_main(self._first_sentence(line))
            except Exception:
                pass
            return True
        except Exception as ex:
            self._app_runtime['log']("[记忆] 回访写入失败: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].WARNING)
            return False

    def _care_live_line(self, kind):
        """实时生成一句提醒台词。返回句子或空串（空 = 回落固定台词）。

        约束：
          - 开关关闭 → 直接返回空
          - 人设为空 → 直接返回空（无风格可生成）
          - 达到每日上限 → 返回空
          - 3 秒超时 / 请求失败 / 校验不通过 → 返回空
        只替换「说什么」，不影响冷却、上限、静默、启动保护。
        """
        try:
            if not self.is_enabled("care_live_generate"):
                return ""
            from petcore import persona_lines as PL
            from petcore.consts import persona_from_cfg, LIVE_GEN_DAILY_MAX
            p = persona_from_cfg(self.cfg)
            if not p:
                return ""
            if self._care is not None:
                if self._care.live_gen_left(daily_max=LIVE_GEN_DAILY_MAX) <= 0:
                    self._app_runtime['log']("[提醒] 实时生成已达今日上限，回落固定台词")
                    return ""
            _b, _k, _m = self._chat_cfg()
            if not (_b and _k and _m):
                return ""
            okk, line, why = PL.live_generate_one(
                "%s_LINES" % kind.upper(), p, (_b, _k, _m), self._app_runtime['APP_DIR'],
                scene=self._app_runtime['REMINDERS'].get(kind, kind))
            if not okk:
                self._app_runtime['log']("[提醒] 实时生成回落（%s）" % why)
                return ""
            if self._care is not None:
                self._care.note_live_generate()
            self._app_runtime['log']("[提醒] 实时生成成功（今日第 %d 次）"
                % (self._care.live_gen_used_today()
                   if self._care is not None else 0))
            return line
        except Exception as ex:
            self._app_runtime['log']("[提醒] 实时生成异常: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].WARNING)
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

    def reminder_sound_enabled(self, kind, todo_id=None):
        """旧记录沿用提示音；每条待办的通知选择不改变原提醒准入规则。"""
        if kind == "todo" and todo_id:
            item = next((row for row in self._rem_extras().get("todos") or []
                         if row.get("id") == todo_id), None)
            return (item or {}).get("notify", "sound") != "text"
        return True

    def _fire_reminder(self, kind, text=None, title=None, icon=None, todo_id=None,
                       schedule_id=None, on_shown=None, test=False, on_result=None,
                       todo_delivery=None, todo_batch=None):
        """开始提醒流程；True 只表示已接收，记账由气泡成功后的 on_shown 完成。

        流程分四段：调用栈诊断 → 门控 → 台词准备 → 灵动岛承接 → 宠物气泡。
        """
        self._fire_reminder_diag(kind)
        if not self._fire_gate(kind):
            return False
        self._remind_firing = True
        self._app_runtime['log']("[诊断] %s 通过防叠加检查，_remind_firing 置 True" % kind)

        try:
            text, icon = self._fire_prepare_line(kind, text, icon, test)
        except Exception as ex:
            self._remind_firing = False
            self._app_runtime['log']("[提醒] 台词准备失败: %s" % ex,
                                     self._app_runtime['logging'].WARNING)
            return False

        # 内置岛只承接已选种类；不移动宠物、不同时显示第二份气泡。
        # 仍在原队列里记账，失败不能消耗 due / 冷却 / 每日次数。
        island = getattr(self, "_island", None)
        if island is not None and not self._app_runtime['TEST_MODE'] and kind in ("todo", "water", "stand", "eyes"):
            handled, delivered = self._fire_via_island(
                island, kind, text, icon, todo_id, schedule_id,
                todo_delivery, todo_batch, on_shown, test, on_result)
            if handled:
                if delivered:
                    self._maybe_speak_reminder(kind, text)
                return delivered
            # 岛已关闭：解除接收锁，继续下方原宠物气泡流程。

        ok = self._fire_via_pet(
            kind, text, icon, todo_id, schedule_id, todo_delivery,
            todo_batch, on_shown, test, on_result)
        if ok:
            self._maybe_speak_reminder(kind, text)
        return ok

    def _maybe_speak_reminder(self, kind, text):
        """提醒已触达后可选轻声语音播报（严格受免打扰/语音开关/翻唱互斥保护）。"""
        if not text or self._app_runtime.get("TEST_MODE"):
            return
        try:
            if self._in_dnd():
                return
            vcfg = self.voice_cfg()
            if not (vcfg.get("enabled") and vcfg.get("remind_voice", True)):
                return
            cw = getattr(self, "chat_win", None)
            if cw is not None and getattr(cw, "_cover_session_id", None):
                return
            self.speak_voice(text)
        except Exception as ex:
            self._app_runtime['log']("[提醒] 语音轻播报跳过(%s): %s" % (kind, ex),
                                     self._app_runtime['logging'].DEBUG)

    def _fire_reminder_diag(self, kind):
        """记录调用栈（定位重复触发来源）。"""
        try:
            import traceback as _tb
            _st = _tb.extract_stack()
            # 只取本项目内的帧，跳过 Qt 内部
            _frames = []
            for _f in _st[:-1]:
                if "dafeiyu-pet" in (_f.filename or ""):
                    _frames.append("%s:%d %s" % (
                        self._app_runtime['os'].path.basename(_f.filename),
                        _f.lineno, _f.name))
            self._app_runtime['log']("[诊断] _fire_reminder(%s) 调用栈: %s"
                % (kind, " <- ".join(reversed(_frames[-6:])) or "(空)"))
        except Exception:
            pass

    def _fire_gate(self, kind):
        """门控：功能开关 / 免打扰 / 间隔 / 防叠加。返回 True 表示可以发。"""
        if not self.is_enabled("reminders"):
            self._app_runtime['log']("[提醒] %s 被跳过（功能关闭）" % kind)
            return False
        if self._in_dnd():
            self._app_runtime['log']("[提醒] %s 被跳过（免打扰时段）" % kind)
            return False
        if self._reminder_spacing_blocked():
            return False
        # 已有提醒气泡在显示，或正在触发流程中 → 不叠加
        # 注意：气泡是延迟 200ms 才显示的（_begin_remind_at_pet 里 _show），
        # 所以必须用独立的「触发中」标志，不能只看 remind_text。
        try:
            pet0 = self.main_pet
            if getattr(self, "_remind_firing", False):
                self._app_runtime['log']("[诊断] %s 被拦：_remind_firing=True" % kind)
                return False
            if pet0 is not None and getattr(pet0, "remind_text", ""):
                self._app_runtime['log']("[诊断] %s 被拦：remind_text=%r"
                    % (kind, pet0.remind_text[:20]))
                return False
        except Exception:
            pass
        return True

    def _fire_prepare_line(self, kind, text, icon, test):
        """准备台词与图标。返回 (text, icon)。"""
        if text is None:
            # 先试实时生成；失败/超时/超限仍沿用原有固定台词回落。
            text = None if test else self._care_live_line(kind)
            if not text:
                pool = self._app_runtime['REMIND_LINES'].get(kind) or ["该休息一下了。"]
                text = self._pick_line(pool, "remind_" + kind,
                                       pool_name="%s_LINES" % kind.upper())
        icon = icon or self._app_runtime['REMIND_ICONS'].get(
            kind, self._app_runtime['REMIND_ICON_CLOCK'])
        self._app_runtime['log']("[提醒] %s -> %s"
            % (self._app_runtime['REMINDERS'].get(kind, kind), text))
        return text, icon

    def _fire_via_island(self, island, kind, text, icon, todo_id, schedule_id,
                         todo_delivery, todo_batch, on_shown, test, on_result):
        """让灵动岛承接。返回 (handled, delivered)。

        handled=False 表示岛已关闭，调用方应继续走宠物气泡。
        """
        ctx = {"text": text, "icon": icon, "kind": kind,
               "todo_id": todo_id, "schedule_id": schedule_id,
               "todo_delivery": todo_delivery,
               "todo_batch": todo_batch,
               "sound": self.reminder_sound_enabled(kind, todo_id),
               "on_shown": on_shown, "test": test, "on_result": on_result}
        self._remind_pending = ctx
        delivered = False
        try:
            blocked, _reason = self._remind_blocked()
            result = (False if blocked or not self._event_delivery_valid(todo_batch)
                      else island.deliver(ctx))
            if result is not None:
                delivered = bool(result)
                if delivered and not test:
                    self._care_last_kind = kind
                    self._care_last_ts = self._app_runtime['time'].time()
                    self._care_last_acked = False
                    if callable(on_shown):
                        on_shown()
                self._finish_reminder_delivery(ctx, shown=delivered)
                return True, delivered
            # 岛已关闭：解除接收锁，交给调用方继续。
            self._remind_pending = None
            return False, False
        except Exception as ex:
            self._finish_reminder_delivery(ctx, shown=delivered)
            self._app_runtime['log']("[灵动岛] 提醒承接失败: %s"
                % self._app_runtime['mask_secrets'](str(ex)),
                self._app_runtime['logging'].WARNING)
            # 关键：delivered=False 时不能让调用方以为「已处理」。
            # 原先这里无条件 return True，导致岛抛异常时提醒**彻底消失**——
            # 调用方看到 handled=True 就不再走宠物气泡，用户完全收不到。
            # 已送达（delivered=True）才返回 handled=True，避免重复提醒；
            # 没送达就交回调用方回落到宠物气泡。
            return (delivered, delivered)

    def _fire_via_pet(self, kind, text, icon, todo_id, schedule_id,
                      todo_delivery, todo_batch, on_shown, test, on_result):
        """原宠物气泡路径。返回 True 表示已接收。"""
        pet = self.main_pet
        if pet is None:
            self._remind_firing = False
            return False

        # 全屏 / 演示模式：不移动、不弹气泡，跳过本轮
        if self._notification_paused():
            self._app_runtime['log']("[提醒] %s 全屏/演示模式 → 跳过" % kind)
            self._remind_firing = False
            return False

        # ---- 记录回位原点（所有拦截判断之后，被拦时不留残留）----
        # 只在为空时记录：提醒进行中（走动/气泡/回位途中）再触发新提醒，
        # 沿用旧原点，不用当前位置覆盖，否则回位会回到半路。
        try:
            if getattr(pet, "remind_origin", None) is None:
                pet.remind_origin = (pet.x(), pet.y())
                pet.remind_user_moved = False
        except Exception:
            pet.remind_origin = None

        ctx = {"text": text, "icon": icon, "kind": kind,
               "todo_id": todo_id, "schedule_id": schedule_id,
               "todo_delivery": todo_delivery,
               "todo_batch": todo_batch,
               "on_shown": on_shown, "test": test, "on_result": on_result}
        self._remind_pending = ctx
        try:
            # 走动被拖拽打断或隐藏冻结时，不能永久占住触发锁。
            self._app_runtime['QTimer'].singleShot(
                10000, lambda c=ctx: self._finish_reminder_delivery(c))
            # 被拖拽中：不移动，直接就地提醒
            if getattr(pet, "dragging", False):
                self._begin_remind_at_pet(pet, ctx)
                return True

            # 隐藏中 → 先显示
            try:
                if not pet.isVisible():
                    pet.show()
                    pet.raise_()
            except Exception as ex:
                self._app_runtime['log']("[提醒] 显示宠物失败: %s" % ex,
                                         self._app_runtime['logging'].WARNING)

            # 原地提醒，动作照常播；旧配置的中央移动开关不再参与。
            self._begin_remind_at_pet(pet, ctx, animate=True)
            return True
        except Exception as ex:
            self._finish_reminder_delivery(ctx)
            self._app_runtime['log']("[提醒] 触发流程失败: %s" % ex,
                                     self._app_runtime['logging'].WARNING)
            return False

    def _finish_reminder_delivery(self, ctx, shown=False):
        """只解除当前这一轮；过期回调不能解除新提醒的触发锁。"""
        if self._remind_pending is not ctx:
            return
        self._remind_pending = None
        self._remind_firing = False
        if shown:
            # 只在实际显示成功后追踪气泡；接收失败不消耗缓冲时间。
            island = getattr(self, "_island", None)
            self._remind_spacing_pet = (island.window if island is not None and island.active
                                       else self.main_pet)
        if not shown:
            try:
                if not ctx.get("test") and self._care is not None and ctx["kind"] in self._app_runtime['CARE_KINDS']:
                    self._care.mark_deferred(ctx["kind"])
                pet = self.main_pet
                if pet is not None:
                    pet.cancel_remind_walk()
                    self._return_pet_after_remind()
            except Exception as ex:
                self._app_runtime['log']("[提醒] 失败流程清理异常: %s" % ex, self._app_runtime['logging'].WARNING)
        callback = ctx.get("on_result")
        if callable(callback):
            callback(shown, "" if shown else "显示前条件改变或窗口暂不可用，请稍后重试")

    def _begin_remind_at_pet(self, pet, ctx, animate=True):
        """宠物已就位：转正面 → 播动作 → 200ms 后弹气泡。

        rest_until 由气泡生命周期控制（见 pet_window 的 _sync_remind_rest），
        不再固定 +5 秒；气泡消失或点按钮并回位完成后才解除。
        """
        if self._remind_pending is not ctx:
            return
        text = ctx["text"]
        icon = ctx["icon"]
        kind = ctx["kind"]
        try:
            pet._interrupt_combo()
            pet.target = None
            pet.raise_()
            # 到达后先转正面
            try:
                pet._set_dir("down")
            except Exception:
                pass
            if animate:
                # 提醒动作：优雅女仆舞，循环播放直到气泡结束（不冷却、不打断）
                if pet._start_frame_anim("idle_maid"):
                    pet._frame_loop = True       # 强制循环，避免播完停住
                    pet._frame_hold = False
                else:
                    pet._play_temp("remind", total=1.6)
        except Exception as ex:
            self._app_runtime['log']("提醒动作失败: %s" % ex, self._app_runtime['logging'].WARNING)

        # 动作先起，200ms 后再弹气泡（让动作先被看见）
        # 防重入：同一份 ctx 只允许显示一次气泡（防止 singleShot 与
        # 立即调用、或走动 on_done 与 singleShot 双触发导致连发多条）
        _shown = {"done": False}

        def _show():
            if self._remind_pending is not ctx:
                return
            if _shown["done"]:
                self._app_runtime['log']("[诊断] %s 重复 _show，已忽略（防重入生效）" % kind)
                return
            _shown["done"] = True
            # 诊断：记录 _show 的调用来源
            try:
                import traceback as _tb
                _st = _tb.extract_stack()
                _fr = ["%s:%d %s" % (self._app_runtime['os'].path.basename(_f.filename),
                                     _f.lineno, _f.name)
                       for _f in _st[:-1]
                       if "dafeiyu-pet" in (_f.filename or "")]
                self._app_runtime['log']("[诊断] %s _show 调用来源: %s"
                    % (kind, " <- ".join(reversed(_fr[-5:])) or "(空)"))
            except Exception:
                pass
            delivered = False
            try:
                # 延迟期间环境可能变化，显示前仍走原来的静默/总开关。
                blocked, _reason = self._remind_blocked()
                if blocked or pet is not self.main_pet or not self._event_delivery_valid(ctx.get("todo_batch")):
                    return
                if ctx.get("test") and (self._capture_hidden or self.reminder_status()["health"][kind]["reason"]):
                    return
                pet.remind_todo_delivery = ctx.get("todo_delivery")
                if self._show_remind_bubble(pet, text, icon, kind,
                                            ctx.get("todo_id"), ctx.get("schedule_id")):
                    delivered = True
                    pet.remind_test = bool(ctx.get("test"))
                    if not ctx.get("test"):
                        self._care_last_kind = kind
                        self._care_last_ts = self._app_runtime['time'].time()
                        self._care_last_acked = False
                        callback = ctx.get("on_shown")
                        if callable(callback):
                            callback()
            except Exception as ex:
                self._app_runtime['log']("提醒气泡失败: %s" % ex, self._app_runtime['logging'].WARNING)
            finally:
                # 气泡已显示（或失败）→ 解除「触发中」标志，
                # 后续由 remind_text 非空继续拦住叠加
                self._finish_reminder_delivery(ctx, shown=delivered)
                self._app_runtime['log']("[诊断] %s 气泡显示完成，_remind_firing 置 False，"
                    "remind_text=%r" % (kind,
                                        getattr(pet, "remind_text", "")[:20]))

        try:
            self._app_runtime['QTimer'].singleShot(200, _show)
        except Exception:
            _show()

    def _show_remind_bubble(self, pet, text, icon, kind, todo_id=None, schedule_id=None):
        """显示加大的提醒气泡（带图标 + 两个按钮），12 秒后自动消失。"""
        try:
            pet.show_remind_bubble(text, icon, kind,
                                   hold=self._app_runtime['REMIND_BUBBLE_HOLD'],
                                   todo_id=todo_id, schedule_id=schedule_id)
            shown = bool(pet.remind_text) and pet._remind_active()
            if shown and not self._app_runtime['TEST_MODE'] and self.reminder_sound_enabled(kind, todo_id):
                try:
                    pet._play_remind_sound()
                except Exception:
                    pass  # 声音失败不影响已经成功显示的文字，也不能重复送达。
            return shown
        except Exception as ex:
            self._app_runtime['log']("提醒气泡失败: %s" % ex, self._app_runtime['logging'].WARNING)
            self.say_main(text)
            return False

    def _return_pet_after_remind(self):
        """提醒结束后走回提醒前的位置（用户拖拽过则不回位）。

        回位完成后才解除 rest_until（气泡期间宠物保持休息）。
        """
        pet = self.main_pet
        if pet is None:
            return
        if getattr(pet, "remind_user_moved", False):
            self._app_runtime['log']("[提醒] 用户拖拽过，取消回位")
            pet.remind_origin = None
            try:
                pet._suppress_turn_lines = False
            except Exception:
                pass
            self._release_remind_rest(pet)
            return
        origin = getattr(pet, "remind_origin", None)
        if not origin:
            try:
                pet._suppress_turn_lines = False
            except Exception:
                pass
            self._release_remind_rest(pet)
            return
        try:
            tx, ty = origin
            pet.remind_origin = None
            # 回位期间禁止转身台词，避免盖掉「知道了」的短回话
            pet._suppress_turn_lines = True
            if not pet._anim_enabled():
                pet.move(int(tx), int(ty))
                pet._clamp_into_work_area()
                pet._suppress_turn_lines = False
                self._release_remind_rest(pet)
                return
            # 回位走动完成后解除 rest（用 on_done，而不是立刻清）
            def _arrived(p=pet):
                p._suppress_turn_lines = False
                self._release_remind_rest(p)
            pet.remind_walk_to(int(tx), int(ty), on_done=_arrived)
        except Exception as ex:
            self._app_runtime['log']("[提醒] 回位失败: %s" % ex, self._app_runtime['logging'].WARNING)
            try:
                pet._suppress_turn_lines = False
            except Exception:
                pass
            self._release_remind_rest(pet)

    def _release_remind_rest(self, pet):
        """解除提醒期间的休息锁（回位完成后调用）。"""
        try:
            # 回位完成 → 解除防重入锁，允许下次提醒确认
            self._ack_inflight = False
        except Exception:
            pass
        try:
            if pet is None:
                return
            # 睡觉状态（rest 远大于现在）不要误清
            now_ms = pet.t * self._app_runtime['TICK']
            if getattr(pet, "_idle_stage", "normal") == "sleep":
                return
            if pet.rest_until > now_ms + 30000:
                return
            pet.rest_until = 0
            pet.update()
        except Exception as ex:
            self._app_runtime['log']("[提醒] 解除休息失败: %s" % ex, self._app_runtime['logging'].DEBUG)

    def _remind_reply(self, pool, key):
        """提醒回话：随机取一条，避免连续重复。"""
        try:
            return self._pick_line(pool, "remind_reply_" + key)
        except Exception:
            return pool[0] if pool else ""

    def _close_test_reminder(self, kind, todo_id=None, schedule_id=None):
        island = getattr(self, "_island", None)
        ctx = island.window.reminder if island is not None else None
        if (ctx and ctx.get("test") and ctx["kind"] == kind
                and ctx.get("todo_id") == todo_id and ctx.get("schedule_id") == schedule_id):
            return True  # 岛由 respond 清理，保持原页面与焦点恢复逻辑。
        pet = self.main_pet
        if (pet is not None and getattr(pet, "remind_test", False)
                and pet.remind_text and pet.remind_kind == kind
                and pet.remind_todo_id == todo_id and pet.remind_schedule_id == schedule_id):
            pet.hide_remind_bubble()
            self._return_pet_after_remind()
            return True
        return False

    def acknowledge_reminder(self, kind, todo_id=None, schedule_id=None, *, todo_delivery=None):
        """点「知道了」：计入今日完成数 + 清零忽略计数 + 播回应动作 + 回位。

        节奏：短回话 → 回应动作（没有素材则轻微蹦跳）→ 动作结束再回位。
        rest_until 在回位完成后才解除（见 _return_pet_after_remind）。

        防重入：同一次提醒的确认只处理一次（防 Enter 自动重复 / 按钮与键盘同时触发）。
        """
        if self._close_test_reminder(kind, todo_id, schedule_id):
            return True
        # 防重入：本轮提醒已确认过就直接返回
        try:
            if getattr(self, "_ack_inflight", False):
                self._app_runtime['log']("[提醒] 忽略重复确认（%s）" % kind)
                return False
            self._ack_inflight = True
        except Exception:
            pass
        try:
            return self._do_acknowledge(kind, todo_id, schedule_id, todo_delivery=todo_delivery)
        except Exception:
            self._ack_inflight = False
            raise

    def _persist_reminder_ack(self, kind, todo_id=None, schedule_id=None, *, todo_delivery=None):
        """条目确认和今日次数一次保存；失败原对象回滚，允许用户重试。"""
        ex = self._rem_extras()
        previous_counts = ex.get("done_today")
        counts = dict(previous_counts or {})
        today = self._app_runtime['datetime'].date.today().isoformat()
        if counts.get("date") != today:
            counts = {"date": today, "water": 0, "stand": 0, "eyes": 0, "todo": 0}
        key = kind if kind in ("water", "stand", "eyes") else "todo"
        counts[key] = int(counts.get(key, 0)) + 1
        ex["done_today"] = counts
        item = None
        entries = ex.get("todos" if todo_id else "schedules") or []
        entry_id = todo_id or schedule_id
        if entry_id:
            item = next((it for it in entries if it.get("id") == entry_id), None)
        if todo_delivery and item is None:
            if previous_counts is None:
                ex.pop("done_today", None)
            else:
                ex["done_today"] = previous_counts
            self._ack_inflight = False
            return False
        previous_item = self._app_runtime['copy'].deepcopy(item) if item is not None else None
        if item is not None:
            if todo_id and self._app_runtime['TE'].is_event(item):
                if not self._app_runtime['TE'].acknowledge(item, todo_delivery, self._app_runtime['time'].time()):
                    if previous_counts is None:
                        ex.pop("done_today", None)
                    else:
                        ex["done_today"] = previous_counts
                    self._ack_inflight = False
                    return False
            elif todo_id:
                item["done"] = item.get("repeat") == "once"
                item["completed_at"] = self._app_runtime['time'].time()
                item.pop("snoozed_until", None)
            elif item.get("repeat") == "once":
                item["done"] = True
                item.pop("snoozed_until", None)
        try:
            saved = self.save_cfg()
        except Exception:
            saved = False
        if saved:
            return True
        if previous_counts is None:
            ex.pop("done_today", None)
        else:
            ex["done_today"] = previous_counts
        if item is not None:
            item.clear()
            item.update(previous_item)
        self._ack_inflight = False
        return False

    def snooze_reminder(self, kind, todo_id=None, schedule_id=None, *, todo_delivery=None):
        """点「稍后再提醒」：按条目保存本次到期时间，不改原有重复时刻。

        防重入：同一次提醒只处理一次（防 Enter 重复 / 按钮与键盘同时触发）。
        """
        if self._close_test_reminder(kind, todo_id, schedule_id):
            return True
        try:
            if getattr(self, "_ack_inflight", False):
                self._app_runtime['log']("[提醒] 忽略重复延后（%s）" % kind)
                return False
            self._ack_inflight = True
        except Exception:
            pass
        mins = self.reminder_snooze_minutes()
        now = self._app_runtime['time'].time()
        deadline = now + mins * 60
        entries = (self._rem_extras().get("todos") or []) if kind == "todo" else (
            (self._rem_extras().get("schedules") or []) if kind == "schedule" else [])
        entry_id = todo_id if kind == "todo" else schedule_id
        if kind == "todo" and todo_delivery and not any(item.get("id") == entry_id for item in entries):
            self._ack_inflight = False
            return False
        for item in entries:
            if item.get("id") == entry_id:
                previous = self._app_runtime['copy'].deepcopy(item)
                if kind == "todo" and self._app_runtime['TE'].is_event(item):
                    if not self._app_runtime['TE'].snooze(item, todo_delivery, deadline):
                        self._ack_inflight = False
                        return False
                else:
                    item["snoozed_until"] = deadline
                    item["done"] = False
                    if kind == "todo":
                        item["completed_at"] = 0.0
                try:
                    saved = self.save_cfg()
                except Exception:
                    saved = False
                if not saved:
                    item.clear()
                    item.update(previous)
                    self._ack_inflight = False
                    return False
                break
        # 关心类：持久化显式延后，不改 last_fire 和每日次数。
        try:
            if self._care is not None and kind in self._app_runtime['CARE_KINDS']:
                if not self._care.snooze_kind(kind, seconds=mins * 60, now=now):
                    self._ack_inflight = False
                    return False
        except Exception as ex:
            self._app_runtime['log']("[关心] 延后记录失败: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].DEBUG)
            self._ack_inflight = False
            return False
        if kind in self._rem_next:
            self._rem_next[kind] = deadline
        self._care_last_acked = True     # 已处理，不算忽略
        if self.main_pet is not None:
            self.main_pet.hide_remind_bubble()
        self._return_pet_after_remind()
        self._say_short(self._remind_reply(self._app_runtime['REMIND_SNOOZE_LINES'], "snooze"))
        self._app_runtime['log']("[提醒] %s 延后 %d 分钟" % (kind, mins))
        self.reminder_state_changed.emit()
        return True

    def _reset_reminder_clock(self):
        """启动/唤醒后重新计时（错过的提醒不堆叠）。"""
        now = self._app_runtime['time'].time()
        self._prepare_schedule_due(now)
        for kind in self._app_runtime['REMINDERS']:
            snoozed = self._care.snoozed_until.get(kind, 0) if self._care is not None else 0
            self._rem_next[kind] = snoozed or (now + self._rem_minutes(kind) * 60)

    def _reminder_spacing_blocked(self):
        """按真实气泡结束留空档；悬停延长也有效，不依赖系统时钟。"""
        previous_pet = self._remind_spacing_pet
        if previous_pet is not None:
            if getattr(previous_pet, "remind_text", ""):
                return True
            self._remind_spacing_pet = None
            self._remind_gap_until = self._app_runtime['time'].monotonic() + self._app_runtime['REMIND_QUEUE_GAP_SEC']
        return self._app_runtime['time'].monotonic() < self._remind_gap_until

    def _due_reminder_entries(self, now, kinds=("todo", "schedule")):
        """共同排序：实际到期时间、同时间待办优先、同类原列表顺序。"""
        if "schedule" in kinds and self.is_enabled("remind_schedule"):
            self._prepare_schedule_due(now)
        entries = []
        ex = self._rem_extras()
        for priority, kind in enumerate(("todo", "schedule")):
            if kind not in kinds or not self.is_enabled("remind_" + kind):
                continue
            for index, item in enumerate(ex.get(kind + "s") or []):
                if not item.get("enabled", True) or item.get("done"):
                    continue
                field = "due" if kind == "todo" else "next_due"
                due = self._app_runtime['TE'].next_deadline(item) if kind == "todo" and self._app_runtime['TE'].is_event(item) else (
                    item.get("snoozed_until") or item.get(field) or 0)
                if not self._app_runtime['_is_number'](due) or not self._app_runtime['math'].isfinite(due) or due <= 0 or now < due:
                    continue
                entries.append((float(due), priority, index, kind, item))
        return sorted(entries, key=lambda entry: entry[:3])

    def _check_reminders(self):
        """每秒检查：按到期时间取最早的一条，空闲时才调度日常关心。"""
        if not self.is_enabled("reminders"):
            return
        now = self._app_runtime['time'].time()
        blocked, _why = self._remind_blocked()

        # 已到期但被拒绝的约定仍占优先级；不让日常关心抢走空档。
        self._care_check_ignored(now)
        entries = self._due_reminder_entries(now)
        if self._remind_firing or self._reminder_spacing_blocked():
            return
        if entries:
            # 最早条目被拒绝也不越过它；下个检查周期再评估实时队列。
            if entries[0][3] == "todo":
                self._check_todos(blocked, now)
            else:
                self._check_schedules(blocked, now)
            return
        self._care_tick(now, blocked)

    def _check_todos(self, blocked, now):
        for due, _priority, _index, _kind, t in self._due_reminder_entries(now, ("todo",)):
            if self._app_runtime['TE'].is_event(t):
                if blocked:
                    return True
                batch = self._app_runtime['TE'].prepare(t, now)
                if batch is None:
                    return False

                def event_shown(item=t, expected=batch):
                    if not any(row is item for row in self._rem_extras().get("todos") or []):
                        return
                    previous = self._app_runtime['copy'].deepcopy(item)
                    if not self._app_runtime['TE'].mark_shown(item, expected, self._app_runtime['time'].time()):
                        return
                    try:
                        saved = self.save_cfg()
                    except Exception:
                        saved = False
                    if not saved:
                        item.clear()
                        item.update(previous)
                        self._app_runtime['log']("[提醒] 事件送达记录保存失败，原计划保留", self._app_runtime['logging'].WARNING)
                    self.reminder_state_changed.emit()

                self._fire_reminder("todo", text=self._app_runtime['TE'].reminder_text(t, batch),
                                    icon=self._app_runtime['REMIND_ICONS']["todo"], todo_id=t["id"],
                                    todo_delivery=batch["delivery"], todo_batch=batch,
                                    on_shown=event_shown)
                return True
            snoozed = float(t.get("snoozed_until") or 0)
            if blocked:
                return True
            body = (t.get("text") or "待办时间到").strip()
            # 待办用固定模板 + 内容替换，保证语气统一
            tmpl = self._pick_line(self._app_runtime['TODO_LINES'], "remind_todo",
                                   pool_name="TODO_LINES")

            def _on_shown(item=t, expected_due=due, was_snoozed=bool(snoozed)):
                # 走动/延迟期间删除或修改的条目不能被旧回调写回。
                if not any(x is item for x in (self._rem_extras().get("todos") or [])):
                    return
                current_due = float(item.get("snoozed_until") or item.get("due") or 0)
                if (not item.get("enabled", True) or item.get("done")
                        or current_due != expected_due):
                    return
                item.pop("snoozed_until", None)
                item["notified_at"] = self._app_runtime['time'].time()
                item["completed_at"] = 0.0
                if item.get("repeat") == "once":
                    item["done"] = True
                elif not was_snoozed or float(item.get("due") or 0) <= self._app_runtime['time'].time():
                    item["due"] = self._next_due(item.get("at") or "12:00", item.get("repeat"))
                self.save_cfg()
                self.reminder_state_changed.emit()

            self._fire_reminder("todo", text=tmpl.replace("{content}", body),
                                icon=self._app_runtime['REMIND_ICONS']["todo"], todo_id=t.get("id"),
                                on_shown=_on_shown)
            return True  # 有到期项；只有显示成功回调才消耗，不越过被拒绝项。
        return False

    def todo_is_presenting(self, todo_id):
        """正在送达/显示的待办不能被重新安排，避免旧提醒确认写入新周期。"""
        pending = getattr(self, "_remind_pending", None)
        if pending and pending.get("todo_id") == todo_id:
            return True
        island = getattr(self, "_island", None)
        if island and island.window.reminder and island.window.reminder.get("todo_id") == todo_id:
            return True
        pet = self.main_pet
        return bool(pet and pet.remind_text and pet.remind_todo_id == todo_id)

    def complete_notified_todo(self, todo_id):
        """补确认已送达的待办，不播放确认动作、不消耗重复待办下一周期。"""
        if self.todo_is_presenting(todo_id):
            return False  # 当前提醒由原确认按钮处理，避免两处重复确认。
        item = next((row for row in self._rem_extras().get("todos") or []
                     if row.get("id") == todo_id), None)
        if item is not None and self._app_runtime['TE'].is_event(item):
            return False  # 新编辑器使用明确的确认实例或完成事件入口。
        if item is None or not item.get("notified_at") or (
                item.get("completed_at", 0) >= item["notified_at"]):
            return False
        if not self._persist_reminder_ack("todo", todo_id=todo_id):
            return False
        self.reminder_state_changed.emit()
        return True

    def _prepare_schedule_due(self, now):
        """旧日程首次适配：从当前分钟起安排，不追发此前的历史约定。"""
        changed = False
        minute_start = self._app_runtime['datetime'].datetime.fromtimestamp(now).replace(
            second=0, microsecond=0).timestamp()
        for item in (self._rem_extras().get("schedules") or []):
            if item.get("done") or float(item.get("next_due") or 0) > 0:
                continue
            item["next_due"] = self._next_due(
                item.get("at") or "12:00", item.get("repeat"), now=minute_start - 0.001)
            changed = True
        if changed:
            self.save_cfg()

    def _check_schedules(self, blocked, now):
        for due, _priority, _index, _kind, it in self._due_reminder_entries(now, ("schedule",)):
            snoozed = float(it.get("snoozed_until") or 0)
            if blocked:
                return True
            line = (it.get("line") or "").strip() or ("%s 时间到啦！" % it.get("name", "定时提醒"))

            def _on_shown(item=it, expected_due=due, expected_snooze=snoozed,
                          expected_rule=(it.get("at"), it.get("repeat"))):
                if not any(x is item for x in (self._rem_extras().get("schedules") or [])):
                    return
                if (not item.get("enabled", True) or item.get("done")
                        or float(item.get("snoozed_until") or 0) != expected_snooze
                        or float(item.get("snoozed_until") or item.get("next_due") or 0) != expected_due
                        or (item.get("at"), item.get("repeat")) != expected_rule):
                    return
                item.pop("snoozed_until", None)
                if item.get("repeat") == "once":
                    item["done"] = True
                else:
                    shown_at = self._app_runtime['time'].time()
                    # 错过多天只补一次；稍后重播不消耗尚未到期的下一周期。
                    if not expected_snooze or float(item.get("next_due") or 0) <= shown_at:
                        item["next_due"] = self._next_due(
                            item.get("at") or "12:00", item.get("repeat"), now=shown_at)
                # 每次成功都落盘；重启同一分钟也不会再次播普通日程。
                self.save_cfg()

            self._fire_reminder("schedule", text=line, icon=self._app_runtime['REMIND_ICON_CLOCK'],
                                schedule_id=it.get("id"), on_shown=_on_shown)
            return True
        return False

    def schedule_is_presenting(self, sid):
        pending = getattr(self, "_remind_pending", None)
        if pending and pending.get("schedule_id") == sid:
            return True
        pet = self.main_pet
        return bool(pet and pet.remind_text and pet.remind_schedule_id == sid)

    def handle_remind_chat(self, text):
        """聊天发送前调用：命中就加一条待办并回执，返回 True 表示已处理。"""
        if not self.is_enabled("remind_todo"):
            return False
        parsed = self.parse_remind_command(text)
        if not parsed:
            return False
        secs, body = parsed
        due = self._app_runtime['time'].time() + secs
        when = self._app_runtime['datetime'].datetime.fromtimestamp(due)
        tid = self.add_todo(body, due, repeat="once",
                            at=when.strftime("%H:%M"))
        if tid is None:
            return False
        mins = secs // 60
        self.say_main("记下了：%d 分钟后提醒你「%s」" % (mins, body))
        return True

    def _done_today(self):
        """取今日计数；跨天自动清零。"""
        ex = self._rem_extras()
        dt = ex.get("done_today")
        if not isinstance(dt, dict):
            dt = {"date": "", "water": 0, "stand": 0, "eyes": 0, "todo": 0}
            ex["done_today"] = dt
        today = self._app_runtime['datetime'].date.today().strftime("%Y-%m-%d")
        if dt.get("date") != today:
            dt["date"] = today
            for k in ("water", "stand", "eyes", "todo"):
                dt[k] = 0
            self.save_cfg()
        return dt

    def _say_short(self, text, hold=REMIND_ACK_HOLD):
        """宠物冒一句短气泡（默认 1.5 秒）。"""
        pet = self.main_pet
        if pet is None or not text:
            return
        try:
            pet.bubble_inner = False
            pet.bubble_text = text
            pet.bubble_until = pet.t * self._app_runtime['TICK'] / 1000.0 + max(0.6, float(hold))
            pet.last_line = text
            # 锁定这段时间：其他来源（转身/动作链/点击回应）不许覆盖这句
            pet._short_line_lock_until = pet.bubble_until
            pet.update()
        except Exception as ex:
            self._app_runtime['log']("[提醒] 短气泡失败: %s" % ex, self._app_runtime['logging'].DEBUG)

    def _check_daily_ritual(self, now=None):
        """早安（06:00~11:30）与晚安（23:30~01:59）每日轻问候，每天各最多一次。

        遵守免打扰、会议/全屏静默，且天气与待办条数由程序确定性拼接。
        """
        try:
            if not self.cfg.get("daily_ritual_enabled", True):
                return ""
            if self._in_dnd() or self._notification_paused():
                return ""
            from petcore import scene_automation as SA
            cur = now or self._app_runtime['datetime'].datetime.now()
            today = cur.strftime("%Y-%m-%d")
            st = self.cfg.get("daily_ritual_state")
            if not isinstance(st, dict):
                st = {}
                self.cfg["daily_ritual_state"] = st

            # 统计未完成待办条数
            todo_data = (self.state.data("todo") or {}) if hasattr(self, "state") else {}
            todos = todo_data.get("todos") if isinstance(todo_data, dict) else []
            pending = sum(1 for t in (todos or []) if isinstance(t, dict) and not t.get("done"))

            msg = ""
            if SA.should_trigger_ritual("morning", st.get("morning_date", ""), today, cur.hour, cur.minute):
                wdata = (self.state.data("weather") or {}) if hasattr(self, "state") else {}
                snap = wdata.get("snapshot") if isinstance(wdata, dict) else None
                msg = SA.build_morning_greeting(
                    city=str(self.cfg.get("city") or ""), weather_snap=snap, todo_count=pending)
                st["morning_date"] = today
            elif SA.should_trigger_ritual("night", st.get("night_date", ""), today, cur.hour, cur.minute):
                msg = SA.build_night_greeting(todo_undone=pending)
                st["night_date"] = today
            if not msg:
                return ""
            self.save_cfg()
            self.say_main(msg)
            vcfg = self.voice_cfg() if hasattr(self, "voice_cfg") else {}
            if vcfg.get("enabled") and vcfg.get("remind_voice", True):
                self.speak_voice(msg, emotion="温柔")
            self._app_runtime['log']("[情景] 每日问候已触发：%s" % msg)
            return msg
        except Exception as ex:
            self._app_runtime['log']("[情景] 每日问候异常: %s" % ex, self._app_runtime['logging'].DEBUG)
            return ""
