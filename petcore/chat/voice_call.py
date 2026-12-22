# -*- coding: utf-8 -*-
"""voice_call.py — 桌面「📞 语音通话」全双工引擎与通话面板。"""
from __future__ import annotations

import logging
import struct
import threading
import time

from PySide6.QtCore import QObject, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from petcore.chat.call_companion import CallMoodTracker
from petcore.chat.voice_call_helpers import (
    bind_call_aec_observer as _bind_call_aec_observer,
    build_call_turn_hint as _build_call_turn_hint,
    capture_call_screen_jpeg as _capture_call_screen_jpeg,
    ensure_call_voice_cfg as _ensure_call_voice_cfg,
    make_speaker_aec as _make_speaker_aec,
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
from petcore.voice.live_playback import has_spoken_content
from petcore.voice.voice_input import (
    EchoSuppressor,
    LocalSpeechRecognizer,
    VoiceInputConfig,
)

_STATE_META = {
    "listening": ("#3b82f6", "聆听中 · 直接说话即可"),
    "hearing": ("#e85d5d", "听到你在说…"),
    "thinking": ("#8b5cf6", "大肥鱼思考中…"),
    "speaking": ("#14b8a6", "大肥鱼正在说 · 随时可插嘴"),
    "singing": ("#f59e0b", "翻唱中 · 已自动暂停收麦"),
    "muted": ("#94a3b8", "麦克风已静音"),
}


class VoiceCallEngine(QObject):
    """全双工免按键语音通话引擎（Qt 信号安全回主线程）。"""

    state_changed = Signal(str, str)        # (state, label)
    level_changed = Signal(float)           # 0.0 ~ 1.0
    utterance_ready = Signal(str, str)      # (text, prompt_hint)
    barge_in_triggered = Signal()           # 检测到用户插嘴打断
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
        self._aec = _make_speaker_aec(SAMPLE_RATE)
        self._barge_streak = 0
        self._last_level_ts = 0.0
        self._pcm_queue: list[bytes] = []
        self._wake = threading.Event()
        self._worker: threading.Thread | None = None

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
            self._pcm_queue.clear()
            self._wake.clear()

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
        self._emit_state("listening")
        return True

    def stop(self) -> None:
        """挂断通话并释放麦克风流。"""
        if callable(self._aec_binder):
            self._aec_binder(None)
        if self._aec is not None:
            self._aec.reset()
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
        if was:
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
                if self._state != "speaking":
                    self._state = "speaking"
                    self._barge_streak = 0
                    emit = "speaking"
            elif busy:
                self._echo.set_tts_playing(True, tts_rms=0.0)
                if self._state not in ("thinking", "hearing"):
                    self._state = "thinking"
                    emit = "thinking"
            else:
                self._echo.set_tts_playing(False)
                if self._state in ("speaking", "thinking", "singing"):
                    self._state = "listening"
                    self._barge_streak = 0
                    emit = "listening"
        if emit:
            self._emit_state(emit)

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

    def _fire_barge_in(self) -> None:
        if callable(self._barge_in_fn):
            try:
                self._barge_in_fn()
            except Exception:
                pass
        if callable(self._stop_llm_fn):
            try:
                self._stop_llm_fn()
            except Exception:
                pass
        self._echo.set_tts_playing(False)
        with self._lock:
            self._barge_streak = 0
            if self._active and not self._muted and not self._singing_paused:
                self._state = "hearing"
        if self._recognizer is not None:
            try:
                self._recognizer.reset()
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

    def _eval_barge_in_vad(self, pcm: bytes) -> bool:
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
        try:
            try:
                prob = fn(samples, sample_rate=SAMPLE_RATE)
            except TypeError:
                prob = fn(samples)
            if isinstance(prob, (list, tuple)) and prob:
                prob = prob[0]
            return float(prob) >= self._barge_in_vad_threshold
        except Exception:
            return False

    def feed_aec_reference(self, pcm16_bytes: bytes, sample_rate: int = SAMPLE_RATE) -> None:
        if self._aec is not None:
            self._aec.feed_reference_pcm16(pcm16_bytes, sample_rate=sample_rate)

    def _handle_frame(self, pcm: bytes) -> None:
        with self._lock:
            if not self._active or self._muted or self._singing_paused:
                return
            st = self._state
        if self._aec is not None:
            pcm, _ = self._aec.cancel_echo_pcm16(pcm)

        # 播放或思考态：用回声抑制 + 连续帧防抖检测真人插嘴；播放态叠加 Silero VAD 高阈值
        if st in ("speaking", "thinking"):
            triggered, _rms = self._echo.measure(pcm)
            if triggered and st == "speaking":
                triggered = self._eval_barge_in_vad(pcm)
            if triggered:
                self._barge_streak += 1
                if self._barge_streak >= self._barge_in_need:
                    self._fire_barge_in()
                else:
                    return
            else:
                self._barge_streak = 0
                return

        rec = self._recognizer
        if rec is None:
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
            self._emit_state("thinking")
            self.utterance_ready.emit(txt, hint)


class _CallSpectrum(QWidget):
    """16 根多状态动态声波条（按通话态实时变色）。"""

    def __init__(self, parent=None, n_bars: int = 16):
        super().__init__(parent)
        self._bars = [0.16] * n_bars
        self._color = QColor("#3b82f6")
        self.setFixedHeight(26)
        self.setMinimumWidth(116)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def set_color(self, hex_color: str) -> None:
        self._color = QColor(hex_color)
        self.update()

    def push_level(self, lvl: float) -> None:
        v = max(0.14, min(1.0, float(lvl)))
        self._bars = self._bars[1:] + [v]
        self.update()

    def paintEvent(self, event) -> None:
        del event
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        n = len(self._bars)
        gap = 3.0
        bw = max(3.0, (w - gap * (n - 1)) / max(1, n))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._color)
        for i, v in enumerate(self._bars):
            bh = max(4.0, v * (h - 4.0))
            x = i * (bw + gap)
            y = (h - bh) / 2.0
            p.drawRoundedRect(QRectF(x, y, bw, bh), bw / 2.0, bw / 2.0)
        p.end()


