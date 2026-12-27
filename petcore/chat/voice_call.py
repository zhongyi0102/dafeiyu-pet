# -*- coding: utf-8 -*-
"""voice_call.py — 桌面「📞 语音通话」全双工引擎与通话面板。"""
from __future__ import annotations

import logging
import struct
import threading
import time

from PySide6.QtCore import QObject, Qt, QTimer, Signal

from petcore.chat.voice_call_helpers import (
    bind_call_aec_observer as _bind_call_aec_observer,
    capture_call_screen_jpeg as _capture_call_screen_jpeg,
    ensure_call_voice_cfg as _ensure_call_voice_cfg,
    init_call_trackers as _init_call_trackers,
    make_speaker_aec as _make_speaker_aec,
    on_call_hangup as _on_call_hangup,
    on_call_started as _on_call_started,
    poll_call_state as _poll_call_state,
    resolve_asr_backend as _resolve_asr_backend,
)
from petcore.chat.voice_ptt import (
    BLOCK_SAMPLES,
    CHANNELS,
    SAMPLE_RATE,
    handle_chat_barge_in,
    pcm16_rms_norm,
)
from petcore.consts import log
from petcore.timeouts import PORT_CHECK
from petcore.voice.audio_bus import BargeInPrerollBuffer, TailEchoGuard
from petcore.voice.live_playback import has_spoken_content
from petcore.voice.voice_input import (
    EchoSuppressor,
    LocalSpeechRecognizer,
    VoiceInputConfig,
)

BARGE_IN_PRESETS = {
    "quick": {"frames": 3, "vad_threshold": 0.58, "rms_floor": 650.0},
    "normal": {"frames": 5, "vad_threshold": 0.65, "rms_floor": 820.0},
    "patient": {"frames": 8, "vad_threshold": 0.75, "rms_floor": 1150.0},
}
_PLAY_LEVEL_QUIET = 0.08
_PLAY_LEVEL_RELAX = 0.75
_PLAY_LEVEL_MIN_FLOOR = 450.0
_PLAY_LEVEL_EMIT_INTERVAL = 0.05
_THINKING_BARGE_IN_GRACE_SEC = 0.55
_THINKING_BARGE_IN_MIN_FLOOR = 1150.0

from petcore.chat.voice_call_panel import VoiceCallPanel, _STATE_META  # noqa: F401


