# -*- coding: utf-8 -*-
"""全皮肤通用程序化动作引擎（零 Qt 依赖）。

所有动作仅基于三视图切换（正面 / 侧面 / 背面）与 2D 变换（位移、缩放、旋转），
无需序列帧即可在 Q 版、成人版、Gemini / GPT / Claude 等全部套装上流畅运行。
"""
import math

PROC_ACTIONS = {
    "spin_360":   {"label": "转圈圈",     "duration": 1.35, "particle": "star",  "count": 4},
    "sway_dance": {"label": "节拍摇摆",   "duration": 3.20, "particle": "note",  "count": 3},
    "joy_bounce": {"label": "开心蹦跶",   "duration": 1.65, "particle": "star",  "count": 3},
    "shy_shrink": {"label": "害羞缩一下", "duration": 1.80, "particle": "heart", "count": 3},
    "greet_nod":  {"label": "点头打招呼", "duration": 1.30, "particle": "heart", "count": 2},
}

AMBIENT_PROC_POOL = ("sway_dance", "joy_bounce", "greet_nod", "spin_360", "shy_shrink")


def eval_proc_action(name: str, prog: float, strength: float = 1.0):
    """按进度 prog ∈ [0, 1] 计算程序化姿态。

    返回 (rot_deg, sx_delta, sy_delta, dx, dy, view_override)，
    其中 view_override 为 (view_name, facing) 或 None。
    """
    p = max(0.0, min(1.0, float(prog)))
    k = max(0.2, min(1.6, float(strength)))
    env = math.sin(p * math.pi)  # 两端平滑起落包络

    if name == "spin_360":
        # 4 段三视图轮切：正面 -> 右侧 -> 背面 -> 左侧 -> 正面，伴随轻跳与透视压窄
        if p < 0.16:
            view = ("正面", 1)
        elif p < 0.40:
            view = ("侧面", -1)
        elif p < 0.64:
            view = ("背面", 1)
        elif p < 0.86:
            view = ("侧面", 1)
        else:
            view = ("正面", 1)
        pulse = abs(math.sin(p * math.pi * 4.0))
        sx = -0.14 * pulse * k
        sy = 0.04 * env * k
        dy = -14.0 * env * k
        rot = math.sin(p * math.pi * 2.0) * 4.5 * k
        return rot, sx, sy, 0.0, dy, view

    if name == "sway_dance":
        wave = math.sin(p * math.pi * 6.0)
        bounce = abs(math.sin(p * math.pi * 6.0))
        rot = wave * 7.5 * k * env
        dx = wave * 7.0 * k * env
        dy = -7.0 * bounce * k * env
        sy = 0.04 * (bounce - 0.35) * k * env
        sx = -0.03 * (bounce - 0.35) * k * env
        return rot, sx, sy, dx, dy, None

    if name == "joy_bounce":
        # 连续 3 下弹性小跳，落地时微压扁、起跳时微拉长
        hop = abs(math.sin(p * math.pi * 3.0))
        dy = -22.0 * hop * k * (0.45 + 0.55 * env)
        sy = (0.07 * hop - 0.06 * (1.0 - hop)) * k * env
        sx = (-0.05 * hop + 0.06 * (1.0 - hop)) * k * env
        rot = math.sin(p * math.pi * 3.0) * 4.0 * k * env
        return rot, sx, sy, 0.0, dy, None

    if name == "shy_shrink":
        rot = -6.0 * env * k
        sx = -0.05 * env * k
        sy = -0.06 * env * k
        dy = 6.0 * env * k
        dx = math.sin(p * math.pi * 4.0) * 2.5 * env * k
        return rot, sx, sy, dx, dy, None

    if name == "greet_nod":
        nod = abs(math.sin(p * math.pi * 2.0))
        rot = 5.5 * nod * k * env
        dy = 5.5 * nod * k * env
        sy = -0.04 * nod * k * env
        sx = 0.03 * nod * k * env
        return rot, sx, sy, 0.0, dy, None

    return 0.0, 0.0, 0.0, 0.0, 0.0, None


def eval_music_sway(now_sec: float, strength: float = 1.0):
    """灵动岛播歌时的全员同步节拍摇摆（使用统一时间戳保证多宠合拍）。"""
    k = max(0.2, min(1.5, float(strength)))
    beat = float(now_sec) * 4.2
    w = math.sin(beat)
    b = abs(math.sin(beat))
    return (
        w * 4.2 * k,
        -0.015 * b * k,
        0.02 * b * k,
        w * 3.5 * k,
        -4.0 * b * k,
        None,
    )
