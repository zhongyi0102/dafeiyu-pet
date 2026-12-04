# -*- coding: utf-8 -*-
"""test_reminder_gate.py — 提醒门控测试。

被测：petcore/app_reminders.py 的 _fire_gate / _fire_prepare_line

这是**防止提醒骚扰用户**的核心路径。判错了的后果：
  - 门控太松：免打扰时段还在弹、一秒弹十条
  - 门控太紧：该提醒的不提醒，用户以为功能坏了

重点覆盖实际踩过的坑：
  「气泡是延迟 200ms 才显示的，所以不能只看 pet.remind_text，
    必须用独立的 _remind_firing 标志」——早期只看 remind_text
    导致 200ms 窗口内能叠出多个气泡。
"""
import pytest

from petcore.app_reminders import ReminderDomain


class _FakeRuntime(dict):
    """假的 _app_runtime：提供 log 与常量。"""

    def __init__(self):
        super().__init__()
        self.logs = []
        self["log"] = self._log
        self["REMIND_LINES"] = {
            "water": ["该喝水了。", "补充点水分吧。"],
            "stand": ["起来走两步。"],
        }
        self["REMIND_ICONS"] = {"water": "💧", "stand": "🧍"}
        self["REMIND_ICON_CLOCK"] = "⏰"
        self["REMINDERS"] = {"water": "喝水提醒", "stand": "久坐提醒"}

    def _log(self, msg, *args, **kwargs):
        self.logs.append(str(msg))


class FakeSelf(ReminderDomain):
    """最小假 self。"""

    def __init__(self, *, enabled=True, dnd=False, spacing=False,
                 firing=False, pet_remind_text="", has_pet=True):
        self._app_runtime = _FakeRuntime()
        self.cfg = {}
        self._enabled = enabled
        self._dnd = dnd
        self._spacing = spacing
        self._remind_firing = firing
        self.main_pet = _FakePet(pet_remind_text) if has_pet else None

    # --- 被测方法依赖的三个门控 ---
    def is_enabled(self, name):
        return self._enabled

    def _in_dnd(self):
        return self._dnd

    def _reminder_spacing_blocked(self):
        return self._spacing

    def _pick_line(self, pool, key, pool_name=None):
        """假实现：从池里取第一条（真实现有去重/轮转逻辑）。"""
        return pool[0] if pool else ""

    def _care_live_line(self, kind):
        """假实现：实时生成不可用（返回 None 走固定池）。"""
        return None


class _FakePet:
    def __init__(self, remind_text):
        self.remind_text = remind_text


# ============================================================
# _fire_gate：四道门控
# ============================================================

class TestFireGate:
    """门控顺序：功能开关 → 免打扰 → 间隔 → 防叠加。"""

    def test_全部门控通过_放行(self):
        s = FakeSelf()
        assert s._fire_gate("water") is True

    def test_功能关闭_拦截(self):
        s = FakeSelf(enabled=False)
        assert s._fire_gate("water") is False
        assert any("功能关闭" in m for m in s._app_runtime.logs)

    def test_免打扰时段_拦截(self):
        s = FakeSelf(dnd=True)
        assert s._fire_gate("water") is False
        assert any("免打扰" in m for m in s._app_runtime.logs)

    def test_间隔未到_拦截(self):
        s = FakeSelf(spacing=True)
        assert s._fire_gate("water") is False

    def test_触发中_拦截(self):
        """_remind_firing=True 表示上一轮还在走流程。"""
        s = FakeSelf(firing=True)
        assert s._fire_gate("water") is False
        assert any("_remind_firing" in m for m in s._app_runtime.logs)

    def test_已有气泡在显示_拦截(self):
        """pet.remind_text 非空表示气泡正显示。"""
        s = FakeSelf(pet_remind_text="该喝水了")
        assert s._fire_gate("water") is False

    def test_门控顺序_功能关闭优先于免打扰(self):
        """功能关了就不该再判免打扰（日志会乱）。"""
        s = FakeSelf(enabled=False, dnd=True)
        s._fire_gate("water")
        assert any("功能关闭" in m for m in s._app_runtime.logs)
        assert not any("免打扰" in m for m in s._app_runtime.logs)

    def test_无宠物实例_不崩(self):
        """main_pet 为 None 时（启动早期）不能抛异常。"""
        s = FakeSelf(has_pet=False)
        assert s._fire_gate("water") is True

    def test_宠物缺remind_text属性_不崩(self):
        class _Bare:
            pass

        s = FakeSelf()
        s.main_pet = _Bare()
        assert s._fire_gate("water") is True


# ============================================================
# 回归：延迟显示导致的叠加 bug
# ============================================================

class TestDelayedBubbleRegression:
    """回归：气泡延迟 200ms 显示，不能用 remind_text 判叠加。

    bug 场景：提醒触发后 200ms 内气泡还没上屏，
    pet.remind_text 仍是空 → 只看它的门控会放行第二次提醒
    → 用户看到两个气泡叠在一起。

    修复：加了独立的 _remind_firing 标志，触发瞬间就置 True。
    """

    def test_触发中标志能拦住第二次(self):
        # 模拟：第一次提醒刚开始，气泡还没显示
        s = FakeSelf(firing=True, pet_remind_text="")
        assert s._fire_gate("water") is False, (
            "气泡还没显示时，_remind_firing 必须拦住第二次")

    def test_标志与气泡任一为真都拦(self):
        cases = [
            (True, ""),          # 只有标志
            (False, "有气泡"),   # 只有气泡
            (True, "有气泡"),    # 都有
        ]
        for firing, text in cases:
            s = FakeSelf(firing=firing, pet_remind_text=text)
            assert s._fire_gate("water") is False, (
                "firing=%s text=%r 应该拦截" % (firing, text))

    def test_两者都假才放行(self):
        s = FakeSelf(firing=False, pet_remind_text="")
        assert s._fire_gate("water") is True


# ============================================================
# _fire_prepare_line：台词与图标准备
# ============================================================

class TestFirePrepareLine:
    """给定 text 就原样用；没给就从池里挑；未知 kind 有兜底。"""

    def test_给定文本原样保留(self):
        s = FakeSelf()
        text, _icon = s._fire_prepare_line("water", "自定义台词", None, False)
        assert text == "自定义台词"

    def test_自动补图标(self):
        s = FakeSelf()
        _text, icon = s._fire_prepare_line("water", "x", None, False)
        assert icon == "💧"

    def test_显式图标优先(self):
        s = FakeSelf()
        _text, icon = s._fire_prepare_line("water", "x", "🔥", False)
        assert icon == "🔥"

    def test_未知kind用时钟图标(self):
        s = FakeSelf()
        _text, icon = s._fire_prepare_line("不存在的类型", "x", None, False)
        assert icon == "⏰"

    def test_test模式走固定池(self):
        """test=True 时不调实时生成，直接用固定台词池。"""
        s = FakeSelf()
        text, _icon = s._fire_prepare_line("water", None, None, True)
        assert text in s._app_runtime["REMIND_LINES"]["water"]

    def test_未知kind有兜底台词(self):
        s = FakeSelf()
        text, _icon = s._fire_prepare_line("不存在的类型", None, None, True)
        assert text, "必须有兜底台词，不能返回空"
