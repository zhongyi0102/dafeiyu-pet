# -*- coding: utf-8 -*-
"""tts_engines.py — TTS 引擎合成实现与路由回退调度（Edge+RVC / VoxCPM / GPT-SoVITS / Fish，纯 Python 零 Qt）。"""
from __future__ import annotations

import io
import logging
import os
import sys
import threading
import time
import wave

from petcore.timeouts import TTS_GPT, TTS_RVC, TTS_VOX

_logger = logging.getLogger("dafeiyu")

last_fallback_engine = ""
last_fallback_ts = 0.0

# 引擎超时上限（秒）与 Fish 熔断参数
FISH_TIMEOUT_MAX = 20
GPT_TIMEOUT_MAX = 180
GPT_LAZY_START_TIMEOUT = 75
FISH_CB_THRESHOLD = 2
FISH_CB_COOLDOWN_SEC = 120.0

_FISH_CB_LOCK = threading.Lock()
_FISH_CB_FAILS = 0
_FISH_CB_OPEN_UNTIL = 0.0
_GPT_START_LOCK = threading.Lock()


def _safe_int(val, default: int, lo: int | None = None, hi: int | None = None) -> int:
    try:
        out = int(val)
    except (ValueError, TypeError):
        out = default
    if lo is not None:
        out = max(lo, out)
    if hi is not None:
        out = min(hi, out)
    return out


def _safe_float(val, default: float, lo: float | None = None, hi: float | None = None) -> float:
    try:
        out = float(val)
    except (ValueError, TypeError):
        out = default
    if lo is not None:
        out = max(lo, out)
    if hi is not None:
        out = min(hi, out)
    return out


def _env_int(name: str, default: int, lo: int | None = None, hi: int | None = None) -> int:
    raw = os.environ.get(name)
    return _safe_int(raw if raw not in (None, "") else default, default, lo=lo, hi=hi)


def _env_float(name: str, default: float, lo: float | None = None, hi: float | None = None) -> float:
    raw = os.environ.get(name)
    return _safe_float(raw if raw not in (None, "") else default, default, lo=lo, hi=hi)


def fish_circuit_open(now: float | None = None) -> bool:
    """Fish 是否处于熔断冷却期内（冷却期直走本地 GPT-SoVITS）。"""
    t = time.monotonic() if now is None else float(now)
    with _FISH_CB_LOCK:
        return t < _FISH_CB_OPEN_UNTIL


def record_fish_success() -> None:
    """记录 Fish 合成成功，重置连续失败计数与熔断状态。"""
    global _FISH_CB_FAILS, _FISH_CB_OPEN_UNTIL
    with _FISH_CB_LOCK:
        _FISH_CB_FAILS = 0
        _FISH_CB_OPEN_UNTIL = 0.0


def record_fish_failure(now: float | None = None) -> bool:
    """记录 Fish 失败；达到阈值时触发熔断并返回 True。"""
    global _FISH_CB_FAILS, _FISH_CB_OPEN_UNTIL
    t = time.monotonic() if now is None else float(now)
    thresh = _env_int("DFY_FISH_CB_THRESHOLD", FISH_CB_THRESHOLD, lo=1)
    cooldown = _env_float("DFY_FISH_CB_COOLDOWN", FISH_CB_COOLDOWN_SEC, lo=5.0)
    with _FISH_CB_LOCK:
        if t < _FISH_CB_OPEN_UNTIL:
            return True
        _FISH_CB_FAILS += 1
        if _FISH_CB_FAILS >= thresh:
            _FISH_CB_OPEN_UNTIL = t + cooldown
            return True
        return False


def reset_fish_circuit() -> None:
    """重置 Fish 熔断状态（供测试/手动恢复使用）。"""
    record_fish_success()


def _is_conn_error(err: str) -> bool:
    s = str(err or "")
    return any(k in s for k in ("ConnectionError", "refused", "10061", "Max retries", "RemoteDisconnected"))


