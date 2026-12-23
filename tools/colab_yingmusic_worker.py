# -*- coding: utf-8 -*-
"""colab_yingmusic_worker.py — Colab T4 远端 YingMusic-SVC 翻唱推理脚本。

流程：
  1. audio-separator[gpu] + dereverb_mel_band_roformer_anvuew_sdr_19.1729.ckpt 去原唱混响
     完成后立即 del sep; gc.collect(); torch.cuda.empty_cache() 防 T4 15GB OOM
  2. 克隆/复用 /content/YingMusic-SVC，热修 my_inference.py 与 bigvgan.py 兼容性
  3. 下载/复用 GiantAILab/YingMusic-SVC 的 YingMusic-SVC-full.pt
  4. fp16=True, diffusion_steps=30, inference_cfg_rate=0.58, semi_tone_shift=pitch 推理输出 WAV
"""
import argparse
import gc
import glob
import os
import re
import shutil
import subprocess
import sys

DEREVERB_MODEL = "dereverb_mel_band_roformer_anvuew_sdr_19.1729.ckpt"
YINGMUSIC_REPO_URL = "https://github.com/GiantAILab/YingMusic-SVC.git"
YINGMUSIC_HF_REPO = "GiantAILab/YingMusic-SVC"
YINGMUSIC_CKPT_NAME = "YingMusic-SVC-full.pt"
DEFAULT_REPO_DIR = "/content/YingMusic-SVC"
DEFAULT_STEPS = 30
DEFAULT_CFG = 0.58


def _free_cuda():
    """释放显存，防止 T4 15GB OOM。"""
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


def _pick_dry_stem(outs, work_dir, fallback):
    """从 audio-separator 输出中挑出去混响后的干声文件。"""
    cands = []
    for o in outs or []:
        p = o if os.path.isabs(o) else os.path.join(work_dir, os.path.basename(o))
        if os.path.isfile(p):
            cands.append(p)
    for p in cands:
        low = os.path.basename(p).lower()
        if "noreverb" in low or "no reverb" in low or "dry" in low:
            return p
    return cands[0] if cands else fallback


def _dereverb_in_process(src_path, work_dir, dry_out_path):
    """独立子进程内部执行的去混响逻辑，进程退出即 100% 归还 CUDA 显存。"""
    os.makedirs(work_dir, exist_ok=True)
    sep = None
    try:
        from audio_separator.separator import Separator
        print("[worker][heartbeat] 加载去混响模型 %s ..." % DEREVERB_MODEL, flush=True)
        sep = Separator(output_dir=work_dir, output_format="wav")
        sep.load_model(model_filename=DEREVERB_MODEL)
        outs = sep.separate(src_path)
        dry = _pick_dry_stem(outs, work_dir, src_path)
        if os.path.abspath(dry) != os.path.abspath(dry_out_path):
            shutil.copy2(dry, dry_out_path)
        print("[worker][heartbeat] 去混响完成: %s" % os.path.basename(dry_out_path), flush=True)
        return 0
    except Exception as ex:
        print("[worker] 去混响子进程异常: %s: %s"
              % (type(ex).__name__, ex), file=sys.stderr, flush=True)
        return 1
    finally:
        if sep is not None:
            del sep
        _free_cuda()


def _dereverb_vocal(src_path, work_dir):
    """在独立短子进程中运行去混响，退出后 100% 释放 T4 显存防长歌碎片 OOM。"""
    os.makedirs(work_dir, exist_ok=True)
    dry_out = os.path.join(work_dir, "vocal_dereverb.wav")
    print("[worker][heartbeat] 启动独立去混响子进程...", flush=True)
    cmd = [
        sys.executable, "-u", os.path.abspath(__file__),
        "--dereverb-only", "--source", os.path.abspath(src_path),
        "--output", dry_out,
    ]
    r = subprocess.run(cmd, check=False)
    if r.returncode == 0 and os.path.isfile(dry_out) and os.path.getsize(dry_out) > 1000:
        print("[worker][heartbeat] 去混响子进程已退出并归还显存", flush=True)
        return dry_out
    print("[worker] 去混响跳过（回退原干声，rc=%s）" % r.returncode,
          file=sys.stderr, flush=True)
    return src_path


def _patch_my_inference(repo_dir):
    """热修 my_inference.py：移除 torchaudio.sox_effects 依赖。"""
    path = os.path.join(repo_dir, "my_inference.py")
    if not os.path.isfile(path):
        return
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        src = f.read()
    patched = src.replace(
        "from Remix.auger import echo_then_reverb_save",
        "echo_then_reverb_save = None",
    )
    patched = re.sub(
        r"^[ \t]*(?:import|from)[ \t]+torchaudio\.sox_effects[^\n]*$",
        "# patched: removed torchaudio.sox_effects",
        patched,
        flags=re.MULTILINE,
    )
    patched = re.sub(
        r"torchaudio\.sox_effects\.apply_effects_tensor\([^)]*\)",
        "(None, 0)",
        patched,
    )
    if patched != src:
        with open(path, "w", encoding="utf-8") as f:
            f.write(patched)
        print("[worker] 已热修 my_inference.py", flush=True)


