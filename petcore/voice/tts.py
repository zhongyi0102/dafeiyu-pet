# -*- coding: utf-8 -*-
"""tts.py — 桌宠语音对外兼容门面与常用配置/意图工具（≤15KB，完整重导出历史公开符号）。"""
from __future__ import annotations

import logging
import threading

from petcore.timeouts import PROC_SHORT
from petcore.voice.tts_engines import (
    _detect_proxy,
    edge_tts_wav,
    gptsovits_tts,
    gptsovits_tts_stream,
    last_fallback_engine,
    last_fallback_ts,
    pcm_to_wav,
    rvc_convert,
    synthesize,
    tts_rvc,
    voxcpm_tts,
)
from petcore.voice.tts_player import VoicePlayer, _stream_and_play
from petcore.voice.tts_proc import (
    GPT_PORT_DEFAULT,
    GPT_PY,
    SERVER_PORT_DEFAULT,
    SERVER_PY,
    VOX_PORT_DEFAULT,
    VOX_PY,
    _gpt_script,
    _pid_is_voice_server,
    _port_busy,
    _server_script,
    _voice_env_python,
    _vox_script,
    is_remote,
    is_server_running,
    start_gpt_server,
    start_server,
    start_vox_server,
    stop_server,
)

_logger = logging.getLogger("dafeiyu")


def log(msg, level=logging.INFO):
    """与主程序 桌宠.py 的 log() 签名保持一致：log(text, level)。"""
    try:
        _logger.log(level, msg)
    except Exception:
        pass


DEFAULT_VOICE_CFG = {
    "enabled": False,
    "engine": "edge",
    "asr_backend": "sensevoice",
    "url": "http://127.0.0.1:9880",
    "vox_url": "http://127.0.0.1:9881",
    "gpt_url": "http://127.0.0.1:9882",
    "vox_steps": 24,
    "vox_control": "",
    "sovits_path": "",
    "gpt_path": "",
    "emotion_dir": "",
    "ref_text": "",
    "stream": True,
    "chat_voice_reply": False,
    "chat_voice_autoplay": True,
    "remind_voice": True,
    "wake_word_enabled": False,
    "speaker_lock_enabled": False,
    "tts_mastering": True,
    "speed": 0.96,
    "timeout": 20,
    "volume": 80,
}


def normalize_voice_cfg(raw):
    d = dict(DEFAULT_VOICE_CFG)
    if not isinstance(raw, dict):
        return d
    for k in ("enabled", "stream", "chat_voice_reply", "chat_voice_autoplay",
              "remind_voice", "wake_word_enabled", "speaker_lock_enabled",
              "tts_mastering"):
        if isinstance(raw.get(k), bool):
            d[k] = raw[k]
    for k in ("url", "vox_url", "gpt_url"):
        if isinstance(raw.get(k), str) and raw[k].strip():
            d[k] = raw[k].strip().rstrip("/")
    if raw.get("engine") in ("edge", "voxcpm", "yin1", "cosyvoice", "indextts", "minimax", "fish"):
        d["engine"] = raw["engine"]
    if raw.get("asr_backend") in ("sensevoice", "paraformer"):
        d["asr_backend"] = raw["asr_backend"]
    if isinstance(raw.get("vox_control"), str):
        d["vox_control"] = raw["vox_control"]
    for k in ("sovits_path", "gpt_path", "emotion_dir", "ref_text"):
        if isinstance(raw.get(k), str):
            d[k] = raw[k].strip()
    try:
        if raw.get("speed") is not None:
            d["speed"] = round(max(0.85, min(1.10, float(raw["speed"]))), 2)
    except Exception:
        pass
    for k in ("timeout", "volume", "vox_steps"):
        try:
            d[k] = int(raw.get(k, d[k]))
        except Exception:
            pass
    d["timeout"] = max(5, min(120, d["timeout"]))
    d["volume"] = max(0, min(100, d["volume"]))
    d["vox_steps"] = max(4, min(60, d["vox_steps"]))
    from petcore.voice.expressive import normalize_expressive_cfg
    from petcore.voice.fish_tts import normalize_fish_cfg
    return normalize_fish_cfg(raw, normalize_expressive_cfg(raw, d))


