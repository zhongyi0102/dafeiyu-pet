# -*- coding: utf-8 -*-
"""expressive.py — 语境/语义可控语音引擎客户端（CosyVoice 2/3 & IndexTTS 2/2.5，零 Qt）。

职责：
  1. 语义韵律推导（resolve_prosody）：根据 emotion / instruct / speed 生成自然语言语气指令与语速系数。
  2. CosyVoice 2/3 客户端：兼容 SiliconFlow / 阿里云百炼 / 自建 CosyVoice HTTP API，支持 instruct + speed。
  3. IndexTTS 2/2.5 客户端：支持情感文本指令（emo_text）、情感强度（emo_alpha）与精确时长/语速（speed / duration_factor）。
"""
import json
import logging
import requests

_logger = logging.getLogger("dafeiyu")

EXPRESSIVE_VOICE_DEFAULTS = {
    # CosyVoice 2 / 3（云端 API 或自建 HTTP）
    "cosy_url": "https://api.siliconflow.cn/v1/audio/speech",
    "cosy_api_key": "",
    "cosy_model": "FunAudioLLM/CosyVoice2-0.5B",
    "cosy_voice": "",
    "cosy_instruct": "",
    # IndexTTS 2 / 2.5（远程/本地 GPU HTTP 服务）
    "indextts_url": "http://127.0.0.1:9883",
    "indextts_api_key": "",
    "indextts_ref_audio": "",
    "indextts_emo_alpha": 0.85,
}

# 按情绪推导默认中文语气指令与语速倍率（当模型未显式给出 instruct/speed 时兜底）
_EMOTION_PROSODY = {
    "sad": ("语速放慢，声音低沉温柔，略带不舍与自然停顿", 0.88),
    "gentle": ("语气温柔轻缓，语速舒缓，像在耳边轻声说话", 0.92),
    "happy": ("语速轻快活泼，语气上扬带着笑意", 1.06),
    "excited": ("语速稍快，声音明亮充满期待感", 1.10),
    "angry": ("语气略显急促娇嗔，重音清晰分明", 1.06),
    "shy": ("声音轻柔微顿，略带害羞与迟疑", 0.94),
    "sleepy": ("语速很慢，声音软绵慵懒，尾音轻落", 0.85),
    "neutral": ("自然口语节奏，咬字清晰平和", 1.00),
}


def normalize_expressive_cfg(raw: dict, out: dict) -> dict:
    """将 CosyVoice / IndexTTS2 配置项归一化并合入 out。"""
    for k, default in EXPRESSIVE_VOICE_DEFAULTS.items():
        if k not in out:
            out[k] = default
    if not isinstance(raw, dict):
        return out
    for k in ("cosy_url", "indextts_url"):
        val = raw.get(k)
        if isinstance(val, str) and val.strip():
            out[k] = val.strip().rstrip("/")
    for k in ("cosy_api_key", "cosy_model", "cosy_voice", "cosy_instruct",
              "indextts_api_key", "indextts_ref_audio"):
        val = raw.get(k)
        if isinstance(val, str):
            out[k] = val.strip()
    try:
        if raw.get("indextts_emo_alpha") is not None:
            out["indextts_emo_alpha"] = round(
                max(0.0, min(1.2, float(raw["indextts_emo_alpha"]))), 2,
            )
    except Exception:
        pass
    return out


def clamp_speed(speed, low: float = 0.70, high: float = 1.40, default: float = 1.0) -> float:
    try:
        if speed is None or float(speed) <= 0:
            return float(default)
        return round(max(low, min(high, float(speed))), 2)
    except Exception:
        return float(default)


def resolve_prosody(
    text: str,
    *,
    emotion: str = "",
    instruct: str = "",
    speed=None,
    base_speed: float = 1.0,
    default_instruct: str = "",
) -> tuple[str, float, str]:
    """根据显式参数与情绪推导最终 (eff_instruct, eff_speed, eff_emotion)。"""
    emo = (emotion or "").strip().lower()
    preset_inst, preset_mult = _EMOTION_PROSODY.get(emo, ("", 1.0))
    eff_inst = (instruct or "").strip() or preset_inst or (default_instruct or "").strip()
    if speed is not None and float(speed or 0) > 0:
        eff_speed = clamp_speed(speed)
    else:
        eff_speed = clamp_speed(float(base_speed or 1.0) * preset_mult)
    return eff_inst, eff_speed, emo


def _parse_http_err(resp) -> str:
    code = getattr(resp, "status_code", 0)
    try:
        data = resp.json()
        if isinstance(data, dict):
            msg = data.get("message") or data.get("detail") or (data.get("error") or {})
            if isinstance(msg, dict):
                msg = msg.get("message") or str(msg)
            return f"HTTP {code}: {str(msg)[:160]}"
    except Exception:
        pass
    txt = (getattr(resp, "text", "") or "").strip()[:160]
    return f"HTTP {code}: {txt}" if txt else f"HTTP {code}"


