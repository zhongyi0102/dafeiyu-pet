# -*- coding: utf-8 -*-
r"""cover.py — AI 翻唱流水线（桌宠侧调用）

流程：
  1. 按歌名搜索并下载原曲
  2. UVR5 分离人声/伴奏
  3. RVC 把原唱换成目标音色
  4. 混音输出成品

调用方式：后台线程，通过信号回主线程。
"""
import logging
import os
import subprocess
import sys
import time
from petcore.timeouts import COVER_TOTAL, COVER_STAGE, COVER_MIX

_logger = logging.getLogger("dafeiyu")


def log(msg, level=logging.INFO):
    """与主程序一致的 log(text, level) 函数式接口。"""
    try:
        _logger.log(level, msg)
    except Exception:
        pass


def _cover_dir():
    r"""翻唱工作目录：data\voice\cover\。

    原先是项目根的 cover_cache。翻唱中间产物每首约 120 MB
    （原曲 + 人声 + 伴奏 + 转换 + 成品），属于运行数据，
    应和其他数据一起放在 data\ 下便于统一查看与备份。
    """
    from petcore import consts as C
    d = C.DATA_VOICE_COVER_DIR
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        pass
    _migrate_legacy_cover_dir(d)
    return d


def _migrate_legacy_cover_dir(new_dir):
    """把旧版项目根的 cover_cache 里的文件搬到新目录。

    只复制不删除：旧目录原件留着，确认没问题后用户可自行清理。
    新目录已有同名文件就跳过（新数据优先）。
    """
    base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    legacy = os.path.join(base, "cover_cache")
    if os.path.abspath(legacy) == os.path.abspath(new_dir):
        return
    if not os.path.isdir(legacy):
        return
    try:
        names = os.listdir(legacy)
    except OSError:
        return
    moved = 0
    for name in names:
        src = os.path.join(legacy, name)
        dst = os.path.join(new_dir, name)
        if not os.path.exists(dst):
            try:
                if os.path.isfile(src):
                    import shutil
                    shutil.copy2(src, dst)
                    moved += 1
                elif os.path.isdir(src):
                    import shutil
                    shutil.copytree(src, dst)
                    moved += 1
            except OSError:
                continue
    if moved:
        log("[翻唱] 已把旧目录 cover_cache 的 %d 项迁到 data/voice/cover（原件保留）"
            % moved)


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
    """定位 tools/ 下的脚本，按优先级查找并记录来源。

    打包后（frozen）：
      1. exe 同级 tools/     —— 用户可自行更新脚本，优先
      2. _MEIPASS/tools/     —— exe 内置
      3. 源码路径            —— 兜底
    源码运行：直接用本文件旁的 tools/。
    """
    cands = []
    frozen = bool(getattr(sys, "frozen", False))
    if frozen:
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
    # 全都没找到：返回首选路径，调用方据此报错并显示期望路径
    tried = "; ".join("%s=%s" % (s, p) for s, p in cands)
    log("[翻唱] tools 脚本未找到: %s（已尝试: %s）" % (name, tried),
        logging.WARNING)
    return cands[0][1]


def _child_env():
    """给外部 venv 的子进程准备干净环境。

    exe 运行时 os.environ 里混入了 PyInstaller 注入的变量
    （_MEIPASS、_PYI_*、PYTHONHOME/PYTHONPATH 等），会让外部 venv
    加载到错误的 DLL / 标准库。这里剔除它们，源码运行时原样返回。
    """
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


