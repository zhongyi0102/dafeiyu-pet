# -*- coding: utf-8 -*-
r"""_separate.py — UVR5 人声分离（命令行，供 cover.py 调用）

用法：python _separate.py <音频文件> <输出目录>

## 为什么显式指定 segment_size

HQ 模型默认 `segment_size=256`。处理 5 分钟以上的整首歌时，
中间张量会累积到几 GB，onnxruntime 直接报
`bad allocation` / `MemoryError: Unable to allocate 109 MiB`，
分离必然失败（实测 320 秒的歌 100% 挂）。

改成 128 后：分段更小、内存峰值降一半，实测 320 秒的歌
214 秒分离完成，产物正常。代价是略慢一点，但能跑完。

可用环境变量 `DFY_UVR_SEGMENT` 覆盖（机器内存很足时调回 256 更快）。

## 可选增强引擎（默认保守仍走旧 UVR-MDX-NET-Voc_FT）

策略与实测见 petcore/voice/vocal_separator.py：
  - DFY_VOCAL_SEP_ENGINE=mdx23c | bs_roformer 启用更强模型（CPU 较慢，子进程 + 超时保护）
  - 模型缺失 / 子进程失败 / 超时自动回退旧 UVR（可用 DFY_VOCAL_SEP_FALLBACK=0 关闭回退）
"""
import argparse
import importlib.util
import os
import shutil
import subprocess
import sys


