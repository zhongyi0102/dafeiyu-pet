# -*- coding: utf-8 -*-
"""tts_player.py — VoicePlayer 统一内存播放控制封装（纯 Python，零 Qt）。"""
from __future__ import annotations

import logging
import os
import threading
import time

from petcore.voice import tts_engines as _engines

_logger = logging.getLogger("dafeiyu")


def _log(msg: str, level: int = logging.INFO) -> None:
    try:
        _logger.log(level, msg)
    except Exception:
        pass


def _stream_and_play(player_obj, cfg, text: str, emotion: str = "", start_feeder_fn=None) -> None:
    """真流式合成 + 无间隙播放；无 Qt 音频后端时自动回退内存总线整句播放。"""
    import sys
    facade = sys.modules.get("petcore.voice.tts")
    stream_fn = getattr(facade, "gptsovits_tts_stream", None) or _engines.gptsovits_tts_stream
    pcm2wav = getattr(facade, "pcm_to_wav", None) or _engines.pcm_to_wav
    feeder_starter = start_feeder_fn or getattr(facade, "_start_feeder_on_gui", None)

    sr_ref = [32000]
    feeder_box = [None]
    tried_sink = [False]
    total_bytes = [0]
    eff_fn = getattr(player_obj, "_effective_volume", None)
    volume = eff_fn(cfg.get("volume", 80), cfg=cfg) if callable(eff_fn) else cfg.get("volume", 80)

    def on_chunk(chunk, sr):
        sr_ref[0] = sr
        total_bytes[0] += len(chunk)
        if not tried_sink[0]:
            tried_sink[0] = True
            if callable(feeder_starter):
                feeder_box[0] = feeder_starter(player_obj, sr, volume)
        if feeder_box[0] is not None:
            feeder_box[0].push(chunk)

    pcm, sr, err = stream_fn(
        cfg.get("gpt_url"),
        text,
        timeout=max(180, int(cfg.get("timeout", 120) or 120) * 4),
        on_chunk=on_chunk,
        emotion=emotion,
    )

    if feeder_box[0] is not None:
        feeder_box[0].finish()
        if total_bytes[0] > 0:
            player_obj._last_ok_ts = time.time()
            _log("[语音] 真流式完成 %d 字节 / %d Hz" % (total_bytes[0], sr_ref[0]))
        return

    if err or not pcm:
        _log("[语音] 流式生成失败（静默）：%s" % (err or "空音频"))
        return

    player_obj._last_ok_ts = time.time()
    wav_data = pcm2wav(pcm, sr)
    try:
        player_obj._play_bytes(wav_data, volume, cfg=cfg)
    except TypeError:
        player_obj._play_bytes(wav_data, volume)