class VoiceCallEngine(QObject):
    """全双工免按键语音通话引擎（Qt 信号安全回主线程）。"""

    state_changed = Signal(str, str)        # (state, label)
    level_changed = Signal(float)           # 0.0 ~ 1.0
    play_level_changed = Signal(float)      # 0.0 ~ 1.0 AI 播放电平（AEC 参考信号）
    utterance_ready = Signal(str, str)      # (text, prompt_hint)
    barge_in_triggered = Signal()           # 检测到用户插嘴打断
    stop_llm_requested = Signal()           # 主线程安全停止 LLM 流式生成
    error_occurred = Signal(str)

    def __init__(
        self,
        parent=None,
        *,
        stream_factory=None,
        recognizer_factory=None,
        barge_in_fn=None,
        stop_llm_fn=None,
        barge_in_frames: int = 8,
        barge_in_vad_threshold: float | None = None,
        barge_in_sensitivity: str | None = None,
        asr_backend_getter=None,
        aec_binder=None,
    ) -> None:
        super().__init__(parent)
        self._stream_factory = stream_factory
        self._recognizer_factory = recognizer_factory
        self._asr_backend_getter = asr_backend_getter
        self._aec_binder = aec_binder
        self._recognizer_backend: str | None = None
        self._barge_in_fn = barge_in_fn
        self._stop_llm_fn = stop_llm_fn
        self._barge_in_need = max(1, int(barge_in_frames))
        self._barge_in_vad_threshold = float(
            0.75 if barge_in_vad_threshold is None else barge_in_vad_threshold
        )
        self._enforce_callable_vad = (
            barge_in_vad_threshold is not None or self._barge_in_need >= 8
        )

        self._lock = threading.Lock()
        self._active = False
        self._muted = False
        self._singing_paused = False
        self._state = "idle"
        self._stream = None
        self._recognizer = None
        self._echo = EchoSuppressor(VoiceInputConfig(
            barge_in_rms_boost=2.4,
            vad_threshold=0.03,
        ))
        self._echo.barge_in_rms_floor = 1150.0
        self._barge_in_rms_floor_base = 1150.0
        self._barge_in_sensitivity: str | None = None
        self._play_level = 0.0
        self._last_play_level_ts = 0.0
        self._thinking_since = 0.0
        self._aec = _make_speaker_aec(SAMPLE_RATE)
        self._preroll = BargeInPrerollBuffer(sample_rate=SAMPLE_RATE)
        self._tail_guard = TailEchoGuard()
        self._barge_streak = 0
        self._last_level_ts = 0.0
        self._pcm_queue: list[bytes] = []
        self._wake = threading.Event()
        self._worker: threading.Thread | None = None
        if barge_in_sensitivity is not None:
            self.set_barge_in_sensitivity(barge_in_sensitivity)

    @property
    def play_level(self) -> float:
        return self._play_level

    @property
    def barge_in_sensitivity(self) -> str | None:
        return self._barge_in_sensitivity

    def set_barge_in_sensitivity(self, mode: str) -> bool:
        """按预设档位切换打断灵敏度（quick / normal / patient）。"""
        key = str(mode or "").strip().lower()
        preset = BARGE_IN_PRESETS.get(key)
        if preset is None:
            return False
        with self._lock:
            self._barge_in_sensitivity = key
            self._barge_in_need = max(1, int(preset["frames"]))
            self._barge_in_vad_threshold = float(preset["vad_threshold"])
            self._barge_in_rms_floor_base = float(preset["rms_floor"])
            self._barge_streak = 0
        self._echo.barge_in_rms_floor = self._barge_in_rms_floor_base
        self._enforce_callable_vad = True
        return True

    def effective_barge_in_rms_floor(self) -> float:
        """AI 播放电平很低（句间停顿）时动态放宽有效打断能量门限。"""
        floor = self._barge_in_rms_floor_base
        if self._play_level < _PLAY_LEVEL_QUIET:
            return max(_PLAY_LEVEL_MIN_FLOOR, floor * _PLAY_LEVEL_RELAX)
        return floor

    def _emit_play_level_zero(self) -> None:
        with self._lock:
            was = self._play_level != 0.0
            self._play_level = 0.0
        if was:
            self.play_level_changed.emit(0.0)

    @property
    def active(self) -> bool:
        with self._lock:
            return self._active

    @property
    def muted(self) -> bool:
        with self._lock:
            return self._muted

    @property
    def singing_paused(self) -> bool:
        with self._lock:
            return self._singing_paused

    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    def start(self) -> bool:
        """开启全双工语音通话。"""
        with self._lock:
            if self._active:
                return True
            self._active = True
            self._muted = False
            self._singing_paused = False
            self._state = "listening"
            self._barge_streak = 0
            self._thinking_since = 0.0
            self._pcm_queue.clear()
            self._wake.clear()
        self._preroll.clear()
        self._tail_guard.reset()

        try:
            rec = self._ensure_recognizer()
            ok, reason = rec.availability()
            if not ok:
                raise RuntimeError(reason)
            rec.reset()
            stream = self._open_stream()
            with self._lock:
                self._stream = stream
        except Exception as ex:
            with self._lock:
                self._active = False
                self._state = "idle"
                self._stream = None
            msg = "无法开启语音通话：%s" % ex
            log("[语音通话] %s" % msg, logging.WARNING)
            self.error_occurred.emit(msg)
            self.state_changed.emit("idle", "")
            return False

        self._worker = threading.Thread(
            target=self._process_loop, name="dfy-voice-call", daemon=True,
        )
        self._worker.start()
        if self._aec is not None:
            self._aec.reset()
        if callable(self._aec_binder):
            self._aec_binder(self.feed_aec_reference)
        log("[语音通话] 通话已开启 (asr=%s, sensitivity=%s)" % (
            self._recognizer_backend, self._barge_in_sensitivity or "default"))
        self._emit_state("listening")
        return True

    def stop(self) -> None:
        """挂断通话并释放麦克风流。"""
        if callable(self._aec_binder):
            self._aec_binder(None)
        if self._aec is not None:
            self._aec.reset()
        self._preroll.clear()
        self._tail_guard.reset()
        with self._lock:
            was = self._active
            self._active = False
            self._singing_paused = False
            self._state = "idle"
            stream = self._stream
            self._stream = None
            self._pcm_queue.clear()
        self._wake.set()
        self._close_stream(stream)
        self._echo.set_tts_playing(False)
        self._emit_play_level_zero()
        if was:
            log("[语音通话] 通话已挂断")
            self.level_changed.emit(0.0)
            self.state_changed.emit("idle", "")

    def set_muted(self, muted: bool) -> None:
        with self._lock:
            if not self._active:
                return
            self._muted = bool(muted)
            self._barge_streak = 0
            st = "muted" if self._muted else ("singing" if self._singing_paused else "listening")
            self._state = st
        self._emit_state(st)

    def trigger_manual_barge_in(self) -> None:
        """手动点「打断」按钮：立即停播 + 停生成 + 回到聆听态。"""
        if not self.active:
            return
        self._fire_barge_in()

    def sync_playback_state(self, *, busy: bool, playing: bool, singing: bool = False) -> None:
        """主线程周期同步聊天生成、语音播放与翻唱状态（翻唱时软暂停收麦不改手动静音）。"""
        emit = None
        with self._lock:
            if not self._active:
                return
            self._singing_paused = bool(singing)
            if self._muted:
                return
            if self._singing_paused:
                self._echo.set_tts_playing(False)
                self._pcm_queue.clear()
                self._barge_streak = 0
                if self._state != "singing":
                    self._state = "singing"
                    emit = "singing"
            elif playing:
                self._echo.set_tts_playing(True, tts_rms=700.0)
                self._tail_guard.mark_tts_start()
                if self._state != "speaking":
                    self._state = "speaking"
                    self._barge_streak = 0
                    emit = "speaking"
            elif busy:
                if self._state == "speaking":
                    self._tail_guard.mark_tts_end()
                self._echo.set_tts_playing(True, tts_rms=0.0)
                if self._state not in ("thinking", "hearing"):
                    self._state = "thinking"
                    self._thinking_since = time.monotonic()
                    self._barge_streak = 0
                    emit = "thinking"
            else:
                if self._state == "speaking":
                    self._tail_guard.mark_tts_end()
                self._echo.set_tts_playing(False)
                if self._state in ("speaking", "thinking", "singing"):
                    self._state = "listening"
                    self._barge_streak = 0
                    emit = "listening"
        if emit:
            self._emit_state(emit)
        if not playing:
            self._emit_play_level_zero()

    def _emit_state(self, st: str) -> None:
        _, label = _STATE_META.get(st, ("#3b82f6", ""))
        self.state_changed.emit(st, label)

    def _resolve_asr_backend(self) -> str:
        if callable(self._asr_backend_getter):
            bk = str(self._asr_backend_getter() or "sensevoice").strip().lower()
            return bk if bk in ("sensevoice", "paraformer") else "sensevoice"
        return _resolve_asr_backend(self.parent())

    def _ensure_recognizer(self):
        bk = self._resolve_asr_backend()
        if (
            self._recognizer is not None
            and not callable(self._recognizer_factory)
            and self._recognizer_backend != bk
        ):
            self._recognizer = None
        if self._recognizer is None:
            if callable(self._recognizer_factory):
                self._recognizer = self._recognizer_factory()
            else:
                self._recognizer = LocalSpeechRecognizer(VoiceInputConfig(
                    sample_rate=SAMPLE_RATE,
                    min_speech_sec=0.22,
                    min_silence_sec=0.38,
                    parse_tags=True,
                    asr_backend=bk,
                ))
            self._recognizer_backend = bk
        return self._recognizer

    def _open_stream(self):
        if callable(self._stream_factory):
            return self._stream_factory(self._on_audio_chunk)
        import sounddevice as sd

        def _cb(indata, frames, time_info, status):
            del frames, time_info, status
            self._on_audio_chunk(bytes(indata))

        stream = sd.RawInputStream(
            samplerate=SAMPLE_RATE,
            channels=CHANNELS,
            dtype="int16",
            blocksize=BLOCK_SAMPLES,
            callback=_cb,
        )
        stream.start()
        return stream

    @staticmethod
    def _close_stream(stream) -> None:
        if stream is None:
            return
        for fn_name in ("stop", "close"):
            fn = getattr(stream, fn_name, None)
            if callable(fn):
                try:
                    fn()
                except Exception:
                    pass

    def _on_audio_chunk(self, pcm: bytes) -> None:
        if not pcm:
            return
        emit_lvl = None
        now = time.monotonic()
        with self._lock:
            if not self._active or self._muted or self._singing_paused:
                return
            # 队列上限防积压（最多保留约 2 秒未处理帧）
            if len(self._pcm_queue) < 64:
                self._pcm_queue.append(pcm)
            if now - self._last_level_ts >= 0.06:
                self._last_level_ts = now
                emit_lvl = pcm16_rms_norm(pcm)
        self._wake.set()
        if emit_lvl is not None:
            self.level_changed.emit(emit_lvl)

    def _fire_barge_in(self, *, replay_preroll: bool = False) -> None:
        with self._lock:
            prev_st = self._state
        log("[语音通话] 触发打断: state=%s replay_preroll=%s" % (prev_st, bool(replay_preroll)))
        if callable(self._barge_in_fn):
            try:
                self._barge_in_fn()
            except Exception:
                pass
        self.stop_llm_requested.emit()
        if callable(self._stop_llm_fn):
            try:
                self._stop_llm_fn()
            except Exception:
                pass
        self._echo.set_tts_playing(False)
        self._tail_guard.reset()
        self._emit_play_level_zero()
        with self._lock:
            self._barge_streak = 0
            if self._active and not self._muted and not self._singing_paused:
                self._state = "hearing"
        head_pcm = self._preroll.pop_preroll() if replay_preroll else b""
        if not replay_preroll:
            self._preroll.clear()
        if self._recognizer is not None:
            try:
                self._recognizer.reset()
                if head_pcm:
                    self._recognizer.feed_pcm16(head_pcm)
            except Exception:
                pass
        self.barge_in_triggered.emit()
        self._emit_state("hearing")

    def _process_loop(self) -> None:
        while True:
            self._wake.wait(timeout=PORT_CHECK * 0.25)
            self._wake.clear()
            with self._lock:
                if not self._active:
                    return
                batch = self._pcm_queue[:]
                self._pcm_queue.clear()
            for pcm in batch:
                self._handle_frame(pcm)

    def _eval_barge_in_vad(self, pcm: bytes, threshold: float | None = None) -> bool:
        """播放态叠加 Silero VAD 高阈值（默认 >= 0.75），过滤大响动与回声误触。"""
        rec = self._recognizer
        vad_eng = getattr(rec, "_vad_engine", None) if rec is not None else None
        if vad_eng is None:
            return True
        fn = getattr(vad_eng, "is_speech", None)
        if not callable(fn):
            if not self._enforce_callable_vad:
                return True
            fn = vad_eng
        n = len(pcm) // 2
        if n <= 0:
            return False
        samples = [v / 32768.0 for v in struct.unpack("<%dh" % n, pcm[: n * 2])]
        thr = self._barge_in_vad_threshold if threshold is None else float(threshold)
        try:
            try:
                prob = fn(samples, sample_rate=SAMPLE_RATE)
            except TypeError:
                prob = fn(samples)
            if isinstance(prob, (list, tuple)) and prob:
                prob = prob[0]
            return float(prob) >= thr
        except Exception:
            return False

    def feed_aec_reference(self, pcm16_bytes: bytes, sample_rate: int = SAMPLE_RATE) -> None:
        if self._aec is not None:
            self._aec.feed_reference_pcm16(pcm16_bytes, sample_rate=sample_rate)
        now = time.monotonic()
        if now - self._last_play_level_ts < _PLAY_LEVEL_EMIT_INTERVAL:
            return
        self._last_play_level_ts = now
        lvl = pcm16_rms_norm(pcm16_bytes) if pcm16_bytes else 0.0
        lvl = max(0.0, min(1.0, float(lvl or 0.0)))
        with self._lock:
            self._play_level = lvl
        self.play_level_changed.emit(lvl)

    def _handle_frame(self, pcm: bytes) -> None:
        with self._lock:
            if not self._active or self._muted or self._singing_paused:
                return
            st = self._state
        if self._aec is not None:
            pcm, _ = self._aec.cancel_echo_pcm16(pcm)

        # 播放或思考态：缓存 AEC 后 clean_pcm 供打断回灌，防吞开头字
        if st in ("speaking", "thinking"):
            self._preroll.push(pcm)
            if st == "thinking":
                if (time.monotonic() - self._thinking_since) < _THINKING_BARGE_IN_GRACE_SEC:
                    self._barge_streak = 0
                    return
                self._echo.barge_in_rms_floor = max(
                    self._barge_in_rms_floor_base, _THINKING_BARGE_IN_MIN_FLOOR)
            else:
                self._echo.barge_in_rms_floor = self.effective_barge_in_rms_floor()
            triggered, _rms = self._echo.measure(pcm)
            if triggered:
                triggered = self._eval_barge_in_vad(pcm)
            if triggered:
                self._barge_streak += 1
                if self._barge_streak >= self._barge_in_need:
                    self._fire_barge_in(replay_preroll=True)
                    return
                return
            self._barge_streak = 0
            return

        rec = self._recognizer
        if rec is None:
            return
        # TTS 刚结束 200ms 内用无状态能量门控抑制房间尾音混响，严禁预喂入有状态 VAD
        if st == "listening" and not getattr(rec, "_in_speech", False):
            boost = self._tail_guard.vad_threshold_boost()
            if boost > 0.0 and pcm16_rms_norm(pcm) < min(0.95, 0.25 + boost):
                return
        try:
            events = rec.feed_pcm16(pcm)
        except Exception as ex:
            log("[语音通话] VAD/ASR 帧处理异常: %s" % ex, logging.DEBUG)
            return

        # 正在说话视觉反馈
        if getattr(rec, "_in_speech", False) and self.state == "listening":
            with self._lock:
                if self._state == "listening":
                    self._state = "hearing"
            self._emit_state("hearing")

        for ev in events or []:
            txt = str(ev.get("text") or "").strip()
            if not txt or not has_spoken_content(txt):
                continue
            hint = str(ev.get("prompt_hint") or "").strip()
            with self._lock:
                if not self._active:
                    return
                self._state = "thinking"
                self._thinking_since = time.monotonic()
                self._barge_streak = 0
            self._emit_state("thinking")
            self.utterance_ready.emit(txt, hint)


