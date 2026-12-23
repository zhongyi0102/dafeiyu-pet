# -*- coding: utf-8 -*-
"""point_and_talk.py — 免框选双视角指物看屏与桌宠朝向联动（纯逻辑，零 Qt）。

核心能力：
1. `is_point_and_talk_intent(text)`: 复用 `call_screen.is_screen_intent` 并覆盖
   「这是啥 / 你看这个 / 这个按钮 / 帮我看看鼠标这」等高频指代表达。
2. `trigger_point_and_talk(...)`: 免框选自动双视角截屏（全屏 + 光标附近特写），
   命中隐私窗口时直接硬拦截并给出可爱避嫌提示。
3. `compute_pet_look_reaction(pet_rect, target_region, screen_size)`:
   根据桌宠坐标与 HUD 目标区域（0..1000 归一化）计算桌宠朝向、小跳偏移与动作名。
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import re
from typing import Any, Callable, Dict, Sequence, Tuple

from petcore.vision.call_screen import (
    capture_dual_view,
    get_foreground_window_info,
    is_private_window,
    is_screen_intent,
)
from petcore.vision.privacy_guard import PrivacyHysteresisGuard, check_private_window

PRIVACY_SHY_REPLY = "呀，这边看起来是私密窗口，大肥鱼先捂住眼睛不偷看啦~"

_POINT_TALK_EXTRA_RE = re.compile(
    r"(?:这是(?:啥|什么|哪个|哪儿|哪里)|"
    r"这个(?:按钮|图标|选项|开关|弹窗|东西|玩意儿?)|"
    r"(?:帮我)?看(?:看|一下|下)?(?:鼠标|光标)(?:这|这里|指的|下面|旁边)?|"
    r"(?:鼠标|光标)(?:这|这里|指的|下面)(?:是啥|是什么|咋|怎么)?|"
    r"(?:指的|点|框里)这个|"
    r"帮我瞧瞧|瞅瞅这个)",
    re.IGNORECASE,
)


def is_point_and_talk_intent(text: Any) -> bool:
    """检测自然语言是否表达了免框选指物看屏意图。"""
    s = str(text or "").strip()
    if not s or len(s) > 400:
        return False
    if is_screen_intent(s):
        return True
    return _POINT_TALK_EXTRA_RE.search(s) is not None


@dataclass(frozen=True)
class PointAndTalkResult:
    """免框选指物看屏执行结果。"""

    triggered: bool
    blocked_by_privacy: bool = False
    shots: Tuple[str, ...] = ()
    privacy_reply: str = ""
    window_title: str = ""
    window_proc: str = ""


def trigger_point_and_talk(
    text: Any,
    *,
    out_dir: str | None = None,
    allow_in_test_mode: bool = False,
    exclude_hwnd: int = 0,
    foreground_fn: Callable[[], tuple[str, str, Any]] | None = None,
    capture_fn: Callable[..., list[str]] | None = None,
    privacy_guard: PrivacyHysteresisGuard | None = None,
    extra_title_keywords: Sequence[str] = (),
    extra_proc_keywords: Sequence[str] = (),
) -> PointAndTalkResult:
    """检测指代看屏意图并自动执行双视角截屏；命中隐私窗口时拦截并返回避嫌提示。"""
    if not is_point_and_talk_intent(text):
        return PointAndTalkResult(triggered=False)

    fg_getter = foreground_fn if callable(foreground_fn) else get_foreground_window_info
    try:
        title, proc, _box = fg_getter()
    except Exception:
        title, proc = "", ""

    is_priv = check_private_window(
        title,
        proc,
        extra_title_keywords=extra_title_keywords,
        extra_proc_keywords=extra_proc_keywords,
    )
    if not is_priv and privacy_guard is not None and privacy_guard.is_private:
        is_priv = True
    if not is_priv and is_private_window(title, proc):
        is_priv = True

    if is_priv:
        return PointAndTalkResult(
            triggered=True,
            blocked_by_privacy=True,
            shots=(),
            privacy_reply=PRIVACY_SHY_REPLY,
            window_title=str(title or ""),
            window_proc=str(proc or ""),
        )

    cap_fn = capture_fn if callable(capture_fn) else capture_dual_view
    try:
        raw_shots = cap_fn(
            out_dir=out_dir,
            allow_in_test_mode=allow_in_test_mode,
            exclude_hwnd=exclude_hwnd,
        )
    except TypeError:
        raw_shots = cap_fn(
            out_dir=out_dir,
            allow_in_test_mode=allow_in_test_mode,
        )
    except Exception:
        raw_shots = []

    return PointAndTalkResult(
        triggered=True,
        blocked_by_privacy=False,
        shots=tuple(str(p) for p in (raw_shots or []) if p),
        privacy_reply="",
        window_title=str(title or ""),
        window_proc=str(proc or ""),
    )


def _extract_rect(pet_rect: Any) -> tuple[float, float, float, float]:
    if isinstance(pet_rect, dict):
        x = float(pet_rect.get("x", 0.0))
        y = float(pet_rect.get("y", 0.0))
        w = float(pet_rect.get("w", pet_rect.get("width", 0.0)))
        h = float(pet_rect.get("h", pet_rect.get("height", 0.0)))
        return x, y, max(0.0, w), max(0.0, h)
    seq = tuple(pet_rect)
    return float(seq[0]), float(seq[1]), max(0.0, float(seq[2])), max(0.0, float(seq[3]))


def compute_pet_look_reaction(
    pet_rect: Sequence[float] | Dict[str, Any],
    target_region: Dict[str, Any],
    screen_size: Sequence[float],
) -> Dict[str, Any]:
    """计算桌宠指向屏幕目标区域时的朝向、小跳水平偏移 dx 与联动动作名。

    参数：
      - `pet_rect`: `(x, y, w, h)` 或 `{"x", "y", "w", "h"}`（像素）
      - `target_region`: `{"x1", "y1", "x2", "y2"}`（0..1000 归一化坐标）
      - `screen_size`: `(screen_w, screen_h)`（像素）
    """
    px, py, pw, ph = _extract_rect(pet_rect)
    sw = max(1.0, float(screen_size[0]))
    sh = max(1.0, float(screen_size[1]))

    x1 = max(0.0, min(1000.0, float(target_region.get("x1", 500.0))))
    y1 = max(0.0, min(1000.0, float(target_region.get("y1", 500.0))))
    x2 = max(0.0, min(1000.0, float(target_region.get("x2", x1))))
    y2 = max(0.0, min(1000.0, float(target_region.get("y2", y1))))

    target_cx = ((x1 + x2) * 0.5 / 1000.0) * sw
    target_cy = ((y1 + y2) * 0.5 / 1000.0) * sh
    pet_cx = px + pw * 0.5
    pet_cy = py + ph * 0.5

    delta_x = target_cx - pet_cx
    delta_y = target_cy - pet_cy
    dist = math.hypot(delta_x, delta_y)

    facing = "left" if delta_x < 0.0 else "right"

    if abs(delta_x) < 24.0:
        hop_dx = 0
    else:
        mag = min(36, max(12, int(round(abs(delta_x) * 0.08))))
        hop_dx = -mag if delta_x < 0.0 else mag

    if dist < 120.0:
        action = "point_curious"
    elif delta_y < -120.0:
        action = f"look_up_{facing}"
    else:
        action = f"hop_look_{facing}"

    return {
        "facing": facing,
        "dx": hop_dx,
        "action": action,
        "target_px": (round(target_cx, 1), round(target_cy, 1)),
        "delta_x": round(delta_x, 1),
        "delta_y": round(delta_y, 1),
    }
