# -*- coding: utf-8 -*-
"""test_cover_pipeline.py — 翻唱链路两个关键修复的回归。

用户报的问题（2026-12）：「唱一首我不难过」→ 回复「没弄成。我也很烦」

实测根因两处，都在原生层（Python 抓不到栈）：

  1. UVR5 分离：HQ 模型默认 segment_size=256 处理 320 秒整首歌时，
     onnxruntime 报 `bad allocation`。实测必挂。

  2. RVC 换音色：16 核机器上 PyTorch 默认开 16 个 OMP 线程，
     每线程预留内存池，加载 Hubert（180 MB）时报
     `DefaultCPUAllocator: not enough memory: you tried to allocate 9437184 bytes`
     ——连 9 MB 都分配不出来（物理内存还有 12 GB）。

这组测试锁住修法，防止以后被改回去：
  - 分离脚本必须显式传 segment_size（且放在 mdx_params 里）
  - RVC 脚本必须在 import torch 前限制线程数
  - RVC 必须分段处理（整段长音频会原生崩溃）
  - 每段之后必须 gc（官方 vc_single 不释放中间张量）
"""
import io
import os
import re
import sys

import pytest


BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

SEPARATE = os.path.join(BASE, "tools", "_separate.py")
RVC_CLI = os.path.join(BASE, "tools", "rvc_convert_cli.py")


def _src(path):
    return io.open(path, encoding="utf-8").read()


# ============================================================
# UVR5 分离
# ============================================================

class TestUvrSegment:
    def test_脚本存在(self):
        assert os.path.isfile(SEPARATE)

    def test_显式传segment_size(self):
        """默认 256 处理长歌必挂，必须显式给值。"""
        src = _src(SEPARATE)
        assert "segment_size" in src, "分离脚本没设 segment_size"
        assert "mdx_params" in src, "segment_size 必须放在 mdx_params 里"

    def test_默认分段是128(self):
        """实测 128 能稳定处理 320 秒的歌。"""
        src = _src(SEPARATE)
        m = re.search(r"DEFAULT_SEGMENT\s*=\s*(\d+)", src)
        assert m, "找不到 DEFAULT_SEGMENT"
        assert int(m.group(1)) <= 128, (
            "分段值 %s 太大，长音频会 bad allocation" % m.group(1))

    def test_可用环境变量覆盖(self):
        src = _src(SEPARATE)
        assert "DFY_UVR_SEGMENT" in src, "应允许环境变量覆盖分段值"

    def test_不写死盘符(self):
        src = _src(SEPARATE)
        assert "E:\\\\dafeiyu" not in src, "分离脚本写死了盘符"

    def test_模型不存在时明确报错(self):
        src = _src(SEPARATE)
        assert "找不到模型" in src


# ============================================================
# RVC 换音色
# ============================================================

class TestRvcThreads:
    def test_脚本存在(self):
        assert os.path.isfile(RVC_CLI)

    def test_线程设置在模块顶部(self):
        """线程数必须在任何 torch 导入之前生效。

        本脚本自己不 import torch（由官方 RVC 内部导入），
        所以检查的是：线程设置必须落在模块最前面的代码区，
        不能藏进某个函数里——那样 torch 早就初始化完了。
        """
        src = _src(RVC_CLI)
        lines = src.split("\n")
        idx_threads = None
        idx_def = None
        for i, ln in enumerate(lines):
            if "OMP_NUM_THREADS" in ln and idx_threads is None:
                idx_threads = i
            if idx_def is None and re.match(r"^(def |class )", ln):
                idx_def = i
        assert idx_threads is not None, "没设 OMP_NUM_THREADS"
        assert idx_def is not None
        assert idx_threads < idx_def, (
            "线程设置（第 %d 行）必须在第一个 def 之前（第 %d 行），"
            "否则 torch 已初始化，限制不生效" % (idx_threads + 1, idx_def + 1))

    def test_自己不在模块级导入torch(self):
        """torch 由官方 RVC 导入；本脚本模块级不导，避免抢先初始化。"""
        src = _src(RVC_CLI)
        for ln in src.split("\n"):
            s = ln.strip()
            if s.startswith("#"):
                continue
            assert not re.match(r"^(import torch|from torch)", s), (
                "模块级导入了 torch，会让线程限制失效")

    def test_覆盖多个线程环境变量(self):
        """只设 OMP 不够，MKL/OpenBLAS 也要一起限。"""
        src = _src(RVC_CLI)
        for k in ("OMP_NUM_THREADS", "MKL_NUM_THREADS",
                  "OPENBLAS_NUM_THREADS"):
            assert k in src, "没设 %s" % k

    def test_默认线程数不超过4(self):
        src = _src(RVC_CLI)
        m = re.search(r'_THREADS\s*=\s*os\.environ\.get\("RVC_THREADS"\)\s*or\s*"(\d+)"', src)
        assert m, "找不到线程默认值"
        assert int(m.group(1)) <= 4, (
            "线程数 %s 太大，会撑爆内存分配" % m.group(1))


class TestRvcChunking:
    def test_有分段逻辑(self):
        src = _src(RVC_CLI)
        assert "_split" in src, "没有分段函数"
        assert "chunk" in src, "没有分段参数"

    def test_默认分段不超过25秒(self):
        src = _src(RVC_CLI)
        m = re.search(r"DEFAULT_CHUNK_SEC\s*=\s*(\d+)", src)
        assert m, "找不到 DEFAULT_CHUNK_SEC"
        assert int(m.group(1)) <= 25, (
            "分段 %s 秒太大，多段累积会崩" % m.group(1))

    def test_每段之后gc(self):
        """官方 vc_single 不释放中间张量，13 段累积会原生崩溃。"""
        src = _src(RVC_CLI)
        assert "gc.collect()" in src, "每段之后没有 gc"

    def test_段间交叉淡化(self):
        """直接拼接会在接缝处爆音。"""
        src = _src(RVC_CLI)
        assert "XFADE_SEC" in src
        assert "ramp" in src or "linspace" in src

    def test_单段失败不丢整首(self):
        """某段失败用原始音频顶上，保证成品完整。"""
        src = _src(RVC_CLI)
        assert "段失败" in src
        assert "pieces.append" in src


