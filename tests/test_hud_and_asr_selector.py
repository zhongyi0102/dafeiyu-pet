# -*- coding: utf-8 -*-
"""Stage 6 单元测试：Screen HUD 高亮联动 + ASR 后端选择（SenseVoice / Paraformer-zh）。"""
from __future__ import annotations

import os
import types

import pytest
from PySide6.QtCore import QObject
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from petcore.chat import stream_handler
from petcore.chat.audio import ChatAudioDomain
from petcore.chat.voice_call import VoiceCallEngine
from petcore.chat.voice_call_helpers import (
    CALL_SCREEN_HUD_HINT,
    build_call_turn_hint,
    resolve_asr_backend,
    show_screen_hud_regions,
)
from petcore.chat.voice_ptt import VoicePttController
from petcore.config.defaults import _default_voice_cfg
from petcore.config.validate_pet import _migrate_voice_cfg
from petcore.settings.voice_expressive import build_asr_backend_row
from petcore.voice.tts import DEFAULT_VOICE_CFG, normalize_voice_cfg, strip_actions


@pytest.fixture(scope="module")
def _qapp():
    os.environ["DFY_TEST_MODE"] = "1"
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_build_call_turn_hint_only_appends_hud_when_screen_on():
    off_hint = build_call_turn_hint("[语气:开心]", "[短句]", screen_on=False)
    assert "[HUD:" not in off_hint
    assert "[语气:开心]" in off_hint and "[短句]" in off_hint

    on_hint = build_call_turn_hint("[语气:开心]", "[短句]", screen_on=True)
    assert CALL_SCREEN_HUD_HINT in on_hint
    assert "[HUD:x1,y1,x2,y2" in on_hint


def test_strip_actions_and_tts_speak_text_strip_hud_tags():
    raw = "点右上角这个保存按钮就行 [HUD:820,40,940,95,保存按钮]"
    assert strip_actions(raw) == "点右上角这个保存按钮就行"
    # 超长标签（>40字符）也必须被剥离
    long_raw = "看这里 [HUD:10,20,300,400,这是一个超过四十个字符的非常非常非常非常非常非常长的界面高亮标签说明]"
    assert "[HUD" not in strip_actions(long_raw)
    assert "300" not in strip_actions(long_raw)

    dummy = types.SimpleNamespace(_chat_runtime={"log": lambda *a, **k: None, "logging": types.SimpleNamespace(WARNING=30)})
    cleaned = ChatAudioDomain._tts_speak_text(dummy, raw)
    assert "[HUD" not in cleaned
    assert "820" not in cleaned
    assert "保存按钮" in cleaned


def test_live_synth_worker_strips_hud_before_tts_synthesize():
    spoken = []

    class _FakeVoice:
        def synthesize(self, cfg, sent, emotion=""):
            spoken.append(sent)
            return b"RIFF0000", ""

    class _FakeBridge:
        def is_turn_active(self, tid):
            return True

        def submit_audio(self, tid, wav):
            pass

    win = types.SimpleNamespace(
        pet=types.SimpleNamespace(
            voice_cfg=lambda: {"enabled": True},
            _voice_coordinator=types.SimpleNamespace(
                live_bridge=_FakeBridge(),
                voice=_FakeVoice(),
            ),
        ),
        _live_synth_worker=None,
    )
    worker = stream_handler._ensure_live_synth_worker(win, 7)
    assert worker is not None
    # 直接调用内部 _synth_fn 验证 HUD 剥离与纯 HUD 句跳过
    wav, err = worker._synth_fn("点这里 [HUD:100,200,300,400,确定]")
    assert wav == b"RIFF0000" and err == ""
    assert spoken == ["点这里"]

    wav2, err2 = worker._synth_fn("[HUD:100,200,300,400,确定]")
    assert wav2 is None and err2 == "empty"
    assert len(spoken) == 1


