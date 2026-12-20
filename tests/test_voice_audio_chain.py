# -*- coding: utf-8 -*-
"""语音全链路测试：真实 WAV 时长、缓存防碰撞、真流式零吞字播放。"""
import io
import os
import sys
import wave

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)


def _make_wav_bytes(sr, nframes, channels=1):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(b"\x00\x00" * nframes * channels)
    return buf.getvalue()


class TestVoiceDurationAndCache:
    def test_32k_wav_真实时长准确(self):
        from petcore.voice.coordinator import _wav_duration_sec
        wav = _make_wav_bytes(32000, 32000 * 5, channels=1)
        sec = _wav_duration_sec(wav)
        assert abs(sec - 5.0) < 0.01, f"32kHz 5 秒音频算成 {sec}"

    def test_40k_立体声_wav_真实时长准确(self):
        from petcore.voice.coordinator import _wav_duration_sec
        wav = _make_wav_bytes(40000, 40000 * 3, channels=2)
        sec = _wav_duration_sec(wav)
        assert abs(sec - 3.0) < 0.01, f"40kHz 立体声 3 秒算成 {sec}"

    def test_48k_wav_真实时长准确(self):
        from petcore.voice.coordinator import _wav_duration_sec
        wav = _make_wav_bytes(48000, 48000 * 4, channels=1)
        sec = _wav_duration_sec(wav)
        assert abs(sec - 4.0) < 0.01

    def test_缓存文件名同毫秒不覆盖(self, tmp_path):
        from petcore.voice.coordinator import _unique_voice_path
        p1 = _unique_voice_path(str(tmp_path))
        open(p1, "wb").write(b"1")
        p2 = _unique_voice_path(str(tmp_path))
        open(p2, "wb").write(b"2")
        assert p1 != p2
        assert os.path.exists(p1) and os.path.exists(p2)


class TestTrueStreamFeeder:
    def test_feeder_push_and_stop(self):
        from petcore.voice import tts as pv
        f = pv._PcmStreamFeeder(sample_rate=32000, volume=80)
        f.push(b"\x01\x00" * 100)
        f.push(b"\x02\x00" * 50)
        assert len(f._buf) == 300
        f.finish()
        assert f._eof is True
        f.stop()
        assert f._stopped is True
        assert len(f._buf) == 0

    def test_无Qt后端时流式回退整句不中途打断(self, monkeypatch):
        """无 QAudioSink 时必须整句一次性播放，绝不能像旧版那样每块 setSource 掐断吞字。"""
        from petcore.voice import tts as pv

        played = []

        class DummyPlayer:
            _last_ok_ts = 0.0
            _stream_feeder = None

            def _stop_stream_feeder(self):
                pass

            def _play_bytes(self, wav_bytes, volume):
                played.append((len(wav_bytes), volume))

        def fake_stream(url, text, timeout=60, on_chunk=None, emotion=""):
            c1 = b"\x00\x00" * 20000
            c2 = b"\x00\x00" * 20000
            c3 = b"\x00\x00" * 20000
            for c in (c1, c2, c3):
                if on_chunk:
                    on_chunk(c, 32000)
            return c1 + c2 + c3, 32000, ""

        monkeypatch.setattr(pv, "gptsovits_tts_stream", fake_stream)
        monkeypatch.setattr(pv, "_start_feeder_on_gui", lambda *a, **kw: None)

        p = DummyPlayer()
        pv._stream_and_play(p, {"gpt_url": "http://127.0.0.1:9882", "volume": 75}, "你好呀")
        assert len(played) == 1, f"回退模式应只播 1 次整句，实际播了 {len(played)} 次"
        assert played[0][0] == 120000 + 44
        assert played[0][1] == 75


