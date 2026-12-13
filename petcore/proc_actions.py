# -*- coding: utf-8 -*-
"""全皮肤通用程序化动作引擎（零 Qt 依赖）。

所有动作仅基于三视图切换（正面 / 侧面 / 背面）与 2D 变换（位移、缩放、旋转），
无需序列帧即可在 Q 版、成人版、Gemini / GPT / Claude 等全部套装上流畅运行。
"""
import math

PROC_ACTIONS = {
    "spin_360":    {"label": "转圈圈",     "duration": 1.35, "particle": "star",  "count": 4},
    "sway_dance":  {"label": "节拍摇摆",   "duration": 3.20, "particle": "note",  "count": 3},
    "joy_bounce":  {"label": "开心蹦跶",   "duration": 1.65, "particle": "star",  "count": 3},
    "shy_shrink":  {"label": "害羞缩一下", "duration": 1.80, "particle": "heart", "count": 3},
    "greet_nod":   {"label": "点头打招呼", "duration": 1.30, "particle": "heart", "count": 2},
    "somersault":  {"label": "翻跟头",     "duration": 1.25, "particle": "star",  "count": 5},
    "nap_sway":    {"label": "打瞌睡",     "duration": 2.60, "particle": "zzz",   "count": 2},
    "peek_shy":    {"label": "凑近偷看",   "duration": 2.20, "particle": "star",  "count": 2},
    "angry_stomp": {"label": "气鼓鼓跺脚", "duration": 1.50, "particle": None,    "count": 0},
    "hug_lean":    {"label": "贴贴蹭蹭",   "duration": 1.80, "particle": "heart", "count": 5},
}

AMBIENT_PROC_POOL = (
    "sway_dance", "joy_bounce", "greet_nod", "spin_360",
    "shy_shrink", "peek_shy", "nap_sway", "somersault",
)

MENU_PROC_ACTIONS = (
    "somersault", "spin_360", "sway_dance", "joy_bounce", "peek_shy", "nap_sway",
)


def _eval_extra_proc(name: str, p: float, k: float, env: float, sign: float):
    """新增 5 个高活人感动作（空翻 / 打瞌睡 / 凑近偷看 / 气鼓鼓跺脚 / 贴贴蹭蹭）。"""
    if name == "somersault":
        if p < 0.84:
            q = p / 0.84
            dy = -34.0 * math.sin(q * math.pi) * k
            rot = 360.0 * q * sign
            return rot, -0.04 * math.sin(q * math.pi) * k, 0.05 * math.sin(q * math.pi) * k, 0.0, dy, None
        q = (p - 0.84) / 0.16
        sq = math.sin(q * math.pi)
        return 0.0, 0.09 * sq * k, -0.09 * sq * k, 0.0, 5.0 * sq * k, None

    if name == "nap_sway":
        if p < 0.68:
            t = p / 0.68
            nod = t + 0.18 * math.sin(t * math.pi * 3.0)
            return 10.5 * nod * k, 0.02 * t * k, -0.04 * t * k, 0.0, 6.5 * nod * k, None
        if p < 0.84:
            t = (p - 0.68) / 0.16
            jolt = math.sin(t * math.pi)
            return -5.5 * jolt * k, -0.04 * jolt * k, 0.06 * jolt * k, 0.0, -7.0 * jolt * k, None
        return 0.0, 0.0, 0.0, 0.0, 0.0, None

    if name == "peek_shy":
        zoom = 0.09 * env * k
        rot = -5.5 * sign * env * k
        dx = 6.0 * sign * env * k
        dy = -4.0 * env * k
        return rot, zoom, zoom, dx, dy, None

    if name == "angry_stomp":
        shake = math.sin(p * math.pi * 14.0) * 4.5 * k * env
        stomp = abs(math.sin(p * math.pi * 2.0))
        dy = -10.0 * stomp * k * env + 4.0 * (1.0 - stomp) * env
        sy = (0.04 * stomp - 0.06 * (1.0 - stomp)) * k * env
        sx = (-0.03 * stomp + 0.06 * (1.0 - stomp)) * k * env
        rot = math.sin(p * math.pi * 8.0) * 5.0 * k * env
        return rot, sx, sy, shake, dy, None

    if name == "hug_lean":
        nuzzle = 0.75 + 0.25 * math.sin(p * math.pi * 4.0)
        rot = 9.5 * sign * env * nuzzle * k
        dx = 12.0 * sign * env * nuzzle * k
        dy = 3.0 * env * k
        return rot, 0.02 * env * k, -0.02 * env * k, dx, dy, None

    return 0.0, 0.0, 0.0, 0.0, 0.0, None


def eval_proc_action(name: str, prog: float, strength: float = 1.0, dir_sign: int = 1):
    """按进度 prog ∈ [0, 1] 计算程序化姿态。

    返回 (rot_deg, sx_delta, sy_delta, dx, dy, view_override)，
    其中 view_override 为 (view_name, facing) 或 None。
    """
    p = max(0.0, min(1.0, float(prog)))
    k = max(0.2, min(1.6, float(strength)))
    sign = -1.0 if int(dir_sign) < 0 else 1.0
    env = math.sin(p * math.pi)

    if name == "spin_360":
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
        return math.sin(p * math.pi * 2.0) * 4.5 * k, -0.14 * pulse * k, 0.04 * env * k, 0.0, -14.0 * env * k, view

    if name == "sway_dance":
        wave = math.sin(p * math.pi * 6.0)
        bounce = abs(math.sin(p * math.pi * 6.0))
        return (
            wave * 7.5 * k * env, -0.03 * (bounce - 0.35) * k * env,
            0.04 * (bounce - 0.35) * k * env, wave * 7.0 * k * env, -7.0 * bounce * k * env, None,
        )

    if name == "joy_bounce":
        hop = abs(math.sin(p * math.pi * 3.0))
        return (
            math.sin(p * math.pi * 3.0) * 4.0 * k * env, (-0.05 * hop + 0.06 * (1.0 - hop)) * k * env,
            (0.07 * hop - 0.06 * (1.0 - hop)) * k * env, 0.0, -22.0 * hop * k * (0.45 + 0.55 * env), None,
        )

    if name == "shy_shrink":
        return -6.0 * env * k, -0.05 * env * k, -0.06 * env * k, math.sin(p * math.pi * 4.0) * 2.5 * env * k, 6.0 * env * k, None

    if name == "greet_nod":
        nod = abs(math.sin(p * math.pi * 2.0))
        return 5.5 * nod * k * env, 0.03 * nod * k * env, -0.04 * nod * k * env, 0.0, 5.5 * nod * k * env, None

    return _eval_extra_proc(name, p, k, env, sign)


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