def _ensure_deps(need_dereverb=False):
    """首次在全新 Colab 运行时补装缺失的轻量依赖（已有 marker 时 0s 跳过）。"""
    marker = "/content/.dfy_ym_deps_ok"
    if not os.path.isfile(marker):
        print("[worker][heartbeat] 首次初始化 Colab 依赖...", flush=True)
        subprocess.run([
            "pip", "install", "-q",
            "munch", "einops", "transformers", "librosa", "pydub", "soundfile",
            "huggingface_hub", "hydra-core", "descript-audio-codec", "pedalboard", "scipy",
        ], check=True)
        try:
            with open(marker, "w", encoding="utf-8") as f:
                f.write("ok\n")
        except OSError:
            pass
    if need_dereverb:
        dr_marker = "/content/.dfy_dr_deps_ok"
        if not os.path.isfile(dr_marker):
            subprocess.run(["pip", "install", "-q", "audio-separator[gpu]"], check=False)
            try:
                with open(dr_marker, "w", encoding="utf-8") as f:
                    f.write("ok\n")
            except OSError:
                pass


def _patch_bigvgan(repo_dir):
    """热修 bigvgan.py：兼容新版 huggingface_hub 的 _from_pretrained 参数签名。"""
    matches = glob.glob(os.path.join(repo_dir, "**", "bigvgan.py"), recursive=True)
    for path in matches:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            src = f.read()
        patched = re.sub(r"(proxies\s*:\s*[^=,\n]+)(,)", r"\1 = None\2", src)
        patched = re.sub(r"(resume_download\s*:\s*[^=,\n]+)(,)", r"\1 = False\2", patched)
        patched = re.sub(r"(local_files_only\s*:\s*[^=,\n]+)(,)", r"\1 = False\2", patched)
        if patched != src:
            with open(path, "w", encoding="utf-8") as f:
                f.write(patched)
            print("[worker] 已热修 %s" % os.path.relpath(path, repo_dir), flush=True)


def _ensure_yingmusic_repo(repo_dir):
    """克隆或复用 YingMusic-SVC 仓库并执行兼容性热修。"""
    if not os.path.isdir(os.path.join(repo_dir, ".git")):
        os.makedirs(os.path.dirname(os.path.abspath(repo_dir)), exist_ok=True)
        subprocess.run(
            ["git", "clone", "--depth", "1", YINGMUSIC_REPO_URL, repo_dir],
            check=True,
        )
    _patch_my_inference(repo_dir)
    _patch_bigvgan(repo_dir)


def _ensure_checkpoint(repo_dir):
    """下载或复用 YingMusic-SVC-full.pt 权重。"""
    ckpt_dir = os.path.join(repo_dir, "checkpoints")
    os.makedirs(ckpt_dir, exist_ok=True)
    local_ckpt = os.path.join(ckpt_dir, YINGMUSIC_CKPT_NAME)
    if os.path.isfile(local_ckpt) and os.path.getsize(local_ckpt) > 1024 * 1024:
        return local_ckpt
    from huggingface_hub import hf_hub_download
    downloaded = hf_hub_download(
        repo_id=YINGMUSIC_HF_REPO,
        filename=YINGMUSIC_CKPT_NAME,
        local_dir=ckpt_dir,
    )
    return downloaded


def _collect_output_wav(out_dir, target_wav):
    """将推理目录中产出的 WAV 复制到目标路径。"""
    if os.path.isfile(target_wav) and os.path.getsize(target_wav) > 1000:
        return True
    wavs = sorted(
        glob.glob(os.path.join(out_dir, "*.wav")),
        key=os.path.getmtime,
        reverse=True,
    )
    if not wavs:
        return False
    os.makedirs(os.path.dirname(os.path.abspath(target_wav)), exist_ok=True)
    shutil.copy2(wavs[0], target_wav)
    return os.path.isfile(target_wav) and os.path.getsize(target_wav) > 1000


_KERNEL_MODEL_CACHE = {}


