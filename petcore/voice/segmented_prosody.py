# -*- coding: utf-8 -*-
"""segmented_prosody.py — 多段渐变朗诵切片规划与 WAV 拼接（纯逻辑零 Qt）。

解决「日常闲聊 → 诗词/抒情慢读 → 收尾闲聊」切换生硬、无自然情绪递进问题。
"""
from __future__ import annotations

import io
import random
import re
import wave

import numpy as np

from petcore.voice.breath_mixer import (
    _apply_cosine_fades,
    _default_breath_dir,
    _load_breath_bank,
    _pick_non_repeating,
    _resample_linear,
)

_MIN_SPLIT_CHARS = 25
_BOUNDARY_FADE_MS = 15.0
_BREATH_LEAD_MS = 70.0
_BREATH_REL_DB = -20.0

_FISH_TAG_RE = re.compile(r"\[[a-zA-Z][a-zA-Z0-9 _-]{0,28}\]|</?whisper>")
_EFF_CHAR_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")
_CLAUSE_SPLIT_RE = re.compile(r"[^，。！？；、\n]+")
_SENTENCE_SPLIT_RE = re.compile(r"[^。！？\n]+[。！？\n]*")
_BOOK_TITLE_RE = re.compile(r"《[^》]{1,24}》")
_RECITATION_CUE_RE = re.compile(
    r"(?:给你|为你|帮你|来|再)?(?:念|读|背|朗诵|吟诵|诵读)"
    r"|这首|那首|这几句|那几句|诗词|古诗|古词|诗歌|散文|歌词|名句|绝句|律诗"
)
_QUOTED_BLOCK_RE = re.compile(
    r"(?:「([^」]{10,})」|『([^』]{10,})』|“([^”]{10,})”)"
)
_COLLOQUIAL_END_RE = re.compile(r"[吗呢呀啊吧嘛哈哦咯啦哒][。！？…~]*$")
_CHAT_OUTRO_RE = re.compile(
    r"这首|那首|这句|那句|是不是|怎么样|喜欢|好听|觉得|写得|意境|听完|感觉|不错|真美|好美"
    r"|[吗呢呀啊吧嘛哈哦咯啦哒](?:[，。！？…~\s]|$)|你[觉喜听看想]"
)


def _effective_len(text: str) -> int:
    """统计去除行内标签与标点后的有效字数。"""
    plain = _FISH_TAG_RE.sub("", text or "")
    return len(_EFF_CHAR_RE.findall(plain))


