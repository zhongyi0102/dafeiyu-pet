# -*- coding: utf-8 -*-
"""voice_call_helpers.py — 语音通话轮询同步、静默截屏与配置兜底辅助。"""
from __future__ import annotations

import logging
import os
import tempfile
import time

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPainter
from PySide6.QtWidgets import QSizePolicy, QWidget

from petcore.consts import log

CALL_SCREEN_HUD_HINT = (
    "[如需指出屏幕上的具体按钮、区域或报错，可在句尾附加可选高亮标记 "
    "[HUD:x1,y1,x2,y2,简短标签]（坐标为0-1000归一化值，仅在需要指路时使用）]"
)


def build_call_turn_hint(
    emotion_hint: str,
    style_hint: str,
    *,
    screen_on: bool = False,
    partner_hint: str = "",
) -> str:
    """组装本轮用户侧通话提示（绝不污染 system 前缀缓存）；看屏开启时附加 1 行 HUD 坐标提示。"""
    parts = [p.strip() for p in (emotion_hint, style_hint, partner_hint) if (p or "").strip()]
    if screen_on:
        parts.append(CALL_SCREEN_HUD_HINT)
    return " ".join(parts)


def show_screen_hud_regions(win, regions, duration_ms: int = 3500) -> bool:
    """懒创建并显示屏幕高亮 HUD（DFY_TEST_MODE=1 时安全不弹窗），并同步计算桌宠指物朝向。"""
    if not regions:
        return False
    _sync_pet_hud_reaction(win, regions[0])
    try:
        hud = getattr(win, "_screen_hud", None)
        if hud is None:
            if os.environ.get("DFY_TEST_MODE") == "1" and QGuiApplication.instance() is None:
                return False
            from petcore.vision.screen_hud import ScreenHighlightHud
            hud = ScreenHighlightHud()
            win._screen_hud = hud
        return bool(hud.show_regions(regions, duration_ms=duration_ms))
    except Exception as ex:
        log("[看屏HUD] 显示高亮失败: %s" % ex, logging.WARNING)
        return False


def _sync_pet_hud_reaction(win, target_region) -> None:
    """根据 HUD 目标区域同步触发桌宠转头/小跳朝向联动（纯计算兜底，绝不阻塞主流程）。"""
    try:
        if not isinstance(target_region, dict):
            return
        pet = getattr(win, "pet", None)
        pet_win = getattr(pet, "pet_win", None) or getattr(pet, "win", None) or pet
        geo_fn = getattr(pet_win, "geometry", None)
        if not callable(geo_fn):
            return
        geo = geo_fn()
        pet_rect = (geo.x(), geo.y(), geo.width(), geo.height())
        scr = QGuiApplication.primaryScreen()
        sw, sh = (scr.geometry().width(), scr.geometry().height()) if scr is not None else (1920, 1080)
        from petcore.vision.point_and_talk import compute_pet_look_reaction
        reaction = compute_pet_look_reaction(pet_rect, target_region, (sw, sh))
        win._last_hud_pet_reaction = reaction
        apply_fn = getattr(pet_win, "apply_look_reaction", None) or getattr(pet, "apply_look_reaction", None)
        if callable(apply_fn):
            apply_fn(reaction)
    except Exception:
        pass


def resolve_asr_backend(owner) -> str:
    """从 win.pet.voice_cfg() 读取 asr_backend，非法值回退为 'sensevoice'。"""
    try:
        pet = getattr(owner, "pet", None)
        vcfg = pet.voice_cfg() if (pet is not None and callable(getattr(pet, "voice_cfg", None))) else {}
        bk = str((vcfg or {}).get("asr_backend") or "sensevoice").strip().lower()
        return bk if bk in ("sensevoice", "paraformer") else "sensevoice"
    except Exception:
        return "sensevoice"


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


def make_speaker_aec(sample_rate: int = 16000):
    """安全构造扬声器参考回声消除器（失败返回 None，零副作用）。"""
    try:
        from petcore.voice.speaker_aec import SpeakerReferenceAEC
        return SpeakerReferenceAEC(sample_rate=sample_rate)
    except Exception:
        return None


def bind_call_aec_observer(win, observer) -> None:
    """将通话 AEC 参考回调注册/注销到统一 LiveAudioPlayer 输出总线。"""
    pet = getattr(win, "pet", None)
    for owner in (getattr(pet, "_voice_player", None), getattr(pet, "_voice_coordinator", None)):
        getter = getattr(owner, "_get_live_player", None)
        if callable(getter):
            try:
                lp = getter()
                if lp is not None and hasattr(lp, "set_pcm_observer"):
                    lp.set_pcm_observer(observer)
                    return
            except Exception:
                pass


