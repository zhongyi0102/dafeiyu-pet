# -*- coding: utf-8 -*-
"""逐句生成 1 分钟音频（单句验证，失败自动重试）"""
import io, wave, os, time
import numpy as np
import requests
import soundfile as sf

URL = "http://127.0.0.1:9999"
OUT_DIR = r"E:\dafeiyu-pet\voice-server\refs\samples\lisy_a_final"
FINAL = r"E:\dafeiyu-pet\voice-server\refs\samples\lisy_a_e150_60s_final.wav"
REF = r"E:\dafeiyu-pet\voice-server\refs\refs\qingqiu\ref9s.wav"
os.makedirs(OUT_DIR, exist_ok=True)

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

def synth_one(text, emo, retries=3):
    for attempt in range(retries):
        try:
            s = requests.Session(); s.trust_env = False
            r = s.post(URL+"/tts", json={"text":text,"emotion":emo,"ref_path":REF}, timeout=300)
            if r.status_code == 200:
                with wave.open(io.BytesIO(r.content)) as w:
                    a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
                    sr = w.getframerate()
                return a, sr
            print("    HTTP %d (第%d次)" % (r.status_code, attempt+1))
        except Exception as ex:
            print("    %s (第%d次)" % (str(ex)[:40], attempt+1))
        time.sleep(3)
    return None, None

print("逐句生成 %d 句" % len(CASES))
print("%-3s %-26s %6s %6s" % ("#","文本","时长","RMS"))
print("-"*50)

parts = []
sr_out = None
ok = 0

for i, (text, emo) in enumerate(CASES, 1):
    a, sr = synth_one(text, emo)
    if a is None:
        print("%-3d %-26s 失败" % (i, text[:24]))
        continue
    if sr_out is None: sr_out = sr
    af = a.astype(np.float32)/32768
    rms = float(np.sqrt((af**2).mean()))
    dur = len(a)/sr
    print("%-3d %-26s %5.2fs %6.3f" % (i, text[:24], dur, rms))
    # 单句归一化
    p = float(np.abs(af).max())
    if p > 0: af = af/p*0.88
    parts.append(af)
    parts.append(np.zeros(int(sr*0.3), dtype=np.float32))
    ok += 1
    time.sleep(0.5)

print("-"*50)
print("成功: %d/%d" % (ok, len(CASES)))

if not parts:
    print("无输出"); raise SystemExit(1)

full = np.concatenate(parts)
p = float(np.abs(full).max())
if p > 0: full = full/p*0.92
fade = int(sr_out*0.05)
if len(full) > fade*2:
    full[:fade] *= np.linspace(0,1,fade,dtype=np.float32)
    full[-fade:] *= np.linspace(1,0,fade,dtype=np.float32)

sf.write(FINAL, full, sr_out)
print("")
print("输出: %s" % FINAL)
print("时长: %.2f 秒" % (len(full)/sr_out))
print("大小: %.1f MB" % (os.path.getsize(FINAL)/1048576))
print("RMS: %.4f  峰值: %.3f" % (float(np.sqrt((full**2).mean())), float(np.abs(full).max())))
