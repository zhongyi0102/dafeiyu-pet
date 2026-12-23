# -*- coding: utf-8 -*-
"""voice_ptt.py — 聊天窗口本地语音输入（按住/点按说话 + 实时声波 + SenseVoice 识别 + 语音打断）。

设计原则：
  - 采麦使用 sounddevice.InputStream（16kHz mono int16），独立后台线程，绝不阻塞 Qt 主线程。
  - 识别复用 petcore.voice.voice_input.LocalSpeechRecognizer（Silero VAD / SenseVoice int8）。
  - 按下开始录音时立即触发 pet._voice_coordinator.barge_in_voice() 实现说话即打断。
  - 单元测试可通过注入 stream_factory / recognizer_factory 在无麦克风环境下全链路验证。
"""
from __future__ import annotations

import logging
import math
import struct
import threading
import time

from PySide6.QtCore import QEvent, QObject, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSizePolicy, QWidget

from petcore.consts import log

SAMPLE_RATE = 16000
CHANNELS = 1
BLOCK_SAMPLES = 512
MIN_SPEECH_SEC = 0.25
MAX_RECORD_SEC = 30.0


def pcm16_rms_norm(pcm: bytes) -> float:
    """计算 s16le PCM 字节块的归一化音量电平（0.0 ~ 1.0）。"""
    n = len(pcm) // 2
    if n <= 0:
        return 0.0
    samples = struct.unpack("<%dh" % n, pcm[: n * 2])
    mean_sq = sum(s * s for s in samples) / n
    rms = math.sqrt(mean_sq)
    # 语音常见 RMS 在 300 ~ 6500，做对数感压缩让波形更灵敏
    return max(0.0, min(1.0, (rms / 4500.0) ** 0.65))


