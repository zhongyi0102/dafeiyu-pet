# -*- coding: utf-8 -*-
"""expressive.py — 语境/语义可控语音引擎客户端（CosyVoice 2/3 & IndexTTS 2/2.5，零 Qt）。

职责：
  1. 语义韵律推导（resolve_prosody）：根据 emotion / instruct / speed 生成自然语言语气指令与语速系数。
  2. CosyVoice 2/3 客户端：兼容 SiliconFlow / 阿里云百炼 / 自建 CosyVoice HTTP API，支持 instruct + speed。
  3. IndexTTS 2/2.5 客户端：支持情感文本指令（emo_text）、情感强度（emo_alpha）与精确时长/语速（speed / duration_factor）。
"""
import json
import logging
import re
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
    # MiniMax Speech 2.8 / 02（电影级云端大音频模型 + 克隆李诗雅）
    "minimax_url": "https://api.minimaxi.com",
    "minimax_api_key": "",
    "minimax_group_id": "",
    "minimax_model": "speech-2.8-hd",
    "minimax_voice_id": "lisy_pet_v2",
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
    for k in ("cosy_url", "indextts_url", "minimax_url"):
        val = raw.get(k)
        if isinstance(val, str) and val.strip():
            out[k] = val.strip().rstrip("/")
    for k in ("cosy_api_key", "cosy_model", "cosy_voice", "cosy_instruct",
              "indextts_api_key", "indextts_ref_audio",
              "minimax_api_key", "minimax_group_id", "minimax_model", "minimax_voice_id"):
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


# ── 逐句语义导演（GPT-SoVITS 多情绪/语速/呼吸停顿编排，零 Qt）──

_GPT_EMO_ALIAS = {
    "neutral": "neutral",
    "calm": "calm",
    "happy": "happy",
    "excited": "excited",
    "gentle": "gentle",
    "shy": "gentle",
    "sleepy": "gentle",
    "sad": "sad",
    "fearful": "fearful",
    "angry": "angry",
    "serious": "serious",
    "surprise": "surprise",
}

_SEG_EMO_SPEED = {
    "sad": 0.91,
    "fearful": 0.92,
    "gentle": 0.94,
    "calm": 0.95,
    "neutral": 0.96,
    "serious": 0.97,
    "surprise": 1.00,
    "angry": 1.01,
    "happy": 1.02,
    "excited": 1.05,
}

_SEG_EMO_PAUSE_MS = {
    "sad": 480,
    "fearful": 440,
    "gentle": 380,
    "calm": 340,
    "neutral": 300,
    "serious": 340,
    "surprise": 260,
    "angry": 240,
    "happy": 250,
    "excited": 220,
}

_SEG_CUE_RULES = (
    ("sad", (
        "哽咽", "难过", "伤心", "失落", "遗憾", "孤单", "寂寞", "不舍",
        "再难", "相逢", "不会再", "不再见", "离别", "别离", "山高路远",
        "天涯", "歧路", "冗长", "算了", "唉", "委屈", "眼泪", "哭",
    )),
    ("gentle", (
        "祝你", "平安", "幸福", "亲爱的", "晚安", "早点休息", "别怕",
        "别急", "慢慢", "陪着你", "安心", "温柔", "没事的", "抱抱", "好吧",
    )),
    ("surprise", ("天哪", "居然", "竟然", "真的吗", "怎么会", "吓一跳", "咦", "诶？")),
    ("excited", ("太好了", "太棒", "终于", "耶", "好耶")),
    ("happy", ("开心", "高兴", "哈哈", "喜欢", "好呀", "嘻嘻", "嘿嘿", "快乐")),
    ("angry", ("生气", "讨厌", "过分", "气死", "才没有", "才不是", "不可能", "少来")),
)

_SENT_SPLIT_RE = re.compile(r"[^。！？!?\n]+[。！？!?\n]*")
_CONTENT_CHAR_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")


def _map_gpt_emotion(emo: str, fallback: str = "neutral") -> str:
    e = (emo or "").strip().lower()
    if e in _GPT_EMO_ALIAS:
        return _GPT_EMO_ALIAS[e]
    fb = (fallback or "").strip().lower()
    return _GPT_EMO_ALIAS.get(fb, "neutral")


def _infer_sentence_emotion(sent: str, default_emo: str = "neutral", instruct: str = "") -> str:
    t = (sent or "").strip()
    for emo, cues in _SEG_CUE_RULES:
        for cue in cues:
            if cue in t:
                return emo
    if ("？" in t or "?" in t) and ("！" in t or "!" in t):
        return "surprise"
    if t.count("！") + t.count("!") >= 2:
        return "excited"
    if default_emo and default_emo != "neutral":
        return default_emo
    inst = (instruct or "").strip()
    if inst:
        for emo, cues in (
            ("sad", ("伤感", "哽咽", "难过", "低沉", "悲伤", "无奈", "心疼", "不舍")),
            ("gentle", ("温柔", "轻声", "轻柔", "舒缓", "哄", "轻缓")),
            ("happy", ("开心", "欢快", "笑意", "活泼", "轻快")),
            ("angry", ("生气", "急促", "娇嗔", "严肃")),
        ):
            if any(c in inst for c in cues):
                return emo
    return default_emo or "neutral"


