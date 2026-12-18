# -*- coding: utf-8 -*-
"""delivery_channels.py — 提醒多通道投递适配器（灵动岛横幅、桌宠气泡与回归走位，零 Qt，从 app_reminder_delivery.py 拆出）。"""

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

