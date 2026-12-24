# -*- coding: utf-8 -*-
"""cover_colab.py — 通过 WSL2 Ubuntu 调用 colab-cli 在 Colab T4 运行 YingMusic-SVC。"""
import logging
import os
import shlex
import subprocess
import threading

from petcore.timeouts import CHAT_PROBE, LYRICS_FALLBACK, PROC_STOP
from petcore.voice.cover_proc import (
    CANCEL_MSG,
    CoverCancelled,
    _run_cancellable,
    _stage_timeout,
)

_logger = logging.getLogger("dafeiyu")

WSL_DISTRO = "Ubuntu"
COLAB_BIN = "$HOME/.local/bin/colab"
DEFAULT_PROXY = "http://127.0.0.1:3067"
DEFAULT_SESSION = "sing"
DEFAULT_EXEC_TIMEOUT = 600
DEFAULT_CMD_TIMEOUT = 120
DEFAULT_IDLE_STOP_SEC = 900  # 15 分钟无新任务自动释放 T4
DEFAULT_STEPS = 28
DEFAULT_CFG = 0.68
REMOTE_WORK_DIR = "/content"

_TIMER_LOCK = threading.Lock()
_IDLE_TIMER = None
_WSL_AVAIL_CACHE = None


def _log(msg, level=logging.INFO):
    try:
        _logger.log(level, msg)
    except Exception:
        pass


def _proxy_url():
    val = os.environ.get("DFY_COLAB_PROXY")
    return DEFAULT_PROXY if val is None else val.strip()


def _session_name():
    return (os.environ.get("DFY_COLAB_SESSION") or DEFAULT_SESSION).strip() or DEFAULT_SESSION


def _idle_stop_sec():
    raw = (os.environ.get("DFY_COLAB_IDLE_STOP_SEC") or "").strip()
    if not raw:
        return float(DEFAULT_IDLE_STOP_SEC)
    try:
        return max(0.0, float(raw))
    except ValueError:
        return float(DEFAULT_IDLE_STOP_SEC)


def _win_to_wsl_path(path):
    """Windows 绝对路径转 WSL /mnt/<drive>/... 路径。"""
    p = os.path.abspath(path).replace("\\", "/")
    if len(p) >= 2 and p[1] == ":":
        return "/mnt/%s%s" % (p[0].lower(), p[2:])
    return p


def _worker_script_path():
    base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, "tools", "colab_yingmusic_worker.py")


def _build_wsl_cmd(bash_cmd):
    proxy = _proxy_url()
    prefix = ""
    if proxy:
        qp = shlex.quote(proxy)
        prefix = (
            "export http_proxy=%s https_proxy=%s HTTP_PROXY=%s HTTPS_PROXY=%s; "
            % (qp, qp, qp, qp)
        )
    return ["wsl", "-d", WSL_DISTRO, "--", "bash", "-lc", prefix + bash_cmd]


def _run_wsl(bash_cmd, timeout=DEFAULT_CMD_TIMEOUT, cancel_event=None):
    return _run_cancellable(_build_wsl_cmd(bash_cmd), timeout, cancel_event=cancel_event)


def _check_wsl_colab():
    """探测 WSL2 Ubuntu 中 ~/.local/bin/colab 是否可执行。"""
    try:
        r = _run_cancellable(
            ["wsl", "-d", WSL_DISTRO, "--", "bash", "-lc", "test -x %s" % COLAB_BIN],
            timeout=PROC_STOP,
        )
        return r.returncode == 0
    except Exception:
        return False


def is_available():
    """默认关闭；仅显式设置 DFY_COLAB_ENABLE=1（且非强制本地引擎）且 WSL2 已装 colab-cli 时返回 True。"""
    engine = (os.environ.get("COVER_ENGINE") or "").strip().lower()
    if engine in ("rvc", "seedvc"):
        return False
    if (os.environ.get("DFY_COVER_FORCE_LOCAL") or "").strip() == "1":
        return False
    if (os.environ.get("DFY_COLAB_ENABLE") or "").strip() != "1":
        return False
    global _WSL_AVAIL_CACHE
    if _WSL_AVAIL_CACHE is None:
        _WSL_AVAIL_CACHE = _check_wsl_colab()
    return bool(_WSL_AVAIL_CACHE)


def reset_cache():
    """清理可用性缓存（供测试使用）。"""
    global _WSL_AVAIL_CACHE
    _WSL_AVAIL_CACHE = None


def _cancel_idle_timer():
    global _IDLE_TIMER
    with _TIMER_LOCK:
        if _IDLE_TIMER is not None:
            _IDLE_TIMER.cancel()
            _IDLE_TIMER = None


