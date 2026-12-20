# -*- coding: utf-8 -*-
"""tools/indextts2_server.py — IndexTTS 2 / 2.5 轻量 FastAPI 服务端封装。

在带 NVIDIA 显卡（≥ 6–8 GB）的本机或云端 GPU 机器（如 AutoDL）安装官方 index-tts 后，
直接运行本脚本即可被大肥鱼桌宠「设置 → 语音 → IndexTTS 2/2.5」直连调用：

    python tools/indextts2_server.py --host 0.0.0.0 --port 9883 \\
        --model-dir ./checkpoints --ref-audio ./refs/my_voice.wav

支持：
  - GET  /health : 存活探测
  - POST /tts    : 接收 text / spk_audio_path / emo_text / use_emo_text / emo_alpha / speed / duration_factor，返回 audio/wav
"""
import argparse
import os
import tempfile

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel
import uvicorn


class TTSRequest(BaseModel):
    text: str
    spk_audio_path: str = ""
    emotion: str = ""
    emo_text: str = ""
    use_emo_text: bool = True
    emo_alpha: float = 0.85
    speed: float = 1.0
    duration_factor: float = 1.0


def create_app(model_dir: str, default_ref: str, api_key: str = "", fp16: bool = True) -> FastAPI:
    app = FastAPI(title="DaFeiYu IndexTTS2 Server")
    state = {"tts": None}

    def _get_tts():
        if state["tts"] is None:
            from indextts.infer_v2 import IndexTTS2
            cfg_path = os.path.join(model_dir, "config.yaml")
            state["tts"] = IndexTTS2(
                cfg_path=cfg_path,
                model_dir=model_dir,
                use_fp16=fp16,
            )
        return state["tts"]

    @app.get("/health")
    def health():
        return {"ok": True, "engine": "indextts2", "default_ref": os.path.basename(default_ref or "")}

    @app.post("/tts")
    def synthesize(req: TTSRequest, authorization: str = Header(default="")):
        if api_key:
            expected = f"Bearer {api_key}"
            if authorization.strip() != expected:
                raise HTTPException(status_code=401, detail="Invalid API Key")
        text = (req.text or "").strip()
        if not text:
            raise HTTPException(status_code=400, detail="Empty text")
        spk = (req.spk_audio_path or "").strip() or default_ref
        if not spk or not os.path.isfile(spk):
            raise HTTPException(status_code=400, detail=f"Reference audio not found: {spk}")

        tts = _get_tts()
        fd, out_path = tempfile.mkstemp(suffix=".wav", prefix="dfy_idx_")
        os.close(fd)
        try:
            kwargs = {
                "spk_audio_prompt": spk,
                "text": text,
                "output_path": out_path,
                "emo_alpha": max(0.0, min(1.2, float(req.emo_alpha))),
                "use_emo_text": bool(req.use_emo_text and (req.emo_text or "").strip()),
                "emo_text": (req.emo_text or "").strip() or None,
            }
            try:
                tts.infer(**kwargs)
            except TypeError:
                # 兼容旧版 IndexTTS2 签名
                kwargs.pop("use_emo_text", None)
                kwargs.pop("emo_text", None)
                tts.infer(**kwargs)
            with open(out_path, "rb") as f:
                wav_bytes = f.read()
        finally:
            try:
                os.remove(out_path)
            except OSError:
                pass
        return Response(content=wav_bytes, media_type="audio/wav")

    return app


def main():
    p = argparse.ArgumentParser(description="DaFeiYu IndexTTS2 HTTP Server")
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=9883)
    p.add_argument("--model-dir", default=os.environ.get("INDEXTTS_MODEL_DIR", "./checkpoints"))
    p.add_argument("--ref-audio", default=os.environ.get("INDEXTTS_REF_AUDIO", ""))
    p.add_argument("--api-key", default=os.environ.get("INDEXTTS_API_KEY", ""))
    p.add_argument("--no-fp16", action="store_true")
    args = p.parse_args()
    app = create_app(args.model_dir, args.ref_audio, api_key=args.api_key, fp16=not args.no_fp16)
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