def _is_poetry_block(text: str) -> bool:
    """判断文本块是否为古诗词/对仗句。"""
    s = (text or "").strip()
    if _effective_len(s) < 10:
        return False
    clauses = [c.strip() for c in _CLAUSE_SPLIT_RE.findall(s) if _effective_len(c) > 0]
    lens = [_effective_len(c) for c in clauses]
    if len(lens) < 2:
        return False

    # 排除纯顿号罗列（如购物清单：苹果、香蕉和橘子）
    if "、" in s and not re.search(r"[，。；]", s):
        return False

    colloq_hits = sum(1 for c in clauses if _COLLOQUIAL_END_RE.search(c))
    if colloq_hits >= max(1, len(clauses) // 2):
        return False

    if len(lens) == 2:
        return 5 <= lens[0] <= 7 and lens[0] == lens[1]

    short_ratio = sum(1 for n in lens if 3 <= n <= 7) / float(len(lens))
    avg_len = sum(lens) / float(len(lens))
    sym_pairs = sum(1 for a, b in zip(lens, lens[1:]) if 4 <= a <= 7 and a == b)
    classic_cnt = sum(1 for n in lens if n in (4, 5, 7))
    if short_ratio >= 0.75 and avg_len <= 7.2:
        return sym_pairs >= 1 or (len(lens) >= 4 and classic_cnt >= 2)
    return False


def _has_recitation_cue(intro: str) -> bool:
    """判断引入语是否包含朗诵/诗词/抒情提示词或书名号。"""
    s = (intro or "").strip()
    if not s:
        return False
    return bool(_BOOK_TITLE_RE.search(s) or _RECITATION_CUE_RE.search(s))


def _is_chat_outro_sentence(sentence: str) -> bool:
    """判断末尾单句是否为收尾闲聊句而非诗词正文。"""
    s = sentence.strip()
    if not s:
        return False
    if _is_poetry_block(s):
        return False
    if _CHAT_OUTRO_RE.search(s):
        return True
    clauses = [c.strip() for c in _CLAUSE_SPLIT_RE.findall(s) if _effective_len(c) > 0]
    return any(_effective_len(c) >= 9 for c in clauses)


def _peel_outro(rest: str) -> tuple[str, str]:
    """从正文+收尾混合段末尾剥离收尾闲聊句。"""
    sents = [m.group(0) for m in _SENTENCE_SPLIT_RE.finditer(rest) if m.group(0).strip()]
    if len(sents) < 2:
        return rest.strip(), ""

    outro_parts: list[str] = []
    while len(sents) >= 2 and _is_chat_outro_sentence(sents[-1]):
        candidate_body = "".join(sents[:-1]).strip()
        if _effective_len(candidate_body) < 10:
            break
        outro_parts.insert(0, sents.pop())

    body = "".join(sents).strip()
    outro = "".join(outro_parts).strip()
    return body, outro


def _split_quoted(raw: str) -> tuple[str, str, str, str] | None:
    """尝试按引号内朗诵正文拆分 (intro, body, outro, style)。"""
    for m in _QUOTED_BLOCK_RE.finditer(raw):
        inner = (m.group(1) or m.group(2) or m.group(3) or "").strip()
        intro = raw[: m.start()].strip()
        outro = raw[m.end() :].strip()
        if not intro and not outro:
            continue
        is_poem = _is_poetry_block(inner)
        if is_poem:
            return intro, inner, outro, "poetry"
        if _has_recitation_cue(intro) and _effective_len(inner) >= 12:
            clauses = [c for c in _CLAUSE_SPLIT_RE.findall(inner) if _effective_len(c) > 0]
            if len(clauses) >= 2:
                return intro, inner, outro, "lyric"
    return None


def _split_colon(raw: str) -> tuple[str, str, str, str] | None:
    """尝试按引入冒号（：/:）拆分 (intro, body, outro, style)。"""
    m = re.search(r"[：:]", raw)
    if not m:
        return None
    intro = raw[: m.end()].strip()
    rest = raw[m.end() :].strip()
    if _effective_len(intro) < 2 or _effective_len(rest) < 10:
        return None
    body, outro = _peel_outro(rest)
    if _is_poetry_block(body):
        return intro, body, outro, "poetry"
    if _has_recitation_cue(intro) and _effective_len(body) >= 12:
        clauses = [c for c in _CLAUSE_SPLIT_RE.findall(body) if _effective_len(c) > 0]
        if len(clauses) >= 2:
            return intro, body, outro, "lyric"
    return None


def _split_newlines(raw: str) -> tuple[str, str, str, str] | None:
    """尝试按换行分段识别夹在闲聊中的诗词段落。"""
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    if len(lines) < 2:
        return None

    # 寻找最长连续诗词行区间
    best_span: tuple[int, int] | None = None
    for i in range(len(lines)):
        for j in range(i + 1, len(lines) + 1):
            if i == 0 and j == len(lines):
                continue
            cand = "\n".join(lines[i:j])
            if _is_poetry_block(cand):
                if best_span is None or (j - i) > (best_span[1] - best_span[0]):
                    best_span = (i, j)
    if best_span is None:
        return None
    i, j = best_span
    intro = "\n".join(lines[:i]).strip()
    body = "\n".join(lines[i:j]).strip()
    outro = "\n".join(lines[j:]).strip()
    if not intro and not outro:
        return None
    return intro, body, outro, "poetry"


def plan_prosody_segments(
    text: str,
    *,
    base_emotion: str = "",
    base_speed: float | None = None,
) -> list[dict]:
    """将含「日常闲聊 + 诗词/抒情正文」的文本规划为多段渐变朗诵切片。

    普通日常聊天或总有效字数 < 25 字时直接返回单段列表（零额外开销）。
    """
    raw = str(text or "").strip()
    eff_speed = (
        float(base_speed)
        if (base_speed is not None and float(base_speed) > 0)
        else 1.0
    )
    single = [
        {
            "text": raw,
            "style": "chat",
            "emotion": base_emotion,
            "speed": round(eff_speed, 3),
            "pause_before_ms": 0,
            "insert_breath": False,
        }
    ]
    if not raw or _effective_len(raw) < _MIN_SPLIT_CHARS:
        return single

    parsed = _split_quoted(raw) or _split_colon(raw) or _split_newlines(raw)
    if parsed is None:
        return single

    intro, body, outro, body_style = parsed
    if not body or (not intro and not outro):
        return single

    plan: list[dict] = []
    if intro:
        plan.append(
            {
                "text": intro,
                "style": "chat",
                "emotion": base_emotion or "happy",
                "speed": round(eff_speed * 1.0, 3),
                "pause_before_ms": 0,
                "insert_breath": False,
            }
        )

    plan.append(
        {
            "text": body,
            "style": body_style,
            "emotion": "gentle",
            "speed": round(max(0.75, min(1.0, eff_speed * 0.88)), 3),
            "pause_before_ms": 480 if intro else 0,
            "insert_breath": bool(intro),
        }
    )

    if outro:
        plan.append(
            {
                "text": outro,
                "style": "chat",
                "emotion": base_emotion or "gentle",
                "speed": round(eff_speed * 0.98, 3),
                "pause_before_ms": 360,
                "insert_breath": False,
            }
        )

    return plan


def _decode_wav_mono(wav_bytes: bytes) -> tuple[np.ndarray, int] | None:
    """解码 16-bit PCM WAV 为单声道 float32 数组与采样率。"""
    if not isinstance(wav_bytes, (bytes, bytearray)) or len(wav_bytes) < 44:
        return None
    try:
        with wave.open(io.BytesIO(bytes(wav_bytes)), "rb") as wf:
            ch = wf.getnchannels()
            sw = wf.getsampwidth()
            sr = wf.getframerate()
            nframes = wf.getnframes()
            raw = wf.readframes(nframes)
        if sw != 2 or ch not in (1, 2) or sr < 8000 or nframes <= 0 or not raw:
            return None
        usable = len(raw) - (len(raw) % (ch * 2))
        if usable <= 0:
            return None
        pcm = np.frombuffer(raw[:usable], dtype="<i2").astype(np.float32) / 32768.0
        mono = pcm.reshape(-1, 2).mean(axis=1).astype(np.float32) if ch == 2 else pcm
        return mono, int(sr)
    except Exception:
        return None


def _encode_wav_mono(audio: np.ndarray, sr: int) -> bytes:
    """将单声道 float32 数组编码为 16-bit PCM WAV 字节。"""
    clipped = np.clip(audio, -1.0, 1.0)
    pcm_i16 = np.rint(clipped * 32767.0).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sr))
        wf.writeframes(pcm_i16.tobytes())
    return buf.getvalue()