def _ensure_gpt_server_lazy(gpt_url: str, cfg: dict | None = None) -> tuple[bool, float]:
    """首次兜底时按需懒启动本地 GPT-SoVITS 并等待健康检查（带超时上限）。"""
    if not gpt_url:
        return False, 0.0
    from petcore.voice import tts_proc
    if tts_proc.is_remote(gpt_url):
        return False, 0.0
    t0 = time.monotonic()
    if tts_proc.is_server_running(gpt_url, timeout=1.0):
        return True, time.monotonic() - t0
    if not _GPT_START_LOCK.acquire(timeout=2.0):
        return False, time.monotonic() - t0
    try:
        if tts_proc.is_server_running(gpt_url, timeout=1.0):
            return True, time.monotonic() - t0
        wait_sec = _safe_int((cfg or {}).get("gpt_start_timeout") or GPT_LAZY_START_TIMEOUT, GPT_LAZY_START_TIMEOUT, lo=15, hi=120)
        ok, _msg = tts_proc.start_gpt_server(gpt_url, wait=wait_sec)
        dt = time.monotonic() - t0
        _log(
            "[语音] 懒启动 GPT-SoVITS %s(%.2fs)" % ("就绪" if ok else "失败", dt),
            logging.INFO if ok else logging.WARNING,
        )
        return ok, dt
    finally:
        _GPT_START_LOCK.release()


def _log(msg: str, level: int = logging.INFO) -> None:
    try:
        _logger.log(level, msg)
    except Exception:
        pass


def _set_fallback_state(engine: str, ts: float) -> None:
    global last_fallback_engine, last_fallback_ts
    last_fallback_engine = str(engine or "")
    last_fallback_ts = float(ts or 0.0)
    facade = sys.modules.get("petcore.voice.tts")
    if facade is not None:
        facade.last_fallback_engine = last_fallback_engine
        facade.last_fallback_ts = last_fallback_ts


def _detect_proxy() -> str | None:
    """探测可用代理（优先级：DFY_PROXY -> HTTPS/HTTP_PROXY -> Windows 系统代理）。"""
    for k in ("DFY_PROXY", "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        v = os.environ.get(k)
        if v and v.strip():
            return v.strip()
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        )
        try:
            enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
            if enabled:
                server, _ = winreg.QueryValueEx(key, "ProxyServer")
                if server and server.strip():
                    s = server.strip()
                    if "=" in s:
                        for part in s.split(";"):
                            if part.lower().startswith("https="):
                                s = part.split("=", 1)[1]
                                break
                        else:
                            s = s.split("=", 1)[-1]
                    return s if s.startswith("http") else "http://" + s
        finally:
            winreg.CloseKey(key)
    except Exception:
        pass
    return None


def edge_tts_wav(text: str, voice: str = "zh-CN-XiaoxiaoNeural", speed: float = 1.0):
    """用 Edge-TTS 生成基准语音，返回 (wav_bytes, err)。"""
    try:
        import asyncio
        import edge_tts
    except Exception as ex:
        return None, "edge-tts 未安装: %s" % ex

    text = (text or "").strip()
    if not text:
        return None, "空文本"

    async def run():
        rate = "+0%"
        if speed > 1.0:
            rate = "+%d%%" % int((speed - 1) * 100)
        elif speed < 1.0:
            rate = "-%d%%" % int((1 - speed) * 100)
        kwargs = {"rate": rate, "connect_timeout": 30, "receive_timeout": 90}
        proxy = _detect_proxy()
        if proxy:
            kwargs["proxy"] = proxy
        comm = edge_tts.Communicate(text, voice, **kwargs)
        buf = io.BytesIO()
        async for ch in comm.stream():
            if ch["type"] == "audio":
                buf.write(ch["data"])
        return buf.getvalue()

    last_err = ""
    for attempt in range(3):
        try:
            data = asyncio.run(run())
            if data:
                return data, ""
            last_err = "返回空音频"
        except Exception as ex:
            last_err = "%s: %s" % (type(ex).__name__, str(ex)[:100])
            _log("[语音] edge-tts 第 %d 次失败: %s" % (attempt + 1, last_err))
        if attempt < 2:
            time.sleep(1.5 * (attempt + 1))
    return None, "edge-tts: " + last_err


