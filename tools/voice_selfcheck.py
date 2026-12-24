# -*- coding: utf-8 -*-
"""voice_selfcheck.py — 声音系统只读体检脚本（不修改任何配置或业务行为）。

逐引擎探测可用性（Fish 云端、本地 GPT-SoVITS、RVC、Seed-VC、VoxCPM），
测试一句话合成耗时与 3D-Speaker 真声相似度，并输出简明 Markdown 报告。
"""
from __future__ import annotations

import argparse
import glob
import io
import json
import os
import re
import sys
import tempfile
import time
import wave
from dataclasses import dataclass, field
from typing import Any

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

DEFAULT_REPORT_PATH = r"E:\Caches\tmp\voice_selfcheck_report.md"
DEFAULT_SAMPLE_TEXT = "你好呀，今天天气真不错，大肥鱼来陪你聊聊天。"
_SENSITIVE_RE = re.compile(r"(api[_-]?key|token|secret|group_id|reference_id|password|cookie)", re.I)


@dataclass
class EngineReport:
    name: str
    kind: str
    status: str
    online: bool | None = None
    startable: bool | None = None
    synth_sec: float | None = None
    audio_sec: float | None = None
    similarity: float | None = None
    sim_note: str = ""
    details: list[str] = field(default_factory=list)


def _redact(text: str, secrets: list[str]) -> str:
    out = str(text or "")
    for sec in secrets:
        s = str(sec or "").strip()
        if len(s) >= 6:
            out = out.replace(s, "***")
    return out


def _collect_secrets(vcfg: dict[str, Any]) -> list[str]:
    vals: list[str] = []
    for k, v in (vcfg or {}).items():
        if _SENSITIVE_RE.search(str(k)) and isinstance(v, str) and v.strip():
            vals.append(v.strip())
    return vals


def _load_voice_cfg(repo_root: str) -> dict[str, Any]:
    cfg_path = os.path.join(repo_root, "config.json")
    if not os.path.isfile(cfg_path):
        return {}
    with open(cfg_path, "r", encoding="utf-8") as fp:
        data = json.load(fp)
    voice = data.get("voice")
    return voice if isinstance(voice, dict) else {}


def _wav_duration_sec(wav_bytes: bytes) -> float | None:
    if not wav_bytes:
        return None
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            rate = wf.getframerate() or 0
            return wf.getnframes() / float(rate) if rate > 0 else None
    except Exception:
        return None


def _find_true_voice_refs(repo_root: str) -> list[str]:
    refs: list[str] = []
    emo_dir = os.path.join(repo_root, "voice-server", "refs", "emotion-refs-lisy")
    if os.path.isdir(emo_dir):
        refs.extend(sorted(glob.glob(os.path.join(emo_dir, "*.wav"))))
    clean_dry = os.path.join(repo_root, "voice-server", "refs", "refs", "lisy", "lisy_clean_dry_all.wav")
    if os.path.isfile(clean_dry):
        refs.append(clean_dry)
    return refs


def _compute_similarity(wav_bytes: bytes, ref_paths: list[str]) -> tuple[float | None, str]:
    if not wav_bytes:
        return None, "无合成音频"
    if not ref_paths:
        return None, "跳过（未找到真声参考音频）"
    try:
        from petcore.voice.quality_metrics import compute_speech_similarity
        from petcore.voice.speaker_verify import SpeakerVoiceprintLock, default_speaker_model_path
    except Exception as exc:
        return None, f"跳过（导入失败: {type(exc).__name__}）"

    model_path = default_speaker_model_path()
    if not os.path.isfile(model_path):
        return None, "跳过（缺少 3dspeaker_zh.onnx）"
    lock = SpeakerVoiceprintLock(model_path=model_path, store_path="")
    if not lock.available():
        return None, "跳过（3D-Speaker / sherpa_onnx 不可用）"

    tmp_path = ""
    try:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            tf.write(wav_bytes)
            tmp_path = tf.name
        sim = compute_speech_similarity(tmp_path, ref_paths, method="speaker", model_path=model_path)
        if sim is None:
            return None, "跳过（未能提取有效声纹）"
        return round(float(sim), 4), f"3D-Speaker vs {len(ref_paths)} 条真声参考"
    except Exception as exc:
        return None, f"跳过（计算异常: {type(exc).__name__}）"
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _resolve_rel(repo_root: str, path_str: str) -> str:
    if not path_str:
        return ""
    if os.path.isabs(path_str):
        return path_str
    return os.path.join(repo_root, path_str)


