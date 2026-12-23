# -*- coding: utf-8 -*-
"""tts_proc.py — 本地语音服务进程探测与启停管理（RVC / VoxCPM / GPT-SoVITS，纯 Python 零 Qt）。"""
from __future__ import annotations

import os
import sys
import time

from petcore.timeouts import PORT_CHECK, PROBE_HTTP, PROBE_HTTP_SHORT, PROC_STOP


def _project_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _tool_script(filename: str) -> str:
    if getattr(sys, "frozen", False):
        cand = os.path.join(os.path.dirname(sys.executable), "tools", filename)
        if os.path.exists(cand):
            return cand
    return os.path.join(_project_root(), "tools", filename)


def _server_script() -> str:
    return _tool_script("rvc_server.py")


def _vox_script() -> str:
    return _tool_script("voxcpm_server.py")


def _gpt_script() -> str:
    return _tool_script("gptsovits_server.py")


def _voice_env_python(*rel_parts: str) -> str:
    """定位 voice-server 下某个 Python 环境的解释器（不写死盘符）。"""
    return os.path.join(_project_root(), "voice-server", *rel_parts)


SERVER_PY = (
    os.environ.get("DFY_RVC_PY")
    or _voice_env_python("engines", "rvc311", "Scripts", "python.exe")
)
VOX_PY = (
    os.environ.get("DFY_VOX_PY")
    or _voice_env_python("engines", "voxcpm-env", "Scripts", "python.exe")
)
GPT_PY = (
    os.environ.get("DFY_GPT_PY")
    or _voice_env_python("refs", "voice-models-yin1", "yin1", "env311", "Scripts", "python.exe")
)
SERVER_PORT_DEFAULT = 9880
VOX_PORT_DEFAULT = 9881
GPT_PORT_DEFAULT = 9882


def is_remote(url: str) -> bool:
    """服务地址是否在别的机器（不是本机）。"""
    try:
        from urllib.parse import urlparse
        u = urlparse(url if "://" in url else "http://" + url)
        host = (u.hostname or "").lower()
        return host not in ("127.0.0.1", "localhost", "::1", "0.0.0.0")
    except Exception:
        return False


def _port_busy(url: str, timeout: float = PORT_CHECK) -> bool:
    """端口是否已被监听（用于避免重复启动服务）。"""
    import socket
    try:
        from urllib.parse import urlparse
        u = urlparse(url if "://" in url else "http://" + url)
        host = u.hostname or "127.0.0.1"
        port = u.port or 80
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            return s.connect_ex((host, port)) == 0
        finally:
            s.close()
    except Exception:
        return False


def is_server_running(
    url: str = "http://127.0.0.1:9880",
    timeout: float = PROBE_HTTP,
    want_loaded: bool = False,
) -> bool:
    """检查语音服务是否在线（/health）；want_loaded=True 时还要求模型已加载。"""
    import requests
    try:
        s = requests.Session()
        s.trust_env = False
        r = s.get(url.rstrip("/") + "/health", timeout=timeout)
        if r.status_code != 200:
            return False
        if want_loaded:
            try:
                return bool(r.json().get("loaded"))
            except Exception:
                return False
        return True
    except Exception:
        return False


