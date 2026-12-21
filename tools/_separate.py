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

# 在任何 torch / onnxruntime 导入之前限制线程数，防止 16 核 Windows 原生内存池崩溃 (0xC0000005)
_UVR_THREADS = os.environ.get("DFY_UVR_THREADS") or "4"
for _k in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS",
           "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_k, _UVR_THREADS)

# 默认分段：128 是实测能稳定处理长歌的值（256 处理 5 分钟歌必 bad allocation）
DEFAULT_SEGMENT = 128
DEFAULT_OVERLAP = 0.35
DEFAULT_MODEL = "UVR-MDX-NET-Voc_FT.onnx"


def _disable_ort_mem_arena():
    """关闭 ONNX Runtime CPU memory arena，降低长歌分离的内存峰值。"""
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
    try:
        segment = int(os.environ.get("DFY_UVR_SEGMENT") or DEFAULT_SEGMENT)
    except (TypeError, ValueError):
        segment = DEFAULT_SEGMENT

    model_path = os.path.join(model_dir, model)
    if not os.path.isfile(model_path):
        print("找不到模型: %s" % model_path, file=sys.stderr)
        return 1

    try:
        from audio_separator.separator import Separator
    except Exception as ex:
        print("audio-separator 未安装: %s" % ex, file=sys.stderr)
        return 1

    _disable_ort_mem_arena()
    try:
        sep = Separator(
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
        sep.load_model(model_filename=model)
        outs = sep.separate(src)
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
