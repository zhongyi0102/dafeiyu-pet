# -*- coding: utf-8 -*-
"""Wave 1A 资源卫生测试：翻唱缓存瘦身、运行时 RSS 采集与 OCR 按需懒加载。"""
import ast
import os
import shutil
import sys
import tempfile
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

TESTDIR = os.path.join(tempfile.gettempdir(), "dfy-wave1-resource")
shutil.rmtree(TESTDIR, ignore_errors=True)
os.makedirs(TESTDIR, exist_ok=True)
os.environ["DFY_APP_DIR"] = TESTDIR
os.environ["DFY_BUNDLE_DIR"] = BASE
os.environ["DFY_TEST_MODE"] = "1"

import petcore.consts as C  # noqa: E402

assert C.APP_DIR == TESTDIR


def _touch(path, size, mtime):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"\0" * size)
    os.utime(path, (mtime, mtime))


def _now():
    return time.time()


def test_prune_cover_cache_quota_and_ttl():
    from petcore import health_check as HC

    d = os.path.join(TESTDIR, "cover_quota")
    shutil.rmtree(d, ignore_errors=True)
    now = _now()
    # 正式翻唱成品即便超配额也绝对保留；仅 .tmp/.part 临时文件可被清理
    for i, age in enumerate((4000, 3000, 2000)):
        _touch(os.path.join(d, f"old{i}.tmp"), 400 * 1024, now - age)
    _touch(os.path.join(d, "finalsong.mp3"), 400 * 1024, now - 4000)
    _touch(os.path.join(d, "finalsong.wav"), 400 * 1024, now - 4000)
    r = HC.prune_cover_cache(d, max_mb=1.0, max_age_days=30, now_ts=now)
    assert r["removed"] >= 1
    assert r["remaining_mb"] <= 1.0
    assert os.path.exists(os.path.join(d, "finalsong.mp3"))
    assert os.path.exists(os.path.join(d, "finalsong.wav"))
    # 最旧的临时文件先被删
    assert not os.path.exists(os.path.join(d, "old0.tmp"))


def test_prune_cover_cache_ttl_and_recent_protected():
    from petcore import health_check as HC

    d = os.path.join(TESTDIR, "cover_ttl")
    shutil.rmtree(d, ignore_errors=True)
    now = _now()
    expired_tmp = os.path.join(d, "sub", "expired.tmp")
    fresh_tmp = os.path.join(d, "fresh.part")
    expired_wav = os.path.join(d, "keep.wav")
    expired_mp3 = os.path.join(d, "keep.mp3")
    expired_mp4 = os.path.join(d, "keep.mp4")
    _touch(expired_tmp, 1024, now - 31 * 86400)
    _touch(fresh_tmp, 1024, now - 60)
    _touch(expired_wav, 1024, now - 40 * 86400)
    _touch(expired_mp3, 1024, now - 40 * 86400)
    _touch(expired_mp4, 1024, now - 40 * 86400)
    r = HC.prune_cover_cache(
        d, max_mb=500.0, max_age_days=30, now_ts=now)
    assert not os.path.exists(expired_tmp)
    assert os.path.exists(fresh_tmp)
    # 正式翻唱成品（.wav/.mp3）即便超 30 天也绝对保留
    assert os.path.exists(expired_wav)
    assert os.path.exists(expired_mp3)
    # 非音频残留（.mp4/.webm）不在清理白名单内，同样保留
    assert os.path.exists(expired_mp4)
    assert r["removed"] == 1
    # 变空的子目录被顺手清理
    assert not os.path.isdir(os.path.join(d, "sub"))
    assert os.path.isdir(d)


def test_prune_cover_cache_sep_cache_intermediate():
    from petcore import health_check as HC

    d = os.path.join(TESTDIR, "cover_sep")
    shutil.rmtree(d, ignore_errors=True)
    now = _now()
    old_sep = os.path.join(d, "sep_cache", "stem.wav.tmp")
    fresh_sep = os.path.join(d, "sep_cache", "stem.wav.part")
    final = os.path.join(d, "sep_cache", "final.wav")
    _touch(old_sep, 2048, now - 31 * 86400)
    _touch(fresh_sep, 2048, now - 60)
    _touch(final, 2048, now - 40 * 86400)
    r = HC.prune_cover_cache(d, max_mb=500.0, max_age_days=30, now_ts=now)
    assert not os.path.exists(old_sep)
    assert os.path.exists(fresh_sep)
    assert os.path.exists(final)
    assert r["removed"] == 1


def test_collect_runtime_rss_mb():
    from petcore import health_check as HC

    v = HC.collect_runtime_rss_mb()
    assert isinstance(v, float)
    assert v >= 0.0
    if os.name == "nt":
        assert v > 0.0


def _load_init_screen_memory():
    """从 桌宠.py 提取 _init_screen_memory 方法源码。"""
    path = os.path.join(BASE, "桌宠.py")
    with open(path, "r", encoding="utf-8") as f:
        tree = ast.parse(f.read())
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "_init_screen_memory":
            return node
    raise AssertionError("未找到 _init_screen_memory")


def _exec_init_screen_memory(cfg):
    """在隔离假环境中执行 _init_screen_memory，记录 warmup_ocr 调用。"""
    node = _load_init_screen_memory()
    src = ast.get_source_segment(
        open(os.path.join(BASE, "桌宠.py"), "r", encoding="utf-8").read(), node)
    # 去掉装饰器无关，直接执行 def 体并绑定到假 self
    ns = {}
    exec(compile(src, "桌宠.py", "exec"), ns)
    calls = []

    class _FakeSV:
        @staticmethod
        def ocr_available():
            return True

        @staticmethod
        def warmup_ocr(blocking=True):
            calls.append(blocking)

        @staticmethod
        def ScreenMemory(*a, **k):
            return object()

    class _FakeSelf:
        def __init__(self):
            self.cfg = cfg

    env = {
        "SV": _FakeSV,
        "os": os,
        "DATA_STATE_DIR": TESTDIR,
        "log": lambda *a, **k: None,
        "logging": __import__("logging"),
    }
    exec(compile(src, "桌宠.py", "exec"), env)
    env["_init_screen_memory"](_FakeSelf())
    return calls


def test_init_screen_memory_lazy_by_default():
    calls = _exec_init_screen_memory({})
    assert calls == []


def test_init_screen_memory_warmup_when_configured():
    calls = _exec_init_screen_memory({"vision": {"ocr_warmup_on_boot": True}})
    assert calls == [False]
