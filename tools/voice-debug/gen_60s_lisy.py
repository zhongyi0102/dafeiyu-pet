# -*- coding: utf-8 -*-
"""生成 1 分钟音频（lisy_a_e150 模型）

- 18 句覆盖多种情绪
- 清秋 ref9s 作为参考（已验证可用）
- 句间 0.25s 停顿，总长约 60 秒
"""
import io, wave, os, time
import numpy as np
import requests

URL = "http://127.0.0.1:9999"
s = requests.Session(); s.trust_env = False
OUT = r"E:\dafeiyu-pet\voice-server\refs\samples\lisy_a_60s"
os.makedirs(OUT, exist_ok=True)
REF = r"E:\dafeiyu-pet\voice-server\refs\refs\lisy\lisy_ref8s.wav"
FINAL = r"E:\dafeiyu-pet\voice-server\refs\samples\lisy_a_e150_60s_lisyref.wav"

CASES = [
    ("今天天气真好啊，你回来啦呀。", "happy"),
    ("别急，慢慢来，我陪着你呢。", "gentle"),
    ("诶？你怎么在这儿呀！", "surprised"),
    ("嗯……让我想想哦。", "gentle"),
    ("哼，才不要理你呢！", "angry"),
    ("哇——好漂亮啊，真的耶！", "happy"),
    ("我有点难过……不过没事的。", "sad"),
    ("好困啊……再睡一会儿嘛……", "sad"),
    ("你今天有没有好好吃饭呀？", "gentle"),
    ("我跟你讲哦，今天遇到一件特别有趣的事。", "happy"),
    ("不要熬夜啦，早点休息好不好？", "gentle"),
    ("真的吗？那也太厉害了吧！", "surprised"),
    ("算了算了，不跟你计较。", "angry"),
    ("嗯嗯，我知道啦，谢谢你。", "gentle"),
    ("外面下雨了呢，记得带伞哦。", "gentle"),
    ("嘿嘿，被我猜到了吧？", "happy"),
    ("我一直都在这里的，别担心。", "gentle"),
    ("好啦，今天就聊到这里吧，晚安。", "gentle"),
]

def pcm_from_wav(data):
    with wave.open(io.BytesIO(data)) as w:
        a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        return a, w.getframerate()

print("生成 %d 句..." % len(CASES))
print("%-3s %-28s %6s %6s" % ("#","文本","时长","RMS"))
print("-"*52)

parts = []
sr_out = None
ok = 0
t0 = time.time()

for i, (text, emo) in enumerate(CASES, 1):
    try:
        r = s.post(URL+"/tts", json={"text":text,"emotion":emo,"ref_path":REF}, timeout=600)
        if r.status_code != 200:
            print("%-3d %-28s HTTP %d" % (i, text[:26], r.status_code))
            continue
        a, sr = pcm_from_wav(r.content)
        if sr_out is None: sr_out = sr
        af = a.astype(np.float32)/32768
        rms = float(np.sqrt((af**2).mean()))
        print("%-3d %-28s %5.2fs %6.3f" % (i, text[:26], len(a)/sr, rms))
        # 单句归一化
        p = float(np.abs(af).max())
        if p > 0: af = af/p*0.88
        parts.append(af)
        parts.append(np.zeros(int(sr*0.25), dtype=np.float32))
        ok += 1
    except Exception as ex:
        print("%-3d %-28s 失败: %s" % (i, text[:26], str(ex)[:40]))

print("-"*52)
print("成功: %d/%d  耗时 %.1fs" % (ok, len(CASES), time.time()-t0))

if not parts:
    print("无输出"); raise SystemExit(1)

full = np.concatenate(parts)
# 整体归一化 + 首尾淡入淡出
p = float(np.abs(full).max())
if p > 0: full = full/p*0.92
fade = int(sr_out*0.05)
if len(full) > fade*2:
    full[:fade] *= np.linspace(0,1,fade,dtype=np.float32)
    full[-fade:] *= np.linspace(1,0,fade,dtype=np.float32)

import soundfile as sf
sf.write(FINAL, full, sr_out)
print("")
print("输出: %s" % FINAL)
print("时长: %.2f 秒" % (len(full)/sr_out))
print("大小: %.1f MB" % (os.path.getsize(FINAL)/1048576))
print("RMS: %.4f  峰值: %.3f" % (float(np.sqrt((full**2).mean())), float(np.abs(full).max())))
