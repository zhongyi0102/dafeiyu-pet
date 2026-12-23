# -*- coding: utf-8 -*-
"""test_cover_plan_b.py — 翻唱链路方案 B 回归（去混响默认开启/定调收紧/pYIN/轻混音/歌词清洗/类型标记）。"""
from __future__ import annotations

import importlib.util
import io
import math
import os
import struct
import subprocess
import sys
import wave

import pytest


BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)


def _src(rel: str) -> str:
    return io.open(os.path.join(BASE, rel), encoding="utf-8").read()


def _make_sine_wav(path, freq: float, sr: int = 16000, sec: float = 2.0) -> None:
    n = int(sr * sec)
    data = b"".join(
        struct.pack("<h", int(14000 * math.sin(2.0 * math.pi * freq * i / sr)))
        for i in range(n)
    )
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(data)


class TestPitchPlanTighten:
    def test_同花顺偏高副歌向李诗雅声线锚点小幅回落(self):
        from petcore.voice.cover_f0 import choose_midi_pitch_plan

        # 同花顺实测 P10=54.0 P50=61.1 P92=67.9，高于李诗雅唱歌锚点 58 MIDI（~222-233Hz）→ 降 -3 半音更贴近本音
        assert choose_midi_pitch_plan(54.0, 61.1, 67.9) == (-3, -3)
        assert choose_midi_pitch_plan(55.0, 57.4, 65.0) == (0, 0)

    def test_极端高音伴奏移调上限锁死3半音(self):
        from petcore.voice.cover_f0 import AUTO_PITCH_MAX_BACKING_SHIFT, choose_midi_pitch_plan

        assert AUTO_PITCH_MAX_BACKING_SHIFT == 3
        vp, ish = choose_midi_pitch_plan(46.0, 53.0, 64.5, max_backing_shift=5)
        assert vp - ish == 12
        assert -3 <= ish <= -1
        assert 64.5 + vp <= 74.0


class TestF0Detection:
    def test_优先RMVPE并保留pyin_yin兜底(self):
        src = _src("petcore/voice/cover_f0.py")
        assert "RMVPE" in src
        assert "rmvpe.pt" in src
        assert "librosa.pyin" in src
        assert "voiced_flag" in src
        assert "librosa.yin" in src

    def test_合成纯音能准确估出中位基频(self, tmp_path):
        pytest.importorskip("librosa")
        from petcore.voice.cover_f0 import detect_f0_stats

        p = tmp_path / "a4.wav"
        _make_sine_wav(p, 220.0)
        p10, p50, p92, med = detect_f0_stats(str(p))
        assert 212.0 <= med <= 228.0, f"220Hz 估测异常: {med}"
        assert 56.0 <= p50 <= 59.0, f"MIDI 中位异常: {p50}"
        assert p10 <= p50 <= p92

    def test_真实歌唱参考RMVPE检频落在李诗雅音域(self):
        pytest.importorskip("torch")
        from petcore.voice.cover_f0 import detect_f0_stats

        ref = os.path.join(BASE, "voice-server", "models", "seedvc", "lisy_sing_bright_8s.wav")
        if not os.path.isfile(ref):
            pytest.skip("缺少歌唱参考样本")
        p10, p50, p92, med = detect_f0_stats(ref)
        assert 205.0 <= med <= 235.0, f"真实歌声 F0 异常: {med}"
        assert 55.5 <= p50 <= 59.0, f"李诗雅歌唱 MIDI 中位异常: {p50}"
        assert p10 <= p50 <= p92


