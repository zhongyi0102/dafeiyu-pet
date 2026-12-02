# -*- coding: utf-8 -*-
"""rvc_cover.py — RVC 翻唱完整链路（对齐 ultimate-rvc 官方实现）

参考：JackismyShephard/ultimate-rvc (MIT)
  - 分段：librosa.effects.split 按静音切（非固定时长硬切）
  - 拼接：merge_audio 按原始时间轴还原 + 静音补零 + 时长差补偿
  - 混音：pydub overlay 直接相加 + dB 增益（不做 peak 归一化）

用法：
  python rvc_cover.py --model <pth> --vocals <人声wav> --inst <伴奏wav> --out <输出wav>
  可选：--pitch 0 --index-rate 0.75 --protect 0.33 --rms-mix 0.25
        --main-gain 0 --inst-gain 0 --index <index文件>

设计原则：
  1. 不在混音阶段做任何归一化 —— 交给输入电平
  2. 只在静音处切分 —— 避免切断音符产生爆音
  3. 拼接保留原始时间轴 —— 避免人声与伴奏错位
"""
from __future__ import annotations

import argparse
import os
import sys
import time
import traceback

import numpy as np

RVC_SRC = os.environ.get("RVC_SRC", r"E:\dafeiyu-pet\voice-server\src\rvc-src")


def log(msg):
    try:
        print("[cover] %s" % msg, flush=True)
    except UnicodeEncodeError:
        sys.stdout.buffer.write(("[cover] %s\n" % msg).encode("utf-8", "replace"))
        sys.stdout.buffer.flush()


# ============================================================
# 分段 / 拼接（移植自 ultimate-rvc rvc/lib/tools/split_audio.py, MIT）
# ============================================================

def process_audio(audio, sr=16000, silence_thresh=-60, min_silence_len=250,
                  max_segment_sec=20.0):
    """按静音切分音频；若某段过长，在其内部能量最低点强制断开。

    为什么需要第二层：UVR 分离出的连续人声常常整首歌没有真正的静音间隙，
    librosa.effects.split 只会返回 1 段（等于没切），长音频在 CPU 上会崩。
    因此在静音切分之后，对超过 max_segment_sec 的段做「能量低谷切分」，
    切点落在局部能量最小处，比固定时长硬切造成的爆音小得多。

    返回 (segments, intervals)。intervals 是原音频采样点区间。
    """
    import librosa

    frame_length = int(min_silence_len / 1000 * sr)
    hop_length = frame_length // 2
    intervals = librosa.effects.split(
        audio,
        top_db=-silence_thresh,
        frame_length=frame_length,
        hop_length=hop_length,
    )

    # 第二层：对超长段做能量低谷切分
    max_samples = int(max_segment_sec * sr)
    refined = []
    for start, end in intervals:
        if end - start <= max_samples:
            refined.append([start, end])
            continue
        pos = start
        while end - pos > max_samples:
            window_start = pos + int(max_samples * 0.6 * sr) // sr * sr
            window_end = min(pos + max_samples, end)
            if window_end - window_start < sr:
                cut = pos + max_samples
            else:
                seg = audio[window_start:window_end]
                # 每 10ms 一个能量窗，找最小能量处
                win = int(0.01 * sr)
                n = len(seg) // win
                if n < 3:
                    cut = pos + max_samples
                else:
                    energy = np.array(
                        [np.sqrt((seg[i * win:(i + 1) * win] ** 2).mean()) for i in range(n)]
                    )
                    k = int(np.argmin(energy))
                    cut = window_start + k * win
            refined.append([pos, cut])
            pos = cut
        refined.append([pos, end])

    intervals = np.array(refined, dtype=np.int64)
    segments = [audio[s:e] for s, e in intervals]
    return segments, intervals


