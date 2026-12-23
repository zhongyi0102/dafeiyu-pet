# -*- coding: utf-8 -*-
"""petcore.voice.audio_restore 离线单元测试（全部 mock，不依赖真实模型/网络/临时环境）。"""
import os
import subprocess
import sys

import pytest

from petcore.voice import audio_restore as ar


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for key in (
        ar.ENV_RESEMBLE_PYTHON,
        ar.ENV_AUDIOSR_PYTHON,
        ar.ENV_RESEMBLE_MODEL_DIR,
        ar.ENV_AUDIOSR_CKPT,
    ):
        monkeypatch.delenv(key, raising=False)


def _fake_exe(tmp_path, name="py.exe"):
    p = tmp_path / name
    p.write_bytes(b"fake")
    return p


def _fake_input(tmp_path, name="in.wav", content=b"RIFF\x00\x00\x00\x00WAVEfmt fakeinput"):
    p = tmp_path / name
    p.write_bytes(content)
    return p


def _install_fake_run(monkeypatch, *, payload=b"RIFF\x00\x00\x00\x00WAVEfmt fakeout", rc=0, stdout="", stderr=""):
    """替换 subprocess.run：把 payload 写到 cmd[7](临时输出 WAV 路径)，并记录调用参数。"""
    calls = []

    def _fake_run(cmd, **kwargs):
        calls.append({"cmd": list(cmd), "kwargs": dict(kwargs)})
        tmp_out = cmd[7]
        if payload is not None:
            with open(tmp_out, "wb") as f:
                f.write(payload)
        return subprocess.CompletedProcess(cmd, rc, stdout, stderr)

    monkeypatch.setattr(ar.subprocess, "run", _fake_run)
    return calls


def _tmp_leftovers(tmp_path):
    return [p.name for p in tmp_path.iterdir() if ".tmp." in p.name]


