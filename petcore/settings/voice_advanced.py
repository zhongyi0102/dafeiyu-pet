# -*- coding: utf-8 -*-
"""petcore.settings.voice_advanced — 语音设置页「安全与唤醒（本地离线）」分区。

设计约束：
- 顶层零 Qt 依赖，`format_voice_security_status` 可在无 Qt 环境下单测。
- `SpeakerVoiceprintLock`、`default_kws_model_dir`、`sounddevice` 均延迟导入，缺失时优雅降级。
"""

from __future__ import annotations

import logging
import os
import threading
from typing import Any

from petcore import ui_style

_log = logging.getLogger(__name__)

_ENROLL_SAMPLE_RATE = 16000
_ENROLL_DURATION_SEC = 3.0


def format_voice_security_status(app_dir: str) -> dict[str, Any]:
    """查询主人声纹录入状态与离线唤醒词模型目录就绪状态（纯逻辑，无 Qt 依赖）。

    返回:
        {"enrolled": bool, "kws_ready": bool, "status_text": str}
    """
    enrolled = False
    try:
        from petcore.voice.speaker_verify import SpeakerVoiceprintLock

        lock = SpeakerVoiceprintLock(app_dir=str(app_dir or ""))
        enrolled = bool(lock.has_voiceprint())
    except Exception as exc:
        _log.debug("[语音安全] 检查声纹状态失败: %s", exc)

    kws_ready = False
    try:
        from petcore.voice.wake_word import default_kws_model_dir

        kws_dir = default_kws_model_dir()
        kws_ready = bool(kws_dir and os.path.isdir(kws_dir))
    except Exception as exc:
        _log.debug("[语音安全] 检查 KWS 模型目录失败: %s", exc)

    vp_part = "声纹：已录入主人声纹" if enrolled else "声纹：未录入"
    kws_part = "唤醒模型：已就绪 (kws-zh)" if kws_ready else "唤醒模型：未安装 (缺少 kws-zh)"
    return {
        "enrolled": enrolled,
        "kws_ready": kws_ready,
        "status_text": f"{vp_part} · {kws_part}",
    }


def _resolve_app_dir(page: Any) -> str:
    runtime = getattr(page, "_settings_runtime", {}) or {}
    return str(runtime.get("APP_DIR") or os.environ.get("DFY_APP_DIR") or "")


def _schedule_ui(page: Any, fn: Any) -> None:
    """将后台线程回调切回 Qt 主线程执行。"""
    runtime = getattr(page, "_settings_runtime", {}) or {}
    qtimer = runtime.get("QTimer")
    if qtimer is None:
        try:
            from PySide6.QtCore import QTimer as qtimer
        except Exception:
            qtimer = None
    if qtimer is not None:
        try:
            qtimer.singleShot(0, page, fn)
            return
        except Exception:
            try:
                qtimer.singleShot(0, fn)
                return
            except Exception:
                pass
    fn()


def _refresh_security_status(page: Any, app_dir: str, extra_msg: str = "") -> dict[str, Any]:
    """刷新状态标签文本。"""
    info = format_voice_security_status(app_dir)
    text = info["status_text"]
    if extra_msg:
        text = f"{extra_msg}｜{text}"
    label = getattr(page, "_voice_sec_status", None)
    if label is not None:
        label.setText(text)
    return info


def _on_enroll_voiceprint(page: Any, app_dir: str) -> None:
    """后台录音 3 秒（16kHz PCM16）并注册主人声纹。"""
    if os.environ.get("DFY_TEST_MODE") == "1":
        _refresh_security_status(page, app_dir, "测试模式下跳过声纹录音")
        return

    btn = getattr(page, "_voice_enroll_btn", None)
    clear_btn = getattr(page, "_voice_clear_vp_btn", None)
    if btn is not None:
        btn.setEnabled(False)
    if clear_btn is not None:
        clear_btn.setEnabled(False)
    status_lab = getattr(page, "_voice_sec_status", None)
    if status_lab is not None:
        status_lab.setText("🎙 正在录音（3秒），请自然说一句话…")

    def _work() -> None:
        ok = False
        msg = ""
        try:
            import sounddevice as sd
            from petcore.voice.speaker_verify import SpeakerVoiceprintLock

            frames = int(_ENROLL_SAMPLE_RATE * _ENROLL_DURATION_SEC)
            rec = sd.rec(frames, samplerate=_ENROLL_SAMPLE_RATE, channels=1, dtype="int16")
            sd.wait()
            lock = SpeakerVoiceprintLock(app_dir=app_dir)
            lock.enroll_pcm16(rec.tobytes(), sample_rate=_ENROLL_SAMPLE_RATE)
            ok = True
            msg = "✓ 主人声纹已录入"
        except Exception as exc:
            _log.warning("[语音安全] 录入声纹失败: %s", exc)
            msg = f"✗ 录入失败：{exc}"

        def _done() -> None:
            if btn is not None:
                btn.setEnabled(True)
            if clear_btn is not None:
                clear_btn.setEnabled(True)
            _refresh_security_status(page, app_dir, msg)
            if ok and hasattr(page, "_setting_feedback"):
                page._setting_feedback(True)

        _schedule_ui(page, _done)

    threading.Thread(target=_work, daemon=True, name="voiceprint-enroll").start()