class TestSingVoiceNoTextLeak:
    def test_点歌命中歌词时直接进翻唱不弹纯文字歌词气泡(self):
        """点歌命中歌词直出时，不应被 typing_pace 拦住并在屏上残留纯文字歌词气泡。"""
        from petcore.chat.requests import ChatRequestDomain
        import logging
        import time

        bubbles = []
        gen_calls = []

        class DummyPet:
            cfg = {"voice": {"enabled": True, "chat_voice_reply": True, "engine": "yin1"}}
            def voice_cfg(self): return dict(self.cfg["voice"])
            def set_work_state(self, s): pass
            def _chat_cfg(self): return ("", "k", "m")

        class DummyChat(ChatRequestDomain):
            def __init__(self):
                self.pet = DummyPet()
                self.busy = True
                self._turn_user_text = "唱一首我不难过"
                self._turn_is_sing = self._resolve_turn_is_sing(self._turn_user_text)
                self._turn_voice_mode = self._resolve_turn_voice_mode(self._turn_is_sing)
                self._sing_query = "我不难过"
                self._sing_lyrics = "又站在你家的门口\n我们重复沉默"
                self.current_bubble = None
                self.current_text = ""
                self._pace_open = False
                self._pace_pending = "又站在你家的门口"
                self._pace_deferred = None
                self._pace_deadline = 0.0
                self._pace_t0 = None
                self._pace_timer = None
                self._chat_runtime = {"log": lambda *a: None, "logging": logging, "time": time}
            def _hide_typing(self): pass
            def _finish_busy(self): self.busy = False
            def _add_bubble(self, role, text):
                bubbles.append((role, text))
                return type("B", (), {"set_text": lambda s, t: None})()
            def _scroll_bottom_if_follow(self): pass
            def _gen_voice_bubble(self, text, sing_query="", emotion=""):
                gen_calls.append((sing_query, emotion, text))

        c = DummyChat()
        # 1) _pace_open_gate 在 is_sing=True 时绝不能建纯文字 assistant 气泡
        c._pace_open_gate()
        assert not bubbles, f"唱歌模式下 _pace_open_gate 不应建纯文字气泡: {bubbles}"
        # 2) _on_done 必须直接走翻唱分支
        c._on_done("又站在你家的门口\n我们重复沉默", None)
        assert len(gen_calls) == 1 and gen_calls[0][0] == "我不难过"
        assert not bubbles, f"翻唱入口不应残留纯文字气泡: {bubbles}"


def test_lyrics_full_not_truncated(monkeypatch):
    """build_sing_text 默认返回完整歌词，不再截断在 16 行。"""
    from petcore.island import lyrics

    fake_lrc = "\n".join(f"[00:{i:02d}.00]这是第{i + 1}句完整的测试歌词内容" for i in range(36))
    monkeypatch.setattr(
        lyrics, "search_gd",
        lambda q, limit=10, timeout=None: [{"id": 1, "name": "我不难过", "artist": "孙燕姿"}],
    )
    monkeypatch.setattr(lyrics, "fetch_gd_lyric", lambda sid, timeout=None: fake_lrc)

    text, name, artist = lyrics.build_sing_text("我不难过")
    assert name == "我不难过"
    assert artist == "孙燕姿"
    assert len(text.splitlines()) == 36


def test_lyrics_rank_prefers_female_singer():
    """未指定歌手时优先女歌手并降权 Live/伴奏；显式指定男歌手时尊重用户输入。"""
    from petcore.island import lyrics

    candidates = [
        {"name": "我不难过", "singer": "李荣浩"},
        {"name": "我不难过 (Live)", "singer": "孙燕姿"},
        {"name": "我不难过", "singer": "孙燕姿"},
        {"name": "我不难过 (伴奏)", "singer": "孙燕姿"},
    ]
    ranked = lyrics._rank_songs(candidates, "我不难过", artist_key="singer")
    assert ranked[0]["name"] == "我不难过"
    assert ranked[0]["singer"] == "孙燕姿"

    ranked_explicit = lyrics._rank_songs(candidates, "我不难过 李荣浩", artist_key="singer")
    assert ranked_explicit[0]["singer"] == "李荣浩"


def test_voice_card_lyrics_scrollable():
    """语音卡片展开长歌词时应使用只读可滚动文本框并封顶高度。"""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QPlainTextEdit, QVBoxLayout, QWidget

    from petcore.chat.voice_card import VoiceCardMixin

    app = QApplication.instance() or QApplication([])
    assert app is not None

    class DummyCard(QWidget, VoiceCardMixin):
        def __init__(self, text):
            super().__init__()
            lay = QVBoxLayout(self)
            self.voice_ctrl = QWidget(self)
            lay.addWidget(self.voice_ctrl)
            self._voice_text = text
            self.voice_text_area = None

    long_lyrics = "\n".join(f"第{i + 1}行：又站在你家的门口，我们重复沉默" for i in range(45))
    card = DummyCard(long_lyrics)
    card._toggle_voice_text()

    area = card.voice_text_area
    assert isinstance(area, QPlainTextEdit)
    assert area.isReadOnly()
    assert area.toPlainText() == long_lyrics
    assert area.height() <= 220
    assert area.verticalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAsNeeded
    card.close()