def _default_uvr_threads():
    """默认按物理核数自适应（上限 8），保留 DFY_UVR_THREADS 环境变量覆盖。"""
    env = (os.environ.get("DFY_UVR_THREADS") or "").strip()
    if env:
        return env
    logical = os.cpu_count() or 4
    phys = max(1, logical // 2) if logical >= 4 else logical
    return str(min(8, phys))


# 在任何 torch / onnxruntime 导入之前限制线程数，防止高核数 Windows 原生内存池崩溃 (0xC0000005)
_UVR_THREADS = _default_uvr_threads()
_SEP_THREADS = (os.environ.get("DFY_VOCAL_SEP_THREADS") or "").strip() or _UVR_THREADS
for _k in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS",
           "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_k, _SEP_THREADS)

# 默认分段：CPU 用 128 防长歌 bad allocation；DirectML 匹配 Voc_FT 原生 dim_t=256 避免回退 PyTorch
DEFAULT_SEGMENT = 128
DEFAULT_DML_SEGMENT = 256
DEFAULT_OVERLAP = 0.35
DEFAULT_MODEL = "UVR-MDX-NET-Voc_FT.onnx"
_ORT_DISABLE_MEM_PATTERN = False


def _can_use_directml():
    """DFY_UVR_DEVICE 非 cpu 且 ORT 支持 DmlExecutionProvider 时返回 True。"""
    dev = (os.environ.get("DFY_UVR_DEVICE") or "").strip().lower()
    if dev == "cpu":
        return False
    try:
        import onnxruntime as ort
        return "DmlExecutionProvider" in (ort.get_available_providers() or [])
    except Exception:
        return False


def _disable_ort_mem_arena(disable_mem_pattern=False):
    """关闭 ONNX Runtime CPU memory arena（DirectML 模式下同时关闭 mem_pattern）。"""
    global _ORT_DISABLE_MEM_PATTERN
    _ORT_DISABLE_MEM_PATTERN = bool(disable_mem_pattern)
    try:
        import onnxruntime as ort
    except Exception:
        return
    if getattr(ort, "_dfy_arena_patched", False):
        return
    orig_cls = ort.SessionOptions

    def _patched_session_options(*args, **kwargs):
        opts = orig_cls(*args, **kwargs)
        opts.enable_cpu_mem_arena = False
        if _ORT_DISABLE_MEM_PATTERN:
            opts.enable_mem_pattern = False
            opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        return opts

    ort.SessionOptions = _patched_session_options
    ort._dfy_arena_patched = True


def _clean_vocals_wav(path, hp_hz=80.0, floor_db=-8.0):
    """分离后人声轨轻清理：80Hz 零相位高通 + 极轻软扩展器（静音谷压 -8dB，不做硬门控）。"""
    import wave
    import numpy as np
    from scipy import signal

    with wave.open(path, "rb") as w:
        sr = w.getframerate()
        ch = w.getnchannels()
        sw = w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if sw != 2 or not raw or sr < 4000:
        return
    a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if ch > 1:
        a = a.reshape(-1, ch)
    else:
        a = a.reshape(-1, 1)
    if a.shape[0] < 32:
        return

    # 1) 80Hz 零相位高通
    sos_hp = signal.butter(2, min(hp_hz, sr * 0.4), btype="high", fs=sr, output="sos")
    a = signal.sosfiltfilt(sos_hp, a, axis=0).astype(np.float32)

    # 2) 极轻软扩展器：按活跃 RMS 相对阈值识别静音谷，平滑压低 floor_db（默认 -8dB）
    mono = a.mean(axis=1)
    win = max(1, int(sr * 0.025))
    kernel = np.ones(win, dtype=np.float32) / float(win)
    env = np.sqrt(np.convolve(mono ** 2, kernel, mode="same") + 1e-12).astype(np.float32)
    p85 = float(np.percentile(env, 85))
    act_mask = env > max(0.008, p85 * 0.15)
    if np.any(act_mask):
        act_rms = float(np.sqrt(np.mean(env[act_mask] ** 2)))
        thr_hi = max(0.008, act_rms * 0.14)
        thr_lo = thr_hi * 0.35
        floor_gain = float(10.0 ** (floor_db / 20.0))
        # 平滑斜坡映射：env <= thr_lo -> floor_gain；env >= thr_hi -> 1.0
        t = np.clip((env - thr_lo) / max(1e-6, thr_hi - thr_lo), 0.0, 1.0)
        # S-curve 平滑避免抽吸
        smooth_t = t * t * (3.0 - 2.0 * t)
        gain = (floor_gain + (1.0 - floor_gain) * smooth_t).astype(np.float32)
        sm_win = max(1, int(sr * 0.030))
        gain = np.convolve(gain, np.ones(sm_win, dtype=np.float32) / float(sm_win), mode="same").astype(np.float32)
        a = a * gain[:, None]

    pcm = np.clip(a * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(path, "wb") as w:
        w.setnchannels(ch)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def _model_dir():
    """UVR 模型目录（按 __file__ 推导，不写死盘符）。"""
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "voice-server", "models", "uvr")


def _run_separate(sep_cls, model_dir, out_dir, model, segment, src,
                  use_directml=False):
    """实例化 Separator 并执行分离（纯 onnxruntime-directml 场景直接注入 provider）。"""
    sep = sep_cls(
        model_file_dir=model_dir,
        output_dir=out_dir,
        output_format="wav",
        # segment_size 必须放在 mdx_params 里；顶层传会被拒
        mdx_params={
            "segment_size": segment,
            "batch_size": 1,
            "overlap": DEFAULT_OVERLAP,
            "hop_length": 1024,
        },
    )
    if use_directml:
        sep.onnx_execution_provider = ["DmlExecutionProvider", "CPUExecutionProvider"]
    else:
        sep.onnx_execution_provider = ["CPUExecutionProvider"]
    sep.load_model(model_filename=model)
    return sep.separate(src)


def _policy_path():
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "petcore", "voice", "vocal_separator.py")


