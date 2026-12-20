# -*- coding: utf-8 -*-
"""tools/indextts2_server.py — IndexTTS 2.5 / 2 轻量 FastAPI 服务端封装。

在带 NVIDIA 显卡（≥ 6–8 GB）的本机或云端 GPU（Google Colab Pro / AutoDL）安装官方 index-tts 后，
运行本脚本即可被大肥鱼桌宠「设置 → 语音 → IndexTTS 2/2.5」直连调用：

    uv run python tools/indextts2_server.py --host 0.0.0.0 --port 9883 \\
        --model-dir ./checkpoints --ref-audio ./ref_neutral.wav

接口：
  - GET  /health : 存活探测
  - POST /tts    : 接收 text / spk_audio_path / emo_text / use_emo_text / emo_alpha / duration_factor，返回 audio/wav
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
    lang: str = "ZH"


def create_app(model_dir: str, default_ref: str, api_key: str = "", use_bf16: bool = True) -> FastAPI:
    app = FastAPI(title="DaFeiYu IndexTTS 2.5 Server")
    state = {"tts": None, "ver": "2.5"}

    def _get_tts():
        if state["tts"] is None:
            cfg_path = os.path.join(model_dir, "config.yaml")
            try:
                from indextts.infer_v2_5 import IndexTTS2
                import torch as _t
                bf16_ok = bool(use_bf16 and _t.cuda.is_available() and _t.cuda.is_bf16_supported())
                state["tts"] = IndexTTS2(
                    cfg_path=cfg_path, model_dir=model_dir,
                    use_bf16=bf16_ok, use_qwen_emo=True,
                )
                state["ver"] = "2.5"
            except ImportError:
                from indextts.infer_v2 import IndexTTS2
                state["tts"] = IndexTTS2(cfg_path=cfg_path, model_dir=model_dir, use_fp16=use_bf16)
                state["ver"] = "2.0"
        return state["tts"]

    @app.get("/health")
    def health():
        return {
            "ok": True,
            "engine": f"indextts-{state['ver']}",
            "default_ref": os.path.basename(default_ref or ""),
        }

    @app.post("/tts")
    def synthesize(req: TTSRequest, authorization: str = Header(default="")):
        if api_key and authorization.strip() != f"Bearer {api_key}":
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
            dur = round(max(0.5, min(2.0, float(req.duration_factor or 1.0))), 2)
            emo_text = (req.emo_text or "").strip()
            kwargs = {
                "spk_audio_prompt": spk,
                "text": text,
                "output_path": out_path,
                "emo_alpha": round(max(0.0, min(1.0, float(req.emo_alpha))), 2),
                "use_emo_text": bool(req.use_emo_text and emo_text),
                "emo_text": emo_text or None,
                "use_random": False,
            }
            if state["ver"] == "2.5":
                kwargs["lang"] = (req.lang or "ZH").upper()
                if abs(dur - 1.0) >= 0.02:
                    kwargs["duration_factor"] = dur
            try:
                tts.infer(**kwargs)
            except TypeError:
                kwargs.pop("lang", None)
                kwargs.pop("duration_factor", None)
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
    p = argparse.ArgumentParser(description="DaFeiYu IndexTTS 2.5 HTTP Server")
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=9883)
    p.add_argument("--model-dir", default=os.environ.get("INDEXTTS_MODEL_DIR", "./checkpoints"))
    p.add_argument("--ref-audio", default=os.environ.get("INDEXTTS_REF_AUDIO", ""))
    p.add_argument("--api-key", default=os.environ.get("INDEXTTS_API_KEY", ""))
    p.add_argument("--no-bf16", action="store_true")
    args = p.parse_args()
    app = create_app(args.model_dir, args.ref_audio, api_key=args.api_key, use_bf16=not args.no_bf16)
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
