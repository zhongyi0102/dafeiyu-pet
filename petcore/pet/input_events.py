# -*- coding: utf-8 -*-
"""input_events.py — 桌宠鼠标/触摸/键盘交互事件处理（从 pet/window.py 拆出）。"""
import random
import time
from PySide6.QtCore import Qt, QPoint
from PySide6.QtWidgets import QWidget
from petcore.consts import *  # noqa: F401,F403

def leaveEvent(self, e):
    if self.remind_hover:
        self.remind_hover = False
    QWidget.leaveEvent(self, e)

def _zone_at(self, pt):
    left = self.win_mx
    right = self.width() - self.win_mx
    if pt.x() < left or pt.x() > right:
        return "none"
    top = BUBBLE_H + MARGIN
    if pt.y() < top or pt.y() > top + self.cur_h:
        return "none"
    rel = (pt.y() - top) / max(1, self.cur_h)
    if rel < 0.32:
        return "head"
    if rel < 0.55:
        return "face"
    return "body"

def _role_touch_line(self, kind: str):
    from petcore.pet import outfits as _OF
    from petcore.pet import social as _PS
    return _PS.pick_role_touch_line(_OF.outfit_role(self.current_outfit_id()), kind)

def _play_touch_voice(self, kind: str):
    vc = getattr(getattr(self, "app", None), "_voice_coordinator", None)
    if vc is not None and hasattr(vc, "play_touch_reaction"):
        vc.play_touch_reaction(kind)

def _touch_head(self):
    log("[触摸] 摸头")
    self.mark_interact()
    _play_touch_voice(self, "head_pat")
    self.jump_t = 0.0
    self.app.chat_paused = False
    rline = self._role_touch_line("head_pat") or ""
    from petcore.pet import tactile_feedback as _TF
    res = _TF.handle_pet_tactile(self, part="head", override_line=rline)
    if not res.get("handled"):
        act, clines = self._pick_slot_anim("head_pat", ("shy", "happy_jump"))
        self._play_temp(act, total=3.2, squash=True) if act else self._play_temp("pat", total=1.5)
        self.emit_emotion_particles("heart", count=4)
        self.say(rline if rline else (random.choice(clines) if clines else self.app._pick_line(
            PAT_LINES, "pat", pool_name="PAT_LINES")))
    if hasattr(self.app, "notify_pet_pampered"):
        self.app.notify_pet_pampered(self)

def _touch_poke(self):
    log("[触摸] 戳脸")
    self.mark_interact()
    _play_touch_voice(self, "poke")
    self.food_panel.hide()
    self.jump_t = 0.0
    self.app.chat_paused = False
    rline = self._role_touch_line("poke") or ""
    from petcore.pet import tactile_feedback as _TF
    rapid = _TF.track_rapid_poke(self)
    part = "rapid_poke" if rapid >= _TF.RAPID_POKE_THRESHOLD else "cheek"
    res = _TF.handle_pet_tactile(self, part=part, rapid_count=rapid, override_line="" if part == "rapid_poke" else rline)
    if not res.get("handled"):
        self._play_temp("poke", total=1.2)
        _pool = self.app._aff_pick("poke") or POKE_LINES
        self.say(rline if rline else self.app._pick_line(_pool, "poke", pool_name="POKE_LINES"))

def _start_stroke(self):
    log("[触摸] 抚摸")
    self.mark_interact()
    _play_touch_voice(self, "stroke")
    self._play_temp("stroke", total=1.6)
    self.jump_t = 0.0
    now = time.time()
    if now - self._touch_cd >= 1.8:
        self._touch_cd = now
        _pool = self.app._aff_pick("stroke") or STROKE_LINES
    self.say(self.app._pick_line(_pool, "stroke",
                                 pool_name="STROKE_LINES"))

def _update_stroke(self, e):
    """在鱼身上按住轻微来回移动 = 抚摸（不拖动窗口）。返回 True 表示正在抚摸。"""
    st = self._stroke
    if st is None:
        return False
    if st["active"]:
        self._play_temp("stroke", total=1.6)
        self.update()
        return True
    if self._press_zone != "body":
        return False
    x = e.globalPosition().toPoint().x()
    dx = x - st["last_x"]
    st["last_x"] = x
    if abs(dx) < 1.2:
        return False
    st["travel"] += abs(dx)
    d = 1 if dx > 0 else -1
    if st["dir"] != 0 and d != st["dir"]:
        st["rev"] += 1
        if st["rev"] >= STROKE_REVERSALS and st["travel"] <= STROKE_MAX_TRAVEL:
            st["active"] = True
            self._start_stroke()
            self.update()
            return True
    st["dir"] = d
    return False

