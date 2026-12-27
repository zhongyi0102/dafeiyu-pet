# -*- coding: utf-8 -*-
"""tests/test_seasonal_and_reminder_policy.py — 切片 B 策略回归。

覆盖：
  1. 节日台词跨重启持久化 + 4 小时冷却 + 每日 2 次上限；
  2. _care_candidates 不再产出独立 chat 候选；
  3. 待办/日程必须送达 vs 生活关心实时生成失败静默跳过并释放 _remind_firing；
  4. 记忆回访优先大模型自然生成（保留核心事件名）与无模型回落。

全部使用 tmp_path 与 DFY_TEST_MODE=1 隔离，绝不碰真实数据。
"""
import datetime as real_datetime
import json
import logging
import os
import time

import pytest

from petcore.app.seasonal import SeasonalDomain
from petcore.todo.app_reminders import ReminderDomain


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    monkeypatch.setenv("DFY_APP_DIR", str(app_dir))
    return app_dir


# ============================================================
# 1. 节日台词防刷屏
# ============================================================

class _FakeDateTime:
    def __init__(self, now):
        self._now = now

    def now(self):
        return self._now


class _FakeDate:
    def __init__(self, d):
        self._d = d

    def today(self):
        return self._d


class _FakeDatetimeModule:
    def __init__(self, now):
        self.datetime = _FakeDateTime(now)
        self.date = _FakeDate(now.date())


class _FakeSeasonal(SeasonalDomain):
    def __init__(self, app_dir, now):
        self._app_runtime = {
            "APP_DIR": str(app_dir),
            "datetime": _FakeDatetimeModule(now),
            "time": time,
            "log": self._log,
            "logging": logging,
            "FESTIVAL_MD": {
                "圣诞节": {"md": "12-25", "ahead": 0, "span": 1, "after": 0},
            },
            "LUNAR_FESTIVAL_DATES": {},
            "FESTIVAL_LINES": {"圣诞节": ["圣诞快乐！"]},
            "BIRTHDAY_LINES": [],
            "SEASONAL_EFFECTS": {},
            "SEASONAL_DEFAULT_ON": True,
            "SEASONAL_AUTO_COOLDOWN": 60,
        }
        self.cfg = {}
        self.logs = []
        self.said = []
        self.main_pet = None

    def _log(self, msg, *args, **kwargs):
        self.logs.append(str(msg))

    def is_enabled(self, name):
        return True

    def say_main(self, text):
        self.said.append(text)

    def _pick_line(self, pool, key, pool_name=None):
        return pool[0] if pool else ""

    def _in_window(self, d, md, win):
        md_now = d.strftime("%m-%d")
        return (md_now == md, "当天" if md_now == md else None)


class TestFestivalAntiSpam:
    def test_跨重启持久化_四小时冷却_每日两次上限(self, tmp_path):
        app_dir = tmp_path / "app"
        app_dir.mkdir(exist_ok=True)
        state_file = app_dir / "data" / "state" / "festival_state.json"

        # 第一次启动：说 1 次并落盘
        t0 = real_datetime.datetime(2026, 12, 25, 8, 0, 0)
        s1 = _FakeSeasonal(app_dir, t0)
        s1._festival_startup_say()
        assert len(s1.said) == 1
        assert state_file.exists()
        state = json.loads(state_file.read_text(encoding="utf-8"))
        assert state["date"] == "2026-12-25"
        assert state["count"] == 1
        assert state["last_ts"] == pytest.approx(t0.timestamp())

        # 模拟重启（新实例）：2 小时后仍不足 4 小时 → 静默跳过
        s2 = _FakeSeasonal(app_dir, real_datetime.datetime(2026, 12, 25, 10, 0, 0))
        s2._festival_startup_say()
        assert s2.said == []
        assert any("4 小时" in m for m in s2.logs)

        # 整点检查同样受冷却限制（11:00 整点，不足 4 小时）
        s2_hourly = _FakeSeasonal(app_dir, real_datetime.datetime(2026, 12, 25, 11, 0, 0))
        s2_hourly._festival_hourly_check()
        assert s2_hourly.said == []
        assert any("4 小时" in m for m in s2_hourly.logs)

        # 满 4 小时后：允许第 2 次
        s3 = _FakeSeasonal(app_dir, real_datetime.datetime(2026, 12, 25, 12, 0, 0))
        s3._festival_startup_say()
        assert len(s3.said) == 1
        state = json.loads(state_file.read_text(encoding="utf-8"))
        assert state["count"] == 2

        # 同日再触发（20:00）：达到每日 2 次上限 → 静默跳过
        s4 = _FakeSeasonal(app_dir, real_datetime.datetime(2026, 12, 25, 20, 0, 0))
        s4._festival_startup_say()
        assert s4.said == []
        assert any("上限" in m for m in s4.logs)
        assert json.loads(state_file.read_text(encoding="utf-8"))["count"] == 2

        # 跨天自动归零
        s5 = _FakeSeasonal(app_dir, real_datetime.datetime(2026, 12, 26, 8, 0, 0))
        s5._festival_startup_say()
        # 12-26 不在圣诞窗口内（ahead=0/after=0），验证状态已跨天归零需直接查门控
        allowed, st, _why = s5._festival_allowed(
            real_datetime.datetime(2026, 12, 26, 8, 0, 0))
        assert allowed is True
        assert st["date"] == "2026-12-26"
        assert st["count"] == 0

    def test_整点检查满四小时后可再说一次(self, tmp_path):
        app_dir = tmp_path / "app"
        app_dir.mkdir(exist_ok=True)
        t0 = real_datetime.datetime(2026, 12, 25, 8, 0, 0)
        s = _FakeSeasonal(app_dir, t0)
        s._festival_startup_say()
        assert len(s.said) == 1

        s2 = _FakeSeasonal(app_dir, real_datetime.datetime(2026, 12, 25, 12, 1, 0))
        s2._festival_hourly_check()
        assert len(s2.said) == 1