def _load_policy():
    """直接按文件路径加载纯逻辑策略模块（避免 petcore.voice.__init__ 引入 Qt 依赖）。"""
    path = _policy_path()
    spec = importlib.util.spec_from_file_location("dfy_vocal_separator", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _pick_output_stems(outs, out_dir):
    """从 audio-separator 返回路径中挑出人声/伴奏文件。"""
    vocals = inst = ""
    for o in outs or []:
        base = os.path.basename(str(o))
        p = o if os.path.isabs(str(o)) else os.path.join(out_dir, base)
        if not os.path.isfile(p):
            continue
        low = base.lower()
        if ("vocal" in low or "dry" in low) and "instrument" not in low:
            vocals = p
        elif "instrument" in low or "other" in low:
            inst = p
    return vocals, inst


def _run_enhanced_child(src, out_dir, plan, policy):
    """在独立子进程内执行增强模型（MDX23C / BS-Roformer），退出即归还内存。"""
    engine = str(plan.get("engine") or "")
    model_dir = plan.get("model_dir") or _model_dir()
    model = plan.get("model") or ""
    yaml_cfg = plan.get("yaml_config") or ""
    m_ok, y_ok, m_path, y_path = policy.check_model_files(model_dir, model, yaml_cfg)
    if not (m_ok and y_ok):
        print("找不到增强模型: %s / %s" % (m_path, y_path), file=sys.stderr)
        return 1

    threads = int(plan.get("threads") or _UVR_THREADS)
    for k in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS",
              "NUMEXPR_NUM_THREADS"):
        os.environ[k] = str(threads)
    try:
        import torch
        torch.set_num_threads(threads)
    except Exception:
        pass
    try:
        from audio_separator.separator import Separator
    except Exception as ex:
        print("audio-separator 未安装: %s" % ex, file=sys.stderr)
        return 1

    params = dict(plan.get("params") or {})
    print("[vocal_sep] enhanced engine=%s model=%s arch=%s overlap=%s threads=%s"
          % (engine, os.path.basename(model), plan.get("arch"),
             plan.get("overlap"), threads), file=sys.stderr)
    try:
        sep = Separator(
            model_file_dir=model_dir,
            output_dir=out_dir,
            output_format="wav",
            mdxc_params=params,
        )
        sep.onnx_execution_provider = ["CPUExecutionProvider"]
        sep.load_model(model_filename=model)
        outs = sep.separate(src)
    except Exception as ex:
        print("增强分离失败: %s: %s" % (type(ex).__name__, ex), file=sys.stderr)
        return 1

    vocals, _inst = _pick_output_stems(outs, out_dir)
    if vocals:
        try:
            _clean_vocals_wav(vocals)
        except Exception as ex:
            print("人声轻清理跳过: %s" % ex, file=sys.stderr)

    printed = []
    for o in outs or []:
        base = os.path.basename(str(o))
        p = o if os.path.isabs(str(o)) else os.path.join(out_dir, base)
        if os.path.isfile(p):
            printed.append(base)
            print(base)
    if not printed or not vocals:
        print("增强分离未产出有效人声/伴奏", file=sys.stderr)
        return 1
    return 0


def _run_enhanced_with_fallback(src, out_dir, plan, policy):
    """尝试增强子进程；成功返回 True，失败/超时返回 False 由调用方回退旧 UVR。"""
    engine = str(plan.get("engine") or "")
    tmp_dir = os.path.join(out_dir, "_enh_%s_tmp" % os.getpid())
    shutil.rmtree(tmp_dir, ignore_errors=True)
    os.makedirs(tmp_dir, exist_ok=True)
    cmd = policy.child_command(sys.executable, __file__, src, tmp_dir, engine)
    timeout = float(plan.get("timeout_sec") or 180.0)
    child_env = dict(os.environ)
    child_env["DFY_VOCAL_SEP_FALLBACK"] = "0"
    try:
        r = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, env=child_env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        print("增强分离超时（%.0fs, engine=%s），回退旧 UVR" % (timeout, engine),
              file=sys.stderr)
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return False
    except Exception as ex:
        print("增强分离子进程异常: %s: %s" % (type(ex).__name__, ex), file=sys.stderr)
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return False

    if r.returncode != 0:
        tail = (r.stderr or r.stdout or "")[-400:]
        print("增强分离失败（rc=%s, engine=%s）: %s" % (r.returncode, engine, tail),
              file=sys.stderr)
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return False

    names = policy.valid_output_names((r.stdout or "").splitlines(), tmp_dir)
    has_vocal = any(("vocal" in n.lower() and "instrument" not in n.lower()) for n in names)
    if not names or not has_vocal:
        print("增强分离输出无效，回退旧 UVR", file=sys.stderr)
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return False

    moved = []
    try:
        for n in names:
            src_f = os.path.join(tmp_dir, n)
            dst_f = os.path.join(out_dir, n)
            if os.path.exists(dst_f):
                os.remove(dst_f)
            shutil.move(src_f, dst_f)
            moved.append(n)
    except OSError as ex:
        print("增强分离产物转存失败: %s" % ex, file=sys.stderr)
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return False
    shutil.rmtree(tmp_dir, ignore_errors=True)
    for n in moved:
        print(n)
    return True


