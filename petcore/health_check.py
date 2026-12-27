# -*- coding: utf-8 -*-
"""运行健康体检与聊天语音缓存自动瘦身（纯逻辑模块，零 Qt 依赖）。"""
import json
import os
import time
import urllib.request

from petcore import consts as C
from petcore.timeouts import PROBE_HTTP_SHORT


def _fast_dir_bytes(path: str) -> int:
    total = 0
    if not path or not os.path.isdir(path):
        return 0
    stack = [path]
    while stack:
        cur = stack.pop()
        try:
            for e in os.scandir(cur):
                if e.is_dir(follow_symlinks=False):
                    stack.append(e.path)
                elif e.is_file(follow_symlinks=False):
                    try:
                        total += e.stat(follow_symlinks=False).st_size
                    except OSError:
                        pass
        except OSError:
            pass
    return total


def prune_voice_cache(
    cache_dir: str,
    max_files: int = 200,
    max_mb: float = 150.0,
    max_age_days: int = 30,
    protected_paths=None,
    now_ts: float | None = None,
) -> dict:
    """按天数/数量/容量上限清理最旧的聊天语音缓存文件，绝不删受保护或刚生成的文件。"""
    res = {"removed": 0, "freed_bytes": 0, "kept": 0, "remaining_mb": 0.0}
    if not cache_dir or not os.path.isdir(cache_dir):
        return res
    now = float(now_ts if now_ts is not None else time.time())
    cutoff = now - max(1, int(max_age_days)) * 86400.0
    max_bytes = max(1.0, float(max_mb)) * 1048576.0
    prot = {os.path.normcase(os.path.abspath(p)) for p in (protected_paths or []) if p}

    entries = []
    for e in os.scandir(cache_dir):
        if not e.is_file(follow_symlinks=False):
            continue
        if not e.name.lower().endswith((".wav", ".mp3", ".ogg")):
            continue
        try:
            st = e.stat(follow_symlinks=False)
            entries.append((st.st_mtime, st.st_size, os.path.abspath(e.path)))
        except OSError:
            pass

    # 最旧的排前面，便于先删最旧
    entries.sort(key=lambda x: x[0])
    total_bytes = sum(x[1] for x in entries)
    total_count = len(entries)

    kept_bytes = total_bytes
    kept_count = total_count
    for mtime, size, path in entries:
        if os.path.normcase(path) in prot:
            continue
        # 10 分钟内新生成的缓存绝不删
        if now - mtime < 600.0:
            continue
        expired = mtime < cutoff
        over_count = kept_count > max_files
        over_size = kept_bytes > max_bytes
        if not (expired or over_count or over_size):
            continue
        try:
            os.remove(path)
            res["removed"] += 1
            res["freed_bytes"] += size
            kept_count -= 1
            kept_bytes -= size
        except OSError:
            pass

    res["kept"] = kept_count
    res["remaining_mb"] = round(max(0, kept_bytes) / 1048576.0, 2)
    return res


# 翻唱成品音频后缀：绝对受保护，任何情况下都不允许清理
_PROTECTED_AUDIO_EXTS = (".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac", ".opus")
# 仅允许清理的临时残留后缀与中间产物子目录
_TEMP_EXTS = (".tmp", ".part", ".partial", ".download")
_TEMP_DIRS = ("sep_cache",)


def _is_cover_protected(name: str, rel_path: str) -> bool:
    """正式翻唱成品音频一律受保护；其余视为可清理的临时残留。"""
    return name.lower().endswith(_PROTECTED_AUDIO_EXTS)


def _is_cover_cleanable(name: str, rel_path: str) -> bool:
    """仅临时残留文件（.tmp/.part/.partial/.download）与 sep_cache 中间产物允许清理。"""
    if _is_cover_protected(name, rel_path):
        return False
    if name.lower().endswith(_TEMP_EXTS):
        return True
    return any(seg.lower() == "sep_cache" for seg in rel_path.split(os.sep))


