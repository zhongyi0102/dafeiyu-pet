# -*- coding: utf-8 -*-
"""voice_call_helpers.py — 语音通话轮询同步、静默截屏与配置兜底辅助。"""
from __future__ import annotations

import logging
import os
import tempfile
import time

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication

from petcore.consts import log


def capture_call_screen_jpeg(max_side: int = 1024) -> str:
    """看屏通话静默截屏并缩放到 <=max_side 的 JPEG（DFY_TEST_MODE=1 时安全空返回）。"""
    if os.environ.get("DFY_TEST_MODE") == "1":
        return ""
    try:
        scr = QGuiApplication.primaryScreen()
        if scr is None:
            return ""
        pix = scr.grabWindow(0)
        if pix.isNull():
            return ""
        if max(pix.width(), pix.height()) > max_side:
            pix = pix.scaled(
                max_side, max_side,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        path = os.path.join(
            tempfile.gettempdir(),
            "dfy_call_screen_%d.jpg" % int(time.time() * 1000),
        )
        return path if pix.save(path, "JPEG", 82) else ""
    except Exception as ex:
        log("[语音通话] 静默截屏失败: %s" % ex, logging.WARNING)
        return ""


def ensure_call_voice_cfg(win) -> None:
    """进入通话模式前确保语音总开关、语音回复与自动播报均已开启。"""
    try:
        vcfg = win.pet.voice_cfg()
        patch = {k: True for k in ("enabled", "chat_voice_reply", "chat_voice_autoplay")
                 if not vcfg.get(k)}
        if patch and hasattr(win.pet, "save_voice_cfg"):
            win.pet.save_voice_cfg(patch)
            if hasattr(win, "sync_voice_ui"):
                win.sync_voice_ui()
    except Exception:
        pass


def detect_offline_fallback(win) -> bool:
    """检测最近一轮 TTS 是否已由 Fish 自动回退到本地 yin1（李诗雅）。"""
    pet = getattr(win, "pet", None)
    for obj in (getattr(pet, "_voice_coordinator", None), getattr(pet, "_voice_player", None)):
        if obj is not None and getattr(obj, "last_fallback_engine", "") == "yin1":
            return True
    return False


def poll_call_state(win, eng, panel, overlay) -> None:
    """周期同步播放态、翻唱软暂停收麦态与离线本地音色温和提示。"""
    pet = getattr(win, "pet", None)
    p = getattr(pet, "_voice_player", None)
    vc = getattr(pet, "_voice_coordinator", None)
    playing = bool(
        (p is not None and callable(getattr(p, "is_playing", None)) and p.is_playing())
        or (vc is not None and callable(getattr(vc, "is_live_playing", None)) and vc.is_live_playing())
    )
    singing = bool(getattr(win, "_cover_session_id", None))
    eng.sync_playback_state(busy=bool(getattr(win, "busy", False)), playing=playing, singing=singing)
    fb = detect_offline_fallback(win)
    if panel is not None and hasattr(panel, "set_offline_fallback"):
        panel.set_offline_fallback(fb)
    if overlay is not None and hasattr(overlay, "set_subtitle"):
        prev = getattr(overlay, "_last_offline_fb", False)
        if fb != prev:
            overlay._last_offline_fb = fb
            if fb:
                overlay.set_subtitle("离线本地李诗雅")
            elif "离线本地李诗雅" in str(getattr(overlay, "_sub", "")):
                overlay.set_subtitle("随时说话或插嘴打断")