def test_start_chat_stream_non_blocking():
    """按下 Enter 触发 _start_chat_stream 时不能在 GUI 线程阻塞等待网络请求。"""
    import time
    from types import SimpleNamespace
    from PySide6.QtWidgets import QApplication, QWidget

    from petcore.chat.requests import ChatRequestDomain

    app = QApplication.instance() or QApplication([])
    assert app is not None

    launched = []

    class DummyWin(QWidget, ChatRequestDomain):
        def __init__(self):
            super().__init__()
            self.pet = SimpleNamespace(_chat_cfg=lambda: ("http://x", "k", "m"))
            self.busy = True
            self._stop_seen = False
            self.worker = None
            self._chat_runtime = {"log": lambda *a, **k: None, "logging": SimpleNamespace(WARNING=30)}

        def _set_usage_label(self, _):
            pass

        def _build_request_messages(self):
            time.sleep(0.25)
            return [{"role": "user", "content": "hi"}]

        def _launch_chat_stream(self, messages, key):
            launched.append((messages, key))

        def _on_failed(self, msg):
            launched.append(("ERR", msg))

    win = DummyWin()
    t0 = time.monotonic()
    win._start_chat_stream()
    dt = time.monotonic() - t0
    # Enter 后必须立刻返回 GUI 事件循环，而不是等 250ms
    assert dt < 0.1, f"_start_chat_stream 阻塞了 GUI 线程: {dt:.3f}s"

    # 等待后台线程完成并投递回 GUI 线程
    deadline = time.monotonic() + 2.0
    while not launched and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert len(launched) == 1 and launched[0][0] == [{"role": "user", "content": "hi"}]
    win.close()


def test_rvc_valley_split_avoids_mid_note():
    """RVC 分段应在静音/换气低谷处切缝，避免一刀切在长高音中间。"""
    import importlib.util
    import numpy as np

    rvc_cli = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools", "rvc_convert_cli.py")
    spec = importlib.util.spec_from_file_location("rvc_cli_mod", rvc_cli)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    sr = 16000
    t = np.arange(sr * 25, dtype=np.float32) / sr
    audio = 0.5 * np.sin(2 * np.pi * 440 * t)
    # 在 10.6s ~ 11.0s 放入一个换气静音低谷，12.0s 处是满音量长音
    audio[int(10.6 * sr):int(11.0 * sr)] = 0.0
    spans = mod._split(audio, sr, 12.0)
    assert len(spans) >= 2
    first_cut_sec = spans[0][1] / float(sr)
    assert 10.5 <= first_cut_sec <= 11.1, f"切点应落在换气低谷，实际={first_cut_sec:.2f}s"


def test_cover_soft_limit_tames_peaks():
    """透明软拐点限幅：knee 以下无染色，高音瞬态尖峰平滑压在 ceil 以下。"""
    import numpy as np
    from petcore.voice import cover

    x = np.array([-1.5, -0.95, -0.5, 0.0, 0.5, 0.95, 1.5], dtype=np.float32)
    y = cover._soft_limit(x, knee=0.80, ceil=0.92)
    assert np.allclose(y[2:5], x[2:5], atol=1e-6)
    assert float(np.max(np.abs(y))) <= 0.92 + 1e-6


def test_chat_range_changed_auto_follows_bottom():
    """发消息/插入语音占位条导致滚动区 rangeChanged 时，跟随态自动贴底、翻历史态不乱拽。"""
    from types import SimpleNamespace
    from petcore.chat import ChatWindow

    class FakeSB:
        def __init__(self, v):
            self._v = v

        def value(self):
            return self._v

        def setValue(self, v):
            self._v = v

    sb = FakeSB(300)
    updated = []
    win = SimpleNamespace(
        _follow_tail=True,
        _last_scroll_value=300,
        scroll=SimpleNamespace(verticalScrollBar=lambda: sb),
        _update_scroll_btn=lambda: updated.append(sb.value()),
    )
    # 1) 跟随态：高度从 300 涨到 460 -> 立即自动贴底到 460
    ChatWindow._on_scroll_range_changed(win, 0, 460)
    assert sb.value() == 460
    assert win._last_scroll_value == 460
    assert updated[-1] == 460

    # 2) 用户向上翻历史（_follow_tail=False）：高度再涨到 580 -> 不强行拽回底部
    win._follow_tail = False
    sb.setValue(120)
    ChatWindow._on_scroll_range_changed(win, 0, 580)
    assert sb.value() == 120