def _run_inference(repo_dir, ckpt_path, dry_vocal, ref_path, out_path,
                   pitch, steps, cfg):
    """直接调用 YingMusic-SVC load_models_api + run_inference，并在常驻 kernel 缓存显存模型。"""
    import torch

    os.environ["USE_TF"] = "0"
    os.environ["TRANSFORMERS_NO_TF"] = "1"
    infer_out_dir = os.path.join(os.path.dirname(os.path.abspath(out_path)), "ym_out")
    os.makedirs(os.path.join(infer_out_dir, "dfy"), exist_ok=True)
    print("[worker][heartbeat] 启动 YingMusic-SVC 推理: pitch=%+d steps=%d cfg=%.2f"
          % (pitch, steps, cfg), flush=True)
    prev_cwd = os.getcwd()
    os.chdir(repo_dir)
    if repo_dir not in sys.path:
        sys.path.insert(0, repo_dir)
    try:
        import my_inference as MI

        device = torch.device("cuda:0" if torch.cuda.is_available() else "cpu")
        ns = argparse.Namespace(
            source=os.path.abspath(dry_vocal),
            target=os.path.abspath(ref_path),
            diffusion_steps=int(steps),
            checkpoint=os.path.abspath(ckpt_path),
            expname="dfy",
            cuda=device,
            fp16=torch.cuda.is_available(),
            accompany=None,
            config="./configs/YingMusic-SVC.yml",
            length_adjust=1.0,
            inference_cfg_rate=float(cfg),
            f0_condition=True,
            semi_tone_shift=int(pitch),
            output=infer_out_dir,
        )
        cache_key = (os.path.abspath(ckpt_path), str(device), bool(ns.fp16))
        models = _KERNEL_MODEL_CACHE.get(cache_key)
        if models is None:
            print("[worker][heartbeat] 首次加载 YingMusic-SVC 到显存...", flush=True)
            models = MI.load_models_api(ns, device=device)
            _KERNEL_MODEL_CACHE[cache_key] = models
        else:
            print("[worker][heartbeat] 命中显存常驻模型（0s 冷启）", flush=True)
        produced = MI.run_inference(ns, models, device=device)
    finally:
        os.chdir(prev_cwd)
    if produced and os.path.isfile(produced):
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        if out_path.lower().endswith(".flac"):
            r_enc = subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-i", produced, "-c:a", "flac", out_path],
                check=False,
            )
            if r_enc.returncode != 0 or not os.path.isfile(out_path):
                shutil.copy2(produced, out_path)
        else:
            shutil.copy2(produced, out_path)
    elif not _collect_output_wav(os.path.join(infer_out_dir, "dfy"), out_path):
        raise RuntimeError("YingMusic-SVC 推理未产出 WAV 文件")
    try:
        import torch as _t
        if _t.cuda.is_available():
            _t.cuda.empty_cache()
    except Exception:
        pass


def run_in_kernel(source, ref, output, pitch=0, steps=DEFAULT_STEPS,
                  cfg=DEFAULT_CFG, skip_dereverb=False, repo_dir=DEFAULT_REPO_DIR):
    """供 Colab 常驻 Jupyter kernel 直接调用，复用显存模型（0s 加载）。"""
    argv = [
        "--source", source, "--ref", ref, "--output", output,
        "--pitch", str(int(pitch)), "--steps", str(int(steps)),
        "--cfg", "%.2f" % float(cfg), "--repo-dir", repo_dir,
    ]
    if skip_dereverb:
        argv.append("--skip-dereverb")
    rc = main(argv)
    if rc != 0:
        raise RuntimeError("worker exited rc=%s" % rc)


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Colab T4 YingMusic-SVC Worker")
    p.add_argument("--source", required=True, help="输入干声 WAV 路径")
    p.add_argument("--ref", default="", help="参考歌唱 WAV 路径")
    p.add_argument("--output", required=True, help="输出 WAV 路径")
    p.add_argument("--pitch", type=int, default=0, help="半音移调")
    p.add_argument("--steps", type=int, default=DEFAULT_STEPS, help="扩散步数")
    p.add_argument("--cfg", type=float, default=DEFAULT_CFG, help="CFG 强度")
    p.add_argument("--repo-dir", default=DEFAULT_REPO_DIR, help="YingMusic-SVC 目录")
    p.add_argument("--skip-dereverb", action="store_true", help="跳过去混响步骤")
    p.add_argument("--dereverb-only", action="store_true", help="仅执行去混响（子进程模式）")
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    if not os.path.isfile(args.source):
        print("[worker] 找不到输入干声: %s" % args.source, file=sys.stderr, flush=True)
        return 1
    if args.dereverb_only:
        work_dir = os.path.dirname(os.path.abspath(args.output))
        return _dereverb_in_process(args.source, work_dir, args.output)
    if not args.ref or not os.path.isfile(args.ref):
        print("[worker] 找不到参考音频: %s" % args.ref, file=sys.stderr, flush=True)
        return 1

    _ensure_deps(need_dereverb=not args.skip_dereverb)
    work_dir = os.path.join(os.path.dirname(os.path.abspath(args.output)), "dereverb")
    dry_vocal = args.source if args.skip_dereverb else _dereverb_vocal(args.source, work_dir)
    print("[worker][heartbeat] 检查/热修 YingMusic-SVC 仓库...", flush=True)
    _ensure_yingmusic_repo(args.repo_dir)
    print("[worker][heartbeat] 检查/下载模型权重...", flush=True)
    ckpt_path = _ensure_checkpoint(args.repo_dir)
    _run_inference(
        args.repo_dir, ckpt_path, dry_vocal, args.ref, args.output,
        pitch=args.pitch, steps=args.steps, cfg=args.cfg,
    )
    print("[worker][heartbeat] 完成: %s" % args.output, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
