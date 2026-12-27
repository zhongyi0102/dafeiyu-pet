# -*- coding: utf-8 -*-
"""tests/test_live_voice_bridge.py — live 语音桥接（LiveVoiceSession）契约测试。

覆盖：
  1. >1.2s 未收到首句 → 触发 think 垫词（播放队列里出现 1 条 think 微反应）+ pending_breath
  2. <1.2s 首句到达 → 取消垫词（不再播微反应）
  3. barge_in 后旧 turn_id 的合成结果被丢弃（零幽灵续播）
  4. 垫词后接首句正文自动插入 150ms 气口（输出长度 = 微反应 + 气口 + 正文）
  5. requests.py / stream_handler.py 接线防御性调用（轻量 mock 不崩）
"""
import os
import sys
import threading
import time

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)


# ---------------------------------------------------------------- 假时钟与假池
class FakeClock:
    def __init__(self, start=0.0):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, d):
        self.now += d


class FakePool:
    """最小微反应池：只响应 think 分类，返回固定 WAV 字节与记录调用。"""

    def __init__(self, wav_bytes=b"RIFFfake-think-wav"):
        self.wav_bytes = wav_bytes
        self.picks = []
        self._lock = threading.Lock()
        self.avoid_recent = None
        self.category = None

    def pick(self, category="think", avoid_recent=3):
        with self._lock:
            self.picks.append((category, avoid_recent))
            self.category = category
            self.avoid_recent = avoid_recent
        return {"wav_bytes": self.wav_bytes, "category": category,
                "filename": "think_fake.wav", "duration": 0.72, "text": "嗯"}

    def count(self, category=None):
        return 1 if category in (None, "think") else 0


def _session(pool=None, clock=None, **kw):
    from petcore.voice.live_voice_bridge import LiveVoiceSession
    played = []
    stops = []
    sess = LiveVoiceSession(
        pool=pool,
        play_fn=lambda item: played.append(item),
        stop_fn=lambda fade_ms=80.0: stops.append(fade_ms),
        clock=clock,
        **kw,
    )
    return sess, played, stops


# ---------------------------------------------------------------- 1. 垫词超时
def test_voice_enabled_after_delay_plays_one_think_reaction():
    """voice_enabled=True 且 1.2s 内无首句 → 播 1 条 think 微反应且标记 pending_breath。"""
    clock = FakeClock()
    pool = FakePool()
    sess, played, _ = _session(pool=pool, clock=clock)
    try:
        tid = sess.begin_turn(True)
        assert isinstance(tid, int) and tid >= 1
        clock.advance(1.2)
        # 等后台垫词线程醒来入队并播完
        deadline = time.time() + 3.0
        while time.time() < deadline and not played:
            time.sleep(0.02)
        assert len(played) == 1, f"应播 1 条 think 微反应，实际 {played}"
        assert pool.picks and pool.category == "think"
        assert sess.pending_breath is True
        # 单轮只触发一次：再等一拍也不重播
        clock.advance(5.0)
        time.sleep(0.1)
        assert len(played) == 1
    finally:
        sess.close()


def test_voice_disabled_never_starts_think_filler():
    """voice_enabled=False：不开垫词定时器，等多久也不播微反应。"""
    pool = FakePool()
    sess, played, _ = _session(pool=pool)
    try:
        sess.begin_turn(False)
        time.sleep(0.15)
        assert played == []
        assert pool.picks == []
        assert sess.pending_breath is False
    finally:
        sess.close()


# ---------------------------------------------------------------- 2. 首句取消
def test_first_sentence_before_delay_cancels_think_filler():
    """<1.2s 首句到达 → mark_first_sentence 取消垫词，之后不再播 think 微反应。"""
    clock = FakeClock()
    pool = FakePool()
    sess, played, _ = _session(pool=pool, clock=clock)
    try:
        tid = sess.begin_turn(True)
        clock.advance(0.4)
        # 首句（>=8 字 + 逗号）到达即抢跑
        sent = []
        for ch in "我马上就到了呀，":
            out = sess.on_stream_chunk(tid, ch)
            sent.extend(out)
            if out:
                break
        assert any("我马上就到了" in s for s in sent), f"首句应立即吐出: {sent}"
        clock.advance(3.0)   # 越过 1.2s 也不应触发
        time.sleep(0.12)
        assert played == [], f"首句已到，不应再播垫词: {played}"
        assert pool.picks == []
        assert sess.pending_breath is False
    finally:
        sess.close()


# ---------------------------------------------------------------- 3. barge_in 陈旧轮次
def test_barge_in_drops_stale_turn_synthesis():
    """barge_in 后，旧 turn_id 的 submit 一律返回 False（零幽灵续播）。"""
    pool = FakePool()
    sess, played, _ = _session(pool=pool)
    try:
        tid = sess.begin_turn(True)
        gen = sess.barge_in(80.0)
        assert gen > 0
        assert sess.is_stale(tid) is True
        ok = sess.submit_synthesized_wav(tid, b"\x00\x01" * 8000)
        assert ok is False, "旧轮合成结果必须被丢弃"
        time.sleep(0.05)
        assert played == [], f"过期轮次不得幽灵续播: {played}"
        assert sess.pending_count == 0
    finally:
        sess.close()


