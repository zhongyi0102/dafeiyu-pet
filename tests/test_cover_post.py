# -*- coding: utf-8 -*-
"""cover_post.py 增强接线单测（临时目录隔离，不碰真实数据）。"""
import os
import sys


def _mod():
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from petcore.voice import cover_post
    return cover_post


class TestCoverEnv:
    def test_configure_sets_autotune_default_without_override(self, monkeypatch):
        m = _mod()
        monkeypatch.delenv("DFY_RVC_AUTOTUNE_STRENGTH", raising=False)
        m.configure_cover_env()
        assert os.environ["DFY_RVC_AUTOTUNE_STRENGTH"] == "0.2"
        monkeypatch.setenv("DFY_RVC_AUTOTUNE_STRENGTH", "0.0")
        m.configure_cover_env()
        assert os.environ["DFY_RVC_AUTOTUNE_STRENGTH"] == "0.0"

    def test_resolve_preset_modes(self, monkeypatch):
        m = _mod()
        monkeypatch.delenv("DFY_SINGING_ENHANCE", raising=False)
        assert m._resolve_preset() == "balanced"
        for v in ("off", "0", "false", "none", "skip"):
            monkeypatch.setenv("DFY_SINGING_ENHANCE", v)
            assert m._resolve_preset() == ""
        monkeypatch.setenv("DFY_SINGING_ENHANCE", "gentle")
        assert m._resolve_preset() == "gentle"
        monkeypatch.setenv("DFY_SINGING_ENHANCE", "1")
        assert m._resolve_preset() == "balanced"
        monkeypatch.setenv("DFY_SINGING_ENHANCE", "bogus")
        assert m._resolve_preset() == "balanced"


class TestMaybeEnhance:
    def _make_wavs(self, tmp_path, size=5000):
        conv = tmp_path / "converted.wav"
        src = tmp_path / "vocals.wav"
        conv.write_bytes(b"RIFF" + b"\0" * size)
        src.write_bytes(b"RIFF" + b"\0" * size)
        return conv, src

    def test_off_returns_original(self, tmp_path, monkeypatch):
        m = _mod()
        conv, src = self._make_wavs(tmp_path)
        monkeypatch.setenv("DFY_SINGING_ENHANCE", "off")
        assert m.maybe_enhance_singing(str(conv), str(src), str(tmp_path / "out")) == str(conv)

    def test_small_or_missing_inputs_noop(self, tmp_path, monkeypatch):
        m = _mod()
        monkeypatch.setenv("DFY_SINGING_ENHANCE", "balanced")
        small = tmp_path / "small.wav"
        small.write_bytes(b"RIFF")
        assert m.maybe_enhance_singing(str(small), str(small), str(tmp_path)) == str(small)
        conv, _ = self._make_wavs(tmp_path)
        assert m.maybe_enhance_singing(str(conv), str(tmp_path / "missing.wav"), str(tmp_path)) == str(conv)

    def test_ok_returns_enhanced_path(self, tmp_path, monkeypatch):
        m = _mod()
        conv, src = self._make_wavs(tmp_path)
        monkeypatch.setenv("DFY_SINGING_ENHANCE", "balanced")
        out_dir = tmp_path / "out"

        class Res:
            ok = True
            elapsed_sec = 1.23
            error = ""

        def fake_enhance(c, s, out, preset=None):
            assert preset == "balanced"
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with open(out, "wb") as f:
                f.write(b"RIFF" + b"\0" * 8000)
            return Res()

        import petcore.voice.singing_enhance as se
        monkeypatch.setattr(se, "enhance_singing_vocal", fake_enhance)
        got = m.maybe_enhance_singing(str(conv), str(src), str(out_dir))
        assert got == str(out_dir / "converted_enhanced.wav")
        assert os.path.getsize(got) > 4096

    def test_failure_or_exception_falls_back(self, tmp_path, monkeypatch):
        m = _mod()
        conv, src = self._make_wavs(tmp_path)
        monkeypatch.setenv("DFY_SINGING_ENHANCE", "balanced")
        import petcore.voice.singing_enhance as se

        class Res:
            ok = False
            elapsed_sec = 0.0
            error = "pyworld missing"

        monkeypatch.setattr(se, "enhance_singing_vocal", lambda *a, **k: Res())
        assert m.maybe_enhance_singing(str(conv), str(src), str(tmp_path / "out1")) == str(conv)

        def boom(*a, **k):
            raise RuntimeError("boom")
        monkeypatch.setattr(se, "enhance_singing_vocal", boom)
        assert m.maybe_enhance_singing(str(conv), str(src), str(tmp_path / "out2")) == str(conv)