def merge_audio(segments_org, segments_new, intervals, sr_orig, sr_new):
    """按原始时间轴把转换后的片段拼回去，静音段补零。

    关键点：
      - 首段之前若有静音，补零
      - 段与段之间的静音，补零
      - 转换后时长与原时长有差异时，用零补齐（避免累积错位）
    """
    if not segments_new:
        return np.array([], dtype=np.float32)

    merged = np.array([], dtype=segments_new[0].dtype)
    sr_ratio = sr_new / sr_orig

    for i, (start, end) in enumerate(intervals):
        start_new = int(start * sr_ratio)
        end_new = int(end * sr_ratio)

        original_duration = len(segments_org[i]) / sr_orig
        new_duration = len(segments_new[i]) / sr_new
        duration_diff = new_duration - original_duration

        silence_samples = int(abs(duration_diff) * sr_new)
        silence_comp = np.zeros(silence_samples, dtype=segments_new[0].dtype)

        # 首段之前的静音
        if i == 0 and start_new > 0:
            merged = np.concatenate(
                (merged, np.zeros(start_new, dtype=segments_new[0].dtype))
            )

        # 转换后变长了，前面补零
        if duration_diff > 0:
            merged = np.concatenate((merged, silence_comp))

        merged = np.concatenate((merged, segments_new[i]))

        # 转换后变短了，后面补零
        if duration_diff < 0:
            merged = np.concatenate((merged, silence_comp))

        # 段间静音
        if i < len(intervals) - 1:
            next_start_new = int(intervals[i + 1][0] * sr_ratio)
            silence_duration = next_start_new - end_new
            if silence_duration > 0:
                merged = np.concatenate(
                    (merged, np.zeros(silence_duration, dtype=segments_new[0].dtype))
                )

    return merged


# ============================================================
# 音频 IO
# ============================================================

def load_audio(path, sr=16000):
    """读音频 -> 单声道 float32 numpy，按目标采样率重采样。"""
    import librosa

    audio, _ = librosa.load(path, sr=sr, mono=True)
    return audio.astype(np.float32)


def save_audio(path, audio, sr):
    import soundfile as sf

    peak = float(np.abs(audio).max()) if len(audio) else 0.0
    if peak > 1.0:
        log("警告：峰值 %.3f 超过 1.0，按峰值等比缩放（仅防削波，非归一化）" % peak)
        audio = audio / peak * 0.99
    sf.write(path, audio, sr, subtype="PCM_16")


# ============================================================
# 混音（移植自 ultimate-rvc core/generate/common.py _mix_audio, MIT）
# ============================================================

def mix_tracks(track_gain_pairs, out_path, output_sr=44100, fmt="wav"):
    """多轨混音。

    track_gain_pairs: [(path, gain_db), ...]
    gain_db 是分贝增益，0 表示原样。

    与 ultimate-rvc 一致：pydub overlay 直接相加，不做归一化、不限幅。
    """
    from functools import reduce
    from pydub import AudioSegment

    segments = []
    for path, gain_db in track_gain_pairs:
        if not os.path.isfile(path):
            raise FileNotFoundError("音轨不存在: %s" % path)
        seg = AudioSegment.from_wav(path)
        if gain_db:
            seg = seg + gain_db
        segments.append(seg)
        log("  载入 %s  gain=%+d dB  %.1fs"
            % (os.path.basename(path), gain_db, len(seg) / 1000.0))

    mixed = reduce(lambda a, b: a.overlay(b), segments)
    mixed = mixed.set_frame_rate(output_sr)

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    if fmt == "mp3":
        mixed.export(out_path, format="mp3", bitrate="320k")
    else:
        mixed.export(out_path, format="wav")
    log("  混音写入 %s  %.1f MB"
        % (out_path, os.path.getsize(out_path) / 1048576))
    return out_path


# ============================================================
# 单段转换（子进程隔离）
# ============================================================

_CURRENT_MODEL = [""]