def test_resemble_denoise_success_via_env_python(monkeypatch, tmp_path):
    exe = _fake_exe(tmp_path)
    monkeypatch.setenv(ar.ENV_RESEMBLE_PYTHON, str(exe))
    inp = _fake_input(tmp_path)
    out = tmp_path / "sub" / "out.wav"
    payload = b"RIFF\x00\x00\x00\x00WAVEfmt mock-resemble"
    calls = _install_fake_run(monkeypatch, payload=payload, stdout="SR=44100 SAMPLES=10")

    ok, msg = ar.resemble_denoise(str(inp), str(out))

    assert ok is True
    assert "Resemble" in msg
    assert out.read_bytes() == payload
    assert _tmp_leftovers(out.parent) == []
    assert len(calls) == 1
    cmd = calls[0]["cmd"]
    kwargs = calls[0]["kwargs"]
    assert cmd[0] == os.path.abspath(str(exe))
    assert cmd[1:6] == ["-u", "-X", "utf8", "-c", ar._RESEMBLE_SCRIPT]
    assert cmd[6] == os.path.abspath(str(inp))
    assert cmd[7].endswith(".tmp.wav")
    assert cmd[8:12] == ["", "1", "32", "0"]
    assert kwargs["timeout"] == ar.DEFAULT_RESEMBLE_TIMEOUT
    assert kwargs["capture_output"] is True
    assert kwargs["text"] is True
    assert kwargs["encoding"] == "utf-8"
    assert kwargs["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)


def test_resemble_explicit_python_and_flags(monkeypatch, tmp_path):
    env_exe = _fake_exe(tmp_path, "env_py.exe")
    arg_exe = _fake_exe(tmp_path, "arg_py.exe")
    monkeypatch.setenv(ar.ENV_RESEMBLE_PYTHON, str(env_exe))
    monkeypatch.setenv(ar.ENV_RESEMBLE_MODEL_DIR, str(tmp_path / "env_models"))
    model_dir = tmp_path / "models"
    model_dir.mkdir()
    inp = _fake_input(tmp_path)
    out = tmp_path / "out.wav"
    calls = _install_fake_run(monkeypatch)

    ok, _ = ar.resemble_denoise(
        str(inp),
        str(out),
        python_exe=str(arg_exe),
        timeout=12.5,
        denoise_only=False,
        model_dir=str(model_dir),
        nfe=16,
        threads=4,
    )

    assert ok is True
    cmd = calls[0]["cmd"]
    kwargs = calls[0]["kwargs"]
    assert cmd[0] == os.path.abspath(str(arg_exe))
    assert cmd[8:12] == [os.path.abspath(str(model_dir)), "0", "16", "4"]
    assert kwargs["timeout"] == 12.5


def test_resemble_model_dir_from_env(monkeypatch, tmp_path):
    exe = _fake_exe(tmp_path)
    monkeypatch.setenv(ar.ENV_RESEMBLE_PYTHON, str(exe))
    mdir = tmp_path / "m"
    mdir.mkdir()
    monkeypatch.setenv(ar.ENV_RESEMBLE_MODEL_DIR, str(mdir))
    inp = _fake_input(tmp_path)
    out = tmp_path / "out.wav"
    calls = _install_fake_run(monkeypatch)

    ok, _ = ar.resemble_denoise(str(inp), str(out), denoise_only=True)

    assert ok is True
    assert calls[0]["cmd"][8] == os.path.abspath(str(mdir))
    assert calls[0]["cmd"][9] == "1"


def test_missing_python_returns_error_without_subprocess(monkeypatch, tmp_path):
    inp = _fake_input(tmp_path)
    out = tmp_path / "out.wav"

    def _should_not_run(*a, **kw):
        raise AssertionError("subprocess.run should not be called")

    monkeypatch.setattr(ar.subprocess, "run", _should_not_run)

    ok, msg = ar.resemble_denoise(str(inp), str(out))
    assert ok is False
    assert ar.ENV_RESEMBLE_PYTHON in msg

    ok, msg = ar.resemble_denoise(str(inp), str(out), python_exe=str(tmp_path / "nope.exe"))
    assert ok is False
    assert "找不到" in msg

    ok, msg = ar.audiosr_enhance(str(inp), str(out))
    assert ok is False
    assert ar.ENV_AUDIOSR_PYTHON in msg


def test_resolve_python_via_path_name(monkeypatch, tmp_path):
    exe = _fake_exe(tmp_path, "fake_python")
    monkeypatch.setattr(ar.shutil, "which", lambda name: str(exe) if name == "fake_python_cmd" else None)
    resolved, err = ar._resolve_python("fake_python_cmd", ar.ENV_RESEMBLE_PYTHON, "Resemble Enhance")
    assert err == ""
    assert resolved == os.path.abspath(str(exe))


def test_input_missing_or_empty(monkeypatch, tmp_path):
    exe = _fake_exe(tmp_path)
    monkeypatch.setenv(ar.ENV_RESEMBLE_PYTHON, str(exe))
    out = tmp_path / "out.wav"

    ok, msg = ar.resemble_denoise(str(tmp_path / "missing.wav"), str(out))
    assert ok is False
    assert "输入音频不存在" in msg

    empty = tmp_path / "empty.wav"
    empty.write_bytes(b"")
    ok, msg = ar.resemble_denoise(str(empty), str(out))
    assert ok is False
    assert "输入音频为空" in msg

    inp = _fake_input(tmp_path)
    ok, msg = ar.resemble_denoise(str(inp), "")
    assert ok is False
    assert "输出路径为空" in msg


def test_subprocess_failure_cleans_tmp_and_preserves_existing_target(monkeypatch, tmp_path):
    exe = _fake_exe(tmp_path)
    monkeypatch.setenv(ar.ENV_RESEMBLE_PYTHON, str(exe))
    inp = _fake_input(tmp_path)
    out = tmp_path / "out.wav"
    out.write_bytes(b"OLD-DATA")
    _install_fake_run(monkeypatch, rc=1, stderr="Traceback:\nRuntimeError: boom failure")

    ok, msg = ar.resemble_denoise(str(inp), str(out))

    assert ok is False
    assert "rc=1" in msg
    assert "boom failure" in msg
    assert out.read_bytes() == b"OLD-DATA"
    assert _tmp_leftovers(tmp_path) == []


def test_timeout_returns_false_and_cleans_tmp(monkeypatch, tmp_path):
    exe = _fake_exe(tmp_path)
    monkeypatch.setenv(ar.ENV_RESEMBLE_PYTHON, str(exe))
    inp = _fake_input(tmp_path)
    out = tmp_path / "out.wav"
    out.write_bytes(b"KEEP")

    def _fake_timeout(cmd, **kwargs):
        tmp_out = cmd[7]
        with open(tmp_out, "wb") as f:
            f.write(b"partial")
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=kwargs.get("timeout", 1))

    monkeypatch.setattr(ar.subprocess, "run", _fake_timeout)

    ok, msg = ar.resemble_denoise(str(inp), str(out), timeout=7)

    assert ok is False
    assert "超时" in msg
    assert out.read_bytes() == b"KEEP"
    assert _tmp_leftovers(tmp_path) == []


def test_missing_or_empty_output_fails_and_cleans(monkeypatch, tmp_path):
    exe = _fake_exe(tmp_path)
    monkeypatch.setenv(ar.ENV_RESEMBLE_PYTHON, str(exe))
    inp = _fake_input(tmp_path)
    out = tmp_path / "out.wav"

    _install_fake_run(monkeypatch, payload=None, rc=0)
    ok, msg = ar.resemble_denoise(str(inp), str(out))
    assert ok is False
    assert "未生成输出文件" in msg
    assert not out.exists()

    _install_fake_run(monkeypatch, payload=b"", rc=0)
    ok, msg = ar.resemble_denoise(str(inp), str(out))
    assert ok is False
    assert "输出文件为空" in msg
    assert not out.exists()
    assert _tmp_leftovers(tmp_path) == []