def prune_cover_cache(
    cover_dir: str,
    max_mb: float = 500.0,
    max_age_days: int = 30,
    protected_paths=None,
    now_ts: float | None = None,
) -> dict:
    """清理翻唱曲库中的临时残留文件，绝不动正式翻唱成品音频。"""
    res = {"removed": 0, "freed_bytes": 0, "kept": 0, "remaining_mb": 0.0}
    if not cover_dir or not os.path.isdir(cover_dir):
        return res
    now = float(now_ts if now_ts is not None else time.time())
    cutoff = now - max(1, int(max_age_days)) * 86400.0
    max_bytes = max(0.0, float(max_mb)) * 1048576.0
    prot = {os.path.normcase(os.path.abspath(p)) for p in (protected_paths or []) if p}

    entries = []
    for cur, _dirs, files in os.walk(cover_dir, followlinks=False):
        for name in files:
            rel = os.path.relpath(cur, cover_dir)
            if not _is_cover_cleanable(name, rel):
                continue
            path = os.path.join(cur, name)
            try:
                st = os.stat(path, follow_symlinks=False)
                entries.append((st.st_mtime, st.st_size, os.path.abspath(path)))
            except OSError:
                pass

    entries.sort(key=lambda x: x[0])
    kept_bytes = sum(x[1] for x in entries)
    kept_count = len(entries)
    for mtime, size, path in entries:
        if os.path.normcase(path) in prot:
            continue
        # 10 分钟内新生成的文件绝不删
        if now - mtime < 600.0:
            continue
        expired = mtime < cutoff
        over_size = kept_bytes > max_bytes
        if not (expired or over_size):
            continue
        try:
            os.remove(path)
            res["removed"] += 1
            res["freed_bytes"] += size
            kept_count -= 1
            kept_bytes -= size
        except OSError:
            pass

    _remove_empty_subdirs(cover_dir)
    res["kept"] = kept_count
    res["remaining_mb"] = round(max(0, kept_bytes) / 1048576.0, 2)
    return res


def _remove_empty_subdirs(root: str) -> None:
    """自底向上清理 root 下已变空的子目录（不删 root 本身）。"""
    for cur, dirs, files in os.walk(root, topdown=False, followlinks=False):
        if os.path.abspath(cur) == os.path.abspath(root):
            continue
        try:
            if not os.listdir(cur):
                os.rmdir(cur)
        except OSError:
            pass


def collect_runtime_rss_mb() -> float:
    """读取当前进程 RSS（WorkingSetSize）并转为 MB；非 Windows 或失败返回 0.0。"""
    if os.name != "nt":
        return 0.0
    try:
        import ctypes
        from ctypes import wintypes

        class _PMC(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        pmc = _PMC()
        pmc.cb = ctypes.sizeof(_PMC)
        kernel32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [
            wintypes.HANDLE, ctypes.POINTER(_PMC), wintypes.DWORD]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        handle = kernel32.GetCurrentProcess()
        ok = psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb)
        if not ok:
            return 0.0
        return round(float(pmc.WorkingSetSize) / 1048576.0, 1)
    except Exception:
        return 0.0


def _check_9882(url: str) -> tuple[str, str]:
    try:
        health_url = (url or "http://127.0.0.1:9882").rstrip("/") + "/health"
        with urllib.request.urlopen(health_url, timeout=PROBE_HTTP_SHORT) as r:
            data = json.loads(r.read().decode("utf-8", errors="ignore") or "{}")
        if data.get("ok"):
            return ("ok", "就绪（模型已预热）") if data.get("loaded") else ("warn", "运行中（模型预热中…）")
        return "warn", "端口已响应但未就绪"
    except Exception:
        return "err", "未启动（可在聊天顶栏一键拉起）"