# ---------- 鼠标事件 ----------
def _in_bubble_area(self, pt):
    """只命中实际绘制的气泡，不把顶部空白或缩放后的下半部算错。"""
    try:
        return bool(self.bubble_text and self.t * TICK / 1000.0 < self.bubble_until
                    and getattr(self, "_speech_rect", QRectF()).contains(QPointF(pt)))
    except Exception:
        return False


def _hit_unread_badge(self, pt):
    """命中主动搭话未读留痕角标（气泡收起且存在未读时有效）。"""
    try:
        if int(getattr(self, "proactive_unread_count", 0) or 0) <= 0:
            return False
        rect = getattr(self, "_unread_badge_rect", None)
        if rect is None:
            return False
        return bool(rect.contains(QPointF(pt)))
    except Exception as ex:
        log("[主动] 未读角标命中检测失败: %s" % ex, logging.DEBUG)
        return False

def keyPressEvent(self, e):
    """提醒气泡期间的键盘操作：Enter = 知道了，Esc = 稍后。"""
    try:
        if self.remind_text:
            k = e.key()
            if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._ack_via_keyboard("know")
                return
            if k == Qt.Key.Key_Escape:
                self._ack_via_keyboard("snooze")
                return
    except Exception as ex:
        log("[提醒] 键盘处理失败: %s: %s"
            % (type(ex).__name__, ex), logging.DEBUG)
    QWidget.keyPressEvent(self, e)

def _ack_via_keyboard(self, which):
    """键盘触发与点按钮完全等价（共用 acknowledge/snooze 逻辑）。"""
    try:
        kind = self.remind_kind
        if not kind:
            return
        if which == "know":
            self.app.acknowledge_reminder(
                kind, self.remind_todo_id, self.remind_schedule_id,
                todo_delivery=self.remind_todo_delivery)
        else:
            self.app.snooze_reminder(
                kind, self.remind_todo_id, self.remind_schedule_id,
                todo_delivery=self.remind_todo_delivery)
    except Exception as ex:
        log("[提醒] 键盘确认失败: %s: %s"
            % (type(ex).__name__, ex), logging.WARNING)

def mousePressEvent(self, e):
    # 主动搭话气泡或未读留痕角标：点一下 → 进聊天页并把这句话带进上下文
    pt = e.position().toPoint()
    if (e.button() == Qt.MouseButton.LeftButton
            and (self._in_bubble_area(pt) or self._hit_unread_badge(pt))):
        try:
            if self.app._on_proactive_clicked():
                return      # 已处理，不再触发拖拽/戳脸
        except Exception as ex:
            log("[主动] 点击气泡或留痕失败: %s" % ex, logging.DEBUG)
        btxt = str(getattr(self, "bubble_text", "") or "").strip()
        if btxt and callable(getattr(self.app, "open_quick_talk", None)):
            self.app.open_quick_talk(self, seed_bubble=btxt)
            return
    # 提醒中被拖拽 → 取消回位，以用户拖到的位置为准
    if self.remind_origin is not None and e.button() == Qt.MouseButton.LeftButton:
        self.remind_user_moved = True
        self.cancel_remind_walk()
    # 回应动作播放期间被拖/点 → 打断，取消待回位
    if e.button() == Qt.MouseButton.LeftButton:
        try:
            if hasattr(self.app, "_cancel_pending_return"):
                self.app._cancel_pending_return()
                self.remind_user_moved = True
        except Exception:
            pass
    # 提醒气泡按钮优先（点按钮不触发宠物交互）
    if e.button() == Qt.MouseButton.LeftButton and self.remind_text:
        hit = self._hit_remind_button(e.position().toPoint())
        if hit == "know":
            self.app.acknowledge_reminder(self.remind_kind,
                                          self.remind_todo_id,
                                          self.remind_schedule_id,
                                          todo_delivery=self.remind_todo_delivery)
            return
        if hit == "snooze":
            self.app.snooze_reminder(self.remind_kind,
                                     self.remind_todo_id,
                                     self.remind_schedule_id,
                                     todo_delivery=self.remind_todo_delivery)
            return
        if hit == "mute":
            self.app.mute_care_kind(self.remind_kind)
            return
    if e.button() == Qt.MouseButton.LeftButton:
        self.last_press_pos = e.globalPosition().toPoint()
        self.dragging = False
        self.drag_start_pos = e.globalPosition().toPoint()
        self._press_gpos = e.globalPosition().toPoint()
        self.app.chat_paused = True
        # 触摸手势
        self._press_zone = self._zone_at(e.position().toPoint())
        gx = e.globalPosition().toPoint().x()
        self._stroke = {"active": False, "last_x": gx, "dir": 0, "rev": 0, "travel": 0}
        self._register_face_press()