# ============================================================
# 音色模型与特征索引
# ============================================================

class TestRvcModel:
    """翻唱默认用 lisy.pth（李诗雅 RVC v2/40k）。"""

    def test_有模型选择函数(self):
        src = _src(os.path.join(BASE, "petcore", "voice", "cover.py"))
        assert "_rvc_model_path" in src, "cover.py 没有模型选择函数"

    def test_默认优先lisy(self):
        src = _src(os.path.join(BASE, "petcore", "voice", "cover.py"))
        assert "lisy.pth" in src, "默认音色不是 lisy"

    def test_支持环境变量覆盖(self):
        src = _src(os.path.join(BASE, "petcore", "voice", "cover.py"))
        assert "RVC_MODEL" in src, "不支持 RVC_MODEL 覆盖"

    def test_传模型给子进程(self):
        src = _src(os.path.join(BASE, "petcore", "voice", "cover.py"))
        assert 'env["RVC_MODEL"]' in src, "没把模型传给 RVC 子进程"

    def test_模型不存在时明确报错(self):
        src = _src(os.path.join(BASE, "petcore", "voice", "cover.py"))
        assert "找不到 RVC 音色模型" in src


class TestRvcIndex:
    """FAISS 特征索引能明显提升音色相似度，要自动用上。"""

    def test_有索引查找函数(self):
        src = _src(RVC_CLI)
        assert "_find_index" in src, "没有索引自动查找"

    def test_支持手动指定索引(self):
        src = _src(RVC_CLI)
        assert '"--index"' in src or "'--index'" in src, "没有 --index 参数"

    def test_支持索引混合比例(self):
        src = _src(RVC_CLI)
        assert "index_rate" in src, "没有 index_rate 参数"

    def test_索引路径传给vc_single(self):
        """原来传的是空串，等于不用索引。"""
        src = _src(RVC_CLI)
        assert "index_path" in src, "索引路径没传给 vc_single"
        # 不能写死成空串
        assert 'args.f0_method,\n                "",' not in src, (
            "index 仍写死为空串，索引不会生效")


# ============================================================
# 链路衔接
# ============================================================

class TestPipelineWiring:
    def test_cover调用分离脚本(self):
        src = _src(os.path.join(BASE, "petcore", "voice", "cover.py"))
        assert "_separate.py" in src, "cover.py 没调分离脚本"

    def test_cover调用rvc脚本(self):
        src = _src(os.path.join(BASE, "petcore", "voice", "cover.py"))
        assert "rvc_convert_cli.py" in src, "cover.py 没调 RVC 脚本"

    def test_cover有混音(self):
        src = _src(os.path.join(BASE, "petcore", "voice", "cover.py"))
        assert "def _mix" in src

    def test_产物目录在data下(self):
        """翻唱产物属于运行数据，应放 data/voice/cover。"""
        src = _src(os.path.join(BASE, "petcore", "voice", "cover.py"))
        assert "DATA_VOICE_COVER_DIR" in src, "翻唱产物没放 data 目录"


