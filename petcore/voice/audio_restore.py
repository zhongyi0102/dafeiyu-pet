# -*- coding: utf-8 -*-
"""audio_restore.py — 语音/翻唱可选后处理修复增强（Resemble Enhance / AudioSR，纯逻辑零 Qt）。

定位与边界：
- 仅作增强后处理，不替换翻唱/语音合成主模型；主程序不引入 torch 等重依赖。
- 通过子进程调用隔离 venv 中的 Python 解释器运行内嵌 worker 脚本；解释器路径由参数
  ``python_exe`` 或环境变量 ``DFY_RESEMBLE_PYTHON`` / ``DFY_AUDIOSR_PYTHON`` 提供。
  模块不硬编码任何机器上的临时路径，缺失/失败/超时统一返回 ``(False, "原因")``，不抛异常。
- 可选模型路径：``DFY_RESEMBLE_MODEL_DIR``（Resemble ``enhancer_stage2`` 目录）、
  ``DFY_AUDIOSR_CKPT``（AudioSR 本地 ``pytorch_model.bin``）；为空时交由对应库默认下载/缓存。
- 采样率与声道说明：
  * Resemble Enhance：内部重采样为 44.1kHz 单声道；输出 44.1kHz / 16-bit PCM WAV。
    ``denoise_only=True`` 仅降噪（对干净参考音近似透传）；``denoise_only=False`` 为生成式增强
    （nfe 推理，会较大改变波形/音色，慎用于翻唱）。
  * AudioSR（0.0.7，basic/speech）：内部重采样为 48kHz，输入多声道仅取第 0 声道；输出 48kHz /
    16-bit PCM WAV，按输入时长裁剪（推理时内部按 5.12s 对齐补零）。本机实测（PyTorch
    2.1.1+cpu / Windows）在权重 5.75GB 的 ``load_state_dict`` 阶段触发 ``c10.dll`` 访问违例
    （0xC0000005）且未进入 DDIM 推理，因此默认 ``allow_cpu=False`` 要求 CUDA GPU；仅作 GPU
    可选项保留，不建议 CPU 主流程启用。
- 落盘安全：先写目标同目录临时文件，校验存在且非空后再 ``os.replace`` 覆盖目标；失败、超时或
  空输出都会清理半成品，不破坏已有目标文件，也允许 ``in_path == out_path`` 原地处理。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import uuid

__all__ = [
    "DEFAULT_AUDIOSR_DDIM_STEPS",
    "DEFAULT_AUDIOSR_TIMEOUT",
    "DEFAULT_RESEMBLE_TIMEOUT",
    "ENV_AUDIOSR_CKPT",
    "ENV_AUDIOSR_PYTHON",
    "ENV_RESEMBLE_MODEL_DIR",
    "ENV_RESEMBLE_PYTHON",
    "ENV_TTS_RESEMBLE_DENOISE",
    "audiosr_enhance",
    "maybe_resemble_denoise_bytes",
    "resemble_denoise",
]

ENV_RESEMBLE_PYTHON = "DFY_RESEMBLE_PYTHON"
ENV_AUDIOSR_PYTHON = "DFY_AUDIOSR_PYTHON"
ENV_RESEMBLE_MODEL_DIR = "DFY_RESEMBLE_MODEL_DIR"
ENV_AUDIOSR_CKPT = "DFY_AUDIOSR_CKPT"
ENV_TTS_RESEMBLE_DENOISE = "DFY_TTS_RESEMBLE_DENOISE"

DEFAULT_RESEMBLE_TIMEOUT = 180.0
DEFAULT_AUDIOSR_TIMEOUT = 300.0
DEFAULT_AUDIOSR_DDIM_STEPS = 20

# Resemble Enhance(0.0.1) Windows/离线兼容：
# 1) enhancer/train.py 无条件 import deepspeed，纯 CPU 推理时注入最小 stub 绕开训练依赖；
# 2) hparams.yaml 含 pathlib.PosixPath，Windows 下 OmegaConf.load 会抛 NotImplementedError。
_RESEMBLE_SCRIPT = r"""
import importlib.util, os, pathlib, sys, types
if os.name == "nt":
    pathlib.PosixPath = pathlib.WindowsPath