def _segment_worker():
    """子进程入口：转换单个音频文件。

    参数通过环境变量传入，避免命令行长度与转义问题。
    """
    import soundfile as sf

    inp = os.environ["RC_IN"]
    outp = os.environ["RC_OUT"]
    model = os.environ["RC_MODEL"]
    f0_key = int(os.environ.get("RC_F0KEY", "0"))
    f0_method = os.environ.get("RC_F0METHOD", "rmvpe")
    index = os.environ.get("RC_INDEX", "")
    index_rate = float(os.environ.get("RC_INDEXRATE", "0"))
    rms_mix = float(os.environ.get("RC_RMSMIX", "0.25"))
    protect = float(os.environ.get("RC_PROTECT", "0.33"))

    vc = build_vc(model)
    status, result = vc.vc_single(
        0, inp, f0_key, f0_method,
        index, index_rate, 0, rms_mix, protect,
    )
    if not result or result[0] is None or result[1] is None:
        print("EMPTY_RESULT", flush=True)
        return 1

    sr = result[0]
    audio = np.asarray(result[1], dtype=np.float32)
    peak = float(np.abs(audio).max()) if audio.size else 0.0
    if peak > 1.5:  # int16 量级
        audio = audio / 32768.0
    peak = float(np.abs(audio).max()) if audio.size else 0.0
    if peak > 1.0:
        audio = audio / peak * 0.99

    sf.write(outp, audio, int(sr), subtype="PCM_16")
    print("OK %d %d" % (sr, len(audio)), flush=True)
    return 0