def _spawn_service_process(py_exe: str, script: str, log_name: str) -> tuple[bool, str]:
    try:
        import subprocess
        d = os.path.dirname(script)
        logf = open(os.path.join(d, log_name), "ab")
        subprocess.Popen(
            [py_exe, "-u", script],
            cwd=d,
            stdout=logf,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return True, ""
    except Exception as ex:
        return False, "启动失败: %s: %s" % (type(ex).__name__, ex)


def start_server(url: str = "http://127.0.0.1:9880", wait: int = 20) -> tuple[bool, str]:
    """拉起 RVC 语音服务（独立后台进程）。返回 (ok, msg)。"""
    if is_server_running(url):
        return True, "服务已在运行"
    if is_remote(url):
        return False, (
            "远程服务 %s 无响应——请确认 GPU 机器上的服务已启动、"
            "防火墙放行 9880 端口、两台机器在同一局域网" % url
        )
    script = _server_script()
    if not os.path.exists(script):
        return False, "找不到服务脚本：%s" % script
    if not os.path.exists(SERVER_PY):
        return False, "找不到服务 Python：%s" % SERVER_PY
    if _port_busy(url):
        return False, "端口已被占用（可能已有实例在启动中）"
    ok, err = _spawn_service_process(SERVER_PY, script, "rvc_server.log")
    if not ok:
        return False, err
    t0 = time.time()
    while time.time() - t0 < wait:
        if is_server_running(url):
            while time.time() - t0 < wait * 2:
                if is_server_running(url, want_loaded=True):
                    return True, "服务已启动（模型已就绪）"
                time.sleep(1.0)
            return True, "服务已启动（模型加载中，首次转换稍慢）"
        time.sleep(0.5)
    return False, "启动超时（%d 秒），请查看弹出的服务窗口" % wait


def start_vox_server(url: str = "http://127.0.0.1:9881", wait: int = 180) -> tuple[bool, str]:
    """后台启动 VoxCPM2 服务。返回 (ok, msg)。"""
    if is_server_running(url):
        return True, "VoxCPM 服务已在运行"
    if is_remote(url):
        return False, (
            "远程 VoxCPM %s 无响应——请确认 GPU 机器上服务已启动、防火墙放行 9881 端口" % url
        )
    script = _vox_script()
    if not os.path.exists(script):
        return False, "找不到服务脚本：%s" % script
    if not os.path.exists(VOX_PY):
        return False, "找不到 VoxCPM 环境：%s" % VOX_PY
    if _port_busy(url):
        return False, "端口已被占用（可能已有实例在启动中）"
    ok, err = _spawn_service_process(VOX_PY, script, "voxcpm_server.log")
    if not ok:
        return False, err
    t0 = time.time()
    while time.time() - t0 < wait:
        if is_server_running(url, timeout=PROBE_HTTP_SHORT):
            return True, "VoxCPM 服务已启动"
        time.sleep(2.0)
    return False, "启动超时（%d 秒），看 tools/voxcpm_server.log" % wait


def start_gpt_server(url: str = "http://127.0.0.1:9882", wait: int = 60) -> tuple[bool, str]:
    """后台启动 GPT-SoVITS 服务（yin1 音色）。返回 (ok, msg)。"""
    if is_server_running(url):
        return True, "GPT-SoVITS 服务已在运行"
    if is_remote(url):
        return False, (
            "远程 GPT-SoVITS %s 无响应——请确认服务已启动、防火墙放行 9882 端口" % url
        )
    script = _gpt_script()
    if not os.path.exists(script):
        return False, "找不到服务脚本：%s" % script
    if not os.path.exists(GPT_PY):
        return False, "找不到 GPT-SoVITS 环境：%s" % GPT_PY
    if _port_busy(url):
        return False, "端口已被占用（可能已有实例在启动中）"
    ok, err = _spawn_service_process(GPT_PY, script, "gptsovits_server.log")
    if not ok:
        return False, err
    t0 = time.time()
    while time.time() - t0 < wait:
        if is_server_running(url, timeout=PROBE_HTTP_SHORT):
            t1 = time.time()
            while time.time() - t1 < wait * 3:
                if is_server_running(url, want_loaded=True, timeout=PROBE_HTTP_SHORT):
                    return True, "GPT-SoVITS 服务已启动（模型已就绪）"
                time.sleep(1.0)
            return True, "GPT-SoVITS 服务已启动（模型加载中，首次合成稍慢）"
        time.sleep(1.0)
    return False, "启动超时（%d 秒），看 tools/gptsovits_server.log" % wait


def _pid_is_voice_server(pid: int, timeout: float = PROC_STOP) -> bool:
    """判断某 PID 是否为本机语音服务进程（按命令行白名单）。"""
    import subprocess
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    cmdline = ""
    try:
        ps = '(Get-CimInstance Win32_Process -Filter "ProcessId=%d").CommandLine' % pid
        q = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            capture_output=True, text=True, timeout=timeout, creationflags=flags,
        )
        cmdline = (q.stdout or "").strip()
    except Exception:
        cmdline = ""
    if not cmdline:
        try:
            q = subprocess.run(
                ["wmic", "process", "where", "ProcessId=%d" % pid, "get", "CommandLine", "/value"],
                capture_output=True, text=True, timeout=timeout, creationflags=flags,
            )
            cmdline = (q.stdout or "").strip()
        except Exception:
            cmdline = ""
    low = cmdline.lower()
    if any(k in low for k in ("gptsovits_server.py", "voxcpm_server.py", "rvc_server", "voice_server", "tts_server")):
        return True
    return ("python" in low) and ("voice" in low or "gptsovits" in low)


def stop_server(url: str = "http://127.0.0.1:9880", timeout: float = PROC_STOP) -> tuple[bool, str]:
    """停掉监听该端口的本机语音服务进程（仅按白名单命令行查杀）。返回 (ok, msg)。"""
    if is_remote(url):
        return False, "远程服务无法从这里停止，请到那台机器上停"
    try:
        from urllib.parse import urlparse
        u = urlparse(url if "://" in url else "http://" + url)
        port = u.port or 80
    except Exception as ex:
        return False, "地址解析失败: %s" % ex

    if not _port_busy(url):
        return True, "服务本来就没在跑"

    import subprocess
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    pids = []
    try:
        out = subprocess.run(
            ["netstat", "-ano", "-p", "TCP"],
            capture_output=True, text=True, timeout=timeout, creationflags=flags,
        )
        for line in (out.stdout or "").splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[3].upper() == "LISTENING" and parts[1].endswith(":%d" % port):
                try:
                    pids.append(int(parts[4]))
                except Exception:
                    pass
    except Exception as ex:
        return False, "查端口占用失败: %s" % ex

    if not pids:
        return False, "找不到占用 %d 端口的进程" % port

    killed = []
    for pid in set(pids):
        if pid == os.getpid() or not _pid_is_voice_server(pid, timeout):
            continue
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/F"],
                capture_output=True, text=True, timeout=timeout, creationflags=flags,
            )
            killed.append(pid)
        except Exception:
            pass
    if not killed:
        return False, (
            "端口 %d 被别的程序占用（不是本机语音服务），请手动检查：netstat -ano | findstr :%d"
            % (port, port)
        )
    return True, "已停止 %d 个服务进程" % len(killed)


__all__ = [
    "GPT_PORT_DEFAULT", "GPT_PY", "SERVER_PORT_DEFAULT", "SERVER_PY",
    "VOX_PORT_DEFAULT", "VOX_PY", "_gpt_script", "_pid_is_voice_server",
    "_port_busy", "_server_script", "_voice_env_python", "_vox_script",
    "is_remote", "is_server_running", "start_gpt_server", "start_server",
    "start_vox_server", "stop_server",
]