class VoicePlayer:
    """统一语音播放器：经 UnifiedAudioBus / LiveAudioPlayer 内存直出，零临时文件、零后台 Qt 操作。"""

    def __init__(self, cfg_getter) -> None:
        self._cfg_getter = cfg_getter
        self._player = None
        self._stream_feeder = None
        self._live_player = None
        self._audio_bus = None
        self._last_ok_ts = 0.0
        self._cooldown = 3.0
        self._rate = 1.0
        self.last_fallback_engine = ""
        self.last_fallback_ts = 0.0

    def _effective_volume(self, volume=None, cfg=None) -> int:
        from petcore.voice.night_mode import effective_voice_volume
        c = self._cfg_getter() if cfg is None else cfg
        raw = c.get("volume", 80) if volume is None else volume
        return effective_voice_volume(raw, c)

    def _get_live_player(self):
        if self._live_player is None:
            try:
                from petcore.voice.live_playback import LiveAudioPlayer
                self._live_player = LiveAudioPlayer(volume_getter=lambda: self._effective_volume())
            except Exception:
                self._live_player = False
        return self._live_player or None

    def _get_audio_bus(self):
        if self._audio_bus is None:
            try:
                from petcore.voice.audio_bus import get_audio_bus
                self._audio_bus = get_audio_bus()
            except Exception:
                self._audio_bus = False
        return self._audio_bus or None

    def _maybe_polish_wav(self, wav_bytes: bytes, cfg=None) -> bytes:
        if not wav_bytes or str(os.environ.get("DFY_VOICE_POLISH", "1")).strip() == "0":
            return wav_bytes
        try:
            from petcore.voice.night_mode import select_polish_preset
            from petcore.voice.voice_polish import (
                DAY_PRESET,
                NIGHT_WHISPER_PRESET,
                polish_dialogue_wav_bytes,
            )
            c = self._cfg_getter() if cfg is None else cfg
            preset = NIGHT_WHISPER_PRESET if select_polish_preset(c) == "night_whisper" else DAY_PRESET
            return polish_dialogue_wav_bytes(wav_bytes, preset=preset)
        except Exception:
            return wav_bytes

    def play_file(self, path: str, volume: int = 80) -> bool:
        lp = self._get_live_player()
        return bool(lp.play_file_async(path, volume=volume)) if lp else False

    def _stop_stream_feeder(self) -> None:
        f = getattr(self, "_stream_feeder", None)
        self._stream_feeder = None
        if f is not None:
            try:
                f.stop()
            except Exception:
                pass

    @staticmethod
    def backend_info() -> tuple[bool, str]:
        """自检内存音频总线（sounddevice + UnifiedAudioBus）可用性。"""
        try:
            import sounddevice as sd
            dev = sd.query_devices(kind="output")
            name = dev.get("name", "默认设备") if isinstance(dev, dict) else str(dev)
            return True, "UnifiedAudioBus=可用; 输出设备=%s" % name
        except Exception as ex:
            return False, "UnifiedAudioBus 不可用: %s: %s" % (type(ex).__name__, ex)

    def _ensure_player(self):
        return self._get_audio_bus() or False

    def speak(self, text: str, emotion: str = "") -> bool:
        """把一句话变成语音播放（后台线程合成 + 内存音频总线播放，绝不卡 UI）。"""
        from petcore.voice.tts import _start_feeder_on_gui, strip_actions

        cfg = self._cfg_getter()
        if not cfg.get("enabled"):
            return False
        text = strip_actions(text)
        if not text:
            _log("[语音] 跳过：剥掉括号动作后没有可念的内容")
            return False
        if len(text) > 2000:
            _log("[语音] 文本过长 %d 字，按 2000 字截断" % len(text))
            text = text[:2000]
        now = time.time()
        if now - self._last_ok_ts < self._cooldown:
            _log("[语音] 跳过：冷却中（%.1f 秒）" % (self._cooldown - (now - self._last_ok_ts)))
            return False

        use_stream = bool(cfg.get("stream")) and cfg.get("engine") == "yin1"

        def work():
            if use_stream:
                _stream_and_play(self, cfg, text, emotion=emotion, start_feeder_fn=_start_feeder_on_gui)
                return
            wav, err = _engines.synthesize(cfg, text, emotion=emotion)
            self.last_fallback_engine = _engines.last_fallback_engine
            self.last_fallback_ts = _engines.last_fallback_ts
            if err or not wav:
                _log("[语音] 生成失败（静默）：%s" % err)
                return
            self._last_ok_ts = time.time()
            self._play_bytes(wav, cfg.get("volume", 80), cfg=cfg)

        threading.Thread(target=work, daemon=True).start()
        return True

    def _play_bytes(self, wav_bytes: bytes, volume: int, cfg=None) -> None:
        """通过内存统一音频总线播放（零临时文件、补齐 voice_polish 与深夜音量柔化）。"""
        try:
            c = self._cfg_getter() if cfg is None else cfg
            polished = self._maybe_polish_wav(wav_bytes, cfg=c)
            eff_vol = self._effective_volume(volume, cfg=c)
            bus = self._get_audio_bus()
            if bus is not None:
                bus.play_wav_bytes(polished, volume=eff_vol, cfg={"night_whisper_auto": False})
                return
            lp = self._get_live_player()
            if lp is not None:
                lp.play({"wav_bytes": polished, "volume": eff_vol})
        except Exception as ex:
            _log("[语音] 播放失败: %s: %s" % (type(ex).__name__, ex), logging.WARNING)

    def state(self) -> str:
        bus = self._audio_bus or None
        if bus is not None:
            st = bus.state()
            if st in ("playing", "paused"):
                return st
        lp = self._live_player or None
        if lp is not None and lp.is_playing():
            return "playing"
        return "stopped"

    def is_playing(self) -> bool:
        bus = self._audio_bus or None
        if bus is not None and bus.is_playing():
            return True
        lp = self._live_player or None
        return True if (lp and lp.is_playing()) else (self.state() == "playing")

    def played_ratio(self) -> float:
        bus = self._audio_bus or None
        if bus is not None and (bus.is_playing() or bus.played_ratio() > 0.0):
            return float(bus.played_ratio())
        lp = self._live_player or None
        if lp and (lp.is_playing() or lp.played_ratio() > 0.0):
            return float(lp.played_ratio())
        return 0.0

    def is_paused(self) -> bool:
        return self.state() == "paused"

    def pause(self) -> bool:
        bus = self._audio_bus or None
        if bus is not None and bus.pause():
            _log("[语音] 已暂停")
            return True
        return False

    def resume(self) -> bool:
        bus = self._audio_bus or None
        if bus is not None and bus.resume():
            _log("[语音] 继续播放")
            return True
        return False

    def stop(self, fade_ms: float = 80.0) -> bool:
        self._stop_stream_feeder()
        ok = False
        bus = self._audio_bus or None
        if bus is not None:
            try:
                ok = bool(bus.stop(fade_ms=fade_ms)) or ok
            except Exception:
                pass
        lp = self._live_player or None
        if lp:
            try:
                ok = bool(lp.stop(fade_ms=fade_ms)) or ok
            except Exception:
                pass
        return ok

    def position_ms(self) -> int:
        return -1

    def set_rate(self, rate: float) -> bool:
        try:
            self._rate = max(0.5, min(3.0, float(rate or 1.0)))
            return True
        except Exception:
            return False

    def rate(self) -> float:
        return float(self._rate)

    def seek_ms(self, ms: int) -> bool:
        del ms
        return False


__all__ = ["VoicePlayer", "_stream_and_play"]
