# -*- coding: utf-8 -*-
"""test_voice_tts_split.py — Phase 4 单测：tts.py 拆分为 tts_proc / tts_engines / tts_player 后的零破坏兼容与体积守卫。"""
from __future__ import annotations

import ast
import os

from petcore.voice import tts, tts_engines, tts_player, tts_proc

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_tts_facade_reexports_all_historical_symbols():
    required = (
        "DEFAULT_VOICE_CFG", "GPT_PORT_DEFAULT", "GPT_PY", "SERVER_PORT_DEFAULT",
        "SERVER_PY", "VOX_PORT_DEFAULT", "VOX_PY", "VoicePlayer", "_PcmStreamFeeder",
        "_detect_proxy", "_gpt_script", "_pass_question_filter", "_pid_is_voice_server",
        "_port_busy", "_server_script", "_start_feeder_on_gui", "_stream_and_play",
        "_voice_env_python", "_vox_script", "edge_tts_wav", "gptsovits_tts",
        "gptsovits_tts_stream", "is_cover_request", "is_remote", "is_server_running",
        "is_sing_request", "last_fallback_engine", "last_fallback_ts", "log",
        "normalize_voice_cfg", "pcm_to_wav", "rvc_convert", "start_gpt_server",
        "start_server", "start_vox_server", "stop_server", "strip_actions",
        "synthesize", "tts_rvc", "voxcpm_tts",
    )
    for name in required:
        assert hasattr(tts, name), f"petcore.voice.tts missing re-exported symbol: {name}"
    assert tts.VoicePlayer is tts_player.VoicePlayer
    assert tts.synthesize is tts_engines.synthesize
    assert tts.start_gpt_server is tts_proc.start_gpt_server


def test_split_modules_size_and_zero_qt():
    voice_dir = os.path.join(BASE, "petcore", "voice")
    # tts.py 门面 <= 15KB
    tts_sz = os.path.getsize(os.path.join(voice_dir, "tts.py"))
    assert tts_sz <= 15 * 1024, f"tts.py too large: {tts_sz} bytes"

    # 三个纯逻辑子模块 <= 25KB 且零 Qt 导入
    for fname in ("tts_proc.py", "tts_engines.py", "tts_player.py"):
        fpath = os.path.join(voice_dir, fname)
        assert os.path.getsize(fpath) <= 25 * 1024
        with open(fpath, "r", encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    assert not a.name.startswith(("PySide6", "PyQt")), f"{fname} imports {a.name}"
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                assert not mod.startswith(("PySide6", "PyQt")), f"{fname} imports {mod}"


def test_synthesize_fallback_syncs_facade_state(monkeypatch):
    monkeypatch.setattr("petcore.voice.fish_tts.fish_tts", lambda *a, **k: (None, "timeout"))
    monkeypatch.setattr(tts_engines, "gptsovits_tts", lambda *a, **k: (b"RIFF" + b"\x00" * 200, ""))

    wav, err = tts.synthesize(
        {"engine": "fish", "gpt_url": "http://127.0.0.1:9882", "timeout": 10},
        "[soft tone] 你好呀",
    )
    assert err == "" and wav is not None
    assert tts.last_fallback_engine == "yin1"
    assert tts_engines.last_fallback_engine == "yin1"
    assert tts.last_fallback_ts > 0.0