def attach_voice_call_to_chat(win) -> VoiceCallEngine:
    """将全双工语音通话引擎与面板绑定到 ChatWindow。"""
    def _stop_llm():
        if getattr(win, "busy", False) and hasattr(win, "stop_stream"):
            try:
                win.stop_stream()
            except Exception:
                pass

    eng = VoiceCallEngine(
        win,
        barge_in_fn=lambda: handle_chat_barge_in(win, fade_ms=80.0),
        aec_binder=lambda fn: _bind_call_aec_observer(win, fn),
    )
    eng.stop_llm_requested.connect(_stop_llm, Qt.ConnectionType.QueuedConnection)
    win.call_engine = eng
    panel = getattr(win, "call_panel", None)
    top_bar = getattr(win, "top_bar", None)
    from petcore.chat.voice_call_overlay import (
        CALL_STYLE_HINT,
        attach_call_screen_views,
        wire_call_companions,
    )
    overlay, screen_mem = wire_call_companions(win, eng, panel)
    mood_tracker, summary_rec = _init_call_trackers(win)

    poll = QTimer(win)
    poll.setInterval(180)

    def _poll_playback():
        if not eng.active:
            poll.stop()
            return
        _poll_call_state(win, eng, panel, overlay)

    poll.timeout.connect(_poll_playback)
    win._call_poll_timer = poll

    def _cleanup_screen_mem():
        if screen_mem is not None and hasattr(screen_mem, "cleanup"):
            screen_mem.cleanup()

    def _toggle_call():
        if eng.active:
            eng.stop()
            poll.stop()
            _cleanup_screen_mem()
            _on_call_hangup(win, mood_tracker, summary_rec)
            if panel is not None:
                panel.hide()
            if overlay is not None:
                overlay.hide()
            if top_bar is not None and hasattr(top_bar, "set_call_active"):
                top_bar.set_call_active(False)
            return
        _ensure_call_voice_cfg(win)
        if panel is not None:
            panel.reset_ui()
        if eng.start():
            _on_call_started(win, panel, overlay, summary_rec)
            if panel is not None:
                panel.show()
            if overlay is not None:
                overlay.show()
            if top_bar is not None and hasattr(top_bar, "set_call_active"):
                top_bar.set_call_active(True)
            poll.start()

    if top_bar is not None and hasattr(top_bar, "call_toggled"):
        top_bar.call_toggled.connect(_toggle_call)
    eng.state_changed.connect(lambda st, _l="": _cleanup_screen_mem() if st == "idle" else None)
    if panel is not None:
        panel.mute_toggled.connect(eng.set_muted)
        panel.barge_in_clicked.connect(eng.trigger_manual_barge_in)
        panel.hangup_clicked.connect(_toggle_call)
        _wire_call_sensitivity(win, eng, panel)
        eng.state_changed.connect(
            lambda st, lbl: panel.set_call_state(st, lbl) if st != "idle" else None)
        eng.level_changed.connect(panel.set_level)

    from petcore.chat.voice_call_helpers import dispatch_call_utterance as _dispatch_utt
    eng.utterance_ready.connect(
        lambda t, h: _dispatch_utt(
            win, panel, screen_mem, mood_tracker, t, h,
            CALL_STYLE_HINT, attach_call_screen_views, _capture_call_screen_jpeg))
    eng.barge_in_triggered.connect(
        lambda: panel.set_subtitle("已打断，请直接说…") if panel is not None else None)
    eng.error_occurred.connect(
        lambda m: win._add_notice("📞 " + str(m)) if hasattr(win, "_add_notice") else None)
    room_bridge = getattr(win, "_companion_room_bridge", None)
    if room_bridge is not None and callable(getattr(room_bridge, "bind_voice_engine", None)):
        room_bridge.bind_voice_engine(eng)
    return eng


