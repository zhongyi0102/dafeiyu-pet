# -*- coding: utf-8 -*-
"""vocal_separator.py — 本地翻唱人声分离策略与回退决策（纯逻辑零 Qt）。

本地分离统一走 rvc311 内已安装的 audio-separator（MIT）；默认保留旧 UVR-MDX-NET-Voc_FT（ONNX +
DirectML），并提供可选增强引擎（CPU 实测偏慢，默认保守不开启，支持失败/缺失/超时自动回退）：

| 引擎 | 模型 | 大小 | 23s 实测（20s 副歌+pad） | 公开 40 曲中位 SDR（人声/伴奏） |
|---|---|---|---|---|
| uvr（默认） | UVR-MDX-NET-Voc_FT.onnx | 67 MB | DirectML 13.8s（分离 5-8s）/ CPU 27.3s | 10.15 / 15.43 |
| mdx23c | MDX23C-8KFFT-InstVoc_HQ.ckpt + yaml | 448 MB | CPU 8 线程 overlap=2: 68.2s | 10.56 / 15.83 |
| bs_roformer | model_bs_roformer_ep_368_sdr_12.9628.ckpt + yaml | 639 MB | CPU 16 线程 overlap=2: 178.8s | 12.10 / 16.31 |

环境变量开关：
  - DFY_VOCAL_SEP_ENGINE: auto(默认→uvr 保守) | uvr | mdx23c | bs_roformer（别名 roformer）
  - DFY_VOCAL_SEP_MODEL: 覆盖模型文件名
  - DFY_VOCAL_SEP_YAML: 覆盖 MDXC/Roformer 的 yaml 配置文件名
  - DFY_VOCAL_SEP_MODEL_DIR: 覆盖模型目录（默认 voice-server/models/uvr）
  - DFY_VOCAL_SEP_FALLBACK: 1(默认，增强失败/缺失/超时自动回退旧 UVR) | 0
  - DFY_VOCAL_SEP_OVERLAP: 覆盖增强引擎 overlap（默认 2；原 yaml 为 8/4，CPU 上过慢）
  - DFY_VOCAL_SEP_TIMEOUT: 覆盖增强子进程超时秒数（mdx23c 默认 180，bs_roformer 默认 420）
  - DFY_VOCAL_SEP_THREADS: 覆盖 torch CPU 线程数（默认按物理核数，上限 8）
  - DFY_UVR_MODEL / DFY_UVR_SEGMENT / DFY_UVR_DEVICE / DFY_UVR_THREADS: 沿用旧 baseline 开关
"""
from __future__ import annotations

import os
import wave

BASELINE_ENGINE = "uvr"
BASELINE_MODEL = "UVR-MDX-NET-Voc_FT.onnx"
ENGINE_AUTO = "auto"
# 实测：23s 音频 CPU 上 mdx23c 68s、bs_roformer 179s，均超 30~60s 交互预算且增益不稳定 → 默认保守
AUTO_DEFAULT_ENGINE = BASELINE_ENGINE
DEFAULT_TIMEOUT_SEC = 180.0
DEFAULT_BS_TIMEOUT_SEC = 420.0
MIN_STEM_BYTES = 1000

ENGINE_SPECS = {
    "mdx23c": {
        "model": "MDX23C-8KFFT-InstVoc_HQ.ckpt",
        "yaml_config": "model_2_stem_full_band_8k.yaml",
        "arch": "mdxc",
        "overlap": 2,
        "timeout_sec": DEFAULT_TIMEOUT_SEC,
        "params": {
            "segment_size": 256,
            "override_model_segment_size": True,
            "batch_size": 1,
            "pitch_shift": 0,
        },
    },
    "bs_roformer": {
        "model": "model_bs_roformer_ep_368_sdr_12.9628.ckpt",
        "yaml_config": "model_bs_roformer_ep_368_sdr_12.9628.yaml",
        "arch": "roformer",
        "overlap": 2,
        "timeout_sec": DEFAULT_BS_TIMEOUT_SEC,
        "params": {
            "segment_size": 256,
            "override_model_segment_size": False,
            "batch_size": 1,
            "pitch_shift": 0,
        },
    },
}