def make_cover(query, progress=None, timeout=COVER_TOTAL):
    """完整翻唱流水线。

    query: 歌名/歌手，如 "勇气 梁静茹"
    progress: 可选回调 fn(stage_text)，用于报告进度
    返回 (成品路径, 歌名, 歌手, err)
    """
    def report(msg):
        log("[翻唱] %s" % msg)
        if progress:
            try:
                progress(msg)
            except Exception:
                pass

    from petcore.island import lyrics as L

    work = _cover_dir()
    os.makedirs(work, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    safe = "".join(c for c in query if c not in r'\/:*?"<>|')[:20] or "song"
    mp3 = os.path.join(work, "%s_%s.mp3" % (safe, stamp))

    # ---- 1. 下载 ----
    report("[1/4] 正在搜索并下载《%s》…" % query)
    name, artist, err = L.download_song(query, mp3, br=320)
    if err:
        return "", "", "", "下载失败：%s" % err
    report("[1/4] 已下载《%s》- %s" % (name, artist))

    # ---- 2. UVR5 分离 ----
    report("[2/4] 正在分离人声和伴奏…")
    out_dir = os.path.join(work, "%s_%s" % (safe, stamp))
    os.makedirs(out_dir, exist_ok=True)
    vocals, inst, err = _separate(mp3, out_dir)
    if err:
        return "", name, artist, "分离失败：%s" % err
    report("[2/4] 人声分离完成")

    # ---- 3. RVC 换音色（含自适应人声/伴奏双移调） ----
    report("[3/4] 正在换成大肥鱼的声音…")
    converted = os.path.join(out_dir, "converted.wav")
    vocal_pitch, inst_shift, med_f0 = _estimate_auto_pitch_plan(vocals)
    err = _convert(vocals, converted, pitch_override=vocal_pitch, med_f0=med_f0)
    if err:
        return "", name, artist, "换音色失败：%s" % err
    report("[3/4] 音色转换完成")

    # ---- 4. 伴奏同步移调（高音男声场景，避免 +12 顶爆音域且保持合调） + 混音 ----
    mix_inst = inst
    if inst_shift != 0 and inst and os.path.exists(inst):
        report("[4/4] 正在同步移调伴奏（%+d 半音）…" % inst_shift)
        shifted_inst = os.path.join(out_dir, "inst_shifted_%+d.wav" % inst_shift)
        shift_err = _pitch_shift_inst(inst, inst_shift, shifted_inst)
        if shift_err:
            log("[翻唱] 伴奏移调失败，回退原伴奏: %s" % shift_err, logging.WARNING)
        else:
            mix_inst = shifted_inst

    report("[4/4] 正在混音收尾…")
    final = os.path.join(out_dir, "%s_翻唱.wav" % safe)
    err = _mix(converted, mix_inst, final)
    if err:
        return "", name, artist, "混音失败：%s" % err
    # 翻唱成功后自动清理中间产物 + 同名去重并登记进「她的歌单」
    try:
        from petcore.voice import cover_library as _cl
        _cl.clean_intermediates_in_dir(out_dir, final, mp3_path=mp3)
        _cl.register_track(work, final, title=name, artist=artist, dedup=True)
    except Exception as _ex:
        log("[翻唱] 清理中间产物/登记曲库失败（不影响播放）: %s" % _ex, logging.WARNING)
    report("完成！")

    return final, name, artist, ""


def _separate(mp3_path, out_dir):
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
        r = subprocess.run(
            [_python(), "-u", script, mp3_path, out_dir],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=COVER_STAGE, env=_child_env(),
            creationflags=subprocess.CREATE_NO_WINDOW)
    except Exception as ex:
        log("[翻唱] 分离子进程异常: %s: %s"
            % (type(ex).__name__, ex), logging.ERROR)
        return "", "", "%s: %s" % (type(ex).__name__, ex)
    if r.returncode != 0:
        return "", "", (r.stderr or r.stdout or "")[-300:]

    vocals = inst = ""
    for f in os.listdir(out_dir):
        low = f.lower()
        p = os.path.join(out_dir, f)
        if "vocal" in low and "instrument" not in low:
            vocals = p
        elif "instrument" in low:
            inst = p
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


# 通用翻唱参数（index_rate=0 杜绝 Windows CPU 下 158MB FAISS 索引触发 0xC0000005 崩溃）
RVC_PROTECT = "0.45"
RVC_INDEX_RATE = "0"
# 双阈值自适应移调：
# - 男低/男中音 (<185Hz)：纯人声 +12（整八度），伴奏不动，落入 260~370Hz 舒适女声区
# - 男高音 (185~250Hz，如 213~235Hz)：若强行 +12 会顶爆至 450~625Hz 尖嗓；
#   改为人声与伴奏同步升 +2~+6 半音，对准 lisy 黄金唱歌区 (~290Hz)，既不跑调又不超音域
# - 女声 (>=250Hz)：保持 (0, 0)
AUTO_PITCH_LOW_MALE_HZ = 185.0
AUTO_PITCH_MALE_HZ = 250.0
AUTO_PITCH_TARGET_HZ = 290.0


def _detect_median_f0(vocals_path):
    """估算人声活跃段中位基频（Hz），失败返回 0.0。"""
    try:
        import librosa
        import numpy as np
        arr, sr = _read_wav_np(vocals_path)
        mono = arr.mean(axis=1).astype(np.float32)
        if mono.size < sr:
            return 0.0
        if sr != 16000:
            step = max(1, int(round(sr / 16000.0)))
            mono = mono[::step]
            sr = sr / float(step)
        max_n = int(45 * sr)
        if mono.size > max_n:
            mid = mono.size // 2
            mono = mono[mid - max_n // 2:mid + max_n // 2]
        f0 = librosa.yin(mono, fmin=70.0, fmax=600.0, sr=sr,
                         frame_length=2048, hop_length=512)
        rms = librosa.feature.rms(y=mono, frame_length=2048, hop_length=512)[0]
        n = min(len(f0), len(rms))
        f0, rms = f0[:n], rms[:n]
        active = (rms > max(0.015, float(np.percentile(rms, 60)) * 0.5)) & (
            f0 > 75.0) & (f0 < 580.0)
        if int(np.sum(active)) < 10:
            return 0.0
        return float(np.median(f0[active]))
    except Exception as ex:
        log("[翻唱] 自动音高检测跳过（默认 pitch=0）: %s" % ex)
        return 0.0


def _estimate_auto_pitch_plan(vocals_path):
    """计算人声与伴奏的双移调方案，返回 (vocal_pitch, inst_shift, med_f0)。

    支持环境变量覆盖：
      - RVC_PITCH：直接指定人声半音（伴奏默认不动，除非同时指定 RVC_PITCH_ALL）
      - RVC_PITCH_ALL：人声与伴奏同步升降半音（类似 AICoverGen -pall）
    """
    import math
    env_p = (os.environ.get("RVC_PITCH") or "").strip()
    env_all = (os.environ.get("RVC_PITCH_ALL") or "").strip()
    if env_p or env_all:
        try:
            p_all = int(env_all) if env_all else 0
            p_voc = int(env_p) if env_p else p_all
            return p_voc, p_all, 0.0
        except ValueError:
            pass

    med = _detect_median_f0(vocals_path)
    if med <= 0.0:
        return 0, 0, 0.0
    if med < AUTO_PITCH_LOW_MALE_HZ:
        return 12, 0, med
    if med < AUTO_PITCH_MALE_HZ:
        shift = int(round(12.0 * math.log2(AUTO_PITCH_TARGET_HZ / med)))
        shift = max(2, min(6, shift))
        return shift, shift, med
    return 0, 0, med


def _estimate_auto_pitch(vocals_path):
    """兼容旧接口：返回 (vocal_pitch, med_f0)。"""
    vp, _ish, med = _estimate_auto_pitch_plan(vocals_path)
    return vp, med


def _pitch_shift_inst(inst_path, semitones, out_path):
    """用 ffmpeg rubberband 对伴奏做保速升降调（不改时长），失败时回退 librosa。"""
    if not semitones:
        return ""
    import math
    factor = 2.0 ** (float(semitones) / 12.0)
    try:
        r = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", inst_path,
             "-af", "rubberband=pitch=%.6f" % factor,
             "-c:a", "pcm_s16le", out_path],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=COVER_STAGE,
            creationflags=subprocess.CREATE_NO_WINDOW)
        if r.returncode == 0 and os.path.exists(out_path) and os.path.getsize(out_path) > 1000:
            log("[翻唱] 伴奏已同步移调 %+d 半音 (rubberband)" % semitones)
            return ""
    except Exception:
        pass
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