def probe_fish(vcfg: dict[str, Any], sample_text: str, refs: list[str], secrets: list[str]) -> EngineReport:
    has_key = bool((vcfg.get("fish_api_key") or "").strip())
    has_ref = bool((vcfg.get("fish_reference_id") or "").strip())
    model = str(vcfg.get("fish_model") or "s2-pro")
    url = str(vcfg.get("fish_url") or "https://api.fish.audio/v1/tts")
    rep = EngineReport(
        name="Fish Audio (云端 TTS)",
        kind="TTS-云端主引擎",
        status="未配置",
        online=False,
        details=[
            f"endpoint={url}",
            f"model={model}",
            f"api_key={'已配置(***)' if has_key else '缺失'}",
            f"reference_id={'已配置(***)' if has_ref else '缺失'}",
        ],
    )
    if not has_key:
        rep.status = "未配置 API Key"
        return rep

    from petcore.voice.fish_tts import fish_tts

    t0 = time.perf_counter()
    wav, err = fish_tts(vcfg, sample_text, emotion="neutral", timeout=30)
    elapsed = time.perf_counter() - t0
    if wav and not err:
        rep.online = True
        rep.status = "可用"
        rep.synth_sec = round(elapsed, 2)
        dur = _wav_duration_sec(wav)
        rep.audio_sec = round(dur, 2) if dur is not None else None
        sim, note = _compute_similarity(wav, refs)
        rep.similarity = sim
        rep.sim_note = note
        rep.details.append(f"wav_bytes={len(wav)}")
    else:
        rep.online = False
        rep.status = "失败"
        rep.synth_sec = round(elapsed, 2)
        rep.details.append(f"error={_redact(err or 'empty', secrets)}")
    return rep


def probe_gptsovits(
    repo_root: str,
    vcfg: dict[str, Any],
    sample_text: str,
    refs: list[str],
    *,
    temp_start: bool = False,
    secrets: list[str] | tuple[str, ...] = (),
) -> EngineReport:
    from petcore.voice import tts_engines, tts_proc

    gpt_url = str(vcfg.get("gpt_url") or f"http://127.0.0.1:{tts_proc.GPT_PORT_DEFAULT}")
    script = tts_proc._gpt_script()
    py_ok = os.path.isfile(tts_proc.GPT_PY)
    script_ok = os.path.isfile(script)
    s2_path = _resolve_rel(repo_root, str(vcfg.get("sovits_path") or ""))
    s1_path = _resolve_rel(repo_root, str(vcfg.get("gpt_path") or ""))
    emo_dir = _resolve_rel(repo_root, str(vcfg.get("emotion_dir") or ""))
    assets_ok = os.path.isfile(s2_path) and os.path.isfile(s1_path) and os.path.isdir(emo_dir)

    was_online = tts_proc.is_server_running(gpt_url, timeout=1.5)
    loaded = tts_proc.is_server_running(gpt_url, timeout=1.5, want_loaded=True) if was_online else False
    startable = py_ok and script_ok and assets_ok

    rep = EngineReport(
        name="GPT-SoVITS (本地 TTS)",
        kind="TTS-本地兜底",
        status="在线" if was_online else ("离线(可启动)" if startable else "不可用"),
        online=was_online,
        startable=startable,
        details=[
            f"url={gpt_url}",
            f"python={'OK' if py_ok else '缺失'}",
            f"script={'OK' if script_ok else '缺失'}",
            f"lisy_s2={'OK' if os.path.isfile(s2_path) else '缺失'} ({os.path.basename(s2_path)})",
            f"lisy_s1={'OK' if os.path.isfile(s1_path) else '缺失'} ({os.path.basename(s1_path)})",
            f"emotion_dir={'OK' if os.path.isdir(emo_dir) else '缺失'}",
            f"initial_loaded={loaded}",
        ],
    )

    started_here = False
    try:
        if not was_online and temp_start and startable:
            t_start = time.perf_counter()
            ok, msg = tts_proc.start_gpt_server(gpt_url, wait=60)
            rep.details.append(f"temp_start={ok} ({time.perf_counter() - t_start:.1f}s, {_redact(msg, secrets)})")
            if ok:
                started_here = True
                rep.online = True

        if rep.online:
            t0 = time.perf_counter()
            wav, err = tts_engines.gptsovits_tts(gpt_url, sample_text, timeout=120, emotion="neutral")
            elapsed = time.perf_counter() - t0
            rep.synth_sec = round(elapsed, 2)
            if wav and not err:
                rep.status = "可用" if was_online else "离线(实测可启动且可用)"
                dur = _wav_duration_sec(wav)
                rep.audio_sec = round(dur, 2) if dur is not None else None
                sim, note = _compute_similarity(wav, refs)
                rep.similarity = sim
                rep.sim_note = note
                rep.details.append(f"wav_bytes={len(wav)}")
            else:
                rep.status = "合成失败"
                rep.details.append(f"error={_redact(err or 'empty', secrets)}")
    finally:
        if started_here:
            stop_ok, stop_msg = tts_proc.stop_server(gpt_url)
            rep.details.append(f"temp_stop={stop_ok} ({_redact(stop_msg, secrets)})")
    return rep