ENGINE_ALIASES = {
    "": ENGINE_AUTO,
    "auto": ENGINE_AUTO,
    "uvr": "uvr",
    "uvr5": "uvr",
    "voc_ft": "uvr",
    "baseline": "uvr",
    "off": "uvr",
    "0": "uvr",
    "none": "uvr",
    "mdx23c": "mdx23c",
    "mdxc": "mdx23c",
    "mdx23c_hq": "mdx23c",
    "bs_roformer": "bs_roformer",
    "roformer": "bs_roformer",
    "bs-roformer": "bs_roformer",
    "bsroformer": "bs_roformer",
    "viperx": "bs_roformer",
}


def _repo_root():
    """项目根目录（按 __file__ 推导，不写死盘符）。"""
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def default_model_dir(env=None):
    """模型目录：DFY_VOCAL_SEP_MODEL_DIR > <root>/voice-server/models/uvr。"""
    env = os.environ if env is None else env
    custom = (env.get("DFY_VOCAL_SEP_MODEL_DIR") or "").strip()
    if custom:
        return custom
    return os.path.join(_repo_root(), "voice-server", "models", "uvr")


def _env_bool(env, key, default=True):
    raw = (env.get(key) or "").strip().lower()
    if not raw:
        return bool(default)
    return raw not in ("0", "false", "no", "off")


def _env_int(env, key, default, minimum=1):
    raw = (env.get(key) or "").strip()
    if not raw:
        return int(default)
    try:
        val = int(float(raw))
    except (TypeError, ValueError):
        return int(default)
    return val if val >= minimum else int(default)


def _env_float(env, key, default, minimum=0.1):
    raw = (env.get(key) or "").strip()
    if not raw:
        return float(default)
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return float(default)
    return val if val >= minimum else float(default)


