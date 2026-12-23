# -*- coding: utf-8 -*-
"""audio_arbiter.py — 聊天音频抢占仲裁器（语音通话 > 短语音 TTS > 翻唱音乐）。"""
from __future__ import annotations

from typing import Any

DUCK_VOLUME_RATIO = 0.15


class AudioArbiter:
    """三层音频优先级仲裁器：CALL > TTS > MUSIC。

    - TTS 介入：音乐若在播放，支持音量调节则平滑降至 ~15%（Ducking），
      否则暂停并在 TTS 结束后仅当用户未手动暂停时恢复。
    - 语音通话介入：强制暂停音乐，挂断后保留在 Mini-Player 由用户手动恢复。
    """

    def __init__(self, music_backend: Any = None, *, duck_ratio: float = DUCK_VOLUME_RATIO):
        self._music = music_backend
        self.duck_ratio = max(0.05, min(0.5, float(duck_ratio)))
        self.call_active = False
        self.tts_active = False
        self.music_user_paused = False
        self.music_ducked = False
        self._paused_by_tts = False
        self._paused_by_call = False
        self._normal_volume = 0.8

    def attach_music_backend(self, backend: Any) -> None:
        self._music = backend

    def set_normal_volume(self, vol: float) -> None:
        self._normal_volume = max(0.0, min(1.0, float(vol)))
        if self._music is not None and not self.music_ducked:
            self._apply_volume(self._normal_volume)

    def _supports_volume(self) -> bool:
        if self._music is None:
            return False
        return bool(getattr(self._music, "supports_volume", False)) and callable(
            getattr(self._music, "set_volume", None)
        )

    def _apply_volume(self, vol: float) -> None:
        if self._music is None:
            return
        fn = getattr(self._music, "set_volume", None)
        if callable(fn):
            try:
                fn(max(0.0, min(1.0, float(vol))))
            except Exception:
                pass

    def _is_music_playing(self) -> bool:
        if self._music is None:
            return False
        fn = getattr(self._music, "is_playing", None)
        try:
            return bool(fn()) if callable(fn) else False
        except Exception:
            return False

    def _pause_music(self) -> bool:
        if self._music is None:
            return False
        fn = getattr(self._music, "pause", None)
        try:
            return bool(fn()) if callable(fn) else False
        except Exception:
            return False

    def _resume_music(self) -> bool:
        if self._music is None:
            return False
        fn = getattr(self._music, "resume", None)
        try:
            return bool(fn()) if callable(fn) else False
        except Exception:
            return False

    def can_start_music(self) -> bool:
        """语音通话进行中禁止音乐抢占播放。"""
        return not self.call_active

    def on_music_play_requested(self) -> bool:
        """用户主动播放/恢复音乐时调用。返回是否允许播放。"""
        if self.call_active:
            return False
        self.music_user_paused = False
        self._paused_by_call = False
        self._paused_by_tts = False
        if self.tts_active and self._supports_volume():
            self.music_ducked = True
            self._apply_volume(self._normal_volume * self.duck_ratio)
        else:
            self.music_ducked = False
            self._apply_volume(self._normal_volume)
        return True

    def on_music_user_paused(self) -> None:
        self.music_user_paused = True
        self._paused_by_tts = False

    def on_music_stopped(self) -> None:
        self.music_user_paused = False
        self.music_ducked = False
        self._paused_by_tts = False
        self._paused_by_call = False
        self._apply_volume(self._normal_volume)

    def on_tts_start(self) -> str:
        """短语音 TTS 开始播放。返回采取的动作：'duck' / 'pause' / 'noop'。"""
        self.tts_active = True
        if self.call_active or not self._is_music_playing():
            return "noop"
        if self._supports_volume():
            self.music_ducked = True
            self._apply_volume(self._normal_volume * self.duck_ratio)
            return "duck"
        if self._pause_music():
            self._paused_by_tts = True
            return "pause"
        return "noop"

    def on_tts_end(self) -> str:
        """短语音 TTS 结束。返回采取的动作：'unduck' / 'resume' / 'noop'。"""
        self.tts_active = False
        if self.call_active:
            self.music_ducked = False
            self._paused_by_tts = False
            return "noop"
        if self.music_ducked:
            self.music_ducked = False
            self._apply_volume(self._normal_volume)
            return "unduck"
        if self._paused_by_tts:
            self._paused_by_tts = False
            if not self.music_user_paused:
                self._resume_music()
                return "resume"
        return "noop"

    def on_call_start(self) -> str:
        """全双工语音通话开始：强制暂停音乐。"""
        self.call_active = True
        self.music_ducked = False
        self._paused_by_tts = False
        self._apply_volume(self._normal_volume)
        if self._is_music_playing():
            if self._pause_music():
                self._paused_by_call = True
                return "paused"
        return "noop"

    def on_call_end(self) -> str:
        """语音通话挂断：保留在 Mini-Player，由用户手动恢复（不自动续播）。"""
        self.call_active = False
        was_paused = self._paused_by_call
        self._paused_by_call = False
        return "kept_paused" if was_paused else "noop"