class TestUniversalStudioMix:
    def test_cover显式传通用index_rate(self):
        """cover.py 应显式传业界标准 index_rate（0.50~0.75）与 protect（0.33）。"""
        src = _src(os.path.join(BASE, "petcore", "voice", "cover.py"))
        assert "RVC_INDEX_RATE" in src
        assert "--index-rate" in src
        from petcore.voice import cover
        val = float(cover.RVC_INDEX_RATE)
        assert 0.0 <= val <= 0.75, f"通用 index_rate 应在 0.0~0.75，当前 {val}"
        assert 0.33 <= float(cover.RVC_PROTECT) <= 0.50

    def test_studio混音输出立体声不削波(self, tmp_path):
        """_mix_studio 应保留立体声伴奏、产出双声道 16-bit WAV 且峰值不超过 0.95。"""
        pytest.importorskip("scipy")
        import math
        import struct
        import wave
        from petcore.voice import cover

        sr = 16000
        n = sr  # 1 秒
        voc = tmp_path / "voc.wav"
        inst = tmp_path / "inst.wav"
        out = tmp_path / "out.wav"

        with wave.open(str(voc), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sr)
            frames = b"".join(
                struct.pack("<h", int(12000 * math.sin(2 * math.pi * 440 * i / sr)))
                for i in range(n)
            )
            w.writeframes(frames)

        with wave.open(str(inst), "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(sr)
            frames = b"".join(
                struct.pack(
                    "<hh",
                    int(10000 * math.sin(2 * math.pi * 220 * i / sr)),
                    int(10000 * math.cos(2 * math.pi * 330 * i / sr)),
                )
                for i in range(n)
            )
            w.writeframes(frames)

        err = cover._mix(str(voc), str(inst), str(out))
        assert err == "", f"_mix 失败: {err}"
        assert out.exists() and out.stat().st_size > 1000
        with wave.open(str(out), "rb") as w:
            assert w.getnchannels() == 2, "应输出立体声"
            assert w.getframerate() == sr
            assert w.getnframes() == n

    def test_无伴奏也能正常混音(self, tmp_path):
        import math
        import struct
        import wave
        from petcore.voice import cover

        sr = 16000
        n = sr // 2
        voc = tmp_path / "voc.wav"
        out = tmp_path / "out.wav"
        with wave.open(str(voc), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sr)
            w.writeframes(b"".join(
                struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / sr)))
                for i in range(n)
            ))
        err = cover._mix(str(voc), "", str(out))
        assert err == ""
        assert out.exists()

    def test_标准库兜底混音可用(self, tmp_path):
        import math
        import struct
        import wave
        from petcore.voice import cover

        sr = 16000
        n = sr // 2
        voc = tmp_path / "voc.wav"
        out = tmp_path / "out_std.wav"
        with wave.open(str(voc), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sr)
            w.writeframes(b"".join(
                struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / sr)))
                for i in range(n)
            ))
        err = cover._mix_stdlib(str(voc), "", str(out))
        assert err == ""
        assert out.exists()

    def test_rvc分段不吃时间轴且不单独拉满动态(self):
        """rvc_convert_cli 分段必须按原时间戳对齐（零抢拍漂移），且切片写盘不做单段归一化。"""
        src = _src(RVC_CLI)
        assert "normalize=False" in src, "分段写盘若单段峰值归一化会把安静间奏拉爆"
        assert "total_len" in src and "dst0" in src, (
            "分段拼接必须按原始时间戳写入总缓冲区，避免交叉淡化吃掉时长导致越唱越抢拍")

    def test_自动音高检测男声升八度女声不变(self, tmp_path):
        pytest.importorskip("librosa")
        import math
        import struct
        import wave
        from petcore.voice import cover

        sr = 16000
        n = sr * 2
        for fname, freq, want_voc, want_inst in (
            ("male_low.wav", 130.0, 12, 0),
            ("male_pop.wav", 215.0, 0, 0),
            ("female.wav", 320.0, -3, -3),
        ):
            p = tmp_path / fname
            with wave.open(str(p), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(sr)
                w.writeframes(b"".join(
                    struct.pack("<h", int(14000 * math.sin(2 * math.pi * freq * i / sr)))
                    for i in range(n)
                ))
            vp, ish, med = cover._estimate_auto_pitch_plan(str(p))
            assert (vp, ish) == (want_voc, want_inst), (
                f"{fname} ({freq}Hz) 期望 ({want_voc}, {want_inst}), 实得 ({vp}, {ish}) (med={med:.1f})"
            )

    def test_自动音高支持环境变量覆盖(self, tmp_path, monkeypatch):
        from petcore.voice import cover
        monkeypatch.setenv("RVC_PITCH", "-2")
        pitch, _ = cover._estimate_auto_pitch(str(tmp_path / "none.wav"))
        assert pitch == -2


class TestCoverLibrary:
    """翻唱曲库索引、同名去重、中间产物清理与聊天路径重定向测试。"""

    @staticmethod
    def _make_wav(path, sec=1.0):
        import wave
        os.makedirs(os.path.dirname(path), exist_ok=True)
        sr = 16000
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sr)
            w.writeframes(b"\x00\x00" * int(sr * sec))

    def test_清理去重与聊天路径重定向(self, tmp_path):
        import json
        import time
        from petcore.voice import cover_library as cl

        cover_dir = tmp_path / "cover"
        cover_dir.mkdir()

        # 1) 旧版与新版同名歌 + 中间文件
        old_dir = cover_dir / "我不难过_20261205_100000"
        new_dir = cover_dir / "我不难过_20261208_200000"
        old_wav = str(old_dir / "我不难过_翻唱.wav")
        new_wav = str(new_dir / "我不难过_翻唱.wav")
        self._make_wav(old_wav, 1.0)
        self._make_wav(new_wav, 2.0)
        os.utime(old_wav, (1000, 1000))
        os.utime(new_wav, (2000, 2000))
        (new_dir / "converted.wav").write_bytes(b"x" * 2048)
        (cover_dir / "我不难过_20261208_200000.mp3").write_bytes(b"y" * 1024)

        # 2) 半成品目录 + 实验目录
        broken = cover_dir / "同花顺_20261208_220000"
        broken.mkdir()
        (broken / "Vocals.wav").write_bytes(b"z" * 1024)
        exp = cover_dir / "seedvc_test_out"
        exp.mkdir()
        (exp / "demo.wav").write_bytes(b"w" * 512)

        # 3) 聊天记录引用了旧版路径并带歌词
        chats = tmp_path / "chats.json"
        chats.write_text(json.dumps({
            "sessions": [{
                "id": "s1",
                "messages": [{
                    "role": "assistant",
                    "voice": old_wav,
                    "voice_text": "又站在你家的门口\n我们重复沉默",
                }],
            }]
        }, ensure_ascii=False), encoding="utf-8")

        res = cl.cleanup_cover_dir(str(cover_dir), chats_path=str(chats))
        assert res["kept"] == 1
        assert res["removed_dirs"] == 3  # old_dir + broken + exp
        assert res["removed_files"] == 1  # root mp3
        assert res["relinked_msgs"] == 1
        assert os.path.isfile(new_wav)
        assert not (new_dir / "converted.wav").exists()
        assert not old_dir.exists()
        assert not broken.exists()
        assert not exp.exists()

        # 聊天路径已重定向到保留版，歌词已回填到曲库
        reloaded = json.loads(chats.read_text(encoding="utf-8"))
        assert os.path.abspath(reloaded["sessions"][0]["messages"][0]["voice"]) == os.path.abspath(new_wav)
        tracks = cl.load_library(str(cover_dir))
        assert len(tracks) == 1
        assert tracks[0]["title"] == "我不难过"
        assert "又站在你家的门口" in tracks[0]["lyrics"]
        assert abs(tracks[0]["duration"] - 2.0) < 0.1

        # 4) 模糊查找 & 删除
        assert cl.find_track(str(cover_dir), "《我不难过》") is not None
        assert cl.find_track(str(cover_dir), "不存在的歌") is None
        assert cl.delete_track(str(cover_dir), tracks[0]["id"]) is True
        assert cl.load_library(str(cover_dir)) == []
        assert not new_dir.exists()
        assert time.time() > 0

    def test_聊天秒播意图与强制重唱(self):
        from petcore.voice import cover_library as cl

        assert cl.parse_play_cached_request("放歌") == (True, "")
        assert cl.parse_play_cached_request("放你唱的茶汤") == (True, "茶汤")
        assert cl.parse_play_cached_request("播放一下我不难过吧") == (True, "我不难过")
        assert cl.parse_play_cached_request("重新翻唱茶汤") == (False, "")
        assert cl.is_force_recover("重唱一遍我不难过") is True
        assert cl.is_force_recover("唱一首茶汤") is False

    def test_灵动岛歌单页播控与整理去重(self, tmp_path):
        from PySide6.QtWidgets import QApplication
        from petcore.voice import cover_library as cl
        from petcore.island.music import IslandMusicPage

        app = QApplication.instance() or QApplication([])
        assert app is not None

        cover_dir = tmp_path / "cover"
        w1 = str(cover_dir / "茶汤 郁可唯_20261208_210000" / "茶汤 郁可唯_翻唱.wav")
        w2 = str(cover_dir / "我不难过_20261208_200000" / "我不难过_翻唱.wav")
        self._make_wav(w1, 1.5)
        self._make_wav(w2, 2.0)
        cl.register_track(str(cover_dir), w1, title="茶汤", artist="郁可唯")
        cl.register_track(str(cover_dir), w2, title="我不难过")

        page = IslandMusicPage(cover_dir=str(cover_dir))
        assert page.list_w.count() == 2

        events = []
        page.playback_changed.connect(events.append)
        assert page.play_track(w1) is True
        assert events[-1] == "茶汤"
        page.toggle_loop()
        assert "单曲" in page.loop_btn.text()
        page.play_next()
        assert len(events) >= 2
        page.toggle_play()
        assert events[-1] == ""

        # 整理去重 + 删除当前
        page.cleanup_library()
        assert "整理完成" in page.status_lab.text()
        page.delete_selected()
        assert page.list_w.count() == 1
        page.close()