def _run_uvr(src, out_dir):
    """旧 UVR-MDX-NET-Voc_FT 基线分离（DirectML 优先，失败回退 CPU）。"""
    model_dir = _model_dir()
    model = os.environ.get("DFY_UVR_MODEL") or DEFAULT_MODEL
    env_seg = (os.environ.get("DFY_UVR_SEGMENT") or "").strip()
    try:
        explicit_seg = int(env_seg) if env_seg else None
    except (TypeError, ValueError):
        explicit_seg = None
    cpu_segment = explicit_seg if explicit_seg is not None else DEFAULT_SEGMENT
    dml_segment = explicit_seg if explicit_seg is not None else DEFAULT_DML_SEGMENT

    model_path = os.path.join(model_dir, model)
    if not os.path.isfile(model_path):
        print("找不到模型: %s" % model_path, file=sys.stderr)
        return 1

    try:
        from audio_separator.separator import Separator
    except Exception as ex:
        print("audio-separator 未安装: %s" % ex, file=sys.stderr)
        return 1

    use_dml = _can_use_directml()
    _disable_ort_mem_arena(disable_mem_pattern=use_dml)
    outs = None
    if use_dml:
        try:
            outs = _run_separate(
                Separator, model_dir, out_dir, model, dml_segment, src,
                use_directml=True)
        except Exception as dml_ex:
            print("DirectML 分离异常，静默回退 CPU: %s: %s"
                  % (type(dml_ex).__name__, dml_ex), file=sys.stderr)
            _disable_ort_mem_arena(disable_mem_pattern=False)
    if outs is None:
        try:
            outs = _run_separate(
                Separator, model_dir, out_dir, model, cpu_segment, src,
                use_directml=False)
        except Exception as ex:
            print("分离失败: %s: %s" % (type(ex).__name__, ex), file=sys.stderr)
            return 1

    for o in outs:
        base_name = os.path.basename(o)
        low = base_name.lower()
        if "vocal" in low and "instrument" not in low:
            voc_path = o if os.path.isabs(o) else os.path.join(out_dir, base_name)
            if os.path.isfile(voc_path):
                try:
                    _clean_vocals_wav(voc_path)
                except Exception as ex:
                    print("人声轻清理跳过: %s" % ex, file=sys.stderr)
        print(base_name)
    return 0


def main():
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("src", nargs="?")
    ap.add_argument("out_dir", nargs="?")
    ap.add_argument("--engine-child", default="")
    args, _unknown = ap.parse_known_args()
    src = args.src
    out_dir = args.out_dir
    if not src or not out_dir:
        print("用法: _separate.py <音频> <输出目录>", file=sys.stderr)
        return 2
    if not os.path.exists(src):
        print("找不到文件: %s" % src, file=sys.stderr)
        return 1
    os.makedirs(out_dir, exist_ok=True)

    policy = None
    try:
        policy = _load_policy()
    except Exception as ex:
        print("策略模块加载失败，使用旧 UVR: %s: %s" % (type(ex).__name__, ex),
              file=sys.stderr)

    plan = None
    if policy is not None:
        try:
            plan = policy.plan_separation(
                src, model_dir=policy.default_model_dir(),
                force_engine=(args.engine_child or None))
            print(policy.summarize_plan(plan), file=sys.stderr)
        except Exception as ex:
            print("分离计划生成失败，回退旧 UVR: %s: %s" % (type(ex).__name__, ex),
                  file=sys.stderr)
            plan = None

    if args.engine_child:
        if plan is None or plan.get("engine") != args.engine_child:
            print("增强子进程计划异常: %s" % (plan,), file=sys.stderr)
            return 1
        return _run_enhanced_child(src, out_dir, plan, policy)

    if plan is not None and plan.get("is_enhanced"):
        if plan.get("model_exists"):
            if _run_enhanced_with_fallback(src, out_dir, plan, policy):
                return 0
        if not plan.get("fallback_enabled"):
            print("增强分离失败且已禁用回退（DFY_VOCAL_SEP_FALLBACK=0）", file=sys.stderr)
            return 1
        print("增强不可用，自动回退旧 UVR-MDX-NET-Voc_FT", file=sys.stderr)

    return _run_uvr(src, out_dir)


if __name__ == "__main__":
    sys.exit(main())