def test_chat_worker_retries_503_and_ssl_error(monkeypatch):
    """ChatWorker 遇到 503 与 SSLError 时自动静默重试，第 3 次成功不抛错。"""
    import requests
    from types import SimpleNamespace
    from petcore import http_client
    from petcore.chat.workers import ChatWorker

    calls = []

    def fake_post(url, payload, key=None, timeout=None, stream=False):
        calls.append(len(calls) + 1)
        if len(calls) == 1:
            return SimpleNamespace(status_code=503, text="high demand", close=lambda: None)
        if len(calls) == 2:
            raise requests.exceptions.SSLError("UNEXPECTED_EOF_WHILE_READING")
        return SimpleNamespace(status_code=200, text="ok", close=lambda: None)

    monkeypatch.setattr(http_client, "post_json", fake_post)
    w = ChatWorker([{"role": "user", "content": "hi"}], "k")
    monkeypatch.setattr(w, "_sleep_cancelable", lambda _s: True)
    r = w._post_with_retry("http://example/v1/chat/completions", {"model": "m"})
    assert r is not None and r.status_code == 200
    assert len(calls) == 3


def test_normal_voice_card_has_no_sing_caption():
    """普通聊天语音条不应写死「🎵 唱给你听」，点歌/念台词才保留该标题。"""
    from types import SimpleNamespace
    from petcore.chat.audio import ChatAudioDomain

    recorded = []

    class Dummy(ChatAudioDomain):
        def __init__(self, is_sing):
            self._is_sing = is_sing
            self._pending_voice_text = "晚上好"
            self._pending_voice_usage = None
            self._voice_session_id = "s1"
            self.current_id = "s1"
            self._chat_runtime = {"log": lambda *a, **k: None, "logging": SimpleNamespace(WARNING=30)}

        def _drop_voice_pending_bubble(self):
            pass

        def _voice_switch_to_origin(self, o, n):
            return False

        def _voice_restore_user_session(self, sw, n):
            pass

        def _voice_show_text_decision(self):
            return (self._is_sing, self._is_sing)

        def append_external(self, role, text, voice_path="", voice_sec=0.0, voice_text=""):
            recorded.append((text, voice_text))
            return {"role": role, "content": text, "voice": voice_path}

        def _voice_append_text(self, *a):
            pass

        def _voice_text_mode_only(self, *a):
            pass

    Dummy(False)._on_voice_ready("a.wav", 3.0, "", "晚上好")
    Dummy(True)._on_voice_ready("b.wav", 3.0, "", "歌词")
    assert recorded == [("", "晚上好"), ("\U0001F3B5 唱给你听", "晚上好")]


def test_append_external_allows_empty_text_with_voice_path():
    """回归：普通语音回复标题为空字符串时，append_external 不能把语音条吞掉。"""
    from petcore.chat import message_view

    bubbles = []

    class FakeChat:
        def __init__(self):
            self.messages = []
            self.saved = False

        def _current_session(self):
            return {"id": "s1"}

        def _add_bubble(self, role, text, **kw):
            bubbles.append((role, text, kw))

        def save_history(self):
            self.saved = True

        def _update_empty_state(self):
            pass

    fc = FakeChat()
    msg = message_view.append_external(
        fc, "assistant", "", voice_path="a.wav", voice_sec=4.2, voice_text="你好呀",
    )
    assert msg is not None
    assert msg["voice"] == "a.wav"
    assert msg["voice_text"] == "你好呀"
    assert len(fc.messages) == 1
    assert len(bubbles) == 1
    assert bubbles[0][2]["voice_path"] == "a.wav"
    assert message_view.append_external(fc, "assistant", "   ") is None


def test_voice_coordinator_stream_play_and_save(tmp_path):
    """stream_play=True 时边推流播放边攒 PCM，结束后落盘有效 WAV 供语音条回放。"""
    import os
    from types import SimpleNamespace
    from petcore.voice import tts as pet_voice
    from petcore.voice.coordinator import VoiceCoordinator

    pushed = []
    finished = []

    class FakeFeeder:
        def push(self, chunk):
            pushed.append(chunk)

        def finish(self):
            finished.append(True)

    pcm_chunk1 = b"\x00\x01" * 16000   # 0.5s @ 32kHz
    pcm_chunk2 = b"\x00\x02" * 16000   # 0.5s @ 32kHz

    def fake_stream(url, text, timeout=None, on_chunk=None, emotion=""):
        on_chunk(pcm_chunk1, 32000)
        on_chunk(pcm_chunk2, 32000)
        return pcm_chunk1 + pcm_chunk2, 32000, ""

    fake_voice = SimpleNamespace(
        strip_actions=lambda s: s,
        gptsovits_tts_stream=fake_stream,
        _start_feeder_on_gui=lambda p, sr, vol: FakeFeeder(),
        pcm_to_wav=pet_voice.pcm_to_wav,
        synthesize=lambda cfg, t, emotion="": (None, "should not be called"),
    )
    fake_app = SimpleNamespace(
        voice_cfg=lambda: {
            "enabled": True, "engine": "yin1", "stream": True,
            "gpt_url": "http://127.0.0.1:9882", "volume": 80, "timeout": 25,
            "chat_voice_autoplay": True,
        },
        _voice_player=object(),
    )

    vc = VoiceCoordinator(fake_app, lambda: fake_voice, str(tmp_path))
    path, sec, err = vc.make_voice_file("你好呀", stream_play=True)
    assert err == ""
    assert os.path.isfile(path)
    assert abs(sec - 1.0) < 0.05
    assert len(pushed) == 2 and finished == [True]

    # 配置项 normalize_voice_cfg 正常保留 chat_voice_autoplay
    assert pet_voice.normalize_voice_cfg({})["chat_voice_autoplay"] is True
    assert pet_voice.normalize_voice_cfg({"chat_voice_autoplay": False})["chat_voice_autoplay"] is False


