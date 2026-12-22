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
"""
import os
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
for _k in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS",
           "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_k, _UVR_THREADS)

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


def main():
    if len(sys.argv) < 3:
        print("用法: _separate.py <音频> <输出目录>", file=sys.stderr)
        return 2
    src = sys.argv[1]
    out_dir = sys.argv[2]
    if not os.path.exists(src):
        print("找不到文件: %s" % src, file=sys.stderr)
        return 1
    os.makedirs(out_dir, exist_ok=True)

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


if __name__ == "__main__":
    sys.exit(main())