def run_health_checks(app) -> list[dict]:
    """执行 6 项核心能力健康体检，绝不暴露任何 API Key 明文。"""
    cfg = getattr(app, "cfg", {}) or {}
    items: list[dict] = []

    # 1. 聊天模型
    try:
        _base, key, model = app._chat_cfg() if hasattr(app, "_chat_cfg") else ("", "", "")
        if model and key:
            items.append({"name": "聊天模型", "status": "ok", "detail": f"已配置（{model}）"})
        else:
            items.append({"name": "聊天模型", "status": "err", "detail": "未配置模型或 API Key"})
    except Exception:
        items.append({"name": "聊天模型", "status": "warn", "detail": "读取配置失败"})

    # 2. 视觉模型
    vmodel = str(cfg.get("vision_active_model") or "").strip()
    vkey = str(cfg.get("vision_api_key") or "").strip()
    if vmodel and vkey:
        items.append({"name": "视觉看屏", "status": "ok", "detail": f"已配置（{vmodel}）"})
    elif vmodel:
        items.append({"name": "视觉看屏", "status": "warn", "detail": f"已选 {vmodel}，但未填视觉 Key"})
    else:
        items.append({"name": "视觉看屏", "status": "warn", "detail": "未配置视觉模型"})

    # 3. 语音引擎
    vcfg = app.voice_cfg() if hasattr(app, "voice_cfg") else (cfg.get("voice") or {})
    if not vcfg.get("enabled"):
        items.append({"name": "语音引擎", "status": "warn", "detail": "总开关未开启"})
    elif (vcfg.get("engine") or "edge") == "yin1":
        if os.environ.get("DFY_TEST_MODE") == "1":
            items.append({"name": "语音引擎", "status": "ok", "detail": "GPT-SoVITS(9882) 测试模式跳过探测"})
        else:
            st, desc = _check_9882(vcfg.get("gpt_url") or "")
            items.append({"name": "语音引擎", "status": st, "detail": f"GPT-SoVITS(9882) · {desc}"})
    else:
        items.append({"name": "语音引擎", "status": "ok", "detail": f"在线引擎（{vcfg.get('engine')}）"})

    # 4. 本地 OCR
    ocr = getattr(app, "_ocr_service", None)
    if ocr is None or not getattr(ocr, "enabled", False):
        items.append({"name": "本地取字", "status": "warn", "detail": "未开启"})
    elif getattr(ocr, "ready", False):
        items.append({"name": "本地取字", "status": "ok", "detail": "就绪"})
    else:
        items.append({"name": "本地取字", "status": "warn", "detail": f"状态：{getattr(ocr, 'phase', '未知')}"})

    # 5. 天气与城市
    city = str(cfg.get("city") or "").strip()
    st_obj = getattr(app, "state", None)
    w_snap = ((st_obj.data("weather") or {}).get("snapshot") if st_obj and hasattr(st_obj, "data") else None)
    if city and w_snap:
        items.append({
            "name": "天气定位",
            "status": "ok",
            "detail": f"{city} · {w_snap.get('description', '')} {w_snap.get('temperature', '')}°C",
        })
    elif city:
        items.append({"name": "天气定位", "status": "warn", "detail": f"城市已设（{city}），暂无缓存天气"})
    else:
        items.append({"name": "天气定位", "status": "warn", "detail": "未设置城市"})

    # 6. 语音与翻唱磁盘占用
    cache_mb = _fast_dir_bytes(os.path.join(C.DATA_VOICE_DIR, "cache")) / 1048576.0
    cover_mb = _fast_dir_bytes(C.DATA_VOICE_COVER_DIR) / 1048576.0
    total_mb = cache_mb + cover_mb
    disk_st = "ok" if total_mb < 600 else "warn"
    items.append({
        "name": "语音与翻唱占用",
        "status": disk_st,
        "detail": f"语音缓存 {cache_mb:.1f} MB · 翻唱曲库 {cover_mb:.1f} MB",
    })
    return items


def format_health_report(items: list[dict]) -> str:
    """将健康体检结果格式化为带红绿黄灯的易读多行文本。"""
    icons = {"ok": "🟢", "warn": "🟡", "err": "🔴"}
    lines = []
    for it in items or []:
        ic = icons.get(it.get("status"), "⚪")
        lines.append(f"{ic} {it.get('name', '')}：{it.get('detail', '')}")
    return "\n".join(lines)
