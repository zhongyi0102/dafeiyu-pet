# -*- coding: utf-8 -*-
r"""cover.py — AI 翻唱流水线（桌宠侧调用：搜歌→分离→换音色→混音）。"""
import logging
import os
import subprocess
import sys
import time
from petcore.timeouts import (
    COVER_KILL_WAIT, COVER_TOTAL, COVER_STAGE, COVER_MIX, COVER_SEEDVC_IDLE, seedvc_timeout,
)
from petcore.voice.cover_dsp import (
    AUTO_PITCH_MAX_BACKING_SHIFT,
    AUTO_PITCH_SAFE_HIGH_MIDI,
    AUTO_PITCH_SAFE_LOW_MIDI,
    AUTO_PITCH_TARGET_CENTER_MIDI,
    REVERB_TAIL_MIN_SONG_SEC,
    REVERB_TAIL_SEC,
    TARGET_INST_RMS,
    TARGET_VOCAL_RMS,
    _active_rms,
    _biquad_peaking,
    _choose_midi_pitch_plan,
    _detect_f0_stats as _dsp_detect_f0_stats,
    _dynamic_deess_zero_phase,
    _make_bandpass_reverb_ir,
    _make_studio_plate_ir,
    _median_filter_1d,
    _mix_stdlib,
    _mix_studio,
    _ms_sidechain_duck_inst,
    _polish_vocal_stereo,
    _prepare_inst_stereo,
    _read_wav,
    _read_wav_np,
    _resample,
    _soft_limit,
    _true_peak_limit_chunked,
    _two_stage_compress,
)

__all__ = [
    "AUTO_PITCH_MAX_BACKING_SHIFT",
    "AUTO_PITCH_SAFE_HIGH_MIDI",
    "AUTO_PITCH_SAFE_LOW_MIDI",
    "AUTO_PITCH_TARGET_CENTER_MIDI",
    "REVERB_TAIL_MIN_SONG_SEC",
    "REVERB_TAIL_SEC",
    "TARGET_INST_RMS",
    "TARGET_VOCAL_RMS",
    "_active_rms",
    "_biquad_peaking",
    "_choose_midi_pitch_plan",
    "_dynamic_deess_zero_phase",
    "_make_bandpass_reverb_ir",
    "_make_studio_plate_ir",
    "_median_filter_1d",
    "_mix_stdlib",
    "_mix_studio",
    "_ms_sidechain_duck_inst",
    "_polish_vocal_stereo",
    "_prepare_inst_stereo",
    "_read_wav",
    "_read_wav_np",
    "_resample",
    "_soft_limit",
    "_true_peak_limit_chunked",
    "_two_stage_compress",
]

from petcore.voice.cover_proc import (  # noqa: F401
    CANCEL_MSG,
    CoverCancelled,
    CoverStalled,
    _kill_tree,
    _run_cancellable,
    _stage_timeout,
)

_logger = logging.getLogger("dafeiyu")


def log(msg, level=logging.INFO):
    """与主程序一致的 log(text, level) 函数式接口。"""
    try:
        _logger.log(level, msg)
    except Exception:
        pass


def _cover_dir():
    r"""翻唱工作目录：data\voice\cover\。"""
    from petcore import consts as C
    d = C.DATA_VOICE_COVER_DIR
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        pass
    _migrate_legacy_cover_dir(d)
    return d


def _migrate_legacy_cover_dir(new_dir):
    """把旧版项目根的 cover_cache 复制到新目录（不删原件，新数据优先）。"""
    base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    legacy = os.path.join(base, "cover_cache")
    if os.path.abspath(legacy) == os.path.abspath(new_dir) or not os.path.isdir(legacy):
        return
    try:
        names = os.listdir(legacy)
    except OSError:
        return
    import shutil
    moved = 0
    for name in names:
        src, dst = os.path.join(legacy, name), os.path.join(new_dir, name)
        if os.path.exists(dst):
            continue
        try:
            (shutil.copy2 if os.path.isfile(src) else shutil.copytree)(src, dst)
            moved += 1
        except OSError:
            continue
    if moved:
        log("[翻唱] 已把旧目录 cover_cache 的 %d 项迁到 data/voice/cover（原件保留）" % moved)


def _python():
    """RVC 环境的 Python（按 __file__ 推导，不写死盘符）。

    可用 DFY_RVC_PY 环境变量覆盖（换盘/换机器时用）。
    """
    env = os.environ.get("DFY_RVC_PY")
    if env:
        return env
    base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, "voice-server", "engines", "rvc311",
                        "Scripts", "python.exe")