# ============================================================
# 2. _care_candidates 不再产出独立 chat 提醒
# ============================================================

class _FakeMemory:
    def __init__(self, items=None):
        self.items = list(items or [])
        self.marked = []

    def pending_revisits(self):
        return list(self.items)

    def mark_revisited(self, mid):
        self.marked.append(mid)


class _FakeCandidates(ReminderDomain):
    def __init__(self, app_dir):
        self._app_runtime = {
            "APP_DIR": str(app_dir),
            "CARE_KINDS": {
                "chat": {"daily_max": 8},
                "memory": {"daily_max": 2},
                "water": {"daily_max": 10},
            },
            "REMINDERS": {"water": "喝水提醒"},
            "DEFAULT_REMIND_MIN_BY_KIND": {"water": 45},
            "log": lambda *a, **k: None,
            "logging": logging,
            "calc_daily_max": lambda *a, **k: 5,
        }
        self.cfg = {}
        self.memory = _FakeMemory([{"id": 1}])

    def proactive_cfg(self):
        return {"enabled": True, "cooldown_min": 20}

    def _rem_on(self, kind):
        return True

    def _rem_minutes(self, kind):
        return 45

    def _rem_extras(self):
        return {}


class TestCareCandidates:
    def test_不再产出独立chat候选(self, tmp_path):
        s = _FakeCandidates(tmp_path)
        kinds = [c[0] for c in s._care_candidates()]
        assert "chat" not in kinds
        assert "memory" in kinds
        assert "water" in kinds

    def test_主动搭话开启时也不产出chat(self, tmp_path):
        s = _FakeCandidates(tmp_path)
        # proactive_cfg 返回 enabled=True，旧实现会产出 chat 候选
        assert all(k != "chat" for k, _cd, _dm in s._care_candidates())


# ============================================================
# 3. 提醒四层红线：待办/日程必达 vs 生活关心失败静默
# ============================================================

