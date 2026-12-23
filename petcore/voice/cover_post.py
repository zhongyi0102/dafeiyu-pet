# -*- coding: utf-8 -*-
"""cover_post.py — 翻唱转换后人声增强接线（WORLD 后处理 + RVC 环境默认值，纯逻辑零 Qt）。"""
from __future__ import annotations

import logging
import os

_logger = logging.getLogger("dafeiyu")
_OFF = {"", "0", "off", "false", "no", "none", "disable", "disabled", "skip"}


def configure_cover_env():
    """为翻唱子进程设置保守增强默认值（已有环境变量优先，可覆盖为 0 关闭）。"""
    os.environ.setdefault("DFY_RVC_AUTOTUNE_STRENGTH", "0.2")


def _resolve_preset():
    raw = (os.environ.get("DFY_SINGING_ENHANCE", "balanced") or "").strip().lower()
    if raw in _OFF:
        return ""
    from petcore.voice.singing_enhance import PRESETS
    if raw in ("1", "on", "true", "yes", "auto"):
        raw = "balanced"
    if raw not in PRESETS:
        _logger.warning("[翻唱] 未知 DFY_SINGING_ENHANCE=%s，回退 balanced", raw)
        raw = "balanced"
    return raw


def maybe_enhance_singing(converted, source, out_dir):
    """转换后调用 WORLD 增强；关闭/文件缺失/失败时原样返回 converted 路径。"""
    preset = _resolve_preset()
    if not preset or not converted or not os.path.isfile(converted) or os.path.getsize(converted) < 4096:
        return converted
    if not source or not os.path.isfile(source):
        return converted
    try:
        from petcore.voice.singing_enhance import enhance_singing_vocal
        os.makedirs(out_dir, exist_ok=True)
        enhanced = os.path.join(out_dir, "converted_enhanced.wav")
        res = enhance_singing_vocal(converted, source, enhanced, preset=preset)
        if res.ok and os.path.isfile(enhanced) and os.path.getsize(enhanced) > 4096:
            _logger.info("[翻唱] WORLD 人声增强完成(%s, %.2fs)", preset, res.elapsed_sec)
            return enhanced
        _logger.warning("[翻唱] WORLD 人声增强未生效(%s)，沿用原转换: %s", preset, res.error)
    except Exception as ex:
        _logger.warning("[翻唱] WORLD 人声增强异常，沿用原转换: %s: %s", type(ex).__name__, ex)
    return converted