def _seedvc_ready():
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
    ref = os.environ.get("SEEDVC_REF") or os.path.join(mdir, "lisy_ref_calm.wav")
    if all(os.path.exists(p) for p in (src, ckpt, cfg, ref)):
        return ckpt, cfg, ref
    return None


def _convert(vocals, out_path, pitch_override=None, med_f0=None):
    """换音色：优先使用本地微调 Seed-VC（李诗雅 1500 step），缺失或设 COVER_ENGINE=rvc 时回退 RVC。"""
    okpy, pyerr = _check_python()
    if not okpy:
        return pyerr
    if pitch_override is None:
        pitch, med_f0 = _estimate_auto_pitch(vocals)
    else:
        pitch = int(pitch_override)
        med_f0 = float(med_f0 or 0.0)

    seedvc = _seedvc_ready()
    if seedvc:
        script = _tools("seedvc_convert_cli.py")
        if os.path.exists(script):
            ckpt, cfg, ref = seedvc
            try:
                env = _child_env()
                env["SEEDVC_MODEL"] = ckpt
                env["SEEDVC_CONFIG"] = cfg
                env["SEEDVC_REF"] = ref
                log("[翻唱] Seed-VC 换音色: %s (pitch=%+d, f0=%.1fHz, ref=%s)"
                    % (os.path.basename(ckpt), pitch, med_f0, os.path.basename(ref)))
                r = subprocess.run(
                    [_python(), "-u", script, vocals, out_path,
                     "--pitch", str(pitch), "--cfg", "0.85"],
                    capture_output=True, text=True, encoding="utf-8",
                    errors="replace", timeout=max(COVER_MIX, 900), env=env,
                    creationflags=subprocess.CREATE_NO_WINDOW)
            except Exception as ex:
                log("[翻唱] Seed-VC 子进程异常，自动回退 RVC: %s: %s"
                    % (type(ex).__name__, ex), logging.WARNING)
                r = None
            if r is not None and r.returncode == 0 and os.path.exists(out_path):
                return ""
            if r is not None:
                log("[翻唱] Seed-VC 失败（rc=%s），自动回退 RVC: %s"
                    % (r.returncode, (r.stderr or r.stdout or "")[-200:]),
                    logging.WARNING)

    script = _tools("rvc_convert_cli.py")
    if not os.path.exists(script):
        msg = "找不到 RVC 转换脚本: %s" % script
        log("[翻唱] %s" % msg, logging.ERROR)
        return msg
    model = _rvc_model_path()
    if not model:
        return "找不到 RVC 音色模型（models/rvc/*.pth）"
    try:
        env = _child_env()
        env["RVC_MODEL"] = model
        log("[翻唱] 换音色模型: %s (pitch=%+d, f0=%.1fHz, index_rate=%s, protect=%s)"
            % (os.path.basename(model), pitch, med_f0, RVC_INDEX_RATE, RVC_PROTECT))
        r = subprocess.run(
            [_python(), "-u", script, vocals, out_path,
             "--pitch", str(pitch),
             "--protect", RVC_PROTECT,
             "--index-rate", RVC_INDEX_RATE,
             "--chunk", "12"],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=COVER_MIX, env=env,
            creationflags=subprocess.CREATE_NO_WINDOW)
    except Exception as ex:
        log("[翻唱] 换音色子进程异常: %s: %s"
            % (type(ex).__name__, ex), logging.ERROR)
        return "%s: %s" % (type(ex).__name__, ex)
    if r.returncode != 0:
        return (r.stderr or r.stdout or "")[-300:]
    if not os.path.exists(out_path):
        return "转换没产出文件"
    return ""