def _register_face_press(self):
    """脸上快速连点计数（第 3 下起算戳脸；双击也计一次）"""
    now = time.time()
    self._face_clicks = [t for t in self._face_clicks if now - t < 1.2]
    if self._press_zone != "face":
        self._poke_pending = False
        return
    self._face_clicks.append(now)
    self._poke_pending = len(self._face_clicks) >= 3

def mouseMoveEvent(self, e):
    # 提醒气泡悬停检测（暂停倒计时）
    if self.remind_text:
        try:
            hover = self._hit_remind_button(e.position().toPoint()) is not None
            if not hover:
                bubble = self._remind_rects()[0]
                hover = bubble.contains(QPointF(e.position().toPoint()))
            self.remind_hover = bool(hover)
        except Exception:
            self.remind_hover = False
    if e.buttons() & Qt.MouseButton.LeftButton and self.drag_start_pos is not None:
        delta = e.globalPosition().toPoint() - self.drag_start_pos
        # 在身上轻微来回移动 = 抚摸，不拖窗口
        if not self.dragging and self._update_stroke(e):
            return
        if not self.dragging and delta.manhattanLength() > DRAG_THRESHOLD:
            self._begin_action_transition()
            self.dragging = True
            # 被打断：停止连招/转身，切到「被抓起」姿势
            self._interrupt_combo()
            self._turn_interrupt(transition=False)
            self.mark_interact()
            self.action = None
            self.action_t = 0.0
            self._temp_resume_frame = None
            self._squash_pending = False
            from petcore.pet import tactile_feedback as _TF
            _TF.apply_physics_feel(self, "lift")
            # 有「被抓起」素材就播它（循环），没有则保持原样
            if not self._start_frame_anim("drag", transition=False):
                self._stop_frame_anim(transition=False)
            self.drag_offset = e.globalPosition().toPoint() - QPoint(self.x(), self.y())
            if self._physics_feature_on():
                # 进入拖拽：用「按下点」算抓取偏移，之后由 tick 里的弹簧平滑追随
                press = self._press_gpos or self.drag_start_pos or e.globalPosition().toPoint()
                self._begin_drag_spring(press)
        if self.dragging:
            if self._dragging_physics:
                self._drag_to(e.globalPosition().toPoint())
            elif self.drag_offset is not None:
                # 物理已关闭：退回原始硬贴拖动
                self.move(e.globalPosition().toPoint() - self.drag_offset)
            if abs(delta.x()) > 10:
                self._set_dir("left" if delta.x() < 0 else "right", 1 if delta.x() < 0 else -1)
            self.update()

