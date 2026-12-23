# -*- coding: utf-8 -*-
"""cover_cancel.py — 翻唱任务一键取消与自然语言打断辅助（不触碰翻唱合成算法）。"""
from __future__ import annotations

import logging

_CANCEL_EXACT = frozenset({
    "取消", "停", "停下", "停止", "算了", "别唱", "别唱了",
    "不唱了", "不要唱", "不要唱了", "不用唱", "不用唱了", "不听了",
})
_CANCEL_SUBSTR = (
    "取消翻唱", "停止翻唱", "别翻唱", "不要翻唱",
    "别唱了", "不要唱了", "不用唱了", "算了别唱", "停一下别唱",
)


def is_cover_cancel_text(text: str) -> bool:
    """判断用户输入是否在要求中止当前进行中的翻唱任务。"""
    raw = str(text or "").strip().strip("。！!？?~～，, ")
    if not raw:
        return False
    if raw in _CANCEL_EXACT:
        return True
    return any(k in raw for k in _CANCEL_SUBSTR)


def attach_cancel_button(win, bubble) -> bool:
    """在「🎵 正在翻唱…」黄色状态气泡上挂一个轻量的「✕ 取消」按钮。"""
    if win is None or bubble is None:
        return False
    try:
        if getattr(bubble, "_cover_cancel_btn", None) is not None:
            return True
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QPushButton
        lay = bubble.layout()
        if lay is None:
            return False
        btn = QPushButton("✕ 取消", bubble)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setFixedHeight(22)
        btn.setStyleSheet(
            "QPushButton { background: rgba(180, 60, 40, 0.14); color: #8b2e1d; "
            "border: 1px solid rgba(180, 60, 40, 0.35); border-radius: 10px; "
            "padding: 1px 10px; font-size: 11px; }"
            "QPushButton:hover { background: rgba(180, 60, 40, 0.25); }"
        )
        btn.clicked.connect(lambda: cancel_cover_task(win, notify=True))
        lay.addWidget(btn, 0, Qt.AlignmentFlag.AlignRight)
        bubble._cover_cancel_btn = btn
        return True
    except Exception:
        return False


def cancel_cover_task(win, *, notify: bool = True) -> bool:
    """立即中止当前进行中的翻唱 UI/回调状态（递增代数，忽略旧后台线程回包）。"""
    if win is None or not getattr(win, "_cover_session_id", None):
        return False
    try:
        win._cover_job_gen = int(getattr(win, "_cover_job_gen", 0) or 0) + 1
    except Exception:
        pass
    try:
        ev = getattr(win, "_cover_cancel_event", None)
        if ev is not None:
            ev.set()  # 翻唱线程轮询到后会 taskkill /T /F 结束子进程树
    except Exception:
        pass
    try:
        if hasattr(win, "_close_cover_status"):
            win._close_cover_status()
        else:
            win._cover_session_id = None
    except Exception:
        win._cover_session_id = None
    try:
        win._pending_voice_text = ""
        win._pending_voice_usage = None
        if hasattr(win, "_set_usage_label"):
            win._set_usage_label("")
    except Exception:
        pass
    if notify:
        try:
            if hasattr(win, "_add_notice"):
                win._add_notice("⏹ 已取消本次翻唱。")
        except Exception:
            pass
    try:
        rt = getattr(win, "_chat_runtime", None) or {}
        if callable(rt.get("log")):
            rt["log"]("[翻唱] 用户已手动取消进行中的翻唱任务", logging.INFO)
    except Exception:
        pass
    launch_next_queued_cover(win)
    return True


def launch_next_queued_cover(win) -> bool:
    """若 FIFO 排队中有下一首翻唱任务，自动取出并启动。"""
    hub = getattr(win, "task_hub", None)
    if hub is None or getattr(win, "_cover_session_id", None):
        return False
    nxt = hub.pop_next()
    if not nxt:
        return False
    start_cover_task(
        win,
        str(nxt.get("query") or ""),
        quick=bool(nxt.get("quick", False)),
        force_local=(nxt.get("engine") == "本地"),
    )
    return True


