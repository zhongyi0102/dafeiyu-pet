# -*- coding: utf-8 -*-
"""语音配置、聊天音频文件与播放转交（不实现合成算法或界面）。"""
import logging
import time

from petcore.consts import log
from petcore.timeouts import PROBE_TCP
from petcore.voice.night_mode import effective_voice_volume, select_polish_preset
from petcore.voice.voice_profile import SpeechEnvelopeTracker, build_fallback_notice, resolve_voice_profile


def _wav_duration_sec(wav_bytes):
    """从 WAV 头读取真实时长（秒），兼容 32kHz/40kHz/48kHz 单声道与立体声。"""
    if not wav_bytes:
        return 1.0
    try:
        import io as _io
        import wave as _wave
        with _wave.open(_io.BytesIO(wav_bytes), "rb") as w:
            sr = int(w.getframerate() or 0)
            nf = int(w.getnframes() or 0)
            if sr > 0 and nf > 0:
                return max(0.5, nf / float(sr))
    except Exception:
        pass
    # 兜底按 32kHz 16bit 单声道估算（GPT-SoVITS 默认采样率）
    return max(1.0, (len(wav_bytes) - 44) / 64000.0)


def _unique_voice_path(cache_dir):
    """生成不碰撞的语音缓存文件名（毫秒精度 + 冲突递增后缀）。"""
    import os as _os
    now = time.time()
    ms = int(now * 1000) % 1000
    stem = time.strftime("%Y%m%d_%H%M%S", time.localtime(now)) + ("_%03d" % ms)
    path = _os.path.join(cache_dir, stem + ".wav")
    idx = 1
    while _os.path.exists(path):
        path = _os.path.join(cache_dir, "%s_%d.wav" % (stem, idx))
        idx += 1
    return path