def test_voice_speed_config_and_passthrough():
    """voice.speed 规范化到 0.85~1.10，默认 0.96。"""
    from petcore.voice import tts as pet_voice

    assert pet_voice.normalize_voice_cfg({})["speed"] == 0.96
    assert pet_voice.normalize_voice_cfg({"speed": 0.5})["speed"] == 0.85
    assert pet_voice.normalize_voice_cfg({"speed": 1.8})["speed"] == 1.10
    assert pet_voice.normalize_voice_cfg({"speed": 1.02})["speed"] == 1.02


def test_chat_top_bar_voice_linkage():
    """顶栏自动播放按钮仅在「语音模式 + 语音总开关开」时显示，且点击正确发信号。"""
    from PySide6.QtWidgets import QApplication
    from petcore.chat.topbar import ChatTopBar

    app = QApplication.instance() or QApplication([])
    assert app is not None

    bar = ChatTopBar()
    events = []
    bar.autoplay_changed.connect(lambda v: events.append(v))

    # 1) 文字模式：隐藏自动播放小喇叭
    bar.set_voice_enabled(True)
    bar.set_reply_mode(False)
    assert bar.autoplay_btn.isHidden()

    # 2) 语音模式 + 总开关开：显示 🔊，点击切 🔇 并发信号
    bar.set_reply_mode(True)
    bar.set_autoplay(True)
    assert not bar.autoplay_btn.isHidden()
    assert bar.autoplay_btn.text() == "🔊"
    bar.autoplay_btn.click()
    assert bar.autoplay_btn.text() == "🔇"
    assert events == [False]

    # 3) 设置页关闭语音总开关：顶栏同步隐藏小喇叭并标示“(关)”
    bar.set_voice_enabled(False)
    assert bar.autoplay_btn.isHidden()
    assert "关" in bar.mode_btn.text()
    bar.close()


def test_parallel_memory_and_weather_with_timeout():
    """语义记忆与过期天气并行执行，且超时自动熔断回退本地关键词与旧缓存。"""
    import time
    from types import SimpleNamespace
    from petcore.chat.requests import ChatRequestDomain

    class DummyMemory:
        def __init__(self, delay):
            self.delay = delay

        def system_content(self, base, query="", cfg=None, digest_text=""):
            if cfg is not None:
                time.sleep(self.delay)
                return base + "|SEMANTIC"
            return base + "|KEYWORD"

    class DummyWeather:
        def __init__(self, delay):
            self.delay = delay

        def refresh_blocking(self, city, timeout=1.2):
            time.sleep(self.delay)
            return {"city": city, "temp": 20, "fetched_at": time.time()}

    class DummyChat(ChatRequestDomain):
        def __init__(self, mem_delay, w_delay):
            self.pet = SimpleNamespace(
                cfg={"context_inject": {"dynamic_env": True}, "city": "重庆"},
                memory=DummyMemory(mem_delay),
                state=SimpleNamespace(data=lambda k: {"snapshot": {"city": "重庆", "temp": 11, "fetched_at": 0}}),
                _weather_service=DummyWeather(w_delay),
            )
            self._chat_runtime = {"log": lambda *a, **k: None, "logging": SimpleNamespace(WARNING=30)}

        def _current_user_query(self):
            return "今天冷不冷"

        def _cfg_with_semantic(self):
            return {"semantic": True}

        def _digest_text(self):
            return ""

    # 1) 正常并发：各睡 0.15s，并行应在 <0.28s 内同时拿到语义记忆和新天气
    t0 = time.monotonic()
    sys_c, w = DummyChat(0.15, 0.15)._prepare_system_and_weather("SYS", timeout_sec=0.6)
    dt = time.monotonic() - t0
    assert sys_c == "SYS|SEMANTIC"
    assert w["temp"] == 20
    assert dt < 0.35, f"未并行执行: {dt:.3f}s"

    # 2) 外部接口卡住（1.0s）：0.2s 熔断，回退本地关键词记忆 + 旧天气缓存
    t1 = time.monotonic()
    sys_c2, w2 = DummyChat(1.0, 1.0)._prepare_system_and_weather("SYS", timeout_sec=0.2)
    dt2 = time.monotonic() - t1
    assert sys_c2 == "SYS|KEYWORD"
    assert w2["temp"] == 11
    assert dt2 < 0.5, f"超时未熔断: {dt2:.3f}s"


