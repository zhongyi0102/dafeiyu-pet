# -*- coding: utf-8 -*-
"""cover_proc.py — 翻唱子进程运行器：可取消、总时限、无输出看门狗、杀进程树。"""
import os
import subprocess
import time

from petcore.timeouts import COVER_KILL_WAIT

CANCEL_MSG = "已取消"


def _kill_tree(proc):
    """结束子进程及其进程树（Windows 用 taskkill /T /F）。"""
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True, timeout=COVER_KILL_WAIT,
                creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            proc.kill()
    except Exception:
        pass
    try:
        proc.kill()
    except Exception:
        pass


class CoverCancelled(Exception):
    """翻唱子进程被用户取消。"""


class CoverStalled(Exception):
    """翻唱子进程长时间无输出，视为卡死。"""


def _run_cancellable(cmd, timeout, env=None, cancel_event=None, idle_timeout=None):
    """可取消的 subprocess.run 替代：轮询 cancel_event，取消/超时/无输出卡死即杀进程树。

    取消 -> 抛 CoverCancelled；总超时 -> subprocess.TimeoutExpired；
    idle_timeout 秒内 stdout/stderr 无任何输出 -> 抛 CoverStalled。
    """
    import threading
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        encoding="utf-8", errors="replace", env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    last = [time.monotonic()]
    bufs = {"out": [], "err": []}

    def _pump(stream, key):
        try:
            for chunk in iter(lambda: stream.readline(), ""):
                last[0] = time.monotonic()
                bufs[key].append(chunk)
        except Exception:
            pass

    threads = [threading.Thread(target=_pump, args=(proc.stdout, "out"), daemon=True),
               threading.Thread(target=_pump, args=(proc.stderr, "err"), daemon=True)]
    for th in threads:
        th.start()

    def _abort():
        _kill_tree(proc)
        try:
            proc.wait(timeout=COVER_KILL_WAIT)
        except Exception:
            pass

    deadline = time.monotonic() + max(0.0, float(timeout))
    while True:
        if cancel_event is not None and cancel_event.is_set():
            _abort()
            raise CoverCancelled(CANCEL_MSG)
        now = time.monotonic()
        if now >= deadline:
            _abort()
            raise subprocess.TimeoutExpired(cmd, timeout)
        if idle_timeout and now - last[0] >= idle_timeout:
            _abort()
            raise CoverStalled("%.0fs 无输出" % idle_timeout)
        try:
            proc.wait(timeout=max(0.01, min(0.3, deadline - now)))
            break
        except subprocess.TimeoutExpired:
            continue
    for th in threads:
        th.join(timeout=COVER_KILL_WAIT)
    return subprocess.CompletedProcess(
        cmd, proc.returncode, "".join(bufs["out"]), "".join(bufs["err"]))


def _stage_timeout(stage, deadline):
    """阶段超时 = min(阶段上限, 总时限剩余)。"""
    if deadline is None:
        return float(stage)
    return min(float(stage), deadline - time.monotonic())
