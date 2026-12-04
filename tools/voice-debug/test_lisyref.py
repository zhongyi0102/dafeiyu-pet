import io, wave, numpy as np, requests, librosa

URL = "http://127.0.0.1:9999"
s = requests.Session(); s.trust_env = False
REF = r"E:\dafeiyu-pet\voice-server\refs\refs\lisy\lisy_ref8s.wav"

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

r = s.post(URL+"/tts", json={"text":"今天天气真好啊，你回来啦呀。","emotion":"happy","ref_path":REF}, timeout=600)
print("HTTP:", r.status_code)
if r.status_code == 200:
    with wave.open(io.BytesIO(r.content)) as w:
        a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32)/32768
        sr = w.getframerate()
    hr, cent, f0 = stats(a, sr)
    print("时长 %.2fs  RMS %.3f  质心 %.0f Hz  f0 %.0f Hz  → %s" % (
        len(a)/sr, float(np.sqrt((a**2).mean())), cent, f0, "人声" if hr>0.10 else "噪声"))
    open(r"E:\dafeiyu-pet\voice-server\refs\samples\lisy_ref_test.wav","wb").write(r.content)
else:
    print(r.text[:200])