def _split_sentences_for_prosody(text: str) -> list[str]:
    raw_parts = [m.group(0).strip() for m in _SENT_SPLIT_RE.finditer(text or "") if m.group(0).strip()]
    if len(raw_parts) <= 1:
        return raw_parts
    merged: list[str] = []
    for part in raw_parts:
        n_ch = len(_CONTENT_CHAR_RE.findall(part))
        if merged and n_ch < 4:
            merged[-1] = merged[-1] + part
        else:
            merged.append(part)
    if len(merged) >= 2 and len(_CONTENT_CHAR_RE.findall(merged[0])) < 4:
        merged[1] = merged[0] + merged[1]
        merged.pop(0)
    return merged


def normalize_prosody_segments(
    segments,
    *,
    default_emotion: str = "neutral",
    default_speed=None,
) -> list[dict]:
    """校验并归一化逐句韵律脚本列表 [{text, emotion, speed, pause_ms}]。"""
    if not isinstance(segments, (list, tuple)) or not segments:
        return []
    base_emo = _map_gpt_emotion(default_emotion, "neutral")
    out: list[dict] = []
    for item in segments:
        if not isinstance(item, dict):
            continue
        txt = str(item.get("text") or "").strip()
        if not txt or not _CONTENT_CHAR_RE.search(txt):
            continue
        emo = _map_gpt_emotion(str(item.get("emotion") or ""), base_emo)
        raw_sp = item.get("speed")
        sp = None
        if raw_sp is not None and raw_sp != "":
            try:
                v = float(raw_sp)
                if v > 0:
                    sp = round(max(0.86, min(1.10, v)), 2)
            except Exception:
                sp = None
        if sp is None:
            sp = _SEG_EMO_SPEED.get(emo, 0.96)
            if default_speed is not None:
                try:
                    dv = float(default_speed)
                    if dv > 0:
                        sp = round(max(0.86, min(1.10, sp * (dv / 0.96))), 2)
                except Exception:
                    pass
        raw_p = item.get("pause_ms")
        try:
            pms = int(raw_p) if raw_p is not None else _SEG_EMO_PAUSE_MS.get(emo, 300)
        except Exception:
            pms = _SEG_EMO_PAUSE_MS.get(emo, 300)
        pms = max(0, min(900, pms))
        out.append({"text": txt, "emotion": emo, "speed": sp, "pause_ms": pms})
    if out:
        out[-1]["pause_ms"] = 0
    return out


def _segments_match_verbatim(segments: list[dict], full_text: str) -> bool:
    """确认 LLM 给出的逐句脚本未擅自删改原文（保留 >=85% 有效字）。"""
    orig = "".join(_CONTENT_CHAR_RE.findall(full_text or ""))
    joined = "".join(_CONTENT_CHAR_RE.findall("".join(s.get("text", "") for s in segments)))
    if not orig:
        return bool(joined)
    if orig == joined:
        return True
    ratio = min(len(orig), len(joined)) / float(max(len(orig), len(joined)))
    return ratio >= 0.85 and (orig[:8] in joined or joined[:8] in orig)


def plan_prosody_segments(
    text: str,
    *,
    emotion: str = "",
    instruct: str = "",
    speed=None,
    segments=None,
) -> list[dict]:
    """为多句文本编排逐句韵律脚本；单短句返回 [] 以走轻量单句通道。"""
    clean = (text or "").strip()
    if not clean:
        return []
    base_emo = _map_gpt_emotion(emotion, "neutral")
    if segments:
        norm = normalize_prosody_segments(
            segments, default_emotion=base_emo, default_speed=speed,
        )
        if len(norm) >= 2 and _segments_match_verbatim(norm, clean):
            return norm

    parts = _split_sentences_for_prosody(clean)
    if len(parts) < 2:
        return []

    raw_scale = 1.0
    if speed is not None:
        try:
            sv = float(speed)
            if sv > 0:
                raw_scale = max(0.88, min(1.12, sv / 0.96))
        except Exception:
            raw_scale = 1.0

    planned: list[dict] = []
    last_idx = len(parts) - 1
    for i, sent in enumerate(parts):
        emo = _infer_sentence_emotion(sent, default_emo=base_emo, instruct=instruct)
        sp = _SEG_EMO_SPEED.get(emo, 0.96) * raw_scale
        # 尾句在抒情/伤感语境下轻微放缓收尾，更接近真人自然落气
        if i == last_idx and emo in ("sad", "gentle", "calm"):
            sp -= 0.02
        sp = round(max(0.86, min(1.10, sp)), 2)
        if i == last_idx:
            pms = 0
        else:
            pms = _SEG_EMO_PAUSE_MS.get(emo, 300)
            if "……" in sent or "..." in sent:
                pms = min(700, pms + 120)
            elif sent.endswith(("？", "?")):
                pms = max(pms, 380)
        planned.append({"text": sent, "emotion": emo, "speed": sp, "pause_ms": pms})
    # 日常中短回复（<=120 字且情绪一致）一律整段连贯合成，保持完整呼吸与语调弧线
    if len(clean) <= 120 and len({s["emotion"] for s in planned}) <= 1:
        return []
    return planned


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


