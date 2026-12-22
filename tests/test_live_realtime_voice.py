# -*- coding: utf-8 -*-
"""test_live_realtime_voice.py — Stage 1 实时语音集成单测（播放/淡出/多句流式/语气注入/听觉截断/看屏通话/噪声过滤）。"""
import io
import os
import struct
import threading
import time
import wave
from types import SimpleNamespace

import numpy as np
from PySide6.QtCore import Qt

from petcore.chat import prompt_builder, stream_handler
from petcore.chat.voice_call import (
    VoiceCallEngine,
    VoiceCallPanel,
    _capture_call_screen_jpeg,
    attach_voice_call_to_chat,
)
from petcore.chat.voice_ptt import (
    SAMPLE_RATE,
    VoicePttController,
    handle_chat_barge_in,
)
from petcore.voice.coordinator import VoiceCoordinator
from petcore.voice.live_playback import (
    LiveAudioPlayer,
    concat_wav_chunks,
    has_spoken_content,
    truncate_last_assistant_message,
)
from petcore.voice.live_voice_bridge import LiveVoiceSession
from petcore.voice.tts import VoicePlayer
from petcore.voice.voice_input import LocalSpeechRecognizer, VoiceInputConfig


def _make_wav(duration_sec=0.2, sr=16000, amp=12000) -> bytes:
    n = max(1, int(sr * duration_sec))
    pcm = struct.pack("<%dh" % n, *([amp] * n))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm)
    return buf.getvalue()


class _FakeSD:
    """可控的假 sounddevice 模块，驱动 OutputStream 回调并记录输出波形。"""

    class CallbackStop(Exception):
        pass

    def __init__(self, block_delay_sec=0.0):
        self.block_delay_sec = block_delay_sec
        self.blocks = []
        self.open_count = 0

    def OutputStream(self, samplerate, channels, dtype, blocksize, callback, finished_callback=None):
        sd = self

        class _Stream:
            def __enter__(self):
                sd.open_count += 1
                self._stop = False
                self._th = threading.Thread(target=self._pump, daemon=True)
                self._th.start()
                return self

            def _pump(self):
                try:
                    while not self._stop:
                        out = np.zeros((blocksize, channels), dtype=np.float32)
                        try:
                            callback(out, blocksize, None, None)
                            sd.blocks.append(out.copy())
                        except sd.CallbackStop:
                            sd.blocks.append(out.copy())
                            break
                        if sd.block_delay_sec > 0:
                            time.sleep(sd.block_delay_sec)
                finally:
                    if callable(finished_callback):
                        finished_callback()

            def __exit__(self, *args):
                self._stop = True
                self._th.join(timeout=1.0)

        return _Stream()