def test_in_place_processing_success_and_failure(monkeypatch, tmp_path):
    exe = _fake_exe(tmp_path)
    monkeypatch.setenv(ar.ENV_RESEMBLE_PYTHON, str(exe))
    target = _fake_input(tmp_path)
    original = target.read_bytes()

    _install_fake_run(monkeypatch, rc=2, stderr="bad")
    ok, _ = ar.resemble_denoise(str(target), str(target))
    assert ok is False
    assert target.read_bytes() == original

    payload = b"RIFF\x00\x00\x00\x00WAVEfmt replaced"
    _install_fake_run(monkeypatch, payload=payload, rc=0)
    ok, _ = ar.resemble_denoise(str(target), str(target))
    assert ok is True
    assert target.read_bytes() == payload
    assert _tmp_leftovers(tmp_path) == []


def test_unexpected_exception_is_wrapped(monkeypatch, tmp_path):
    exe = _fake_exe(tmp_path)
    monkeypatch.setenv(ar.ENV_RESEMBLE_PYTHON, str(exe))
    inp = _fake_input(tmp_path)
    out = tmp_path / "out.wav"

    def _boom(*a, **kw):
        raise RuntimeError("kaboom")

    monkeypatch.setattr(ar.subprocess, "run", _boom)
    ok, msg = ar.resemble_denoise(str(inp), str(out))
    assert ok is False
    assert "kaboom" in msg
    assert not out.exists()


def test_resemble_parameter_validation(monkeypatch, tmp_path):
    exe = _fake_exe(tmp_path)
    monkeypatch.setenv(ar.ENV_RESEMBLE_PYTHON, str(exe))
    inp = _fake_input(tmp_path)
    out = tmp_path / "out.wav"

    ok, msg = ar.resemble_denoise(str(inp), str(out), model_dir=str(tmp_path / "no_dir"))
    assert ok is False and "模型目录不存在" in msg

    ok, msg = ar.resemble_denoise(str(inp), str(out), nfe=0)
    assert ok is False and "nfe" in msg

    ok, msg = ar.resemble_denoise(str(inp), str(out), timeout=0)
    assert ok is False and "timeout" in msg

    ok, msg = ar.resemble_denoise(str(inp), str(out), timeout="bad")
    assert ok is False and "timeout" in msg


def test_audiosr_success_and_args(monkeypatch, tmp_path):
    exe = _fake_exe(tmp_path, "asr_py.exe")
    ckpt = tmp_path / "pytorch_model.bin"
    ckpt.write_bytes(b"weights")
    monkeypatch.setenv(ar.ENV_AUDIOSR_PYTHON, str(exe))
    monkeypatch.setenv(ar.ENV_AUDIOSR_CKPT, str(ckpt))
    inp = _fake_input(tmp_path)
    out = tmp_path / "out48.wav"
    payload = b"RIFF\x00\x00\x00\x00WAVEfmt audiosr"
    calls = _install_fake_run(monkeypatch, payload=payload, stdout="SR=48000 SAMPLES=100")

    ok, msg = ar.audiosr_enhance(
        str(inp), str(out), ddim_steps=10, guidance_scale=3.0, seed=7, threads=2, timeout=99
    )

    assert ok is True
    assert "AudioSR" in msg
    assert out.read_bytes() == payload
    cmd = calls[0]["cmd"]
    kwargs = calls[0]["kwargs"]
    assert cmd[0] == os.path.abspath(str(exe))
    assert cmd[1:6] == ["-u", "-X", "utf8", "-c", ar._AUDIOSR_SCRIPT]
    assert cmd[6] == os.path.abspath(str(inp))
    assert cmd[7].endswith(".tmp.wav")
    assert cmd[8:15] == [os.path.abspath(str(ckpt)), "basic", "10", "3.0", "7", "2", "0"]
    assert kwargs["timeout"] == 99
    assert _tmp_leftovers(tmp_path) == []


def test_audiosr_allow_cpu_flag(monkeypatch, tmp_path):
    exe = _fake_exe(tmp_path)
    monkeypatch.setenv(ar.ENV_AUDIOSR_PYTHON, str(exe))
    inp = _fake_input(tmp_path)
    out = tmp_path / "out.wav"
    calls = _install_fake_run(monkeypatch, stdout="SR=48000 SAMPLES=10")

    ok, _ = ar.audiosr_enhance(str(inp), str(out), allow_cpu=True)

    assert ok is True
    assert calls[0]["cmd"][14] == "1"