def _wire_call_sensitivity(win, eng: VoiceCallEngine, panel) -> None:
    """绑定通话面板三档打断灵敏度到引擎并持久化到配置。"""
    saved = "normal"
    try:
        vcfg = win.pet.voice_cfg() if hasattr(win, "pet") and callable(getattr(win.pet, "voice_cfg", None)) else {}
        saved = str((vcfg or {}).get("call_barge_in_sensitivity") or "normal").strip().lower()
    except Exception:
        saved = "normal"
    if saved not in BARGE_IN_PRESETS:
        saved = "normal"
    eng.set_barge_in_sensitivity(saved)
    if hasattr(panel, "set_sensitivity"):
        panel.set_sensitivity(saved, emit=False)

    def _on_sens(mode: str) -> None:
        norm = mode if mode in BARGE_IN_PRESETS else "normal"
        eng.set_barge_in_sensitivity(norm)
        try:
            cfg = getattr(getattr(win, "pet", None), "cfg", None)
            if isinstance(cfg, dict):
                v = cfg.setdefault("voice", {})
                if isinstance(v, dict):
                    v["call_barge_in_sensitivity"] = norm
                save = getattr(win.pet, "save_cfg", None)
                if callable(save):
                    save()
        except Exception:
            pass

    if hasattr(panel, "sensitivity_changed"):
        panel.sensitivity_changed.connect(_on_sens)
