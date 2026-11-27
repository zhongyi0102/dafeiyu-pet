# -*- coding: utf-8 -*-
"""打字节奏：按最终回复的字数算一个「目标展示时长」，让回复不瞬间蹦出来。

纯函数模块：不依赖 Qt、不读写配置、不感知窗口状态，方便单测。

公式（沿用 dsh-proactive-chat 的实测经验值）：

    每字 120ms，±15% 随机浮动；最短 0.8 秒，最长 12 秒
    额外等待 = max(0, 目标时长 - 模型已生成的耗时)

只统计**非空白 Unicode 字符**：换行、空格、全角空格都不算「字」，
否则多行回复会被算得过长。
"""
import random

PER_CHAR_MS = 120           # 每字多少毫秒
JITTER = 0.15               # 随机浮动 ±15%
MIN_MS = 800                # 目标时长下限（秒级：0.8s）
MAX_MS = 12000              # 目标时长上限（12s）


def visible_chars(text):
    """非空白字符数（换行 / 空格 / 制表符 / 全角空格都不计）。"""
    try:
        return sum(1 for c in str(text or "") if not c.isspace())
    except Exception:
        return 0


def target_ms(text, rng=None):
    """按字符数算目标展示时长（毫秒）。

    rng 可注入（测试用固定 seed）：只用它的 uniform(-JITTER, JITTER)。
    """
    n = visible_chars(text)
    base = PER_CHAR_MS * n
    r = rng if rng is not None else random
    try:
        f = 1.0 + float(r.uniform(-JITTER, JITTER))
    except Exception:
        f = 1.0
    ms = int(round(base * f))
    if ms < MIN_MS:
        return int(MIN_MS)
    if ms > MAX_MS:
        return int(MAX_MS)
    return ms


def extra_wait_ms(text, elapsed_ms, rng=None):
    """模型已用 elapsed_ms，还需再等多久（毫秒）。

    已耗时超过目标时长时返回 0（不额外等，直接显示）。
    """
    try:
        elapsed = float(elapsed_ms or 0.0)
    except Exception:
        elapsed = 0.0
    if elapsed < 0:
        elapsed = 0.0
    left = target_ms(text, rng) - elapsed
    if left <= 0:
        return 0
    return int(round(left))