def _build_pause_with_breath(
    pause_ms: int,
    target_sr: int,
    *,
    insert_breath: bool,
    speech_rms: float,
    bank: list[tuple[str, np.ndarray, int]],
    dir_key: str,
    last_name: str,
) -> tuple[np.ndarray, str]:
    """生成过渡静音段，按需在段尾（开口前 70ms）以 -20dB 混入真实换气声。"""
    n_sil = max(0, int(round(target_sr * (max(0, int(pause_ms)) / 1000.0))))
    sil = np.zeros(n_sil, dtype=np.float32)
    if not insert_breath or not bank or n_sil < 32 or speech_rms < 1e-4:
        return sil, last_name

    name, raw_b, src_sr = _pick_non_repeating(bank, dir_key, last_name, random)
    b = _resample_linear(raw_b, src_sr, target_sr)
    lead_samples = int(round(target_sr * (_BREATH_LEAD_MS / 1000.0)))
    max_len = max(16, n_sil - lead_samples)
    if b.size > max_len:
        b = b[:max_len]
    b = _apply_cosine_fades(b, target_sr, _BOUNDARY_FADE_MS)
    b_rms = float(np.sqrt(np.mean(b * b, dtype=np.float64)))
    if b_rms < 1e-7:
        return sil, name

    target_rms = speech_rms * float(10.0 ** (_BREATH_REL_DB / 20.0))
    b = (b * (target_rms / b_rms)).astype(np.float32)

    end_pos = min(n_sil, max(b.size, n_sil - lead_samples))
    start_pos = max(0, end_pos - b.size)
    b = b[: end_pos - start_pos]
    if b.size > 0:
        sil[start_pos:end_pos] += b
    return sil, name


def concat_prosody_wavs(
    segments_wav: list[tuple[bytes, int, bool]],
    *,
    breath_dir: str = "",
) -> bytes:
    """拼接多段 WAV：统一采样率/单声道 16-bit PCM、插入过渡静音与真实换气、15ms 余弦淡入淡出。"""
    if not segments_wav:
        return b""

    decoded: list[tuple[np.ndarray, int, bool]] = []
    target_sr: int | None = None
    for wav_bytes, pause_ms, want_breath in segments_wav:
        res = _decode_wav_mono(wav_bytes)
        if res is None:
            continue
        mono, sr = res
        if target_sr is None:
            target_sr = sr
        elif sr != target_sr:
            mono = _resample_linear(mono, sr, target_sr)
        mono = _apply_cosine_fades(mono, target_sr, _BOUNDARY_FADE_MS)
        decoded.append((mono, int(pause_ms or 0), bool(want_breath)))

    if not decoded or target_sr is None:
        return b""

    all_speech = np.concatenate([item[0] for item in decoded])
    speech_rms = float(np.sqrt(np.mean(all_speech * all_speech, dtype=np.float64)))

    need_breath = any(want for _, _, want in decoded[1:])
    dir_key = breath_dir or _default_breath_dir()
    bank = _load_breath_bank(dir_key) if need_breath else []
    last_name = ""

    pieces: list[np.ndarray] = []
    for idx, (sig, pause_ms, want_breath) in enumerate(decoded):
        if idx > 0 and pause_ms > 0:
            sil, last_name = _build_pause_with_breath(
                pause_ms,
                target_sr,
                insert_breath=want_breath,
                speech_rms=speech_rms,
                bank=bank,
                dir_key=dir_key,
                last_name=last_name,
            )
            if sil.size > 0:
                pieces.append(sil)
        pieces.append(sig)

    merged = np.concatenate(pieces) if len(pieces) > 1 else pieces[0]
    return _encode_wav_mono(merged, target_sr)


__all__ = ["concat_prosody_wavs", "plan_prosody_segments"]
