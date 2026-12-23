# -*- coding: utf-8 -*-
r"""rvc_convert_cli.py — 用官方 RVC 把一段音频换成目标音色（命令行）

用法：
    python rvc_convert_cli.py <输入音频> <输出wav> [--pitch N] [--protect F]

## 为什么要分段

官方 `vc_single` 一次处理整个文件。在 CPU 上跑 60 秒以上的音频会
**原生崩溃**（exit=-1073741819 / 0xC0000005 内存访问冲突），
实测 20 秒能过、60 秒必崩。

所以这里把长音频按 `--chunk` 秒切段，逐段转换，最后拼回整段。
切段边界做了 0.1 秒交叉淡化，避免接缝处出现爆音。
"""
import argparse
import math
import os
import sys

# 按 __file__ 推导，不写死盘符
_BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RVC_SRC = os.path.join(_BASE, "voice-server", "src", "rvc-src")
MODEL_PATH = os.environ.get(
    "RVC_MODEL",
    os.path.join(_BASE, "voice-server", "models", "rvc", "xiaoxiao.pth"))

# ---- 必须在 import torch 之前设好，否则不生效 ----
# 本机 16 核，PyTorch 默认开 16 个 OMP 线程，每线程都预留内存池，
# 加载 Hubert（180 MB）时会报
#   DefaultCPUAllocator: not enough memory: you tried to allocate 9437184 bytes
# 连 9 MB 都分配不出来——不是物理内存不足，是线程池把地址空间吃光了。
# 限制到 2 线程：即使系统虚拟内存提交额度仅剩 ~3GB（开着浏览器/IDE/桌宠），也能稳定加载 Hubert 与转换不崩。
_THREADS = os.environ.get("RVC_THREADS") or "2"
for _k in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS",
           "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_k, _THREADS)

# 分段长度：18 秒在 9882 语音服务与桌宠同时运行时也能稳控内存峰值，杜绝 0xC0000005
DEFAULT_CHUNK_SEC = 18
# 段间交叉淡化时长（秒）
XFADE_SEC = 0.1
# 每段前向语境填充（秒）：避免段首在长音中间起头导致 Hubert/RMVPE 断音破音
CTX_SEC = 0.35
_ENHANCE_MOD = None


def log(msg):
    try:
        sys.stdout.buffer.write(("[rvc-cli] %s\n" % msg).encode("utf-8", "replace"))
        sys.stdout.buffer.flush()
    except Exception:
        pass


def _read_wav(path):
    """读 wav → (float32 mono, sr)。"""
    import wave
    import numpy as np
    with wave.open(path, "rb") as w:
        sr = w.getframerate()
        ch = w.getnchannels()
        sw = w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if sw == 2:
        a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sw == 4:
        a = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        a = np.frombuffer(raw, dtype=np.uint8).astype(np.float32)
        a = (a - 128.0) / 128.0
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1)
    return a, sr


def _write_wav(path, audio, sr, normalize=True):
    import numpy as np
    import wave
    a = np.asarray(audio, dtype=np.float32)
    if normalize:
        peak = float(np.abs(a).max()) if a.size else 0.0
        if peak > 0:
            a = a / peak * 0.95
    else:
        a = np.clip(a, -1.0, 1.0)
    pcm = (a * 32767).astype(np.int16)
    out = os.path.abspath(path)
    d = os.path.dirname(out)
    if d:
        os.makedirs(d, exist_ok=True)
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(sr))
        w.writeframes(pcm.tobytes())
    return out