def probe_rvc(repo_root: str, vcfg: dict[str, Any]) -> EngineReport:
    from petcore.voice import tts_proc

    url = str(vcfg.get("url") or f"http://127.0.0.1:{tts_proc.SERVER_PORT_DEFAULT}")
    online = tts_proc.is_server_running(url, timeout=1.5)
    py_ok = os.path.isfile(tts_proc.SERVER_PY)
    srv_ok = os.path.isfile(tts_proc._server_script())
    cli_ok = os.path.isfile(os.path.join(repo_root, "tools", "rvc_convert_cli.py"))
    lisy_pth = os.path.join(repo_root, "voice-server", "models", "rvc", "lisy.pth")
    lisy_idx = os.path.join(repo_root, "voice-server", "models", "rvc", "indices", "lisy_true_applio.index")
    model_ok = os.path.isfile(lisy_pth)
    startable = py_ok and (srv_ok or cli_ok) and model_ok

    return EngineReport(
        name="RVC (本地翻唱 / 语音转换)",
        kind="翻唱-本地主引擎",
        status="在线" if online else ("离线(CLI/服务可启动)" if startable else "不可用"),
        online=online,
        startable=startable,
        details=[
            f"server_url={url}",
            f"rvc311_python={'OK' if py_ok else '缺失'}",
            f"rvc_convert_cli={'OK' if cli_ok else '缺失'}",
            f"rvc_server={'OK' if srv_ok else '缺失'}",
            f"lisy.pth={'OK' if model_ok else '缺失'}",
            f"lisy_true_applio.index={'OK' if os.path.isfile(lisy_idx) else '缺失'}",
        ],
    )


def probe_seedvc(repo_root: str) -> EngineReport:
    from petcore.voice import cover, tts_proc

    py_ok = os.path.isfile(tts_proc.SERVER_PY)
    cli_ok = os.path.isfile(os.path.join(repo_root, "tools", "seedvc_convert_cli.py"))
    ready = bool(cover._seedvc_ready())
    true_refs = sorted(glob.glob(os.path.join(repo_root, "voice-server", "models", "seedvc", "lisy_ref_true_*.wav")))
    return EngineReport(
        name="Seed-VC (本地翻唱 CLI)",
        kind="翻唱-本地兜底",
        status="就绪(CLI可调用)" if (py_ok and cli_ok and ready) else "不可用",
        online=None,
        startable=bool(py_ok and cli_ok and ready),
        details=[
            f"rvc311_python={'OK' if py_ok else '缺失'}",
            f"seedvc_convert_cli={'OK' if cli_ok else '缺失'}",
            f"seedvc_ready={ready}",
            f"true_refs={len(true_refs)}",
        ],
    )


def probe_voxcpm(vcfg: dict[str, Any]) -> EngineReport:
    from petcore.voice import tts_proc

    url = str(vcfg.get("vox_url") or f"http://127.0.0.1:{tts_proc.VOX_PORT_DEFAULT}")
    online = tts_proc.is_server_running(url, timeout=1.5)
    py_ok = os.path.isfile(tts_proc.VOX_PY)
    script_ok = os.path.isfile(tts_proc._vox_script())
    startable = py_ok and script_ok
    return EngineReport(
        name="VoxCPM (本地 TTS 备用)",
        kind="TTS-已废弃/未安装",
        status="在线" if online else ("离线(可启动)" if startable else "不可用(缺少独立环境)"),
        online=online,
        startable=startable,
        details=[
            f"url={url}",
            f"voxcpm_python={'OK' if py_ok else '缺失'}",
            f"voxcpm_script={'OK' if script_ok else '缺失'}",
        ],
    )


