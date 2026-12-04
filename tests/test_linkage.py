# -*- coding: utf-8 -*-
"""test_linkage.py — 功能联动回归测试。

覆盖三个真实修复（2026-12 审计发现）：

1. 灵动岛承接失败 → 提醒彻底消失
   `_fire_via_island` 异常时原先无条件 return True，
   调用方以为已处理，不再走宠物气泡 → 用户完全收不到提醒。

2. 语音开关中途切换 → 同一轮对话判定不一致
   `_is_voice_reply_mode` 每次都实时读配置；用户在回复生成中途
   切换顶栏开关，流式阶段按旧值、收尾按新值 → 气泡该建没建/建了又被删。
   修复：轮次开始时算一次存 `_turn_voice_mode`，全程读缓存。

3. 删除待办/日程 → 提醒仍弹出（幽灵提醒）
   `remove_todo` 只删数据，没撤掉正在显示的提醒。
   修复：新增 `_dismiss_reminder_for` / `_dismiss_schedule_reminder_for`。
"""
import pytest

from petcore.app_reminders import ReminderDomain
from petcore.chat_requests import ChatRequestDomain
from petcore.todo_commands import TodoCommands


# ============================================================
# 1. 灵动岛承接失败必须回落
# ============================================================

class _FakeRuntime(dict):
    def __init__(self):
        super().__init__()
        self.logs = []
        self["log"] = lambda m, *a, **k: self.logs.append(str(m))
        self["logging"] = type("L", (), {"WARNING": 30, "ERROR": 40})
        self["time"] = __import__("time")
        self["mask_secrets"] = lambda s: s


class _FakeIsland:
    """可控制 deliver 行为的假岛。"""

    def __init__(self, mode="ok"):
        self.mode = mode
        self.delivered_ctx = None

    def deliver(self, ctx):
        self.delivered_ctx = ctx
        if self.mode == "ok":
            return True
        if self.mode == "reject":
            return False
        if self.mode == "closed":
            return None
        if self.mode == "raise":
            raise RuntimeError("岛炸了")
        return True


class FakeReminderSelf(ReminderDomain):
    def __init__(self, island_mode="ok"):
        self._app_runtime = _FakeRuntime()
        self.cfg = {}
        self._island = _FakeIsland(island_mode)
        self.main_pet = None
        self._remind_pending = None
        self._remind_firing = False
        self._care_last_kind = None
        self._care_last_ts = 0.0
        self._care_last_acked = True
        self._remind_spacing_pet = None

    def _remind_blocked(self):
        return False, ""

    def _event_delivery_valid(self, batch):
        return True

    def _finish_reminder_delivery(self, ctx, shown=False):
        if self._remind_pending is ctx:
            self._remind_pending = None
        self._remind_firing = False

    def reminder_sound_enabled(self, kind, todo_id=None):
        return False


class TestIslandFailureFallback:
    """岛抛异常时必须把 handled 置 False，让调用方回落到宠物气泡。"""

    def _fire(self, mode):
        s = FakeReminderSelf(mode)
        return s._fire_via_island(
            s._island, "water", "该喝水了", "💧", None, None,
            None, None, None, False, None)

    def test_岛正常送达(self):
        handled, delivered = self._fire("ok")
        assert handled is True
        assert delivered is True

    def test_岛拒绝送达_handled仍为True(self):
        """岛明确返回 False 表示「处理了但没送达」，不该回落。"""
        handled, delivered = self._fire("reject")
        assert handled is True
        assert delivered is False

    def test_岛已关闭_handled为False(self):
        """岛关闭（result=None）→ 交回调用方走宠物气泡。"""
        handled, delivered = self._fire("closed")
        assert handled is False
        assert delivered is False

    def test_岛抛异常_必须回落到宠物气泡(self):
        """**核心回归**：岛抛异常时 handled 必须是 False。

        修复前无条件 return True，导致提醒彻底消失。
        """
        handled, delivered = self._fire("raise")
        assert handled is False, (
            "岛抛异常时必须返回 handled=False，否则提醒会彻底消失")
        assert delivered is False

    def test_岛抛异常时记了日志(self):
        s = FakeReminderSelf("raise")
        s._fire_via_island(
            s._island, "water", "该喝水了", "💧", None, None,
            None, None, None, False, None)
        assert any("提醒承接失败" in m for m in s._app_runtime.logs)


