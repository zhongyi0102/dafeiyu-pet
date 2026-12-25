# -*- coding: utf-8 -*-
"""perch_still.py — 「原地待着 × 趴在窗口上」锁窗静陪与三重防挡视线纯逻辑模块。

零 Qt 依赖、全路径异常隔离：
1. 判定协同静陪态（still + perch）；
2. 最大化内角贴边时平滑半透明防挡，冒泡/未读/拖拽/互动时自动恢复 1.0；
3. 鼠标靠近时沿窗边顺滑轻让位（带迟滞回差防抖动、严格屏幕夹紧）。
"""

from __future__ import annotations

import logging
import math

log = logging.getLogger(__name__)

_DEFAULT_GHOST_OPACITY = 0.60
_MIN_GHOST_OPACITY = 0.35
_MAX_GHOST_OPACITY = 0.90
_OPACITY_EPS = 0.02
_DODGE_HYSTERESIS = 18
_TICK_SECONDS = 0.05

_SCENE_BIAS_MIN = 1.0
_SCENE_BIAS_MAX = 1.5
_CODING_KEYWORDS: tuple[str, ...] = (
    "visual studio code", "vscode", "cursor", "pycharm", "windsurf",
    "intellij", "webstorm", "clion", "goland", "android studio",
    "sublime", "neovim", "terminal", "powershell", "cmd.exe",
    "github", "gitlab", "notion", "obsidian", "docs", "文档",
)
_CODING_ACTIONS: frozenset[str] = frozenset({
    "work_think", "idle_code", "idle_record", "idle_look",
})
_MUSIC_ACTIONS: frozenset[str] = frozenset({
    "listen_headphones", "idle_music", "idle_hum", "idle_dance",
})
_VIDEO_KEYWORDS: tuple[str, ...] = (
    "bilibili", "哔哩哔哩", "b站", "youtube", "爱奇艺", "iqiyi",
    "腾讯视频", "youku", "优酷", "potplayer", "vlc", "mpv", "netflix", "追番",
)
_VIDEO_ACTIONS: frozenset[str] = frozenset({
    "idle_look", "idle_snack", "play_handheld",
})
_NIGHT_ACTIONS: frozenset[str] = frozenset({
    "idle_yawn", "idle_rubeye", "idle_sleep", "idle_lie",
})


def is_still_perch_active(pet) -> bool:
    """判定当前是否处于「原地待着 (mode == 'still') + 趴在窗口上 (perch_enabled())」协同静陪态。"""
    if pet is None:
        return False
    try:
        mode = str(getattr(pet, "mode", "") or "").strip().lower()
        if mode != "still":
            return False
        perch_fn = getattr(pet, "perch_enabled", None)
        if callable(perch_fn):
            return bool(perch_fn())
        return False
    except Exception as exc:
        log.debug("is_still_perch_active 判定异常: %s", exc)
        return False


def compute_anti_occlude_opacity(
    is_still_perch: bool,
    is_maximized_overlap: bool,
    *,
    bubble_visible: bool = False,
    has_unread: bool = False,
    dragging: bool = False,
    interacting: bool = False,
    ghost_opacity: float = _DEFAULT_GHOST_OPACITY,
) -> float:
    """计算防挡视线目标不透明度。

    仅在协同静陪态且窗口最大化内角贴边、且当前无冒泡/未读/拖拽/互动时降为半透明；
    其他情况一律返回 1.0。
    """
    if not (bool(is_still_perch) and bool(is_maximized_overlap)):
        return 1.0
    if bool(bubble_visible) or bool(has_unread) or bool(dragging) or bool(interacting):
        return 1.0
    try:
        val = float(ghost_opacity)
        if not math.isfinite(val):
            val = _DEFAULT_GHOST_OPACITY
    except (TypeError, ValueError) as exc:
        log.debug("ghost_opacity 非法值回落默认: %s", exc)
        val = _DEFAULT_GHOST_OPACITY
    return max(_MIN_GHOST_OPACITY, min(_MAX_GHOST_OPACITY, val))


def _point_in_rect(
    cx: int,
    cy: int,
    rx: int,
    ry: int,
    rw: int,
    rh: int,
    margin: int,
) -> bool:
    return (rx - margin) <= cx <= (rx + rw + margin) and (ry - margin) <= cy <= (ry + rh + margin)


