# -*- coding: utf-8 -*-
"""test_vocal_separator_b.py — 本地人声分离增强策略（B 方案）回归测试。

覆盖：
  - 默认保守策略（auto→uvr）与可选增强引擎（mdx23c / bs_roformer）计划生成
  - 模型缺失 / 未知引擎 / 禁用回退 的分支
  - DFY_VOCAL_SEP_* 环境变量覆盖（model / yaml / overlap / timeout / threads）
  - tools/_separate.py 的增强子进程成功转存、超时/失败回退、基线字符串保护
  - cover_sepcache 参数指纹随引擎开关变化
  - 隔离环境导入不碰真实数据（DFY_APP_DIR 临时目录 + DFY_TEST_MODE=1）
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import wave

import pytest


BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)


def _load_mod(name: str, rel: str):
    path = os.path.join(BASE, rel)
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_wav(path, sr: int = 16000, sec: float = 0.2) -> str:
    n = int(sr * sec)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(b"\x01\x00" * n)
    return str(path)


def _fake_model_dir(tmp_path, files):
    d = tmp_path / "models"
    d.mkdir(parents=True, exist_ok=True)
    for fn in files:
        (d / fn).write_bytes(b"fake-model-bytes")
    return str(d)


def _clean_env(monkeypatch):
    for k in list(os.environ):
        if k.startswith("DFY_VOCAL_SEP_") or k.startswith("DFY_UVR_"):
            monkeypatch.delenv(k, raising=False)


class TestPolicyPlan:
    def test_默认保守走旧UVR并识别时长(self, tmp_path):
        vs = _load_mod("vs_default", "petcore/voice/vocal_separator.py")
        wav = _make_wav(tmp_path / "clip.wav", sr=16000, sec=1.5)
        plan = vs.plan_separation(wav, env={})
        assert plan["engine"] == "uvr"
        assert plan["is_enhanced"] is False
        assert plan["model"] == "UVR-MDX-NET-Voc_FT.onnx"
        assert plan["fallback_model"] == "UVR-MDX-NET-Voc_FT.onnx"
        assert plan["fallback_enabled"] is True
        assert plan["arch"] == "mdx"
        assert plan["duration_sec"] == pytest.approx(1.5, abs=0.05)
        assert "auto→uvr" in plan["reason"]

    def test_显式MDX23C计划参数(self, tmp_path):
        vs = _load_mod("vs_mdx23c", "petcore/voice/vocal_separator.py")
        mdir = _fake_model_dir(tmp_path, [
            "MDX23C-8KFFT-InstVoc_HQ.ckpt", "model_2_stem_full_band_8k.yaml",
            "UVR-MDX-NET-Voc_FT.onnx",
        ])
        plan = vs.plan_separation("x.wav", env={"DFY_VOCAL_SEP_ENGINE": "mdx23c"}, model_dir=mdir)
        assert plan["engine"] == "mdx23c"
        assert plan["is_enhanced"] is True
        assert plan["arch"] == "mdxc"
        assert plan["model"] == "MDX23C-8KFFT-InstVoc_HQ.ckpt"
        assert plan["yaml_config"] == "model_2_stem_full_band_8k.yaml"
        assert plan["params"]["segment_size"] == 256
        assert plan["params"]["override_model_segment_size"] is True
        assert plan["params"]["overlap"] == 2
        assert plan["overlap"] == 2
        assert plan["timeout_sec"] == 180.0
        assert plan["model_exists"] is True
        assert plan["fallback_model"] == "UVR-MDX-NET-Voc_FT.onnx"

    def test_BS_Roformer别名与环境变量覆盖(self, tmp_path):
        vs = _load_mod("vs_bs", "petcore/voice/vocal_separator.py")
        mdir = _fake_model_dir(tmp_path, [
            "model_bs_roformer_ep_368_sdr_12.9628.ckpt",
            "model_bs_roformer_ep_368_sdr_12.9628.yaml",
            "Custom.ckpt", "custom.yaml",
        ])
        env = {
            "DFY_VOCAL_SEP_ENGINE": "roformer",
            "DFY_VOCAL_SEP_MODEL": "Custom.ckpt",
            "DFY_VOCAL_SEP_YAML": "custom.yaml",
            "DFY_VOCAL_SEP_OVERLAP": "4",
            "DFY_VOCAL_SEP_TIMEOUT": "99",
            "DFY_VOCAL_SEP_THREADS": "3",
        }
        plan = vs.plan_separation("x.mp3", env=env, model_dir=mdir)
        assert plan["engine"] == "bs_roformer"
        assert plan["arch"] == "roformer"
        assert plan["model"] == "Custom.ckpt"
        assert plan["yaml_config"] == "custom.yaml"
        assert plan["params"]["override_model_segment_size"] is False
        assert plan["overlap"] == 4
        assert plan["timeout_sec"] == 99.0
        assert plan["threads"] == 3
        assert plan["duration_sec"] is None

    def test_模型缺失时启用回退或禁用回退(self, tmp_path):
        vs = _load_mod("vs_missing", "petcore/voice/vocal_separator.py")
        mdir = _fake_model_dir(tmp_path, ["UVR-MDX-NET-Voc_FT.onnx"])
        plan = vs.plan_separation(
            "x.wav",
            env={"DFY_VOCAL_SEP_ENGINE": "mdx23c"},
            model_dir=mdir,
        )
        assert plan["engine"] == "uvr"
        assert plan["is_enhanced"] is False
        assert plan["model"] == "UVR-MDX-NET-Voc_FT.onnx"
        assert "回退" in plan["reason"]

        plan2 = vs.plan_separation(
            "x.wav",
            env={"DFY_VOCAL_SEP_ENGINE": "mdx23c", "DFY_VOCAL_SEP_FALLBACK": "0"},
            model_dir=mdir,
        )
        assert plan2["engine"] == "mdx23c"
        assert plan2["is_enhanced"] is True
        assert plan2["model_exists"] is False
        assert plan2["fallback_enabled"] is False

    def test_未知引擎安全回退旧UVR(self, tmp_path):
        vs = _load_mod("vs_unknown", "petcore/voice/vocal_separator.py")
        mdir = _fake_model_dir(tmp_path, ["UVR-MDX-NET-Voc_FT.onnx"])
        plan = vs.plan_separation(
            "x.wav", env={"DFY_VOCAL_SEP_ENGINE": "not-an-engine"}, model_dir=mdir
        )
        assert plan["engine"] == "uvr"
        assert plan["is_enhanced"] is False
        assert "未知引擎" in plan["reason"]

    def test_仅设模型名可推断引擎且支持UV规则模型覆盖(self, tmp_path):
        vs = _load_mod("vs_infer", "petcore/voice/vocal_separator.py")
        mdir = _fake_model_dir(tmp_path, [
            "MDX23C-8KFFT-InstVoc_HQ.ckpt", "model_2_stem_full_band_8k.yaml",
            "UVR-MDX-NET-Voc_FT.onnx",
        ])
        plan = vs.plan_separation(
            "x.wav",
            env={"DFY_VOCAL_SEP_MODEL": "MDX23C-8KFFT-InstVoc_HQ.ckpt"},
            model_dir=mdir,
        )
        assert plan["engine"] == "mdx23c"
        assert plan["is_enhanced"] is True

        plan_uvr = vs.plan_separation(
            "x.wav",
            env={"DFY_VOCAL_SEP_ENGINE": "uvr", "DFY_UVR_MODEL": "CustomVoc.onnx"},
            model_dir=mdir,
        )
        assert plan_uvr["engine"] == "uvr"
        assert plan_uvr["model"] == "CustomVoc.onnx"
        assert plan_uvr["fallback_model"] == "CustomVoc.onnx"

    def test_可用增强引擎探测与辅助函数(self, tmp_path):
        vs = _load_mod("vs_helpers", "petcore/voice/vocal_separator.py")
        mdir = _fake_model_dir(tmp_path, [
            "MDX23C-8KFFT-InstVoc_HQ.ckpt", "model_2_stem_full_band_8k.yaml",
        ])
        assert vs.available_enhanced_engines(mdir) == ["mdx23c"]
        # valid_output_names 只接受存在且 >1000B 的音频文件
        out_dir = tmp_path / "out"
        out_dir.mkdir()
        big = out_dir / "a_(Vocals)_x.wav"
        big.write_bytes(b"R" * 2000)
        small = out_dir / "a_(Instrumental)_x.wav"
        small.write_bytes(b"x")
        names = vs.valid_output_names(
            ["a_(Vocals)_x.wav", "a_(Instrumental)_x.wav", "missing.wav", "log.txt"], str(out_dir)
        )
        assert names == ["a_(Vocals)_x.wav"]
        cmd = vs.child_command(sys.executable, "tools/_separate.py", "in.wav", "out", "mdx23c")
        assert cmd[-2:] == ["--engine-child", "mdx23c"]
        assert "--engine-child" in " ".join(cmd)
        assert vs.normalize_engine("bs-roformer") == "bs_roformer"
        assert vs.normalize_engine("bogus") is None
        s = vs.summarize_plan(vs.plan_separation("in.wav", env={"DFY_VOCAL_SEP_ENGINE": "uvr"}, model_dir=mdir))
        assert "[vocal_sep]" in s and "engine=uvr" in s


class TestSeparateScriptWiring:
    def test_策略模块可无Qt加载且源码保留基线护栏(self):
        sep = _load_mod("sep_b", "tools/_separate.py")
        policy = sep._load_policy()
        assert hasattr(policy, "plan_separation")
        src = open(os.path.join(BASE, "tools", "_separate.py"), encoding="utf-8").read()
        for needle in (
            "DEFAULT_MODEL = \"UVR-MDX-NET-Voc_FT.onnx\"",
            "DFY_VOCAL_SEP_FALLBACK",
            "--engine-child",
            "_run_enhanced_with_fallback",
            "_run_uvr",
            "enable_cpu_mem_arena",
        ):
            assert needle in src, needle

    def test_增强子进程成功转存与失败超时回退(self, monkeypatch, tmp_path):
        sep = _load_mod("sep_b2", "tools/_separate.py")
        policy = sep._load_policy()
        out_dir = tmp_path / "out"
        out_dir.mkdir()
        plan = {
            "engine": "mdx23c", "model_dir": str(tmp_path), "model": "m.ckpt",
            "yaml_config": "m.yaml", "params": {}, "timeout_sec": 5.0,
            "arch": "mdxc", "overlap": 2, "threads": 1,
        }
        calls = []

        def fake_ok(cmd, **kwargs):
            calls.append(cmd)
            tmp_dir = cmd[4]
            os.makedirs(tmp_dir, exist_ok=True)
            for fn in ("a_(Vocals)_enh.wav", "a_(Instrumental)_enh.wav"):
                with open(os.path.join(tmp_dir, fn), "wb") as f:
                    f.write(b"R" * 2048)
            return subprocess.CompletedProcess(cmd, 0, "a_(Vocals)_enh.wav\na_(Instrumental)_enh.wav\n", "")

        monkeypatch.setattr(sep.subprocess, "run", fake_ok)
        assert sep._run_enhanced_with_fallback("in.wav", str(out_dir), plan, policy) is True
        assert (out_dir / "a_(Vocals)_enh.wav").stat().st_size == 2048
        assert (out_dir / "a_(Instrumental)_enh.wav").stat().st_size == 2048
        assert calls and calls[0][-2:] == ["--engine-child", "mdx23c"]

        # 超时
        def fake_timeout(cmd, **kwargs):
            raise subprocess.TimeoutExpired(cmd, 5.0)

        out2 = tmp_path / "out2"
        out2.mkdir()
        monkeypatch.setattr(sep.subprocess, "run", fake_timeout)
        assert sep._run_enhanced_with_fallback("in.wav", str(out2), plan, policy) is False
        assert list(out2.iterdir()) == []

        # 非零退出
        def fake_fail(cmd, **kwargs):
            return subprocess.CompletedProcess(cmd, 1, "", "boom")

        monkeypatch.setattr(sep.subprocess, "run", fake_fail)
        assert sep._run_enhanced_with_fallback("in.wav", str(out2), plan, policy) is False

    def test_缺失模型走旧UVR回退路径(self, monkeypatch, tmp_path):
        sep = _load_mod("sep_b3", "tools/_separate.py")
        called = []
        monkeypatch.setattr(sep, "_run_uvr", lambda src, out: called.append((src, out)) or 0)
        monkeypatch.setenv("DFY_VOCAL_SEP_ENGINE", "mdx23c")
        monkeypatch.setenv("DFY_VOCAL_SEP_MODEL", "Missing.ckpt")
        monkeypatch.setenv("DFY_VOCAL_SEP_MODEL_DIR", str(tmp_path / "empty_models"))
        wav = _make_wav(tmp_path / "in.wav")
        out_dir = tmp_path / "out"
        out_dir.mkdir()
        monkeypatch.setattr(sys, "argv", ["_separate.py", wav, str(out_dir)])
        assert sep.main() == 0
        assert called and called[0][0] == wav

    def test_增强子进程缺模型直接返回失败(self, tmp_path):
        sep = _load_mod("sep_b4", "tools/_separate.py")
        policy = sep._load_policy()
        plan = {
            "engine": "mdx23c", "model_dir": str(tmp_path), "model": "none.ckpt",
            "yaml_config": "none.yaml", "params": {}, "threads": 1, "arch": "mdxc", "overlap": 2,
        }
        out_dir = tmp_path / "out"
        out_dir.mkdir()
        assert sep._run_enhanced_child("in.wav", str(out_dir), plan, policy) == 1


class TestSepcacheAndIsolation:
    def test_sepcache指纹随增强引擎开关变化(self, monkeypatch, tmp_path):
        from petcore.voice import cover_sepcache as sc

        script = str(tmp_path / "s.py")
        with open(script, "w", encoding="utf-8") as f:
            f.write("print(1)\n")
        _clean_env(monkeypatch)
        fp0 = sc.params_fingerprint(script)
        k0 = sc.make_key("同花顺 林倛玉", True, script)
        monkeypatch.setenv("DFY_VOCAL_SEP_ENGINE", "mdx23c")
        fp1 = sc.params_fingerprint(script)
        k1 = sc.make_key("同花顺 林倛玉", True, script)
        monkeypatch.setenv("DFY_VOCAL_SEP_MODEL", "Custom.ckpt")
        fp2 = sc.params_fingerprint(script)
        k2 = sc.make_key("同花顺 林倛玉", True, script)
        assert fp0 != fp1 and fp1 != fp2
        assert k0 != k1 and k1 != k2

    def test_隔离环境导入不碰真实APP数据(self, tmp_path):
        app_dir = tmp_path / "app"
        app_dir.mkdir()
        code = (
            "import os; import petcore.consts as c; "
            "assert c.APP_DIR == os.environ['DFY_APP_DIR'], (c.APP_DIR, os.environ['DFY_APP_DIR']); "
            "from petcore.voice import vocal_separator as vs; "
            "assert callable(vs.plan_separation)"
        )
        env = dict(os.environ, DFY_APP_DIR=str(app_dir), DFY_TEST_MODE="1")
        for k in ("DFY_VOCAL_SEP_ENGINE", "DFY_VOCAL_SEP_MODEL"):
            env.pop(k, None)
        r = subprocess.run(
            [sys.executable, "-c", code], env=env, cwd=BASE,
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        )
        assert r.returncode == 0, r.stderr