if importlib.util.find_spec("deepspeed") is None:
    ds = types.ModuleType("deepspeed"); ds.__path__ = []
    class DeepSpeedConfig:
        def __init__(self, *a, **k): pass
    ds.DeepSpeedConfig = DeepSpeedConfig
    ds.init_distributed = lambda *a, **k: None
    acc = types.ModuleType("deepspeed.accelerator")
    class _Acc:
        def communication_backend_name(self): return "gloo"
    acc.get_accelerator = lambda: _Acc()
    rt = types.ModuleType("deepspeed.runtime"); rt.__path__ = []
    eng = types.ModuleType("deepspeed.runtime.engine")
    class DeepSpeedEngine: pass
    eng.DeepSpeedEngine = DeepSpeedEngine
    ru = types.ModuleType("deepspeed.runtime.utils")
    ru.clip_grad_norm_ = lambda *a, **k: None
    ds.accelerator = acc; ds.runtime = rt; rt.engine = eng; rt.utils = ru
    sys.modules.update({"deepspeed": ds, "deepspeed.accelerator": acc,
                        "deepspeed.runtime": rt, "deepspeed.runtime.engine": eng,
                        "deepspeed.runtime.utils": ru})

import soundfile as sf
import torch
import torchaudio
from resemble_enhance.enhancer.inference import denoise, enhance

in_path, out_path, model_dir, denoise_only, nfe, threads = sys.argv[1:7]
if int(threads) > 0:
    torch.set_num_threads(int(threads))
dwav, sr = torchaudio.load(in_path)
if dwav.dim() == 2:
    dwav = dwav.mean(0) if dwav.shape[0] > 1 else dwav[0]
run_dir = pathlib.Path(model_dir) if model_dir else None
if denoise_only == "1":
    hwav, osr = denoise(dwav=dwav, sr=int(sr), device="cpu", run_dir=run_dir)
else:
    hwav, osr = enhance(dwav=dwav, sr=int(sr), device="cpu", nfe=int(nfe), run_dir=run_dir)
sf.write(out_path, hwav.detach().cpu().numpy(), int(osr), subtype="PCM_16")
print(f"SR={int(osr)} SAMPLES={len(hwav)}")
"""

# AudioSR(0.0.7) 推理：GPU (device="cuda")；实测 CPU 加载阶段 c10.dll 0xC0000005 崩溃，
# 默认要求 CUDA（allow_cpu=True 才放行 CPU 试探）；本地权重时 patch download_checkpoint 免联网；
# 不调用官方 save_wave（依赖 ffmpeg/ffprobe strip_silence），直接 soundfile 写 16-bit PCM 并裁回原时长。
_AUDIOSR_SCRIPT = r"""
import sys, torch
in_path, out_path, ckpt_path, model_name, ddim_steps, guidance_scale, seed, threads, allow_cpu = sys.argv[1:10]
if allow_cpu != "1" and not torch.cuda.is_available():
    raise SystemExit(
        "ERROR: AudioSR requires CUDA GPU (CPU unsupported: c10.dll 0xC0000005 crash "
        "observed during load, ~5.75GB weights); pass allow_cpu=True to force CPU"
    )
import os
import soundfile as sf
import audiosr
import audiosr.pipeline as apipe

device = "cuda" if torch.cuda.is_available() else "cpu"
if int(threads) > 0:
    torch.set_num_threads(int(threads))
if ckpt_path:
    apipe.download_checkpoint = lambda name: ckpt_path
try:
    torch.set_float32_matmul_precision("high")
except Exception:
    pass

model = audiosr.build_model(model_name=model_name, device=device)
wave = audiosr.super_resolution(
    model, in_path, seed=int(seed), ddim_steps=int(ddim_steps),
    guidance_scale=float(guidance_scale),
)
arr = wave
while getattr(arr, "ndim", 1) > 1:
    arr = arr[0]
