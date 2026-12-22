# -*- coding: utf-8 -*-
"""test_portrait_reflect.py — Stage 18B 活的主人画像后台自动提取与通话挂断接线单测。"""
from __future__ import annotations

import ast
import os
from types import SimpleNamespace

import pytest

from petcore.app import portrait_reflect as PR
from petcore.chat.call_partner_sync import sync_call_hangup_to_partner
from petcore.memory import user_portrait as UP
from petcore.proactive.care import CareState
from petcore.proactive.needs_engine import NeedsEngine


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch, tmp_path):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))


class _FakeSignal:
    def __init__(self):
        self._slots = []

    def connect(self, fn):
        self._slots.append(fn)

    def emit(self, *args):
        for fn in list(self._slots):
            fn(*args)


class _DummyWorker:
    created = []

    def __init__(self, recent_lines, cfg, app_dir):
        self.recent_lines = list(recent_lines)
        self.cfg = cfg
        self.app_dir = app_dir
        self.done = _FakeSignal()
        self.failed = _FakeSignal()
        self.finished = _FakeSignal()
        self.started = False
        _DummyWorker.created.append(self)

    def start(self):
        self.started = True


def _make_pet(
    tmp_path,
    *,
    self_reflect: bool = True,
    worker=None,
    last_ts: float = 0.0,
    chat_ready: bool = True,
    extra_partner: dict | None = None,
):
    partner_cfg = dict(extra_partner or {})
    return SimpleNamespace(
        cfg={
            "features": {"self_reflect": self_reflect},
            "partner": partner_cfg,
        },
        _portrait_worker=worker,
        _portrait_last_ts=last_ts,
        _app_runtime={"APP_DIR": str(tmp_path)},
        _proactive_chat_ready=(
            (lambda: (True, "https://api.example.com/v1", "sk-***", "test-model"))
            if chat_ready
            else (lambda: (False, "", "", ""))
        ),
        _care=CareState(str(tmp_path / "care.json")),
        _pro_needs_engine=NeedsEngine(),
        _self_worker=None,
        _self_last_ts=0.0,
        _self_start_reflect=lambda: None,
    )


def test_module_size_and_function_line_budget():
    path = os.path.join("petcore", "app", "portrait_reflect.py")
    assert os.path.getsize(path) <= 10 * 1024
    with open(path, "r", encoding="utf-8") as f:
        tree = ast.parse(f.read())
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            span = (node.end_lineno or node.lineno) - node.lineno + 1
            assert span <= 100, f"{node.name} exceeds 100 lines ({span})"


def test_apply_portrait_observations_enforces_a18_confirm_count(tmp_path):
    app_dir = str(tmp_path)
    obs = [{"dim": "routine", "text": "经常凌晨一点后才睡"}]

    # 第 1 次观察：仅暂存，不晋升
    first = PR.apply_portrait_observations(app_dir, obs)
    assert first == []
    st1 = UP.load_portrait(app_dir)
    assert st1["dimensions"]["routine"] == []
    assert len(st1["seen"]) == 1

    # 第 2 次相同观察：达到 CONFIRM_COUNT=2，正式晋升并留历史
    second = PR.apply_portrait_observations(app_dir, obs)
    assert len(second) == 1
    assert second[0]["dim"] == "routine"
    st2 = UP.load_portrait(app_dir)
    assert st2["dimensions"]["routine"] == ["经常凌晨一点后才睡"]
    assert len(st2["history"]) == 1


