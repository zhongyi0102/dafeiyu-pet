# -*- coding: utf-8 -*-
"""快速验证 lisy_a_e150 模型"""
import io, wave, os, numpy as np, requests, librosa

URL = "http://127.0.0.1:9999"
s = requests.Session(); s.trust_env = False
OUT = r"E:\dafeiyu-pet\voice-server\refs\samples\lisy_a_test"
os.makedirs(OUT, exist_ok=True)

REFS = [
    ("清秋ref9s", r"E:\dafeiyu-pet\voice-server\refs\refs\qingqiu\ref9s.wav"),
    ("李诗雅干声", r"E:\dafeiyu-pet\voice-server\refs\refs\lisy\lisy_clean_dry_all.wav"),
]

def stats(a, sr):
    f0, _, _ = librosa.pyin(a, fmin=70, fmax=500, sr=sr, frame_length=2048)
    fv = f0[~np.isnan(f0)]
    S = np.abs(librosa.stft(a, n_fft=2048))
    harm = tot = 0.0
    for i in range(S.shape[1]):
        if len(fv) == 0: break
        f = fv[min(i, len(fv)-1)]
        for h in (1,2,3):
            b = int(h*f*2048/sr)
            if b < S.shape[0]: harm += float(S[b,i]**2)
        tot += float((S[:,i]**2).sum())
    hr = harm/tot if tot>0 else 0
    n = min(len(a), 65536)
    Sp = np.abs(np.fft.rfft(a[:n]))**2
    fr = np.fft.rfftfreq(n, 1/sr)
    cent = float((fr*Sp).sum()/Sp.sum())
    return hr, cent, (float(np.mean(fv)) if len(fv) else 0)

TEXT = "今天天气真好啊，你回来啦呀。"

print("%-14s %7s %7s %8s %8s %s" % ("参考","时长","RMS","质心Hz","f0Hz","判定"))
print("-"*62)
for label, ref in REFS:
    if not os.path.exists(ref):
        print("%-14s 参考缺失" % label); continue
    r = s.post(URL+"/tts", json={"text":TEXT,"emotion":"happy","ref_path":ref}, timeout=600)
    if r.status_code != 200:
        print("%-14s HTTP %d: %s" % (label, r.status_code, r.text[:100])); continue
    fn = os.path.join(OUT, "%s.wav" % label)
    open(fn,"wb").write(r.content)
    with wave.open(io.BytesIO(r.content)) as w:
        a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32)/32768
        sr = w.getframerate()
    hr, cent, f0 = stats(a, sr)
    print("%-14s %6.2fs %7.3f %8.0f %8.0f %s" % (label, len(a)/sr,
          float(np.sqrt((a**2).mean())), cent, f0, "人声" if hr>0.10 else "噪声"))
print("DONE")