def _read_wav(path):
    """读 WAV -> (samples(float list), sr, channels)。纯标准库。"""
    import array
    import wave
    with wave.open(path, "rb") as w:
        sr = w.getframerate()
        ch = w.getnchannels()
        sw = w.getsampwidth()
        n = w.getnframes()
        raw = w.readframes(n)
    if sw == 2:
        a = array.array("h")
        a.frombytes(raw)
        scale = 32768.0
    elif sw == 4:
        a = array.array("i")
        a.frombytes(raw)
        scale = 2147483648.0
    else:
        raise RuntimeError("不支持的位深: %d" % sw)
    samples = [x / scale for x in a]
    return samples, sr, ch


def _resample(samples, src_sr, dst_sr, ch=1):
    """线性插值重采样（够用，避免依赖 librosa）。"""
    if src_sr == dst_sr or not samples:
        return samples
    ratio = float(dst_sr) / float(src_sr)
    n_out = int(len(samples) / ch * ratio) * ch
    out = [0.0] * n_out
    src_n = len(samples) // ch
    for i in range(n_out // ch):
        pos = i / ratio
        i0 = int(pos)
        i1 = min(i0 + 1, src_n - 1)
        frac = pos - i0
        for c in range(ch):
            out[i * ch + c] = (samples[i0 * ch + c] * (1 - frac)
                               + samples[i1 * ch + c] * frac)
    return out


def _biquad_peaking(sr, freq, q, gain_db):
    """通用参量均衡二阶滤波器系数（Audio EQ Cookbook）。"""
    import math
    a_amp = 10.0 ** (gain_db / 40.0)
    w0 = 2.0 * math.pi * freq / float(sr)
    alpha = math.sin(w0) / (2.0 * q)
    cos_w0 = math.cos(w0)
    b0 = 1.0 + alpha * a_amp
    b1 = -2.0 * cos_w0
    b2 = 1.0 - alpha * a_amp
    a0 = 1.0 + alpha / a_amp
    a1 = -2.0 * cos_w0
    a2 = 1.0 - alpha / a_amp
    return [b0 / a0, b1 / a0, b2 / a0], [1.0, a1 / a0, a2 / a0]


def _make_studio_plate_ir(sr, rt60=0.65, predelay_ms=15.0, damp_hz=4000.0):
    """生成通用轻度立体声板式混响脉冲响应（纯 numpy+scipy，固定种子可复现）。"""
    import numpy as np
    from scipy import signal
    rng = np.random.default_rng(42)
    n_pre = int(sr * predelay_ms / 1000.0)
    n_tail = max(1, int(sr * rt60 * 1.15))
    t = np.arange(n_tail, dtype=np.float32) / float(sr)
    decay = np.exp(-6.9078 * t / rt60).astype(np.float32)
    atk = np.minimum(1.0, t / 0.015).astype(np.float32)
    env_ir = decay * atk
    sos_lp = signal.butter(2, min(damp_hz, sr * 0.45), btype="low",
                           fs=sr, output="sos")
    sos_hp = signal.butter(2, 180.0, btype="high", fs=sr, output="sos")
    ir = np.zeros((n_pre + n_tail, 2), dtype=np.float32)
    for ch in range(2):
        noise = rng.standard_normal(n_tail).astype(np.float32) * env_ir
        noise = signal.sosfilt(sos_lp, noise)
        noise = signal.sosfilt(sos_hp, noise)
        rms = float(np.sqrt(np.mean(noise ** 2))) + 1e-8
        ir[n_pre:, ch] = (noise / rms) * 0.035
    return ir


def _read_wav_np(path):
    """读 WAV -> (float32 ndarray [N, ch], sr)。"""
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
        raise RuntimeError("不支持的位深: %d" % sw)
    if ch > 1:
        a = a.reshape(-1, ch)
    else:
        a = a.reshape(-1, 1)
    return a, sr


def _soft_limit(x, knee=0.80, ceil=0.92):
    """透明软拐点限幅：knee 以下完全线性不染色，超出部分平滑压向 ceil，杜绝高音瞬态破音。"""
    import numpy as np
    a = np.asarray(x, dtype=np.float32)
    mag = np.abs(a)
    over = mag > knee
    if not np.any(over):
        return a
    head = max(1e-4, float(ceil - knee))
    out = a.copy()
    excess = (mag[over] - knee) / head
    out[over] = np.sign(a[over]) * (knee + head * np.tanh(excess))
    return out


def _polish_vocal_stereo(v, sr1):
    """通用人声轻润色：85Hz 高通 + 轻去毛刺 + 柔和压缩 + 克制立体声混响。"""
    import numpy as np
    from scipy import signal

    if sr1 > 400 and v.size > 16:
        sos_hp = signal.butter(2, 85.0, btype="high", fs=sr1, output="sos")
        v = signal.sosfilt(sos_hp, v).astype(np.float32)
        if sr1 >= 16000:
            b, a = _biquad_peaking(sr1, 6200.0, 1.4, -2.0)
            v = signal.lfilter(b, a, v).astype(np.float32)
            b, a = _biquad_peaking(sr1, 2800.0, 1.6, -1.2)
            v = signal.lfilter(b, a, v).astype(np.float32)

    rms_v = float(np.sqrt(np.mean(v ** 2))) if v.size else 0.0
    if rms_v > 1e-6:
        v = v * (0.14 / rms_v)
        win = max(1, int(sr1 * 0.025))
        env_v = np.sqrt(
            np.convolve(v ** 2, np.ones(win, dtype=np.float32) / win,
                        mode="same") + 1e-8)
        over = np.maximum(env_v / 0.25, 1.0)
        gain = np.power(over, (1.0 / 2.0) - 1.0).astype(np.float32)
        v = _soft_limit(v * gain, knee=0.78, ceil=0.90)

    if sr1 >= 8000 and v.size > 64:
        ir = _make_studio_plate_ir(sr1, rt60=0.45, predelay_ms=12.0,
                                   damp_hz=3800.0)
        wet_l = signal.fftconvolve(v, ir[:, 0], mode="full")[:v.size]
        wet_r = signal.fftconvolve(v, ir[:, 1], mode="full")[:v.size]
        return np.stack([v + 0.04 * 3.0 * wet_l,
                         v + 0.04 * 3.0 * wet_r], axis=-1).astype(np.float32)
    return np.stack([v, v], axis=-1).astype(np.float32)


def _prepare_inst_stereo(inst, sr1):
    """读取并重采样立体声伴奏，并在 2.6kHz 人声清晰度区做 -1.5dB 极轻避让。"""
    import math
    import numpy as np
    from scipy import signal

    b_raw, sr2 = _read_wav_np(inst)
    b_st = np.repeat(b_raw, 2, axis=1) if b_raw.shape[1] == 1 else b_raw[:, :2]
    if sr2 != sr1 and b_st.shape[0] > 0:
        g = math.gcd(int(sr1), int(sr2))
        b_st = signal.resample_poly(
            b_st, int(sr1) // g, int(sr2) // g, axis=0).astype(np.float32)
    if sr1 >= 16000 and b_st.shape[0] > 16:
        b_eq, a_eq = _biquad_peaking(sr1, 2600.0, 1.2, -1.5)
        b_st = signal.lfilter(b_eq, a_eq, b_st, axis=0).astype(np.float32)
    return b_st


def _mix_studio(converted, inst, out_path):
    """通用立体声混音（numpy + scipy）：保立体声伴奏 + 人声清晰度避让 + 轻润色。"""
    import wave
    import numpy as np

    v_raw, sr1 = _read_wav_np(converted)
    v_st = _polish_vocal_stereo(v_raw.mean(axis=1).astype(np.float32), sr1)

    if inst and os.path.exists(inst):
        b_st = _prepare_inst_stereo(inst, sr1)
        n = min(v_st.shape[0], b_st.shape[0])
        v_st, b_st = v_st[:n], b_st[:n]
        rms_b = float(np.sqrt(np.mean(b_st ** 2))) if b_st.size else 0.0
        if rms_b > 1e-6:
            b_st = b_st * (0.12 / rms_b)
        mix = v_st * 0.90 + b_st * 0.82
    else:
        mix = v_st

    mix = _soft_limit(mix, knee=0.82, ceil=0.93)
    peak = float(np.max(np.abs(mix))) if mix.size else 0.0
    if peak > 0.93:
        mix = mix * (0.93 / peak)
    pcm = np.clip(mix * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(out_path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(int(sr1))
        w.writeframes(pcm.tobytes())
    return ""


def _mix_stdlib(converted, inst, out_path):
    """纯标准库兜底混音（无 numpy/scipy 时使用）。"""
    import array
    import wave
    v, sr1, ch1 = _read_wav(converted)
    if ch1 > 1:
        v = v[::ch1]
    if inst and os.path.exists(inst):
        b, sr2, ch2 = _read_wav(inst)
        if ch2 > 1:
            b = b[::ch2]
        if sr2 != sr1:
            b = _resample(b, sr2, sr1, 1)
        n = min(len(v), len(b))
        out = [v[i] * 0.8 + b[i] * 0.6 for i in range(n)]
    else:
        out = v
    peak = max(abs(x) for x in out) if out else 0.0
    if peak > 0:
        k = 0.95 / peak
        out = [x * k for x in out]
    pcm = array.array("h", [max(-32768, min(32767, int(x * 32767)))
                            for x in out])
    with wave.open(out_path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr1)
        w.writeframes(pcm.tobytes())
    return ""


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