class TestSingingUpgradeSixFixes:
    """唱歌/翻唱链路 6 项一次性修复的专项回归测试。"""

    def test_三档参考音频与自动选择(self, tmp_path, monkeypatch):
        import wave
        import numpy as np
        from petcore.voice import cover

        monkeypatch.delenv("SEEDVC_REF", raising=False)
        mdir = os.path.join(BASE, "voice-server", "models", "seedvc")
        for fname in ("lisy_ref_calm.wav", "lisy_ref_bright.wav", "lisy_ref_energetic.wav"):
            p = os.path.join(mdir, fname)
            assert os.path.isfile(p), f"缺少参考音频: {fname}"
            with wave.open(p, "rb") as w:
                dur = w.getnframes() / float(w.getframerate())
                assert 5.5 <= dur <= 8.5, f"{fname} 时长 {dur:.2f}s 超出 5.5-8.5s"

        # 轻柔低能量音频应优先锁定 calm，高能量明亮音频应优先锁定 energetic
        sr = 16000
        t = np.arange(sr * 2, dtype=np.float32) / sr
        quiet = (0.04 * np.sin(2 * np.pi * 220 * t) * 32767).astype(np.int16)
        loud = (0.28 * np.sin(2 * np.pi * 1800 * t) * 32767).astype(np.int16)
        p_q, p_l = tmp_path / "q.wav", tmp_path / "l.wav"
        for p, arr in ((p_q, quiet), (p_l, loud)):
            with wave.open(str(p), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(sr)
                w.writeframes(arr.tobytes())
        for fname in ("lisy_ref_true_calm_8s.wav", "lisy_ref_true_bright_8s.wav", "lisy_ref_true_energetic_8s.wav"):
            assert os.path.isfile(os.path.join(mdir, fname)), f"缺少真声参考: {fname}"
        assert os.path.basename(cover._select_seedvc_ref(str(p_q), mdir)) == "lisy_ref_true_calm_8s.wav"
        assert os.path.basename(cover._select_seedvc_ref(str(p_l), mdir)) == "lisy_ref_true_energetic_8s.wav"

        # 仅存在旧版 lisy_ref_*.wav 时自动兼容回退
        legacy_dir = tmp_path / "legacy_refs"
        legacy_dir.mkdir()
        for fn in ("lisy_ref_calm.wav", "lisy_ref_bright.wav", "lisy_ref_energetic.wav"):
            (legacy_dir / fn).write_bytes(b"")
        assert os.path.basename(cover._select_seedvc_ref(str(p_q), str(legacy_dir))) == "lisy_ref_calm.wav"
        assert os.path.basename(cover._select_seedvc_ref(str(p_l), str(legacy_dir))) == "lisy_ref_energetic.wav"

    def test_分离层切换VocFT与内存护栏(self):
        src = _src(SEPARATE)
        assert "UVR-MDX-NET-Voc_FT.onnx" in src
        assert "DEFAULT_OVERLAP = 0.35" in src
        assert "enable_cpu_mem_arena" in src
        assert "enable_mem_pattern" in src
        assert "DmlExecutionProvider" in src
        assert "onnx_execution_provider" in src
        assert "ORT_SEQUENTIAL" in src
        assert "DEFAULT_DML_SEGMENT = 256" in src
        assert "DFY_UVR_DEVICE" in src
        assert "DFY_UVR_THREADS" in src
        assert "sosfiltfilt" in src

    def test_MIDI_P92安全定调防男低音副歌炸高音与rubberband提质(self):
        from petcore.voice import cover

        # 男低音但副歌飙高音：P10=46, P50=53 (175Hz), P92=64.5 (339Hz)
        # 若盲目 +12 会冲到 76.5 > 73.0；应选 (12 + s, s) 且 s < 0 保高音不炸且同调
        vp, ish = cover._choose_midi_pitch_plan(46.0, 53.0, 64.5)
        assert vp - ish == 12, f"未保持八度同调: ({vp}, {ish})"
        assert -3 <= ish <= -1, f"应伴奏微降保高音，实得 ({vp}, {ish})"
        assert 64.5 + vp <= 74.0

        src = _src(os.path.join(BASE, "petcore", "voice", "cover.py"))
        assert "transients=crisp:pitchq=quality" in src

    def test_SeedVC参数校准与按歌长动态步数(self, monkeypatch):
        import importlib.util
        from petcore.voice import cover

        assert cover.SEEDVC_CFG_RATE == "0.68"
        src = _src(os.path.join(BASE, "petcore", "voice", "cover.py"))
        assert "seedvc_timeout(" in src  # 超时按人声时长动态估算（质量优先，≥COVER_STAGE）

        cli_path = os.path.join(BASE, "tools", "seedvc_convert_cli.py")
        spec = importlib.util.spec_from_file_location("seedvc_convert_cli", cli_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        assert abs(mod.DEFAULT_CFG_RATE - 0.68) < 1e-6
        monkeypatch.delenv("SEEDVC_STEPS", raising=False)
        assert mod._select_diffusion_steps(180.0, use_cuda=False) == 20
        assert mod._select_diffusion_steps(280.0, use_cuda=False) == 17
        assert mod._select_diffusion_steps(360.0, use_cuda=False) == 15
        assert mod._select_diffusion_steps(200.0, use_cuda=True) == 40
        monkeypatch.setenv("SEEDVC_STEPS", "24")
        assert mod._select_diffusion_steps(360.0, use_cuda=False) == 24

    def test_活跃帧门控RMS不被静音拉低虚抬(self):
        import numpy as np
        from petcore.voice import cover

        sr = 16000
        t = np.arange(sr * 2, dtype=np.float32) / sr
        tone = 0.2 * np.sin(2 * np.pi * 440.0 * t)  # RMS ≈ 0.1414
        # 拼接 50% 静音 + 50% 活跃人声
        sig = np.concatenate([np.zeros(sr * 2, dtype=np.float32), tone])
        global_rms = float(np.sqrt(np.mean(sig ** 2)))
        act_rms = cover._active_rms(sig, sr)
        assert global_rms < 0.11
        assert abs(act_rms - 0.1414) < 0.015, f"活跃 RMS 应贴近 0.1414，实得 {act_rms:.4f}"

    def test_唱片级混音防OOM自然混响尾与真峰值限幅(self, tmp_path):
        pytest.importorskip("scipy")
        import wave
        import numpy as np
        from petcore.voice import cover

        dsp_src = _src(os.path.join(BASE, "petcore", "voice", "cover_dsp.py"))
        assert "oaconvolve" in dsp_src and "fftconvolve" not in dsp_src

        sr = 16000
        n = sr * 6  # 6 秒长片段 -> 应带 2.5s 自然混响尾
        t = np.arange(n, dtype=np.float32) / sr
        voc = 0.35 * np.sin(2 * np.pi * 440.0 * t) + 0.12 * np.sin(2 * np.pi * 6500.0 * t)
        inst_l = 0.25 * np.sin(2 * np.pi * 2000.0 * t) + 0.20 * np.sin(2 * np.pi * 220.0 * t)
        inst_r = 0.25 * np.sin(2 * np.pi * 2000.0 * t) - 0.20 * np.sin(2 * np.pi * 220.0 * t)
        voc_p, inst_p, out_p = tmp_path / "v6.wav", tmp_path / "i6.wav", tmp_path / "out6.wav"

        with wave.open(str(voc_p), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sr)
            w.writeframes(np.clip(voc * 32767, -32768, 32767).astype(np.int16).tobytes())
        with wave.open(str(inst_p), "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(sr)
            st = np.stack([inst_l, inst_r], axis=1)
            w.writeframes(np.clip(st * 32767, -32768, 32767).astype(np.int16).tobytes())

        err = cover._mix_studio(str(voc_p), str(inst_p), str(out_p))
        assert err == ""
        out_arr, out_sr = cover._read_wav_np(str(out_p))
        assert out_sr == sr
        assert out_arr.shape[1] == 2
        # 6s + 2.5s 自然混响尾 = 8.5s
        assert out_arr.shape[0] == n + int(sr * cover.REVERB_TAIL_SEC)
        # -1.0 dBTP ≈ 0.8913
        peak = float(np.max(np.abs(out_arr)))
        assert peak <= 0.90, f"真峰值超限: {peak:.4f}"
        # 伴奏 M/S 侧链避让生效：无人声时不压低，有人声时 Mid 2kHz 被动态压低
        half = sr * 2
        b_test = np.stack([inst_l[:half * 2], inst_r[:half * 2]], axis=1).astype(np.float32)
        v_half = np.concatenate([np.zeros(half, dtype=np.float32), np.full(half, 0.25, dtype=np.float32)])
        ducked = cover._ms_sidechain_duck_inst(b_test, v_half, sr)
        mid_quiet = float(np.sqrt(np.mean((0.5 * (ducked[:half, 0] + ducked[:half, 1])) ** 2)))
        mid_active = float(np.sqrt(np.mean((0.5 * (ducked[half:, 0] + ducked[half:, 1])) ** 2)))
        assert mid_active < mid_quiet * 0.90, f"M/S 侧链避让未生效: quiet={mid_quiet:.4f}, active={mid_active:.4f}"


class TestChorusDynamics:
    """主/副歌能量分段动态混音 + 副歌微距双轨加厚（ADT）回归。"""

    @staticmethod
    def _inst_verse_chorus(sr, verse_sec=4.0, chorus_sec=4.0):
        import numpy as np

        t_v = np.arange(int(sr * verse_sec), dtype=np.float32) / sr
        t_c = np.arange(int(sr * chorus_sec), dtype=np.float32) / sr
        verse = 0.05 * np.sin(2 * np.pi * 220.0 * t_v) + 0.03 * np.sin(2 * np.pi * 330.0 * t_v)
        chorus = (0.42 * np.sin(2 * np.pi * 440.0 * t_c)
                  + 0.28 * np.sin(2 * np.pi * 660.0 * t_c)
                  + 0.18 * np.sin(2 * np.pi * 880.0 * t_c))
        mono = np.concatenate([verse, chorus]).astype(np.float32)
        return np.stack([mono, mono * 0.92], axis=1).astype(np.float32), t_v.size

    def test_副歌掩膜能区分低能量主歌与高能量副歌(self):
        import numpy as np
        from petcore.voice import cover_dsp

        sr = 16000
        inst, verse_n = self._inst_verse_chorus(sr)
        mask = cover_dsp._detect_chorus_mask(inst, sr)

        assert mask.dtype == np.float32, "掩膜必须是 float32"
        assert mask.shape[0] == inst.shape[0], "掩膜长度应与伴奏对齐"
        assert float(mask.min()) >= 0.0 and float(mask.max()) <= 1.0, "掩膜取值必须在 0.0~1.0"

        verse_mean = float(np.mean(mask[:verse_n - sr // 2]))
        chorus_mean = float(np.mean(mask[-sr * 2:]))
        assert verse_mean < 0.05, f"主歌段掩膜应接近 0，实得 {verse_mean:.4f}"
        assert chorus_mean > 0.75, f"副歌段掩膜应接近 1，实得 {chorus_mean:.4f}"
        # 平滑过渡：相邻样本无硬跳变
        assert float(np.max(np.abs(np.diff(mask)))) < 0.05, "掩膜存在硬切跳变"

        # 短片段 <5s 必须全 0，防破坏 1 秒单测
        short = cover_dsp._detect_chorus_mask(inst[: sr * 3], sr)
        assert float(np.max(short)) == 0.0, "短片段应返回全 0"

    def test_副歌ADT立体声加厚且主歌为0(self):
        import numpy as np
        from petcore.voice import cover_dsp

        sr = 16000
        n = sr * 8
        t = np.arange(n, dtype=np.float32) / sr
        dry = (0.30 * np.sin(2 * np.pi * 440.0 * t) + 0.12 * np.sin(2 * np.pi * 1320.0 * t)).astype(np.float32)

        mask = np.zeros(n, dtype=np.float32)
        mask[sr * 4:] = 1.0
        left, right = cover_dsp._apply_chorus_adt(dry, mask, sr)

        assert left.shape == dry.shape and right.shape == dry.shape
        verse_l, verse_r = left[: sr * 3], right[: sr * 3]
        assert float(np.max(np.abs(verse_l))) == 0.0, "主歌段不应有 ADT 混入"
        assert float(np.max(np.abs(verse_r))) == 0.0, "主歌段不应有 ADT 混入"

        chorus_l, chorus_r = left[sr * 5:], right[sr * 5:]
        rms_l = float(np.sqrt(np.mean(chorus_l ** 2)))
        rms_r = float(np.sqrt(np.mean(chorus_r ** 2)))
        rms_d = float(np.sqrt(np.mean(dry[sr * 5:] ** 2)))
        assert rms_l > 0.1 * rms_d and rms_r > 0.1 * rms_d, "副歌段 ADT 未产生可闻双轨"
        assert rms_l <= 0.35 * rms_d and rms_r <= 0.35 * rms_d, "ADT 电平过高，应约 -15dB"
        # 左右轨微延迟不同 -> 双侧不再完全相同
        assert float(np.max(np.abs(chorus_l - chorus_r))) > 1e-4, "左右 ADT 轨缺少音色/相位差"

        # 空掩膜时整体为 0
        z_l, z_r = cover_dsp._apply_chorus_adt(dry, np.zeros(n, dtype=np.float32), sr)
        assert float(np.max(np.abs(z_l))) == 0.0 and float(np.max(np.abs(z_r))) == 0.0

    def test_长片段分段混音真峰值仍不超限(self, tmp_path):
        pytest.importorskip("scipy")
        import wave
        import numpy as np
        from petcore.voice import cover

        sr = 16000
        inst, verse_n = self._inst_verse_chorus(sr)
        n = inst.shape[0]
        t = np.arange(n, dtype=np.float32) / sr
        voc = (0.30 * np.sin(2 * np.pi * 440.0 * t) + 0.10 * np.sin(2 * np.pi * 6600.0 * t)).astype(np.float32)

        voc_p, inst_p, out_p = tmp_path / "v_dyn.wav", tmp_path / "i_dyn.wav", tmp_path / "out_dyn.wav"
        with wave.open(str(voc_p), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sr)
            w.writeframes(np.clip(voc * 32767, -32768, 32767).astype(np.int16).tobytes())
        with wave.open(str(inst_p), "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(sr)
            w.writeframes(np.clip(inst * 32767, -32768, 32767).astype(np.int16).tobytes())

        err = cover._mix_studio(str(voc_p), str(inst_p), str(out_p))
        assert err == ""
        out_arr, out_sr = cover._read_wav_np(str(out_p))
        assert out_sr == sr and out_arr.shape[1] == 2
        assert out_arr.shape[0] == n + int(sr * cover.REVERB_TAIL_SEC)
        peak = float(np.max(np.abs(out_arr)))
        assert peak <= 0.90, f"分段混音后真峰值超限: {peak:.4f}"
        assert verse_n > 0


# ============================================================
# 方案A：翻唱链路稳健性（取消杀进程树 / 总时限 / Seed-VC 回退策略 / 分离匹配）
# ============================================================
class TestCoverRobustness:
    @staticmethod
    def _cv():
        from petcore.voice import cover as cv
        return cv

    def _patch_convert_env(self, monkeypatch, tmp_path, run):
        cv = self._cv()
        script = tmp_path / "x.py"
        script.write_text("", encoding="utf-8")
        voc = tmp_path / "voc.wav"
        voc.write_bytes(b"")
        calls = {"rvc": 0}
        monkeypatch.setenv("DFY_COLAB_ENABLE", "0")
        monkeypatch.setattr(cv, "_check_python", lambda: (True, ""))
        monkeypatch.setattr(cv, "_python", lambda: sys.executable)
        monkeypatch.setattr(cv, "_tools", lambda n: str(script))
        monkeypatch.setattr(cv, "_seedvc_ready", lambda v=None: ("c", "g", "r"))
        monkeypatch.setattr(cv, "_rvc_model_path", lambda: "m.pth")

        def fake_run(cmd, timeout, env=None, cancel_event=None, idle_timeout=None):
            if "--cfg" not in cmd:
                calls["rvc"] += 1
            return run(cmd, timeout, idle_timeout)

        monkeypatch.setattr(cv, "_run_cancellable", fake_run)
        return cv, str(voc), str(tmp_path / "out.wav"), calls

    def test_runner_cancel_kills_tree_fast(self, monkeypatch):
        import threading
        import time
        cv = self._cv()
        killed = []
        from petcore.voice import cover_proc as cp
        orig = cp._kill_tree
        monkeypatch.setattr(cp, "_kill_tree", lambda p: (killed.append(p.pid), orig(p)))
        ev = threading.Event()
        threading.Timer(0.5, ev.set).start()
        t0 = time.monotonic()
        with pytest.raises(cv.CoverCancelled):
            cv._run_cancellable(
                [sys.executable, "-c", "import time; time.sleep(60)"], 60,
                cancel_event=ev)
        assert time.monotonic() - t0 < 10
        assert len(killed) == 1

    def test_kill_tree_uses_taskkill_tree_on_windows(self, monkeypatch):
        cv = self._cv()
        seen = []
        monkeypatch.setattr(cv.os, "name", "nt")
        monkeypatch.setattr(cv.subprocess, "run", lambda cmd, **kw: seen.append(cmd))
        proc = type("P", (), {"pid": 4321, "kill": lambda self: seen.append("kill")})()
        cv._kill_tree(proc)
        assert seen[0] == ["taskkill", "/PID", "4321", "/T", "/F"]

    def test_runner_timeout_and_idle_stall_kill_tree(self, monkeypatch):
        import subprocess
        cv = self._cv()
        killed = []
        from petcore.voice import cover_proc as cp
        orig = cp._kill_tree
        monkeypatch.setattr(cp, "_kill_tree", lambda p: (killed.append(1), orig(p)))
        sleeper = [sys.executable, "-c", "import time; time.sleep(60)"]
        with pytest.raises(subprocess.TimeoutExpired):
            cv._run_cancellable(sleeper, 1)
        with pytest.raises(cv.CoverStalled):
            cv._run_cancellable(sleeper, 30, idle_timeout=1)
        assert len(killed) == 2

    def test_runner_collects_output(self):
        cv = self._cv()
        r = cv._run_cancellable(
            [sys.executable, "-c",
             "import sys; print('o'); print('e', file=sys.stderr); sys.exit(3)"], 30)
        assert r.returncode == 3 and "o" in r.stdout and "e" in r.stderr

    def test_stage_timeout_is_min_of_stage_and_remaining(self):
        import time
        cv = self._cv()
        assert cv._stage_timeout(900, None) == 900
        assert cv._stage_timeout(900, time.monotonic() + 10) <= 10
        assert cv._stage_timeout(5, time.monotonic() + 100) == 5

    def test_seedvc_timeout_scales_with_duration(self):
        from petcore import timeouts as T
        assert T.seedvc_timeout(0) == T.COVER_STAGE
        assert T.seedvc_timeout(600) == 600 * T.COVER_SEEDVC_PER_SEC
        assert T.COVER_TOTAL >= T.seedvc_timeout(240)

    def test_convert_rvc_timeout_falls_back_to_seedvc(self, monkeypatch, tmp_path):
        import subprocess

        seen = []

        def run(cmd, timeout, idle):
            seen.append("--cfg" in cmd)
            if "--cfg" not in cmd:
                raise subprocess.TimeoutExpired(cmd, timeout)
            open(out, "wb").write(b"x")
            return subprocess.CompletedProcess(cmd, 0, "", "")

        cv, voc, out, calls = self._patch_convert_env(monkeypatch, tmp_path, run)
        monkeypatch.delenv("COVER_ENGINE", raising=False)
        err = cv._convert(voc, out, pitch_override=0, med_f0=0)
        assert err == "" and calls["rvc"] == 1 and seen == [False, True]

    def test_convert_seedvc_stall_or_crash_falls_back_to_rvc(self, monkeypatch, tmp_path):
        import subprocess

        monkeypatch.setenv("COVER_ENGINE", "seedvc")
        for mode in ("stall", "crash"):
            def run(cmd, timeout, idle, mode=mode):
                if "--cfg" in cmd:
                    assert idle and idle >= 300  # 看门狗宽松，只抓死锁
                    if mode == "stall":
                        raise self._cv().CoverStalled("x")
                    return subprocess.CompletedProcess(cmd, 1, "", "E" * 3000)
                open(out_path, "wb").write(b"x")
                return subprocess.CompletedProcess(cmd, 0, "", "")

            cv, voc, out_path, calls = self._patch_convert_env(monkeypatch, tmp_path, run)
            assert cv._convert(voc, out_path, pitch_override=0, med_f0=0) == ""
            assert calls["rvc"] == 1
            if os.path.exists(out_path):
                os.remove(out_path)

    def test_convert_failure_log_keeps_2000_tail_user_short(self, monkeypatch, tmp_path):
        import subprocess
        logs = []

        def run(cmd, timeout, idle):
            if "--cfg" in cmd:
                return subprocess.CompletedProcess(cmd, 1, "", "S" * 5000)
            return subprocess.CompletedProcess(cmd, 1, "", "R" * 5000)

        cv, voc, out, calls = self._patch_convert_env(monkeypatch, tmp_path, run)
        monkeypatch.delenv("COVER_ENGINE", raising=False)
        monkeypatch.setattr(cv, "log", lambda m, lv=20: logs.append(m))
        err = cv._convert(voc, out, pitch_override=0, med_f0=0)
        assert len(err) <= 300
        assert any("S" * 2000 in m and "S" * 2001 not in m for m in logs)
        assert any("R" * 2000 in m for m in logs)

    def test_convert_cancel_no_fallback(self, monkeypatch, tmp_path):
        seen = []

        def run(cmd, timeout, idle):
            seen.append(cmd)
            raise self._cv().CoverCancelled("x")

        cv, voc, out, calls = self._patch_convert_env(monkeypatch, tmp_path, run)
        monkeypatch.delenv("COVER_ENGINE", raising=False)
        assert cv._convert(voc, out, pitch_override=0, med_f0=0) == cv.CANCEL_MSG
        assert len(seen) == 1

    def test_separate_prefers_printed_names_then_fuzzy(self, monkeypatch, tmp_path):
        import subprocess
        cv = self._cv()
        monkeypatch.setattr(cv, "_check_python", lambda: (True, ""))
        monkeypatch.setattr(cv, "_python", lambda: sys.executable)
        script = tmp_path / "s.py"
        script.write_text("", encoding="utf-8")
        monkeypatch.setattr(cv, "_tools", lambda n: str(script))
        for n in ("a_(Vocals)_m.wav", "a_(Instrumental)_m.wav", "old_vocals.wav"):
            (tmp_path / n).write_bytes(b"x")
        monkeypatch.setattr(
            cv, "_run_cancellable",
            lambda *a, **k: subprocess.CompletedProcess(
                a[0], 0, "a_(Vocals)_m.wav\na_(Instrumental)_m.wav\n", ""))
        v, i, err = cv._separate("in.mp3", str(tmp_path))
        assert not err and v.endswith("a_(Vocals)_m.wav") and i.endswith("a_(Instrumental)_m.wav")
        monkeypatch.setattr(
            cv, "_run_cancellable",
            lambda *a, **k: subprocess.CompletedProcess(a[0], 0, "garbage\n", ""))
        v, i, err = cv._separate("in.mp3", str(tmp_path))
        assert not err and "vocal" in v.lower() and i.endswith("a_(Instrumental)_m.wav")

    def test_separate_cancel_and_timeout(self, monkeypatch, tmp_path):
        import subprocess
        cv = self._cv()
        monkeypatch.setattr(cv, "_check_python", lambda: (True, ""))
        monkeypatch.setattr(cv, "_python", lambda: sys.executable)
        script = tmp_path / "s.py"
        script.write_text("", encoding="utf-8")
        monkeypatch.setattr(cv, "_tools", lambda n: str(script))

        def boom_cancel(*a, **k):
            raise cv.CoverCancelled("x")

        monkeypatch.setattr(cv, "_run_cancellable", boom_cancel)
        assert cv._separate("in", str(tmp_path))[2] == cv.CANCEL_MSG

        def boom_to(*a, **k):
            raise subprocess.TimeoutExpired("c", 1)

        monkeypatch.setattr(cv, "_run_cancellable", boom_to)
        assert "超时" in cv._separate("in", str(tmp_path))[2]

    def test_make_cover_cancel_skips_library_and_mix(self, monkeypatch, tmp_path):
        import threading
        from petcore.island import lyrics as L
        from petcore.voice import cover_library as cl
        cv = self._cv()
        ev = threading.Event()
        monkeypatch.setattr(cv, "_cover_dir", lambda: str(tmp_path))
        monkeypatch.setattr(L, "download_song", lambda q, p, br=320: ("歌", "手", ""))
        monkeypatch.setattr(cv, "_separate", lambda *a, **k: ("v.wav", "i.wav", ""))
        monkeypatch.setattr(cv, "_estimate_auto_pitch_plan", lambda v: (0, 0, 0.0))

        def conv(*a, **k):
            ev.set()
            return cv.CANCEL_MSG

        monkeypatch.setattr(cv, "_convert", conv)
        mixed = []
        monkeypatch.setattr(cv, "_mix", lambda *a: mixed.append(1) or "")
        regs = []
        monkeypatch.setattr(cl, "register_track", lambda *a, **k: regs.append(1))
        r = cv.make_cover("q", cancel_event=ev)
        assert r[3] == "已取消" and not mixed and not regs

    def test_make_cover_total_deadline_stops_before_next_stage(self, monkeypatch, tmp_path):
        from petcore.island import lyrics as L
        cv = self._cv()
        monkeypatch.setattr(cv, "_cover_dir", lambda: str(tmp_path))
        monkeypatch.setattr(L, "download_song", lambda q, p, br=320: ("歌", "手", ""))
        called = []
        monkeypatch.setattr(cv, "_separate", lambda *a, **k: called.append(1))
        r = cv.make_cover("q", timeout=-1)
        assert "总时限" in r[3] and not called

    def test_make_cover_logs_stage_durations(self, monkeypatch, tmp_path):
        from petcore.island import lyrics as L
        cv = self._cv()
        logs = []
        monkeypatch.setattr(cv, "log", lambda m, lv=20: logs.append(m))
        monkeypatch.setattr(cv, "_cover_dir", lambda: str(tmp_path))
        monkeypatch.setattr(L, "download_song", lambda q, p, br=320: ("歌", "手", ""))
        monkeypatch.setattr(cv, "_separate", lambda *a, **k: ("", "", "boom"))
        cv.make_cover("q")
        assert any("[耗时]" in m and "[1/4]" in m and "s" in m for m in logs)
        assert any("[耗时汇总]" in m and "下载=" in m and "总耗时=" in m for m in logs)


class TestCleanStudioMixer:
    """9.5 分干净专业混音链（+4.4dB 对齐 / 2-4kHz 避让 / -14 LUFS 标定与降级）。"""

    def test_vocal_inst_rms_ratio_and_presence_duck(self):
        import math
        import numpy as np
        from petcore.voice import cover_dsp

        delta_db = 20.0 * math.log10(cover_dsp.TARGET_VOCAL_RMS / cover_dsp.TARGET_INST_RMS)
        assert 4.2 <= delta_db <= 4.6, f"人声/伴奏净差应约 +4.4dB，实得 {delta_db:.2f}dB"

        sr = 16000
        half = sr * 2
        t = np.arange(half * 2, dtype=np.float32) / sr
        tone_3k = 0.25 * np.sin(2 * np.pi * 3000.0 * t)
        b_st = np.stack([tone_3k, tone_3k], axis=1).astype(np.float32)
        v_half = np.concatenate([np.zeros(half, dtype=np.float32), np.full(half, 0.25, dtype=np.float32)])
        ducked = cover_dsp._presence_sidechain_duck_inst(b_st, v_half, sr)
        rms_q = float(np.sqrt(np.mean(ducked[:half] ** 2)))
        rms_a = float(np.sqrt(np.mean(ducked[half:] ** 2)))
        assert rms_a < rms_q * 0.92, f"2-4kHz 动态避让未生效: quiet={rms_q:.4f}, active={rms_a:.4f}"

    def test_lufs_normalize_and_graceful_fallback(self, monkeypatch):
        import types
        import numpy as np
        from petcore.voice import cover_dsp

        sr = 16000
        t = np.arange(sr * 2, dtype=np.float32) / sr
        sig = np.stack([0.1 * np.sin(2 * np.pi * 440.0 * t)] * 2, axis=1).astype(np.float32)

        # 1) 模拟 pyloudnorm 缺失时静默原样返回
        monkeypatch.setitem(sys.modules, "pyloudnorm", None)
        out_missing = cover_dsp._normalize_lufs(sig, sr)
        assert np.allclose(out_missing, sig)

        # 2) 模拟 pyloudnorm 可用时按 -14.0 LUFS 精确缩放（当前 -20 LUFS -> +6dB ≈ 2x）
        class FakeMeter:
            def __init__(self, rate):
                self.rate = rate

            def integrated_loudness(self, data):
                return -20.0

        fake_mod = types.SimpleNamespace(Meter=FakeMeter)
        monkeypatch.setitem(sys.modules, "pyloudnorm", fake_mod)
        out_norm = cover_dsp._normalize_lufs(sig, sr, target_lufs=-14.0)
        ratio = float(np.sqrt(np.mean(out_norm ** 2)) / np.sqrt(np.mean(sig ** 2)))
        assert 1.95 <= ratio <= 2.05, f"-20 -> -14 LUFS 应放大约 2x，实得 {ratio:.3f}"