def gptsovits_tts(gpt_url, text, timeout=TTS_GPT, emotion="", speed=None, segments=None):
    """GPT-SoVITS 直出语音，返回 (wav_bytes, err)。"""
    import requests
    text = (text or "").strip()
    if not text:
        return None, "空文本"
    body = {"text": text}
    if emotion:
        body["emotion"] = emotion
    if speed is not None:
        try:
            body["speed"] = round(max(0.85, min(1.10, float(speed))), 2)
        except Exception:
            pass
    if segments:
        body["segments"] = segments
    try:
        s = requests.Session()
        s.trust_env = False
        r = s.post((gpt_url or "").rstrip("/") + "/tts", json=body, timeout=timeout)
    except Exception as ex:
        msg = "%s: %s" % (type(ex).__name__, str(ex)[:80])
        if "ConnectionError" in type(ex).__name__ or "refused" in str(ex):
            msg += "（GPT-SoVITS 服务没启动？点「启动语音服务」）"
        return None, msg
    if r.status_code != 200:
        try:
            msg = r.json().get("detail", "")
        except Exception:
            msg = r.text[:100]
        return None, "HTTP %s: %s" % (r.status_code, msg)
    if not r.content or len(r.content) < 100:
        return None, "空音频"
    return r.content, ""


def rvc_convert(url, wav_bytes, timeout=TTS_RVC):
    """把基准语音发给服务做 RVC 音色转换，返回 (wav_bytes, err)。"""
    import requests
    if not wav_bytes:
        return None, "无输入音频"
    try:
        s = requests.Session()
        s.trust_env = False
        r = s.post(
            (url or "").rstrip("/") + "/convert",
            data=wav_bytes,
            timeout=timeout,
            headers={"Content-Type": "audio/wav"},
        )
    except Exception as ex:
        msg = "%s: %s" % (type(ex).__name__, str(ex)[:80])
        if "ConnectionError" in type(ex).__name__ or "refused" in str(ex):
            msg += "（语音服务没启动？请先运行 tools\\启动语音服务.bat）"
        return None, msg
    if r.status_code != 200:
        try:
            msg = r.json().get("detail", "")
        except Exception:
            msg = r.text[:80]
        return None, "HTTP %s: %s" % (r.status_code, msg)
    if not r.content or len(r.content) < 100:
        return None, "空音频"
    return r.content, ""


def tts_rvc(url, text, timeout=TTS_RVC, speaker=None, speed=1.0):
    """完整链路：Edge-TTS（本地）→ RVC 转换（服务）。"""
    base, err = edge_tts_wav(text, speaker or "zh-CN-XiaoxiaoNeural", speed)
    if err:
        return None, err
    return rvc_convert(url, base, timeout=timeout)


def voxcpm_tts(vox_url, text, control="", steps=0, timeout=TTS_VOX):
    """VoxCPM2 直出语音（48kHz），返回 (wav_bytes, err)。"""
    import requests
    text = (text or "").strip()
    if not text:
        return None, "空文本"
    body = {"text": text}
    if control:
        body["control"] = control
    if steps:
        body["steps"] = int(steps)
    try:
        s = requests.Session()
        s.trust_env = False
        r = s.post((vox_url or "").rstrip("/") + "/tts", json=body, timeout=timeout)
    except Exception as ex:
        msg = "%s: %s" % (type(ex).__name__, str(ex)[:80])
        if "ConnectionError" in type(ex).__name__ or "refused" in str(ex):
            msg += "（VoxCPM 服务没启动？点「启动语音服务」）"
        return None, msg
    if r.status_code != 200:
        try:
            msg = r.json().get("detail", "")
        except Exception:
            msg = r.text[:100]
        return None, "HTTP %s: %s" % (r.status_code, msg)
    if not r.content or len(r.content) < 100:
        return None, "空音频"
    return r.content, ""