def test_audiosr_parameter_validation(monkeypatch, tmp_path):
    exe = _fake_exe(tmp_path)
    monkeypatch.setenv(ar.ENV_AUDIOSR_PYTHON, str(exe))
    inp = _fake_input(tmp_path)
    out = tmp_path / "out.wav"

    ok, msg = ar.audiosr_enhance(str(inp), str(out), model_name="rock")
    assert ok is False and "model_name" in msg

    ok, msg = ar.audiosr_enhance(str(inp), str(out), ddim_steps=0)
    assert ok is False and "ddim_steps" in msg

    ok, msg = ar.audiosr_enhance(str(inp), str(out), ddim_steps=201)
    assert ok is False and "ddim_steps" in msg

    ok, msg = ar.audiosr_enhance(str(inp), str(out), ckpt_path=str(tmp_path / "missing.bin"))
    assert ok is False and "权重文件不存在" in msg

    monkeypatch.setenv(ar.ENV_AUDIOSR_CKPT, str(tmp_path / "missing_env.bin"))
    ok, msg = ar.audiosr_enhance(str(inp), str(out))
    assert ok is False and "权重文件不存在" in msg


def test_embedded_worker_scripts_compile_and_contain_compat():
    compile(ar._RESEMBLE_SCRIPT, "<resemble_worker>", "exec")
    compile(ar._AUDIOSR_SCRIPT, "<audiosr_worker>", "exec")
    assert "deepspeed" in ar._RESEMBLE_SCRIPT
    assert "PosixPath" in ar._RESEMBLE_SCRIPT
    assert "denoise(" in ar._RESEMBLE_SCRIPT
    assert 'subtype="PCM_16"' in ar._RESEMBLE_SCRIPT
    assert "cuda.is_available" in ar._AUDIOSR_SCRIPT
    assert "allow_cpu" in ar._AUDIOSR_SCRIPT
    assert "download_checkpoint" in ar._AUDIOSR_SCRIPT
    assert 'subtype="PCM_16"' in ar._AUDIOSR_SCRIPT


def test_module_is_pure_logic_without_qt_and_has_expected_signatures():
    import inspect

    src = open(ar.__file__, "r", encoding="utf-8").read()
    assert "PySide6" not in src and "PyQt" not in src
    sig_r = inspect.signature(ar.resemble_denoise)
    assert "python_exe" in sig_r.parameters
    assert "timeout" in sig_r.parameters
    assert "denoise_only" in sig_r.parameters
    assert sig_r.parameters["denoise_only"].default is True
    sig_a = inspect.signature(ar.audiosr_enhance)
    assert "python_exe" in sig_a.parameters
    assert "ddim_steps" in sig_a.parameters
    assert "timeout" in sig_a.parameters


def test_public_api_end_to_end_with_real_subprocess_dummy_python(tmp_path):
    """用真实 Python 可执行文件 + 不存在的模块验证真实子进程失败路径与清理（不联网/不加载模型）。"""
    inp = _fake_input(tmp_path)
    out = tmp_path / "out.wav"
    ok, msg = ar.resemble_denoise(
        str(inp), str(out), python_exe=sys.executable, timeout=20
    )
    assert ok is False
    assert "rc=" in msg or "失败" in msg
    assert not out.exists()
    assert _tmp_leftovers(tmp_path) == []


def test_maybe_resemble_denoise_bytes_off_by_default(monkeypatch):
    data = b"RIFF" + b"\x00" * 128
    monkeypatch.delenv(ar.ENV_TTS_RESEMBLE_DENOISE, raising=False)
    assert ar.maybe_resemble_denoise_bytes(data) == data


def test_maybe_resemble_denoise_bytes_success_and_fallback(tmp_path, monkeypatch):
    data = b"RIFF" + b"\x00" * 128
    monkeypatch.setenv(ar.ENV_TTS_RESEMBLE_DENOISE, "1")
    monkeypatch.setenv("RVC_TMP_DIR", str(tmp_path))
    seen = {}

    def fake_ok(in_p, out_p, **kw):
        seen["kw"] = kw
        with open(out_p, "wb") as f:
            f.write(b"RIFF" + b"\x01" * 200)
        return True, "ok"

    monkeypatch.setattr(ar, "resemble_denoise", fake_ok)
    got = ar.maybe_resemble_denoise_bytes(data)
    assert got == b"RIFF" + b"\x01" * 200
    assert seen["kw"]["denoise_only"] is True

    def fake_fail(in_p, out_p, **kw):
        return False, "boom"

    monkeypatch.setattr(ar, "resemble_denoise", fake_fail)
    assert ar.maybe_resemble_denoise_bytes(data) == data