def detect_offline_fallback(win) -> bool:
    """检测最近一轮 TTS 是否已由 Fish 自动回退到本地 yin1（李诗雅）。"""
    pet = getattr(win, "pet", None)
    for obj in (getattr(pet, "_voice_coordinator", None), getattr(pet, "_voice_player", None)):
        if obj is not None and getattr(obj, "last_fallback_engine", "") == "yin1":
            return True
    return False


def get_call_entry_state(win):
    """返回当前共享入口快照（会话/主音色/安静态），委托 entry_sync 统一采集。"""
    try:
        from petcore.app.entry_sync import snapshot_entry_state
        return snapshot_entry_state(getattr(win, "pet", None), win)
    except Exception:
        return None


def resolve_call_fallback_subtitle(win) -> str:
    """解析通话副标题降级提示：优先兼容 Fish->本地 yin1，其次统一入口降级提示。"""
    if detect_offline_fallback(win):
        return "离线本地李诗雅"
    try:
        from petcore.app.entry_sync import sync_entry_voice_notice
        return str(sync_entry_voice_notice(getattr(win, "pet", None), win) or "")
    except Exception:
        return ""


def poll_call_state(win, eng, panel, overlay) -> None:
    """周期同步播放态、翻唱软暂停收麦态与离线本地音色温和提示。"""
    pet = getattr(win, "pet", None)
    p = getattr(pet, "_voice_player", None)
    vc = getattr(pet, "_voice_coordinator", None)
    playing = bool(
        (p is not None and callable(getattr(p, "is_playing", None)) and p.is_playing())
        or (vc is not None and callable(getattr(vc, "is_live_playing", None)) and vc.is_live_playing())
    )
    if vc is not None and callable(getattr(vc, "push_speech_level", None)):
        lvl = float(getattr(eng, "play_level", 0.0) or 0.0)
        if playing and lvl > 0.0:
            try:
                vc.push_speech_level(lvl)
            except Exception:
                pass
    singing = bool(getattr(win, "_cover_session_id", None))
    eng.sync_playback_state(busy=bool(getattr(win, "busy", False)), playing=playing, singing=singing)
    fb = detect_offline_fallback(win)
    if panel is not None and hasattr(panel, "set_offline_fallback"):
        panel.set_offline_fallback(fb)
    if overlay is not None and hasattr(overlay, "set_subtitle"):
        sub = resolve_call_fallback_subtitle(win)
        prev = str(getattr(overlay, "_last_fallback_sub", "") or "")
        if sub != prev:
            overlay._last_fallback_sub = sub
            overlay._last_offline_fb = bool(sub)
            if sub:
                overlay.set_subtitle(sub)
            elif prev and str(getattr(overlay, "_sub", "")) == prev:
                overlay.set_subtitle("随时说话或插嘴打断")


def sync_inserted_voice_autoplay(win, inserted, sing_req) -> None:
    """语音条插入后同步自动播报态：按钮立刻切 ⏸（供用户点暂停）并走进度条。"""
    import os as _os
    if sing_req or inserted is None or _os.environ.get("DFY_TEST_MODE") == "1":
        return
    try:
        vcfg = win.pet.voice_cfg()
        if not (vcfg.get("enabled") and vcfg.get("chat_voice_autoplay", True)):
            return
        in_dnd = getattr(win.pet, "_in_dnd", None)
        if callable(in_dnd) and in_dnd():
            return
        vc = getattr(win.pet, "_voice_coordinator", None)
        p = getattr(win.pet, "_voice_player", None)
        live_now = bool(
            (vc is not None and callable(getattr(vc, "is_live_playing", None)) and vc.is_live_playing())
            or (p is not None and callable(getattr(p, "is_playing", None)) and p.is_playing())
        )
        if live_now and hasattr(inserted, "attach_live_playback"):
            inserted.attach_live_playback()
        elif hasattr(inserted, "_play_voice"):
            # 只要当前没有在播（且后台未能持续出声），无条件用卡片 QMediaPlayer 立刻自动播报并显示 ⏸
            already_played = bool(
                getattr(win, "_last_voice_reused_live", False)
                and vc is not None
                and callable(getattr(vc, "played_ratio", None))
                and vc.played_ratio() >= 0.85
            )
            if not already_played:
                inserted._play_voice()
    except Exception:
        pass