def stop_session(session=None):
    """释放 Colab 会话，不抛出异常。"""
    sess = session or _session_name()
    try:
        r = _run_wsl("%s stop -s %s" % (COLAB_BIN, shlex.quote(sess)), timeout=CHAT_PROBE)
        _log("[翻唱][Colab] 已自动释放空闲会话 %s (rc=%s)" % (sess, r.returncode))
    except Exception as ex:
        _log("[翻唱][Colab] 释放会话失败: %s" % ex, logging.WARNING)


def _arm_idle_timer(session=None):
    """重置空闲自动释放定时器（默认 15 分钟）。"""
    global _IDLE_TIMER
    sec = _idle_stop_sec()
    sess = session or _session_name()
    with _TIMER_LOCK:
        if _IDLE_TIMER is not None:
            _IDLE_TIMER.cancel()
            _IDLE_TIMER = None
        if sec <= 0:
            return
        timer = threading.Timer(sec, stop_session, args=(sess,))
        timer.daemon = True
        timer.start()
        _IDLE_TIMER = timer


def _tail(r, n=400):
    return ((r.stderr or r.stdout or "").strip())[-n:]


def _ensure_session(session, deadline, cancel_event):
    """复用已有 T4 会话；不存在时创建新 T4 会话。返回错误信息或空串。"""
    qs = shlex.quote(session)
    r = _run_wsl(
        "%s sessions" % COLAB_BIN,
        timeout=_stage_timeout(30, deadline),
        cancel_event=cancel_event,
    )
    if r.returncode == 0 and session in (r.stdout or ""):
        return ""
    _log("[翻唱][Colab] 创建 T4 会话: %s" % session)
    r_new = _run_wsl(
        "%s new -s %s --gpu t4" % (COLAB_BIN, qs),
        timeout=_stage_timeout(DEFAULT_CMD_TIMEOUT, deadline),
        cancel_event=cancel_event,
    )
    if r_new.returncode != 0:
        return "Colab 创建 T4 会话失败: %s" % (_tail(r_new) or "rc=%s" % r_new.returncode)
    return ""


def _upload_files(session, pairs, deadline, cancel_event):
    """依次上传本地文件到 Colab 会话。返回错误信息或空串。"""
    qs = shlex.quote(session)
    for local_path, remote_path in pairs:
        wsl_src = shlex.quote(_win_to_wsl_path(local_path))
        cmd = "%s upload -s %s %s %s" % (COLAB_BIN, qs, wsl_src, shlex.quote(remote_path))
        r = _run_wsl(cmd, timeout=_stage_timeout(DEFAULT_CMD_TIMEOUT, deadline),
                     cancel_event=cancel_event)
        if r.returncode != 0:
            return "Colab 上传失败(%s): %s" % (
                os.path.basename(local_path), _tail(r) or "rc=%s" % r.returncode)
    return ""


def _restart_kernel_async(session):
    """取消任务时异步重启 Colab kernel，清掉远端排队旧任务，避免堵住下一首歌。"""
    def _do():
        try:
            _run_wsl("%s restart-kernel -s %s" % (COLAB_BIN, shlex.quote(session)), timeout=LYRICS_FALLBACK)
        except Exception:
            pass
    threading.Thread(target=_do, daemon=True).start()


def _compress_for_upload(wav_path):
    """尝试用 ffmpeg 转成单声道 FLAC 提速上传（~4x 压缩，数学无损），失败回退原 WAV。"""
    flac_path = os.path.splitext(wav_path)[0] + "_up.flac"
    try:
        r = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", wav_path, "-ac", "1", "-c:a", "flac", flac_path],
            capture_output=True, timeout=CHAT_PROBE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if r.returncode == 0 and os.path.isfile(flac_path) and os.path.getsize(flac_path) > 1000:
            return flac_path, True
    except Exception:
        pass
    return wav_path, False


def _decompress_download(dl_path, out_wav):
    """将下载的 FLAC 解码为标准 WAV；若非 FLAC 则直接就位。"""
    if not dl_path.lower().endswith(".flac"):
        return os.path.isfile(out_wav) and os.path.getsize(out_wav) > 1000
    try:
        r = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", dl_path, "-c:a", "pcm_s16le", out_wav],
            capture_output=True, timeout=CHAT_PROBE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return r.returncode == 0 and os.path.isfile(out_wav) and os.path.getsize(out_wav) > 1000
    except Exception:
        return False


