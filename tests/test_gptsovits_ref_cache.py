# -*- coding: utf-8 -*-
"""tests/test_gptsovits_ref_cache.py — GPT-SoVITS 服务端多情绪参考特征内存预缓存离线测试。

用轻量 stub TTS 引擎（不加载真模型，不依赖 fastapi）验证：
  1. 同情绪重复请求 0 次重复编码（ref_cache hit，set_ref_audio/BERT 编码数不增）
  2. 切换 6 种情绪后各只编码 1 次
  3. 不同情绪缓存互不串味（快照浅拷贝隔离，切换后 prompt_cache 内容不互扰）
  4. 预热失败不崩主服务（DFY_PREWARM_REFS=0 关闭 / 无模型优雅跳过 / 异常不抛出）
"""
import copy
import os
import sys
import threading
import types

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ---------------------------------------------------------------------------
# 加载 tools/gptsovits_server.py：
#   - 用 stub 替换 env311/端口/fastapi 守卫与依赖，避免 sys.exit(1) 或 ImportError
#   - 模块级常量里 ROOT/REPO 不存在也没关系（只做 os.chdir，需要真实存在的目录）
# ---------------------------------------------------------------------------
def _load_server_module(tmp_path):
    """加载 gptsovits_server.py 为独立模块对象（隔离环境，绝不碰真实服务端口）。"""
    # 让 os.chdir(REPO) 落到临时目录（模块顶层硬编码 os.chdir(REPO)）
    fake_root = tmp_path / "gptroot"
    fake_repo = fake_root / "gpt_repo"
    fake_repo.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("GPT_ROOT", str(fake_root))
    # 模块顶层 REPO = os.path.join(ROOT, "GPT-SoVITS")，需真实存在
    (fake_root / "GPT-SoVITS").mkdir(parents=True, exist_ok=True)
    # 避免端口守卫与真实服务冲突：用随机高位端口；_port_busy 会回退 False（连接失败）
    os.environ.setdefault("GPT_PORT", "19882")
    os.environ.setdefault("GPT_HOST", "127.0.0.1")
    os.environ.setdefault("GPT_PREWARM_REFS", "0")
    prev_cwd = os.getcwd()

    # 注入 fastapi / pydantic 的轻量 stub（.venv 未安装 fastapi）
    if "fastapi" not in sys.modules:
        fastapi_mod = types.ModuleType("fastapi")

        class _FastAPI:
            def __init__(self, *a, **kw):
                pass

            def get(self, *a, **kw):
                def _dec(fn):
                    return fn
                return _dec

            def post(self, *a, **kw):
                def _dec(fn):
                    return fn
                return _dec

        class _HTTPException(Exception):
            def __init__(self, status_code=500, detail=""):
                super().__init__(detail)
                self.status_code = status_code
                self.detail = detail

        fastapi_mod.FastAPI = _FastAPI
        fastapi_mod.HTTPException = _HTTPException
        fastapi_mod.Request = object
        fastapi_mod.Response = object
        resp_mod = types.ModuleType("fastapi.responses")

        class _StreamingResponse:
            def __init__(self, *a, **kw):
                pass

        resp_mod.StreamingResponse = _StreamingResponse
        sys.modules["fastapi"] = fastapi_mod
        sys.modules["fastapi.responses"] = resp_mod

    # 用真实 pydantic.BaseModel 若可用，否则 stub
    try:
        import pydantic  # noqa: F401
    except Exception:
        pyd_mod = types.ModuleType("pydantic")

        class _BaseModel:
            pass

        pyd_mod.BaseModel = _BaseModel
        sys.modules["pydantic"] = pyd_mod

    # 强制绕过「解释器必须是 env311」守卫：在源码内存里把守卫比较改成恒真
    src_path = os.path.join(BASE, "tools", "gptsovits_server.py")
    with open(src_path, "r", encoding="utf-8") as fp:
        src = fp.read()
    guard_marker = "if os.path.normcase(os.path.abspath(sys.executable)) != \\"
    assert guard_marker in src, "guard marker not found（可能已被改动，请同步更新测试）"
    # 把守卫 if 的条件改为 `if False and ...` 跳过整段 sys.exit
    src = src.replace(guard_marker, "if False and os.path.normcase(os.path.abspath(sys.executable)) != \\", 1)
    # 端口守卫同理：`if _port_busy(PORT):` -> `if False and _port_busy(PORT):`
    port_marker = "if _port_busy(PORT):"
    assert port_marker in src, "port guard marker not found"
    src = src.replace(port_marker, "if False and _port_busy(PORT):", 1)

    mod = types.ModuleType("gptsovits_server_under_test")
    mod.__file__ = src_path
    mod.__dict__["__name__"] = "gptsovits_server_under_test"
    try:
        exec(compile(src, src_path, "exec"), mod.__dict__)
    finally:
        os.chdir(prev_cwd)
    return mod


