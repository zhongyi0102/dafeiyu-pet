# -*- coding: utf-8 -*-
"""_gptsovits_ref_cache.py — GPT-SoVITS 多情绪参考特征内存预缓存辅助模块。"""
import os
import threading
import time

_REF_CACHE_LOCK = threading.Lock()
_REF_CACHE = {}
_REF_CACHE_STATS = {"hits": 0, "misses": 0, "encodes": 0}
_REF_KEYS = (
    "ref_audio_path", "prompt_semantic", "refer_spec", "raw_audio", "raw_sr",
    "prompt_text", "prompt_lang", "phones", "bert_features", "norm_text",
    "aux_ref_audio_paths",
)
_PROMPT_TEXT_SPLITS = "，。？！,.?!~:：—…"


def _normalize_prompt_text(text, prompt_lang="zh"):
    s = str(text or "").strip("\n")
    if s and s[-1] not in _PROMPT_TEXT_SPLITS:
        s += "。" if prompt_lang != "en" else "."
    return s


def _ref_cache_key(ref_path, prompt_text="", prompt_lang="zh"):
    if not ref_path:
        return None
    try:
        p = os.path.normcase(os.path.abspath(ref_path))
    except Exception:
        p = str(ref_path)
    return (p, str(prompt_lang or "zh"), str(prompt_text or ""))


def ref_cache_size():
    with _REF_CACHE_LOCK:
        return len(_REF_CACHE)


def _ref_cache_get(key):
    with _REF_CACHE_LOCK:
        snap = _REF_CACHE.get(key)
        if not isinstance(snap, dict):
            return None
        return {k: list(v) if isinstance(v, list) else v for k, v in snap.items()}


def _ref_cache_reset():
    with _REF_CACHE_LOCK:
        _REF_CACHE.clear()
        _REF_CACHE_STATS.update({"hits": 0, "misses": 0, "encodes": 0})


def _ref_cache_snapshot(tts):
    pc = getattr(tts, "prompt_cache", None)
    if not isinstance(pc, dict):
        return None
    return {k: list(pc.get(k)) if isinstance(pc.get(k), list) else pc.get(k) for k in _REF_KEYS}


def _apply_ref_cache_with_text(tts, snap, prompt_text, prompt_lang="zh"):
    pc = getattr(tts, "prompt_cache", None)
    if not isinstance(pc, dict) or not isinstance(snap, dict):
        return False
    for k in _REF_KEYS:
        if k in snap:
            pc[k] = list(snap[k]) if isinstance(snap[k], list) else snap[k]
    if prompt_text and not pc.get("prompt_text"):
        pc["prompt_text"] = _normalize_prompt_text(prompt_text, prompt_lang)
        pc["prompt_lang"] = prompt_lang
    return True


def prewarm_one_ref(tts, ref_wav, ref_txt, run_lock, log_fn):
    key = _ref_cache_key(ref_wav, ref_txt, "zh")
    if key is None or not os.path.exists(ref_wav) or not callable(getattr(tts, "set_ref_audio", None)):
        return False
    with _REF_CACHE_LOCK:
        if key in _REF_CACHE:
            return False
    with run_lock:
        try:
            tts.set_ref_audio(ref_wav)
        except Exception as ex:
            log_fn("参考特征预热跳过 %s: %s" % (os.path.basename(ref_wav), ex))
            return False
        snap = _ref_cache_snapshot(tts)
    if not snap:
        return False
    snap["prompt_text"] = _normalize_prompt_text(ref_txt, "zh") if ref_txt else ""
    snap["prompt_lang"] = "zh"
    tc = getattr(tts, "text_preprocessor", None)
    if ref_txt and callable(getattr(tc, "segment_and_extract_feature_for_text", None)):
        try:
            ver = getattr(getattr(tts, "configs", None), "version", "v2Pro")
            ph, bf, nt = tc.segment_and_extract_feature_for_text(snap["prompt_text"], "zh", ver)
            snap.update({"phones": ph, "bert_features": bf, "norm_text": nt})
        except Exception:
            pass
    with _REF_CACHE_LOCK:
        _REF_CACHE[key] = snap
        _REF_CACHE_STATS["encodes"] += 1
    return True


def warm_emotion_refs(tts, emotion_dir, emotion_refs, run_lock, log_fn, only_missing=True):
    if str(os.environ.get("DFY_PREWARM_REFS", "1")).strip() == "0":
        return 0
    if tts is None or not callable(getattr(tts, "set_ref_audio", None)):
        log_fn("情绪参考预热跳过：无模型或引擎不支持 set_ref_audio")
        return 0
    combos = list(dict.fromkeys(
        (os.path.join(emotion_dir, it[0]), str(it[1] or ""))
        for it in emotion_refs.values()
        if isinstance(it, (list, tuple)) and len(it) >= 2
    ))
    t0, n = time.time(), 0
    for p, txt in combos:
        if not (only_missing and _ref_cache_key(p, txt, "zh") in _REF_CACHE):
            n += 1 if prewarm_one_ref(tts, p, txt, run_lock, log_fn) else 0
    if n > 0:
        log_fn("情绪参考特征预热完成：%d 条（%.2f 秒），缓存 %d 条" % (n, time.time() - t0, ref_cache_size()))
    return n