def render_markdown(reports: list[EngineReport], vcfg: dict[str, Any], sample_text: str) -> str:
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    lines = [
        "# 大肥鱼声音系统体检报告",
        "",
        f"- 生成时间：{now}",
        f"- 当前配置主引擎：`{vcfg.get('engine', '')}`",
        f"- 测试样句：`{sample_text}`",
        "",
        "## 引擎探测总览",
        "",
        "| 引擎 | 角色 | 状态 | 在线 | 可启动 | 合成耗时(s) | 音频时长(s) | 真声相似度 | 备注 |",
        "|---|---|---|---|---|---:|---:|---:|---|",
    ]
    for r in reports:
        online_s = "-" if r.online is None else ("是" if r.online else "否")
        start_s = "-" if r.startable is None else ("是" if r.startable else "否")
        synth_s = "-" if r.synth_sec is None else f"{r.synth_sec:.2f}"
        dur_s = "-" if r.audio_sec is None else f"{r.audio_sec:.2f}"
        sim_s = "-" if r.similarity is None else f"{r.similarity:.4f}"
        note = r.sim_note or ("; ".join(r.details[:2]) if r.details else "")
        lines.append(
            f"| {r.name} | {r.kind} | {r.status} | {online_s} | {start_s} | {synth_s} | {dur_s} | {sim_s} | {note} |"
        )

    lines.extend(["", "## 详细诊断", ""])
    for r in reports:
        lines.append(f"### {r.name}")
        for d in r.details:
            lines.append(f"- {d}")
        if r.sim_note:
            lines.append(f"- 相似度说明：{r.sim_note}")
        lines.append("")

    # 只读风险提示（不含敏感字段）
    indextts_url = str(vcfg.get("indextts_url") or "")
    lines.extend(["## 配置风险提示（只读）", ""])
    if "trycloudflare.com" in indextts_url:
        lines.append("- `indextts_url` 指向临时 `trycloudflare.com` 隧道，基本不可用，建议清理。")
    lines.append(f"- `DFY_COVER_COLAB_URL` 当前环境变量：{'已设置' if os.environ.get('DFY_COVER_COLAB_URL') else '未设置'}")
    lines.append("")
    return "\n".join(lines)


def run_selfcheck(
    *,
    repo_root: str = REPO_ROOT,
    output_path: str = DEFAULT_REPORT_PATH,
    sample_text: str = DEFAULT_SAMPLE_TEXT,
    temp_start_gpt: bool = False,
) -> tuple[list[EngineReport], str]:
    vcfg = _load_voice_cfg(repo_root)
    secrets = _collect_secrets(vcfg)
    refs = _find_true_voice_refs(repo_root)
    reports = [
        probe_fish(vcfg, sample_text, refs, secrets),
        probe_gptsovits(repo_root, vcfg, sample_text, refs, temp_start=temp_start_gpt, secrets=secrets),
        probe_rvc(repo_root, vcfg),
        probe_seedvc(repo_root),
        probe_voxcpm(vcfg),
    ]
    md = render_markdown(reports, vcfg, sample_text)
    if output_path:
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as fp:
            fp.write(md)
    return reports, md


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="大肥鱼声音系统只读体检")
    parser.add_argument("--output", default=DEFAULT_REPORT_PATH, help="输出 Markdown 报告路径")
    parser.add_argument("--text", default=DEFAULT_SAMPLE_TEXT, help="一句话合成测试文本")
    parser.add_argument(
        "--temp-start-gpt",
        action="store_true",
        help="若本地 GPT-SoVITS 未启动，则临时拉起测试一句话后立即停止",
    )
    args = parser.parse_args(argv)
    _, md = run_selfcheck(
        output_path=args.output,
        sample_text=args.text,
        temp_start_gpt=args.temp_start_gpt,
    )
    print(md)
    print(f"\n报告已写入：{args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