class _FakeDeliverySelf(ReminderDomain):
    def __init__(self, app_dir, live_line="", enabled_map=None):
        self._app_runtime = {
            "APP_DIR": str(app_dir),
            "REMIND_LINES": {
                "water": ["固定喝水台词"],
                "stand": ["固定久坐台词"],
                "eyes": ["固定护眼台词"],
                "todo": ["待办兜底台词"],
                "schedule": ["日程兜底台词"],
            },
            "REMIND_ICONS": {"water": "💧", "stand": "🧍", "eyes": "👀", "todo": "✅"},
            "REMIND_ICON_CLOCK": "⏰",
            "REMINDERS": {
                "water": "喝水提醒",
                "stand": "久坐提醒",
                "eyes": "护眼提醒",
                "todo": "待办提醒",
                "schedule": "日程提醒",
            },
            "TEST_MODE": True,
            "logging": logging,
            "log": self._log,
            "time": time,
            "os": os,
        }
        self.cfg = {}
        self.logs = []
        self.live_line = live_line
        self.live_calls = []
        self.enabled_map = dict(enabled_map or {
            "reminders": True,
            "care_live_generate": True,
        })
        self._remind_firing = False
        self.main_pet = None
        self.delivered = []

    def _log(self, msg, *args, **kwargs):
        self.logs.append(str(msg))

    def is_enabled(self, name):
        return bool(self.enabled_map.get(name, False))

    def _in_dnd(self):
        return False

    def _reminder_spacing_blocked(self):
        return False

    def _pick_line(self, pool, key, pool_name=None):
        return pool[0] if pool else ""

    def _care_live_line(self, kind):
        self.live_calls.append(kind)
        return self.live_line

    def _fire_via_pet(self, kind, text, icon, todo_id, schedule_id,
                      todo_delivery, todo_batch, on_shown, test, on_result):
        self.delivered.append((kind, text, icon))
        return True

    def _maybe_speak_reminder(self, kind, text):
        pass


class TestReminderDeliveryPolicy:
    def test_待办与日程提醒必须送达(self, tmp_path):
        s = _FakeDeliverySelf(tmp_path, live_line="")
        assert s._fire_reminder("todo", text="18:00 开会") is True
        assert s.delivered[-1][:2] == ("todo", "18:00 开会")
        assert s.live_calls == []

        s._remind_firing = False
        assert s._fire_reminder("schedule", text="09:30 站会") is True
        assert s.delivered[-1][:2] == ("schedule", "09:30 站会")

        # 未传 text 的待办/日程也必须兜底送达，绝不返回空
        s._remind_firing = False
        assert s._fire_reminder("schedule", text=None) is True
        assert s.delivered[-1][1] == "日程兜底台词"

    def test_生活关心实时生成失败_静默跳过并释放锁(self, tmp_path):
        s = _FakeDeliverySelf(tmp_path, live_line="")
        assert s._fire_reminder("water", text=None) is False
        assert s._remind_firing is False
        assert s.delivered == []
        assert s.live_calls == ["water"]
        assert any("实时生成未成功，静默跳过（不发固定台词）" in m
                   for m in s.logs)
        assert not any("固定喝水台词" in m for m in s.logs)

    def test_生活关心实时生成成功_正常送达(self, tmp_path):
        s = _FakeDeliverySelf(tmp_path, live_line="来杯温水吧")
        assert s._fire_reminder("water", text=None) is True
        assert s.delivered[-1][:2] == ("water", "来杯温水吧")
        assert s._remind_firing is True

    def test_测试按钮或关闭实时生成_沿用固定台词(self, tmp_path):
        s = _FakeDeliverySelf(tmp_path, live_line="")
        text, icon = s._fire_prepare_line("water", None, None, True)
        assert text == "固定喝水台词"
        assert icon == "💧"
        assert s.live_calls == []

        s2 = _FakeDeliverySelf(
            tmp_path, live_line="",
            enabled_map={"reminders": True, "care_live_generate": False})
        text2, _icon2 = s2._fire_prepare_line("water", None, None, False)
        assert text2 == "固定喝水台词"
        assert s2.live_calls == []

    def test_外部已给文本原样保留(self, tmp_path):
        s = _FakeDeliverySelf(tmp_path, live_line="")
        text, _icon = s._fire_prepare_line("water", "自己写的提醒", None, False)
        assert text == "自己写的提醒"
        assert s.live_calls == []


# ============================================================
# 4. 记忆回访优先大模型生成 + 无模型回落
# ============================================================

class _FakeRevisitSelf(ReminderDomain):
    def __init__(self, app_dir, items, *, chat_cfg=("http://x", "k", "m"),
                 live_enabled=True):
        self._app_runtime = {
            "APP_DIR": str(app_dir),
            "REVISIT_TODAY_LINES": ["今天{what}怎么样？"],
            "REVISIT_YESTERDAY_LINES": ["昨天{what}还顺利吗？"],
            "log": self._log,
            "logging": logging,
        }
        self.cfg = {}
        self.logs = []
        self.memory = _FakeMemory(items)
        self._chat_cfg_value = chat_cfg
        self.live_enabled = live_enabled

    def _log(self, msg, *args, **kwargs):
        self.logs.append(str(msg))

    def is_enabled(self, name):
        return self.live_enabled if name == "care_live_generate" else True

    def _chat_cfg(self):
        return self._chat_cfg_value

    def _pick_line(self, pool, key, pool_name=None):
        return pool[0] if pool else ""

    def _revisit_what(self, text):
        for w in ("今天去", "昨天去", "今天", "昨天"):
            if w in text:
                text = text.replace(w, "")
        return text.strip()


