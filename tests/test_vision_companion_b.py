# -*- coding: utf-8 -*-
"""tests/test_vision_companion_b.py — 视觉方案 B（灵魂陪伴版）Phase 1 + Phase 2 隔离测试。"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest.mock as mock

TESTDIR = os.path.join(tempfile.gettempdir(), "dfy-vision-companion-b")
shutil.rmtree(TESTDIR, ignore_errors=True)
os.makedirs(TESTDIR, exist_ok=True)
os.environ["DFY_APP_DIR"] = TESTDIR
os.environ["DFY_TEST_MODE"] = "1"

import pytest

from petcore import consts as _consts


@pytest.fixture(autouse=True)
def _isolate_app_dir(monkeypatch):
    monkeypatch.setenv("DFY_APP_DIR", TESTDIR)
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    monkeypatch.setattr(_consts, "APP_DIR", TESTDIR)
    assert os.path.abspath(_consts.APP_DIR) == os.path.abspath(TESTDIR), (
        f"测试隔离失败: APP_DIR={_consts.APP_DIR} != {TESTDIR}"
    )
    assert os.environ.get("DFY_TEST_MODE") == "1"

from petcore.dialogue.runtime_hooks import (
    build_turn_runtime_context,
    get_runtime_visual_timeline,
    reset_runtime_hooks,
)
from petcore.life.media_observer import MediaSnapshot
from petcore.life.watch_along_sampler import WatchAlongSampler
from petcore.proactive.interruptibility import InterruptibilityInput
from petcore.vision.companion_score import compute_speak_score
from petcore.vision.point_and_talk import (
    PRIVACY_SHY_REPLY,
    compute_pet_look_reaction,
    is_point_and_talk_intent,
    trigger_point_and_talk,
)
from petcore.vision.privacy_guard import (
    EVENT_ENTER_PRIVATE,
    EVENT_EXIT_PRIVATE,
    STATE_NORMAL,
    STATE_PRIVATE,
    WDA_EXCLUDEFROMCAPTURE,
    WDA_NONE,
    PrivacyHysteresisGuard,
    check_private_window,
    set_global_privacy_state,
    transient_capture_hide,
)
from petcore.vision.reply_mixin import VisionReplyMixin


def _make_pattern_frame(seed: int = 0) -> list[list[int]]:
    """生成非暗场、有足够对比度的 8x9 灰度帧。"""
    grid: list[list[int]] = []
    for r in range(8):
        row = []
        for c in range(9):
            if seed == 0:
                val = 220 if (r + c) % 2 == 0 else 40
            else:
                val = 230 if c < 4 else 30
            row.append(val)
        grid.append(row)
    return grid


def _make_dark_frame() -> list[list[int]]:
    return [[5] * 9 for _ in range(8)]


def test_privacy_hysteresis_enter_exit_and_custom_keywords():
    guard = PrivacyHysteresisGuard(
        enter_hits=2,
        exit_hits=3,
        extra_title_keywords=("机密合同",),
        extra_proc_keywords=("secretvault.exe",),
    )
    assert guard.state == STATE_NORMAL
    assert not guard.is_private

    # 自定义扩展关键词命中测试
    assert check_private_window("2026 机密合同.pdf", "", extra_title_keywords=("机密合同",))
    assert check_private_window("文档", "SecretVault.exe", extra_proc_keywords=("secretvault.exe",))

    # 1 次命中隐私不切状态（防抖）
    t1 = guard.update("1Password - 登录", "1password.exe")
    assert t1.state == STATE_NORMAL
    assert t1.event is None
    assert t1.enter_streak == 1

    # 中途恢复正常，计数清零
    t_norm = guard.update("B站 - 番剧", "chrome.exe")
    assert t_norm.state == STATE_NORMAL
    assert t_norm.enter_streak == 0

    # 连续 2 次命中 -> 进入 PRIVATE
    guard.update("支付宝收银台", "chrome.exe")
    t2 = guard.update("2026 机密合同", "wps.exe")
    assert t2.state == STATE_PRIVATE
    assert t2.event == EVENT_ENTER_PRIVATE
    assert t2.is_private is True
    assert t2.pause_capture is True
    assert t2.pet_emotion == "blush_shy"

    # 连续非隐私 2 次后被打断 -> 不退出
    guard.update("VS Code", "code.exe")
    t_exit2 = guard.update("VS Code", "code.exe")
    assert t_exit2.state == STATE_PRIVATE
    assert t_exit2.exit_streak == 2
    t_rehit = guard.update("密码管理", "keepass.exe")
    assert t_rehit.state == STATE_PRIVATE
    assert t_rehit.exit_streak == 0

    # 连续非隐私 3 次 -> 静默退出到 NORMAL（不弹打扰气泡）
    guard.update("VS Code", "code.exe")
    guard.update("VS Code", "code.exe")
    t_exit3 = guard.update("VS Code", "code.exe")
    assert t_exit3.state == STATE_NORMAL
    assert t_exit3.event == EVENT_EXIT_PRIVATE
    assert t_exit3.is_private is False
    assert t_exit3.should_notify is False
    assert t_exit3.pause_capture is False
    assert t_exit3.pet_emotion == "idle"


def test_transient_capture_hide_noop_and_exception_restore():
    # 1) DFY_TEST_MODE=1 或 hwnd<=0 必须安全 no-op 且不抛异常
    with transient_capture_hide(0) as applied:
        assert applied is False
    with transient_capture_hide(12345) as applied:
        assert applied is False

    # 2) 模拟 Win32 调用：正常退出与异常退出均必须立刻恢复 WDA_NONE
    calls: list[tuple[int, int]] = []

    def _fake_set(hwnd: int, affinity: int, *, allow_in_test_mode: bool = False) -> bool:
        calls.append((hwnd, affinity))
        return True

    with mock.patch("petcore.vision.privacy_guard.set_window_display_affinity", side_effect=_fake_set):
        with transient_capture_hide(9999, allow_in_test_mode=True) as applied:
            assert applied is True
        assert calls == [(9999, WDA_EXCLUDEFROMCAPTURE), (9999, WDA_NONE)]

        calls.clear()
        with pytest.raises(RuntimeError):
            with transient_capture_hide(8888, allow_in_test_mode=True) as applied:
                assert applied is True
                raise RuntimeError("grab failed")
        assert calls == [(8888, WDA_EXCLUDEFROMCAPTURE), (8888, WDA_NONE)]


def test_visual_timeline_block_c_injection_and_privacy_gate(tmp_path):
    app_dir = str(tmp_path / "app_visual_ctx")
    os.makedirs(app_dir, exist_ok=True)
    reset_runtime_hooks()
    set_global_privacy_state(False)

    try:
        tl = get_runtime_visual_timeline(app_dir)
        tl.clear()
        for i in range(6):
            tl.log_event(
                f"在看第 {i + 1} 段架构代码",
                app_name="code.exe",
                window_title="dafeiyu-pet",
                category="coding",
            )

        # 正常态：Block C 注入 [recent_visual] 且最多 4 条，不碰任何静态 System Prompt
        res_ok = build_turn_runtime_context(app_dir, "s1", "刚刚那段代码怎么样")
        assert "[recent_visual]" in res_ok["visual_context"]
        assert "[recent_visual]" in res_ok["runtime_context"]
        assert res_ok["visual_context"].count("|") == 3  # 4 条 -> 3 个分隔符

        # 显式隐私阻塞态：绝不注入视觉上下文
        res_priv_arg = build_turn_runtime_context(
            app_dir, "s1", "刚刚那段代码怎么样", privacy_blocked=True,
        )
        assert res_priv_arg["visual_context"] == ""
        assert "[recent_visual]" not in res_priv_arg["runtime_context"]

        # 全局隐私阻塞态：同样阻断注入
        set_global_privacy_state(True)
        res_priv_global = build_turn_runtime_context(app_dir, "s1", "继续聊")
        assert res_priv_global["visual_context"] == ""
        assert "[recent_visual]" not in res_priv_global["runtime_context"]

        # VisionReplyMixin._log_visual_timeline_summary 隐私态与开关校验
        class _DummyReply(VisionReplyMixin):
            def __init__(self, cfg, runtime):
                self.cfg = cfg
                self._app_runtime = runtime
                self._look_fg_info = ("VS Code", "code.exe")

        set_global_privacy_state(False)
        tl.clear()
        dummy = _DummyReply({"context_inject": {"lookback_write": True}}, {"APP_DIR": app_dir})
        dummy._log_visual_timeline_summary("正在调试 pytest 单测", "看着不错", scene="coding")
        assert len(tl.recent_events(minutes=30, limit=5)) == 1

        # 关闭 lookback_write 后不再写入
        dummy_off = _DummyReply({"context_inject": {"lookback_write": False}}, {"APP_DIR": app_dir})
        dummy_off._log_visual_timeline_summary("另一条不该写入的记录", "测试")
        assert len(tl.recent_events(minutes=30, limit=5)) == 1
    finally:
        set_global_privacy_state(False)
        reset_runtime_hooks()


def _make_snap(
    *,
    title: str = "葬送的芙莉莲 EP12",
    status: str = "playing",
    position_sec: float = 300.0,
    duration_sec: float = 1440.0,
) -> MediaSnapshot:
    return MediaSnapshot(
        app_id="msedge.exe",
        title=title,
        artist="B站",
        status=status,
        position_sec=position_sec,
        duration_sec=duration_sec,
        platform="bilibili",
        captured_at=1000.0,
    )


def test_compute_speak_score_branches():
    playing_snap = _make_snap(status="playing", position_sec=300.0)
    paused_snap = _make_snap(status="paused", position_sec=305.0)
    casual = InterruptibilityInput(window_category="video", keys_per_min=0.0)

    # 1) 刚暂停(+50) + 画面突变(+30) * 可聊(1.0) = 80 >= 65 -> speak
    d_speak = compute_speak_score(
        media_snap=paused_snap,
        prev_media_snap=playing_snap,
        hamming_dist=22,
        signals=casual,
    )
    assert d_speak.score == 80.0
    assert d_speak.action == "speak"

    # 2) 正常播放(+15) + 暗场(-15) * 1.0 = 0 -> silent
    d_dark = compute_speak_score(
        media_snap=playing_snap,
        is_dark_or_low_contrast=True,
        signals=casual,
    )
    assert d_dark.score == 0.0
    assert d_dark.action == "silent"

    # 3) 45..64 分 -> react_silent（暂停无突变=50；正常播放+突变=45）
    d_react_1 = compute_speak_score(
        media_snap=paused_snap,
        prev_media_snap=playing_snap,
        hamming_dist=4,
        signals=casual,
    )
    assert d_react_1.score == 50.0
    assert d_react_1.action == "react_silent"

    d_react_2 = compute_speak_score(
        media_snap=playing_snap,
        hamming_dist=20,
        signals=casual,
    )
    assert d_react_2.score == 45.0
    assert d_react_2.action == "react_silent"

    # 4) 冷却惩罚 (<45s -> -60) -> silent
    d_cd = compute_speak_score(
        media_snap=paused_snap,
        prev_media_snap=playing_snap,
        hamming_dist=24,
        signals=casual,
        since_last_speak_sec=20.0,
    )
    assert d_cd.score == 20.0
    assert d_cd.action == "silent"

    # 5) 剧透一票否决 (-100) -> silent
    d_spoiler = compute_speak_score(
        media_snap=paused_snap,
        prev_media_snap=playing_snap,
        hamming_dist=24,
        signals=casual,
        candidate_timestamp_sec=900.0,  # > position_sec(305.0)
    )
    assert d_spoiler.score == 0.0
    assert d_spoiler.action == "silent"
    assert "spoiler_veto" in d_spoiler.reason

    # 6) 全屏游戏降权 (x0.2) -> silent
    game_sig = InterruptibilityInput(window_category="game", fullscreen=True)
    d_game = compute_speak_score(
        media_snap=paused_snap,
        prev_media_snap=playing_snap,
        hamming_dist=24,
        signals=game_sig,
    )
    assert d_game.score == 16.0
    assert d_game.action == "silent"


def test_watch_along_sampler_score_frame_bridge():
    playing_snap = _make_snap(status="playing", position_sec=300.0)
    paused_snap = _make_snap(status="paused", position_sec=305.0)
    casual = InterruptibilityInput(window_category="video", keys_per_min=0.0)

    sampler = WatchAlongSampler(enabled=True)
    f0 = _make_pattern_frame(0)
    f1 = _make_pattern_frame(1)
    r0 = sampler.score_frame(f0, media_snap=playing_snap, signals=casual, now=1000.0)
    assert r0.action == "silent"  # 仅 playing(+15)，无前帧变化
    r1 = sampler.score_frame(
        f1,
        media_snap=paused_snap,
        prev_media_snap=playing_snap,
        signals=casual,
        now=1010.0,
    )
    assert r1.action == "speak"
    assert r1.score >= 65.0
    # 20 秒内再次评估受冷却惩罚
    r2 = sampler.score_frame(
        f0,
        media_snap=paused_snap,
        just_paused=True,
        signals=casual,
        now=1030.0,
    )
    assert r2.action == "silent"
    # 暗场判定
    r_dark = sampler.score_frame(
        _make_dark_frame(),
        media_snap=playing_snap,
        signals=casual,
        now=1100.0,
    )
    assert r_dark.action == "silent"


def test_point_and_talk_intent_privacy_and_pet_look_reaction():
    # 高频指代意图识别
    assert is_point_and_talk_intent("这是啥")
    assert is_point_and_talk_intent("你看这个按钮怎么点")
    assert is_point_and_talk_intent("帮我看看鼠标这")
    assert not is_point_and_talk_intent("今天晚饭吃什么好")

    # 隐私窗口命中时直接拦截并返回可爱避嫌提示，绝不调用截屏
    cap_called = []
    res_priv = trigger_point_and_talk(
        "这是啥",
        foreground_fn=lambda: ("支付宝 - 付款", "chrome.exe", (0, 0, 1280, 720)),
        capture_fn=lambda **kw: cap_called.append(kw) or ["fake.jpg"],
    )
    assert res_priv.triggered is True
    assert res_priv.blocked_by_privacy is True
    assert res_priv.shots == ()
    assert res_priv.privacy_reply == PRIVACY_SHY_REPLY
    assert cap_called == []

    # 非隐私窗口自动双视角截屏
    res_ok = trigger_point_and_talk(
        "帮我看看鼠标这",
        foreground_fn=lambda: ("VS Code", "code.exe", (0, 0, 1920, 1080)),
        capture_fn=lambda **kw: ["fg.jpg", "cursor.jpg"],
    )
    assert res_ok.triggered is True
    assert res_ok.blocked_by_privacy is False
    assert res_ok.shots == ("fg.jpg", "cursor.jpg")

    # 桌宠指物朝向计算
    # 桌宠在右侧 (1400, 700, 160, 160)，目标在左侧 (100..200, 600..700)
    r_left = compute_pet_look_reaction(
        (1400, 700, 160, 160),
        {"x1": 100, "y1": 600, "x2": 200, "y2": 700},
        (1920, 1080),
    )
    assert r_left["facing"] == "left"
    assert r_left["dx"] < 0
    assert r_left["action"] == "hop_look_left"

    # 目标在右上方
    r_up_right = compute_pet_look_reaction(
        (200, 700, 160, 160),
        {"x1": 700, "y1": 100, "x2": 800, "y2": 200},
        (1920, 1080),
    )
    assert r_up_right["facing"] == "right"
    assert r_up_right["dx"] > 0
    assert r_up_right["action"] == "look_up_right"

    # 目标就在桌宠身边
    r_near = compute_pet_look_reaction(
        (900, 500, 160, 160),
        {"x1": 490, "y1": 520, "x2": 520, "y2": 560},
        (1920, 1080),
    )
    assert r_near["action"] == "point_curious"


def test_screen_highlight_hud_pulse_timer_no_leak():
    from PySide6.QtWidgets import QApplication
    from petcore.vision.screen_hud import ScreenHighlightHud

    app = QApplication.instance() or QApplication(sys.argv[:1])
    assert app is not None
    hud = ScreenHighlightHud()
    try:
        assert hud.is_pulsing is False
        # 默认测试模式不弹窗也不启表
        shown_default = hud.show_regions([{"x1": 100, "y1": 100, "x2": 300, "y2": 300, "label": "按钮"}])
        assert shown_default is False
        assert hud.is_pulsing is False

        # allow_in_test_mode=True 时启动呼吸光圈，hide_hud 立刻停表无泄漏
        shown = hud.show_regions(
            [{"x1": 100, "y1": 100, "x2": 300, "y2": 300, "label": "这里"}],
            duration_ms=500,
            allow_in_test_mode=True,
        )
        assert shown is True
        assert hud.is_pulsing is True
        before = hud.pulse_alpha_factor
        hud._on_pulse_tick()
        assert hud.pulse_alpha_factor != before

        hud.hide_hud()
        assert hud.is_pulsing is False
        assert hud._hide_timer.isActive() is False
        assert hud.active_regions == []
    finally:
        hud.hide_hud()
        hud.close()