class VoicePttController(QObject):
    """本地麦克风采集 + SenseVoice 离线识别控制器（Qt 信号安全回主线程）。"""

    state_changed = Signal(str, str)   # (state: idle|recording|recognizing, hint)
    level_changed = Signal(float)      # 0.0 ~ 1.0 实时电平
    recognized = Signal(str)           # 识别出的文本
    error_occurred = Signal(str)       # 错误提示（不弹窗，走轻量提示）

    def __init__(self, parent=None, *, stream_factory=None, recognizer_factory=None,
                 barge_in_fn=None, max_sec: float = MAX_RECORD_SEC,
                 asr_backend_getter=None):
        super().__init__(parent)
        self._stream_factory = stream_factory
        self._recognizer_factory = recognizer_factory
        self._barge_in_fn = barge_in_fn
        self._max_sec = float(max_sec)
        self._asr_backend_getter = asr_backend_getter

        self._lock = threading.Lock()
        self._state = "idle"
        self._chunks: list[bytes] = []
        self._stream = None
        self._started_at = 0.0
        self._last_level_ts = 0.0
        self._recognizer = None
        self._recognizer_backend: str | None = None

    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    @property
    def is_recording(self) -> bool:
        return self.state == "recording"

    def elapsed_sec(self) -> float:
        with self._lock:
            if self._state != "recording" or self._started_at <= 0:
                return 0.0
            return max(0.0, time.monotonic() - self._started_at)

    def start(self) -> bool:
        """开始录音；若已在录音或识别中则忽略。"""
        with self._lock:
            if self._state != "idle":
                return False
            self._state = "recording"
            self._chunks = []
            self._started_at = time.monotonic()
            self._last_level_ts = 0.0

        # 开口即打断宠物当前播报
        if callable(self._barge_in_fn):
            try:
                self._barge_in_fn()
            except Exception as ex:
                log("[语音输入] 打断播报失败: %s" % ex, logging.DEBUG)

        try:
            stream = self._open_stream()
            with self._lock:
                self._stream = stream
        except Exception as ex:
            with self._lock:
                self._state = "idle"
                self._stream = None
            msg = "无法打开麦克风：%s" % ex
            log("[语音输入] %s" % msg, logging.WARNING)
            self.state_changed.emit("idle", "")
            self.error_occurred.emit(msg)
            return False

        self.state_changed.emit("recording", "正在聆听…")
        return True

    def stop(self, *, cancel: bool = False) -> bool:
        """停止录音；cancel=False 时在后台线程运行离线识别并发送文本。"""
        with self._lock:
            if self._state != "recording":
                return False
            stream = self._stream
            self._stream = None
            pcm = b"".join(self._chunks)
            self._chunks = []
            dur = max(0.0, time.monotonic() - self._started_at)
            self._state = "idle" if cancel else "recognizing"

        self._close_stream(stream)
        self.level_changed.emit(0.0)

        if cancel:
            self.state_changed.emit("idle", "")
            return True

        audio_sec = max(dur, len(pcm) / float(SAMPLE_RATE * 2))
        if not pcm or audio_sec < MIN_SPEECH_SEC:
            with self._lock:
                self._state = "idle"
            self.state_changed.emit("idle", "")
            self.error_occurred.emit("说话时间太短，请按住多说一句")
            return False

        self.state_changed.emit("recognizing", "识别中…")
        threading.Thread(
            target=self._recognize_worker, args=(pcm,), daemon=True,
        ).start()
        return True

    def toggle(self) -> bool:
        """轻点麦克风切换：空闲→开始录音，录音中→停止并发送。"""
        if self.is_recording:
            return self.stop(cancel=False)
        return self.start()

    def shutdown(self) -> None:
        """窗口关闭时释放麦克风流。"""
        with self._lock:
            stream = self._stream
            self._stream = None
            self._chunks = []
            self._state = "idle"
        self._close_stream(stream)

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
        auto_stop = False
        emit_lvl = None
        now = time.monotonic()
        with self._lock:
            if self._state != "recording":
                return
            self._chunks.append(pcm)
            if now - self._last_level_ts >= 0.06:
                self._last_level_ts = now
                emit_lvl = pcm16_rms_norm(pcm)
            if (now - self._started_at) >= self._max_sec:
                auto_stop = True

        if emit_lvl is not None:
            self.level_changed.emit(emit_lvl)
        if auto_stop:
            # 超时自动收尾，避免长录占内存
            threading.Thread(
                target=lambda: self.stop(cancel=False), daemon=True,
            ).start()

    def _resolve_asr_backend(self) -> str:
        if callable(self._asr_backend_getter):
            bk = str(self._asr_backend_getter() or "sensevoice").strip().lower()
            return bk if bk in ("sensevoice", "paraformer") else "sensevoice"
        from petcore.chat.voice_call_helpers import resolve_asr_backend
        return resolve_asr_backend(self.parent())

    def _get_recognizer(self):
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
                from petcore.voice.voice_input import LocalSpeechRecognizer, VoiceInputConfig
                self._recognizer = LocalSpeechRecognizer(VoiceInputConfig(asr_backend=bk))
            self._recognizer_backend = bk
        return self._recognizer

    def _recognize_worker(self, pcm: bytes) -> None:
        text = ""
        err = ""
        try:
            rec = self._get_recognizer()
            if hasattr(rec, "recognize_pcm16"):
                raw = rec.recognize_pcm16(pcm)
            else:
                raw = rec.recognize(pcm, sample_rate=SAMPLE_RATE)
            if isinstance(raw, dict):
                text = str(raw.get("text") or "").strip()
            else:
                # 兼容返回原始带 SenseVoice 标签字符串，做一次清洗
                from petcore.voice.voice_input_rules import parse_sensevoice_tags
                parsed = parse_sensevoice_tags(str(raw or ""))
                text = str(parsed.get("text") or "").strip()
        except Exception as ex:
            err = "本地语音识别失败：%s" % ex
            log("[语音输入] %s" % err, logging.WARNING)
        finally:
            with self._lock:
                self._state = "idle"

        self.state_changed.emit("idle", "")
        from petcore.voice.live_playback import has_spoken_content
        if err:
            self.error_occurred.emit(err)
        elif text and has_spoken_content(text):
            self.recognized.emit(text)
        else:
            self.error_occurred.emit("没听清刚才那句，请再说一次")