# ============================================================
# 2. 语音模式一轮内必须稳定
# ============================================================

class _FakePet:
    def __init__(self, voice_cfg):
        self._voice = dict(voice_cfg)
        self.changed_to = None

    def voice_cfg(self):
        # 模拟「用户中途切换开关」：每次读都返回最新值
        return dict(self._voice)


class FakeChatSelf(ChatRequestDomain):
    def __init__(self, voice_reply=True):
        self.pet = _FakePet({"chat_voice_reply": voice_reply})
        self._turn_is_sing = False
        self._turn_voice_mode = None


class TestVoiceModeStableWithinTurn:
    """一轮对话内，语音模式判定不能因中途切开关而改变。"""

    def test_轮次开始时定死(self):
        s = FakeChatSelf(voice_reply=True)
        s._turn_is_sing = s._resolve_turn_is_sing("普通聊天")
        s._turn_voice_mode = s._resolve_turn_voice_mode(s._turn_is_sing)
        assert s._is_voice_reply_mode() is True

    def test_中途切开关不影响本轮(self):
        """**核心回归**：生成到一半用户切开关，本轮判定不变。"""
        s = FakeChatSelf(voice_reply=True)
        s._turn_is_sing = s._resolve_turn_is_sing("普通聊天")
        s._turn_voice_mode = s._resolve_turn_voice_mode(s._turn_is_sing)
        assert s._is_voice_reply_mode() is True

        # 用户中途把开关关掉
        s.pet._voice["chat_voice_reply"] = False

        # 本轮仍然是语音模式（缓存生效）
        assert s._is_voice_reply_mode() is True, (
            "中途切开关改变了本轮判定——会导致气泡建了又被删")

    def test_下一轮才生效新开关(self):
        s = FakeChatSelf(voice_reply=True)
        s._turn_is_sing = s._resolve_turn_is_sing("聊天")
        s._turn_voice_mode = s._resolve_turn_voice_mode(s._turn_is_sing)
        assert s._is_voice_reply_mode() is True

        # 用户切开关
        s.pet._voice["chat_voice_reply"] = False

        # 新一轮开始：重新计算
        s._turn_is_sing = s._resolve_turn_is_sing("聊天")
        s._turn_voice_mode = s._resolve_turn_voice_mode(s._turn_is_sing)
        assert s._is_voice_reply_mode() is False, "新一轮应该读到新开关值"

    def test_唱歌时永远不是纯语音模式(self):
        s = FakeChatSelf(voice_reply=True)
        s._turn_is_sing = True
        s._turn_voice_mode = s._resolve_turn_voice_mode(True)
        assert s._is_voice_reply_mode() is False

    def test_没走轮次初始化时安全兜底(self):
        """_turn_voice_mode 为 None 时实时读，不能崩。"""
        s = FakeChatSelf(voice_reply=True)
        s._turn_voice_mode = None
        assert s._is_voice_reply_mode() is True

    def test_voice_cfg异常时回落False(self):
        class _Bad:
            def voice_cfg(self):
                raise RuntimeError("坏配置")

        s = FakeChatSelf()
        s.pet = _Bad()
        s._turn_voice_mode = None
        assert s._is_voice_reply_mode() is False


# ============================================================
# 3. 删除待办/日程要撤掉正在显示的提醒
# ============================================================

class _FakeIslandWindow:
    def __init__(self, reminder=None):
        self.reminder = reminder
        self.cleared = 0

    def clear_reminder(self, refresh=True):
        self.cleared += 1
        self.reminder = None


class _FakeIslandHolder:
    def __init__(self, reminder=None):
        self.window = _FakeIslandWindow(reminder)


class _FakePetWin:
    def __init__(self):
        self.remind_text = ""
        self.remind_todo_id = None
        self.remind_schedule_id = None
        self.hidden = 0

    def hide_remind_bubble(self):
        self.hidden += 1