class TestDereverbDefault:
    def test_Colab默认开启去混响(self, monkeypatch, tmp_path):
        from petcore.voice import cover_colab as cc

        voc = tmp_path / "voc.wav"
        ref = tmp_path / "ref.wav"
        out = tmp_path / "out.wav"
        voc.write_bytes(b"v" * 2048)
        ref.write_bytes(b"r" * 2048)
        seen = []

        def fake_run_wsl(bash_cmd, timeout=120, cancel_event=None):
            seen.append(bash_cmd)
            if " sessions" in bash_cmd:
                return subprocess.CompletedProcess(bash_cmd, 0, "sing_ab\n", "")
            if " download " in bash_cmd:
                out.write_bytes(b"R" * 4096)
            return subprocess.CompletedProcess(bash_cmd, 0, "ok", "")

        monkeypatch.setenv("DFY_COLAB_IDLE_STOP_SEC", "0")
        monkeypatch.setenv("DFY_COLAB_SESSION", "sing_ab")
        monkeypatch.delenv("DFY_COLAB_DEREVERB", raising=False)
        monkeypatch.delenv("DFY_COLAB_SKIP_DEREVERB", raising=False)
        monkeypatch.setattr(cc, "_run_wsl", fake_run_wsl)

        err = cc.convert_via_colab(str(voc), str(ref), str(out), pitch=0)
        assert err == ""
        assert any("skip_dereverb=False" in c for c in seen)

        # 显式关闭才跳过
        monkeypatch.setenv("DFY_COLAB_DEREVERB", "0")
        seen.clear()
        err2 = cc.convert_via_colab(str(voc), str(ref), str(out), pitch=0)
        assert err2 == ""
        assert any("skip_dereverb=True" in c for c in seen)

        monkeypatch.delenv("DFY_COLAB_DEREVERB", raising=False)
        monkeypatch.setenv("DFY_COLAB_SKIP_DEREVERB", "1")
        seen.clear()
        err3 = cc.convert_via_colab(str(voc), str(ref), str(out), pitch=0)
        assert err3 == ""
        assert any("skip_dereverb=True" in c for c in seen)

    def test_worker_run_in_kernel默认不跳过去混响(self):
        path = os.path.join(BASE, "tools", "colab_yingmusic_worker.py")
        spec = importlib.util.spec_from_file_location("colab_yingmusic_worker_b", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        import inspect

        sig = inspect.signature(mod.run_in_kernel)
        assert sig.parameters["skip_dereverb"].default is False


class TestMixReverbAndDeess:
    def test_干声混音轻混响并加轻度去齿音(self):
        src = _src("petcore/voice/cover_dsp.py")
        assert "PeakFilter(cutoff_frequency_hz=6500.0" in src
        assert "wet_level=0.05" in src
        assert "room_size=0.36" in src
        assert "wet_level=0.11" not in src
        assert "room_size=0.48" not in src


class TestLyricsCleanAndContentType:
    def test_LRC粘连行自动拆句(self):
        from petcore.island.lyrics import _clean_lrc

        raw = (
            "[00:01.00]你不会嘴边无火花静静观察 人世浮华 心已麻假如说钢铁磨成针 只要愿意等\n"
            "[00:20.00]有可能打动这铁石心肠的人\n"
        )
        lines = _clean_lrc(raw)
        joined = "\n".join(lines)
        assert "心已麻假如说" not in joined
        assert "心已麻" in joined
        assert "假如说钢铁磨成针" in joined
        assert "只要愿意等" in joined
        assert "有可能打动这铁石心肠的人" in joined
        assert len(lines) >= 5

    def test_曲库条目标记song_cover并清理后保留(self, tmp_path):
        from petcore.voice import cover_library as cl

        cover_dir = tmp_path / "cover"
        wav = cover_dir / "同花顺 林倛玉_20261223_232047" / "同花顺 林倛玉_翻唱.wav"
        wav.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(wav), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(b"\x00\x00" * 16000)

        entry = cl.register_track(str(cover_dir), str(wav), title="同花顺", artist="林倛玉")
        assert entry.get("content_type") == "song_cover"
        scanned = cl._scan_existing_finals(str(cover_dir))
        assert scanned and scanned[0].get("content_type") == "song_cover"
        res = cl.cleanup_cover_dir(str(cover_dir))
        assert res["kept"] == 1
        assert res["tracks"][0].get("content_type") == "song_cover"

    def test_load_library自动清洗旧粘连歌词并补标记(self, tmp_path):
        from petcore.voice import cover_library as cl

        cover_dir = tmp_path / "cover"
        wav = cover_dir / "song" / "同花顺 林倛玉_翻唱.wav"
        wav.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(wav), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(b"\x00\x00" * 1600)
        cl.save_library(str(cover_dir), [{
            "id": "x", "title": "同花顺", "artist": "林倛玉",
            "path": str(wav), "duration": 0.1,
            "lyrics": "你不会嘴边无火花静静观察 人世浮华 心已麻假如说钢铁磨成针 只要愿意等",
        }])
        tracks = cl.load_library(str(cover_dir))
        assert tracks[0].get("content_type") == "song_cover"
        assert "心已麻假如说" not in tracks[0]["lyrics"]
        assert "假如说钢铁磨成针" in tracks[0]["lyrics"]


class TestVoiceConfigMigration:
    def test_旧默认音色ID自动升级且新字段保留(self):
        from petcore.config import validate as V

        raw = {"voice": {
            "engine": "fish", "fish_model": "s2.1-pro-free",
            "fish_reference_id": "fcc5270a1f3140ff95ced0fab202d01e",
            "fish_temperature": 0.66, "fish_top_p": 0.78, "fish_chunk_length": 240,
            "fish_prosody_prep": True, "tts_real_breath": True, "tts_segmented_prosody": True,
        }}
        out, changed, _issues = V.migrate_and_validate(raw)
        v = out["voice"]
        assert changed is True
        assert v["fish_reference_id"] == "dc318044099545bd9ecae1f6d592bb90"
        assert abs(float(v["fish_temperature"]) - 0.66) < 1e-6
        assert abs(float(v["fish_top_p"]) - 0.78) < 1e-6
        assert int(v["fish_chunk_length"]) == 240
        assert v["fish_prosody_prep"] is True and v["tts_real_breath"] is True