def default_threads(env=None):
    """torch/ONNX 线程数：DFY_VOCAL_SEP_THREADS > 物理核数（上限 8）。"""
    env = os.environ if env is None else env
    explicit = _env_int(env, "DFY_VOCAL_SEP_THREADS", 0, minimum=1)
    if explicit > 0:
        return explicit
    logical = os.cpu_count() or 4
    phys = max(1, logical // 2) if logical >= 4 else logical
    return min(8, phys)


def normalize_engine(raw):
    """把引擎名/别名归一化为 auto|uvr|mdx23c|bs_roformer；未知返回 None。"""
    key = str(raw or "").strip().lower()
    return ENGINE_ALIASES.get(key)


def infer_engine_from_model(model_filename):
    """按模型文件名推断增强引擎（供 DFY_VOCAL_SEP_MODEL 单独指定时使用）。"""
    low = os.path.basename(str(model_filename or "")).lower()
    if "mdx23c" in low:
        return "mdx23c"
    if "roformer" in low:
        return "bs_roformer"
    return ""


def probe_duration_sec(src_path):
    """读取 WAV 时长（秒）；非 WAV 或失败返回 None（按长曲保守处理）。"""
    try:
        if str(src_path or "").lower().endswith(".wav"):
            with wave.open(str(src_path), "rb") as w:
                sr = int(w.getframerate())
                frames = int(w.getnframes())
                if sr > 0 and frames > 0:
                    return float(frames) / float(sr)
    except (OSError, EOFError, wave.Error):
        return None
    return None


def check_model_files(model_dir, model_filename, yaml_config=""):
    """检查模型与可选 yaml 是否存在且非空，返回 (model_ok, yaml_ok, model_path, yaml_path)。"""
    model_path = os.path.join(str(model_dir), str(model_filename))
    yaml_path = os.path.join(str(model_dir), str(yaml_config)) if yaml_config else ""
    model_ok = os.path.isfile(model_path) and os.path.getsize(model_path) > 0
    yaml_ok = True
    if yaml_config:
        yaml_ok = os.path.isfile(yaml_path) and os.path.getsize(yaml_path) > 0
    return model_ok, yaml_ok, model_path, yaml_path


def available_enhanced_engines(model_dir=None):
    """返回模型目录里可直接运行的增强引擎名列表。"""
    mdir = model_dir or default_model_dir()
    ready = []
    for engine, spec in ENGINE_SPECS.items():
        m_ok, y_ok, _, _ = check_model_files(mdir, spec["model"], spec["yaml_config"])
        if m_ok and y_ok:
            ready.append(engine)
    return ready


def _baseline_plan(requested, uvr_model, model_dir, fallback_enabled, duration, reason, env=None):
    m_ok, _, m_path, _ = check_model_files(model_dir, uvr_model)
    return {
        "requested_engine": requested,
        "engine": BASELINE_ENGINE,
        "is_enhanced": False,
        "arch": "mdx",
        "model": uvr_model,
        "enhanced_model": "",
        "yaml_config": "",
        "params": {},
        "overlap": 0,
        "timeout_sec": 0.0,
        "threads": default_threads(env),
        "model_dir": model_dir,
        "model_exists": m_ok,
        "model_path": m_path,
        "yaml_path": "",
        "fallback_enabled": fallback_enabled,
        "fallback_model": uvr_model,
        "duration_sec": duration,
        "reason": reason,
    }


def _enhanced_plan(requested, engine, env, model_dir, uvr_model, fallback_enabled, duration):
    spec = ENGINE_SPECS[engine]
    custom_model = (env.get("DFY_VOCAL_SEP_MODEL") or "").strip()
    custom_yaml = (env.get("DFY_VOCAL_SEP_YAML") or "").strip()
    model_name = custom_model or spec["model"]
    yaml_name = custom_yaml or spec["yaml_config"]
    m_ok, y_ok, m_path, y_path = check_model_files(model_dir, model_name, yaml_name)
    ready = bool(m_ok and y_ok)
    fallback_used = (not ready) and fallback_enabled
    overlap = _env_int(env, "DFY_VOCAL_SEP_OVERLAP", spec["overlap"])
    if ready:
        reason = "增强引擎就绪（%s，overlap=%s）" % (engine, overlap)
    elif fallback_enabled:
        missing = model_name if not m_ok else yaml_name
        reason = "增强模型缺失(%s)，自动回退旧 UVR" % missing
    else:
        missing = model_name if not m_ok else yaml_name
        reason = "增强模型缺失(%s)且已禁用回退" % missing

    if fallback_used:
        base = _baseline_plan(requested, uvr_model, model_dir, fallback_enabled, duration, reason, env=env)
        base["enhanced_model"] = model_name
        base["yaml_config"] = yaml_name
        return base

    params = dict(spec["params"])
    params["overlap"] = overlap
    timeout_sec = _env_float(env, "DFY_VOCAL_SEP_TIMEOUT", spec["timeout_sec"])
    threads = default_threads(env)
    return {
        "requested_engine": requested,
        "engine": engine,
        "is_enhanced": True,
        "arch": spec["arch"],
        "model": model_name,
        "enhanced_model": model_name,
        "yaml_config": yaml_name,
        "params": params,
        "overlap": overlap,
        "timeout_sec": timeout_sec,
        "threads": threads,
        "model_dir": model_dir,
        "model_exists": ready,
        "model_path": m_path,
        "yaml_path": y_path,
        "fallback_enabled": fallback_enabled,
        "fallback_model": uvr_model,
        "duration_sec": duration,
        "reason": reason,
    }


def plan_separation(src_path, env=None, model_dir=None, force_engine=None):
    """根据环境变量与模型文件状态生成分离计划（纯逻辑，不导入 torch/audio-separator）。"""
    env = os.environ if env is None else env
    mdir = model_dir or default_model_dir(env)
    uvr_model = (env.get("DFY_UVR_MODEL") or BASELINE_MODEL).strip() or BASELINE_MODEL
    fallback_enabled = _env_bool(env, "DFY_VOCAL_SEP_FALLBACK", True)
    duration = probe_duration_sec(src_path)

    raw = force_engine if force_engine else env.get("DFY_VOCAL_SEP_ENGINE", ENGINE_AUTO)
    raw_low = str(raw or "").strip().lower()
    normalized = normalize_engine(raw_low)
    if normalized is None:
        reason = "未知引擎 %r，回退旧 UVR" % raw_low
        base = _baseline_plan(raw_low, uvr_model, mdir, fallback_enabled, duration, reason, env=env)
        base["requested_engine"] = raw_low
        return base

    if normalized == ENGINE_AUTO:
        custom_model = (env.get("DFY_VOCAL_SEP_MODEL") or "").strip()
        inferred = infer_engine_from_model(custom_model) if custom_model else ""
        target = inferred or AUTO_DEFAULT_ENGINE
        if target == BASELINE_ENGINE:
            reason = "auto→uvr（CPU 强模型实测超预算，默认保守；可设 DFY_VOCAL_SEP_ENGINE=mdx23c|bs_roformer）"
            base = _baseline_plan(ENGINE_AUTO, uvr_model, mdir, fallback_enabled, duration, reason, env=env)
            return base
        plan = _enhanced_plan(ENGINE_AUTO, target, env, mdir, uvr_model, fallback_enabled, duration)
        return plan

    if normalized == BASELINE_ENGINE:
        reason = "显式指定旧 UVR 基线" if str(raw or "").strip() else "默认旧 UVR 基线"
        base = _baseline_plan(normalized, uvr_model, mdir, fallback_enabled, duration, reason, env=env)
        return base

    return _enhanced_plan(normalized, normalized, env, mdir, uvr_model, fallback_enabled, duration)


def child_command(python_exe, script_path, src, out_dir, engine):
    """构造增强分离子进程命令行（内部 --engine-child 模式）。"""
    return [
        str(python_exe), "-u", os.path.abspath(script_path),
        str(src), str(out_dir), "--engine-child", str(engine),
    ]


def valid_output_names(lines, directory):
    """从子进程 stdout 行中提取真实存在且非空的 stem 文件名列表。"""
    out = []
    seen = set()
    for line in lines or []:
        base = os.path.basename(str(line or "").strip())
        if not base or base in seen:
            continue
        if not base.lower().endswith((".wav", ".flac", ".mp3")):
            continue
        path = os.path.join(str(directory), base)
        try:
            if os.path.isfile(path) and os.path.getsize(path) > MIN_STEM_BYTES:
                out.append(base)
                seen.add(base)
        except OSError:
            continue
    return out


def summarize_plan(plan):
    """生成适合 stderr 日志的一行计划摘要。"""
    if not plan:
        return "[vocal_sep] plan=None"
    parts = [
        "engine=%s" % plan.get("engine", "?"),
        "arch=%s" % plan.get("arch", "?"),
        "model=%s" % os.path.basename(str(plan.get("model", ""))),
        "fallback=%s" % ("on" if plan.get("fallback_enabled") else "off"),
    ]
    if plan.get("duration_sec") is not None:
        parts.append("dur=%.1fs" % float(plan["duration_sec"]))
    if plan.get("is_enhanced"):
        parts.append("overlap=%s" % plan.get("overlap"))
        parts.append("timeout=%.0fs" % float(plan.get("timeout_sec") or 0.0))
    if plan.get("reason"):
        parts.append("reason=%s" % plan.get("reason"))
    return "[vocal_sep] " + " | ".join(parts)