def _on_clear_voiceprint(page: Any, app_dir: str) -> None:
    """清除已录入的主人声纹并刷新状态。"""
    try:
        from petcore.voice.speaker_verify import SpeakerVoiceprintLock

        ok = SpeakerVoiceprintLock(app_dir=app_dir).clear_voiceprint()
        msg = "已清除主人声纹" if ok else "清除声纹失败，请重试"
    except Exception as exc:
        _log.warning("[语音安全] 清除声纹失败: %s", exc)
        msg = f"清除失败：{exc}"
    _refresh_security_status(page, app_dir, msg)


def _add_hint(page: Any, lay: Any, text: str) -> None:
    if hasattr(page, "_sub_hint"):
        lay.addWidget(page._sub_hint(text))
        return
    runtime = getattr(page, "_settings_runtime", {}) or {}
    lab = runtime["QLabel"](text)
    lab.setWordWrap(True)
    lab.setStyleSheet(ui_style.hint_qss(22))
    lay.addWidget(lab)


def build_voice_advanced_section(page: Any, lay: Any) -> None:
    """在语音设置页构建「安全与唤醒（本地离线）」卡片分区。"""
    R = page._settings_runtime
    cfg = page.app.voice_cfg() if hasattr(page, "app") and hasattr(page.app, "voice_cfg") else {}
    app_dir = _resolve_app_dir(page)

    card = page._card(lay, "安全与唤醒（本地离线）") if hasattr(page, "_card") else lay

    page._voice_wake_word = R["QCheckBox"]("离线唤醒词「大肥鱼」（待机轻声呼叫接通）")
    page._voice_wake_word.setChecked(bool(cfg.get("wake_word_enabled", False)))
    page._voice_wake_word.setStyleSheet("margin-left:22px;margin-top:4px;")
    page._voice_wake_word.toggled.connect(
        lambda checked: page._set_voice({"wake_word_enabled": bool(checked)})
    )
    card.addWidget(page._voice_wake_word)
    _add_hint(page, card, "完全本地离线识别，免打扰、通话、翻唱及全屏会议期间自动暂停监听。")

    page._voice_speaker_lock = R["QCheckBox"]("主人声纹锁定（仅响应已录入的主人声音）")
    page._voice_speaker_lock.setChecked(bool(cfg.get("speaker_lock_enabled", False)))
    page._voice_speaker_lock.setStyleSheet("margin-left:22px;margin-top:4px;")
    page._voice_speaker_lock.toggled.connect(
        lambda checked: page._set_voice({"speaker_lock_enabled": bool(checked)})
    )
    card.addWidget(page._voice_speaker_lock)
    _add_hint(page, card, "防止旁人或电视声音误触发；未录入声纹时默认放行，录入后生效。")

    brow = R["QHBoxLayout"]()
    brow.setContentsMargins(22, 4, 0, 0)
    page._voice_enroll_btn = R["QPushButton"]("🎙 录入声纹 (3秒)")
    page._voice_enroll_btn.setToolTip("录制 3 秒 16kHz 语音并提取本地主人声纹特征")
    page._voice_enroll_btn.clicked.connect(lambda: _on_enroll_voiceprint(page, app_dir))
    brow.addWidget(page._voice_enroll_btn)

    page._voice_clear_vp_btn = R["QPushButton"]("清除声纹")
    page._voice_clear_vp_btn.setToolTip("删除已保存的主人声纹文件")
    page._voice_clear_vp_btn.clicked.connect(lambda: _on_clear_voiceprint(page, app_dir))
    brow.addWidget(page._voice_clear_vp_btn)
    brow.addStretch(1)
    card.addLayout(brow)

    page._voice_sec_status = R["QLabel"]("")
    page._voice_sec_status.setWordWrap(True)
    page._voice_sec_status.setStyleSheet(ui_style.hint_qss(22))
    card.addWidget(page._voice_sec_status)
    _refresh_security_status(page, app_dir)
