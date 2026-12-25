# -*- coding: utf-8 -*-
"""touch_reactions.py — 桌宠触摸互动（摸头/戳脸/抚摸/点击/喂食）<10ms 瞬响真人微反应（无 Qt）。

保护策略：
  1. 严格白名单：仅使用纯净无上下文的 0-UVR 真人短应声/轻笑，绝不播放播客残句。
  2. 冷却保护：默认 3.5 秒冷却，连点/抚摸不刷屏不吵人。
  3. 静默保护：DFY_TEST_MODE=1、语音未启用、免打扰时段、会议/全屏静默、正在播放聊天语音或翻唱时自动跳过。
"""
from __future__ import annotations

import os
import random
import time

# 经人工听检的纯净 0-UVR 李诗雅短应声/轻笑白名单（不含任何上下文残句）
CLEAN_TOUCH_CLIPS: dict[str, tuple[str, ...]] = {
    "head_pat": ("laugh_xixi.wav", "laugh_taihao.wav", "laugh_zhenbang.wav"),
    "stroke": ("laugh_xixi.wav", "think_wojue.wav", "laugh_taihao.wav"),
    "feed": ("laugh_zhenbang.wav", "laugh_taihao.wav", "laugh_xixi.wav"),
    "poke": ("think_jinguo.wav", "think_wojue.wav", "laugh_xixi.wav"),
    "click": ("think_wojue.wav", "think_nage.wav", "think_jinguo.wav", "laugh_xixi.wav"),
}

DEFAULT_COOLDOWN_SEC = 3.5
DEFAULT_VOLUME_SCALE = 0.85


def default_pool_dir() -> str:
    """定位仓库内 voice-server/refs/micro-reactions-lisy 目录。"""
    base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, "voice-server", "refs", "micro-reactions-lisy")


class TouchReactionPlayer:
    """桌宠互动瞬响微反应调度器（纯 Python，无 Qt 依赖）。"""

    def __init__(
        self,
        pool_dir: str | None = None,
        *,
        cooldown_sec: float = DEFAULT_COOLDOWN_SEC,
        clock=None,
    ) -> None:
        self._pool_dir = pool_dir or default_pool_dir()
        self._cooldown_sec = max(0.0, float(cooldown_sec))
        self._clock = clock or time.monotonic
        self._last_ts = -1e9
        self._last_file = ""

    def pick_file(self, kind: str) -> str:
        """按互动类型挑选一个存在的纯净 WAV 路径，避免连续两条重复。"""
        names = CLEAN_TOUCH_CLIPS.get(kind) or CLEAN_TOUCH_CLIPS["click"]
        avail = [
            os.path.join(self._pool_dir, n)
            for n in names
            if os.path.isfile(os.path.join(self._pool_dir, n))
        ]
        if not avail:
            return ""
        non_dup = [p for p in avail if p != self._last_file]
        chosen = random.choice(non_dup if non_dup else avail)
        self._last_file = chosen
        return chosen

    def trigger(self, app, kind: str = "click") -> str:
        """在满足所有静默与冷却门控时立即播放微反应，返回播放的 WAV 路径或空串。"""
        if os.environ.get("DFY_TEST_MODE") == "1":
            return ""
        if app is None:
            return ""

        now = float(self._clock())
        if (now - self._last_ts) < self._cooldown_sec:
            return ""

        # 语音总开关 + 免打扰 + 会议/全屏静默
        try:
            vcfg = app.voice_cfg() if hasattr(app, "voice_cfg") else {}
        except Exception:
            vcfg = {}
        if not vcfg.get("enabled") or not vcfg.get("touch_sound_enabled", False):
            return ""
        for gate_name in ("_in_dnd", "_notification_paused"):
            gate = getattr(app, gate_name, None)
            if callable(gate):
                try:
                    if gate():
                        return ""
                except Exception:
                    pass

        # 翻唱进行中或正在播放语音时不打断
        cw = getattr(app, "chat_window", None) or getattr(app, "chat_win", None)
        if cw is not None and getattr(cw, "_cover_session_id", None):
            return ""
        player = getattr(app, "_voice_player", None)
        if player is None or not hasattr(player, "play_file"):
            return ""
        is_playing = getattr(player, "is_playing", None)
        if callable(is_playing):
            try:
                if is_playing():
                    return ""
            except Exception:
                pass

        path = self.pick_file(kind)
        if not path:
            return ""
        vol = max(10, min(100, int(round(int(vcfg.get("volume", 80)) * DEFAULT_VOLUME_SCALE))))
        try:
            player.play_file(path, volume=vol)
            self._last_ts = now
            return path
        except Exception:
            return ""