# ------------------------------------------------------------ 1. 真实播放 & 80ms 淡出 & VoicePlayer.play_file
def test_live_audio_player_test_mode_noop(monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    sd = _FakeSD()
    player = LiveAudioPlayer(sd_module=sd)
    assert player.play(_make_wav(0.1)) is False
    assert sd.open_count == 0
    assert player.is_playing() is False


def test_live_audio_player_volume_and_80ms_cosine_fade(monkeypatch):
    monkeypatch.delenv("DFY_TEST_MODE", raising=False)
    sd = _FakeSD(block_delay_sec=0.015)
    player = LiveAudioPlayer(volume_getter=lambda: 50.0, sd_module=sd)
    wav = _make_wav(duration_sec=0.5, sr=16000, amp=16384)

    th = threading.Thread(target=player.play, args=(wav,), daemon=True)
    th.start()
    deadline = time.monotonic() + 1.0
    while not player.is_playing() and time.monotonic() < deadline:
        time.sleep(0.005)
    assert player.is_playing() is True
    time.sleep(0.05)

    assert player.stop(fade_ms=80.0) is True
    th.join(timeout=1.5)
    assert player.is_playing() is False
    ratio = player.played_ratio()
    assert 0.0 < ratio < 0.95

    # 验证输出波形已按 50% 缩放，且末尾因余弦淡出平滑归零
    full = np.concatenate([b[:, 0] for b in sd.blocks])
    assert float(np.max(np.abs(full))) <= 0.30  # 16384/32768 * 0.5 = 0.25
    assert abs(float(full[-1])) < 1e-5


def test_voice_player_play_file_and_stop(monkeypatch, tmp_path):
    monkeypatch.delenv("DFY_TEST_MODE", raising=False)
    wav_path = tmp_path / "reply.wav"
    wav_path.write_bytes(_make_wav(duration_sec=0.35, sr=16000, amp=10000))

    sd = _FakeSD(block_delay_sec=0.015)
    vp = VoicePlayer(lambda: {"volume": 80})
    vp._live_player = LiveAudioPlayer(volume_getter=lambda: 80.0, sd_module=sd)

    assert vp.play_file(str(wav_path), volume=75) is True
    deadline = time.monotonic() + 1.0
    while not vp.is_playing() and time.monotonic() < deadline:
        time.sleep(0.005)
    assert vp.is_playing() is True
    time.sleep(0.04)

    assert vp.stop(fade_ms=80.0) is True
    assert vp.is_playing() is False
    assert 0.0 < vp.played_ratio() < 1.0


def test_voice_player_play_file_blocked_in_test_mode(monkeypatch, tmp_path):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    wav_path = tmp_path / "reply.wav"
    wav_path.write_bytes(_make_wav(duration_sec=0.1))
    vp = VoicePlayer(lambda: {"volume": 80})
    assert vp.play_file(str(wav_path), volume=80) is False


# ------------------------------------------------------------ 2. 多句连续流式 TTS & 复用拼接 WAV
def test_continuous_multi_sentence_stream_and_wav_reuse(tmp_path):
    played = []
    lb = LiveVoiceSession(play_fn=lambda item: played.append(item))
    synthesized = []

    class _FakeVoice:
        def synthesize(self, cfg, text, emotion=""):
            synthesized.append(text)
            return _make_wav(duration_sec=0.06, sr=16000), ""

    vc = VoiceCoordinator(SimpleNamespace(cfg={}), lambda: _FakeVoice(), str(tmp_path))
    vc._live_bridge = lb
    vc._voice_cache_dir = str(tmp_path)

    class _FakeWin:
        def __init__(self):
            self.pet = SimpleNamespace(
                _work_state="working",
                _voice_coordinator=vc,
                voice_cfg=lambda: {"enabled": True, "chat_voice_reply": True},
                set_work_state=lambda s: None,
            )
            self.busy = True
            self.current_text = ""
            self._n_chunk = 0
            self._turn_voice_mode = True
            self._turn_is_sing = False
            self._live_turn_id = lb.begin_turn(True)
            self._chat_runtime = {"log": lambda *a, **k: None}

        def _is_voice_reply_mode(self):
            return True

        def _live_synth_async(self, tid, sents):
            return stream_handler._live_synth_async(self, tid, sents)

        def _scroll_bottom_if_follow(self):
            pass

    w = _FakeWin()
    try:
        stream_handler._on_chunk(w, "今天天气真不错。")
        stream_handler._on_chunk(w, "我们一起去散步吧！")
        stream_handler._on_chunk(w, "顺便买杯奶茶")
        stream_handler._live_finish_async(w, w._live_turn_id)

        worker = w._live_synth_worker
        assert worker is not None
        wav, ok = worker.wait_and_collect(timeout=2.0)
        assert ok is True
        assert len(synthesized) == 3
        assert synthesized == ["今天天气真不错。", "我们一起去散步吧！", "顺便买杯奶茶"]
        # 复用落盘，不再二次合成
        path, sec, err = vc.save_wav_bytes(wav)
        assert err == "" and os.path.isfile(path) and sec >= 0.15
        assert len(concat_wav_chunks([_make_wav(0.05), _make_wav(0.05)])) > len(_make_wav(0.05))
    finally:
        lb.close()


# ------------------------------------------------------------ 3. SenseVoice 情绪提示单次注入（不污染 system 与气泡）
def test_voice_emotion_hint_injected_once_only_in_llm_user_msg():
    class _FakeWin:
        def __init__(self):
            self.pet = SimpleNamespace(cfg={})
            self.messages = [
                {"role": "user", "content": "哈哈今天好开心"},
            ]
            self.summary = ""
            self.summarized_upto = 0
            self._pending_voice_emotion_hint = "[用户当前语气: 开心]"
            self._chat_runtime = {
                "persona_from_cfg": lambda cfg: "persona",
                "build_system_prompt": lambda *a, **k: "FIXED_SYS_PREFIX",
                "APP_DIR": ".",
                "HISTORY_MSG_LIMIT": 20,
                "HISTORY_MSG_MIN": 4,
                "HISTORY_MSG_MAX": 40,
                "log": lambda *a, **k: None,
                "logging": SimpleNamespace(WARNING=30),
            }

        def _partner_cfg(self):
            return {}

        def _try_match_cached_cover(self, *a, **k):
            return None

        def _prepare_system_and_weather(self, sys_text):
            return sys_text, None

    w = _FakeWin()
    msgs1 = prompt_builder._build_request_messages(w)
    assert msgs1[0] == {"role": "system", "content": "FIXED_SYS_PREFIX"}
    user_msgs = [m for m in msgs1 if m["role"] == "user"]
    assert any("[用户当前语气: 开心]" in m["content"] for m in user_msgs)
    # 原始消息与气泡内容干净无污染
    assert w.messages[0]["content"] == "哈哈今天好开心"
    # 仅消费一次
    assert w._pending_voice_emotion_hint == ""
    msgs2 = prompt_builder._build_request_messages(w)
    assert all("[用户当前语气: 开心]" not in m["content"] for m in msgs2)


# ------------------------------------------------------------ 4. 打断时听觉截断（truncate_spoken_history）
def test_handle_chat_barge_in_truncates_last_assistant_message():
    saved = []
    stopped = []

    class _FakeVC:
        def is_live_playing(self):
            return True

        def played_ratio(self):
            return 0.45

        def barge_in_voice(self, fade_ms=80.0):
            stopped.append(("vc", fade_ms))
            return True

    class _FakePlayer:
        def is_playing(self):
            return False

        def stop(self, fade_ms=80.0):
            stopped.append(("p", fade_ms))

    win = SimpleNamespace(
        pet=SimpleNamespace(_voice_coordinator=_FakeVC(), _voice_player=_FakePlayer()),
        messages=[
            {"role": "user", "content": "讲个长故事"},
            {"role": "assistant", "content": "从前有座山，山里有座庙，庙里有个老和尚在讲故事。"},
        ],
        save_history=lambda: saved.append(True),
    )

    assert handle_chat_barge_in(win, fade_ms=80.0) is True
    assert stopped == [("vc", 80.0), ("p", 80.0)]
    assert saved == [True]
    assert win.messages[-1]["content"].endswith("…[被打断]")
    assert len(win.messages[-1]["content"]) < len("从前有座山，山里有座庙，庙里有个老和尚在讲故事。…[被打断]")

    # 已播完（>= 0.95）不截断
    msgs = [{"role": "assistant", "content": "说完了。"}]
    assert truncate_last_assistant_message(msgs, 0.96) is False
    assert msgs[0]["content"] == "说完了。"


# ------------------------------------------------------------ 5. 看屏通话按钮 & 静默截屏挂载
def test_voice_call_screen_toggle_attaches_screenshot(monkeypatch, tmp_path):
    from tests.conftest import get_qapp
    get_qapp()
    panel = VoiceCallPanel()
    assert panel.screen_enabled is False
    assert panel._screen_btn.objectName() == "CallScreenBtn"

    # DFY_TEST_MODE=1 下静默截屏安全返回空
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    assert _capture_call_screen_jpeg() == ""

    fake_jpg = tmp_path / "screen.jpg"
    fake_jpg.write_bytes(b"\xff\xd8\xff\xd9")
    monkeypatch.setattr(
        "petcore.chat.voice_call._capture_call_screen_jpeg",
        lambda max_side=1024: str(fake_jpg),
    )

    attached = []
    sent = []

    class _FakeInput:
        def __init__(self):
            self.txt = ""

        def setPlainText(self, t):
            self.txt = t

    from PySide6.QtWidgets import QWidget

    win = QWidget()
    win.pet = SimpleNamespace(voice_cfg=lambda: {"enabled": True})
    win.call_panel = panel
    win.top_bar = None
    win.input = _FakeInput()
    win.busy = False
    win._add_attachment_path = lambda p: attached.append(p)
    win.send_message = lambda: sent.append(win.input.txt)
    win._add_notice = lambda m: None
    eng = attach_voice_call_to_chat(win)
    try:
        # 默认关闭：不截屏
        eng.utterance_ready.emit("你好", "")
        assert attached == []
        assert sent == ["你好"]

        # 开启看屏：纯后台静默写入 _pending_call_screen_images（不往输入框塞附件、不弹窗）
        panel._on_screen()
        assert panel.screen_enabled is True
        eng.utterance_ready.emit("帮我看下这个报错", "[用户当前语气: 疑惑]")
        assert attached == []
        assert win._pending_call_screen_images == [str(fake_jpg)]
        assert sent == ["你好", "帮我看下这个报错"]
        assert "[用户当前语气: 疑惑]" in win._pending_voice_emotion_hint

        # 验证 prompt_builder 消费 _pending_call_screen_images 转成隐式多模态 image_url 并清空
        from petcore.chat.prompt_builder import _apply_voice_emotion_hint
        msgs = [{"role": "user", "content": "帮我看下这个报错"}]
        _apply_voice_emotion_hint(win, msgs)
        assert win._pending_call_screen_images == []
        assert isinstance(msgs[0]["content"], list)
        assert msgs[0]["content"][0]["type"] == "text"
        assert any(p.get("type") == "image_url" for p in msgs[0]["content"])

        # 第二轮不会重复注入已清空的图像
        msgs2 = [{"role": "user", "content": "下一句"}]
        _apply_voice_emotion_hint(win, msgs2)
        assert isinstance(msgs2[0]["content"], str)

        # 重置 UI 恢复关闭
        panel.reset_ui()
        assert panel.screen_enabled is False
    finally:
        eng.stop()
        ov = getattr(win, "call_overlay", None)
        if ov is not None:
            ov.close()
        panel.close()
        win.close()


def test_attach_call_screen_views_includes_prior_changed_frame_and_heartbeat(monkeypatch, tmp_path):
    from PIL import Image
    from petcore.chat.voice_call_overlay import attach_call_screen_views
    from petcore.vision import call_screen as cs

    p_old = tmp_path / "old.jpg"
    p_new = tmp_path / "new.jpg"
    Image.new("RGB", (64, 36), (10, 10, 10)).save(p_old, format="JPEG")
    Image.new("RGB", (64, 36), (240, 240, 240)).save(p_new, format="JPEG")

    mem = cs.RollingScreenMemory(max_frames=3, max_age_sec=30.0, diff_threshold=0.04)
    assert mem.push_frame(str(p_old), str(p_old)) is True

    monkeypatch.setattr(cs, "capture_dual_view", lambda: [str(p_new)])
    monkeypatch.setattr(cs, "get_foreground_window_info", lambda: ("main.py - VS Code", "Code.exe", (0, 0, 800, 600)))

    attached = []
    badges = []
    win = SimpleNamespace(
        _add_attachment_path=lambda p: attached.append(p),
        call_overlay=SimpleNamespace(set_screen_presence=lambda s: badges.append(s)),
    )
    panel = SimpleNamespace(screen_enabled=True)
    attach_call_screen_views(win, panel, "看下代码", mem)

    assert attached == []
    assert win._pending_call_screen_images == [str(p_new), str(p_old)]
    assert badges == ["👁 正在看：main.py - VS Code"]

    # 后台心跳：DFY_TEST_MODE=1 下安全跳过截屏，但返回窗口徽标
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    b, saved = cs.capture_heartbeat_frame(mem, out_dir=str(tmp_path))
    assert b == "👁 正在看：main.py - VS Code"
    assert saved is None

    # 隐私窗口避让：即使允许截屏也跳过
    monkeypatch.setattr(cs, "get_foreground_window_info", lambda: ("1Password Vault", "1Password.exe", (0, 0, 800, 600)))
    b2, saved2 = cs.capture_heartbeat_frame(mem, out_dir=str(tmp_path), allow_in_test_mode=True)
    assert b2 == "🔒 隐私窗口已自动避让"
    assert saved2 is None


# ------------------------------------------------------------ 6. 标点噪声过滤（Call + PTT）
def test_noise_punctuation_filtered_in_call_and_ptt():
    assert has_spoken_content(".") is False
    assert has_spoken_content("。") is False
    assert has_spoken_content("... ?! \n ") is False
    assert has_spoken_content("你好。") is True
    assert has_spoken_content("ok.") is True

    # 1) VoiceCallEngine 过滤纯标点噪声
    streams = []
    utterances = []
    vad_flags = [0.9] * 10 + [0.05] * 25
    idx = [0]

    def fake_vad(samples, sample_rate=16000):
        i = idx[0]
        idx[0] += 1
        return vad_flags[i] if i < len(vad_flags) else 0.05

    class _S:
        def __init__(self, cb):
            self.cb = cb

        def stop(self):
            pass

        def close(self):
            pass

    rec = LocalSpeechRecognizer(
        VoiceInputConfig(min_speech_sec=0.1, min_silence_sec=0.25, parse_tags=True),
        vad_engine=fake_vad,
        asr_engine=lambda s, sample_rate=16000: "<|zh|><|NEUTRAL|><|Speech|>。",
    )
    eng = VoiceCallEngine(
        stream_factory=lambda cb: streams.append(_S(cb)) or streams[-1],
        recognizer_factory=lambda: rec,
    )
    eng.utterance_ready.connect(
        lambda t, h: utterances.append((t, h)), Qt.ConnectionType.DirectConnection)
    assert eng.start() is True
    n = int(SAMPLE_RATE * 0.032)
    pcm = struct.pack("<%dh" % n, *([2000, -2000] * (n // 2)))
    for _ in range(30):
        streams[0].cb(pcm)
    time.sleep(0.15)
    eng.stop()
    assert utterances == []

    # 2) VoicePttController 过滤纯标点噪声
    got = []
    errs = []
    ctrl = VoicePttController(
        recognizer_factory=lambda: SimpleNamespace(recognize_pcm16=lambda p: {"text": "。"}),
    )
    ctrl.recognized.connect(lambda t: got.append(t), Qt.ConnectionType.DirectConnection)
    ctrl.error_occurred.connect(lambda e: errs.append(e), Qt.ConnectionType.DirectConnection)
    ctrl._recognize_worker(b"\x01\x00" * 1600)
    assert got == []
    assert len(errs) == 1
