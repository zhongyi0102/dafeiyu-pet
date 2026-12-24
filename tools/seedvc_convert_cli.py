# -*- coding: utf-8 -*-
r"""seedvc_convert_cli.py — 用本地微调好的 Seed-VC 44.1kHz F0 歌声模型做翻唱换音色。

用法:
    python seedvc_convert_cli.py <输入干声wav> <输出wav> [--pitch N] [--steps N] [--cfg F]
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile


_HERE = os.path.dirname(os.path.abspath(__file__))
_BASE = os.path.dirname(_HERE)
SEEDVC_SRC = os.path.join(_BASE, "voice-server", "src", "seed-vc")
SEEDVC_MODELS = os.path.join(_BASE, "voice-server", "models", "seedvc")
DEFAULT_CKPT = os.environ.get(
    "SEEDVC_MODEL",
    os.path.join(SEEDVC_MODELS, "lisy_seedvc_ft_1500.pth"),
)
DEFAULT_CFG = os.environ.get(
    "SEEDVC_CONFIG",
    os.path.join(SEEDVC_MODELS, "config_dit_mel_seed_uvit_whisper_base_f0_44k.yml"),
)
DEFAULT_REF = os.environ.get(
    "SEEDVC_REF",
    os.path.join(SEEDVC_MODELS, "lisy_ref_true_calm_8s.wav"),
)
DEFAULT_CFG_RATE = 0.68


def log(msg):
    try:
        print("[seedvc-cli] %s" % msg, flush=True)
    except UnicodeEncodeError:
        # GBK 控制台/管道遇到无法编码的字符时不能让整个转换失败
        print(("[seedvc-cli] %s" % msg).encode("ascii", "replace").decode("ascii"),
              flush=True)


def _has_cuda():
    try:
        import torch
        return bool(torch.cuda.is_available())
    except Exception:
        return False


def _wav_duration_sec(path):
    """读取 WAV 时长（秒），失败返回 0.0。"""
    import wave
    try:
        with wave.open(path, "rb") as w:
            sr = w.getframerate()
            return float(w.getnframes()) / float(sr) if sr > 0 else 0.0
    except Exception:
        return 0.0


def _select_diffusion_steps(dur_sec, use_cuda=False, cli_steps=0, env_steps=None):
    """按歌长与硬件动态选扩散步数（支持 CLI --steps 与 SEEDVC_STEPS 覆盖）。

    CPU 动态策略：<=240s: 20步 / 240-330s: 17步 / >330s: 15步。
    """
    if cli_steps and int(cli_steps) > 0:
        return int(cli_steps)
    raw_env = env_steps if env_steps is not None else os.environ.get("SEEDVC_STEPS", "")
    if str(raw_env).strip():
        try:
            v = int(str(raw_env).strip())
            if v > 0:
                return v
        except ValueError:
            pass
    if use_cuda:
        return 40
    if dur_sec > 330.0:
        return 15
    if dur_sec > 240.0:
        return 17
    return 20


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input", help="输入干声 wav 路径")
    ap.add_argument("output", help="输出转换后 wav 路径")
    ap.add_argument("--pitch", type=int, default=0, help="半音移调（与伴奏同步移调保持合调）")
    ap.add_argument("--steps", type=int, default=0, help="扩散步数（0=按歌长自动选步数）")
    ap.add_argument("--cfg", type=float, default=DEFAULT_CFG_RATE, help="音色锁定强度 cfg-rate")
    ap.add_argument("--ref", default=DEFAULT_REF, help="参考音频路径")
    ap.add_argument("--ckpt", default=DEFAULT_CKPT, help="微调模型权重路径")
    ap.add_argument("--config", default=DEFAULT_CFG, help="模型配置 yml 路径")
    args = ap.parse_args()

    for label, p in (
        ("Seed-VC 源码目录", SEEDVC_SRC),
        ("输入干声", args.input),
        ("微调权重", args.ckpt),
        ("配置文件", args.config),
        ("参考音频", args.ref),
    ):
        if not os.path.exists(p):
            log("找不到 %s: %s" % (label, p))
            return 2

    use_cuda = _has_cuda()
    dur_sec = _wav_duration_sec(args.input)
    steps = _select_diffusion_steps(dur_sec, use_cuda=use_cuda, cli_steps=args.steps)
    fp16 = "True" if use_cuda else "False"

    log("模型: %s | 参考: %s | dur=%.1fs | pitch=%+d | steps=%d | cfg=%.2f | device=%s" % (
        os.path.basename(args.ckpt), os.path.basename(args.ref), dur_sec,
        args.pitch, steps, args.cfg, "cuda" if use_cuda else "cpu",
    ))

    tmp_out = tempfile.mkdtemp(prefix="seedvc_out_")
    try:
        env = os.environ.copy()
        env["USE_TF"] = "0"
        env["TRANSFORMERS_NO_TF"] = "1"
        env.setdefault("OMP_NUM_THREADS", "4")
        env.setdefault("MKL_NUM_THREADS", "4")
        env.setdefault("TOKENIZERS_PARALLELISM", "false")

        cmd = [
            sys.executable, "-u", os.path.join(SEEDVC_SRC, "inference.py"),
            "--source", os.path.abspath(args.input),
            "--target", os.path.abspath(args.ref),
            "--output", tmp_out,
            "--checkpoint", os.path.abspath(args.ckpt),
            "--config", os.path.abspath(args.config),
            "--f0-condition", "True",
            "--auto-f0-adjust", "False",
            "--semi-tone-shift", str(args.pitch),
            "--diffusion-steps", str(steps),
            "--inference-cfg-rate", str(args.cfg),
            "--fp16", fp16,
        ]
        p = subprocess.run(cmd, cwd=SEEDVC_SRC, env=env)
        if p.returncode != 0:
            log("Seed-VC 推理退出码=%d" % p.returncode)
            return p.returncode

        wavs = [
            os.path.join(tmp_out, f)
            for f in sorted(os.listdir(tmp_out))
            if f.lower().endswith(".wav")
        ]
        if not wavs:
            log("Seed-VC 未产出 wav 文件")
            return 3

        os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
        shutil.move(wavs[0], args.output)
        log("完成: %s" % args.output)
        return 0
    finally:
        shutil.rmtree(tmp_out, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
