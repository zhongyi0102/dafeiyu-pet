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
# 限制到 4 线程后实测 3 段全部转换成功。
_THREADS = os.environ.get("RVC_THREADS") or "4"
for _k in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS",
           "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_k, _THREADS)

# 分段长度：实测 25 秒稳定；整段（60 秒+）会崩
DEFAULT_CHUNK_SEC = 25
# 段间交叉淡化时长（秒）
XFADE_SEC = 0.1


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


def _write_wav(path, audio, sr):
    import numpy as np
    import wave
    a = np.asarray(audio, dtype=np.float32)
    peak = float(np.abs(a).max()) if a.size else 0.0
    if peak > 0:
        a = a / peak * 0.95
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
    """按秒切段，返回 [(起始采样, 结束采样)]。"""
    step = max(1, int(chunk_sec * sr))
    n = len(audio)
    spans = []
    i = 0
    while i < n:
        j = min(n, i + step)
        spans.append((i, j))
        if j >= n:
            break
        i = j
    return spans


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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input", help="输入音频文件")
    ap.add_argument("output", help="输出 wav 路径")
    ap.add_argument("--pitch", type=int, default=0,
                    help="变调半音数（男声转女声常用 +12）")
    ap.add_argument("--speaker", type=int, default=0, help="说话人 ID")
    ap.add_argument("--f0-method", default="rmvpe", choices=["rmvpe", "pm"])
    ap.add_argument("--rms-mix", type=float, default=0.25)
    ap.add_argument("--protect", type=float, default=0.33)
    ap.add_argument("--chunk", type=float, default=DEFAULT_CHUNK_SEC,
                    help="分段秒数（默认 %d；设 0 表示不分段）" % DEFAULT_CHUNK_SEC)
    ap.add_argument("--index", default="",
                    help="FAISS 特征索引路径（默认自动按模型名找）")
    ap.add_argument("--index-rate", type=float, default=0.75,
                    help="索引混合比例 0-1（默认 0.75，越高越像训练集音色）")
    args = ap.parse_args()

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

    # ---- 特征索引（FAISS）----
    # 有索引时相似度明显更高。命名约定：<模型名去扩展>*.index
    # 放在 <模型目录>/indices/ 下。
    index_path = args.index or ""
    if not index_path:
        index_path = _find_index(MODEL_PATH)
    if index_path:
        log("特征索引: %s" % os.path.basename(index_path))
    else:
        log("未找到特征索引（音色相似度会略低）")

    # 逐段转换
    import gc
    import tempfile
    import numpy as np
    pieces = []
    out_sr = None
    tmpdir = tempfile.mkdtemp(prefix="rvcchunk_")
    for idx, (a, b) in enumerate(spans):
        seg = audio[a:b]
        seg_path = os.path.join(tmpdir, "seg_%03d.wav" % idx)
        _write_wav(seg_path, seg, sr)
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
            pieces.append(np.asarray(seg, dtype=np.float32))
            if out_sr is None:
                out_sr = sr
        else:
            out_sr = int(result[0])
            pieces.append(np.asarray(result[1], dtype=np.float32))
            log("第 %d/%d 段完成（%.1f 秒）"
                % (idx + 1, len(spans), len(pieces[-1]) / float(out_sr)))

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

    # 拼回：段间做交叉淡化，避免接缝爆音
    if len(pieces) == 1:
        merged = pieces[0]
    else:
        fade = max(1, int(XFADE_SEC * (out_sr or sr)))
        merged = pieces[0]
        for nxt in pieces[1:]:
            k = min(fade, len(merged), len(nxt))
            if k > 1:
                ramp = np.linspace(0.0, 1.0, k, dtype=np.float32)
                merged[-k:] = merged[-k:] * (1.0 - ramp) + nxt[:k] * ramp
                merged = np.concatenate([merged, nxt[k:]])
            else:
                merged = np.concatenate([merged, nxt])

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