def _split(audio, sr, chunk_sec):
    """按能量低谷（换气/静音停顿）切段，返回 [(起始采样, 结束采样)]。

    避免固定秒数一刀切在长高音中间导致段首破音；在目标切点 [-2.5s, +1.5s]
    范围内寻找 40ms 窗口 RMS 最低点作为切缝。
    """
    import numpy as np
    step = max(1, int(chunk_sec * sr))
    n = len(audio)
    if n <= step:
        return [(0, n)]
    win = max(1, int(0.04 * sr))
    a_sq = np.asarray(audio, dtype=np.float32) ** 2
    # 前缀和快速算 40ms 滑窗能量
    cs = np.concatenate(([0.0], np.cumsum(a_sq, dtype=np.float64)))
    spans = []
    i = 0
    while i < n:
        target = i + step
        if target >= n - int(1.5 * sr):
            spans.append((i, n))
            break
        lo = max(i + int(max(3.0, chunk_sec * 0.5) * sr), target - int(2.5 * sr))
        hi = min(n - win - 1, target + int(1.5 * sr))
        if hi > lo:
            idx = np.arange(lo, hi, max(1, win // 4))
            energy = cs[idx + win] - cs[idx]
            cut = int(idx[int(np.argmin(energy))] + win // 2)
        else:
            cut = min(n, target)
        spans.append((i, cut))
        i = cut
    return spans


def _install_f0_smoother(vc, filter_radius=3, autotune_strength=0.0):
    """给 RVC pipeline.get_f0 加上中值滤波（filter_radius=3）及可选温和 autotune。"""
    pipe = getattr(vc, "pipeline", None)
    orig = getattr(pipe, "get_f0", None)
    if pipe is None or not callable(orig):
        return
    at_strength = float(autotune_strength or 0.0)
    do_med = filter_radius >= 3
    if not do_med and at_strength <= 0.0:
        return
    try:
        import numpy as np
        from scipy import signal
    except Exception:
        return
    enhance = None
    if at_strength > 0.0:
        enhance = _load_enhance_module()
        if enhance is None:
            log("警告: rvc_enhance 模块不可用，已跳过 F0 autotune")
            at_strength = 0.0
            if not do_med:
                return

    f0_mel_min = 1127.0 * np.log(1.0 + 50.0 / 700.0)
    f0_mel_max = 1127.0 * np.log(1.0 + 1100.0 / 700.0)

    def _to_coarse(f0_s):
        f0_mel = 1127.0 * np.log(1.0 + np.maximum(f0_s, 0.0) / 700.0)
        f0_mel[f0_mel > 0] = (
            (f0_mel[f0_mel > 0] - f0_mel_min) * 254.0 / (f0_mel_max - f0_mel_min) + 1.0
        )
        f0_mel[f0_mel <= 1] = 1
        f0_mel[f0_mel > 255] = 255
        return np.rint(f0_mel).astype(np.int32)

    def _smoothed_get_f0(*a, **kw):
        f0_coarse, f0bak = orig(*a, **kw)
        if f0bak is None:
            return f0_coarse, f0bak
        use_med = do_med and len(f0bak) >= filter_radius
        if not use_med and at_strength <= 0.0:
            return f0_coarse, f0bak
        f0_arr = np.asarray(f0bak, dtype=np.float64)
        f0_s = signal.medfilt(f0_arr, filter_radius) if use_med else f0_arr.copy()
        if at_strength > 0.0 and enhance is not None:
            f0_s = np.asarray(
                enhance.autotune_f0(f0_s, at_strength), dtype=np.float64
            )
        return _to_coarse(f0_s), f0_s.astype(f0bak.dtype)

    pipe.get_f0 = _smoothed_get_f0


def _find_index(model_path):
    """按命名约定找模型配套的 FAISS 索引。

    查找顺序：
      1. <模型目录>/indices/<模型名>*.index
      2. <模型目录>/indices/*<模型stem>*.index
      3. <模型目录>/<模型名>*.index
    找不到返回空串（不影响转换，只是相似度略低）。
    """
    import glob
    stem = os.path.splitext(os.path.basename(model_path))[0]
    mdir = os.path.dirname(os.path.abspath(model_path))
    cands = []
    for pat in (os.path.join(mdir, "indices", stem + "*.index"),
                os.path.join(mdir, "indices", "*" + stem + "*.index"),
                os.path.join(mdir, stem + "*.index")):
        cands.extend(glob.glob(pat))
    if not cands:
        return ""
    # 多个时取体积最大的（通常是完整索引）
    cands.sort(key=lambda p: os.path.getsize(p), reverse=True)
    return cands[0]


def _load_enhance_module():
    """按文件路径加载 petcore/voice/rvc_enhance.py（避免触发 petcore.voice 包的 Qt 依赖）。"""
    global _ENHANCE_MOD
    if _ENHANCE_MOD is not None:
        return _ENHANCE_MOD
    path = os.path.join(_BASE, "petcore", "voice", "rvc_enhance.py")
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("_dfy_rvc_enhance", path)
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _ENHANCE_MOD = mod
        return mod
    except Exception:
        return None


def _post_enhance(audio, sr, formant_shift=0.0, cleanup_mode="off"):
    """合并后处理：可选轻降噪与共振峰移调；默认参数严格 no-op。"""
    out = audio
    if cleanup_mode and cleanup_mode != "off":
        enh = _load_enhance_module()
        if enh is None:
            log("警告: rvc_enhance 模块不可用，已跳过 cleanup=%s" % cleanup_mode)
        else:
            out, warn = enh.cleanup_audio(
                out, sr, cleanup_mode,
                work_dir=os.environ.get("RVC_TMP_DIR") or None,
            )
            if warn:
                log("警告: %s" % warn)
            else:
                log("轻降噪完成: cleanup-mode=%s" % cleanup_mode)
    shift = float(formant_shift or 0.0)
    if abs(shift) > 1e-9:
        enh = _load_enhance_module()
        if enh is None:
            log("警告: rvc_enhance 模块不可用，已跳过 formant-shift=%.2f" % shift)
        else:
            try:
                out = enh.formant_shift_audio(out, sr, shift)
                log("共振峰移调完成: %+.2f 半音" % shift)
            except Exception as ex:
                log("警告: formant-shift 失败，已跳过: %s: %s"
                    % (type(ex).__name__, ex))
    return out


def _env_float(name, default):
    try:
        raw = (os.environ.get(name, "") or "").strip()
        return float(raw) if raw else float(default)
    except (TypeError, ValueError):
        return float(default)


def _env_cleanup_default():
    raw = (os.environ.get("DFY_RVC_CLEANUP_MODE", "") or "").strip().lower()
    return raw if raw in ("off", "light") else "off"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input", help="输入音频文件")
    ap.add_argument("output", help="输出 wav 路径")
    ap.add_argument("--pitch", type=int, default=0,
                    help="变调半音数（男声转女声常用 +12）")
    ap.add_argument("--speaker", type=int, default=0, help="说话人 ID")
    ap.add_argument("--f0-method", default="rmvpe", choices=["rmvpe", "pm"])
    ap.add_argument("--rms-mix", type=float, default=0.15)
    ap.add_argument("--protect", type=float, default=0.45)
    ap.add_argument("--chunk", type=float, default=DEFAULT_CHUNK_SEC,
                    help="分段秒数（默认 %d；设 0 表示不分段）" % DEFAULT_CHUNK_SEC)
    ap.add_argument("--index", default="",
                    help="FAISS 特征索引路径（默认自动按模型名找）")
    ap.add_argument("--index-rate", type=float, default=0.75,
                    help="索引混合比例 0-1（默认 0.75，越高越像训练集音色）")
    ap.add_argument("--autotune-strength", type=float,
                    default=_env_float("DFY_RVC_AUTOTUNE_STRENGTH", 0.0),
                    help="F0 温和自动修音强度 0~1（默认 0=关闭；建议 0.15~0.3，过高会削平颤音/滑音）")
    ap.add_argument("--formant-shift", type=float,
                    default=_env_float("DFY_RVC_FORMANT_SHIFT", 0.0),
                    help="共振峰移调半音数（默认 0=关闭/无操作；正偏亮，负偏厚，范围 -12~12）")
    ap.add_argument("--cleanup-mode", default=_env_cleanup_default(), choices=["off", "light"],
                    help="输出轻降噪模式（默认 off；light=FFmpeg afftdn 12dB，不可用时警告跳过；不提供 speech）")
    args = ap.parse_args()
    auto_strength = float(args.autotune_strength or 0.0)
    if not math.isfinite(auto_strength) or not (0.0 <= auto_strength <= 1.0):
        ap.error("--autotune-strength 必须是 0~1 之间的有限数")
    formant_shift = float(args.formant_shift or 0.0)
    if not math.isfinite(formant_shift) or not (-12.0 <= formant_shift <= 12.0):
        ap.error("--formant-shift 必须是 -12~12 之间的有限数（半音）")

    if not os.path.exists(args.input):
        log("找不到输入: %s" % args.input)
        return 1
    if not os.path.isdir(RVC_SRC):
        log("找不到 RVC 源码目录: %s" % RVC_SRC)
        return 1
    if not os.path.isfile(MODEL_PATH):
        log("找不到音色模型: %s" % MODEL_PATH)
        return 1

    # 读入并预切段（在自己进程里做，避免官方代码处理超长数组）
    try:
        audio, sr = _read_wav(args.input)
    except Exception as ex:
        log("读音频失败: %s: %s" % (type(ex).__name__, ex))
        return 1
    dur = len(audio) / float(sr) if sr else 0.0
    log("输入 %.1f 秒  %d Hz" % (dur, sr))

    chunk = float(args.chunk or 0)
    if chunk > 0 and dur > chunk:
        spans = _split(audio, sr, chunk)
        log("按 %.0f 秒分段，共 %d 段" % (chunk, len(spans)))
    else:
        spans = [(0, len(audio))]
        log("整段转换（不分段）")

    # 官方代码需要工作目录 + 环境变量
    os.chdir(RVC_SRC)
    sys.path.insert(0, RVC_SRC)
    os.environ["weight_root"] = os.path.dirname(os.path.abspath(MODEL_PATH))
    os.environ.setdefault("index_root", os.path.join(RVC_SRC, "logs"))
    os.environ.setdefault("outside_index_root",
                          os.path.join(RVC_SRC, "assets", "indices"))
    os.environ.setdefault("rmvpe_root",
                          os.path.join(RVC_SRC, "assets", "rmvpe"))

    log("加载官方 RVC…")
    _saved_argv = sys.argv[:]
    sys.argv = [sys.argv[0]]
    try:
        from configs.config import Config
        from infer.vc.modules import VC
        cfg = Config()
    finally:
        sys.argv = _saved_argv
    log("device=%s dtype=%s" % (cfg.device, cfg.dtype))
    vc = VC(cfg)
    model_name = os.path.basename(MODEL_PATH)
    log("音色模型: %s（weight_root=%s）"
        % (model_name, os.environ["weight_root"]))
    vc.get_vc(model_name)
    _install_f0_smoother(vc, filter_radius=3, autotune_strength=auto_strength)
    if auto_strength > 0.0:
        log("F0 温和修音: strength=%.2f" % auto_strength)

    # ---- 特征索引（FAISS）----
    # index_rate <= 0 时跳过加载索引，避免 Windows CPU 下超大 FAISS 索引触发 0xC0000005 崩溃。
    index_path = ""
    if float(args.index_rate or 0) > 0:
        index_path = args.index or _find_index(MODEL_PATH)
    if index_path:
        log("特征索引: %s" % os.path.basename(index_path))
    else:
        log("跳过特征索引（index_rate=%.2f）" % float(args.index_rate or 0))

    # 逐段转换（每段保留原动态不单独拉满，按原时间戳对齐拼接，杜绝越唱越抢拍）
    import gc
    import tempfile
    import numpy as np
    pieces = []
    out_sr = None
    tmpdir = tempfile.mkdtemp(prefix="rvcchunk_")
    xfade_in = int(XFADE_SEC * sr) if len(spans) > 1 else 0
    ctx_in = int(CTX_SEC * sr) if len(spans) > 1 else 0
    for idx, (a, b) in enumerate(spans):
        # 头部多取 CTX_SEC 提供声学上下文，尾部多取 XFADE_SEC 用于重叠交叉淡化
        a_ext = max(0, a - ctx_in) if idx > 0 else a
        b_ext = min(len(audio), b + xfade_in) if idx < len(spans) - 1 else b
        seg = audio[a_ext:b_ext]
        seg_path = os.path.join(tmpdir, "seg_%03d.wav" % idx)
        _write_wav(seg_path, seg, sr, normalize=False)
        try:
            status, result = vc.vc_single(
                args.speaker, seg_path, args.pitch, args.f0_method,
                index_path, args.index_rate, 0, args.rms_mix, args.protect)
        except Exception as ex:
            log("第 %d/%d 段异常: %s: %s"
                % (idx + 1, len(spans), type(ex).__name__, ex))
            status, result = None, None
        if not result or result[0] is None or result[1] is None:
            log("第 %d/%d 段失败: %s" % (idx + 1, len(spans), status))
            # 单段失败用原始音频顶上，保证成品完整
            pieces.append((a, b, np.asarray(audio[a:b_ext], dtype=np.float32)))
            if out_sr is None:
                out_sr = sr
        else:
            out_sr = int(result[0])
            # RVC vc_single 输出 int16 或 float，统一转 float32 [-1, 1]
            arr = np.asarray(result[1], dtype=np.float32)
            if arr.size and float(np.abs(arr).max()) > 1.5:
                arr = arr / 32768.0
            # 裁掉前向语境填充，精确对齐到原始起点 a
            if a > a_ext:
                trim_l = int(round((a - a_ext) * (float(out_sr) / float(sr))))
                if 0 < trim_l < len(arr):
                    arr = arr[trim_l:]
            pieces.append((a, b, arr))
            log("第 %d/%d 段完成（%.1f 秒）"
                % (idx + 1, len(spans), len(arr) / float(out_sr)))

        # 关键：官方 vc_single 不释放中间张量。
        # 13 段累积下来会原生崩溃（exit=-1073741819 / 0xC0000005），
        # 所以每段之后强制回收一次，并把结果里的中间量放掉。
        try:
            del result, status
        except Exception:
            pass
        try:
            os.remove(seg_path)
        except OSError:
            pass
        gc.collect()

    if not pieces:
        log("没有任何段转换成功")
        return 1

    # 按原始时间戳拼回总缓冲区：零累积偏移 + 重叠区交叉淡化（不吃时长）
    final_sr = out_sr or sr
    if len(pieces) == 1:
        merged = pieces[0][2]
    else:
        ratio = float(final_sr) / float(sr)
        total_len = int(round(len(audio) * ratio))
        merged = np.zeros(total_len, dtype=np.float32)
        fade = max(1, int(XFADE_SEC * final_sr))
        for idx, (a, b, arr) in enumerate(pieces):
            dst0 = int(round(a * ratio))
            dst_end = int(round(b * ratio))
            want = min(len(arr), total_len - dst0)
            if want <= 0:
                continue
            seg_out = arr[:want].copy()
            # 与上一段在 [dst0, dst0 + fade) 重叠淡入淡出
            if idx > 0:
                k = min(fade, want, dst0)
                if k > 1:
                    ramp = np.linspace(0.0, 1.0, k, dtype=np.float32)
                    merged[dst0:dst0 + k] = (
                        merged[dst0:dst0 + k] * (1.0 - ramp) + seg_out[:k] * ramp
                    )
                    tail = min(want, max(dst_end - dst0 + fade, want))
                    merged[dst0 + k:dst0 + tail] = seg_out[k:tail]
                else:
                    merged[dst0:dst0 + want] = seg_out
            else:
                merged[dst0:dst0 + want] = seg_out

    if abs(formant_shift) > 1e-9 or args.cleanup_mode != "off":
        merged = _post_enhance(merged, final_sr, formant_shift, args.cleanup_mode)

    out = _write_wav(args.output, merged, out_sr or sr)
    log("✓ 完成: %s（%d Hz, %.1f 秒，%d 段）"
        % (out, out_sr or sr, len(merged) / float(out_sr or sr), len(pieces)))

    # 清临时段
    try:
        import shutil
        shutil.rmtree(tmpdir, ignore_errors=True)
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