_MINIMAX_EMO_MAP = {
    "happy": "happy",
    "excited": "happy",
    "sad": "sad",
    "angry": "angry",
    "fearful": "fearful",
    "surprise": "surprised",
    "surprised": "surprised",
    "gentle": "calm",
    "calm": "calm",
    "shy": "calm",
    "sleepy": "calm",
    "neutral": "neutral",
}


def minimax_tts(
    cfg: dict,
    text: str,
    *,
    emotion: str = "",
    instruct: str = "",
    speed=None,
    timeout: int = 45,
) -> tuple[bytes | None, str]:
    """调用 MiniMax Speech (t2a_v2) 合成 WAV（32kHz mono，支持克隆音色与情感/语速控制）。"""
    import io
    import wave

    base = ((cfg or {}).get("minimax_url") or EXPRESSIVE_VOICE_DEFAULTS["minimax_url"]).strip().rstrip("/")
    api_key = ((cfg or {}).get("minimax_api_key") or "").strip()
    gid = ((cfg or {}).get("minimax_group_id") or "").strip()
    model = ((cfg or {}).get("minimax_model") or EXPRESSIVE_VOICE_DEFAULTS["minimax_model"]).strip()
    voice_id = ((cfg or {}).get("minimax_voice_id") or EXPRESSIVE_VOICE_DEFAULTS["minimax_voice_id"]).strip()
    base_speed = float((cfg or {}).get("speed") or 1.0)
    if not api_key:
        return None, "未配置 MiniMax API Key（去 设置 →「语音」填写）"
    if not voice_id:
        return None, "未配置 MiniMax 音色 ID（voice_id）"

    _inst, eff_speed, eff_emo = resolve_prosody(
        text, emotion=emotion, instruct=instruct, speed=speed, base_speed=base_speed,
    )
    # 避免把克隆音色拖慢成 0.84x 戏剧哭腔：限制在自然口语区间 0.95~1.08，
    # 且仅对明显开心/生气/惊讶显式传 emotion，伤感/温柔交由 speech-2.8-hd 按文本语境自然演绎，保住原音色。
    mm_speed = round(max(0.95, min(1.08, float(eff_speed))), 2)
    voice_setting = {"voice_id": voice_id, "speed": mm_speed, "vol": 1.0, "pitch": 0}
    mm_emo = _MINIMAX_EMO_MAP.get(eff_emo, "")
    if mm_emo in ("happy", "angry", "surprised"):
        voice_setting["emotion"] = mm_emo

    url = base if "/t2a_v2" in base else f"{base}/v1/t2a_v2"
    if gid and "GroupId=" not in url:
        url = f"{url}?GroupId={gid}"

    payload = {
        "model": model,
        "text": text,
        "stream": False,
        "voice_setting": voice_setting,
        "audio_setting": {"sample_rate": 32000, "format": "pcm", "channel": 1},
    }
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    try:
        r = requests.post(url, headers=headers, json=payload, timeout=max(15, int(timeout or 45)))
    except requests.exceptions.RequestException as ex:
        return None, f"MiniMax 连接失败：{type(ex).__name__}: {ex}"

    if r.status_code != 200:
        return None, f"MiniMax 合成失败（{_parse_http_err(r)}）"
    try:
        data = r.json()
    except Exception:
        return None, "MiniMax 返回非 JSON 响应"
    br = data.get("base_resp") or {}
    if int(br.get("status_code") or 0) != 0:
        return None, f"MiniMax 错误 {br.get('status_code')}: {str(br.get('status_msg') or '')[:120]}"
    aud_hex = ((data.get("data") or {}).get("audio") or "").strip()
    if not aud_hex:
        return None, "MiniMax 返回音频为空"
    try:
        pcm = bytes.fromhex(aud_hex)
    except Exception as ex:
        return None, f"MiniMax 音频解码失败: {ex}"
    if len(pcm) < 100:
        return None, "MiniMax 音频过短"

    if pcm[:4] == b"RIFF":
        wav_bytes = pcm
    else:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(32000)
            wf.writeframes(pcm)
        wav_bytes = buf.getvalue()
    _logger.info("[语音/MiniMax] 合成成功 %d bytes model=%s voice=%s speed=%.2f emo=%s",
                 len(wav_bytes), model, voice_id, mm_speed, mm_emo or "auto")
    return wav_bytes, ""