def maybe_cancel_cover_on_text(win, text: str) -> bool:
    """若当前正在翻唱且用户发了取消口令，立即中止并结束忙碌态。"""
    if not getattr(win, "_cover_session_id", None) or not is_cover_cancel_text(text):
        return False
    cancel_cover_task(win, notify=True)
    try:
        win._finish_busy()
    except Exception:
        pass
    return True


def start_cover_task(
    win,
    sing_query: str,
    *,
    quick: bool = False,
    force_local: bool = False,
) -> None:
    """启动后台翻唱任务（支持 1 进行中 + 3 排队 FIFO，Sticky TaskBanner 展示）。"""
    import inspect
    import os
    import threading
    hub = getattr(win, "task_hub", None)
    if getattr(win, "_cover_session_id", None):
        if hub is not None:
            ok, pos = hub.enqueue(
                sing_query,
                str(getattr(win, "current_id", "") or ""),
                quick=bool(quick),
                engine=("本地" if force_local else "Colab T4"),
            )
            if hasattr(win, "_add_notice"):
                if ok:
                    win._add_notice(f"🎵 《{sing_query}》已加入翻唱排队（第 {pos} 位），完成后自动开唱。")
                else:
                    win._add_notice("🎵 翻唱队列已满（最多 1 首进行中 + 3 首排队），请稍后再点。")
            return
        win._chat_runtime['log'](
            "[翻唱] 已有翻唱任务进行中（会话 %s），忽略本次请求《%s》"
            % (win._cover_session_id, sing_query), win._chat_runtime['logging'].INFO)
        try:
            win._say_cover_busy()
        except Exception as ex:
            win._chat_runtime['log'](
                "[翻唱] 忙碌提示写入失败: %s: %s" % (type(ex).__name__, ex),
                win._chat_runtime['logging'].WARNING)
        return
    win._cover_query = sing_query
    win._cover_quick = bool(quick)
    win._cover_force_local = bool(force_local)
    win._cover_stage = "[1/4] 准备搜索并下载原曲…"
    win._cover_job_gen = int(getattr(win, "_cover_job_gen", 0) or 0) + 1
    my_gen = win._cover_job_gen
    cancel_ev = threading.Event()
    win._cover_cancel_event = cancel_ev
    win._cover_status_bubble = None
    win._cover_session_id = win.current_id
    win._cover_started = win._chat_runtime['time'].time()
    if hub is not None:
        hub.begin_task(
            sing_query,
            str(win.current_id or ""),
            quick=bool(quick),
            engine=("本地" if force_local else "Colab T4"),
        )
    win._cover_timer = getattr(win, "_cover_timer", None)
    if win._cover_timer is None:
        from PySide6.QtCore import QTimer as _QT
        win._cover_timer = _QT(win)
        win._cover_timer.timeout.connect(win._on_cover_tick)
    win._cover_timer.start(1000)

    def work_cover():
        from petcore.voice import cover as _CV
        def prog(msg):
            if getattr(win, "_cover_job_gen", 0) != my_gen:
                return
            try:
                win._cover_progress.emit(msg)
            except Exception:
                pass
        prev_env = os.environ.get("DFY_COVER_FORCE_LOCAL")
        if force_local:
            os.environ["DFY_COVER_FORCE_LOCAL"] = "1"
        try:
            kwargs = {"progress": prog, "cancel_event": cancel_ev, "quick": bool(quick)}
            if force_local and "force_local" in inspect.signature(_CV.make_cover).parameters:
                kwargs["force_local"] = True
            path, name, artist, err = _CV.make_cover(sing_query, **kwargs)
        except Exception as ex:
            path, name, artist, err = "", "", "", "%s: %s" % (type(ex).__name__, ex)
        finally:
            if force_local:
                if prev_env is None:
                    os.environ.pop("DFY_COVER_FORCE_LOCAL", None)
                else:
                    os.environ["DFY_COVER_FORCE_LOCAL"] = prev_env
        if getattr(win, "_cover_job_gen", 0) != my_gen:
            return
        win._cover_ready.emit(path or "", name or "", artist or "", err or "")
    threading.Thread(target=work_cover, daemon=True).start()