def test_dnd_blocks_speak_voice_and_remind_voice():
    """免打扰时段拦截外放朗读；提醒语音轻播报受免打扰/开关/翻唱互斥保护。"""
    from types import SimpleNamespace
    from petcore.voice import tts as pet_voice
    from petcore.todo.app_reminders import ReminderDomain
    from petcore.voice.coordinator import VoiceCoordinator

    spoken = []

    class FakePlayer:
        def speak(self, text, emotion=""):
            spoken.append(text)
            return True

    # 1) VoiceCoordinator.speak_voice 免打扰拦截
    app_dnd = SimpleNamespace(_in_dnd=lambda: True, _voice_player=FakePlayer())
    assert VoiceCoordinator(app_dnd, lambda: pet_voice, ".").speak_voice("喝水啦") is False
    assert spoken == []

    app_ok = SimpleNamespace(_in_dnd=lambda: False, _voice_player=FakePlayer())
    assert VoiceCoordinator(app_ok, lambda: pet_voice, ".").speak_voice("喝水啦") is True
    assert spoken == ["喝水啦"]

    # 2) AppReminderDomain._maybe_speak_reminder 互斥保护
    rem_spoken = []

    class DummyRem(ReminderDomain):
        def __init__(self, dnd=False, enabled=True, remind_voice=True, covering=False):
            self._dnd = dnd
            self._vcfg = {"enabled": enabled, "remind_voice": remind_voice}
            self.chat_win = SimpleNamespace(_cover_session_id=("s1" if covering else None))
            self._app_runtime = {"TEST_MODE": False, "log": lambda *a, **k: None,
                                 "logging": SimpleNamespace(DEBUG=10)}

        def _in_dnd(self):
            return self._dnd

        def voice_cfg(self):
            return self._vcfg

        def speak_voice(self, text, emotion=""):
            rem_spoken.append(text)
            return True

    DummyRem(dnd=True)._maybe_speak_reminder("water", "该喝水啦")
    DummyRem(remind_voice=False)._maybe_speak_reminder("water", "该喝水啦")
    DummyRem(covering=True)._maybe_speak_reminder("water", "该喝水啦")
    assert rem_spoken == []

    DummyRem()._maybe_speak_reminder("water", "该喝水啦")
    assert rem_spoken == ["该喝水啦"]

    assert pet_voice.normalize_voice_cfg({})["remind_voice"] is True
    assert pet_voice.normalize_voice_cfg({"remind_voice": False})["remind_voice"] is False


def test_vision_post_retry_and_voice_linkage():
    """看屏遇到 503 静默重试一次成功；结果语音朗读受免打扰/开关保护。"""
    import threading
    from types import SimpleNamespace
    import requests
    from petcore.vision.look_mixin import VisionLookMixin

    calls = []
    spoken = []

    class FakeReqMod:
        exceptions = requests.exceptions

        @staticmethod
        def post(url, headers=None, json=None, timeout=None):
            calls.append(1)
            if len(calls) == 1:
                return SimpleNamespace(status_code=503, text="busy")
            return SimpleNamespace(status_code=200, text="ok")

    class DummyVis(VisionLookMixin):
        def __init__(self, dnd=False):
            self._dnd = dnd
            self.chat_win = SimpleNamespace(_cover_session_id=None)
            self._app_runtime = {
                "TEST_MODE": False,
                "requests": FakeReqMod,
                "time": SimpleNamespace(sleep=lambda _s: None),
                "log": lambda *a, **k: None,
                "logging": SimpleNamespace(WARNING=30, DEBUG=10),
            }

        def _in_dnd(self):
            return self._dnd

        def voice_cfg(self):
            return {"enabled": True, "chat_voice_autoplay": True}

        def speak_voice(self, text, emotion=""):
            spoken.append(text)
            return True

    req = {"cancel": threading.Event()}
    r = DummyVis()._vision_post_with_retry(req, "http://v/chat", {}, {}, 10)
    assert r.status_code == 200 and len(calls) == 2

    DummyVis(dnd=True)._maybe_speak_look_result("你在写代码呀")
    assert spoken == []
    DummyVis(dnd=False)._maybe_speak_look_result("你在写代码呀")
    assert spoken == ["你在写代码呀"]


