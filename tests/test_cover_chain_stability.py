# -*- coding: utf-8 -*-
"""test_cover_chain_stability.py — 阶段 C 单测：翻唱本地默认 RVC -> Seed-VC 稳定链路、Colab 默认关与超时上限。"""
from __future__ import annotations

import subprocess
import sys

from petcore.voice import cover as cv
from petcore.voice import cover_colab as cc


def test_default_cover_chain_prefers_rvc_then_seedvc_without_colab(monkeypatch, tmp_path):
    """默认配置下跳过 Colab，先跑本地 RVC（lisy 真声模型），成功时不再触发 Seed-VC。"""
    cc.reset_cache()
    monkeypatch.delenv("DFY_COLAB_ENABLE", raising=False)
    monkeypatch.delenv("COVER_ENGINE", raising=False)
    monkeypatch.setattr(cc, "_check_wsl_colab", lambda: True)

    colab_called = []
    monkeypatch.setattr(cc, "convert_via_colab", lambda *a, **k: colab_called.append(1) or "")

    script = tmp_path / "cli.py"
    script.write_text("", encoding="utf-8")
    voc = tmp_path / "voc.wav"
    voc.write_bytes(b"v" * 256)
    out = tmp_path / "out.wav"

    monkeypatch.setattr(cv, "_check_python", lambda: (True, ""))
    monkeypatch.setattr(cv, "_python", lambda: sys.executable)
    monkeypatch.setattr(cv, "_tools", lambda _n: str(script))
    monkeypatch.setattr(cv, "_rvc_model_path", lambda: "lisy.pth")
    monkeypatch.setattr(cv, "_seedvc_ready", lambda v=None: ("c", "g", "r"))

    invoked = []

    def fake_run(cmd, timeout, env=None, cancel_event=None, idle_timeout=None):
        invoked.append((cmd, timeout, (env or {}).get("RVC_MODEL")))
        out.write_bytes(b"R" * 512)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(cv, "_run_cancellable", fake_run)
    err = cv._convert(str(voc), str(out), pitch_override=0, med_f0=220.0)

    assert err == ""
    assert not colab_called
    assert len(invoked) == 1
    assert "--cfg" not in invoked[0][0]
    assert invoked[0][1] <= cv._rvc_timeout_cap()
    assert invoked[0][2] == "lisy.pth"


def test_rvc_failure_switches_to_seedvc_with_cover_log(monkeypatch, tmp_path):
    """RVC 失败时自动切换 Seed-VC，并记录 [翻唱] 切换日志与超时上限。"""
    monkeypatch.delenv("DFY_COLAB_ENABLE", raising=False)
    monkeypatch.delenv("COVER_ENGINE", raising=False)

    script = tmp_path / "cli.py"
    script.write_text("", encoding="utf-8")
    voc = tmp_path / "voc.wav"
    voc.write_bytes(b"v" * 256)
    out = tmp_path / "out.wav"
    logs = []

    monkeypatch.setattr(cv, "log", lambda m, lv=20: logs.append(m))
    monkeypatch.setattr(cv, "_check_python", lambda: (True, ""))
    monkeypatch.setattr(cv, "_python", lambda: sys.executable)
    monkeypatch.setattr(cv, "_tools", lambda _n: str(script))
    monkeypatch.setattr(cv, "_rvc_model_path", lambda: "lisy.pth")
    monkeypatch.setattr(cv, "_seedvc_ready", lambda v=None: ("c", "g", "r"))
    monkeypatch.setenv("DFY_COVER_SEEDVC_MAX", "420")

    order = []

    def fake_run(cmd, timeout, env=None, cancel_event=None, idle_timeout=None):
        is_seedvc = "--cfg" in cmd
        order.append(("seedvc" if is_seedvc else "rvc", timeout))
        if not is_seedvc:
            return subprocess.CompletedProcess(cmd, 1, "", "rvc err")
        out.write_bytes(b"S" * 512)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(cv, "_run_cancellable", fake_run)
    err = cv._convert(str(voc), str(out), pitch_override=1, med_f0=210.0)

    assert err == ""
    assert order[0][0] == "rvc"
    assert order[-1][0] == "seedvc"
    assert order[-1][1] <= 420.0
    assert any("[翻唱]" in m and "RVC 失败，自动切换 Seed-VC" in m for m in logs)
