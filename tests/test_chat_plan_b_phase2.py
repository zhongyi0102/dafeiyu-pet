# -*- coding: utf-8 -*-
"""Phase 2 单元测试：短语音 vs 翻唱 MusicCard 分层、MiniPlayerBar 与 AudioArbiter 仲裁。"""
from __future__ import annotations

import os
import wave

os.environ.setdefault("DFY_TEST_MODE", "1")
os.environ.setdefault("DFY_BUNDLE_DIR", r"E:\dafeiyu-pet")


def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _make_dummy_wav(path: str, sec: float = 1.0) -> str:
    sr = 8000
    n = max(1, int(sr * sec))
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(b"\x00\x00" * n)
    return path


class _FakeMusicBackend:
    def __init__(self, *, supports_volume: bool = True):
        self.supports_volume = supports_volume
        self.playing = False
        self.paused = False
        self.volume = 0.8
        self.pos = 0
        self.dur = 180000
        self.path = ""
        self.end_flag = False

    def play_file(self, path: str) -> bool:
        self.path = path
        self.playing = True
        self.paused = False
        self.pos = 0
        self.end_flag = False
        return True

    def pause(self) -> bool:
        if self.playing:
            self.playing = False
            self.paused = True
            return True
        return False

    def resume(self) -> bool:
        if self.paused:
            self.paused = False
            self.playing = True
            return True
        return False

    def stop(self) -> None:
        self.playing = False
        self.paused = False
        self.pos = 0

    def seek_ms(self, ms: int) -> None:
        self.pos = max(0, int(ms))

    def set_volume(self, vol: float) -> None:
        self.volume = float(vol)

    def is_playing(self) -> bool:
        return self.playing

    def is_paused(self) -> bool:
        return self.paused

    def position_ms(self) -> int:
        return self.pos

    def duration_ms(self) -> int:
        return self.dur

    def is_end_of_media(self) -> bool:
        return self.end_flag


def test_audio_arbiter_ducking_fallback_and_call_preemption():
    from petcore.chat.audio_arbiter import AudioArbiter

    # 1) 支持音量调节：TTS 介入时平滑降音至 ~15%，结束恢复
    b1 = _FakeMusicBackend(supports_volume=True)
    b1.play_file("song.wav")
    arb1 = AudioArbiter(b1, duck_ratio=0.15)
    arb1.set_normal_volume(0.8)
    assert arb1.on_tts_start() == "duck"
    assert abs(b1.volume - 0.12) < 1e-6
    assert b1.is_playing() is True
    assert arb1.on_tts_end() == "unduck"
    assert abs(b1.volume - 0.8) < 1e-6

    # 2) 不支持音量调节：TTS 介入暂停，结束后若用户未手动暂停则恢复
    b2 = _FakeMusicBackend(supports_volume=False)
    b2.play_file("song.wav")
    arb2 = AudioArbiter(b2)
    assert arb2.on_tts_start() == "pause"
    assert b2.is_paused() is True
    assert arb2.on_tts_end() == "resume"
    assert b2.is_playing() is True

    # 若用户在 TTS 期间手动暂停，TTS 结束不自动恢复
    assert arb2.on_tts_start() == "pause"
    arb2.on_music_user_paused()
    assert arb2.on_tts_end() == "noop"
    assert b2.is_paused() is True

    # 3) 语音通话最高优先级：强制暂停音乐，挂断后保持暂停由用户手动恢复
    b3 = _FakeMusicBackend(supports_volume=True)
    b3.play_file("song.wav")
    arb3 = AudioArbiter(b3)
    assert arb3.on_call_start() == "paused"
    assert b3.is_paused() is True
    assert arb3.can_start_music() is False
    assert arb3.on_music_play_requested() is False
    assert arb3.on_call_end() == "kept_paused"
    assert b3.is_paused() is True
    assert arb3.can_start_music() is True


def test_voice_vs_music_card_layering(tmp_path):
    _app()
    from petcore.chat.music_card import MUSIC_CARD_MAX_W, MUSIC_CARD_MIN_W
    from petcore.chat.music_player import is_cover_audio_message
    from petcore.chat.widgets import ChatBubble

    tts_wav = _make_dummy_wav(str(tmp_path / "tts_reply.wav"), sec=2.0)
    cover_wav = _make_dummy_wav(str(tmp_path / "晴天_翻唱.wav"), sec=3.0)

    assert is_cover_audio_message("今天天气真好", tts_wav, 2.0) is False
    assert is_cover_audio_message("🎵 晴天 - 周杰伦", cover_wav, 180.0) is True
    assert is_cover_audio_message("", cover_wav, 180.0) is True

    # 短语音气泡：仍使用紧凑语音条（无 music_card）
    b_tts = ChatBubble("assistant", "早安呀", voice_path=tts_wav, voice_sec=2.0, voice_text="早安呀")
    assert getattr(b_tts, "music_card", None) is None
    assert getattr(b_tts, "wave_bar", None) is not None

    # 翻唱消息：渲染独立 MusicCardWidget，宽度夹在 [280, 420]
    b_song = ChatBubble("assistant", "🎵 晴天 - 周杰伦", voice_path=cover_wav, voice_sec=210.0, voice_text="故事的小黄花")
    card = getattr(b_song, "music_card", None)
    assert card is not None
    assert card.minimumWidth() == MUSIC_CARD_MIN_W == 280
    assert card.maximumWidth() == MUSIC_CARD_MAX_W == 420
    card.apply_width_for_viewport(420)
    assert card.width() == int(420 * 0.86)
    card.apply_width_for_viewport(560)
    assert card.width() == MUSIC_CARD_MAX_W

    b_tts.close()
    b_song.close()


def test_mini_player_bar_and_music_card_sync(tmp_path):
    _app()
    from petcore.chat.music_card import MusicCardWidget
    from petcore.chat.music_player import MINI_PLAYER_H, PROGRESS_TICK_MS, MiniPlayerBar

    wav = _make_dummy_wav(str(tmp_path / "稻香_翻唱.wav"), sec=2.0)
    backend = _FakeMusicBackend(supports_volume=True)
    mini = MiniPlayerBar(backend=backend)
    assert mini.height() == MINI_PLAYER_H == 48
    assert 250 <= PROGRESS_TICK_MS <= 500
    assert mini.isHidden()

    card = MusicCardWidget(wav, title="🎵 稻香 - 周杰伦", duration_sec=180.0)
    mini.state_changed.connect(card.sync_playback)

    assert mini.play_track(wav, title="稻香 - 周杰伦", duration_sec=180.0) is True
    assert not mini.isHidden()
    assert mini.play_btn.text() == "⏸"
    assert card.play_btn.text() == "⏸"

    # 松手 Seek 与单曲循环同步
    mini.seek_ms(45000)
    assert backend.pos == 45000
    assert mini.toggle_loop() is True
    assert card.loop_btn.property("active") == "true"

    # 暂停 / 关闭收起
    mini.toggle_play_pause()
    assert mini.play_btn.text() == "▶"
    assert card.play_btn.text() == "▶"
    mini.stop_and_hide()
    assert mini.isHidden()
    card.close()
    mini.close()