def test_barge_in_clears_played_queue_and_stops_with_fade():
    """barge_in(fade_ms) 透传 fade_ms 给 stop_fn 并清空 pending 队列。"""
    pool = FakePool()
    sess, played, stops = _session(pool=pool)
    try:
        tid = sess.begin_turn(True)
        assert sess.submit_synthesized_wav(tid, b"\x00\x02" * 8000) is True
        gen = sess.barge_in(80.0)
        assert gen >= 1
        # 打断后队列清空，pending_count 归零
        assert sess.pending_count == 0
        # 若当时正在播，stop_fn 会收到 80ms（未在播则为安全空操作，不强制要求）
        if stops:
            assert all(float(v) == 80.0 for v in stops)
    finally:
        sess.close()


# ---------------------------------------------------------------- 4. 气口衔接
def test_reaction_then_sentence_inserts_150ms_breath_pause():
    """垫词（微反应）后接正文句，StreamingAudioAssembler 自动插入 150ms 气口。"""
    pool = FakePool()
    sess, played, _ = _session(pool=pool, pause_ms=150.0)
    try:
        tid = sess.begin_turn(True)
        # 模拟第一句就是微反应（is_reaction=True）
        reaction_pcm = b"\x00\x03" * 8000     # 0.25s @32k? 32000Hz 16bit mono
        assert sess.submit_synthesized_wav(tid, reaction_pcm, is_reaction=True) is True
        # 随后首句正文到达：assembler 应在前面插 150ms 气口再拼接
        body_pcm = b"\x00\x04" * 16000        # 0.5s
        assert sess.submit_synthesized_wav(tid, body_pcm) is True
        # 等播放队列把两项依次消费
        deadline = time.time() + 3.0
        while time.time() < deadline and len(played) < 2:
            time.sleep(0.02)
        assert len(played) >= 2, f"队列应播 2 项（微反应+正文），实际 {len(played)}"
        # 第二项（正文）的字节数 = 150ms 气口 + 0.5s 正文 - 50ms xfade*2 修正
        # 直接用 assembler 的确定性口径核对：至少比纯正文多出约 150ms 气口量级
        from petcore.voice.stream_audio import generate_breath_room_tone
        fill = generate_breath_room_tone(150.0, 32000)
        assert len(fill) == 9600
        assert len(played[1]) > len(body_pcm), (
            "气口应在正文前插入：输出应比纯正文更长（len=%d, body=%d）"
            % (len(played[1]), len(body_pcm)))
    finally:
        sess.close()


def test_first_sentence_path_with_real_pool_keeps_pending_breath_when_triggered():
    """真实 MicroReactionPool 存在时：超时后 pending_breath 置 True。"""
    from petcore.voice.micro_reactions import MicroReactionPool, DEFAULT_POOL_DIR
    if not os.path.isdir(DEFAULT_POOL_DIR):
        pytest.skip("micro-reaction pool dir missing")
    clock = FakeClock()
    pool = MicroReactionPool()
    sess, played, _ = _session(pool=pool, clock=clock)
    try:
        sess.begin_turn(True)
        clock.advance(1.2)
        deadline = time.time() + 3.0
        while time.time() < deadline and not played:
            time.sleep(0.02)
        assert len(played) == 1
        assert sess.pending_breath is True
    finally:
        sess.close()


# ---------------------------------------------------------------- 5. finish_turn
def test_finish_turn_flushes_remaining_and_cancels_filler():
    """finish_turn 返回剩余句并取消垫词定时器。"""
    pool = FakePool()
    sess, played, _ = _session(pool=pool)
    try:
        tid = sess.begin_turn(True)
        assert sess.on_stream_chunk(tid, "这是一句没有标点的尾巴") == []
        rest = sess.finish_turn(tid)
        assert rest and "没有标点的尾巴" in rest[0]
        assert sess.finish_turn(tid) == []   # 已 flush，再次为空
        time.sleep(0.1)
        assert played == []
    finally:
        sess.close()


def test_stale_turn_stream_chunk_ignored():
    sess, played, _ = _session(pool=FakePool())
    try:
        t1 = sess.begin_turn(True)
        t2 = sess.begin_turn(True)
        assert t2 > t1
        old = sess.on_stream_chunk(t1, "旧轮次的句子而已。")
        assert old == []
        cur = sess.on_stream_chunk(t2, "新一轮句子到了。")
        assert cur, "新轮次分句应正常吐出"
    finally:
        sess.close()