# ---------------------------------------------------------------------------
# 轻量 stub TTS 引擎：模拟 TTS.run() 的 prompt_cache 复用语义（与真 TTS.py 对齐）
# ---------------------------------------------------------------------------
class StubTTS:
    """按 TTS.py 1362-1320 的语义：只在 ref/prompt 变化时才 set_ref_audio / 编码。"""

    def __init__(self):
        self.prompt_cache = {
            "ref_audio_path": None,
            "prompt_semantic": None,
            "refer_spec": [],
            "prompt_text": None,
            "prompt_lang": None,
            "phones": None,
            "bert_features": None,
            "norm_text": None,
            "raw_audio": None,
            "raw_sr": None,
            "aux_ref_audio_paths": [],
        }
        self.set_ref_calls = 0
        self.bert_calls = 0
        self.run_calls = 0

    def set_ref_audio(self, ref_audio_path):
        self.set_ref_calls += 1
        # 模拟读盘 + HuBERT + 重采样等编码产物
        self.prompt_cache["prompt_semantic"] = ["sem", os.path.basename(ref_audio_path)]
        self.prompt_cache["refer_spec"] = [["spec", os.path.basename(ref_audio_path)]]
        self.prompt_cache["raw_audio"] = "raw:" + os.path.basename(ref_audio_path)
        self.prompt_cache["raw_sr"] = 32000
        self.prompt_cache["ref_audio_path"] = ref_audio_path

    def _text_encode(self, prompt_text, prompt_lang):
        self.bert_calls += 1
        self.prompt_cache["prompt_text"] = prompt_text
        self.prompt_cache["prompt_lang"] = prompt_lang
        self.prompt_cache["phones"] = ["ph", prompt_text[:4]]
        self.prompt_cache["bert_features"] = ["bert", prompt_text[:4]]
        self.prompt_cache["norm_text"] = prompt_text

    def run(self, inputs):
        self.run_calls += 1
        ref_audio_path = inputs.get("ref_audio_path", "")
        prompt_text = inputs.get("prompt_text", "")
        prompt_lang = inputs.get("prompt_lang", "zh")

        # 与 TTS.py 对 ref_audio_path 的判断对齐（v2pro 的 refer_spec[0][1] 在这里始终非 None）
        if ref_audio_path and ref_audio_path != self.prompt_cache["ref_audio_path"]:
            self.set_ref_audio(ref_audio_path)

        # 与 TTS.py 对 prompt_text 的判断对齐（strip \n + 末尾补标点，splits 同源 13 字符）
        pt = prompt_text.strip("\n")
        if pt and pt[-1] not in "，。？！,.?!~:：—…":
            pt += "。" if prompt_lang != "en" else "."
        if self.prompt_cache["prompt_text"] != pt:
            self._text_encode(pt, prompt_lang)

        # 产出极短 int16 波形（32kHz）
        import numpy as np
        yield 32000, np.zeros(1600, dtype=np.int16)


@pytest.fixture()
def server(tmp_path, monkeypatch):
    """加载隔离后的服务端模块，并把 _state 指向清新状态 + 清空缓存池。"""
    monkeypatch.setenv("DFY_PREWARM_REFS", "0")
    mod = _load_server_module(tmp_path)
    mod._ref_cache_reset()
    mod._state["tts"] = None
    mod._state["loaded"] = False
    mod._state["loading"] = False
    yield mod
    mod._ref_cache_reset()


def _make_ref_wavs(mod, tmp_path, emotions):
    """在临时目录造对应情绪的参考 wav（内容不重要，只需存在 + 配对文本）。"""
    emo_dir = tmp_path / "emo_refs"
    emo_dir.mkdir(parents=True, exist_ok=True)
    refs = {}
    for emo in emotions:
        wav = emo_dir / ("ref_%s.wav" % emo)
        wav.write_bytes(b"RIFF" + b"\x00" * 64)
        txt = "参考文本-%s" % emo
        refs[emo] = (str(wav), txt)
    return emo_dir, refs