class _FakeApp:
    def __init__(self):
        self._app_runtime = _FakeRuntime()
        self.cfg = {}
        self._island = None
        self.main_pet = None
        self._remind_pending = None
        self._remind_firing = False
        self.saved = 0
        self.state_emits = 0

    def _rem_extras(self):
        return self.cfg.setdefault("remind_extras", {"todos": [], "schedules": []})

    def save_cfg(self):
        self.saved += 1
        return True

    class _Sig:
        def emit(self):
            pass

    @property
    def reminder_state_changed(self):
        return self._Sig()


class FakeTodoSelf(TodoCommands):
    def __init__(self):
        self.app = _FakeApp()


class TestDismissOnDelete:
    """删除待办/日程时，正在显示的提醒必须一并撤掉。"""

    def test_删除待办_岛上的提醒被撤(self):
        s = FakeTodoSelf()
        s.app.cfg["remind_extras"] = {
            "todos": [{"id": "t1", "text": "喝水"}],
            "schedules": [],
        }
        s.app._island = _FakeIslandHolder(
            {"todo_id": "t1", "text": "喝水", "kind": "todo"})

        assert s.remove_todo("t1") is True
        assert s.app._island.window.cleared == 1, "岛上的提醒没被撤掉"

    def test_删除待办_宠物气泡被撤(self):
        s = FakeTodoSelf()
        s.app.cfg["remind_extras"] = {
            "todos": [{"id": "t1", "text": "喝水"}], "schedules": []}
        pet = _FakePetWin()
        pet.remind_text = "喝水"
        pet.remind_todo_id = "t1"
        s.app.main_pet = pet

        assert s.remove_todo("t1") is True
        assert pet.hidden == 1, "宠物气泡没被撤掉"
        assert pet.remind_text == ""
        assert pet.remind_todo_id is None

    def test_删除待办_待发队列被清(self):
        s = FakeTodoSelf()
        s.app.cfg["remind_extras"] = {
            "todos": [{"id": "t1", "text": "喝水"}], "schedules": []}
        s.app._remind_pending = {"todo_id": "t1", "text": "喝水"}
        s.app._remind_firing = True

        assert s.remove_todo("t1") is True
        assert s.app._remind_pending is None
        assert s.app._remind_firing is False

    def test_删除别的待办_不影响当前提醒(self):
        s = FakeTodoSelf()
        s.app.cfg["remind_extras"] = {
            "todos": [{"id": "t1"}, {"id": "t2"}], "schedules": []}
        s.app._island = _FakeIslandHolder(
            {"todo_id": "t2", "kind": "todo"})

        assert s.remove_todo("t1") is True
        assert s.app._island.window.cleared == 0, "删 t1 不该动 t2 的提醒"

    def test_删除日程_岛上的提醒被撤(self):
        s = FakeTodoSelf()
        s.app.cfg["remind_extras"] = {
            "todos": [], "schedules": [{"id": "s1", "text": "开会"}]}
        s.app._island = _FakeIslandHolder(
            {"schedule_id": "s1", "text": "开会", "kind": "todo"})

        assert s.remove_schedule("s1") is True
        assert s.app._island.window.cleared == 1

    def test_删除日程_宠物气泡被撤(self):
        s = FakeTodoSelf()
        s.app.cfg["remind_extras"] = {
            "todos": [], "schedules": [{"id": "s1"}]}
        pet = _FakePetWin()
        pet.remind_text = "开会"
        pet.remind_schedule_id = "s1"
        s.app.main_pet = pet

        assert s.remove_schedule("s1") is True
        assert pet.hidden == 1
        assert pet.remind_schedule_id is None

    def test_保存失败时不撤销提醒(self):
        """配置没存成功就不该动提醒（待办还在）。"""
        s = FakeTodoSelf()
        s.app.cfg["remind_extras"] = {
            "todos": [{"id": "t1"}], "schedules": []}
        s.app._island = _FakeIslandHolder({"todo_id": "t1"})
        s.app.save_cfg = lambda: False

        assert s.remove_todo("t1") is False
        assert s.app._island.window.cleared == 0

    def test_没有岛和宠物时不崩(self):
        s = FakeTodoSelf()
        s.app.cfg["remind_extras"] = {
            "todos": [{"id": "t1"}], "schedules": []}
        s.app._island = None
        s.app.main_pet = None
        assert s.remove_todo("t1") is True