class _LiveWaveBars(QWidget):
    """12 根紧凑动态声波脉冲条。"""

    def __init__(self, parent=None, n_bars: int = 12):
        super().__init__(parent)
        self._bars = [0.15] * n_bars
        self.setFixedHeight(22)
        self.setMinimumWidth(84)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def push_level(self, lvl: float) -> None:
        v = max(0.12, min(1.0, float(lvl)))
        self._bars = self._bars[1:] + [v]
        self.update()

    def reset(self) -> None:
        self._bars = [0.15] * len(self._bars)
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
        p.setBrush(QColor("#e85d5d"))
        for i, v in enumerate(self._bars):
            bh = max(4.0, v * (h - 4.0))
            x = i * (bw + gap)
            y = (h - bh) / 2.0
            p.drawRoundedRect(QRectF(x, y, bw, bh), bw / 2.0, bw / 2.0)
        p.end()


class PttWaveBar(QWidget):
    """录音 / 识别态原位状态条（嵌入 InputCard 内替代输入框）。"""

    cancel_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("PttWaveBar")
        self.setFixedHeight(32)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 0, 4, 0)
        lay.setSpacing(8)

        self._dot = QLabel("●")
        self._dot.setObjectName("PttDot")
        lay.addWidget(self._dot, 0)

        self._wave = _LiveWaveBars(self)
        lay.addWidget(self._wave, 0)

        self._label = QLabel("00:00 · 说话中（点🎤发送 / Esc 取消）")
        self._label.setObjectName("PttHint")
        lay.addWidget(self._label, 1)

        self._cancel_btn = QPushButton("取消")
        self._cancel_btn.setObjectName("PttCancelBtn")
        self._cancel_btn.setFixedHeight(24)
        self._cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cancel_btn.clicked.connect(self.cancel_requested.emit)
        lay.addWidget(self._cancel_btn, 0)

        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._tick)
        self._sec_fn = None

    def bind_elapsed(self, sec_fn) -> None:
        self._sec_fn = sec_fn

    def set_level(self, lvl: float) -> None:
        self._wave.push_level(lvl)

    def set_mode(self, state: str, hint: str = "") -> None:
        if state == "recording":
            self._wave.setVisible(True)
            self._cancel_btn.setVisible(True)
            self._dot.setText("●")
            self._tick()
            self._timer.start()
        elif state == "recognizing":
            self._timer.stop()
            self._wave.reset()
            self._wave.setVisible(False)
            self._cancel_btn.setVisible(False)
            self._dot.setText("◌")
            self._label.setText(hint or "正在识别语音…")
        else:
            self._timer.stop()
            self._wave.reset()

    def _tick(self) -> None:
        sec = int(self._sec_fn()) if callable(self._sec_fn) else 0
        mm, ss = divmod(max(0, sec), 60)
        self._label.setText("%02d:%02d · 正在聆听（点🎤发送 / Esc 取消）" % (mm, ss))


def handle_chat_barge_in(win, fade_ms: float = 80.0) -> bool:
    """统一聊天打断处理：先读播放进度，再 80ms 淡出停播，并按已听比例截断最后一条回复历史。"""
    pet = getattr(win, "pet", None)
    vc = getattr(pet, "_voice_coordinator", None)
    p = getattr(pet, "_voice_player", None)
    live_playing = bool(vc is not None and callable(getattr(vc, "is_live_playing", None)) and vc.is_live_playing())
    qt_playing = bool(p is not None and callable(getattr(p, "is_playing", None)) and p.is_playing())
    was_playing = live_playing or qt_playing
    ratio = 0.0
    if was_playing:
        if vc is not None and callable(getattr(vc, "played_ratio", None)):
            try:
                ratio = float(vc.played_ratio())
            except Exception:
                ratio = 0.0
        if ratio <= 0.0 and p is not None and callable(getattr(p, "played_ratio", None)):
            try:
                ratio = float(p.played_ratio())
            except Exception:
                ratio = 0.0

    if vc is not None and hasattr(vc, "barge_in_voice"):
        try:
            vc.barge_in_voice(fade_ms=fade_ms)
        except Exception:
            pass
    if p is not None and hasattr(p, "stop"):
        try:
            p.stop(fade_ms=fade_ms)
        except TypeError:
            try:
                p.stop()
            except Exception:
                pass
        except Exception:
            pass

    if was_playing and 0.0 < ratio < 0.95:
        try:
            from petcore.voice.live_playback import truncate_last_assistant_message
            if truncate_last_assistant_message(getattr(win, "messages", None), ratio):
                if hasattr(win, "save_history"):
                    win.save_history()
                return True
        except Exception:
            pass
    return False