def gptsovits_tts_stream(gpt_url, text, timeout=TTS_GPT, on_chunk=None, emotion="", speed=None, segments=None):
    """GPT-SoVITS 流式合成：边生成边回调，返回 (pcm_bytes, sample_rate, err)。"""
    import requests
    text = (text or "").strip()
    if not text:
        return None, 0, "空文本"
    chunks = []
    sr = 32000
    body = {"text": text}
    if emotion:
        body["emotion"] = emotion
    if speed is not None:
        try:
            body["speed"] = round(max(0.85, min(1.10, float(speed))), 2)
        except Exception:
            pass
    if segments:
        body["segments"] = segments
    try:
        s = requests.Session()
        s.trust_env = False
        r = s.post((gpt_url or "").rstrip("/") + "/tts_stream", json=body, timeout=timeout, stream=True)
        if r.status_code != 200:
            try:
                msg = r.json().get("detail", "")
            except Exception:
                msg = r.text[:100]
            return None, 0, "HTTP %s: %s" % (r.status_code, msg)
        try:
            sr = int(r.headers.get("X-Sample-Rate") or 32000)
        except Exception:
            sr = 32000
        for data in r.iter_content(chunk_size=8192):
            if not data:
                continue
            chunks.append(data)
            if on_chunk is not None:
                try:
                    on_chunk(data, sr)
                except Exception as ex:
                    _log("[语音] on_chunk 回调失败: %s" % ex, logging.WARNING)
    except Exception as ex:
        msg = "%s: %s" % (type(ex).__name__, str(ex)[:80])
        if "ConnectionError" in type(ex).__name__ or "refused" in str(ex):
            msg += "（GPT-SoVITS 服务没启动？点「启动语音服务」）"
        return None, 0, msg
    if not chunks:
        return None, 0, "空音频"
    pcm = b"".join(chunks)
    if len(pcm) < 100:
        return None, 0, "空音频"
    return pcm, sr, ""


def pcm_to_wav(pcm_bytes: bytes, sample_rate: int = 32000) -> bytes:
    """裸 PCM（16bit LE mono）→ WAV 字节。"""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(sample_rate))
        w.writeframes(pcm_bytes)
    return buf.getvalue()


_ORIG_FUNCS = {
    "gptsovits_tts": gptsovits_tts,
    "voxcpm_tts": voxcpm_tts,
    "tts_rvc": tts_rvc,
}


def _facade_fn(name: str):
    orig = _ORIG_FUNCS[name]
    facade = sys.modules.get("petcore.voice.tts")
    f_fn = getattr(facade, name, None) if facade is not None else None
    if callable(f_fn) and f_fn is not orig:
        return f_fn
    return globals()[name]


def _fallback_gptsovits(cfg, text, emotion="", speed=None, segments=None, allow_lazy_start=True):
    gpt_url = (cfg or {}).get("gpt_url") or ""
    req_to = min(max(45, 60 + len(text) * 4), GPT_TIMEOUT_MAX)
    raw_sp = _safe_float(speed, 0.0) if speed is not None else 0.0
    eff_sp = raw_sp if raw_sp > 0 else (cfg or {}).get("speed")
    fn = _facade_fn("gptsovits_tts")
    wav, err = fn(
        gpt_url,
        text,
        timeout=req_to,
        emotion=emotion,
        speed=eff_sp,
        segments=segments,
    )
    if allow_lazy_start and (not wav or err) and _is_conn_error(err) and gpt_url:
        started, _ = _ensure_gpt_server_lazy(gpt_url, cfg)
        if started:
            wav, err = fn(
                gpt_url,
                text,
                timeout=req_to,
                emotion=emotion,
                speed=eff_sp,
                segments=segments,
            )
    return wav, err


def _maybe_master_wav(cfg, wav, err):
    c = cfg or {}
    if wav and not err and bool(c.get("tts_mastering", True)):
        from petcore.voice.tts_mastering import master_tts_wav
        out = master_tts_wav(
            wav,
            enabled=True,
            enable_breath=bool(c.get("tts_real_breath", True)),
        )
        try:
            from petcore.voice.audio_restore import maybe_resemble_denoise_bytes
            out = maybe_resemble_denoise_bytes(out)
        except Exception:
            pass
        return out, ""
    return wav, err