def cosyvoice_tts(
    cfg: dict,
    text: str,
    *,
    emotion: str = "",
    instruct: str = "",
    speed=None,
    timeout: int = 60,
) -> tuple[bytes | None, str]:
    """调用 CosyVoice 2 / 3（云端 OpenAI 兼容端点或自建 HTTP 服务）合成 WAV。"""
    url = ((cfg or {}).get("cosy_url") or EXPRESSIVE_VOICE_DEFAULTS["cosy_url"]).strip().rstrip("/")
    api_key = ((cfg or {}).get("cosy_api_key") or "").strip()
    model = ((cfg or {}).get("cosy_model") or EXPRESSIVE_VOICE_DEFAULTS["cosy_model"]).strip()
    voice = ((cfg or {}).get("cosy_voice") or "").strip()
    base_speed = float((cfg or {}).get("speed") or 1.0)

    eff_inst, eff_speed, _emo = resolve_prosody(
        text,
        emotion=emotion,
        instruct=instruct,
        speed=speed,
        base_speed=base_speed,
        default_instruct=(cfg or {}).get("cosy_instruct") or "",
    )
    if not url:
        return None, "未配置 CosyVoice 服务地址"
    if ("siliconflow" in url.lower() or "dashscope" in url.lower()) and not api_key:
        return None, "未配置 CosyVoice API Key（去 设置 →「语音」填写）"

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    is_openai_speech = url.endswith("/audio/speech")
    if is_openai_speech:
        payload = {
            "model": model,
            "input": text,
            "response_format": "wav",
            "speed": eff_speed,
        }
        if voice:
            payload["voice"] = voice
        if eff_inst:
            payload["instructions"] = eff_inst
    else:
        payload = {
            "text": text,
            "tts_text": text,
            "instruct": eff_inst,
            "instruct_text": eff_inst,
            "voice": voice,
            "speed": eff_speed,
            "emotion": _emo,
        }

    try:
        r = requests.post(url, headers=headers, json=payload, timeout=max(15, int(timeout or 60)))
    except requests.exceptions.RequestException as ex:
        return None, f"CosyVoice 连接失败：{type(ex).__name__}: {ex}"

    if r.status_code != 200:
        return None, f"CosyVoice 合成失败（{_parse_http_err(r)}）"
    raw = r.content or b""
    if len(raw) < 44:
        return None, "CosyVoice 返回音频为空"
    _logger.info("[语音/CosyVoice] 合成成功 %d bytes speed=%.2f instruct=%r",
                 len(raw), eff_speed, eff_inst[:24])
    return raw, ""


def indextts_tts(
    cfg: dict,
    text: str,
    *,
    emotion: str = "",
    instruct: str = "",
    speed=None,
    timeout: int = 90,
) -> tuple[bytes | None, str]:
    """调用 IndexTTS 2 / 2.5 HTTP 服务（远程或本地 GPU 节点），支持情感与语速解耦控制。"""
    base = ((cfg or {}).get("indextts_url") or EXPRESSIVE_VOICE_DEFAULTS["indextts_url"]).strip().rstrip("/")
    api_key = ((cfg or {}).get("indextts_api_key") or "").strip()
    ref_audio = ((cfg or {}).get("indextts_ref_audio") or "").strip()
    emo_alpha = float((cfg or {}).get("indextts_emo_alpha", 0.85))
    base_speed = float((cfg or {}).get("speed") or 1.0)

    eff_inst, eff_speed, eff_emo = resolve_prosody(
        text,
        emotion=emotion,
        instruct=instruct,
        speed=speed,
        base_speed=base_speed,
    )
    if not base:
        return None, "未配置 IndexTTS 2 服务地址"
    url = base if base.endswith("/tts") else (base + "/tts")

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    dur_factor = round(max(0.5, min(2.0, 1.0 / max(0.5, eff_speed))), 2)
    payload = {
        "text": text,
        "spk_audio_path": ref_audio,
        "emotion": eff_emo,
        "emo_text": eff_inst,
        "use_emo_text": bool(eff_inst),
        "emo_alpha": round(max(0.0, min(1.2, emo_alpha)), 2),
        "speed": eff_speed,
        "duration_factor": dur_factor,
    }
    try:
        r = requests.post(url, headers=headers, json=payload, timeout=max(20, int(timeout or 90)))
    except requests.exceptions.RequestException as ex:
        return None, f"IndexTTS2 连接失败（请确认远程/本地 GPU 服务已启动）：{type(ex).__name__}: {ex}"

    if r.status_code != 200:
        return None, f"IndexTTS2 合成失败（{_parse_http_err(r)}）"
    raw = r.content or b""
    if len(raw) < 44:
        try:
            err_obj = json.loads(raw.decode("utf-8", errors="ignore"))
            if isinstance(err_obj, dict) and err_obj.get("error"):
                return None, f"IndexTTS2 合成失败：{err_obj['error']}"
        except Exception:
            pass
        return None, "IndexTTS2 返回音频为空"
    _logger.info("[语音/IndexTTS2] 合成成功 %d bytes speed=%.2f emo_text=%r",
                 len(raw), eff_speed, eff_inst[:24])
    return raw, ""