_SING_WORDS = (
    "唱", "唱歌", "唱首", "唱一句", "来一首", "来首", "哼一首", "哼首",
    "哼个", "哼一段", "唱一段", "唱个", "唱歌给我听", "翻唱",
)
_SPEAK_WORDS = (
    "语音", "语言", "读出来", "念念", "念一下", "念一段", "念给我听",
    "说给我听", "说句话", "说一句", "说话", "开口",
)
_VOICE_WORDS = _SING_WORDS + _SPEAK_WORDS
_SING_QUESTION_WORDS = (
    "语音呢", "语音在哪", "语音在那里", "语音在哪儿", "语音怎么",
    "语音没了", "语音不见了", "语音去哪", "语音是什么", "语音怎么用",
    "怎么没声音", "没声音", "声音呢", "声音在哪", "怎么不开",
    "怎么打开", "怎么关闭", "怎么设置", "在哪里设置", "怎么弄",
    "为什么没有", "怎么不唱", "怎么不说话", "怎么说",
    "语音条", "语音功能", "语音包",
    "语言是什么", "语言怎么", "语言是啥", "什么语言", "哪些语言",
    "编程语言", "自然语言", "语言模型", "换个语言", "支持什么语言",
    "支持的语言", "语言设置", "说话是什么", "说话方式",
    "你会唱", "会唱歌", "你能唱", "能不能唱", "会不会唱",
    "爱唱歌", "喜欢唱歌", "唱歌好听", "唱得好听", "会唱什么",
    "能唱什么", "会唱哪", "怎么唱歌", "擅长唱", "唱过什么",
    "别唱", "不要唱", "不用唱", "不唱了", "停止翻唱", "取消翻唱",
)
_EXPLICIT_SING_Q = ("唱一首", "唱首", "来一首", "来首", "哼一首", "哼个", "唱个", "唱一段")
_ACTION_RE = None
_HUD_STRIP_RE = None


def strip_actions(text):
    """剥掉括号舞台动作与 [HUD:...] 屏幕高亮坐标标记。"""
    global _ACTION_RE, _HUD_STRIP_RE
    if _ACTION_RE is None:
        import re
        _ACTION_RE = re.compile(r"[（(【\[][^（）()【\]】]{0,40}[）)】\]]")
        _HUD_STRIP_RE = re.compile(r"\[\s*HUD\s*[:：][^\]]*\]", re.IGNORECASE)
    t = _HUD_STRIP_RE.sub("", text or "")
    t = _ACTION_RE.sub("", t)
    if not t:
        return ""
    lines = [" ".join(ln.split()) for ln in t.splitlines()]
    return "\n".join(ln for ln in lines if ln).strip()


def _pass_question_filter(blob):
    if not any(w in blob for w in _SING_QUESTION_WORDS):
        return True
    return any(w in blob for w in _EXPLICIT_SING_Q)


def is_sing_request(*texts):
    blob = " ".join(str(t or "") for t in texts).strip()
    if not blob or not _pass_question_filter(blob):
        return False
    return any(w in blob for w in _VOICE_WORDS)


def is_cover_request(*texts):
    blob = " ".join(str(t or "") for t in texts).strip()
    if not blob:
        return False
    if not _pass_question_filter(blob) and not any(w in blob for w in _EXPLICIT_SING_Q):
        return False
    return any(w in blob for w in _SING_WORDS)