def _patch_revisit_llm(monkeypatch, result_line, calls):
    from petcore import persona_lines as PL
    from petcore import consts as C

    monkeypatch.setattr(C, "persona_from_cfg", lambda cfg: "温柔黏人的桌宠人设")

    def fake_live(kind, persona, chat_cfg, app_dir, scene="",
                  required_info="", placeholder="", timeout=None):
        calls.append({
            "kind": kind, "persona": persona, "chat_cfg": chat_cfg,
            "app_dir": app_dir, "scene": scene,
            "required_info": required_info, "timeout": timeout,
        })
        return True, result_line, ""

    monkeypatch.setattr(PL, "live_generate_one", fake_live)


class TestMemoryRevisitPolicy:
    def test_今天回访优先大模型生成并保留事件名(self, tmp_path, monkeypatch):
        today = real_datetime.date.today().isoformat()
        items = [{"id": 7, "text": "今天去北京", "event_date": today}]
        s = _FakeRevisitSelf(tmp_path, items)
        calls = []
        _patch_revisit_llm(monkeypatch, "今天北京之行怎么样呀？", calls)

        result = s._care_revisit_tick()
        assert result is not None
        line, mem = result
        assert line == "今天北京之行怎么样呀？"
        assert mem["id"] == 7
        assert len(calls) == 1
        assert calls[0]["kind"] == "REVISIT_TODAY_LINES"
        assert calls[0]["required_info"] == "北京"
        assert "今天" in calls[0]["scene"]
        assert "北京" in calls[0]["scene"]
        assert calls[0]["timeout"] == 10.0
        assert calls[0]["app_dir"] == str(tmp_path)

    def test_昨天回访传入昨天语义(self, tmp_path, monkeypatch):
        yesterday = (real_datetime.date.today()
                     - real_datetime.timedelta(days=1)).isoformat()
        items = [{"id": 8, "text": "昨天去上海", "event_date": yesterday}]
        s = _FakeRevisitSelf(tmp_path, items)
        calls = []
        _patch_revisit_llm(monkeypatch, "上海昨天玩得开心吗？", calls)

        result = s._care_revisit_tick()
        assert result is not None
        line, mem = result
        assert line == "上海昨天玩得开心吗？"
        assert mem["id"] == 8
        assert calls[0]["kind"] == "REVISIT_YESTERDAY_LINES"
        assert calls[0]["required_info"] == "上海"
        assert "昨天" in calls[0]["scene"]

    def test_无模型配置回落自然短句模板(self, tmp_path, monkeypatch):
        today = real_datetime.date.today().isoformat()
        items = [{"id": 9, "text": "今天去北京", "event_date": today}]
        s = _FakeRevisitSelf(tmp_path, items, chat_cfg=("", "", ""))
        calls = []
        _patch_revisit_llm(monkeypatch, "不该被调用", calls)

        result = s._care_revisit_tick()
        assert result is not None
        line, mem = result
        assert line == "今天北京怎么样？"
        assert mem["id"] == 9
        assert calls == []

    def test_模型结果缺事件关键词回落模板(self, tmp_path, monkeypatch):
        today = real_datetime.date.today().isoformat()
        items = [{"id": 10, "text": "今天去北京", "event_date": today}]
        s = _FakeRevisitSelf(tmp_path, items)
        calls = []
        _patch_revisit_llm(monkeypatch, "今天过得开心吗？", calls)

        result = s._care_revisit_tick()
        assert result is not None
        line, _mem = result
        assert line == "今天北京怎么样？"
        assert any("校验未通过" in m for m in s.logs)

    def test_模型结果含禁词回落模板(self, tmp_path, monkeypatch):
        today = real_datetime.date.today().isoformat()
        items = [{"id": 11, "text": "今天去北京", "event_date": today}]
        s = _FakeRevisitSelf(tmp_path, items)
        calls = []
        _patch_revisit_llm(monkeypatch, "作为AI助手，北京如何？", calls)

        result = s._care_revisit_tick()
        assert result is not None
        line, _mem = result
        assert line == "今天北京怎么样？"
        assert any("含禁词" in m for m in s.logs)