def test_proactive_say_voice_linkage():
    """主动搭话语音轻播报严格受免打扰、自动播开关与翻唱互斥保护。"""
    from types import SimpleNamespace
    from petcore.proactive.app_proactive import ProactiveDomain

    spoken = []

    class DummyPro(ProactiveDomain):
        def __init__(self, dnd=False, autoplay=True, covering=False):
            self._dnd = dnd
            self._autoplay = autoplay
            self.chat_window = SimpleNamespace(_cover_session_id=("s1" if covering else None))
            self._app_runtime = {"TEST_MODE": False, "log": lambda *a, **k: None,
                                 "logging": SimpleNamespace(DEBUG=10)}

        def _in_dnd(self):
            return self._dnd

        def voice_cfg(self):
            return {"enabled": True, "chat_voice_autoplay": self._autoplay}

        def speak_voice(self, text, emotion=""):
            spoken.append(text)
            return True

    DummyPro(dnd=True)._maybe_speak_proactive("别老盯着屏幕啦")
    DummyPro(autoplay=False)._maybe_speak_proactive("别老盯着屏幕啦")
    DummyPro(covering=True)._maybe_speak_proactive("别老盯着屏幕啦")
    assert spoken == []

    DummyPro()._maybe_speak_proactive("别老盯着屏幕啦")
    assert spoken == ["别老盯着屏幕啦"]


def test_island_cover_progress_sync_and_restore():
    """翻唱阶段同步到灵动岛顶部摘要，结束后自动恢复原摘要。"""
    from types import SimpleNamespace
    from petcore.chat.audio import ChatAudioDomain

    class FakePill:
        def __init__(self):
            self._header_summary = "大肥鱼"

        def set_header_summary(self, text):
            self._header_summary = text

    pill = FakePill()
    c = SimpleNamespace(pet=SimpleNamespace(_island=SimpleNamespace(pill=pill)))
    ChatAudioDomain._sync_island_cover(c, "[2/4] 正在分离人声和伴奏…")
    assert pill._header_summary.startswith("🎵 [2/4]")
    ChatAudioDomain._sync_island_cover(c, None)
    assert pill._header_summary == "大肥鱼"


def test_summary_worker_retry_and_dream_voice(monkeypatch):
    """SummaryWorker 遇到 503 自动重试成功；梦境睡醒语音受免打扰与翻唱互斥保护。"""
    from types import SimpleNamespace
    from petcore import http_client
    from petcore.app.dream import DreamDomain
    from petcore.chat.workers import SummaryWorker

    calls = []

    def fake_post(url, payload, key=None, timeout=None, stream=False):
        calls.append(stream)
        if len(calls) == 1:
            return SimpleNamespace(status_code=503, text="busy", close=lambda: None)
        return SimpleNamespace(status_code=200, text="ok", close=lambda: None)

    monkeypatch.setattr(http_client, "post_json", fake_post)
    sw = SummaryWorker("", [{"role": "user", "content": "hi"}], "k")
    monkeypatch.setattr(sw, "_sleep_cancelable", lambda _s: True)
    r = sw._post_with_retry("http://example/v1/chat/completions", {"model": "m"})
    assert r is not None and r.status_code == 200 and calls == [False, False]

    spoken = []

    class DummyDream(DreamDomain):
        def __init__(self, dnd=False):
            self._dnd = dnd
            self.chat_window = SimpleNamespace(_cover_session_id=None)
            self._app_runtime = {"TEST_MODE": False}

        def _in_dnd(self):
            return self._dnd

        def voice_cfg(self):
            return {"enabled": True, "chat_voice_autoplay": True}

        def speak_voice(self, text, emotion=""):
            spoken.append(text)
            return True

    DummyDream(dnd=True)._maybe_speak_dream("睡醒了…合并了 2 组")
    assert spoken == []
    DummyDream(dnd=False)._maybe_speak_dream("睡醒了…合并了 2 组")
    assert spoken == ["睡醒了…合并了 2 组"]