class VoiceCallPanel(QFrame):
    """豆包风格全双工语音通话面板（嵌入聊天顶栏下方，不挡聊天与工具）。"""

    mute_toggled = Signal(bool)
    screen_toggled = Signal(bool)
    barge_in_clicked = Signal()
    hangup_clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("VoiceCallPanel")
        self._muted = False
        self._screen_on = False
        self._offline_fallback = False
        self._base_status = "聆听中 · 直接说话即可"

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 10)
        root.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(10)

        self._spec = _CallSpectrum(self)
        top.addWidget(self._spec, 0)

        txt_col = QVBoxLayout()
        txt_col.setSpacing(2)
        self._status = QLabel("聆听中 · 直接说话即可")
        self._status.setObjectName("CallStatusLabel")
        self._sub = QLabel("支持随时插嘴打断 · 看屏 / 记待办 / 聊天全互通")
        self._sub.setObjectName("CallSubLabel")
        txt_col.addWidget(self._status)
        txt_col.addWidget(self._sub)
        top.addLayout(txt_col, 1)

        self._screen_btn = QPushButton("🖥 看屏")
        self._screen_btn.setObjectName("CallScreenBtn")
        self._screen_btn.setProperty("active", "false")
        self._screen_btn.setFixedHeight(28)
        self._screen_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._screen_btn.setToolTip("开启后每次说话自动静默截屏发给大肥鱼看")
        self._screen_btn.clicked.connect(self._on_screen)
        top.addWidget(self._screen_btn, 0)

        self._mute_btn = QPushButton("🎙 静音")
        self._mute_btn.setObjectName("CallMuteBtn")
        self._mute_btn.setFixedHeight(28)
        self._mute_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._mute_btn.clicked.connect(self._on_mute)
        top.addWidget(self._mute_btn, 0)

        self._cut_btn = QPushButton("✋ 打断")
        self._cut_btn.setObjectName("CallCutBtn")
        self._cut_btn.setFixedHeight(28)
        self._cut_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cut_btn.clicked.connect(self.barge_in_clicked.emit)
        top.addWidget(self._cut_btn, 0)

        self._hang_btn = QPushButton("挂断")
        self._hang_btn.setObjectName("CallHangBtn")
        self._hang_btn.setFixedHeight(28)
        self._hang_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hang_btn.clicked.connect(self.hangup_clicked.emit)
        top.addWidget(self._hang_btn, 0)

        root.addLayout(top)

    @property
    def screen_enabled(self) -> bool:
        return bool(self._screen_on)

    def _refresh_screen_btn(self) -> None:
        self._screen_btn.setText("🖥 看屏中" if self._screen_on else "🖥 看屏")
        self._screen_btn.setProperty("active", "true" if self._screen_on else "false")
        st = self._screen_btn.style()
        if st is not None:
            st.unpolish(self._screen_btn)
            st.polish(self._screen_btn)

    def _on_screen(self) -> None:
        self._screen_on = not self._screen_on
        self._refresh_screen_btn()
        self.screen_toggled.emit(self._screen_on)

    def _on_mute(self) -> None:
        self._muted = not self._muted
        self._mute_btn.setText("🔇 已静音" if self._muted else "🎙 静音")
        self.mute_toggled.emit(self._muted)

    def _render_status(self) -> None:
        base = self._base_status or "聆听中 · 直接说话即可"
        txt = f"{base} · 离线本地李诗雅" if self._offline_fallback else base
        self._status.setText(txt)

    def set_offline_fallback(self, active: bool) -> None:
        flag = bool(active)
        if flag == self._offline_fallback:
            return
        self._offline_fallback = flag
        self._render_status()

    def set_call_state(self, state: str, label: str) -> None:
        color, default_label = _STATE_META.get(state, ("#3b82f6", label))
        self._spec.set_color(color)
        self._base_status = label or default_label
        self._render_status()
        self._cut_btn.setVisible(state in ("speaking", "thinking"))

    def set_subtitle(self, text: str) -> None:
        s = (text or "").strip()
        if s:
            self._sub.setText(s[:48] + ("…" if len(s) > 48 else ""))

    def set_level(self, lvl: float) -> None:
        self._spec.push_level(lvl)

    def reset_ui(self) -> None:
        self._muted = False
        self._screen_on = False
        self._offline_fallback = False
        self._mute_btn.setText("🎙 静音")
        self._refresh_screen_btn()
        self.set_call_state("listening", "聆听中 · 直接说话即可")
        self._sub.setText("支持随时插嘴打断 · 看屏 / 记待办 / 聊天全互通")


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
        stop_llm_fn=_stop_llm,
        aec_binder=lambda fn: _bind_call_aec_observer(win, fn),
    )
    win.call_engine = eng
    panel = getattr(win, "call_panel", None)
    top_bar = getattr(win, "top_bar", None)
    from petcore.chat.voice_call_overlay import (
        CALL_STYLE_HINT,
        attach_call_screen_views,
        wire_call_companions,
    )
    overlay, screen_mem = wire_call_companions(win, eng, panel)
    mood_tracker = CallMoodTracker()
    win._call_mood_tracker = mood_tracker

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
            mood_tracker.on_call_ended(win)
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
        eng.state_changed.connect(
            lambda st, lbl: panel.set_call_state(st, lbl) if st != "idle" else None)
        eng.level_changed.connect(panel.set_level)

    def _on_utterance(text: str, hint: str):
        mood_tracker.record_utterance(text, hint)
        if panel is not None:
            panel.set_subtitle("你说：" + text)
        try:
            attach_call_screen_views(win, panel, text, screen_mem, _capture_call_screen_jpeg)
            if hasattr(win, "input"):
                win.input.setPlainText(text)
            base_hint = _build_call_turn_hint(
                hint, CALL_STYLE_HINT, screen_on=bool(panel and getattr(panel, "screen_enabled", False)))
            from petcore.chat.call_fast_tools import enrich_call_turn_context
            win._pending_voice_emotion_hint = enrich_call_turn_context(win, text, base_hint)
            if not getattr(win, "busy", False) and hasattr(win, "send_message"):
                win.send_message()
        except Exception as ex:
            log("[语音通话] 发送识别句失败: %s" % ex, logging.WARNING)

    eng.utterance_ready.connect(_on_utterance)
    eng.barge_in_triggered.connect(
        lambda: panel.set_subtitle("已打断，请直接说…") if panel is not None else None)
    eng.error_occurred.connect(
        lambda m: win._add_notice("📞 " + str(m)) if hasattr(win, "_add_notice") else None)
    return eng