class VoiceCoordinator:
    def __init__(self, app, voice_factory, app_dir):
        self.app = app
        self.voice_factory = voice_factory
        self.app_dir = app_dir
        self._live_bridge = None
        self._live_bridge_failed = False
        self._live_player = None
        self._touch_reactions = None
        self.last_fallback_engine = ""
        self.last_fallback_ts = 0.0
        self._speech_envelope = SpeechEnvelopeTracker()

    def push_speech_level(self, level: float) -> float:
        return self._speech_envelope.set_level(level)

    def speech_level(self) -> float:
        return self._speech_envelope.current_level()

    def voice_profile(self) -> dict:
        return resolve_voice_profile(self.voice_cfg(), fallback_engine=self.last_fallback_engine, fallback_ts=self.last_fallback_ts).to_dict()

    def fallback_notice(self, err: str = "") -> str:
        return build_fallback_notice(self.voice_cfg().get("engine") or "", self.last_fallback_engine, err)

    def _effective_volume(self, cfg=None) -> int:
        c = self.voice_cfg() if cfg is None else cfg
        return effective_voice_volume(c.get("volume", 80), c)

    def _get_live_player(self):
        vp = getattr(self.app, "_voice_player", None)
        getter = getattr(vp, "_get_live_player", None)
        if callable(getter):
            try:
                shared = getter()
                if shared is not None:
                    self._live_player = shared
            except Exception:
                pass
        if self._live_player is None:
            try:
                from petcore.voice.live_playback import LiveAudioPlayer
                self._live_player = LiveAudioPlayer(
                    volume_getter=self._effective_volume)
            except Exception:
                self._live_player = False
        lp = self._live_player or None
        if lp is not None:
            try:
                lp.set_level_observer(self.push_speech_level)
            except Exception:
                pass
        return lp

    def is_live_playing(self) -> bool:
        lp = self._live_player if self._live_player else None
        if lp is not None and lp.is_playing():
            return True
        lb = self._live_bridge
        if lb is not None and hasattr(lb, "is_playing"):
            try:
                return bool(lb.is_playing())
            except Exception:
                return False
        return False

    def played_ratio(self) -> float:
        """读取当前播放进度比例（优先 live_player，次选 _voice_player）。"""
        lp = self._live_player if self._live_player else None
        if lp is not None and (lp.is_playing() or lp.played_ratio() > 0.0):
            return float(lp.played_ratio())
        p = getattr(self.app, "_voice_player", None)
        if p is not None and callable(getattr(p, "played_ratio", None)):
            try:
                return float(p.played_ratio())
            except Exception:
                pass
        return 0.0

    def play_touch_reaction(self, kind: str = "click") -> str:
        """桌宠触摸互动瞬响微反应。"""
        try:
            if self._touch_reactions is None:
                from petcore.voice.touch_reactions import TouchReactionPlayer
                self._touch_reactions = TouchReactionPlayer()
            return self._touch_reactions.trigger(self.app, kind)
        except Exception:
            return ""

    @property
    def live_bridge(self):
        """懒加载 live 语音桥接（纯逻辑无 Qt；失败永久降级为 None）。"""
        if self._live_bridge is not None:
            return self._live_bridge
        if self._live_bridge_failed:
            return None
        try:
            from petcore.voice.live_voice_bridge import LiveVoiceSession
            from petcore.voice.micro_reactions import MicroReactionPool
            try:
                pool = MicroReactionPool()
            except Exception:
                pool = None
            self._live_bridge = LiveVoiceSession(
                pool=pool, play_fn=self._live_play, stop_fn=self._live_stop)
        except Exception:
            self._live_bridge_failed = True
            self._live_bridge = None
        return self._live_bridge

    def _live_play(self, item):
        """live 桥接播放落点：优先自定义 play_fn，否则 sounddevice 真实播放。"""
        try:
            p = getattr(self.app, "_voice_player", None)
            fn = getattr(p, "play_fn", None)
            if callable(fn):
                fn(item)
                return
            lp = self._get_live_player()
            if lp is not None:
                lp.play(item)
        except Exception:
            pass

    def _live_stop(self, fade_ms=80.0):
        """live 桥接打断落点：按 fade_ms 余弦淡出停播。"""
        self._speech_envelope.reset()
        try:
            lp = self._live_player if self._live_player else None
            if lp is not None:
                lp.stop(fade_ms=fade_ms)
        except Exception:
            pass
        try:
            p = getattr(self.app, "_voice_player", None)
            fn = getattr(p, "stop", None)
            if callable(fn):
                try:
                    fn(fade_ms=fade_ms)
                except TypeError:
                    fn()
        except Exception:
            pass

    def barge_in_voice(self, fade_ms=80.0):
        """打断当前语音播放（80ms 淡出清队列）。返回 True 表示已通知打断。

        测试模式（DFY_TEST_MODE=1）下不触达声卡，安静返回 False。
        """
        try:
            import os as _os
            if _os.environ.get("DFY_TEST_MODE") == "1":
                return False
            lb = self.live_bridge
            if lb is None:
                return False
            lb.barge_in(fade_ms=fade_ms)
            return True
        except Exception:
            return False

    @property
    def voice(self):
        return self.voice_factory()

    def voice_cfg(self):
        """读语音配置（补齐/夹紧）。"""
        try:
            return self.voice.normalize_voice_cfg(self.app.cfg.get("voice"))
        except Exception:
            return dict(self.voice.DEFAULT_VOICE_CFG)

    def save_voice_cfg(self, patch=None):
        """写语音配置。"""
        cur = self.app.voice_cfg()
        if isinstance(patch, dict):
            cur.update(patch)
        if not self.app.save_settings_changes({"voice": self.voice.normalize_voice_cfg(cur)}):
            return False
        return self.app.cfg["voice"]

    def _try_stream_fish_to_wav(self, cfg, text, emotion="", instruct="", speed=None):
        """Fish Audio 流式边收边播，返回完整 WAV。"""
        from petcore.voice import tts_engines
        if tts_engines.fish_circuit_open():
            log("[语音] Fish 熔断冷却中，跳过流式直走兜底", logging.WARNING)
            return None, ""
        try:
            from petcore.voice.fish_tts import DEFAULT_FISH_SAMPLE_RATE, fish_tts_stream
            from petcore.voice.live_playback import stream_fish_to_player
        except Exception:
            return None, ""
        lp = self._get_live_player()
        volume = self._effective_volume(cfg)
        eff_sp = speed if (speed is not None and float(speed or 0) > 0) else cfg.get("speed")
        t0 = time.monotonic()
        if lp is not None:
            wav, err, _played = stream_fish_to_player(
                cfg, text, lp,
                emotion=emotion, instruct=instruct, speed=eff_sp,
                volume=volume, sample_rate=DEFAULT_FISH_SAMPLE_RATE,
                fish_stream_fn=fish_tts_stream,
            )
            if wav and not err:
                tts_engines.record_fish_success()
                return wav, ""
        wav, err = fish_tts_stream(
            cfg, text, emotion=emotion, instruct=instruct, speed=eff_sp,
            sample_rate=DEFAULT_FISH_SAMPLE_RATE,
        )
        if wav and not err:
            tts_engines.record_fish_success()
            return wav, ""
        tts_engines.record_fish_failure()
        log("[语音] Fish 流式失败(%.2fs)，回退合成链路" % (time.monotonic() - t0), logging.WARNING)
        return None, err

    def _try_stream_to_wav(self, cfg, text, emotion="", speed=None, segments=None, instruct=""):
        """流式边合成边播放，返回完整 WAV。"""
        eng = cfg.get("engine")
        if not cfg.get("stream", True):
            return None, ""
        if eng == "fish":
            return self._try_stream_fish_to_wav(
                cfg, text, emotion=emotion, instruct=instruct, speed=speed,
            )
        if eng != "yin1":
            return None, ""
        stream_fn = getattr(self.voice, "gptsovits_tts_stream", None)
        if not callable(stream_fn):
            return None, ""
        player = getattr(self.app, "_voice_player", None)
        start_feeder = getattr(self.voice, "_start_feeder_on_gui", None)
        volume = self._effective_volume(cfg)
        feeder_box = [None]
        tried_sink = [False]

        def on_chunk(chunk, sr):
            if player is None or not callable(start_feeder):
                return
            if not tried_sink[0]:
                tried_sink[0] = True
                feeder_box[0] = start_feeder(player, sr, volume)
            if feeder_box[0] is not None:
                feeder_box[0].push(chunk)

        eff_sp = speed if (speed is not None and float(speed or 0) > 0) else cfg.get("speed")
        try:
            pcm, sr, err = stream_fn(
                cfg.get("gpt_url"), text,
                timeout=max(120, int(cfg.get("timeout", 25) or 25) * 4),
                on_chunk=on_chunk, emotion=emotion, speed=eff_sp, segments=segments)
        except TypeError:
            pcm, sr, err = stream_fn(
                cfg.get("gpt_url"), text,
                timeout=max(120, int(cfg.get("timeout", 25) or 25) * 4),
                on_chunk=on_chunk, emotion=emotion)
        if feeder_box[0] is not None:
            feeder_box[0].finish()
        if err or not pcm:
            return None, err or "空音频"
        return self.voice.pcm_to_wav(pcm, sr), ""

    def _plan_voice_segments(self, cfg, text, emotion, instruct, speed, segments):
        if (cfg.get("engine") or "edge") != "yin1":
            return None
        try:
            from petcore.voice.expressive import plan_prosody_segments
            return plan_prosody_segments(
                text, emotion=emotion, instruct=instruct,
                speed=speed, segments=segments) or None
        except Exception:
            return segments or None

    def _synthesize_with_fallback(self, cfg, text, emotion, instruct, speed, segments):
        try:
            res = self.voice.synthesize(
                cfg, text, emotion=emotion, instruct=instruct,
                speed=speed, segments=segments)
        except TypeError:
            try:
                res = self.voice.synthesize(
                    cfg, text, emotion=emotion, instruct=instruct, speed=speed)
            except TypeError:
                res = self.voice.synthesize(cfg, text, emotion=emotion)
        self.last_fallback_engine = str(getattr(self.voice, "last_fallback_engine", "") or "")
        self.last_fallback_ts = float(getattr(self.voice, "last_fallback_ts", 0.0) or 0.0)
        return res

    def _maybe_polish_wav(self, wav):
        """对话去合成味微润色 + 深夜近讲模式（DFY_VOICE_POLISH=0 可关）。"""
        import os as _os
        if not wav or str(_os.environ.get("DFY_VOICE_POLISH", "1")).strip() == "0":
            return wav
        try:
            from petcore.voice.voice_polish import (
                DAY_PRESET,
                NIGHT_WHISPER_PRESET,
                polish_dialogue_wav_bytes,
            )
            preset_name = select_polish_preset(self.voice_cfg())
            preset = NIGHT_WHISPER_PRESET if preset_name == "night_whisper" else DAY_PRESET
            return polish_dialogue_wav_bytes(wav, preset=preset)
        except Exception:
            return wav

    def save_wav_bytes(self, wav):
        """润色落盘已合成 WAV，返回 (path, sec, err)。"""
        if not wav:
            return "", 0.0, "空音频"
        try:
            import os as _os
            wav = self._maybe_polish_wav(bytes(wav))
            d = getattr(self, "_voice_cache_dir", "") or ""
            if not d:
                try:
                    from petcore import consts as _C
                    if _os.path.abspath(self.app_dir) == _os.path.abspath(_C.APP_DIR):
                        d = _C.VOICE_CACHE_DIR
                except Exception:
                    d = ""
            if not d:
                d = _os.path.join(self.app_dir, "data", "voice", "cache")
            _os.makedirs(d, exist_ok=True)
            path = _unique_voice_path(d)
            with open(path, "wb") as f:
                f.write(wav)
            sec = _wav_duration_sec(wav)
            self._prune_voice_cache(d)
            return path, sec, ""
        except Exception as ex:
            log("[语音] 保存音频失败: %s: %s" % (type(ex).__name__, ex), logging.WARNING)
            return "", 0.0, str(ex)

    def make_voice_file(self, text, emotion="", stream_play=False, instruct="", speed=None, segments=None):
        """生成语音文件供聊天语音条播放，返回 (path, 秒数, err)。"""
        try:
            cfg = self.app.voice_cfg()
            if not cfg.get("enabled"):
                return "", 0.0, "语音未启用"
            t = self.voice.strip_actions(text)
            if not t:
                return "", 0.0, "没有可念的内容"

            if len(t) > 2000:
                t = t[:2000]
            eff_segments = self._plan_voice_segments(
                cfg, t, emotion, instruct, speed, segments)
            wav, err = None, ""
            streamed = False
            if stream_play and (cfg.get("engine") == "yin1" or (cfg.get("engine") != "fish" and not instruct and speed is None)):
                wav, err = self._try_stream_to_wav(
                    cfg, t, emotion=emotion, speed=speed, segments=eff_segments, instruct=instruct)
                if wav and not err:
                    streamed = True
            if not wav:
                wav, err = self._synthesize_with_fallback(
                    cfg, t, emotion, instruct, speed, eff_segments)
            if err or not wav:
                # 本地服务没启动时自动拉起一次再重试（远程/云引擎 cosyvoice/indextts 不拉本地进程）
                _eng = cfg.get("engine") or "edge"
                if (_eng in ("edge", "voxcpm", "yin1")
                        and ("refused" in (err or "") or "ConnectionError" in (err or "")
                             or "Max retries" in (err or ""))):
                    # 先做一次极短探测：服务已在启动中就别再等一轮。
                    if self._service_reachable(cfg, _eng):
                        log("[语音] 服务可达，直接重试一次")
                        wav, err = self.voice.synthesize(cfg, t, emotion=emotion)
                    else:
                        log("[语音] 服务未启动，尝试自动启动…")
                        _wait = 20 if _eng == "yin1" else (180 if _eng == "voxcpm" else 45)
                        if _eng == "voxcpm":
                            ok, smsg = self.voice.start_vox_server(
                                cfg.get("vox_url") or "http://127.0.0.1:9881",
                                wait=_wait)
                        elif _eng == "yin1":
                            ok, smsg = self.voice.start_gpt_server(
                                cfg.get("gpt_url") or "http://127.0.0.1:9882",
                                wait=_wait)
                        else:
                            ok, smsg = self.voice.start_server(
                                cfg.get("url") or "http://127.0.0.1:9880",
                                wait=_wait)
                        if ok:
                            wav, err = self.voice.synthesize(cfg, t, emotion=emotion)
                        else:
                            # 启动失败：把「去点启动语音服务」讲清楚，
                            # 别只丢一句 ConnectionError。
                            err = ("语音服务没启动。点 设置 →「语音」→「启动语音服务」"
                                   "（或双击 tools\\启动语音服务.bat），看到 "
                                   "Uvicorn running 再试。原始错误：%s"
                                   % (str(err or "")[:80]))
                if err or not wav:
                    return "", 0.0, err or "空音频"
            import os as _os
            wav = self._maybe_polish_wav(wav)
            d = getattr(self, "_voice_cache_dir", "") or ""
            if not d:
                try:
                    from petcore import consts as _C
                    if _os.path.abspath(self.app_dir) == _os.path.abspath(_C.APP_DIR):
                        d = _C.VOICE_CACHE_DIR
                except Exception:
                    d = ""
            if not d:
                d = _os.path.join(self.app_dir, "data", "voice", "cache")
            _os.makedirs(d, exist_ok=True)
            path = _unique_voice_path(d)
            with open(path, "wb") as f:
                f.write(wav)
            sec = _wav_duration_sec(wav)
            # 若请求了自动播放但本次走了非流式兜底（如 Edge-TTS 或首次拉起服务），落盘后补播一次
            if stream_play and not streamed:
                try:
                    p = getattr(self.app, "_voice_player", None)
                    if p is not None and hasattr(p, "play_file"):
                        ok_play = p.play_file(path, volume=self._effective_volume(cfg))
                        log("[语音] 落盘后自动播放: ok=%s path=%s" % (ok_play, path))
                except Exception as ex:
                    log("[语音] 落盘后自动播放异常: %s" % ex, logging.WARNING)
            self._prune_voice_cache(d)
            return path, sec, ""
        except Exception as ex:
            log("[语音] 生成文件失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)
            return "", 0.0, str(ex)

    @staticmethod
    def _prune_voice_cache(cache_dir, keep=40):
        """只保留最近 keep 个语音缓存 WAV 文件。"""
        import os as _os
        try:
            files = sorted(
                (_os.path.join(cache_dir, x) for x in _os.listdir(cache_dir)
                 if x.lower().endswith(".wav")),
                key=lambda x: _os.path.getmtime(x))
            for old in files[:-keep]:
                try:
                    _os.remove(old)
                except Exception:
                    pass
        except Exception:
            pass

    def _service_reachable(self, cfg, engine):
        """快速探测语音服务是否已在跑（不阻塞）。"""
        try:
            import socket as _sock
            from urllib.parse import urlparse as _urlparse
            if engine == "voxcpm":
                raw = cfg.get("vox_url") or "http://127.0.0.1:9881"
            elif engine == "yin1":
                raw = cfg.get("gpt_url") or "http://127.0.0.1:9882"
            else:
                raw = cfg.get("url") or "http://127.0.0.1:9880"
            u = _urlparse(raw if "//" in raw else "http://" + raw)
            host = u.hostname or "127.0.0.1"
            port = u.port or 80
            with _sock.create_connection((host, port), timeout=PROBE_TCP):
                return True
        except Exception:
            return False

    def ensure_voice_service_async(self, on_ready=None):
        """后台静默检查并拉起 GPT-SoVITS(9882)，防并发重复启动，不阻塞 UI。"""
        import os as _os
        import threading as _th
        if _os.environ.get("DFY_TEST_MODE") == "1":
            return False
        try:
            cfg = self.app.voice_cfg()
        except Exception:
            return False
        if not cfg.get("enabled") or (cfg.get("engine") or "edge") != "yin1":
            return False
        if self._service_reachable(cfg, "yin1"):
            if callable(on_ready):
                try:
                    on_ready(True)
                except Exception:
                    pass
            return True
        if getattr(self, "_booting_9882", False):
            return False
        self._booting_9882 = True

        def _boot():
            ok = False
            try:
                url = cfg.get("gpt_url") or "http://127.0.0.1:9882"
                log("[语音] 检测到 9882 未启动，后台自动拉起 GPT-SoVITS…")
                ok, smsg = self.voice.start_gpt_server(url, wait=25)
                log("[语音] 9882 自动拉起结果: ok=%s %s" % (ok, smsg))
            except Exception as ex:
                log("[语音] 9882 自动拉起异常: %s" % ex, logging.WARNING)
            finally:
                self._booting_9882 = False
            if callable(on_ready):
                try:
                    on_ready(bool(ok))
                except Exception:
                    pass

        _th.Thread(target=_boot, daemon=True).start()
        return True

    def speak_voice(self, text, emotion=""):
        """让宠物把这句话说出来（免打扰/静默保护；9882 未启时自动拉起）。"""
        try:
            in_dnd = getattr(self.app, "_in_dnd", None)
            if callable(in_dnd) and in_dnd():
                log("[语音] 免打扰时段，跳过外放朗读")
                return False
            paused = getattr(self.app, "_notification_paused", None)
            if callable(paused) and paused():
                log("[语音] 会议/全屏静默中，跳过外放朗读")
                return False
            p = getattr(self.app, "_voice_player", None)
            if p is None:
                return False
            cfg = self.app.voice_cfg() if hasattr(self.app, "voice_cfg") else {}
            if (cfg.get("enabled") and (cfg.get("engine") or "edge") == "yin1"
                    and not self._service_reachable(cfg, "yin1")):
                return self.ensure_voice_service_async(
                    on_ready=lambda ok: p.speak(text, emotion=emotion) if ok else None)
            return p.speak(text, emotion=emotion)
        except Exception as ex:
            log("[语音] 说话失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)
            return False