def _synthesize_raw(cfg, text, emotion="", instruct="", speed=None, segments=None):
    eng = (cfg or {}).get("engine") or "edge"
    if eng == "moss":
        from petcore.voice.moss_tts import synthesize_moss_with_fallback

        return synthesize_moss_with_fallback(
            cfg, text, emotion=emotion, instruct=instruct, speed=speed, segments=segments,
        )
    if eng == "fish":
        from petcore.voice.fish_tts import fish_tts, strip_fish_tags
        gpt_url = (cfg or {}).get("gpt_url")
        if fish_circuit_open():
            if gpt_url:
                _log("[语音] Fish 熔断冷却中，降级 GPT-SoVITS", logging.WARNING)
                t_gpt = time.monotonic()
                fwav, ferr = _fallback_gptsovits(cfg, strip_fish_tags(text), emotion=emotion, speed=speed,
                                                 segments=segments, allow_lazy_start=False)
                gpt_dt = time.monotonic() - t_gpt
                if fwav and not ferr:
                    _log("[语音] GPT-SoVITS 降级成功(%.2fs)" % gpt_dt)
                    _set_fallback_state("yin1", time.time())
                    return fwav, ""
                _log("[语音] GPT-SoVITS 降级失败(%.2fs)" % gpt_dt, logging.WARNING)
                return None, ferr or "Fish 熔断且 GPT-SoVITS 不可用"
            return None, "Fish 熔断冷却中"
        fish_to = _safe_int((cfg or {}).get("fish_timeout") or (cfg or {}).get("timeout", 20) or 20, 20, lo=10, hi=FISH_TIMEOUT_MAX)
        t_fish = time.monotonic()
        wav, err = fish_tts(
            cfg, text, emotion=emotion, instruct=instruct, speed=speed,
            timeout=fish_to,
        )
        fish_dt = time.monotonic() - t_fish
        if wav and not err:
            record_fish_success()
            _set_fallback_state("", 0.0)
            return wav, ""
        tripped = record_fish_failure()
        if gpt_url:
            _log(
                "[语音] Fish 失败(%.2fs)，降级 GPT-SoVITS%s"
                % (fish_dt, "（已熔断）" if tripped else ""),
                logging.WARNING,
            )
            t_gpt = time.monotonic()
            fwav, ferr = _fallback_gptsovits(cfg, strip_fish_tags(text), emotion=emotion, speed=speed,
                                             segments=segments, allow_lazy_start=False)
            gpt_dt = time.monotonic() - t_gpt
            if fwav and not ferr:
                _log("[语音] GPT-SoVITS 降级成功(%.2fs)" % gpt_dt)
                _set_fallback_state("yin1", time.time())
                return fwav, ""
            _log("[语音] GPT-SoVITS 降级失败(%.2fs)" % gpt_dt, logging.WARNING)
        return None, err
    if eng == "minimax":
        from petcore.voice.expressive import minimax_tts
        t0 = time.monotonic()
        wav, err = minimax_tts(
            cfg, text, emotion=emotion, instruct=instruct, speed=speed,
            timeout=_safe_int(cfg.get("timeout", 30) or 30, 30, lo=15, hi=45),
        )
        if wav and not err:
            return wav, ""
        if (cfg or {}).get("gpt_url"):
            _log("[语音] MiniMax 失败(%.2fs)，降级 GPT-SoVITS" % (time.monotonic() - t0), logging.WARNING)
            fwav, ferr = _fallback_gptsovits(
                cfg, text, emotion=emotion, speed=speed, segments=segments, allow_lazy_start=False)
            if fwav and not ferr:
                return fwav, ""
        return None, err
    if eng == "cosyvoice":
        from petcore.voice.expressive import cosyvoice_tts
        return cosyvoice_tts(
            cfg, text, emotion=emotion, instruct=instruct, speed=speed,
            timeout=_safe_int(cfg.get("timeout", 45) or 45, 45, lo=15, hi=45),
        )
    if eng == "indextts":
        from petcore.voice.expressive import indextts_tts
        return indextts_tts(
            cfg, text, emotion=emotion, instruct=instruct, speed=speed,
            timeout=_safe_int(cfg.get("timeout", 60) or 60, 60, lo=20, hi=60),
        )
    if eng == "voxcpm":
        return _facade_fn("voxcpm_tts")(
            cfg.get("vox_url"), text,
            control=instruct or cfg.get("vox_control") or "",
            steps=cfg.get("vox_steps") or 0,
            timeout=_safe_int(_safe_int(cfg.get("timeout", 120) or 120, 120) * 3, 300, lo=60, hi=300),
        )
    if eng == "yin1":
        return _fallback_gptsovits(
            cfg, text, emotion=emotion, speed=speed, segments=segments, allow_lazy_start=True)
    raw_sp = _safe_float(speed, 0.0) if speed is not None else 0.0
    eff_sp = raw_sp if raw_sp > 0 else _safe_float(cfg.get("speed") or 1.0, 1.0, lo=0.5, hi=2.0)
    return _facade_fn("tts_rvc")(
        cfg.get("url"), text,
        timeout=_safe_int(cfg.get("timeout", 120) or 120, 120, lo=30, hi=120),
        speed=eff_sp,
    )


