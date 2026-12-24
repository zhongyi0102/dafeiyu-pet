# -*- coding: utf-8 -*-
"""cover_proc.py — 翻唱子进程运行器：可取消、总时限、无输出看门狗、杀进程树。"""
import os
import subprocess
import time

from petcore.timeouts import COVER_KILL_WAIT, COVER_MIX, seedvc_timeout
from petcore.voice.cover_dsp import _active_rms, _read_wav_np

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


def _rvc_timeout_cap():
    raw = (os.environ.get("DFY_COVER_RVC_TIMEOUT") or "").strip()
    if raw:
        try:
            return max(30.0, float(raw))
        except ValueError:
            pass
    return min(float(COVER_MIX), 300.0)


def _seedvc_timeout_cap(dur_sec=None):
    raw = (os.environ.get("DFY_COVER_SEEDVC_MAX") or "").strip()
    cap = 1200.0
    if raw:
        try:
            cap = max(60.0, float(raw))
        except ValueError:
            pass
    return cap if dur_sec is None else min(float(seedvc_timeout(dur_sec)), cap)


def _wav_dur(path):
    """wav 时长（秒），读取失败返回 0。"""
    try:
        import wave
        with wave.open(path, "rb") as w:
            return w.getnframes() / float(w.getframerate() or 1)
    except Exception:
        return 0.0


def _tail(r, n=2000):
    return (r.stderr or r.stdout or "")[-n:]


def _rvc_step_timeout(deadline):
    """限制单次 RVC 超时不超过剩余总预算的一半，给 Seed-VC 兜底留出时间。"""
    cap = _rvc_timeout_cap()
    if deadline is None:
        return cap
    rem = deadline - time.monotonic()
    if rem <= 0:
        return 0.0
    return min(cap, max(60.0, float(int(rem * 0.5))))


def _safe_float(val, default=0.0):
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _err_summary(r, fallback):
    """取子进程最后一行关键报错，去路径敏感片段并截断至 120 字。"""
    import re
    raw = (r.stderr or r.stdout or "").strip()
    if not raw:
        return fallback
    line = next((ln.strip() for ln in reversed(raw.splitlines()) if ln.strip()), raw)
    line = re.sub(r'[A-Za-z]:\\[^\s"\']+|/(?:[\w.-]+/)+[\w.-]+', '<path>', line)
    return line[-120:] or fallback


def _select_seedvc_ref(vocals_path, mdir):
    """按人声活跃段能量自动锁定 1 条干净棚录参考音频（calm / bright / energetic）。"""
    env_ref = (os.environ.get("DFY_SEEDVC_REF") or os.environ.get("SEEDVC_REF") or "").strip()
    if env_ref:
        abs_ref = os.path.abspath(env_ref)
        if abs_ref.lower().endswith(".wav") and os.path.isfile(abs_ref):
            return abs_ref

    tier = "bright"
    if vocals_path and os.path.exists(vocals_path):
        try:
            import numpy as np
            arr, sr = _read_wav_np(vocals_path)
            mono = arr.mean(axis=1).astype(np.float32)
            if mono.size >= sr:
                act_rms = _active_rms(mono, sr)
                n_fft = min(mono.size, int(sr * 30))
                mid = mono.size // 2
                seg = mono[max(0, mid - n_fft // 2):min(mono.size, mid + n_fft // 2)]
                spec = np.abs(np.fft.rfft(seg)) ** 2
                freqs = np.fft.rfftfreq(seg.size, 1.0 / float(sr))
                tot = float(np.sum(spec[freqs >= 80.0])) + 1e-12
                bright_ratio = float(np.sum(spec[(freqs >= 1000.0) & (freqs <= 4500.0)])) / tot
                score = act_rms * 4.5 + bright_ratio
                if score < 0.55:
                    tier = "calm"
                elif score >= 0.95:
                    tier = "energetic"
                else:
                    tier = "bright"
        except Exception:
            tier = "bright"

    order = {
        "calm": (
            "lisy_ref_true_calm_8s.wav", "lisy_ref_calm.wav",
            "lisy_ref_true_bright_8s.wav", "lisy_ref_bright.wav",
            "lisy_ref_true_energetic_8s.wav", "lisy_ref_energetic.wav",
        ),
        "bright": (
            "lisy_ref_true_bright_8s.wav", "lisy_ref_bright.wav",
            "lisy_ref_true_calm_8s.wav", "lisy_ref_calm.wav",
            "lisy_ref_true_energetic_8s.wav", "lisy_ref_energetic.wav",
        ),
        "energetic": (
            "lisy_ref_true_energetic_8s.wav", "lisy_ref_energetic.wav",
            "lisy_ref_true_bright_8s.wav", "lisy_ref_bright.wav",
            "lisy_ref_true_calm_8s.wav", "lisy_ref_calm.wav",
        ),
    }[tier]
    for fname in order:
        p = os.path.join(mdir, fname)
        if os.path.exists(p):
            return p
    return os.path.join(mdir, "lisy_ref_true_calm_8s.wav")