def test_on_done_strips_hud_from_display_and_invokes_hud_safely(_qapp, monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    displayed = []
    tail_texts = []

    class _FakeWin:
        def __init__(self):
            self.busy = True
            self._turn_user_text = "哪个按钮"
            self._pace_open = True
            self._live_turn_id = None
            self.current_bubble = None
            self.current_text = ""
            self.pet = types.SimpleNamespace(set_work_state=lambda s: None)

        def _hide_typing(self):
            pass

        def _resolve_turn_is_sing(self, _u):
            return False

        def _is_voice_reply_mode(self):
            return False

        def _done_prepare_text(self, full, turn_user):
            return stream_handler._done_prepare_text(self, full, turn_user)

        def _done_humanize(self, full):
            return [(full, 0)]

        def _done_text_branch(self, full, usage, turn_user, parts):
            displayed.append(parts[0][0])

        def _done_tail(self, full, usage, turn_user):
            tail_texts.append(full)

    win = _FakeWin()
    stream_handler._on_done(
        win,
        "就在这里点一下 [HUD:120,240,360,480,运行按钮]",
        None,
    )
    assert displayed == ["就在这里点一下"]
    assert tail_texts == ["就在这里点一下"]
    hud = getattr(win, "_screen_hud", None)
    assert hud is not None
    assert hud.active_regions == [
        {"x1": 120, "y1": 240, "x2": 360, "y2": 480, "label": "运行按钮"}
    ]
    assert not hud.isVisible()

    # 覆盖自定义 HUD 桩验证 duration_ms=3500 透传
    calls = []
    stub_hud = types.SimpleNamespace(show_regions=lambda regs, duration_ms=0: (calls.append((regs, duration_ms)), True)[1])
    win2 = types.SimpleNamespace(_screen_hud=stub_hud)
    ok = show_screen_hud_regions(win2, [{"x1": 10, "y1": 10, "x2": 50, "y2": 50, "label": "ok"}], duration_ms=3500)
    assert ok is True
    assert calls and calls[0][1] == 3500


def test_asr_backend_config_default_validate_and_normalize():
    assert _default_voice_cfg()["asr_backend"] == "sensevoice"
    assert DEFAULT_VOICE_CFG["asr_backend"] == "sensevoice"

    # _migrate_voice_cfg
    assert _migrate_voice_cfg({"asr_backend": "paraformer"}, _default_voice_cfg())["asr_backend"] == "paraformer"
    assert _migrate_voice_cfg({"asr_backend": "sensevoice"}, _default_voice_cfg())["asr_backend"] == "sensevoice"
    assert _migrate_voice_cfg({"asr_backend": "invalid_xyz"}, _default_voice_cfg())["asr_backend"] == "sensevoice"
    assert _migrate_voice_cfg({"asr_backend": 123}, _default_voice_cfg())["asr_backend"] == "sensevoice"

    # normalize_voice_cfg
    assert normalize_voice_cfg({})["asr_backend"] == "sensevoice"
    assert normalize_voice_cfg({"asr_backend": "paraformer"})["asr_backend"] == "paraformer"
    assert normalize_voice_cfg({"asr_backend": "sensevoice"})["asr_backend"] == "sensevoice"
    assert normalize_voice_cfg({"asr_backend": "whisper"})["asr_backend"] == "sensevoice"


def test_settings_asr_backend_combo_box(_qapp):
    saved = []

    class _FakeOwner:
        _settings_runtime = {
            "QHBoxLayout": QHBoxLayout,
            "QLabel": QLabel,
            "QComboBox": QComboBox,
        }

        def _sub_hint(self, text):
            return QLabel(text)

        def _set_voice(self, patch):
            saved.append(dict(patch))

    host = QWidget()
    lay = QVBoxLayout(host)
    owner = _FakeOwner()
    build_asr_backend_row(owner, lay, {"asr_backend": "paraformer"})

    combo = owner._voice_asr_backend
    assert combo.count() == 2
    assert combo.itemText(0) == "SenseVoice（0.14s·带情绪与标点）"
    assert combo.itemData(0) == "sensevoice"
    assert combo.itemText(1) == "Paraformer-zh（0.09s·纯普通话极稳）"
    assert combo.itemData(1) == "paraformer"
    assert combo.currentData() == "paraformer"

    combo.setCurrentIndex(0)
    assert saved[-1] == {"asr_backend": "sensevoice"}


def test_voice_call_and_ptt_read_and_reload_asr_backend(_qapp, monkeypatch):
    created_cfgs = []

    class _FakeRecognizer:
        def __init__(self, cfg=None):
            self.config = cfg
            created_cfgs.append(cfg)

    monkeypatch.setattr("petcore.chat.voice_call.LocalSpeechRecognizer", _FakeRecognizer)
    monkeypatch.setattr("petcore.voice.voice_input.LocalSpeechRecognizer", _FakeRecognizer)

    state = {"asr_backend": "sensevoice"}

    class _FakeWin(QObject):
        def __init__(self):
            super().__init__()
            self.pet = types.SimpleNamespace(voice_cfg=lambda: dict(state))

    win = _FakeWin()
    assert resolve_asr_backend(win) == "sensevoice"

    # 1) VoiceCallEngine
    eng = VoiceCallEngine(win)
    rec1 = eng._ensure_recognizer()
    assert rec1.config.asr_backend == "sensevoice"
    # 同配置不重复重建
    assert eng._ensure_recognizer() is rec1
    # 切换到 paraformer 自动重载
    state["asr_backend"] = "paraformer"
    rec2 = eng._ensure_recognizer()
    assert rec2 is not rec1
    assert rec2.config.asr_backend == "paraformer"

    # 2) VoicePttController
    ctrl = VoicePttController(win)
    ptt1 = ctrl._get_recognizer()
    assert ptt1.config.asr_backend == "paraformer"
    assert ctrl._get_recognizer() is ptt1
    # 切回 sensevoice 自动重载
    state["asr_backend"] = "sensevoice"
    ptt2 = ctrl._get_recognizer()
    assert ptt2 is not ptt1
    assert ptt2.config.asr_backend == "sensevoice"