info = sf.info(in_path)
target = int(round(info.frames / float(info.samplerate) * 48000))
if target > 0 and len(arr) > target:
    arr = arr[:target]
sf.write(out_path, arr, 48000, subtype="PCM_16")
print(f"SR=48000 SAMPLES={len(arr)}")
"""


def _tail_text(text: str, limit: int = 260) -> str:
    """压缩换行并截取尾部，避免把大段 traceback 拼进返回原因。"""
    flat = " ".join((text or "").split())
    return flat[-limit:] if len(flat) > limit else flat


def _resolve_python(python_exe: str, env_name: str, tool: str) -> tuple[str, str]:
    """解析解释器路径：显式参数 > 环境变量 > PATH；找不到返回 ('', 原因)。"""
    raw = str(python_exe or "").strip() or os.environ.get(env_name, "").strip()
    if not raw:
        return "", f"未配置 {tool} 解释器：请传入 python_exe 或设置环境变量 {env_name}"
    if os.path.isfile(raw):
        return os.path.abspath(raw), ""
    if os.sep not in raw and (os.altsep is None or os.altsep not in raw):
        found = shutil.which(raw)
        if found:
            return os.path.abspath(found), ""
    return "", f"找不到 {tool} Python 解释器: {raw}"


def _validate_paths(in_path: str, out_path: str, tool: str) -> tuple[str, str, str]:
    """校验输入/输出路径并准备输出目录，返回 (in_abs, out_abs, err)。"""
    raw_in = str(in_path or "").strip()
    raw_out = str(out_path or "").strip()
    in_abs = os.path.abspath(raw_in) if raw_in else ""
    out_abs = os.path.abspath(raw_out) if raw_out else ""
    if not in_abs or not os.path.isfile(in_abs):
        return in_abs, out_abs, f"{tool} 输入音频不存在: {in_path}"
    try:
        if os.path.getsize(in_abs) <= 0:
            return in_abs, out_abs, f"{tool} 输入音频为空: {in_path}"
    except OSError as ex:
        return in_abs, out_abs, f"{tool} 无法读取输入音频: {ex}"
    if not out_abs:
        return in_abs, out_abs, f"{tool} 输出路径为空"
    try:
        os.makedirs(os.path.dirname(out_abs) or ".", exist_ok=True)
    except OSError as ex:
        return in_abs, out_abs, f"{tool} 无法创建输出目录: {ex}"
    return in_abs, out_abs, ""


def _run_worker(
    python_exe: str,
    script: str,
    args: list[str],
    *,
    timeout: float,
    tool: str,
) -> tuple[subprocess.CompletedProcess | None, str]:
    """启动隔离 Python 子进程运行 worker 脚本；超时/启动失败返回 (None, 原因)。"""
    cmd = [python_exe, "-u", "-X", "utf8", "-c", script, *args]
    env = os.environ.copy()
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYTHONUTF8", "1")
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
            creationflags=creationflags,
        )
    except subprocess.TimeoutExpired:
        return None, f"{tool} 子进程超时（>{timeout:g}s）"
    except (OSError, ValueError) as ex:
        return None, f"{tool} 子进程启动失败: {ex}"
    return proc, ""


def _parse_timeout(timeout: float, tool: str) -> tuple[float, str]:
    try:
        val = float(timeout)
    except (TypeError, ValueError):
        return 0.0, f"{tool} timeout 无效: {timeout!r}"
    if val <= 0:
        return 0.0, f"{tool} timeout 必须大于 0: {val}"
    return val, ""


def _execute_to_target(
    python_exe: str,
    env_name: str,
    script: str,
    args_suffix: list[str],
    in_path: str,
    out_path: str,
    *,
    timeout: float,
    tool: str,
) -> tuple[bool, str]:
    """公共流程：校验 -> 子进程写临时文件 -> 非空校验 -> 原子替换 -> 失败清理。"""
    py_abs, err = _resolve_python(python_exe, env_name, tool)
    if err:
        return False, err
    t_val, err = _parse_timeout(timeout, tool)
    if err:
        return False, err
    in_abs, out_abs, err = _validate_paths(in_path, out_path, tool)
    if err:
        return False, err
    # 保持 .wav 后缀，方便 torchaudio/soundfile 依据扩展名或格式正确落盘
    tmp_path = os.path.join(
        os.path.dirname(out_abs) or ".",
        f".{os.path.basename(out_abs)}.{uuid.uuid4().hex[:10]}.tmp.wav",
    )
    try:
        proc, err = _run_worker(
            py_abs, script, [in_abs, tmp_path, *args_suffix], timeout=t_val, tool=tool
        )
        if err:
            return False, err
        if proc is None:
            return False, f"{tool} 子进程未返回结果"
        if proc.returncode != 0:
            detail = _tail_text(proc.stderr or proc.stdout) or "无错误输出"
            return False, f"{tool} 子进程失败(rc={proc.returncode}): {detail}"
        if not os.path.isfile(tmp_path):
            return False, f"{tool} 子进程未生成输出文件"
        size = os.path.getsize(tmp_path)
        if size <= 0:
            return False, f"{tool} 输出文件为空"
        os.replace(tmp_path, out_abs)
        return True, f"{tool} 完成: {out_abs} ({size} bytes)"
    except OSError as ex:
        return False, f"{tool} 落盘失败: {ex}"
    except Exception as ex:
        return False, f"{tool} 未预期错误: {type(ex).__name__}: {ex}"
    finally:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass


def resemble_denoise(
    in_path: str,
    out_path: str,
    *,
    python_exe: str = "",
    timeout: float = DEFAULT_RESEMBLE_TIMEOUT,
    denoise_only: bool = True,
    model_dir: str = "",
    nfe: int = 32,
    threads: int = 0,
) -> tuple[bool, str]:
    """用 Resemble Enhance 处理音频（默认仅降噪；输出 44.1kHz 单声道 16-bit PCM WAV）。

    参数：
    - python_exe / DFY_RESEMBLE_PYTHON：安装了 ``resemble-enhance`` 的隔离 Python 解释器。
    - denoise_only=True 走 denoiser（保真、快）；False 走完整 CFM enhancer（音色变化大）。
    - model_dir / DFY_RESEMBLE_MODEL_DIR：``enhancer_stage2`` 权重目录；为空走库默认。
    返回 ``(ok, message)``，不抛未捕获异常。
    """
    tool = "Resemble Enhance"
    m_dir = str(model_dir or "").strip() or os.environ.get(ENV_RESEMBLE_MODEL_DIR, "").strip()
    if m_dir:
        if not os.path.isdir(m_dir):
            return False, f"{tool} 模型目录不存在: {m_dir}"
        m_dir = os.path.abspath(m_dir)
    try:
        nfe_val = int(nfe)
        threads_val = int(threads)
    except (TypeError, ValueError):
        return False, f"{tool} nfe/threads 参数无效"
    if nfe_val <= 0:
        return False, f"{tool} nfe 必须大于 0: {nfe_val}"
    args_suffix = [m_dir, "1" if denoise_only else "0", str(nfe_val), str(max(0, threads_val))]
    return _execute_to_target(
        python_exe,
        ENV_RESEMBLE_PYTHON,
        _RESEMBLE_SCRIPT,
        args_suffix,
        in_path,
        out_path,
        timeout=timeout,
        tool=f"{tool}（{'denoise_only' if denoise_only else 'enhance'}）",
    )


def audiosr_enhance(
    in_path: str,
    out_path: str,
    *,
    python_exe: str = "",
    ddim_steps: int = DEFAULT_AUDIOSR_DDIM_STEPS,
    timeout: float = DEFAULT_AUDIOSR_TIMEOUT,
    model_name: str = "basic",
    ckpt_path: str = "",
    guidance_scale: float = 3.5,
    seed: int = 42,
    threads: int = 0,
    allow_cpu: bool = False,
) -> tuple[bool, str]:
    """用 AudioSR(0.0.7) 做 48kHz 音频超分（扩散推理，权重 5.75GB）。

    实测说明：本机 PyTorch 2.1.1+cpu（Windows）在模型加载阶段于 ``c10.dll`` 发生访问违例
    （0xC0000005），未能进入 DDIM 推理；因此默认 ``allow_cpu=False`` 要求 CUDA GPU。
    仅在确有 GPU 环境或愿意自行排查 CPU 构建问题时启用。

    参数：
    - python_exe / DFY_AUDIOSR_PYTHON：安装了 ``audiosr==0.0.7`` 的隔离 Python 解释器。
    - ddim_steps：DDIM 采样步数（越小越快，质量下降）。
    - model_name：``basic``（通用/music）或 ``speech``。
    - ckpt_path / DFY_AUDIOSR_CKPT：本地 ``pytorch_model.bin``；为空走 ``hf_hub_download``。
    - allow_cpu=False（默认）：无 CUDA 时子进程立即失败并返回提示；True 才允许 CPU 试探。
    返回 ``(ok, message)``，不抛未捕获异常。
    """
    tool = "AudioSR"
    name = str(model_name or "basic").strip().lower()
    if name not in ("basic", "speech"):
        return False, f"{tool} 不支持的 model_name: {model_name!r}（仅支持 basic/speech）"
    try:
        steps_val = int(ddim_steps)
        gs_val = float(guidance_scale)
        seed_val = int(seed)
        threads_val = int(threads)
    except (TypeError, ValueError):
        return False, f"{tool} ddim_steps/guidance_scale/seed/threads 参数无效"
    if steps_val <= 0 or steps_val > 200:
        return False, f"{tool} ddim_steps 必须在 1..200 之间: {steps_val}"
    ckpt = str(ckpt_path or "").strip() or os.environ.get(ENV_AUDIOSR_CKPT, "").strip()
    if ckpt:
        if not os.path.isfile(ckpt):
            return False, f"{tool} 权重文件不存在: {ckpt}"
        ckpt = os.path.abspath(ckpt)
    args_suffix = [
        ckpt,
        name,
        str(steps_val),
        str(gs_val),
        str(seed_val),
        str(max(0, threads_val)),
        "1" if allow_cpu else "0",
    ]
    return _execute_to_target(
        python_exe,
        ENV_AUDIOSR_PYTHON,
        _AUDIOSR_SCRIPT,
        args_suffix,
        in_path,
        out_path,
        timeout=timeout,
        tool=tool,
    )


def _env_truthy(value) -> bool:
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def maybe_resemble_denoise_bytes(
    wav_bytes: bytes,
    *,
    python_exe: str = "",
    timeout: float = 60.0,
) -> bytes:
    """TTS 可选 Resemble denoise_only：仅 DFY_TTS_RESEMBLE_DENOISE 开启且可用时处理，失败返回原字节。"""
    if not wav_bytes or not _env_truthy(os.environ.get(ENV_TTS_RESEMBLE_DENOISE, "")):
        return wav_bytes
    try:
        tmp_root = (
            os.environ.get("RVC_TMP_DIR", "").strip()
            or os.environ.get("DFY_TTS_TMP_DIR", "").strip()
            or None
        )
        with tempfile.TemporaryDirectory(prefix="dfy_resemble_", dir=tmp_root) as td:
            in_p = os.path.join(td, "in.wav")
            out_p = os.path.join(td, "out.wav")
            with open(in_p, "wb") as f:
                f.write(wav_bytes)
            ok, _msg = resemble_denoise(
                in_p, out_p, python_exe=python_exe, timeout=timeout, denoise_only=True
            )
            if ok and os.path.isfile(out_p):
                with open(out_p, "rb") as f:
                    data = f.read()
                if len(data) > 100:
                    return data
    except Exception:
        pass
    return wav_bytes
