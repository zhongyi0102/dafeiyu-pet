# -*- coding: utf-8 -*-
"""灵动岛控制器（从 island.py 拆出）。"""
import datetime
import html
import threading
import time
from PySide6.QtCore import Qt, QTimer, QObject, QRect, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication
from petcore.consts import (
    REMIND_TITLES, REMIND_BUBBLE_HOLD, TEST_MODE, APP_DIR, log, mask_secrets,
)
import petcore.island.folia_sync as folia_sync
from petcore.island.folia_bridge import FoliaNowPlaying
from petcore.island.state import IslandState
from petcore.island.layout import placement, select_screen, screen_identity
from petcore.island.avoidance import WindowsAvoidance
from petcore.todo.manager import TodoManagerWindow, todo_rows
from petcore.weather_service import FRESH_SECONDS
from petcore.bluetooth_service import BluetoothService
from petcore.island.todo_table import snooze_stamp, todo_display_fields
from petcore.island import actions

ISLAND_KINDS = frozenset(("todo", "water", "stand", "eyes"))


def _screen_area(screen):
    """该屏幕的可用工作区（逻辑坐标）。屏幕为 None 时返回主屏，仍无则空矩形。"""
    screen = screen or QApplication.primaryScreen()
    return screen.availableGeometry() if screen else QRect()


class IslandSignals(QObject):
    display_changed = Signal()