def bubble_voice_coordinator(bubble):
    try:
        owner = bubble
        while owner is not None and not hasattr(owner, "pet"):
            owner = owner.parent()
        pet = getattr(owner, "pet", None) if owner is not None else None
        return getattr(pet, "_voice_coordinator", None) if pet else None
    except Exception:
        return None


def stop_live_bound_card(bubble, player) -> None:
    bubble._live_bound = False
    bubble._playing_now = False
    bubble._paused_now = False
    vc = bubble_voice_coordinator(bubble)
    if vc is not None and hasattr(vc, "barge_in_voice"):
        vc.barge_in_voice(fade_ms=80.0)
    if player is not None:
        player.stop(fade_ms=80.0)
    try:
        if getattr(bubble, "_voice_watch", None):
            bubble._voice_watch.stop()
        bubble.voice_pause_btn.setText("▶")
        bubble.voice_pause_btn.setToolTip("播放")
    except Exception:
        pass


def tick_live_bound_card(bubble, player) -> None:
    vc = bubble_voice_coordinator(bubble)
    active = bool(
        (vc is not None and callable(getattr(vc, "is_live_playing", None)) and vc.is_live_playing())
        or (player is not None and player.is_playing())
    )
    dur = max(0.2, float(getattr(bubble, "_voice_sec", 1.0)))
    ratio = (
        float(vc.played_ratio())
        if (vc is not None and callable(getattr(vc, "played_ratio", None)))
        else float(player.played_ratio())
    )
    try:
        if getattr(bubble, "wave_bar", None) is not None:
            bubble.wave_bar.set_progress(min(1.0, max(0.0, ratio)))
        if getattr(bubble, "voice_time", None) is not None:
            bubble.voice_time.setText(bubble._fmt_pos(ratio * dur, dur))
    except Exception:
        pass
    if not active:
        stop_live_bound_card(bubble, None)
        try:
            bubble.voice_time.setText(bubble._fmt_pos(0, dur))
            if getattr(bubble, "wave_bar", None) is not None:
                bubble.wave_bar.set_progress(0.0)
        except Exception:
            pass


def init_call_trackers(win):
    """初始化本次聊天窗口的通话情绪追踪器与本地纪要记录器。"""
    from petcore.chat.call_companion import CallMoodTracker
    from petcore.chat.call_summary import CallSummaryRecorder
    mood_tracker = CallMoodTracker()
    summary_rec = CallSummaryRecorder()
    win._call_mood_tracker = mood_tracker
    win._call_summary_recorder = summary_rec
    return mood_tracker, summary_rec


def on_call_started(win, panel, overlay, summary_rec) -> str:
    """通话接通时启动纪要记录器，并按当前好感度/时段/情绪设置开场副标题。"""
    if summary_rec is not None and hasattr(summary_rec, "start_call"):
        summary_rec.start_call()
    from petcore.chat.call_partner_sync import (
        build_partner_call_greeting,
        get_affection_tier,
    )
    tier = get_affection_tier(win)
    hour = time.localtime().tm_hour
    is_night = hour >= 22 or hour < 6
    recent_mood = ""
    pet = getattr(win, "pet", None)
    if pet is not None:
        st = getattr(pet, "state", None)
        last_m = st.get("last_call_mood") if isinstance(st, dict) else None
        if not isinstance(last_m, dict):
            last_m = getattr(pet, "_last_call_mood", None)
        if isinstance(last_m, dict):
            recent_mood = str(last_m.get("emotion") or "")
    greeting = build_partner_call_greeting(tier, is_night=is_night, recent_mood=recent_mood)
    if overlay is not None and hasattr(overlay, "set_subtitle"):
        overlay.set_subtitle(greeting)
    if panel is not None and hasattr(panel, "set_subtitle"):
        panel.set_subtitle(greeting)
    return greeting