def test_island_low_battery_and_severe_weather_alerts():
    """灵动岛低电量（<=15%）与恶劣天气轻提醒带冷却且不刷屏。"""
    from types import SimpleNamespace
    from petcore.island import IslandController, IslandWindow

    alerts = []
    fake_win = SimpleNamespace(_pet_gentle_alert=lambda msg: alerts.append(msg))

    # 1) 蓝牙低电量提醒：<=15% 触发一次，重复调用 2 小时冷却内不刷屏
    IslandWindow._maybe_alert_low_battery(fake_win, [{"name": "AirPods", "battery": 12}])
    IslandWindow._maybe_alert_low_battery(fake_win, [{"name": "AirPods", "battery": 10}])
    IslandWindow._maybe_alert_low_battery(fake_win, [{"name": "Mouse", "battery": 85}])
    assert len(alerts) == 1 and "AirPods" in alerts[0] and "12%" in alerts[0]

    # 2) 恶劣天气提醒：暴雨触发一次，6 小时冷却内不重复，普通晴天不触发
    ctl = SimpleNamespace(window=fake_win)
    IslandController._maybe_alert_severe_weather(ctl, {"city": "重庆", "description": "晴", "temperature": 22})
    assert len(alerts) == 1
    IslandController._maybe_alert_severe_weather(ctl, {"city": "重庆", "description": "大暴雨", "temperature": 18})
    IslandController._maybe_alert_severe_weather(ctl, {"city": "重庆", "description": "大暴雨", "temperature": 18})
    assert len(alerts) == 2 and "暴雨" in alerts[1]


def test_proactive_screen_and_typing_pace_survive_migrate():
    """主动看屏与打字节奏配置经 migrate_and_validate 后不能被丢弃（防重启重置关闭）。"""
    from petcore.config.validate import migrate_and_validate

    raw = {
        "config_version": 2,
        "proactive_screen": {"enabled": True, "mode": "active", "cooldown_sec": 180, "daily_cap": 20},
        "proactive_screen_state": {"used_today": 3},
        "typing_pace": {"enabled": False},
    }
    cfg, _changed, _issues = migrate_and_validate(raw)
    assert cfg["proactive_screen"]["enabled"] is True
    assert cfg["proactive_screen"]["mode"] == "active"
    assert cfg["proactive_screen"]["cooldown_sec"] == 180
    assert cfg["proactive_screen_state"]["used_today"] == 3
    assert cfg["typing_pace"]["enabled"] is False


def test_voice_coordinator_auto_boot_and_topbar_status(monkeypatch, tmp_path):
    """speak_voice 在 9882 未启动时自动后台拉起并在就绪后朗读；顶栏状态可点触发信号。"""
    from types import SimpleNamespace
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    from petcore.voice import tts as pet_voice
    from petcore.chat.topbar import ChatTopBar
    from petcore.voice.coordinator import VoiceCoordinator

    app = QApplication.instance() or QApplication([])
    assert app is not None

    # 1) speak_voice 检测到 9882 未运行 → 触发 ensure_voice_service_async，就绪后回调 speak
    booted = []
    spoken = []
    fake_player = SimpleNamespace(speak=lambda text, emotion="": (spoken.append((text, emotion)), True)[1])
    fake_pet = SimpleNamespace(
        cfg={},
        _in_dnd=lambda: False,
        _voice_player=fake_player,
        voice_cfg=lambda: {"enabled": True, "engine": "yin1", "gpt_url": "http://127.0.0.1:9882"},
    )
    vc = VoiceCoordinator(fake_pet, lambda: pet_voice, str(tmp_path))
    monkeypatch.setattr(vc, "_service_reachable", lambda _cfg, _eng: False)
    monkeypatch.setattr(
        vc,
        "ensure_voice_service_async",
        lambda on_ready=None: (booted.append(True), on_ready(True) if callable(on_ready) else None, True)[2],
    )
    ok = vc.speak_voice("起来活动一下啦", emotion="开心")
    assert ok is True
    assert booted == [True]
    assert spoken == [("起来活动一下啦", "开心")]

    # 2) ChatTopBar.set_voice_service_state 状态切换与 offline 点击发信号
    bar = ChatTopBar()
    clicked = []
    bar.voice_status_clicked.connect(lambda: clicked.append(True))

    bar.set_voice_service_state("ready")
    assert "语音就绪" in bar.sub.text()
    bar.set_voice_service_state("loading")
    assert "预热中" in bar.sub.text()
    bar.set_voice_service_state("offline")
    assert "未启动" in bar.sub.text()
    assert bar.sub.cursor().shape() == Qt.CursorShape.PointingHandCursor

    ev = QMouseEvent(
        QEvent.Type.MouseButtonRelease,
        QPointF(4, 4),
        QPointF(4, 4),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    bar.eventFilter(bar.sub, ev)
    assert clicked == [True]

    bar.set_voice_service_state("")
    assert bar.sub.text() == "在线"
    assert bar.sub.cursor().shape() == Qt.CursorShape.ArrowCursor
    bar.close()