def _synthesize_segmented(cfg, text, emotion="", instruct="", speed=None):
    """多段渐变朗诵合成（闲聊 → 换气过渡 → 诗词/抒情慢读）；单段或失败时返回 None 回退原路径。"""
    from petcore.voice.segmented_prosody import concat_prosody_wavs, plan_prosody_segments

    plan = plan_prosody_segments(text, base_emotion=emotion, base_speed=speed)
    if len(plan) <= 1:
        return None
    parts: list[tuple[bytes, int, bool]] = []
    for seg in plan:
        seg_wav, seg_err = _synthesize_raw(
            cfg,
            seg["text"],
            emotion=seg["emotion"],
            instruct=instruct,
            speed=seg["speed"],
            segments=None,
        )
        if not seg_wav or seg_err:
            _log("[语音] 多段渐变切片单段失败（%s），回退整体合成" % (seg_err or "empty"), logging.WARNING)
            return None
        parts.append((seg_wav, int(seg["pause_before_ms"]), bool(seg["insert_breath"])))
    merged = concat_prosody_wavs(
        parts,
        breath_dir=str((cfg or {}).get("tts_breath_dir", "") or ""),
    )
    return merged if merged else None


def synthesize(cfg, text, emotion="", instruct="", speed=None, segments=None):
    """按配置的引擎合成语音，云端失败时自动回退本地 GPT-SoVITS，并应用人声母带链。"""
    c = cfg or {}
    if not segments and bool(c.get("tts_segmented_prosody", True)):
        merged = _synthesize_segmented(
            cfg, text, emotion=emotion, instruct=instruct, speed=speed,
        )
        if merged:
            return _maybe_master_wav(cfg, merged, "")
    wav, err = _synthesize_raw(
        cfg, text, emotion=emotion, instruct=instruct, speed=speed, segments=segments,
    )
    return _maybe_master_wav(cfg, wav, err)


__all__ = [
    "FISH_CB_COOLDOWN_SEC", "FISH_CB_THRESHOLD", "FISH_TIMEOUT_MAX",
    "GPT_LAZY_START_TIMEOUT", "GPT_TIMEOUT_MAX",
    "_detect_proxy", "edge_tts_wav", "fish_circuit_open", "gptsovits_tts",
    "gptsovits_tts_stream", "last_fallback_engine", "last_fallback_ts",
    "pcm_to_wav", "record_fish_failure", "record_fish_success",
    "reset_fish_circuit", "rvc_convert", "synthesize", "tts_rvc", "voxcpm_tts",
]