def on_call_hangup(win, mood_tracker, summary_rec) -> dict:
    """通话挂断时汇总 13C 纪要卡、沉淀情绪并同步回 Partner 体系。"""
    from petcore.chat.call_partner_sync import sync_call_hangup_to_partner
    turns = max(
        int(getattr(mood_tracker, "turns", 0) or 0),
        int(getattr(summary_rec, "turn_count", 0) or 0),
    )
    started_at = getattr(summary_rec, "_started_at", None) if summary_rec is not None else None
    duration_sec = max(0.0, time.time() - float(started_at)) if started_at is not None else 0.0
    if mood_tracker is not None and hasattr(mood_tracker, "on_call_ended"):
        mood_tracker.on_call_ended(win)
    summary_card = ""
    if summary_rec is not None:
        if hasattr(summary_rec, "build_summary_card"):
            summary_card = summary_rec.build_summary_card(min_turns=4)
        if hasattr(summary_rec, "reset"):
            summary_rec.reset()
    try:
        from petcore.chat.call_companion_context import record_call_hangup_milestones
        if turns >= 1:
            record_call_hangup_milestones(win, duration_sec=duration_sec)
    except Exception:
        pass
    return sync_call_hangup_to_partner(
        win, turns=turns, duration_sec=duration_sec, summary_card=summary_card,
    )


def dispatch_call_utterance(win, panel, screen_mem, mood_tracker, text: str, hint: str,
                            style_hint: str, attach_views_fn, fallback_cap_fn) -> None:
    """通话识别句统一派发：记情绪/纪要、挂静默看屏、拼接通话/关系温度/搜索提示并发送。"""
    mood_tracker.record_utterance(text, hint)
    summary_rec = getattr(win, "_call_summary_recorder", None)
    if summary_rec is not None and hasattr(summary_rec, "record_turn"):
        from petcore.chat.call_companion import extract_emotion_label
        screen_win = ""
        if panel is not None and getattr(panel, "screen_enabled", False):
            ov = getattr(win, "call_overlay", None)
            screen_win = str(getattr(ov, "_screen_badge", "") or "")
        summary_rec.record_turn(
            text, "", emotion=extract_emotion_label(hint), screen_window=screen_win,
        )
    if panel is not None:
        panel.set_subtitle("你说：" + text)
    try:
        attach_views_fn(win, panel, text, screen_mem, fallback_cap_fn)
        if hasattr(win, "input"):
            win.input.setPlainText(text)
        from petcore.chat.call_companion import extract_emotion_label
        from petcore.chat.call_companion_context import build_real_partner_turn_context
        from petcore.chat.call_partner_sync import (
            build_partner_turn_hint,
            get_affection_tier,
        )
        screen_on = bool(panel and getattr(panel, "screen_enabled", False))
        turn_no = getattr(mood_tracker, "turns", 0)
        p_hint = build_partner_turn_hint(get_affection_tier(win), turns=turn_no)
        rp_hint = build_real_partner_turn_context(
            win, text, emotion_label=extract_emotion_label(hint),
            screen_on=screen_on, turns=turn_no,
        )
        merged_p_hint = " ".join(x for x in (p_hint, rp_hint) if x)
        base_hint = build_call_turn_hint(
            hint, style_hint, screen_on=screen_on, partner_hint=merged_p_hint,
        )
        from petcore.chat.call_fast_tools import enrich_call_turn_context
        win._pending_voice_emotion_hint = enrich_call_turn_context(win, text, base_hint)
        if hasattr(win, "send_message"):
            if not getattr(win, "busy", False) or hasattr(win, "stop_stream"):
                log("[语音通话] 派发识别句 (%d字, busy=%s)" % (len(text), bool(getattr(win, "busy", False))))
                win.send_message()
    except Exception as ex:
        log("[语音通话] 发送识别句失败: %s" % ex, logging.WARNING)


class _CallSpectrum(QWidget):
    """16 根多状态动态声波条（按通话态实时变色）。"""

    def __init__(self, parent=None, n_bars: int = 16):
        super().__init__(parent)
        self._bars = [0.16] * n_bars
        self._color = QColor("#3b82f6")
        self.setFixedHeight(26)
        self.setMinimumWidth(116)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def set_color(self, hex_color: str) -> None:
        self._color = QColor(hex_color)
        self.update()

    def push_level(self, lvl: float) -> None:
        v = max(0.14, min(1.0, float(lvl)))
        self._bars = self._bars[1:] + [v]
        self.update()

    def paintEvent(self, event) -> None:
        del event
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        n = len(self._bars)
        gap = 3.0
        bw = max(3.0, (w - gap * (n - 1)) / max(1, n))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._color)
        for i, v in enumerate(self._bars):
            bh = max(4.0, v * (h - 4.0))
            x = i * (bw + gap)
            y = (h - bh) / 2.0
            p.drawRoundedRect(QRectF(x, y, bw, bh), bw / 2.0, bw / 2.0)
        p.end()