# ---------------------------------------------------------------- 6. 接线防御性
def test_requests_barge_in_defensive_without_coordinator():
    """send_message/stop_stream 对缺失 _voice_coordinator 的轻量 mock 不崩。"""
    from petcore.chat.requests import ChatRequestDomain

    class FakeSelf(ChatRequestDomain):
        def __init__(self):
            class _Pet:
                pass
            self.pet = _Pet()
            self.input = type("I", (), {"toPlainText": lambda s: "hi"})()
            self.busy = True
            self._current_session = lambda: {"id": 1}
            self._pending_atts = []
            self._refresh_attach_bar = lambda: None
            self._stop_seen = False
            self.worker = None
            self._prep_seq = 0
            self._chat_runtime = {
                "log": lambda *a, **k: None,
                "logging": type("L", (), {"WARNING": 30})(),
            }
            self._finalize_stop = lambda: None

        def _start_chat_stream(self):
            pass

    s = FakeSelf()
    # 无 _voice_coordinator 属性：barge_in_voice 的 getattr 防御应放过
    try:
        s.stop_stream()
    except Exception as ex:
        pytest.fail("stop_stream 缺 coordinator 时崩了: %r" % ex)


def test_requests_barge_in_calls_coordinator_when_present():
    """stop_stream 中 _voice_coordinator 存在时调 barge_in_voice。"""
    from petcore.chat.requests import ChatRequestDomain

    calls = []

    class _VC:
        def barge_in_voice(self):
            calls.append(True)

    class FakeSelf(ChatRequestDomain):
        def __init__(self):
            class _Pet:
                _voice_coordinator = _VC()
            self.pet = _Pet()
            self.busy = True
            self._stop_seen = False
            self.worker = None
            self._prep_seq = 0
            self._chat_runtime = {
                "log": lambda *a, **k: None,
                "logging": type("L", (), {"WARNING": 30})(),
            }
            self._finalize_stop = lambda: None

    s = FakeSelf()
    s.stop_stream()
    assert calls == [True]


def test_stream_handler_on_chunk_voice_mode_fed_to_live_bridge():
    """voice reply 模式下 _on_chunk 把 chunk 喂给 live_bridge.on_stream_chunk，
    且缺桥接/缺方法时不崩（文字与唱歌分支不变）。"""
    from petcore.chat import stream_handler

    fed = []

    class _LB:
        def on_stream_chunk(self, tid, text):
            fed.append((tid, text))
            return []

    class FakeSelf:
        pet = type("P", (), {"_work_state": "working"})()
        busy = True
        current_text = ""
        _n_chunk = 0
        _turn_voice_mode = True
        _live_turn_id = 7
        _live_synth_armed = False

        def __init__(self):
            self.pet = type("P", (), {
                "_work_state": "working",
                "_voice_coordinator": type("VC", (), {"live_bridge": _LB()})(),
            })()

        def _is_voice_reply_mode(self):
            return True

        def _hide_typing(self):
            pass

        def _add_bubble(self, role, text):
            return type("B", (), {"set_text": lambda s, t: None})()

        def _scroll_bottom_if_follow(self):
            pass

        _chat_runtime = {"log": lambda *a, **k: None,
                         "logging": type("L", (), {"WARNING": 30})()}

    s = FakeSelf()
    stream_handler._on_chunk(s, "你好呀，")
    assert fed == [(7, "你好呀，")]


def test_stream_handler_on_chunk_without_bridge_is_safe():
    """无 live_bridge 时 _on_chunk 不崩，原文字行为保持。"""
    from petcore.chat import stream_handler

    class FakeSelf:
        def __init__(self):
            self.pet = type("P", (), {"_work_state": "working"})()
            self.busy = True
            self.current_text = ""
            self._n_chunk = 0
            self._turn_voice_mode = False
            self._pace_open = True
            self.current_bubble = None
            self._live_turn_id = None
            self.texts = []

        def _is_voice_reply_mode(self):
            return False

        def _hide_typing(self):
            pass

        def _add_bubble(self, role, text):
            b = type("B", (), {"set_text": lambda s, t: self.texts.append(t)})()
            return b

        def _scroll_bottom_if_follow(self):
            pass

    s = FakeSelf()
    stream_handler._on_chunk(s, "文字回复内容")
    assert "文字回复内容" in (s.current_text or "")


def test_coordinator_barge_in_voice_safe_in_test_mode(monkeypatch):
    """VoiceCoordinator.barge_in_voice 在 DFY_TEST_MODE=1 时安全不发声且不抛异常。"""
    from types import SimpleNamespace
    from petcore.voice.coordinator import VoiceCoordinator

    monkeypatch.setenv("DFY_TEST_MODE", "1")
    app = SimpleNamespace(_voice_player=object())
    vc = VoiceCoordinator(app, lambda: object(), ".")
    assert vc.barge_in_voice() is False


def test_live_bridge_has_no_qt_import():
    """live_voice_bridge.py 禁止导入 PySide6/Qt（纯逻辑层）。"""
    import ast
    path = os.path.join(BASE, "petcore", "voice", "live_voice_bridge.py")
    tree = ast.parse(open(path, "r", encoding="utf-8").read())
    for node in ast.walk(tree):
        mods = []
        if isinstance(node, ast.Import):
            mods = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            mods = [node.module or ""]
        for nm in mods:
            assert not nm.startswith(("PySide6", "PyQt5", "PyQt6")), \
                "live_voice_bridge 不应导入 Qt: %s" % nm