def _tools(name):
    """定位 tools/ 下脚本（打包后按 exe同级 -> _MEIPASS -> 源码 优先级查找）。"""
    cands = []
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        cands.append(("exe同级", os.path.join(exe_dir, "tools", name)))
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            cands.append(("_MEIPASS", os.path.join(meipass, "tools", name)))
    src_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    cands.append(("源码", os.path.join(src_dir, "tools", name)))
    for src, p in cands:
        if os.path.exists(p):
            log("[翻唱] tools 脚本命中(%s): %s" % (src, p))
            return p
    tried = "; ".join("%s=%s" % (s, p) for s, p in cands)
    log("[翻唱] tools 脚本未找到: %s（已尝试: %s）" % (name, tried), logging.WARNING)
    return cands[0][1]


def _child_env():
    """给外部 venv 的子进程准备干净环境（frozen 时剔除 PyInstaller 注入变量）。"""
    env = dict(os.environ)
    if not getattr(sys, "frozen", False):
        return env
    # PyInstaller 注入的键
    for k in list(env.keys()):
        ku = k.upper()
        if ku.startswith("_PYI_") or ku == "_MEIPASS" or ku == "_MEIPASS2":
            env.pop(k, None)
    # 会干扰外部解释器的 Python 环境变量
    for k in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP",
              "PYTHONEXECUTABLE", "PYTHONUSERBASE", "PYTHONNOUSERSITE"):
        env.pop(k, None)
    # 从 PATH 里剔除 exe 解包目录（防止优先加载到 exe 自带的 DLL）
    meipass = getattr(sys, "_MEIPASS", None)
    exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    drop = set()
    for p in (meipass, exe_dir):
        if p:
            drop.add(os.path.normcase(os.path.normpath(p)))
    parts = env.get("PATH", "").split(os.pathsep)
    kept = [p for p in parts
            if os.path.normcase(os.path.normpath(p)) not in drop]
    if kept:
        env["PATH"] = os.pathsep.join(kept)
    log("[翻唱] 子进程环境已净化（移除 %d 个 PyInstaller 变量）"
        % (len(os.environ) - len(env)))
    return env


def _check_python():
    """检查外部 RVC 解释器是否存在。返回 (ok, 错误信息)。"""
    py = _python()
    if os.path.exists(py):
        return True, ""
    msg = ("找不到 RVC 环境的 Python: %s；翻唱需要外部语音环境"
           "（torch + RVC 源码 + 音色模型），请确认该目录存在。" % py)
    log("[翻唱] %s" % msg, logging.ERROR)
    return False, "找不到 RVC 环境（%s）" % py


def _prepare_sep_input(mp3, out_dir, quick, report):
    """快唱模式先自动定位并截取 20s 副歌高潮段，否则整首分离。返回分离输入路径。"""
    if not quick:
        report("[2/4] 正在分离人声和伴奏…")
        return mp3
    from petcore.voice.quick_sing import extract_highlight_wav
    report("[2/4] 正在定位 20 秒高潮副歌片段…")
    clip_wav = os.path.join(out_dir, "highlight_20s.wav")
    s_sec, e_sec, clip_err = extract_highlight_wav(mp3, clip_wav)
    if not clip_err and os.path.exists(clip_wav):
        report("[2/4] 已截取副歌高潮（%.1fs–%.1fs），正在分离人声…" % (s_sec, e_sec))
        return clip_wav
    report("[2/4] 高潮截取跳过，回退整首分离…")
    return mp3


def _register_library(work, out_dir, final, mp3, name, artist):
    """翻唱成功后自动清理中间产物 + 同名去重并登记进「她的歌单」。"""
    try:
        from petcore.voice import cover_library as _cl
        _cl.clean_intermediates_in_dir(out_dir, final, mp3_path=mp3)
        _cl.register_track(work, final, title=name, artist=artist, dedup=True)
    except Exception as _ex:
        log("[翻唱] 清理中间产物/登记曲库失败（不影响播放）: %s" % _ex, logging.WARNING)


def _log_timing_summary(timings, t0):
    """输出分阶段耗时汇总日志（精确到 0.1s）。"""
    keys = ("下载", "分离", "F0定调", "转换", "移调", "混音")
    parts = ["%s=%.1fs" % (k, timings[k]) for k in keys if k in timings]
    parts.append("总耗时=%.1fs" % (time.monotonic() - t0))
    log("[翻唱][耗时汇总] %s" % " | ".join(parts))