class IslandController:
    def __init__(self, app):
        self.app = app
        self.state = IslandState(APP_DIR)
        self.signals = IslandSignals(app)
        self.bluetooth = BluetoothService(app, test_mode=TEST_MODE)
        self._folia_bridge = None
        self._folia_now_playing = FoliaNowPlaying()
        self._folia_poll_lock = threading.Lock()
        self._folia_last_poll_ts = 0.0
        self._folia_poll_interval = 1.5
        self._folia_synced_active = False
        from petcore.island import IslandWindow
        self.window = IslandWindow(self)
        self.bluetooth.changed.connect(self._publish_bluetooth_state)
        self._todo_snapshot = None
        self._active_todo_count = 0
        self.todo_manager = None
        self._temporary_hidden = False
        self._placement_key = None
        self._last_refresh = 0.0
        self._weather_view_id = 0
        self._weather_city = None
        self._weather_busy_city = None
        self._responding = False
        self._reminder_feedback = ""
        self._reminder_feedback_until = 0.0
        self.avoidance = WindowsAvoidance()
        self.timer = QTimer(app)
        self.timer.timeout.connect(self.tick)
        QApplication.instance().aboutToQuit.connect(self.stop)
        QApplication.instance().aboutToQuit.connect(self.bluetooth.close)
        self._screens = []
        qt_app = QApplication.instance()
        qt_app.screenAdded.connect(self._screens_changed)
        qt_app.screenRemoved.connect(self._screens_changed)
        qt_app.primaryScreenChanged.connect(self._screens_changed)
        self._screens_changed()
        app.state.reminder_changed.connect(self._on_reminder_state_changed)
        app.state.todo_changed.connect(self._on_todo_state_changed)
        app.state.weather_changed.connect(self._on_weather_state_changed)
        app.state.bluetooth_changed.connect(self._on_bluetooth_state_changed)
        self._publish_bluetooth_state()
        self.refresh()
        self._on_weather_state_changed(app.state.snapshot("weather"))
        self.window.show_bluetooth(app.state.data("bluetooth"))
        if self.state.data["enabled"] and not TEST_MODE:
            self.start()

    @property
    def active(self):
        return bool(self.window.remind_text)

    @property
    def _editing(self):
        manager = self.todo_manager
        return manager is not None and manager.isVisible() and manager.form.dirty

    def animations_on(self):
        return self.app.main_pet is not None and self.app.main_pet._anim_enabled()

    def target_screen(self):
        pet = self.app.main_pet
        return select_screen(QApplication.screens(), QApplication.primaryScreen(),
                             pet.screen() if pet is not None else None, self.state.data["display"])

    def screen_choices(self):
        primary = QApplication.primaryScreen()
        return [(screen_identity(screen), "%s · %d × %d%s" % (
            screen.model() or screen.name(), screen.geometry().width(), screen.geometry().height(),
            " · 主屏" if screen == primary else "")) for screen in QApplication.screens()]

    def _screens_changed(self, *_args):
        screens = QApplication.screens()
        for screen in screens:
            if screen not in self._screens:
                screen.geometryChanged.connect(self._display_geometry_changed)
                screen.availableGeometryChanged.connect(self._display_geometry_changed)
                screen.logicalDotsPerInchChanged.connect(self._display_geometry_changed)
        self._screens = screens
        self._display_geometry_changed()

    def _display_geometry_changed(self, *_args):
        self.window.place()
        screen = self.window._screen
        self._placement_key = (screen, _screen_area(screen)) if screen else None
        self.signals.display_changed.emit()

    def set_display_options(self, changes):
        try:
            self.state.set_display(changes)
        except OSError:
            log("[灵动岛] 显示设置保存失败，状态未改变")
            return False
        self._display_geometry_changed()
        return True

    def set_theme(self, value):
        try:
            self.state.set_theme(value)
        except OSError:
            log("[灵动岛] 主题保存失败，状态未改变")
            return False
        self.window.apply_theme()
        self.signals.display_changed.emit()
        return True

    def set_avoidance_options(self, changes):
        try:
            self.state.set_avoidance(changes)
        except OSError:
            log("[灵动岛] 避让设置保存失败，状态未改变")
            return False
        if not self.state.data["avoidance"]["enabled"]:
            self.window.set_avoiding(False)
        elif self.window.isVisible():
            self._sync_avoidance()
        self.signals.display_changed.emit()
        return True

    def _sync_avoidance(self):
        if self.window._position_gesture is not None:
            return  # 手势期间固定现有外形，免打扰/截图隐藏仍由外层 tick 优先处理。
        options = self.state.data["avoidance"]
        if not options["enabled"] or not options["apps"]:
            self.window.set_avoiding(False)
            return
        if not self.window.isVisible():
            return
        screen = self.target_screen()
        if screen is None:
            self.window.set_avoiding(False)
            return
        area = _screen_area(screen)
        collapsed = placement((area.x(), area.y(), area.width(), area.height()), self.state.data["display"])
        window = self.window
        result = self.avoidance.check(int(window.winId()),
                                      (window.x(), window.y(), window.width(), window.height()),
                                      collapsed, window.devicePixelRatioF(), options["apps"])
        if result is not None:  # 自身设置/岛/托盘取得焦点时保持原状态，避免收起展开抖动。
            window.set_avoiding(result)

    def play_reminder_sound(self, kind):
        # 使用原宠物的音色数据，不改 remind_kind，也不启动第二套声音服务。
        if TEST_MODE:
            return
        pet = self.app.main_pet
        if pet is None:
            return
        try:
            import winsound
            freq, duration, amplitude = pet.REMIND_SOUNDS.get(kind, pet.REMIND_SOUNDS["_neutral"])
            data = pet._remind_wav_bytes(freq, duration, amplitude)
            winsound.PlaySound(data, winsound.SND_MEMORY | winsound.SND_ASYNC)
        except Exception:
            pass

    def start(self):
        if TEST_MODE:
            return
        self._temporary_hidden = False
        self.window._last_tick = time.monotonic()
        from petcore.proactive.engine import screen_locked
        if self.app._capture_hidden or self.app._notification_paused() or screen_locked():
            self._temporary_hidden = True
            self.window.hide()
            self.timer.start(1000)
            return
        self.window.place()
        screen = self.window._screen
        self._placement_key = (screen, _screen_area(screen)) if screen else None
        self.window.show()
        self.app.apply_capture_exclude(self.window)
        self._sync_avoidance()
        self.timer.start(1000)

    def stop(self):
        self.bluetooth.pause()
        self.timer.stop()
        if hasattr(self.window, "music_page"):
            self.window.music_page.stop_playback()
        self.window.hide()
        self.window.clear_reminder(refresh=False)
        self.window.set_avoiding(False)
        self._temporary_hidden = False

    def refresh_music(self):
        """翻唱完成或外部更新后刷新灵动岛歌单页。"""
        try:
            if hasattr(self.window, "music_page"):
                self.window.music_page.refresh()
        except Exception:
            pass

    def _apply_folia_snapshot(self, snap):
        return folia_sync.apply_folia_snapshot(self, snap)

    def _maybe_poll_folia(self):
        return folia_sync.maybe_poll_folia(self, APP_DIR)

    def control_folia(self, action: str, *, value=None) -> bool:
        return folia_sync.control_folia(self, APP_DIR, action, value=value)

    def play_folia_playlist(self, name: str) -> bool:
        return folia_sync.play_folia_playlist(self, APP_DIR, name)

    def play_folia_track(self, track: dict) -> bool:
        return folia_sync.play_folia_track(self, APP_DIR, track)

    def refresh_folia_queue(self) -> bool:
        return folia_sync.refresh_folia_queue(self, APP_DIR)

    def on_capsule_control(self, control_name: str) -> bool:
        return self.control_folia(control_name)

    def play_track(self, track_id_or_path: str) -> bool:
        """供聊天秒播调用：在灵动岛歌单中播放指定曲目。"""
        try:
            if hasattr(self.window, "music_page"):
                ok = bool(self.window.music_page.play_track(track_id_or_path))
                if ok and hasattr(self.window, "set_music_source"):
                    self.window.set_music_source("cover", user_action=False)
                return ok
        except Exception as exc:
            log("[灵动岛] 播放本地翻唱曲目失败: %s" % exc)
        return False

    def toggle_enabled(self):
        enabled = not self.state.data["enabled"]
        try:
            self.state.set_enabled(enabled)
        except OSError:
            log("[灵动岛] 开关保存失败，状态未改变")
            return
        if enabled:
            self.start()
        else:
            self.stop()

    def open(self, page=None):
        if not self.state.data["enabled"]:
            try:
                self.state.set_enabled(True)
            except OSError:
                log("[灵动岛] 启用保存失败，状态未改变")
                return
        self.window.select_segment(page)
        if not TEST_MODE:
            self.start()
            self.window.set_expanded(True)
            # 只有用户主动从菜单打开时取得焦点；自动提醒不抢焦点。
            if self.window.isVisible():
                self.window.activateWindow()
                self.window.header.setFocus()

    def tick(self):
        from petcore.proactive.engine import screen_locked
        blocked = self.app._capture_hidden or self.app._notification_paused() or screen_locked()
        if blocked and not self._temporary_hidden:
            self._temporary_hidden = True
            self.window.hide()
            self.window.clear_reminder(refresh=False)
        elif not blocked and self._temporary_hidden:
            self._temporary_hidden = False
            self.window._last_tick = time.monotonic()
            if self.state.data["enabled"]:
                self.window.set_expanded(False)
                self.window.show()
                self.refresh()
        if not self.window.isVisible():
            return  # 隐藏时不重建列表、不重绘内容、不发起网络请求
        if self._reminder_feedback and time.monotonic() >= self._reminder_feedback_until:
            self._reminder_feedback = ""
            self.refresh()
        screen = self.target_screen()
        placement_key = (screen, _screen_area(screen)) if screen else None
        if placement_key != self._placement_key:
            self._placement_key = placement_key
            self.window.place()
        self._sync_avoidance()
        self.window.pulse()
        self.sync_bluetooth()
        self._maybe_poll_folia()
        if self.window.expanded and time.monotonic() - self._last_refresh >= 10:
            self.refresh()

    def selected_todo(self):
        selected = self.window.todos.currentItem()
        if selected is None:
            return None
        todo_id = selected.data(Qt.ItemDataRole.UserRole)
        return next((item for item in self.app.state.data("todo").get("todos") or ()
                     if item.get("id") == todo_id), None)

    def add_todo(self):
        return self.open_todo_manager(new=True)

    def quick_add_todo(self, text):
        return actions.quick_add_todo(self, text)

    def complete_todo(self, todo_id):
        return actions.complete_todo(self, todo_id)

    def edit_todo(self, entry=None):
        return actions.edit_todo(self, entry)

    def checkin_health(self, kind):
        return actions.checkin_health(self, kind)

    def open_todo_manager(self, todo_id=None, *, new=False, kind="todo"):
        if self.todo_manager is None:
            self.todo_manager = TodoManagerWindow(self.app)
        return self.todo_manager.present(todo_id, new=new, kind=kind)

    def sync_todo_capture(self, hidden):
        if self.todo_manager is not None:
            self.todo_manager.sync_capture(hidden)

    def refresh(self):
        """对外门面：全量刷新（tick、初始加载、城市与状态变化共用）。"""
        self._last_refresh = time.monotonic()
        self._refresh_weather_domain()
        todo_changed = self._refresh_todo_domain()
        health_changed, todo_side_changed = self._refresh_health_domain()
        self._refresh_header_and_place(todo_changed or todo_side_changed, health_changed)

    def _refresh_weather_domain(self):
        """天气域：只在城市变了时同步缓存，不额外查询。"""
        city = self.weather_city()
        if city != self._weather_city:
            self.show_weather(self.app.state.data("weather").get("snapshot"), "缓存")

    def _refresh_todo_domain(self):
        """待办域：投影 + 快照 diff + 控件显隐/计数文案。返回列表是否变化。"""
        pending = todo_rows(self.app.state.data("todo").get("todos") or (), "pending")
        active_todos = len(pending)
        self._active_todo_count = active_todos
        rows = pending[:3]
        now = time.time()
        displays = [(row.get("id"), todo_display_fields(row, now)) for row in rows]
        snapshot = tuple((todo_id, tuple(fields.items())) for todo_id, fields in displays)
        changed = snapshot != self._todo_snapshot
        if changed:
            self._todo_snapshot = snapshot
            self.window.todos.fill(displays)
        self.window.todos.setVisible(True)
        self.window.todo_empty.setVisible(not rows)
        self.window.todo_count.setVisible(bool(rows))
        self.window.todo_hint.hide()
        self.window.todo_count.setText("待处理 %d 项%s" % (
            active_todos, " · 显示最近3项" if active_todos > 3 else ""))
        return changed

    def _refresh_health_domain(self):
        """健康域：健康状态 + 待办暂缓文案。返回 (健康是否变化, 待办侧文案是否变化)。"""
        health_before = self.window.health_display_snapshot()
        todo_status_before = self.window.todo_status.text()
        self._refresh_health_status()
        todo_changed = todo_status_before != self.window.todo_status.text()
        health_changed = health_before != self.window.health_display_snapshot()
        return health_changed, todo_changed

    def _refresh_header_and_place(self, todo_changed=False, health_changed=False):
        """页头文案 + 折叠态播控按钮显隐 + 当前页变化时重算放置。"""
        active_todos = self._active_todo_count
        controls, playing = [], False
        if self.window.reminder:
            summary = "大肥鱼 · %s" % REMIND_TITLES.get(self.window.reminder["kind"], "提醒")
        else:
            fallback = "大肥鱼 · %s" % (
                self._reminder_feedback if time.monotonic() < self._reminder_feedback_until
                else "待办 %d · 健康提醒" % active_todos)
            summary, controls, playing = folia_sync.resolve_header_capsule(self, fallback)
        self.window.set_header_summary(summary)
        if hasattr(self.window, "set_capsule_controls"):
            self.window.set_capsule_controls(controls, playing=playing)
        page = self.window.tabs.currentWidget()
        page_changed = (todo_changed if page is self.window.todo_page
                        else health_changed if page is self.window.health_page else False)
        if page_changed and self.window.expanded and self.window._position_gesture is None:
            self.window.place()

    def handle_header_click(self) -> bool:
        """折叠态点击顶栏且命中未读陪伴留痕时直达聊天窗或成长日志。"""
        if self.window.expanded or self.window.reminder:
            return False
        try:
            from petcore.island.companion_sync import handle_island_companion_click
            return bool(handle_island_companion_click(self.app))
        except Exception as exc:
            log("[灵动岛] 处理陪伴留痕点击失败: %s" % exc)
            return False

    def _on_reminder_state_changed(self, _snapshot):
        if self.window.isVisible():
            # 只更新提醒领域（健康 + 待办暂缓文案），不重算天气或待办投影，不触发网络查询。
            health_changed, todo_side_changed = self._refresh_health_domain()
            self._refresh_header_and_place(todo_side_changed, health_changed)

    def _on_todo_state_changed(self, _snapshot):
        if self.window.isVisible():
            # 只更新待办投影，不覆盖桌宠中的编辑草稿，也不重算健康与天气。
            todo_changed = self._refresh_todo_domain()
            self._refresh_header_and_place(todo_changed, False)

    def _refresh_health_status(self):
        status = self.app.state.data("reminder")
        reasons = [status["health"][kind]["reason"] for kind in ("water", "stand", "eyes")]
        common_reasons = {"提醒总开关关闭", "免打扰时段中", "截图期间暂停显示", "锁屏",
                          "空闲/离开", "全屏/演示模式", "提醒编辑中", "已有提醒显示中",
                          "翻唱中", "语音播放中", "聊天输入中", "全局静默中",
                          "启动保护中", "等待当前提醒间隔结束"}
        health_reminder = self.window.reminder and self.window.reminder["kind"] in ("water", "stand", "eyes")
        shared = reasons[0] if len(set(reasons)) == 1 and reasons[0] in common_reasons and not health_reminder else ""
        self.window.health_reason.setText(shared + " · 健康提醒暂停" if shared else "")
        self.window.health_reason.setVisible(bool(shared))
        minutes = int(status.get("snooze_minutes") or self.app.reminder_snooze_minutes())
        self.window.later.setText("稍后 %d 分钟" % minutes)
        self.window.later.setAccessibleName("稍后 %d 分钟再提醒" % minutes)
        self.window.later.setToolTip("延后本次提醒；到时仍遵守免打扰、每日上限和原队列规则。")
        if self.window.reminder and self.window.reminder.get("test"):
            self.window.later.setText("关闭测试（不延后）")
            self.window.later.setAccessibleName("关闭测试，不修改延后时间")
            self.window.later.setToolTip("仅关闭预览；Esc 也不会延后正式提醒。")
        for kind, title in (("water", "喝水"), ("stand", "起身"), ("eyes", "护眼")):
            value = status["health"][kind]
            state = {"本类提醒关闭": "已关闭", "提醒间隔尚未到时": "等待下次提醒",
                     "等待当前提醒间隔结束": "等待提醒间隔", "本次延后尚未到时": "已延后",
                     "等待原队列重试": "暂缓，等待重试"}.get(value["reason"], value["reason"])
            state = state or "已开启 · 按规则提醒"
            if shared:
                state = "已关闭" if shared == "提醒总开关关闭" else "已暂停"
            if self.window.reminder and self.window.reminder["kind"] == kind:
                state = "正在提醒"
            interval = self.window.health_intervals[kind]
            interval.setText("每 %d 分钟" % value["minutes"])
            interval.setAccessibleName(title + "提醒间隔 · " + interval.text())
            metrics = "今日显示 %d / %d · 已确认 %d" % (
                value["shown"], value["cap"], value["confirmed"])
            detail = ""
            if value["snoozed_until"]:
                if value["snoozed_until"] <= time.time():
                    detail = "延后已到时间，等待规则允许"
                    if not value["reason"]:
                        state = "延后已到时间，等待提醒"
                else:
                    detail = "延后至 %s" % snooze_stamp(value["snoozed_until"])
            primary, secondary = self.window.health_labels[kind]
            primary.setText('<b>%s</b>　<span style="font-size: %dpx;">%s</span>' % (
                html.escape(title), round(12 * (self.window._scale or 1)), html.escape(state)))
            primary.setAccessibleName(title + "提醒 · " + state)
            secondary.setText(metrics + ("\n" + detail if detail else ""))
            secondary.setAccessibleName(secondary.text())
            explanation = title + "提醒 · " + state + "\n" + interval.text() + "\n" + secondary.text()
            primary.setToolTip(explanation)
            secondary.setToolTip("今日显示为实际送达次数/每日上限；确认只表示收到，不代表完成健康活动。")
            if hasattr(self.window, "health_cards"):
                self.window.health_cards.update_progress(kind, value)
        todo_reason = ("提醒总开关关闭" if not status["enabled"] else
                       "待办提醒关闭" if not status["todo_on"] else status["pause_reason"])
        self.window.todo_status.setText("暂缓提醒：" + todo_reason if todo_reason else "")
        self.window.todo_status.setVisible(bool(todo_reason))
        self.window.todo_status.setAccessibleDescription(self.window.todo_status.text())
        self.window.todos.setToolTip("单击事项或用方向键选择后按 Enter，在桌宠中编辑。")

    def deliver(self, ctx):
        if not self.state.data["enabled"] or ctx["kind"] not in ISLAND_KINDS:
            return None  # 没启用/未选种类：继续原气泡
        if self.app._capture_hidden or TEST_MODE:
            return False
        self._sync_avoidance()  # 细线不算实际送达；原队列保留到期项，未耗用 on_shown。
        return self.window.show_reminder(ctx)

    def respond(self, action):
        ctx = self.window.reminder
        if ctx is None or self._responding or action not in ("know", "snooze"):
            return
        self._responding = True
        try:
            operation = self.app.acknowledge_reminder if action == "know" else self.app.snooze_reminder
            saved = operation(ctx["kind"], ctx.get("todo_id"), ctx.get("schedule_id"),
                              todo_delivery=ctx.get("todo_delivery"))
        except Exception as error:
            saved = False
            log("[灵动岛] 提醒操作失败：%s" % mask_secrets(str(error)))
        finally:
            self._responding = False
        if not saved:
            self.window._response_failed = True
            self.window.alert_title.setText("操作未完成，请重试；原提醒保留")
            self.window._remaining = float(REMIND_BUBBLE_HOLD)
            self.window._last_tick = time.monotonic()
            return
        view = self.window._reminder_view or {}
        response_had_focus = self.window.know.hasFocus() or self.window.later.hasFocus()
        keep_expanded = view.get("expanded", False)
        if ctx.get("test"):
            message = "测试已关闭，正式记录未改变"
        elif action == "snooze":
            deadline = self.app.reminder_snoozed_until(ctx["kind"], ctx.get("todo_id"), ctx.get("schedule_id"),
                                                     todo_delivery=ctx.get("todo_delivery"))
            message = "已延后至 %s" % snooze_stamp(deadline) if deadline else "本次提醒已延后"
        else:
            message = "本次提醒已确认" if ctx.get("todo_delivery") else (
                "本次待办已确认完成" if ctx["kind"] == "todo" else "本次提醒已确认")
        self._reminder_feedback = message
        self._reminder_feedback_until = time.monotonic() + 3.0
        self.window.clear_reminder()
        if not keep_expanded:
            self.window.set_expanded(False)
        elif response_had_focus:
            focus = view.get("focus")
            if focus is not None and focus.isVisible() and self.window.isAncestorOf(focus):
                focus.setFocus(Qt.FocusReason.OtherFocusReason)
            else:
                self.window.header.setFocus(Qt.FocusReason.OtherFocusReason)
        self.refresh()

    def weather_city(self):
        return str(self.app.state.data("weather").get("city") or "").strip()

    def _on_weather_state_changed(self, snapshot):
        self.show_weather(snapshot.data.get("snapshot"), "缓存")

    def weather_action(self):
        if not self.weather_city():
            return self.open_weather_settings()
        self.query_weather()

    def open_weather_settings(self):
        result = self.app.open_weather_settings()
        self.refresh()  # 原城市对话框保存/取消后立即同步，不额外查询天气。
        return result

    def query_weather(self):
        city = self.weather_city()
        if not city:
            return self.weather_action()
        if self._weather_busy_city == city:
            return
        if TEST_MODE:
            return
        if city != self._weather_city:
            self.show_weather(self.app.state.data("weather").get("snapshot"), "缓存")
        self._weather_busy_city = city
        self.window.weather_button.setEnabled(False)
        self.window.weather_button.setText("查询中…")
        self.window.weather_message.setText("正在查询天气…")
        self.window.weather_message.show()
        self.window.fit_data_page(self.window.weather_page)
        self._weather_view_id += 1
        request_id = self._weather_view_id
        def done(snapshot, message):
            if request_id != self._weather_view_id:
                return
            self._weather_busy_city = None
            if city != self.weather_city():
                snapshot = self.app.state.data("weather").get("snapshot")
                message = "城市已改变，请刷新"
            self.show_weather(snapshot, message)
        try:
            self.app._weather_service.request(city, done, force=True)
        except Exception:
            done(self.app.state.data("weather").get("snapshot"), "查询未能启动，请重试。")

    def _maybe_alert_severe_weather(self, snapshot):
        """恶劣天气或极端温度时通过桌宠轻提醒（同一预警 6 小时冷却，受免打扰保护）。"""
        if not isinstance(snapshot, dict):
            return
        desc = str(snapshot.get("description") or "")
        city = str(snapshot.get("city") or "")
        temp = snapshot.get("temperature")
        severe_words = ("暴雨", "雷暴", "台风", "暴雪", "冰雹", "沙尘暴", "大雾", "冻雨")
        hit = next((w for w in severe_words if w in desc), "")
        msg = ""
        tag = ""
        if hit:
            tag = hit
            msg = "%s外面%s呢，出门一定要带好伞注意安全哦～" % (city, desc)
        elif temp is not None:
            try:
                tv = float(temp)
                if tv <= 2.0:
                    tag = "cold"
                    msg = "%s今天只有 %g°C，好冷哦，多穿点别冻着啦～" % (city, tv)
                elif tv >= 37.0:
                    tag = "hot"
                    msg = "%s今天高达 %g°C，出门注意防晒多喝水呀～" % (city, tv)
            except Exception:
                pass
        if not msg:
            return
        import time as _t
        now = _t.time()
        hist = getattr(self, "_weather_alert_ts", None)
        if hist is None:
            hist = {}
            self._weather_alert_ts = hist
        key = (city, tag)
        if (now - hist.get(key, 0.0)) < 21600.0:
            return
        hist[key] = now
        w = getattr(self, "window", None)
        if w is not None and hasattr(w, "_pet_gentle_alert"):
            w._pet_gentle_alert(msg)

    def show_weather(self, snapshot, message=""):
        city = self.weather_city()
        if city != self._weather_city:
            self._weather_view_id += 1
            self._weather_busy_city = None
        self._weather_city = city
        # 换城市后只使用对应缓存，不能把上一个城市温度当作新城市展示。
        if snapshot is not None and snapshot.get("city") != city:
            snapshot = self.app.state.data("weather").get("snapshot")
        if not city:
            snapshot, message = None, ""
        window = self.window
        window.weather_button.setText("设置城市" if not city else "查询中…" if self._weather_busy_city else "刷新")
        window.weather_button.setAccessibleName("在桌宠中设置天气城市" if not city else "刷新天气")
        window.weather_button.setEnabled(not self._weather_busy_city)
        window.weather_settings.setVisible(bool(city))
        for row, *_labels in window.forecast_rows:
            row.hide()
        window.weather_city.setText(snapshot["city"] if snapshot else city or "未设置城市")
        window.weather_temperature.setVisible(snapshot is not None)
        window.forecast_empty.hide()
        window.weather_message.setText(message if message and message != "缓存" else "")
        window.weather_message.setVisible(bool(window.weather_message.text()))
        if snapshot is None:
            window.weather.setText("在桌宠中设置城市后即可查询。" if not city else
                                   "暂无天气数据，请稍后刷新。" if message and message != "缓存" else
                                   "暂无天气数据，点击刷新查询。")
            window.weather_extra.hide()
            window.forecast.hide()
            window.set_weather_warning(bool(message and message != "缓存"))
            window.weather_status.setText("城市由桌宠设置" if not city else
                                          "暂无可用数据 · wttr.in" if message and message != "缓存" else
                                          "尚未查询 · wttr.in")
            window.fit_data_page(window.weather_page)
            return
        window.weather.setText(snapshot.get("description") or "天气现象未知")
        self._maybe_alert_severe_weather(snapshot)
        window.weather_temperature.setText('%g<span style="font-size: %dpx; font-weight: 400;">°C</span>' % (
            snapshot["temperature"], round(18 * (window._scale or 1))))
        window.weather_temperature.setAccessibleName("当前温度 %g 摄氏度" % snapshot["temperature"])
        details = []
        if "feels_like" in snapshot:
            details.append("体感 %g°" % snapshot["feels_like"])
        if "humidity" in snapshot:
            details.append("湿度 %g%%" % snapshot["humidity"])
        window.weather_extra.setText(" · ".join(details))
        window.weather_extra.setVisible(bool(details))
        today = datetime.date.today().isoformat()
        days = [row for row in snapshot["days"] if row["date"] >= today]
        tomorrow = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
        for values, row in zip(window.forecast_rows, days):
            widget, day, date, condition, rain, temperature = values
            relative_day = ("今天" if row["date"] == today else "明天" if row["date"] == tomorrow
                            else "周" + "一二三四五六日"[datetime.date.fromisoformat(row["date"]).weekday()])
            day.setText(relative_day)
            date.setText(row["date"][5:] if row["date"][:4] == today[:4] else row["date"])
            condition.setText(row["description"])
            rain.setText("降雨最高 %g%%" % row["rain"] if "rain" in row else "")
            rain.setVisible("rain" in row)
            temperature.setText("%g～%g°" % (row["low"], row["high"]))
            widget.show()
        window.forecast.setVisible(bool(days))
        if not days:
            window.forecast_empty.setText("缓存中无当前日期的预报，请刷新。")
            window.forecast_empty.show()
        date = datetime.datetime.fromtimestamp(snapshot["fetched_at"])
        stamp = date.strftime("%m-%d %H:%M" if date.year == datetime.date.today().year else "%Y-%m-%d %H:%M")
        stale = time.time()-snapshot["fetched_at"] >= FRESH_SECONDS
        warning = bool(message and message != "缓存") or stale
        status = "上次更新 %s · %s" % (stamp, "过期缓存，非实时" if stale else
                                      "保留缓存，非实时" if message and message != "缓存" else
                                      "缓存" if message == "缓存" else "wttr.in")
        window.set_weather_warning(warning)
        window.weather_status.setText(status)
        window.fit_data_page(window.weather_page)

    def _bluetooth_visible(self):
        return (self.window.isVisible() and self.window.expanded and
                self.window.tabs.currentWidget() is self.window.bluetooth_page)

    def sync_bluetooth(self, entering=False):
        if not hasattr(self, "window"):
            return
        if not self._bluetooth_visible():
            self.bluetooth.pause()
            self._publish_bluetooth_state()
            return
        if entering:
            self.window.show_bluetooth(self.app.state.data("bluetooth"))
        self.bluetooth.request()

    def _publish_bluetooth_state(self):
        self.app.state.publish("bluetooth", self.bluetooth.state())

    def _on_bluetooth_state_changed(self, snapshot):
        if self._bluetooth_visible():
            self.window.show_bluetooth(snapshot.data)

    def query_bluetooth(self):
        if self._bluetooth_visible():
            self.bluetooth.request(force=True)

    def open_bluetooth_settings(self):
        if not TEST_MODE:
            if not QDesktopServices.openUrl(QUrl("ms-settings:bluetooth")):
                self.bluetooth.message = "无法打开系统蓝牙设置，请在 Windows 设置中手动打开。"
                self.bluetooth.changed.emit()