class _PcmStreamFeeder:
    """基于 Qt6 QAudioSink 的无间隙流式 PCM 播放器（兼容 GPT-SoVITS 流式回调）。"""

    def __init__(self, sample_rate=32000, volume=80):
        self._sr = int(sample_rate or 32000)
        self._volume = max(0, min(100, int(volume))) / 100.0
        self._lock = threading.Lock()
        self._buf = bytearray()
        self._eof = False
        self._stopped = False
        self._sink = None
        self._io = None
        self._timer = None

    def start_on_main(self):
        try:
            from PySide6.QtCore import QTimer
            from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices
            fmt = QAudioFormat()
            fmt.setSampleRate(self._sr)
            fmt.setChannelCount(1)
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
            dev = QMediaDevices.defaultAudioOutput()
            if dev is None or dev.isNull():
                return False
            self._sink = QAudioSink(dev, fmt)
            self._sink.setVolume(self._volume)
            self._sink.setBufferSize(self._sr)
            self._io = self._sink.start()
            if self._io is None:
                self.stop()
                return False
            self._timer = QTimer()
            self._timer.timeout.connect(self._pump)
            self._timer.start(20)
            return True
        except Exception as ex:
            log("[语音] QAudioSink 初始化失败，回退整句播放: %s" % ex, logging.WARNING)
            self.stop()
            return False

    def push(self, pcm_bytes):
        if not pcm_bytes or self._stopped:
            return
        with self._lock:
            self._buf.extend(pcm_bytes)

    def finish(self):
        with self._lock:
            self._eof = True

    def _pump(self):
        if self._stopped or self._sink is None or self._io is None:
            return
        try:
            free = int(self._sink.bytesFree() or 0)
            chunk = b""
            with self._lock:
                if free > 0 and self._buf:
                    n = min(free, len(self._buf))
                    n -= n % 2
                    if n > 0:
                        chunk = bytes(self._buf[:n])
                        del self._buf[:n]
                done = self._eof and not self._buf
            if chunk:
                self._io.write(chunk)
            if done and self._sink.state().name in ("IdleState", "StoppedState"):
                self.stop()
        except Exception as ex:
            log("[语音] 流式泵送异常: %s" % ex, logging.WARNING)
            self.stop()

    def stop(self):
        self._stopped = True
        with self._lock:
            self._buf.clear()
        for attr in ("_timer", "_sink"):
            obj = getattr(self, attr, None)
            if obj is not None:
                try:
                    obj.stop()
                    obj.deleteLater()
                except Exception:
                    pass
            setattr(self, attr, None)
        self._io = None


def _start_feeder_on_gui(player_obj, sample_rate, volume):
    """把 _PcmStreamFeeder 切到 Qt 主线程启动。不可用时返回 None。"""
    try:
        from PySide6.QtCore import QCoreApplication, QTimer
        app = QCoreApplication.instance()
        if app is None:
            return None
        feeder = _PcmStreamFeeder(sample_rate=sample_rate, volume=volume)
        ready = threading.Event()
        ok_box = [False]

        def _init():
            player_obj._stop_stream_feeder()
            ok = feeder.start_on_main()
            if ok:
                player_obj._stream_feeder = feeder
            ok_box[0] = ok
            ready.set()

        QTimer.singleShot(0, app, _init)
        ready.wait(timeout=PROC_SHORT)
        return feeder if ok_box[0] else None
    except Exception:
        return None


__all__ = [
    "DEFAULT_VOICE_CFG", "GPT_PORT_DEFAULT", "GPT_PY", "SERVER_PORT_DEFAULT",
    "SERVER_PY", "VOX_PORT_DEFAULT", "VOX_PY", "VoicePlayer", "_PcmStreamFeeder",
    "_detect_proxy", "_gpt_script", "_pass_question_filter", "_pid_is_voice_server",
    "_port_busy", "_server_script", "_start_feeder_on_gui", "_stream_and_play",
    "_voice_env_python", "_vox_script", "edge_tts_wav", "gptsovits_tts",
    "gptsovits_tts_stream", "is_cover_request", "is_remote", "is_server_running",
    "is_sing_request", "last_fallback_engine", "last_fallback_ts", "log",
    "normalize_voice_cfg", "pcm_to_wav", "rvc_convert", "start_gpt_server",
    "start_server", "start_vox_server", "stop_server", "strip_actions",
    "synthesize", "tts_rvc", "voxcpm_tts",
]