def _acquire_stems(query, work, out_dir, mp3, quick, report, deadline,
                   cancel_event, timings=None):
    """阶段 1-2：下载原曲 + UVR5 分离。返回 (name, artist, vocals, inst, err)，err 已带中文前缀。"""
    from petcore.island import lyrics as L

    def stop():
        return cancel_event is not None and cancel_event.is_set()

    report("[1/4] 正在搜索并下载《%s》…" % query)
    t_dl = time.monotonic()
    name, artist, err = L.download_song(query, mp3, br=320)
    if timings is not None:
        timings["下载"] = time.monotonic() - t_dl
    if stop():
        return "", "", "", "", CANCEL_MSG
    if err:
        return "", "", "", "", "下载失败：%s" % err
    report("[1/4] 已下载《%s》- %s" % (name, artist))
    sep_input = _prepare_sep_input(mp3, out_dir, quick, report)
    if deadline is not None and deadline - time.monotonic() <= 0:
        return name, artist, "", "", "翻唱总时限已到"
    t_sep = time.monotonic()
    vocals, inst, err = _separate(
        sep_input, out_dir, timeout=_stage_timeout(COVER_STAGE, deadline),
        cancel_event=cancel_event)
    if timings is not None:
        timings["分离"] = time.monotonic() - t_sep
    if stop() or err == CANCEL_MSG:
        return name, artist, "", "", CANCEL_MSG
    if err:
        return name, artist, "", "", "分离失败：%s" % err
    report("[2/4] 人声分离完成")
    return name, artist, vocals, inst, ""


def _run_convert_and_shift(vocals, converted, inst, out_dir, vocal_pitch,
                           inst_shift, med_f0, deadline, cancel_event,
                           timings):
    """并行执行音色转换与伴奏移调（inst_shift != 0 时），混音前 join。"""
    import threading

    mix_inst = inst
    shift_res = {"err": "", "path": ""}
    shift_th = None
    if inst_shift != 0 and inst and os.path.exists(inst):
        shifted_inst = os.path.join(out_dir, "inst_shifted_%+d.wav" % inst_shift)
        shift_res["path"] = shifted_inst

        def _shift_worker():
            t_sh = time.monotonic()
            shift_res["err"] = _pitch_shift_inst(
                inst, inst_shift, shifted_inst,
                timeout=_stage_timeout(COVER_STAGE, deadline),
                cancel_event=cancel_event,
            )
            timings["移调"] = time.monotonic() - t_sh

        shift_th = threading.Thread(target=_shift_worker, daemon=True)
        shift_th.start()

    t_conv = time.monotonic()
    err = _convert(vocals, converted, pitch_override=vocal_pitch, med_f0=med_f0,
                   deadline=deadline, cancel_event=cancel_event)
    timings["转换"] = time.monotonic() - t_conv

    if shift_th is not None:
        if err or (cancel_event is not None and cancel_event.is_set()):
            shift_th.join(timeout=COVER_KILL_WAIT)
        else:
            shift_th.join()

    if (cancel_event is not None and cancel_event.is_set()) or err == CANCEL_MSG:
        return mix_inst, CANCEL_MSG
    if err:
        return mix_inst, "换音色失败：%s" % err
    if shift_th is not None:
        if shift_res["err"] == CANCEL_MSG:
            return mix_inst, CANCEL_MSG
        if shift_res["err"]:
            log("[翻唱] 伴奏移调失败，回退原伴奏: %s" % shift_res["err"], logging.WARNING)
        elif os.path.exists(shift_res["path"]):
            mix_inst = shift_res["path"]
    return mix_inst, ""


