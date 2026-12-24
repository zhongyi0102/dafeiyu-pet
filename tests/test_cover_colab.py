# -*- coding: utf-8 -*-
"""test_cover_colab.py — Colab T4 YingMusic-SVC 远端引擎、容灾回退与伴奏并行移调单测。"""
import importlib.util
import os
import subprocess
import sys
import threading
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)


def _load_worker_module():
    path = os.path.join(BASE, "tools", "colab_yingmusic_worker.py")
    spec = importlib.util.spec_from_file_location("colab_yingmusic_worker", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestColabAvailabilityAndPaths:
    def test_win_to_wsl_path(self):
        from petcore.voice import cover_colab as cc
        assert cc._win_to_wsl_path(r"E:\dafeiyu-pet\data\a.wav") == "/mnt/e/dafeiyu-pet/data/a.wav"

    def test_is_available_respects_env_overrides(self, monkeypatch):
        from petcore.voice import cover_colab as cc
        cc.reset_cache()
        monkeypatch.setattr(cc, "_check_wsl_colab", lambda: True)
        monkeypatch.delenv("COVER_ENGINE", raising=False)
        monkeypatch.delenv("DFY_COLAB_ENABLE", raising=False)
        # 默认关闭 Colab，需显式 DFY_COLAB_ENABLE=1 才开启
        assert cc.is_available() is False

        monkeypatch.setenv("DFY_COLAB_ENABLE", "1")
        assert cc.is_available() is True

        monkeypatch.setenv("DFY_COLAB_ENABLE", "0")
        assert cc.is_available() is False

        monkeypatch.setenv("DFY_COLAB_ENABLE", "1")
        for eng in ("rvc", "seedvc"):
            monkeypatch.setenv("COVER_ENGINE", eng)
            assert cc.is_available() is False

    def test_build_wsl_cmd_injects_proxy(self, monkeypatch):
        from petcore.voice import cover_colab as cc
        monkeypatch.delenv("DFY_COLAB_PROXY", raising=False)
        cmd = cc._build_wsl_cmd("colab list")
        assert cmd[:5] == ["wsl", "-d", "Ubuntu", "--", "bash"]
        assert "http_proxy=http://127.0.0.1:3067" in cmd[-1]
        assert "https_proxy=http://127.0.0.1:3067" in cmd[-1]

        monkeypatch.setenv("DFY_COLAB_PROXY", "http://127.0.0.1:7890")
        cmd2 = cc._build_wsl_cmd("colab list")
        assert "http_proxy=http://127.0.0.1:7890" in cmd2[-1]


class TestColabConvertAndFallback:
    def test_colab_success_path_and_idle_timer(self, monkeypatch, tmp_path):
        from petcore.voice import cover_colab as cc

        voc = tmp_path / "voc.wav"
        ref = tmp_path / "ref.wav"
        out = tmp_path / "out.wav"
        voc.write_bytes(b"v" * 2048)
        ref.write_bytes(b"r" * 2048)

        monkeypatch.setenv("DFY_COLAB_IDLE_STOP_SEC", "0.05")
        monkeypatch.setenv("DFY_COLAB_SESSION", "sing_test")
        seen = []
        stopped = threading.Event()

        def fake_run_wsl(bash_cmd, timeout=120, cancel_event=None):
            seen.append(bash_cmd)
            if " sessions" in bash_cmd:
                return subprocess.CompletedProcess(bash_cmd, 0, "", "")
            if " download " in bash_cmd:
                out.write_bytes(b"R" * 4096)
            if " stop " in bash_cmd:
                stopped.set()
            return subprocess.CompletedProcess(bash_cmd, 0, "ok", "")

        monkeypatch.setattr(cc, "_run_wsl", fake_run_wsl)
        err = cc.convert_via_colab(str(voc), str(ref), str(out), pitch=3)
        assert err == ""
        assert any(" new -s sing_test --gpu t4" in c for c in seen)
        assert sum(" upload -s sing_test " in c for c in seen) == 3
        assert any(" exec -s sing_test --timeout 600" in c and "pitch=3" in c for c in seen)
        assert any(" download -s sing_test " in c for c in seen)
        assert stopped.wait(timeout=2.0), "空闲定时器未触发 colab stop"

    def test_colab_cancel_aborts_without_local_fallback(self, monkeypatch, tmp_path):
        from petcore.voice import cover as cv
        from petcore.voice import cover_colab as cc

        voc = tmp_path / "voc.wav"
        voc.write_bytes(b"v" * 2048)
        out = tmp_path / "out.wav"
        local_called = []

        monkeypatch.setattr(cc, "is_available", lambda: True)
        monkeypatch.setattr(
            cc, "convert_via_colab",
            lambda *a, **k: (_ for _ in ()).throw(cv.CoverCancelled("cancel")),
        )
        monkeypatch.setattr(cv, "_check_python", lambda: local_called.append(1) or (True, ""))
        err = cv._convert(str(voc), str(out), pitch_override=0, med_f0=220.0)
        assert err == cv.CANCEL_MSG
        assert not local_called, "取消时绝不能回退本地引擎"

    def test_colab_failure_falls_back_to_local_with_warning(self, monkeypatch, tmp_path):
        from petcore.voice import cover as cv
        from petcore.voice import cover_colab as cc

        voc = tmp_path / "voc.wav"
        voc.write_bytes(b"v" * 2048)
        out = tmp_path / "out.wav"
        script = tmp_path / "seedvc.py"
        script.write_text("", encoding="utf-8")
        logs = []

        monkeypatch.setattr(cv, "log", lambda m, lv=20: logs.append((lv, m)))
        monkeypatch.setattr(cc, "is_available", lambda: True)
        monkeypatch.setattr(cc, "convert_via_colab", lambda *a, **k: "Colab 配额耗尽")
        monkeypatch.setattr(cv, "_check_python", lambda: (True, ""))
        monkeypatch.setattr(cv, "_python", lambda: sys.executable)
        monkeypatch.setattr(cv, "_tools", lambda n: str(script))
        monkeypatch.setattr(cv, "_seedvc_ready", lambda v=None: ("c", "g", "r"))

        def fake_run(cmd, timeout, env=None, cancel_event=None, idle_timeout=None):
            out.write_bytes(b"L" * 2048)
            return subprocess.CompletedProcess(cmd, 0, "", "")

        monkeypatch.setattr(cv, "_run_cancellable", fake_run)
        err = cv._convert(str(voc), str(out), pitch_override=2, med_f0=220.0)
        assert err == ""
        assert any(lv >= 30 and "回退本地引擎" in m and "配额耗尽" in m for lv, m in logs)


class TestParallelInstPitchShift:
    def test_make_cover_runs_pitch_shift_in_parallel_with_convert(self, monkeypatch, tmp_path):
        from petcore.island import lyrics as L
        from petcore.voice import cover as cv
        from petcore.voice import cover_library as cl

        voc = tmp_path / "v.wav"
        inst = tmp_path / "i.wav"
        voc.write_bytes(b"v" * 2048)
        inst.write_bytes(b"i" * 2048)

        shift_started = threading.Event()
        convert_started = threading.Event()
        overlap_ok = {"both": False}
        mixed_inst = []

        monkeypatch.setattr(cv, "_cover_dir", lambda: str(tmp_path))
        monkeypatch.setattr(L, "download_song", lambda q, p, br=320: ("歌", "手", ""))
        monkeypatch.setattr(cv, "_separate", lambda *a, **k: (str(voc), str(inst), ""))
        monkeypatch.setattr(cv, "_estimate_auto_pitch_plan", lambda v: (10, -2, 160.0))

        def fake_convert(v, out_path, **kw):
            convert_started.set()
            if shift_started.wait(timeout=2.0):
                overlap_ok["both"] = True
            with open(out_path, "wb") as f:
                f.write(b"C" * 2048)
            return ""

        def fake_shift(inst_path, semitones, out_path, **kw):
            shift_started.set()
            convert_started.wait(timeout=2.0)
            time.sleep(0.05)
            with open(out_path, "wb") as f:
                f.write(b"S" * 2048)
            return ""

        def fake_mix(conv_p, inst_p, final_p):
            mixed_inst.append(inst_p)
            with open(final_p, "wb") as f:
                f.write(b"M" * 2048)
            return ""

        monkeypatch.setattr(cv, "_convert", fake_convert)
        monkeypatch.setattr(cv, "_pitch_shift_inst", fake_shift)
        monkeypatch.setattr(cv, "_mix", fake_mix)
        monkeypatch.setattr(cl, "clean_intermediates_in_dir", lambda *a, **k: None)
        monkeypatch.setattr(cl, "register_track", lambda *a, **k: None)

        final, name, artist, err = cv.make_cover("测试歌")
        assert err == "" and final
        assert overlap_ok["both"], "_pitch_shift_inst 未与 _convert 并行执行"
        assert mixed_inst and "inst_shifted_-2.wav" in mixed_inst[0]


class TestColabWorkerScript:
    def test_worker_defaults_and_hot_patches(self, tmp_path):
        mod = _load_worker_module()
        args = mod.parse_args(["--source", "a.wav", "--ref", "b.wav", "--output", "c.wav"])
        assert args.steps == 30
        assert abs(args.cfg - 0.58) < 1e-6
        assert args.pitch == 0
        assert mod.DEREVERB_MODEL == "dereverb_mel_band_roformer_anvuew_sdr_19.1729.ckpt"

        repo = tmp_path / "YingMusic-SVC"
        (repo / "modules" / "bigvgan").mkdir(parents=True)
        infer = repo / "my_inference.py"
        infer.write_text(
            "from Remix.auger import echo_then_reverb_save\n"
            "import torchaudio.sox_effects as sox\nx = 1\n",
            encoding="utf-8",
        )
        bv = repo / "modules" / "bigvgan" / "bigvgan.py"
        bv.write_text(
            "def _from_pretrained(\n    cls,\n    proxies: Optional[Dict],\n"
            "    resume_download: bool,\n    local_files_only: bool,\n):\n    return None\n",
            encoding="utf-8",
        )

        mod._patch_my_inference(str(repo))
        mod._patch_bigvgan(str(repo))
        inf_txt = infer.read_text(encoding="utf-8")
        assert "from Remix.auger import" not in inf_txt
        assert "import torchaudio.sox_effects" not in inf_txt
        bv_txt = bv.read_text(encoding="utf-8")
        assert "= None," in bv_txt and "= False," in bv_txt

    def test_worker_dereverb_runs_in_isolated_subprocess(self, monkeypatch, tmp_path):
        mod = _load_worker_module()
        src = tmp_path / "in.wav"
        src.write_bytes(b"A" * 2048)
        work = tmp_path / "work"
        cmds = []

        def fake_run(cmd, check=False):
            cmds.append(cmd)
            out_idx = cmd.index("--output") + 1
            os.makedirs(os.path.dirname(cmd[out_idx]), exist_ok=True)
            with open(cmd[out_idx], "wb") as f:
                f.write(b"D" * 2048)
            return subprocess.CompletedProcess(cmd, 0)

        monkeypatch.setattr(mod.subprocess, "run", fake_run)
        dry = mod._dereverb_vocal(str(src), str(work))
        assert dry.endswith("vocal_dereverb.wav")
        assert cmds and "--dereverb-only" in cmds[0]