def _synth_one(mod, tts, ref_wav, ref_txt, text="测试一下这句话。"):
    """直接走 _run_tts_once 走完整缓存命中路径（避开 _synthesize_pcm 的 LRU 文本缓存）。"""
    inputs = {
        "text": text,
        "text_lang": "zh",
        "ref_audio_path": ref_wav,
        "aux_ref_audio_paths": [],
        "prompt_text": ref_txt,
        "prompt_lang": "zh",
        "text_split_method": "cut0",
        "batch_size": 1,
        "seed": -1,
        "parallel_infer": False,
        **mod._tuned_params_for("neutral"),
        "speed_factor": 1.0,
    }
    return mod._run_tts_once(tts, inputs)


# ---------------------------------------------------------------------------
# 1. 同情绪重复请求：0 次重复编码
# ---------------------------------------------------------------------------
def test_same_emotion_repeat_request_zero_reencode(server, tmp_path):
    tts = StubTTS()
    _emo_dir, refs = _make_ref_wavs(server, tmp_path, ["happy"])
    ref_wav, ref_txt = refs["happy"]

    # 首次请求（冷启动）：读盘 + HuBERT(ref) + BERT(text) 各编码恰好 1 次
    _synth_one(server, tts, ref_wav, ref_txt, text="第一句呀。")
    assert tts.run_calls == 1
    assert tts.set_ref_calls == 1
    assert tts.bert_calls == 1

    # 同情绪重复请求（多个不同台词）：命中 ref 缓存，0 次重复编码
    set_before, bert_before = tts.set_ref_calls, tts.bert_calls
    for i in range(5):
        _synth_one(server, tts, ref_wav, ref_txt, text="重复台词%d号。" % i)
    assert tts.run_calls == 6
    assert tts.set_ref_calls == set_before, "同情绪重复请求不该再调 set_ref_audio"
    assert tts.bert_calls == bert_before, "同情绪重复请求不该再做 BERT 编码"
    stats = dict(server._REF_CACHE_STATS)
    assert stats["hits"] >= 5
    assert server.ref_cache_size() == 1


# ---------------------------------------------------------------------------
# 2. 切换 6 种情绪后各只编码 1 次
# ---------------------------------------------------------------------------
def test_switch_six_emotions_each_encodes_once(server, tmp_path):
    tts = StubTTS()
    emotions = ["neutral", "happy", "sad", "gentle", "angry", "surprise"]
    _emo_dir, refs = _make_ref_wavs(server, tmp_path, emotions)

    for emo in emotions:
        wav, txt = refs[emo]
        _synth_one(server, tts, wav, txt, text="切换情绪%s。" % emo)

    assert tts.set_ref_calls == 6, "6 种情绪各应只编码 1 次"

    # 再切回前面某个情绪：应完全命中，不再增加
    wav0, txt0 = refs["happy"]
    _synth_one(server, tts, wav0, txt0, text="再切回来啦。")
    assert tts.set_ref_calls == 6, "切回已缓存情绪不该重新编码"
    assert server.ref_cache_size() == 6


# ---------------------------------------------------------------------------
# 3. 不同情绪缓存互不串味
# ---------------------------------------------------------------------------
def test_emotion_caches_are_isolated(server, tmp_path):
    tts = StubTTS()
    emotions = ["happy", "sad", "angry", "gentle"]
    _emo_dir, refs = _make_ref_wavs(server, tmp_path, emotions)

    for emo in emotions:
        wav, txt = refs[emo]
        _synth_one(server, tts, wav, txt, text="隔离测试%s。" % emo)
    # 确认快照池中每条快照的 refer_spec/ref 路径与自身情绪对应、不共享引用
    seen_basenames = set()
    for emo in emotions:
        wav, txt = refs[emo]
        key = server._ref_cache_key(wav, txt, "zh")
        snap = server._ref_cache_get(key)
        assert snap is not None
        assert snap["ref_audio_path"] == wav
        basename = os.path.basename(wav)
        assert snap["prompt_semantic"] == ["sem", basename]
        assert snap["refer_spec"]
        # 不同情绪快照不共享同一个 list 对象
        seen_basenames.add(tuple(snap["refer_spec"][0]))
    assert len(seen_basenames) == len(emotions)
    # 两个不同情绪的快照 list 对象互不引用
    snaps = [server._ref_cache_get(server._ref_cache_key(refs[e][0], refs[e][1], "zh")) for e in emotions]
    assert snaps[0]["refer_spec"] is not snaps[1]["refer_spec"]

    # 切到 happy 后，prompt_cache 必须反映 happy 的参考，而非残留其他情绪
    wav_h, txt_h = refs["happy"]
    _synth_one(server, tts, wav_h, txt_h, text="切回happy。")
    assert tts.prompt_cache["ref_audio_path"] == wav_h
    assert tts.prompt_cache["prompt_semantic"] == ["sem", os.path.basename(wav_h)]

    # 切到 angry，再验证不串味
    wav_a, txt_a = refs["angry"]
    _synth_one(server, tts, wav_a, txt_a, text="切到angry。")
    assert tts.prompt_cache["ref_audio_path"] == wav_a
    assert tts.prompt_cache["refer_spec"][0] == ["spec", os.path.basename(wav_a)]