def _convert_one_segment(inp, outp, f0_key, f0_method, index, index_rate,
                         rms_mix, protect, model_path, timeout=300, retries=3):
    """在独立子进程中转换一段。返回 (ok, sr)。

    子进程崩溃（原生 segfault）不会影响主进程，只返回 ok=False。
    连续快速启动子进程会因资源竞争偶发失败，故带退避重试。
    """
    import subprocess

    env = dict(os.environ)
    env.update({
        "RC_IN": inp,
        "RC_OUT": outp,
        "RC_MODEL": model_path,
        "RC_F0KEY": str(f0_key),
        "RC_F0METHOD": f0_method,
        "RC_INDEX": index or "",
        "RC_INDEXRATE": str(index_rate),
        "RC_RMSMIX": str(rms_mix),
        "RC_PROTECT": str(protect),
        "PYTHONIOENCODING": "utf-8",
    })
    cmd = [sys.executable, os.path.abspath(__file__), "--segment-worker"]

    last_err = ""
    for attempt in range(1, retries + 1):
        if attempt > 1:
            time.sleep(2.0 * attempt)
        try:
            r = subprocess.run(
                cmd, env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=timeout,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired:
            last_err = "timeout %ds" % timeout
            continue
        except Exception as ex:
            last_err = "%s: %s" % (type(ex).__name__, ex)
            continue

        if r.returncode == 0 and os.path.isfile(outp):
            sr = 0
            for line in (r.stdout or "").splitlines():
                if line.startswith("OK "):
                    parts = line.split()
                    if len(parts) >= 2:
                        sr = int(parts[1])
            return True, sr

        err = ((r.stderr or "") + (r.stdout or "")).strip()
        last_err = "rc=%s %s" % (r.returncode, err[-260:])

    if last_err:
        log("    worker %d 次重试仍失败: %s"
            % (retries, last_err.replace(chr(10), " | ")))
    return False, 0


# ============================================================
# RVC 转换
# ============================================================

def build_vc(model_path):
    """加载 RVC VC 实例。"""
    os.chdir(RVC_SRC)
    if RVC_SRC not in sys.path:
        sys.path.insert(0, RVC_SRC)

    os.environ["weight_root"] = os.path.dirname(os.path.abspath(model_path))
    os.environ.setdefault("index_root", os.path.join(RVC_SRC, "logs"))
    os.environ.setdefault("outside_index_root",
                          os.path.join(RVC_SRC, "assets", "indices"))
    os.environ.setdefault("rmvpe_root", os.path.join(RVC_SRC, "assets", "rmvpe"))

    from configs.config import Config
    from infer.vc.modules import VC

    # Config() 内部会解析 sys.argv，先清空避免吃掉本脚本参数
    saved = sys.argv[:]
    sys.argv = [sys.argv[0]]
    try:
        cfg = Config()
    finally:
        sys.argv = saved

    vc = VC(cfg)
    vc.get_vc(os.path.basename(model_path))
    log("VC 就绪  device=%s  model=%s" % (cfg.device, os.path.basename(model_path)))
    return vc


def convert_vocals(vc, vocals_path, out_path, f0_key=0, f0_method="rmvpe",
                   index="", index_rate=0.0, rms_mix=0.25, protect=0.33,
                   silence_thresh=-60, min_silence_len=250,
                   max_segment_sec=20.0):
    """按静音分段转换人声，再按时间轴拼回。"""
    import tempfile

    log("读人声 %s" % vocals_path)
    audio = load_audio(vocals_path, sr=16000)
    log("  时长 %.1fs" % (len(audio) / 16000))

    segments, intervals = process_audio(
        audio, sr=16000,
        silence_thresh=silence_thresh,
        min_silence_len=min_silence_len,
        max_segment_sec=max_segment_sec,
    )
    log("按静音切成 %d 段" % len(segments))
    if not segments:
        raise RuntimeError("分段为空，检查 silence_thresh 是否过高")

    # 统计分段长度分布
    lens = [len(s) / 16000 for s in segments]
    log("  段长: min=%.2fs  max=%.2fs  avg=%.2fs"
        % (min(lens), max(lens), sum(lens) / len(lens)))

    tmpdir = tempfile.mkdtemp(prefix="rvc_cover_")
    converted = []
    tgt_sr = None
    t0 = time.time()
    failed = 0

    for i, seg in enumerate(segments):
        seg_path = os.path.join(tmpdir, "seg_%04d.wav" % i)
        save_audio(seg_path, seg, 16000)

        # 关键：每段用独立子进程转换。
        # vc_single 在 CPU 上处理长音频会触发原生崩溃（exit -1073741819），
        # 崩溃会杀掉整个进程，无法在进程内捕获。子进程隔离后，
        # 单段崩溃只影响该段，其余段照常处理。
        seg_out = os.path.join(tmpdir, "out_%04d.wav" % i)
        ok, sr_out = _convert_one_segment(
            seg_path, seg_out,
            f0_key=f0_key, f0_method=f0_method,
            index=index, index_rate=index_rate,
            rms_mix=rms_mix, protect=protect,
            model_path=_CURRENT_MODEL[0],
        )

        if ok and os.path.isfile(seg_out):
            import soundfile as sf
            audio_out, sr = sf.read(seg_out, dtype="float32")
            if audio_out.ndim > 1:
                audio_out = audio_out.mean(axis=1)
            tgt_sr = sr
            converted.append(audio_out.astype(np.float32))
            log("  [%d/%d] %.2fs -> %.2fs  (子进程)"
                % (i + 1, len(segments), len(seg) / 16000, len(audio_out) / sr))
        else:
            failed += 1
            log("  [%d/%d] 子进程失败，补静音" % (i + 1, len(segments)))
            converted.append(np.zeros(int(len(seg) * 2.5), dtype=np.float32))

    if tgt_sr is None:
        raise RuntimeError("全部段转换失败")
    if failed:
        log("警告：%d/%d 段失败（已用静音填充）" % (failed, len(segments)))

    log("转换完成 %.1fs，合并时间轴" % (time.time() - t0))
    merged = merge_audio(segments, converted, intervals, 16000, tgt_sr)
    log("  合并后 %.1fs @ %dHz" % (len(merged) / tgt_sr, tgt_sr))

    save_audio(out_path, merged, tgt_sr)
    log("写入 %s  %.1f MB" % (out_path, os.path.getsize(out_path) / 1048576))

    # 清理
    try:
        for f in os.listdir(tmpdir):
            os.remove(os.path.join(tmpdir, f))
        os.rmdir(tmpdir)
    except Exception:
        pass

    return out_path


# ============================================================
# 主流程
# ============================================================

def main():
    # worker 模式必须在 argparse 之前拦截，否则必填参数校验会失败
    if "--segment-worker" in sys.argv:
        sys.exit(_segment_worker())

    ap = argparse.ArgumentParser(description="RVC 翻唱链路（对齐 ultimate-rvc）")
    ap.add_argument("--model", required=True, help="RVC 模型 .pth")
    ap.add_argument("--vocals", required=True, help="人声 wav")
    ap.add_argument("--inst", default="", help="伴奏 wav（留空则只转换不混音）")
    ap.add_argument("--out", required=True, help="输出 wav/mp3")
    ap.add_argument("--pitch", type=int, default=0, help="变调半音")
    ap.add_argument("--f0-method", default="rmvpe", choices=["rmvpe", "pm", "harvest"])
    ap.add_argument("--index", default="", help="特征索引绝对路径")
    ap.add_argument("--index-rate", type=float, default=0.0)
    ap.add_argument("--protect", type=float, default=0.33)
    ap.add_argument("--rms-mix", type=float, default=0.25)
    ap.add_argument("--silence-thresh", type=int, default=-60,
                    help="静音阈值 dB（越接近 0 切得越碎）")
    ap.add_argument("--min-silence-len", type=int, default=250,
                    help="最短静音时长 ms")
    ap.add_argument("--main-gain", type=int, default=0, help="人声增益 dB")
    ap.add_argument("--inst-gain", type=int, default=0, help="伴奏增益 dB")
    ap.add_argument("--converted-only", action="store_true",
                    help="只输出转换后人声，不混音")
    ap.add_argument("--max-segment-sec", type=float, default=20.0,
                    help="单段最长秒数（CPU 上超过约 25s 会原生崩溃）")
    args = ap.parse_args()

    log("=" * 60)
    log("模型   : %s" % os.path.basename(args.model))
    log("人声   : %s" % os.path.basename(args.vocals))
    log("伴奏   : %s" % (os.path.basename(args.inst) if args.inst else "(无)"))
    log("输出   : %s" % args.out)
    log("=" * 60)

    _CURRENT_MODEL[0] = args.model
    # 主进程不加载 VC：模型会占用数百 MB 常驻内存，与子进程并存时
    # torch 会报 "DefaultCPUAllocator: not enough memory" 或访问冲突
    # (rc=0xC0000005)。所有推理都放在独立子进程里完成，主进程只编排。
    vc = None

    # 转换后人声临时路径
    if args.converted_only or not args.inst:
        conv_path = args.out
    else:
        conv_path = os.path.join(
            os.path.dirname(os.path.abspath(args.out)),
            "_converted_vocals.wav",
        )

    convert_vocals(
        vc, args.vocals, conv_path,
        f0_key=args.pitch,
        f0_method=args.f0_method,
        index=args.index,
        index_rate=args.index_rate,
        rms_mix=args.rms_mix,
        protect=args.protect,
        silence_thresh=args.silence_thresh,
        min_silence_len=args.min_silence_len,
        max_segment_sec=args.max_segment_sec,
    )

    if args.converted_only or not args.inst:
        log("完成（仅转换）")
        return 0

    log("混音中（不做归一化，仅按 dB 增益）")
    fmt = "mp3" if args.out.lower().endswith(".mp3") else "wav"
    mix_tracks(
        [(conv_path, args.main_gain), (args.inst, args.inst_gain)],
        args.out,
        output_sr=44100,
        fmt=fmt,
    )
    log("完成: %s" % args.out)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        log("失败")
        traceback.print_exc()
        sys.exit(1)