def test_maybe_trigger_portrait_reflect_guardrails_and_lifecycle(monkeypatch, tmp_path):
    _DummyWorker.created.clear()
    monkeypatch.setattr(PR, "PortraitReflectWorker", _DummyWorker)
    lines = ["主人：最近天天熬夜写代码", "我：注意早点休息呀"]

    # 1) DFY_TEST_MODE=1 且未传 allow_reflect=True -> 拦截
    pet_tm = _make_pet(tmp_path)
    assert PR.maybe_trigger_portrait_reflect(pet_tm, lines, now=5000.0) is False

    # 2) features.self_reflect=False -> 拦截
    pet_off = _make_pet(tmp_path, self_reflect=False)
    assert PR.maybe_trigger_portrait_reflect(
        pet_off, lines, allow_reflect=True, now=5000.0,
    ) is False

    # 3) _portrait_worker 忙碌 -> 拦截
    pet_busy = _make_pet(tmp_path, worker=object())
    assert PR.maybe_trigger_portrait_reflect(
        pet_busy, lines, allow_reflect=True, now=5000.0,
    ) is False

    # 4) 冷却间隔内 -> 拦截
    pet_cool = _make_pet(tmp_path, last_ts=5000.0 - PR.PORTRAIT_REFLECT_MIN_GAP + 10)
    assert PR.maybe_trigger_portrait_reflect(
        pet_cool, lines, allow_reflect=True, now=5000.0,
    ) is False

    # 5) 空对话或无可用聊天模型 -> 拦截
    pet_ok = _make_pet(tmp_path)
    assert PR.maybe_trigger_portrait_reflect(
        pet_ok, [], allow_reflect=True, now=5000.0,
    ) is False
    pet_no_cfg = _make_pet(tmp_path, chat_ready=False)
    assert PR.maybe_trigger_portrait_reflect(
        pet_no_cfg, lines, allow_reflect=True, now=5000.0,
    ) is False

    # 6) 全部门禁通过 -> 启动后台 worker，done 落盘，finished 释放 _portrait_worker
    assert PR.maybe_trigger_portrait_reflect(
        pet_ok, lines, allow_reflect=True, now=5000.0,
    ) is True
    assert len(_DummyWorker.created) == 1
    w = _DummyWorker.created[0]
    assert w.started is True
    assert pet_ok._portrait_worker is w
    assert pet_ok._portrait_last_ts == 5000.0

    # 模拟 1 次观察 -> 待确认；finished 后清理 worker
    w.done.emit([{"dim": "comfort_style", "text": "累了喜欢安静听人陪着"}])
    assert UP.load_portrait(str(tmp_path))["dimensions"]["comfort_style"] == []
    w.finished.emit()
    assert pet_ok._portrait_worker is None

    # 过冷却后再触发一次，第 2 次观察晋升
    assert PR.maybe_trigger_portrait_reflect(
        pet_ok, lines, allow_reflect=True, now=5000.0 + PR.PORTRAIT_REFLECT_MIN_GAP,
    ) is True
    w2 = _DummyWorker.created[-1]
    w2.done.emit([{"dim": "comfort_style", "text": "累了喜欢安静听人陪着"}])
    w2.finished.emit()
    assert UP.load_portrait(str(tmp_path))["dimensions"]["comfort_style"] == [
        "累了喜欢安静听人陪着"
    ]
    assert pet_ok._portrait_worker is None


def test_portrait_reflect_worker_run_http(monkeypatch, tmp_path):
    from petcore import http_client

    class _Resp:
        def __init__(self, status_code, payload):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

    monkeypatch.setattr(
        http_client,
        "post_json",
        lambda url, body, key="", timeout=None: _Resp(
            200,
            {
                "choices": [
                    {
                        "message": {
                            "content": '[{"dim": "likes_dislikes", "text": "讨厌被反复催促"}]'
                        }
                    }
                ]
            },
        ),
    )

    got = []
    errs = []
    w = PR.PortraitReflectWorker(
        ["主人：别一直催我，我最烦被催"],
        ("https://api.example.com/v1", "sk-***", "test-model"),
        str(tmp_path),
    )
    w.done.connect(got.append)
    w.failed.connect(errs.append)
    w.run()
    assert errs == []
    assert got == [[{"dim": "likes_dislikes", "text": "讨厌被反复催促"}]]


def test_sync_call_hangup_triggers_portrait_and_protects_constitution(monkeypatch, tmp_path):
    from petcore import partner as partner_mod

    _DummyWorker.created.clear()
    monkeypatch.setattr(PR, "PortraitReflectWorker", _DummyWorker)

    const_snapshot = {
        "identity": "我是大肥鱼",
        "personality": "嘴硬心软、真诚陪伴",
        "bottom_lines": list(partner_mod.DEFAULT_BOTTOM_LINES),
    }
    pet = _make_pet(tmp_path, extra_partner=const_snapshot)
    msgs = [
        {"role": "user", "content": "最近在冲刺项目上线，每晚两点才睡"},
        {"role": "assistant", "content": "别太拼啦，记得喝口水"},
        {"role": "user", "content": "嗯，累的时候我就喜欢你安安静静陪着"},
        {"role": "assistant", "content": "好，我就安静陪着你"},
    ]
    win = SimpleNamespace(pet=pet, messages=msgs)

    # turns < 4 -> 不触发画像提取，但包含 portrait_triggered 键
    res_short = sync_call_hangup_to_partner(
        win, turns=2, duration_sec=40.0, allow_reflect=True, now=5000.0,
    )
    assert res_short["portrait_triggered"] is False
    assert len(_DummyWorker.created) == 0

    # turns >= 4 -> 触发画像提取，并保持宪法层绝对不被触碰
    res_long = sync_call_hangup_to_partner(
        win, turns=4, duration_sec=180.0, allow_reflect=True, now=5000.0,
    )
    assert res_long["portrait_triggered"] is True
    assert len(_DummyWorker.created) == 1
    assert any("冲刺项目上线" in line for line in _DummyWorker.created[0].recent_lines)

    for key in partner_mod.CONSTITUTION_KEYS:
        assert pet.cfg["partner"][key] == const_snapshot[key]