# ---------------------------------------------------------------------------
# 4. 预热失败不崩主服务 / DFY_PREWARM_REFS=0 / 无模型优雅跳过
# ---------------------------------------------------------------------------
def test_prewarm_disabled_by_env(server, tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_PREWARM_REFS", "0")
    tts = StubTTS()
    n = server.warm_emotion_ref_cache(tts=tts)
    assert n == 0
    assert tts.set_ref_calls == 0


def test_prewarm_no_model_graceful(server, tmp_path):
    # 无 tts / 无模型环境：优雅跳过，返回 0，不抛异常
    server._state["tts"] = None
    try:
        n = server.warm_emotion_ref_cache(tts=None)
        assert n == 0
    except Exception as ex:  # pragma: no cover
        pytest.fail("无模型预热不该抛异常: %s" % ex)


def test_prewarm_failure_does_not_break_service(server, tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_PREWARM_REFS", "1")

    class BrokenTTS(StubTTS):
        def set_ref_audio(self, ref_audio_path):
            raise RuntimeError("模拟 Reference 音频读盘失败")

    broken = BrokenTTS()
    # 预热过程中遇到异常也不能把异常抛出（必须优雅吞掉）
    n = server.warm_emotion_ref_cache(tts=broken)
    assert n == 0
    # 预热失败后，主服务仍可正常完成一次合成（异常只发生在 set_ref_audio 内部的一个参考上）
    # 这里验证 warm 不抛且不污染状态：清空缓存后再用正常 stub 还能跑通
    server._ref_cache_reset()
    good = StubTTS()
    _emo_dir, refs = _make_ref_wavs(server, tmp_path, ["happy"])
    wav, txt = refs["happy"]
    _synth_one(server, good, wav, txt, text="预热失败后仍可合成。")
    assert good.run_calls == 1


def test_prewarm_runs_in_background_thread_and_handles_unsupported(server, tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_PREWARM_REFS", "1")

    # 引擎不支持 set_ref_audio 时优雅跳过
    class NoRefTTS:
        prompt_cache = {}

    n = server.warm_emotion_ref_cache(tts=NoRefTTS())
    assert n == 0

    # 预热在后台线程里可执行（不阻塞、可结束）
    tts = StubTTS()
    done = threading.Event()

    def _bg():
        try:
            server.warm_emotion_ref_cache(tts=tts)
        finally:
            done.set()

    th = threading.Thread(target=_bg, daemon=True)
    th.start()
    assert done.wait(timeout=10.0), "后台预热线程未能在 10 秒内结束"
    th.join(timeout=2.0)


def test_health_reports_ref_cache_size_field(server):
    # health() 返回必须包含 ref_cache_size（无需真加载模型，stub 模块已可调用）
    h = server.health()
    assert "ref_cache_size" in h
    assert isinstance(h["ref_cache_size"], int)
    assert "ref_cache" in h


def test_snapshot_shallow_copy_does_not_mutate_cached_snapshot(server, tmp_path):
    """回写 prompt_cache 时对 list 做浅拷贝，底层就地改写不应污染缓存快照。"""
    tts = StubTTS()
    _emo_dir, refs = _make_ref_wavs(server, tmp_path, ["happy"])
    wav, txt = refs["happy"]
    server._prewarm_one_ref(tts, wav, txt)
    key = server._ref_cache_key(wav, txt, "zh")
    snap = server._ref_cache_get(key)
    assert snap is not None
    orig = copy.deepcopy(snap["refer_spec"])
    # 应用快照后再就地 append，原快照不应被影响
    server._apply_ref_cache_with_text(tts, snap, txt, "zh")
    tts.prompt_cache["refer_spec"].append(["junk", "x"])
    assert snap["refer_spec"] == orig, "就地改写 prompt_cache 污染了缓存快照"


def test_normalize_prompt_text_matches_tts_splits(server):
    """归一化必须与底层 TTS.py 的 splits 字符集完全一致，否则命中仍会重做 BERT。"""
    for tail in "，。？！,.?!~:：—…":
        assert server._normalize_prompt_text("参考" + tail) == "参考" + tail
    assert server._normalize_prompt_text("参考文本") == "参考文本。"
    assert server._normalize_prompt_text("参考文本\n") == "参考文本。"
    assert server._normalize_prompt_text("hello", "en") == "hello."
