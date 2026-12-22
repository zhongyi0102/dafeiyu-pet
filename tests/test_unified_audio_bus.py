# -*- coding: utf-8 -*-
"""Stage 9: 统一单 LiveAudioPlayer 输出总线 + SpeakerReferenceAEC 回环 + 语音通话快路径测试。"""
from __future__ import annotations

import io
import math
import types
import wave

import numpy as np

from petcore.chat import stream_handler
from petcore.chat.voice_call import VoiceCallEngine, attach_voice_call_to_chat
from petcore.chat.workers import ChatWorker
from petcore.voice.coordinator import VoiceCoordinator
from petcore.voice.live_playback import LiveAudioPlayer
from petcore.voice.tts import VoicePlayer


def _make_sine_pcm16(n_samples: int, sr: int = 16000, freq: float = 440.0, amp: float = 0.5) -> bytes:
    t = np.arange(n_samples, dtype=np.float32) / float(sr)
    sig = amp * np.sin(2.0 * math.pi * freq * t)
    return np.round(np.clip(sig, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()


def _make_wav_bytes(pcm16: bytes, sr: int = 16000, ch: int = 1) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(ch)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm16)
    return buf.getvalue()


class _FakeCallbackStop(Exception):
    pass


class _FakeSoundDevice:
    CallbackStop = _FakeCallbackStop

    def __init__(self):
        self.written_raw: list[bytes] = []
        self.callback_blocks: int = 0

    def OutputStream(self, *, samplerate, channels, dtype, blocksize, callback, finished_callback=None):
        sd_ref = self

        class _StreamCtx:
            def __enter__(self):
                for _ in range(64):
                    out = np.zeros((blocksize, channels), dtype=np.float32)
                    sd_ref.callback_blocks += 1
                    try:
                        callback(out, blocksize, None, None)
                    except _FakeCallbackStop:
                        break
                if callable(finished_callback):
                    finished_callback()
                return self

            def __exit__(self, *_exc):
                return False

        return _StreamCtx()

    def RawOutputStream(self, *, samplerate, channels, dtype, blocksize):
        sd_ref = self

        class _RawCtx:
            def __enter__(self):
                return self

            def write(self, data: bytes):
                sd_ref.written_raw.append(bytes(data))

            def __exit__(self, *_exc):
                return False

        return _RawCtx()


# ---------------------------------------------------------------------------
# 1. Unified single LiveAudioPlayer output bus
# ---------------------------------------------------------------------------

def test_coordinator_and_voice_player_share_single_live_player():
    vp = VoicePlayer(cfg_getter=lambda: {"volume": 80})
    app = types.SimpleNamespace(_voice_player=vp, cfg={})
    vc = VoiceCoordinator(app=app, voice_factory=lambda: None, app_dir=".")

    lp_vp = vp._get_live_player()
    lp_vc = vc._get_live_player()
    assert lp_vp is not None
    assert lp_vc is lp_vp


def test_coordinator_falls_back_when_voice_player_absent():
    app = types.SimpleNamespace(cfg={})
    vc = VoiceCoordinator(app=app, voice_factory=lambda: None, app_dir=".")
    lp = vc._get_live_player()
    assert isinstance(lp, LiveAudioPlayer)


# ---------------------------------------------------------------------------
# 2. LiveAudioPlayer pcm_observer in play() and play_pcm_stream()
# ---------------------------------------------------------------------------

def test_live_audio_player_invokes_pcm_observer_on_play_and_stream(monkeypatch):
    monkeypatch.delenv("DFY_TEST_MODE", raising=False)
    fake_sd = _FakeSoundDevice()
    lp = LiveAudioPlayer(volume_getter=lambda: 100.0, sd_module=fake_sd)

    observed: list[tuple[bytes, int]] = []
    lp.set_pcm_observer(lambda pcm, sr: observed.append((pcm, sr)))

    # (a) WAV play()
    src_pcm = _make_sine_pcm16(1200, sr=24000, amp=0.4)
    wav_data = _make_wav_bytes(src_pcm, sr=24000, ch=1)
    ok_wav = lp.play({"wav_bytes": wav_data, "volume": 100.0})
    assert ok_wav is True
    assert observed
    assert all(sr == 24000 for _, sr in observed)
    total_wav_bytes = sum(len(b) for b, _ in observed)
    assert total_wav_bytes == len(src_pcm)

    # (b) play_pcm_stream()
    observed.clear()
    stream_pcm = _make_sine_pcm16(2048, sr=16000, amp=0.35)
    ok_stream = lp.play_pcm_stream(
        iter([stream_pcm[:1024], stream_pcm[1024:]]),
        sample_rate=16000,
        volume=100.0,
        channels=1,
        prebuffer_ms=10.0,
    )
    assert ok_stream is True
    assert observed
    assert all(sr == 16000 for _, sr in observed)
    assert b"".join(b for b, _ in observed) == b"".join(fake_sd.written_raw)

    # (c) Observer exception must never break playback
    def _boom(_pcm, _sr):
        raise RuntimeError("observer crash")

    lp.set_pcm_observer(_boom)
    assert lp.play({"wav_bytes": wav_data, "volume": 100.0}) is True
    assert lp.play_pcm_stream(
        iter([stream_pcm]), sample_rate=16000, volume=100.0, channels=1, prebuffer_ms=10.0
    ) is True


# ---------------------------------------------------------------------------
# 3. SpeakerReferenceAEC loopback wired into VoiceCallEngine
# ---------------------------------------------------------------------------

class _StubRec:
    def __init__(self):
        self.frames: list[bytes] = []
        self._in_speech = False
        self._vad_engine = None

    def availability(self):
        return True, ""

    def reset(self):
        self.frames.clear()

    def feed_pcm16(self, pcm: bytes):
        self.frames.append(pcm)
        return []


class _StubStream:
    def start(self):
        pass

    def stop(self):
        pass

    def close(self):
        pass


def test_voice_call_engine_registers_observer_and_cancels_speaker_echo():
    vp = VoicePlayer(cfg_getter=lambda: {"volume": 80})
    shared_lp = vp._get_live_player()
    assert shared_lp is not None

    rec = _StubRec()
    bound_log: list[object] = []

    def _binder(fn):
        bound_log.append(fn)
        shared_lp.set_pcm_observer(fn)

    eng = VoiceCallEngine(
        stream_factory=lambda _cb: _StubStream(),
        recognizer_factory=lambda: rec,
        aec_binder=_binder,
    )
    assert eng.start() is True
    assert bound_log[-1] == eng.feed_aec_reference
    assert shared_lp._pcm_observer == eng.feed_aec_reference

    # Pass-through check when no speaker reference audio is fed
    raw_quiet = _make_sine_pcm16(512, sr=16000, freq=300.0, amp=0.1)
    eng._handle_frame(raw_quiet)
    assert rec.frames[-1] == raw_quiet

    # Simulate speaker reference loopback -> delayed attenuated echo in mic
    rng = np.random.default_rng(42)
    n_frames = 35
    frame_len = 512
    ref_all = (rng.standard_normal(n_frames * frame_len) * 0.4).astype(np.float32)
    delay = 16
    gain = 0.6
    mic_all = np.zeros_like(ref_all)
    mic_all[delay:] = gain * ref_all[:-delay]

    rec.frames.clear()
    for i in range(n_frames):
        s, e = i * frame_len, (i + 1) * frame_len
        ref_pcm = np.round(np.clip(ref_all[s:e], -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
        mic_pcm = np.round(np.clip(mic_all[s:e], -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
        eng.feed_aec_reference(ref_pcm, sample_rate=16000)
        eng._handle_frame(mic_pcm)

    # Compare tail mic RMS vs AEC-cleaned RMS fed to recognizer
    tail_mic = mic_all[-5 * frame_len :]
    tail_cleaned = np.frombuffer(b"".join(rec.frames[-5:]), dtype="<i2").astype(np.float32) / 32768.0
    mic_rms = float(np.sqrt(np.mean(tail_mic ** 2)))
    cleaned_rms = float(np.sqrt(np.mean(tail_cleaned ** 2)))
    assert cleaned_rms < mic_rms * 0.35

    eng.stop()
    assert bound_log[-1] is None
    assert shared_lp._pcm_observer is None


def test_attach_voice_call_binds_aec_observer_to_unified_player():
    from PySide6.QtCore import QObject
    from PySide6.QtWidgets import QApplication

    _app = QApplication.instance() or QApplication([])
    vp = VoicePlayer(cfg_getter=lambda: {"volume": 80})
    shared_lp = vp._get_live_player()
    pet = types.SimpleNamespace(_voice_player=vp, voice_cfg=lambda: {"enabled": True})

    class _Win(QObject):
        def __init__(self):
            super().__init__()
            self.pet = pet
            self.busy = False

    win = _Win()
    eng = attach_voice_call_to_chat(win)
    eng._stream_factory = lambda _cb: _StubStream()
    eng._recognizer_factory = lambda: _StubRec()
    assert eng.start() is True
    assert shared_lp._pcm_observer == eng.feed_aec_reference
    eng.stop()
    assert shared_lp._pcm_observer is None


# ---------------------------------------------------------------------------
# 4. Voice-reply / call fast-path bypasses _pace_open typing delay
# ---------------------------------------------------------------------------

def _make_stream_win(*, voice_mode: bool, call_active: bool):
    calls = {"voice_branch": 0, "pace_hold": 0, "pace_reset": 0, "text_branch": 0}

    class _FakeWin:
        busy = True
        _turn_user_text = "你好"
        _turn_voice_mode = voice_mode
        _turn_is_sing = False
        _pace_open = False
        _pace_deferred = None
        current_bubble = None
        current_text = ""
        call_engine = types.SimpleNamespace(active=call_active)
        pet = types.SimpleNamespace(
            set_work_state=lambda _s: None,
            voice_cfg=lambda: {"chat_voice_reply": voice_mode},
        )
        _chat_runtime = {"log": lambda *_a, **_k: None, "logging": types.SimpleNamespace(WARNING=30)}

        def _is_voice_reply_mode(self):
            return stream_handler._is_voice_reply_mode(self)

        def _resolve_turn_is_sing(self, _u):
            return False

        def _done_prepare_text(self, full, turn_user):
            return stream_handler._done_prepare_text(self, full, turn_user)

        def _done_humanize(self, full):
            return [(full, 0)]

        def _hide_typing(self):
            pass

        def _pace_reset(self):
            calls["pace_reset"] += 1
            self._pace_open = True
            self._pace_deferred = None

        def _pace_hold(self, _text, replace=False):
            calls["pace_hold"] += 1
            return None

        def _done_voice_branch(self, *_a):
            calls["voice_branch"] += 1

        def _done_text_branch(self, *_a):
            calls["text_branch"] += 1

        def _done_tail(self, *_a):
            pass

    return _FakeWin(), calls


def test_stream_handler_fast_path_bypasses_pace_delay_for_voice_and_call():
    # Voice-reply mode: immediate voice branch, no _pace_hold deferral
    win_v, calls_v = _make_stream_win(voice_mode=True, call_active=False)
    stream_handler._on_done(win_v, "你好呀", {})
    assert calls_v["voice_branch"] == 1
    assert calls_v["pace_hold"] == 0
    assert calls_v["pace_reset"] == 1

    # Active voice call: immediate execution even if voice_mode flag wasn't set
    win_c, calls_c = _make_stream_win(voice_mode=False, call_active=True)
    stream_handler._on_done(win_c, "我在听呢", {})
    assert calls_c["pace_hold"] == 0
    assert calls_c["pace_reset"] == 1
    assert calls_c["text_branch"] == 1

    # Plain text mode: still respects typing pace gate
    win_t, calls_t = _make_stream_win(voice_mode=False, call_active=False)
    stream_handler._on_done(win_t, "普通文字回复", {})
    assert calls_t["pace_hold"] == 1
    assert calls_t["text_branch"] == 0
    assert win_t._pace_deferred == ("普通文字回复", {})


# ---------------------------------------------------------------------------
# 5. Bonus: _try_agent_turn skips multimodal list content
# ---------------------------------------------------------------------------

def test_chat_worker_try_agent_turn_skips_multimodal_list_content(monkeypatch):
    called = {"agent": 0}
    from petcore.chat import agent_brain

    def _forbid(*_a, **_k):
        called["agent"] += 1
        raise AssertionError("agent_brain.run_agent_turn should not be called on multimodal list content")

    monkeypatch.setattr(agent_brain, "run_agent_turn", _forbid)
    msgs = [
        {"role": "system", "content": "sys"},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "帮我看看屏幕"},
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AAA"}},
            ],
        },
    ]
    worker = ChatWorker(msgs, "sk-test", base_url="http://127.0.0.1", model="m", enable_agent=True)
    assert worker._try_agent_turn() is False
    assert called["agent"] == 0