def attach_ptt_to_chat(win) -> VoicePttController:
    """将 PTT 控制器与动态声波条绑定到 ChatWindow 实例。"""
    ctrl = VoicePttController(win, barge_in_fn=lambda: handle_chat_barge_in(win))
    win.ptt_ctrl = ctrl
    if hasattr(win, "ptt_bar") and win.ptt_bar is not None:
        win.ptt_bar.bind_elapsed(ctrl.elapsed_sec)
        win.ptt_bar.cancel_requested.connect(lambda: ctrl.stop(cancel=True))
        ctrl.level_changed.connect(win.ptt_bar.set_level)

    def _on_state(state: str, hint: str):
        rec = state == "recording"
        active = state in ("recording", "recognizing")
        try:
            if hasattr(win, "input"):
                win.input.setVisible(not active)
            if hasattr(win, "ptt_bar"):
                win.ptt_bar.set_mode(state, hint)
                win.ptt_bar.setVisible(active)
            if hasattr(win, "mic_btn"):
                from PySide6.QtCore import QSize as _QSize
                from petcore.chat.svg_icons import render_svg_icon
                from petcore.chat.ui_tokens import (
                    ICON_DEFAULT, ICON_STOP, ICON_TOOL, RECORDING_ICON,
                )
                win.mic_btn.setProperty("recording", "true" if rec else "false")
                win.mic_btn.setText("")
                if rec:
                    win.mic_btn.setIcon(
                        render_svg_icon("square", color=RECORDING_ICON, size=ICON_STOP)
                    )
                    win.mic_btn.setIconSize(_QSize(ICON_STOP, ICON_STOP))
                else:
                    win.mic_btn.setIcon(
                        render_svg_icon("mic", color=ICON_DEFAULT, size=ICON_TOOL)
                    )
                    win.mic_btn.setIconSize(_QSize(ICON_TOOL, ICON_TOOL))
                win.mic_btn.setToolTip(
                    "点击结束并发送（Esc 取消）" if rec
                    else "语音输入（点击开关，或按 Alt+Space 说话）")
                win.mic_btn.style().unpolish(win.mic_btn)
                win.mic_btn.style().polish(win.mic_btn)
            if hasattr(win, "input_card"):
                win.input_card.setProperty("recording", "true" if rec else "false")
                win.input_card.style().unpolish(win.input_card)
                win.input_card.style().polish(win.input_card)
        except Exception as ex:
            log("[语音输入] 更新录音态 UI 失败: %s" % ex, logging.DEBUG)

    def _on_recognized(text: str):
        t = (text or "").strip()
        if not t:
            return
        try:
            if hasattr(win, "input"):
                prev = win.input.toPlainText().strip()
                win.input.setPlainText((prev + " " + t).strip() if prev else t)
            if not getattr(win, "busy", False) and hasattr(win, "send_message"):
                win.send_message()
        except Exception as ex:
            log("[语音输入] 自动发送识别文本失败: %s" % ex, logging.WARNING)

    def _on_error(msg: str):
        try:
            if hasattr(win, "_add_notice"):
                win._add_notice("🎤 " + str(msg))
        except Exception:
            pass

    ctrl.state_changed.connect(_on_state)
    ctrl.recognized.connect(_on_recognized)
    ctrl.error_occurred.connect(_on_error)
    if getattr(win, "mic_btn", None) is not None:
        win.mic_btn.clicked.connect(ctrl.toggle)

    class _PttKeyFilter(QObject):
        def eventFilter(self, obj, event):
            if event.type() == QEvent.Type.KeyPress:
                k, m = event.key(), event.modifiers()
                if k == Qt.Key.Key_Space and (m & Qt.KeyboardModifier.AltModifier):
                    ctrl.toggle()
                    return True
                if k == Qt.Key.Key_Escape and ctrl.is_recording:
                    ctrl.stop(cancel=True)
                    return True
            return False

    kf = _PttKeyFilter(win)
    win._ptt_key_filter = kf
    win.installEventFilter(kf)
    if getattr(win, "input", None) is not None:
        win.input.installEventFilter(kf)
    return ctrl
