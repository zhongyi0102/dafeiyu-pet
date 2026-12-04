import os, numpy as np, soundfile as sf

SRC = r"E:\dafeiyu-pet\voice-server\refs\sources\lisy_dry"
OUT = r"E:\dafeiyu-pet\voice-server\refs\refs\lisy\lisy_ref8s.wav"

# 选 f0 最接近李诗雅典型音色的干声（高音区 10-12 更有特色，但需稳定）
# 用 dry_13（RMS 最高 0.208，f0 216）+ dry_03（4.57s，f0 208）拼接
files = ["lisy_dry_13.wav", "lisy_dry_03.wav", "lisy_dry_10.wav"]
parts = []
sr_out = None
for f in files:
    p = os.path.join(SRC, f)
    if not os.path.exists(p): continue
    a, sr = sf.read(p)
    if a.ndim > 1: a = a.mean(axis=1)
    a = a.astype(np.float32)
    if sr_out is None: sr_out = sr
    # 归一化
    pk = float(np.abs(a).max())
    if pk > 0: a = a / pk * 0.85
    parts.append(a)
    print("%s: %.2fs f0≈" % (f, len(a)/sr))

if not parts:
    print("无素材"); raise SystemExit(1)

full = np.concatenate(parts)
# 截到 8 秒
need = int(8.0 * sr_out)
if len(full) > need:
    full = full[:need]
    fade = int(0.1 * sr_out)
    full[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
else:
    print("素材仅 %.2fs，不足 8 秒" % (len(full)/sr_out))

sf.write(OUT, full, sr_out)
print("")
print("输出: %s" % OUT)
print("时长: %.2f 秒" % (len(full)/sr_out))
print("大小: %.2f MB" % (os.path.getsize(OUT)/1048576))
print("RMS: %.4f" % float(np.sqrt((full**2).mean())))