def convert_via_colab(vocals, ref_path, out_path, pitch=0, steps=DEFAULT_STEPS,
                      cfg=DEFAULT_CFG, deadline=None, cancel_event=None):
    """通过 Colab T4 YingMusic-SVC 转换人声（显存常驻 + FLAC 无损压缩传输）。"""
    if cancel_event is not None and cancel_event.is_set():
        return CANCEL_MSG
    worker = _worker_script_path()
    if not os.path.isfile(worker):
        return "找不到 Colab worker 脚本: %s" % worker
    if not ref_path or not os.path.isfile(ref_path):
        return "找不到歌唱参考音频: %s" % ref_path

    session = _session_name()
    _cancel_idle_timer()
    used_session = False
    up_tmp = ""
    dl_tmp = ""
    try:
        err = _ensure_session(session, deadline, cancel_event)
        if err:
            return err
        used_session = True

        up_src, is_flac = _compress_for_upload(vocals)
        if is_flac:
            up_tmp = up_src
        r_voc = "%s/dfy_source.%s" % (REMOTE_WORK_DIR, "flac" if is_flac else "wav")
        r_ref = "%s/dfy_ref.wav" % REMOTE_WORK_DIR
        r_worker = "%s/colab_yingmusic_worker.py" % REMOTE_WORK_DIR
        r_out = "%s/dfy_converted.%s" % (REMOTE_WORK_DIR, "flac" if is_flac else "wav")

        err = _upload_files(
            session, [(up_src, r_voc), (ref_path, r_ref), (worker, r_worker)],
            deadline, cancel_event,
        )
        if err:
            return err

        qs = shlex.quote(session)
        # 翻唱默认开启去混响（恢复 Mel-Band-Roformer 干声）；显式设 DFY_COLAB_DEREVERB=0 或 DFY_COLAB_SKIP_DEREVERB=1 才跳过
        dr_env = (os.environ.get("DFY_COLAB_DEREVERB") or "").strip().lower()
        skip_dr = (
            dr_env in ("0", "false", "no", "off", "skip")
            or (os.environ.get("DFY_COLAB_SKIP_DEREVERB") or "").strip() == "1"
        )
        py_runner = (
            "import sys,importlib;"
            'sys.path.insert(0,"%s");'
            "import colab_yingmusic_worker as W;"
            "W.run_in_kernel("
            'source="%s",ref="%s",output="%s",pitch=%d,steps=%d,cfg=%.2f,skip_dereverb=%s)'
            % (REMOTE_WORK_DIR, r_voc, r_ref, r_out, int(pitch), int(steps), float(cfg), bool(skip_dr))
        )
        exec_cmd = "printf '%%s\\n' %s | %s exec -s %s --timeout %d" % (
            shlex.quote(py_runner), COLAB_BIN, qs, DEFAULT_EXEC_TIMEOUT
        )
        r_exec = _run_wsl(
            exec_cmd,
            timeout=_stage_timeout(DEFAULT_EXEC_TIMEOUT + 30, deadline),
            cancel_event=cancel_event,
        )
        if r_exec.returncode != 0:
            return "Colab 推理失败: %s" % (_tail(r_exec) or "rc=%s" % r_exec.returncode)

        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        dl_local = (os.path.splitext(out_path)[0] + "_dl.flac") if is_flac else out_path
        if is_flac:
            dl_tmp = dl_local
        dl_cmd = "%s download -s %s %s %s" % (
            COLAB_BIN, qs, shlex.quote(r_out), shlex.quote(_win_to_wsl_path(dl_local))
        )
        r_dl = _run_wsl(
            dl_cmd,
            timeout=_stage_timeout(DEFAULT_CMD_TIMEOUT, deadline),
            cancel_event=cancel_event,
        )
        if r_dl.returncode != 0 or not _decompress_download(dl_local, out_path):
            return "Colab 下载结果失败: %s" % (_tail(r_dl) or "文件缺失或过小")
        _log("[翻唱][Colab] YingMusic-SVC 转换完成 (session=%s, pitch=%+d)" % (session, pitch))
        return ""
    except CoverCancelled:
        if used_session:
            _restart_kernel_async(session)
        return CANCEL_MSG
    except subprocess.TimeoutExpired:
        return "Colab 远端推理超时"
    except Exception as ex:
        return "Colab 异常: %s: %s" % (type(ex).__name__, ex)
    finally:
        for p in (up_tmp, dl_tmp):
            if p and os.path.isfile(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
        if used_session:
            _arm_idle_timer(session)


def try_convert(vocals, out_path, pitch, med_f0, select_ref_fn,
                deadline=None, cancel_event=None):
    """封装 Colab 远端尝试与日志。返回 ('ok'|'cancel'|'skip', err)。"""
    if not is_available():
        return "skip", ""
    base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    mdir = os.path.join(base, "voice-server", "models", "seedvc")
    ref = select_ref_fn(vocals, mdir)
    if not os.path.exists(ref):
        return "skip", ""
    _log("[翻唱] 尝试 Colab T4 YingMusic-SVC (pitch=%+d, f0=%.1fHz, ref=%s)"
         % (pitch, med_f0, os.path.basename(ref)))
    try:
        err = convert_via_colab(
            vocals, ref, out_path, pitch=pitch,
            deadline=deadline, cancel_event=cancel_event,
        )
    except CoverCancelled:
        return "cancel", CANCEL_MSG
    if err == CANCEL_MSG or (cancel_event is not None and cancel_event.is_set()):
        return "cancel", CANCEL_MSG
    if not err and os.path.exists(out_path):
        return "ok", ""
    return "skip", err