def mouseReleaseEvent(self, e):
    if e.button() == Qt.MouseButton.LeftButton:
        if self.dragging:
            self._begin_action_transition()
            self.dragging = False
            self.drag_offset = None
            self.drag_start_pos = None
            self.target = None
            self._turn_interrupt(transition=False)
            self.chain_elapsed = 0.0
            if not self._start_frame_anim(self.chain_action, transition=False):
                self._stop_frame_anim(transition=False)
            self.rest_until = self.t * TICK + random.randint(6000, 14000)
            # 甩抛：最近 100ms 速度决定初速度；速度太小原地放下
            if self._dragging_physics:
                thrown = self._release_drag_physics()
            else:
                self._body_state()
                thrown = False
            if not thrown:
                self._set_dir("down", 1)
                self._maybe_play_edge_peek_anim()
            perch_spoken = False
            if hasattr(self, "_on_perch_manual_drag_end"):
                perch_spoken = bool(self._on_perch_manual_drag_end())
            if not perch_spoken and random.random() < 0.5:
                self.say(random.choice(DRAG_LINES))
            self.app.chat_paused = False
            self._stroke = None
            # 位置记忆：松手后 2 秒写盘（甩抛的落点会在物理 tick 里更新，
            # 防抖期间再动会重置计时，最终记的是稳定后的位置）
            self._schedule_pos_save()
            if hasattr(self, "mark_manual_placed"):
                self.mark_manual_placed(20.0)
            if not thrown and hasattr(self.app, "trigger_pet_social"):
                self.app.trigger_pet_social(self, manual=True)
        elif self._stroke is not None and self._stroke.get("active"):
            # 抚摸结束
            self._stroke = None
            self.app.chat_paused = False
            self._play_temp("stroke", total=0.7)
        elif self._poke_pending:
            # 脸部快速连点（第 3 下起）→ 戳脸；即使这一下同时被算作双击也优先戳脸
            self._click_timer.stop()
            self._face_clicks = []
            self._poke_pending = False
            self._stroke = None
            self._touch_poke()
        elif time.time() - self._dbl_guard < 0.15:
            # 双击（喂食）的第二下抬起，不再当单击处理
            self._stroke = None
            self.app.chat_paused = False
        else:
            zone = self._press_zone
            self._last_click_zone = zone
            self._stroke = None
            if zone == "head":
                self._click_timer.stop()
                self._touch_head()
            else:
                self._click_timer.start(280)  # 等双击判定；单击则回嘴
        self.last_press_pos = None
        self.drag_start_pos = None

def mouseDoubleClickEvent(self, e):
    if e.button() == Qt.MouseButton.LeftButton:
        self._click_timer.stop()
        self._dbl_guard = time.time()
        self._register_face_press()
        if self._poke_pending:
            # 已经是快速连点 → 这次算戳脸，不弹喂食
            return
        log("[触摸] 双击喂食")
        self.food_panel.popup_at(self.x() + self.width() / 2, self.y() + BUBBLE_H)

def _on_single_click(self):
    """单击：有未读主动搭话时直接接续聊天；否则随机回应动作。"""
    if int(getattr(self, "proactive_unread_count", 0) or 0) > 0:
        try:
            if self.app._on_proactive_clicked():
                self.app.chat_paused = False
                return
        except Exception as ex:
            log("[主动] 单击宠物接续主动搭话失败: %s" % ex, logging.DEBUG)
    log("[触摸] 单击")
    self.mark_interact()
    self._interrupt_combo()
    self._turn_interrupt()
    if not self.app.is_enabled("click_response"):
        # 关闭点击回应：只轻轻蹦一下，不播动作和台词
        self.jump_t = 1.0
        self.app.chat_paused = False
        return
    if self._try_belly_click():
        return
    from petcore.pet import tactile_feedback as _TF
    rapid = _TF.track_rapid_poke(self)
    if rapid >= _TF.RAPID_POKE_THRESHOLD:
        _TF.handle_pet_tactile(self, part="rapid_poke", rapid_count=rapid)
        self.app.chat_paused = False
        return
    names = [n for n in CLICK_RESPONSES if n != self.last_click_action]
    if not names:
        names = list(CLICK_RESPONSES)
    name = random.choice(names)
    self.last_click_action = name
    spec = CLICK_RESPONSES[name]
    self._play_temp(name, total=spec["duration"], squash=True)
    rline = self._role_touch_line("click")
    self.say(rline if rline else random.choice(spec["lines"]))
    _play_touch_voice(self, "click")
    self.app.chat_paused = False

def on_food(self, food):
    self.food_panel.hide()
    self.jump_t = 0.6
    self.emit_emotion_particles("heart", count=5)
    lines = FOOD_LINES.get(food, ["好吃！"])
    self.say(random.choice(lines))
    _play_touch_voice(self, "feed")
    # 播对应的吃饭动画（画师原画）
    act = FOOD_ANIM.get(food)
    if act and self._frame_list(act):
        duration = float(ACTIONS.get(act, {}).get("duration", 10.0))
        self._play_temp(act, total=duration)
    self.mark_interact()
    if hasattr(self.app, "notify_pet_fed"):
        self.app.notify_pet_fed(self, food)
    if hasattr(self.app, "notify_pet_pampered"):
        self.app.notify_pet_pampered(self)

def contextMenuEvent(self, e):
    self.app.build_menu(self).exec(e.globalPos())