def _pick_axis_dodge(
    anchor_val: int,
    center_val: float,
    cursor_val: int,
    lo: int,
    hi: int,
    shift: int,
) -> tuple[int, int]:
    """沿单轴计算远离鼠标的夹紧坐标及实际位移量。"""
    primary = anchor_val - shift if cursor_val >= center_val else anchor_val + shift
    fallback = anchor_val + shift if cursor_val >= center_val else anchor_val - shift
    c1 = max(lo, min(hi, primary))
    c2 = max(lo, min(hi, fallback))
    d1 = abs(c1 - anchor_val)
    d2 = abs(c2 - anchor_val)
    min_good = max(24, shift // 3)
    if d1 >= min_good:
        return c1, d1
    if d2 > d1:
        return c2, d2
    return c1, d1


def compute_cursor_dodge_target(
    pet_rect: tuple[int, int, int, int],
    anchor_pos: tuple[int, int],
    cursor_pos: tuple[int, int],
    side: str,
    screen_rect: tuple[int, int, int, int],
    *,
    dodge_margin: int = 26,
    dodge_shift: int = 110,
    enabled: bool = True,
    currently_dodging: bool = False,
) -> tuple[int, int, bool]:
    """纯几何鼠标靠近沿边轻让位计算（带迟滞回差，严格夹紧在 screen_rect 内）。

    返回 ``(target_x, target_y, is_dodging)``。
    """
    ax, ay = int(anchor_pos[0]), int(anchor_pos[1])
    if not enabled:
        return ax, ay, False

    px, py = int(pet_rect[0]), int(pet_rect[1])
    pw, ph = max(1, int(pet_rect[2])), max(1, int(pet_rect[3]))
    cx, cy = int(cursor_pos[0]), int(cursor_pos[1])
    sl, st, sr, sb = (
        int(screen_rect[0]),
        int(screen_rect[1]),
        int(screen_rect[2]),
        int(screen_rect[3]),
    )
    margin = max(0, int(dodge_margin))
    hysteresis = margin + _DODGE_HYSTERESIS
    shift = max(16, int(dodge_shift))

    min_x, max_x = sl, max(sl, sr - pw)
    min_y, max_y = st, max(st, sb - ph)
    clamped_ax = max(min_x, min(max_x, ax))
    clamped_ay = max(min_y, min(max_y, ay))

    displaced = bool(currently_dodging) or abs(px - ax) > 2 or abs(py - ay) > 2
    if not displaced:
        in_trigger = _point_in_rect(cx, cy, px, py, pw, ph, margin) or _point_in_rect(
            cx, cy, ax, ay, pw, ph, margin
        )
        if not in_trigger:
            return ax, ay, False
    else:
        still_near = _point_in_rect(cx, cy, ax, ay, pw, ph, hysteresis) or _point_in_rect(
            cx, cy, px, py, pw, ph, margin
        )
        if not still_near:
            return ax, ay, False

    acx = clamped_ax + pw * 0.5
    acy = clamped_ay + ph * 0.5
    norm_side = str(side or "auto").strip().lower()
    min_good = max(24, shift // 3)

    if norm_side in ("top", "bottom"):
        nx, _ = _pick_axis_dodge(clamped_ax, acx, cx, min_x, max_x, shift)
        ny = clamped_ay
    else:
        ny_cand, dy = _pick_axis_dodge(clamped_ay, acy, cy, min_y, max_y, shift)
        if dy >= min_good:
            nx, ny = clamped_ax, ny_cand
        else:
            nx_cand, dx = _pick_axis_dodge(clamped_ax, acx, cx, min_x, max_x, shift)
            if dx > dy:
                nx, ny = nx_cand, clamped_ay
            else:
                nx, ny = clamped_ax, ny_cand

    nx = max(min_x, min(max_x, int(nx)))
    ny = max(min_y, min(max_y, int(ny)))
    return nx, ny, True


def _is_bubble_visible(pet) -> bool:
    if bool(getattr(pet, "bubble_visible", False)):
        return True
    text = str(getattr(pet, "bubble_text", "") or "")
    if text:
        until = float(getattr(pet, "bubble_until", 0.0) or 0.0)
        tick_s = float(getattr(pet, "t", 0.0) or 0.0) * _TICK_SECONDS
        if until <= 0.0 or tick_s < until:
            return True
    remind_text = str(getattr(pet, "remind_text", "") or "")
    if remind_text:
        alpha = float(getattr(pet, "remind_alpha", 1.0) or 0.0)
        if alpha > 0.02:
            return True
    return False


def _set_opacity_if_needed(pet, target_opacity: float) -> bool:
    """仅当变化 >= 0.02 时调用 setWindowOpacity，返回是否实际更新。"""
    setter = getattr(pet, "setWindowOpacity", None)
    if not callable(setter):
        pet._still_perch_opacity = target_opacity
        return False
    getter = getattr(pet, "windowOpacity", None)
    cur = None
    if callable(getter):
        try:
            cur = float(getter())
        except Exception as exc:
            log.debug("读取 windowOpacity 失败: %s", exc)
            cur = None
    if cur is None:
        cur = float(getattr(pet, "_still_perch_opacity", 1.0))
    if abs(cur - target_opacity) >= _OPACITY_EPS:
        setter(target_opacity)
        pet._still_perch_opacity = target_opacity
        return True
    pet._still_perch_opacity = cur
    return False


def restore_still_perch_opacity(pet) -> None:
    """退出原地静陪或关闭趴窗时恢复不透明 1.0 并清理静陪防挡状态。"""
    if pet is None:
        return
    try:
        pet._still_perch_ghost = False
        pet._still_perch_dodging = False
        pet._perch_maximized_overlap = False
        _set_opacity_if_needed(pet, 1.0)
    except Exception as exc:
        log.debug("restore_still_perch_opacity 异常: %s", exc)


def apply_still_perch_visuals(
    pet,
    *,
    is_maximized_overlap: bool,
    cursor_pos: tuple[int, int] | None = None,
    screen_rect: tuple[int, int, int, int] | None = None,
    side: str = "auto",
    anchor_pos: tuple[int, int] | None = None,
) -> dict:
    """统一协调静陪态半透明防挡与鼠标靠近沿边让位目标计算（全路径异常隔离）。"""
    result = {
        "active": False,
        "opacity": 1.0,
        "ghost": False,
        "opacity_changed": False,
        "dodging": False,
        "target": None,
        "blocked_reason": "inactive",
    }
    if pet is None:
        return result
    try:
        active = is_still_perch_active(pet)
        bubble_visible = _is_bubble_visible(pet)
        has_unread = int(getattr(pet, "proactive_unread_count", 0) or 0) > 0
        dragging = bool(getattr(pet, "dragging", False)) or bool(
            getattr(pet, "_dragging_physics", False)
        )
        interacting = bool(getattr(pet, "_stroke", None)) or bool(
            getattr(pet, "_interacting", False)
        )

        target_opacity = compute_anti_occlude_opacity(
            active,
            bool(is_maximized_overlap),
            bubble_visible=bubble_visible,
            has_unread=has_unread,
            dragging=dragging,
            interacting=interacting,
        )
        ghost = target_opacity < 0.99
        pet._still_perch_ghost = ghost
        opacity_changed = _set_opacity_if_needed(pet, target_opacity)

        blocked_reason = ""
        if not active:
            blocked_reason = "inactive"
        elif dragging:
            blocked_reason = "dragging"
        elif bubble_visible:
            blocked_reason = "bubble"
        elif has_unread:
            blocked_reason = "unread"
        elif interacting:
            blocked_reason = "interacting"

        dodging = False
        dodge_target = None
        if anchor_pos is not None:
            anchor = (int(anchor_pos[0]), int(anchor_pos[1]))
            pet._still_perch_anchor = anchor
        else:
            saved = getattr(pet, "_still_perch_anchor", None) or getattr(pet, "_perch_target", None)
            if isinstance(saved, (list, tuple)) and len(saved) == 2:
                anchor = (int(saved[0]), int(saved[1]))
            else:
                anchor = (int(pet.x()), int(pet.y()))

        if not blocked_reason and cursor_pos is not None and screen_rect is not None:
            pet_rect = (int(pet.x()), int(pet.y()), int(pet.width()), int(pet.height()))
            prev_dodging = bool(getattr(pet, "_still_perch_dodging", False))
            nx, ny, dodging = compute_cursor_dodge_target(
                pet_rect,
                anchor,
                cursor_pos,
                side,
                screen_rect,
                enabled=True,
                currently_dodging=prev_dodging,
            )
            dodge_target = (nx, ny)
        pet._still_perch_dodging = dodging

        result.update(
            {
                "active": active,
                "opacity": target_opacity,
                "ghost": ghost,
                "opacity_changed": opacity_changed,
                "dodging": dodging,
                "target": dodge_target,
                "blocked_reason": blocked_reason,
            }
        )
    except Exception as exc:
        log.debug("apply_still_perch_visuals 异常: %s", exc)
    return result


def _is_island_music_playing(pet) -> bool:
    """检查桌宠或宿主缓存的灵动岛播歌状态（纯属性读取，零 IO）。"""
    for owner in (pet, getattr(pet, "app", None)):
        if owner is None:
            continue
        state = getattr(owner, "_island_music_state", None)
        if isinstance(state, dict) and bool(state.get("playing")):
            return True
        if state is not None and not isinstance(state, dict) and bool(getattr(state, "playing", False)):
            return True
    return False


def still_perch_scene_bias(
    pet,
    action_name: str,
    *,
    fg_title_lower: str = "",
    music_playing: bool = False,
    hour: int | None = None,
) -> float:
    """协同静陪态（still + perch）场景感知动作加权，范围严控 [1.0, 1.5]。

    非协同静陪态一律返回 1.0，零影响普通模式。
    """
    if not is_still_perch_active(pet):
        return 1.0
    act = str(action_name or "").strip()
    if not act:
        return 1.0
    try:
        bias = 1.0
        fg = str(fg_title_lower or "").strip().lower()
        if fg and any(k in fg for k in _CODING_KEYWORDS) and act in _CODING_ACTIONS:
            bias = max(bias, 1.35)
        if (bool(music_playing) or _is_island_music_playing(pet)) and act in _MUSIC_ACTIONS:
            bias = max(bias, 1.45)
        if fg and any(k in fg for k in _VIDEO_KEYWORDS) and act in _VIDEO_ACTIONS:
            bias = max(bias, 1.30)
        if hour is not None:
            h = int(hour)
            if (h >= 23 or h < 5) and act in _NIGHT_ACTIONS:
                bias = max(bias, 1.40)
        return max(_SCENE_BIAS_MIN, min(_SCENE_BIAS_MAX, bias))
    except Exception as exc:
        log.debug("still_perch_scene_bias 计算异常: %s", exc)
        return 1.0