def make_cover(query, progress=None, timeout=COVER_TOTAL, quick=False,
               cancel_event=None):
    """完整翻唱流水线（quick=True 时自动截取 20s 副歌高潮段，纯 CPU 约 90s 内出片）。

    query: 歌名/歌手，如 "勇气 梁静茹"
    progress: 可选回调 fn(stage_text)，用于报告进度
    timeout: 整条流水线总时限（秒），各阶段取 min(阶段上限, 剩余)
    cancel_event: 可选 threading.Event，set 后立即终止子进程并返回 err="已取消"
    返回 (成品路径, 歌名, 歌手, err)
    """
    deadline = time.monotonic() + float(timeout) if timeout else None
    from petcore.voice import cover_post as _cp
    _cp.configure_cover_env()

    def cancelled():
        return cancel_event is not None and cancel_event.is_set()

    def timed_out():
        return deadline is not None and deadline - time.monotonic() <= 0

    mark = [time.monotonic(), ""]

    def report(msg):
        now = time.monotonic()
        if mark[1]:
            log("[翻唱][耗时] %s → %.1fs" % (mark[1], now - mark[0]))
        mark[0], mark[1] = now, msg
        log("[翻唱] %s" % msg)
        if progress:
            try:
                progress(msg)
            except Exception:
                pass

    t_total = time.monotonic()
    timings = {}
    work = _cover_dir()
    os.makedirs(work, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    safe = "".join(c for c in query if c not in r'\/:*?"<>|')[:20] or "song"
    mp3 = os.path.join(work, "%s_%s.mp3" % (safe, stamp))
    out_dir = os.path.join(work, "%s_%s" % (safe, stamp))
    os.makedirs(out_dir, exist_ok=True)
    try:
        name, artist, vocals, inst, err = _acquire_stems(
            query, work, out_dir, mp3, quick, report, deadline, cancel_event,
            timings=timings)
        if err:
            return "", name, artist, err

        # ---- 3. 换音色 + 伴奏并行移调 ----
        report("[3/4] 正在换成大肥鱼的声音…")
        converted = os.path.join(out_dir, "converted.wav")
        t_f0 = time.monotonic()
        vocal_pitch, inst_shift, med_f0 = _estimate_auto_pitch_plan(vocals)
        timings["F0定调"] = time.monotonic() - t_f0
        if timed_out():
            return "", name, artist, "翻唱总时限已到"
        mix_inst, err = _run_convert_and_shift(
            vocals, converted, inst, out_dir, vocal_pitch, inst_shift, med_f0,
            deadline, cancel_event, timings,
        )
        if err:
            return "", name, artist, err
        report("[3/4] 音色转换完成")
        converted = _cp.maybe_enhance_singing(converted, vocals, out_dir)

        # ---- 4. 混音收尾 ----
        if cancelled():
            return "", name, artist, CANCEL_MSG
        report("[4/4] 正在混音收尾…")
        final = os.path.join(out_dir, "%s_翻唱.wav" % safe)
        t_mix = time.monotonic()
        err = _mix(converted, mix_inst, final)
        timings["混音"] = time.monotonic() - t_mix
        if err:
            return "", name, artist, "混音失败：%s" % err
        if cancelled():
            return "", name, artist, CANCEL_MSG
        _register_library(work, out_dir, final, mp3, name, artist)
        report("完成！")
        return final, name, artist, ""
    finally:
        _log_timing_summary(timings, t_total)


def _pick_stems(names, out_dir):
    """在文件名列表里挑人声/伴奏（audio-separator 命名含 (Vocals)/(Instrumental)）。"""
    vocals = inst = ""
    for f in names:
        low = f.lower()
        if not low.endswith((".wav", ".flac", ".mp3")):
            continue
        p = os.path.join(out_dir, f)
        if not os.path.isfile(p):
            continue
        if "(vocals)" in low or ("vocal" in low and "instrument" not in low):
            if not vocals or "(vocals)" in low:
                vocals = p
        elif "(instrumental)" in low or "instrument" in low:
            if not inst or "(instrumental)" in low:
                inst = p
    return vocals, inst


def _separate(mp3_path, out_dir, timeout=COVER_STAGE, cancel_event=None):
    """UVR5 分离。返回 (vocals, instrumental, err)。"""
    okpy, pyerr = _check_python()
    if not okpy:
        return "", "", pyerr
    script = _tools("_separate.py")
    if not os.path.exists(script):
        msg = "找不到分离脚本: %s" % script
        log("[翻唱] %s" % msg, logging.ERROR)
        return "", "", msg
    try:
        r = _run_cancellable(
            [_python(), "-u", script, mp3_path, out_dir],
            timeout, env=_child_env(), cancel_event=cancel_event)
    except CoverCancelled:
        return "", "", CANCEL_MSG
    except subprocess.TimeoutExpired:
        log("[翻唱] 分离超时（%.0fs）" % timeout, logging.ERROR)
        return "", "", "分离超时"
    except Exception as ex:
        log("[翻唱] 分离子进程异常: %s: %s"
            % (type(ex).__name__, ex), logging.ERROR)
        return "", "", "%s: %s" % (type(ex).__name__, ex)
    if r.returncode != 0:
        return "", "", (r.stderr or r.stdout or "")[-300:]

    # 优先：脚本 stdout 逐行打印的实际输出文件名（_separate.py 的 print(base_name)）
    printed = [os.path.basename(s.strip()) for s in (r.stdout or "").splitlines()
               if s.strip()]
    vocals, inst = _pick_stems(printed, out_dir)
    # 兜底：目录模糊匹配
    if not vocals or not inst:
        try:
            fv, fi = _pick_stems(sorted(os.listdir(out_dir)), out_dir)
        except OSError:
            fv = fi = ""
        vocals = vocals or fv
        inst = inst or fi
    if not vocals:
        return "", "", "没找到人声文件"
    return vocals, inst, ""


def _rvc_model_path():
    """翻唱用的 RVC 音色模型。

    默认 lisy.pth（李诗雅，2026-12 在 Colab T4 上训完的 v2/40k 权重）。
    换音色只要放一个新的 .pth 到 models/rvc/ 并改这里或设 RVC_MODEL 环境变量。
    """
    env = os.environ.get("RVC_MODEL")
    if env and os.path.isfile(env):
        return env
    base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    mdir = os.path.join(base, "voice-server", "models", "rvc")
    for name in ("lisy.pth", "qingqiu.pth", "xiaoxiao.pth"):
        p = os.path.join(mdir, name)
        if os.path.isfile(p):
            return p
    return ""


# 通用翻唱参数（0.75 索引提炼音色，异常自动回退无索引）
RVC_PROTECT = "0.33"
RVC_INDEX_RATE = "0.75"
SEEDVC_CFG_RATE = "0.68"


def _detect_f0_stats(vocals_path):
    """估算活跃段基频统计，返回 (p10_midi, p50_midi, p92_midi, med_hz)。"""
    return _dsp_detect_f0_stats(vocals_path, log_fn=log)


def _detect_median_f0(vocals_path):
    """兼容接口：估算人声活跃段中位基频（Hz），失败返回 0.0。"""
    _p10, _p50, _p92, med_hz = _detect_f0_stats(vocals_path)
    return med_hz


def _estimate_auto_pitch_plan(vocals_path):
    """计算人声与伴奏的双移调方案，返回 (vocal_pitch, inst_shift, med_f0)。

    支持环境变量覆盖：
      - RVC_PITCH：直接指定人声半音（伴奏默认不动，除非同时指定 RVC_PITCH_ALL）
      - RVC_PITCH_ALL：人声与伴奏同步升降半音（类似 AICoverGen -pall）
    """
    env_p = (os.environ.get("RVC_PITCH") or "").strip()
    env_all = (os.environ.get("RVC_PITCH_ALL") or "").strip()
    if env_p or env_all:
        try:
            p_all = int(env_all) if env_all else 0
            p_voc = int(env_p) if env_p else p_all
            return p_voc, p_all, 0.0
        except ValueError:
            pass

    p10, p50, p92, med_hz = _detect_f0_stats(vocals_path)
    if med_hz <= 0.0:
        return 0, 0, 0.0
    vp, ish = _choose_midi_pitch_plan(p10, p50, p92)
    log("[翻唱] MIDI 定调: P10=%.1f P50=%.1f P92=%.1f (%.1fHz) -> vocal=%+d, inst=%+d"
        % (p10, p50, p92, med_hz, vp, ish))
    return vp, ish, med_hz


def _estimate_auto_pitch(vocals_path):
    """兼容旧接口：返回 (vocal_pitch, med_f0)。"""
    vp, _ish, med = _estimate_auto_pitch_plan(vocals_path)
    return vp, med


def _pitch_shift_inst(inst_path, semitones, out_path, timeout=COVER_STAGE,
                      cancel_event=None):
    """用 ffmpeg rubberband 对伴奏做保速升降调（不改时长），失败时回退 librosa。"""
    if not semitones:
        return ""
    import math
    factor = 2.0 ** (float(semitones) / 12.0)
    try:
        r = _run_cancellable(
            ["ffmpeg", "-y", "-v", "error", "-i", inst_path,
             "-af", "rubberband=pitch=%.6f:transients=crisp:pitchq=quality" % factor,
             "-c:a", "pcm_s16le", out_path],
            timeout, cancel_event=cancel_event)
        if r.returncode == 0 and os.path.exists(out_path) and os.path.getsize(out_path) > 1000:
            log("[翻唱] 伴奏已同步移调 %+d 半音 (rubberband)" % semitones)
            return ""
    except CoverCancelled:
        return CANCEL_MSG
    except Exception:
        pass
    if cancel_event is not None and cancel_event.is_set():
        return CANCEL_MSG
    try:
        import librosa
        import wave
        import numpy as np
        arr, sr = _read_wav_np(inst_path)
        shifted_ch = [
            librosa.effects.pitch_shift(arr[:, c], sr=sr, n_steps=float(semitones))
            for c in range(arr.shape[1])
        ]
        out_arr = np.stack(shifted_ch, axis=1)
        pcm = np.clip(out_arr * 32767.0, -32768, 32767).astype(np.int16)
        with wave.open(out_path, "wb") as w:
            w.setnchannels(out_arr.shape[1])
            w.setsampwidth(2)
            w.setframerate(int(sr))
            w.writeframes(pcm.tobytes())
        log("[翻唱] 伴奏已同步移调 %+d 半音 (librosa)" % semitones)
        return ""
    except Exception as ex:
        return "%s: %s" % (type(ex).__name__, ex)


def _select_seedvc_ref(vocals_path, mdir):
    """按人声活跃段能量自动锁定 1 条干净棚录参考音频（calm / bright / energetic）。"""
    env_ref = (os.environ.get("SEEDVC_REF") or "").strip()
    if env_ref and os.path.exists(env_ref):
        return env_ref

    tier = "bright"
    if vocals_path and os.path.exists(vocals_path):
        try:
            import numpy as np
            arr, sr = _read_wav_np(vocals_path)
            mono = arr.mean(axis=1).astype(np.float32)
            if mono.size >= sr:
                act_rms = _active_rms(mono, sr)
                # 用活跃段 1-4kHz 亮度占比辅助区分抒情/流行/激昂
                n_fft = min(mono.size, int(sr * 30))
                mid = mono.size // 2
                seg = mono[max(0, mid - n_fft // 2):min(mono.size, mid + n_fft // 2)]
                spec = np.abs(np.fft.rfft(seg)) ** 2
                freqs = np.fft.rfftfreq(seg.size, 1.0 / float(sr))
                tot = float(np.sum(spec[freqs >= 80.0])) + 1e-12
                bright_ratio = float(np.sum(spec[(freqs >= 1000.0) & (freqs <= 4500.0)])) / tot
                score = act_rms * 4.5 + bright_ratio
                if score < 0.55:
                    tier = "calm"
                elif score >= 0.95:
                    tier = "energetic"
                else:
                    tier = "bright"
        except Exception:
            tier = "bright"

    order = {
        "calm": (
            "lisy_ref_true_calm_8s.wav", "lisy_ref_calm.wav",
            "lisy_ref_true_bright_8s.wav", "lisy_ref_bright.wav",
            "lisy_ref_true_energetic_8s.wav", "lisy_ref_energetic.wav",
        ),
        "bright": (
            "lisy_ref_true_bright_8s.wav", "lisy_ref_bright.wav",
            "lisy_ref_true_calm_8s.wav", "lisy_ref_calm.wav",
            "lisy_ref_true_energetic_8s.wav", "lisy_ref_energetic.wav",
        ),
        "energetic": (
            "lisy_ref_true_energetic_8s.wav", "lisy_ref_energetic.wav",
            "lisy_ref_true_bright_8s.wav", "lisy_ref_bright.wav",
            "lisy_ref_true_calm_8s.wav", "lisy_ref_calm.wav",
        ),
    }[tier]
    for fname in order:
        p = os.path.join(mdir, fname)
        if os.path.exists(p):
            return p
    return os.path.join(mdir, "lisy_ref_true_calm_8s.wav")


def _seedvc_ready(vocals_path=None):
    """若本地 Seed-VC 微调模型与源码齐备（且未强制 COVER_ENGINE=rvc），返回 (ckpt, cfg, ref)。"""
    if os.environ.get("COVER_ENGINE", "").strip().lower() == "rvc":
        return None
    base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    src = os.path.join(base, "voice-server", "src", "seed-vc", "inference.py")
    mdir = os.path.join(base, "voice-server", "models", "seedvc")
    ckpt = os.environ.get("SEEDVC_MODEL") or os.path.join(mdir, "lisy_seedvc_ft_1500.pth")
    cfg = os.environ.get("SEEDVC_CONFIG") or os.path.join(
        mdir, "config_dit_mel_seed_uvit_whisper_base_f0_44k.yml"
    )
    ref = _select_seedvc_ref(vocals_path, mdir)
    if all(os.path.exists(p) for p in (src, ckpt, cfg, ref)):
        return ckpt, cfg, ref
    return None


def _wav_dur(path):
    """wav 时长（秒），读取失败返回 0。"""
    try:
        import wave
        with wave.open(path, "rb") as w:
            return w.getnframes() / float(w.getframerate() or 1)
    except Exception:
        return 0.0


def _tail(r, n=2000):
    return (r.stderr or r.stdout or "")[-n:]


def _rvc_timeout_cap():
    raw = (os.environ.get("DFY_COVER_RVC_TIMEOUT") or "").strip()
    if raw:
        try:
            return max(30.0, float(raw))
        except ValueError:
            pass
    return min(float(COVER_MIX), 300.0)


def _seedvc_timeout_cap(dur_sec):
    raw = (os.environ.get("DFY_COVER_SEEDVC_MAX") or "").strip()
    cap = 1200.0
    if raw:
        try:
            cap = max(60.0, float(raw))
        except ValueError:
            pass
    return min(float(seedvc_timeout(dur_sec)), cap)


def _convert_rvc(vocals, out_path, pitch, med_f0, deadline, cancel_event):
    """尝试本地 RVC（默认真声 lisy.pth），返回 ('ok'|'cancel'|'fallback', msg)。"""
    if deadline is not None and deadline - time.monotonic() <= 0:
        return "fallback", "翻唱总时限已到"
    script = _tools("rvc_convert_cli.py")
    if not os.path.exists(script):
        msg = "找不到 RVC 转换脚本: %s" % script
        log("[翻唱] %s" % msg, logging.ERROR)
        return "fallback", msg
    model = _rvc_model_path()
    if not model:
        msg = "找不到 RVC 音色模型（models/rvc/*.pth）"
        log("[翻唱] %s" % msg, logging.ERROR)
        return "fallback", msg
    t0 = time.monotonic()
    r = None
    try:
        env = _child_env()
        env["RVC_MODEL"] = model
        log("[翻唱] RVC 换音色: %s (pitch=%+d, f0=%.1fHz, index_rate=%s, protect=%s)"
            % (os.path.basename(model), pitch, med_f0, RVC_INDEX_RATE, RVC_PROTECT))
        r = _run_cancellable(
            [_python(), "-u", script, vocals, out_path,
             "--pitch", str(pitch), "--protect", RVC_PROTECT,
             "--index-rate", RVC_INDEX_RATE, "--chunk", "12"],
            _stage_timeout(_rvc_timeout_cap(), deadline), env=env, cancel_event=cancel_event)
        if r.returncode != 0 and float(RVC_INDEX_RATE or 0) > 0:
            log("[翻唱] RVC 索引异常 rc=%s，回退无索引" % r.returncode, logging.WARNING)
            try:
                os.remove(out_path)
            except OSError:
                pass
            r = _run_cancellable(
                [_python(), "-u", script, vocals, out_path,
                 "--pitch", str(pitch), "--protect", RVC_PROTECT,
                 "--index-rate", "0", "--chunk", "12"],
                _stage_timeout(_rvc_timeout_cap(), deadline), env=env, cancel_event=cancel_event)
    except CoverCancelled:
        return "cancel", CANCEL_MSG
    except subprocess.TimeoutExpired:
        log("[翻唱] RVC 换音色超时（已耗时 %.1fs）" % (time.monotonic() - t0), logging.WARNING)
        return "fallback", "RVC 换音色超时"
    except Exception as ex:
        log("[翻唱] RVC 子进程异常（%.1fs）: %s: %s"
            % (time.monotonic() - t0, type(ex).__name__, ex), logging.WARNING)
        return "fallback", "%s: %s" % (type(ex).__name__, ex)
    if r is not None and r.returncode == 0 and os.path.exists(out_path):
        log("[翻唱] RVC 耗时 %.1fs (rc=0)" % (time.monotonic() - t0))
        return "ok", ""
    if r is not None:
        log("[翻唱] RVC 失败（rc=%s，%.1fs）: %s"
            % (r.returncode, time.monotonic() - t0, _tail(r)), logging.ERROR)
        return "fallback", (r.stderr or r.stdout or "")[-300:] or ("RVC rc=%s" % r.returncode)
    return "fallback", "RVC 转换没产出文件"


def _convert_seedvc(vocals, out_path, pitch, med_f0, deadline, cancel_event):
    """尝试本地 Seed-VC，返回 ('ok'|'cancel'|'fallback', msg)。"""
    if deadline is not None and deadline - time.monotonic() <= 0:
        return "fallback", "翻唱总时限已到"
    seedvc = _seedvc_ready(vocals)
    if not seedvc:
        return "fallback", "Seed-VC 未就绪"
    script = _tools("seedvc_convert_cli.py")
    if not os.path.exists(script):
        return "fallback", "找不到 Seed-VC 转换脚本"
    ckpt, cfg, ref = seedvc
    r, t0 = None, time.monotonic()
    try:
        env = _child_env()
        env["SEEDVC_MODEL"], env["SEEDVC_CONFIG"], env["SEEDVC_REF"] = ckpt, cfg, ref
        log("[翻唱] Seed-VC 换音色: %s (pitch=%+d, f0=%.1fHz, ref=%s, cfg=%s)"
            % (os.path.basename(ckpt), pitch, med_f0, os.path.basename(ref), SEEDVC_CFG_RATE))
        r = _run_cancellable(
            [_python(), "-u", script, vocals, out_path,
             "--pitch", str(pitch), "--cfg", SEEDVC_CFG_RATE],
            _stage_timeout(_seedvc_timeout_cap(_wav_dur(vocals)), deadline), env=env,
            cancel_event=cancel_event, idle_timeout=COVER_SEEDVC_IDLE)
        log("[翻唱] Seed-VC 耗时 %.1fs (rc=%s)" % (time.monotonic() - t0, r.returncode))
    except CoverCancelled:
        return "cancel", CANCEL_MSG
    except subprocess.TimeoutExpired:
        log("[翻唱] Seed-VC 超时（已耗时 %.1fs）" % (time.monotonic() - t0), logging.WARNING)
        return "fallback", "Seed-VC 换音色超时"
    except CoverStalled as ex:
        log("[翻唱] Seed-VC 卡死（%s，已耗时 %.1fs）" % (ex, time.monotonic() - t0), logging.WARNING)
        return "fallback", "Seed-VC 卡死"
    except Exception as ex:
        log("[翻唱] Seed-VC 子进程异常（%.1fs）: %s: %s"
            % (time.monotonic() - t0, type(ex).__name__, ex), logging.WARNING)
        return "fallback", "%s: %s" % (type(ex).__name__, ex)
    if r is not None and r.returncode == 0 and os.path.exists(out_path):
        return "ok", ""
    if r is not None:
        log("[翻唱] Seed-VC 失败（rc=%s）: %s"
            % (r.returncode, _tail(r)), logging.WARNING)
        if cancel_event is not None and cancel_event.is_set():
            return "cancel", CANCEL_MSG
        return "fallback", (r.stderr or r.stdout or "")[-300:] or ("Seed-VC rc=%s" % r.returncode)
    if cancel_event is not None and cancel_event.is_set():
        return "cancel", CANCEL_MSG
    return "fallback", "Seed-VC 转换没产出文件"


def _convert(vocals, out_path, pitch_override=None, med_f0=None,
             deadline=None, cancel_event=None):
    """换音色：默认稳定本地链路（RVC 真声 lisy 优先 → 失败回退 Seed-VC）；Colab 默认关，显式开启时优先尝试。"""
    if pitch_override is None:
        pitch, med_f0 = _estimate_auto_pitch(vocals)
    else:
        pitch, med_f0 = int(pitch_override), float(med_f0 or 0.0)

    from petcore.voice import cover_colab
    c_state, c_err = cover_colab.try_convert(
        vocals, out_path, pitch, med_f0, _select_seedvc_ref, deadline, cancel_event)
    if c_state == "ok":
        return ""
    if c_state == "cancel":
        return c_err
    if c_err:
        log("[翻唱] Colab YingMusic-SVC 失败，自动回退本地引擎: %s" % c_err, logging.WARNING)

    okpy, pyerr = _check_python()
    if not okpy:
        return pyerr

    pref = (os.environ.get("COVER_ENGINE") or "").strip().lower()
    if pref == "rvc":
        chain = [("RVC", _convert_rvc)]
    elif pref == "seedvc":
        chain = [("Seed-VC", _convert_seedvc), ("RVC", _convert_rvc)]
    else:
        chain = [("RVC", _convert_rvc), ("Seed-VC", _convert_seedvc)]

    last_err = ""
    for idx, (name, fn) in enumerate(chain):
        state, err = fn(vocals, out_path, pitch, med_f0, deadline, cancel_event)
        if state == "ok":
            return ""
        if state == "cancel":
            return err or CANCEL_MSG
        if err:
            last_err = err
        if idx + 1 < len(chain):
            next_name = chain[idx + 1][0]
            log("[翻唱] %s 失败，自动切换 %s" % (name, next_name), logging.WARNING)
    return (last_err or "换音色失败")[-300:]


def _mix(converted, inst, out_path):
    """通用混音：优先立体声人声润色混音，缺依赖自动回退纯标准库。"""
    try:
        try:
            return _mix_studio(converted, inst, out_path)
        except ImportError:
            return _mix_stdlib(converted, inst, out_path)
    except Exception as ex:
        import traceback
        log("[翻唱] 混音异常: %s" % traceback.format_exc()[-400:])
        return "%s: %s" % (type(ex).__name__, ex)
