# -*- coding: utf-8 -*-
"""PetWindow 帧动画与转向控制组件（组合注入，替代原 PetRenderMixin 的帧/转向部分）。"""
import logging
import math
import os
import random
from PySide6.QtGui import QImage
from petcore.consts import (
    ACTIONS,
    ACTION_STRENGTH_DEFAULT,
    FRAME_ANIM_FPS_DEFAULT,
    SPRITE_DIR,
    TURN_STRENGTH_DEFAULT,
    TURN_STYLE,
    VALID_FACING,
    _FRAME_CACHE,
    action_spec,
    frame_anim_spec,
    log,
)
from petcore.pet import outfits as _OF


class PetFrameTurnController:
    """持有 PetWindow 引用，负责帧序列播放与转向状态机。"""

    def __init__(self, window):
        self._w = window
        # 热路径缓存：同一 (oid, action, cur_h) 直接 O(1) 复用帧列表
        self._active_frames_key = None
        self._active_frames = None
        # 套装专属帧规格缓存：(oid, action) -> spec | None，避免每帧扫盘
        self._outfit_spec_cache = {}

    def frame_anim_on(self):
        """帧动画总开关（settings → 动画）"""
        f = self._w.app.cfg.get("frame_anim")
        if isinstance(f, dict) and isinstance(f.get("enabled"), bool):
            return f["enabled"]
        return True

    def frame_spec(self, action):
        """动作的帧配置；没有帧目录返回 None（走代码变形）。"""
        if not action or not self.frame_anim_on():
            return None
        return frame_anim_spec(action)

    def frame_facing(self, spec):
        """帧素材朝向：front 用正面图、side 用侧面、back 用背面。"""
        face = (spec or {}).get("facing") or "front"
        if face not in VALID_FACING:
            face = "front"
        return face

    def frame_facing_matches(self, spec):
        """当前朝向是否和帧素材朝向一致（不一致时退回三视图）。"""
        w = self._w
        want = self.frame_facing(spec)
        cur = self.frame_facing_of_dir(w.dir, w.mode)
        return want == cur

    @staticmethod
    def frame_facing_of_dir(d, mode=None):
        """朝向目录 → 帧素材朝向（front / side / back）。"""
        if mode == "still":
            return "front"
        return {"down": "front", "left": "side", "right": "side", "up": "back"}.get(d, "front")

    def current_outfit_id(self):
        """当前套装 id（优先问宿主，缺失/异常时回落默认套装）。"""
        fn = getattr(self._w, "current_outfit_id", None)
        try:
            if callable(fn):
                return str(fn() or _OF.DEFAULT_OUTFIT_ID)
        except Exception:
            pass
        return _OF.DEFAULT_OUTFIT_ID

    def clear_local_cache(self):
        """清空控制器内的帧/套装规格本地缓存（停止动画、换装或清缓存后调用）。"""
        self._active_frames_key = None
        self._active_frames = None
        self._outfit_spec_cache.clear()

    def _active_frames_hit(self, oid, action):
        """热路径命中：同一 (oid, action, cur_h) 且 _FRAME_CACHE 未被清空时直接复用。"""
        if self._active_frames is None:
            return None
        h = self._w.cur_h
        if self._active_frames_key != (oid, action, h):
            return None
        cache_key = action if oid == _OF.DEFAULT_OUTFIT_ID else "%s:%s" % (oid, action)
        cache = getattr(_FRAME_CACHE, "_cache", None)
        if not isinstance(cache, dict) or (cache_key, h) not in cache:
            return None
        return self._active_frames

    def _outfit_frame_spec(self, oid, action):
        """非默认套装自带 anim/<action>/ 时的帧配置；没有返回 None。"""
        if not oid or oid == _OF.DEFAULT_OUTFIT_ID:
            return None
        ck = (oid, action)
        if ck in self._outfit_spec_cache:
            return self._outfit_spec_cache[ck]
        spec = None
        try:
            if _OF.outfit_has_action_frames(SPRITE_DIR, oid, action):
                info = _OF.find_outfit(SPRITE_DIR, oid)
                if info["id"] != _OF.DEFAULT_OUTFIT_ID:
                    adir = os.path.join(info["dir"], "anim", action)
                    spec = dict(action_spec(action) or {})
                    spec["frames_dir"] = adir
        except Exception:
            spec = None
        self._outfit_spec_cache[ck] = spec
        return spec

    def frame_list(self, action):
        """取（并按需加载）该动作的帧；非默认套装严格防穿帮，只播自己的专属帧。"""
        if not action or not self.frame_anim_on():
            return None
        oid = self.current_outfit_id()
        hit = self._active_frames_hit(oid, action)
        if hit is not None:
            return hit
        if oid == _OF.DEFAULT_OUTFIT_ID:
            spec = frame_anim_spec(action)
            if spec is None:
                self._active_frames_key = None
                self._active_frames = None
                return None
            cache_key = action
        else:
            spec = self._outfit_frame_spec(oid, action)
            if spec is None:
                # 非默认套装没有专属帧：直接回退代码变形/程序化动作，绝不混播默认女仆装帧
                self._active_frames_key = None
                self._active_frames = None
                return None
            cache_key = "%s:%s" % (oid, action)
        h = self._w.cur_h
        frames, err = _FRAME_CACHE.get(cache_key, spec, h)
        if err:
            log("[帧动画] %s 加载失败，回退代码变形：%s" % (action, err), logging.WARNING)
            self._active_frames_key = None
            self._active_frames = None
            return None
        self._active_frames_key = (oid, action, h)
        self._active_frames = frames
        return frames

    def frame_alpha_bounds(self, pm):
        """返回 (bottom, top) 不透明内容的最下/最上像素 y；失败返回 (0, 0)。"""
        try:
            img = pm.toImage().convertToFormat(QImage.Format.Format_ARGB32)
            w, h = img.width(), img.height()
            if h <= 0 or w <= 0:
                return 0, 0
            bottom = 0
            top = h
            for y in range(h):
                row_has = False
                for x in range(0, w, 2):
                    if ((img.pixel(x, y) >> 24) & 0xFF) > 12:
                        row_has = True
                        break
                if row_has:
                    bottom = y
                    if top == h:
                        top = y
            return bottom, top
        except Exception:
            return 0, 0

    def start_frame_anim(self, action, start_index=0, transition=True):
        """开始播放某动作的帧序列（返回是否成功）。"""
        w = self._w
        frames = self.frame_list(action)
        if not frames:
            return False
        if transition:
            w._begin_action_transition()
        spec = action_spec(action) or {}
        fps = spec.get("fps") or FRAME_ANIM_FPS_DEFAULT
        try:
            fps = max(1.0, float(fps))
        except Exception:
            fps = FRAME_ANIM_FPS_DEFAULT
        w._frame_action = action
        try:
            w._frame_index = max(0, min(int(start_index), len(frames) - 1))
        except Exception:
            w._frame_index = 0
        w._frame_elapsed = 0.0
        w._frame_fps = fps
        w._frame_loop = bool(spec.get("loop", True))
        w._frame_hold = bool(spec.get("hold_last", True))
        return True

    def stop_frame_anim(self, transition=True):
        w = self._w
        if transition and w._frame_action is not None:
            w._begin_action_transition()
        w._frame_action = None
        w._frame_index = 0
        w._frame_elapsed = 0.0
        self.clear_local_cache()

    def step_frame_anim(self, dt):
        """推进帧动画（由 tick 调用，非阻塞）。"""
        w = self._w
        if w._paused_for_hidden:
            return
        act = w._frame_action
        if act is None:
            return
        if not self.frame_anim_on():
            self.stop_frame_anim(transition=False)
            return
        frames = self.frame_list(act)
        if not frames:
            self.stop_frame_anim()
            return
        n = len(frames)
        rate = 1.0
        try:
            rate = max(0.25, min(8.0, float(w.app.cfg.get("anim_rate", 1.0))))
        except Exception:
            rate = 1.0
        w._frame_elapsed += dt * w._frame_fps * rate
        while w._frame_elapsed >= 1.0:
            w._frame_elapsed -= 1.0
            if w._frame_index + 1 < n:
                w._frame_index += 1
            else:
                if w._frame_loop:
                    w._frame_index = 0
                elif w._turn_frame_action is not None:
                    self.finish_turn_frame()
                    return
                elif w._frame_hold:
                    w._frame_index = n - 1
                    # 倍速播完后尾帧不再干等整段动作时长，最多再定格 0.25s
                    w.chain_dur = min(
                        float(getattr(w, "chain_dur", 0.0)),
                        float(getattr(w, "chain_elapsed", 0.0)) + 0.25,
                    )
                    break
                else:
                    self.stop_frame_anim()
                    return

    def current_frame_pix(self):
        """当前帧（没有帧动画返回 None）。"""
        w = self._w
        act = w._frame_action
        if act is None:
            return None
        frames = self._active_frames_hit(self.current_outfit_id(), act)
        if frames is None:
            frames = self.frame_list(act)
        if not frames:
            return None
        idx = max(0, min(len(frames) - 1, w._frame_index))
        return frames[idx]

    def current_frame_blend(self):
        """极轻亚帧过渡：(当前帧, 下一帧, alpha)；仅最后 30% 进度淡入下一帧。"""
        w = self._w
        if not self.frame_anim_active():
            return None, None, 0.0
        cur_pix = self.current_frame_pix()
        if cur_pix is None:
            return None, None, 0.0
        try:
            e = float(w._frame_elapsed)
        except Exception:
            return cur_pix, None, 0.0
        if e < 0.70 or e >= 1.0:
            return cur_pix, None, 0.0
        act = w._frame_action
        frames = self._active_frames_hit(self.current_outfit_id(), act)
        if frames is None:
            frames = self.frame_list(act)
        if not frames:
            return cur_pix, None, 0.0
        idx = max(0, min(len(frames) - 1, w._frame_index))
        if idx + 1 < len(frames):
            nxt = frames[idx + 1]
        elif w._frame_loop and len(frames) > 1:
            nxt = frames[0]
        else:
            return cur_pix, None, 0.0
        alpha = max(0.0, min(1.0, (e - 0.70) / 0.30))
        return cur_pix, nxt, alpha

    def frame_anim_active(self):
        """当前是否应该用帧序列绘制（朝向匹配 + 有帧）。"""
        w = self._w
        act = w._frame_action
        if act is None:
            return False
        spec = self.frame_spec(act)
        if spec is None:
            return False
        if not self.frame_facing_matches(spec):
            return False
        oid = self.current_outfit_id()
        frames = self._active_frames_hit(oid, act)
        if frames is None:
            frames = self.frame_list(act)
        return bool(frames)

    # ---------- 转向 ----------
    def turn_strength(self):
        v = self._w.app.cfg.get("turn_strength")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return max(0.0, min(1.0, float(v)))
        return TURN_STRENGTH_DEFAULT

    def action_strength(self):
        v = self._w.app.cfg.get("action_strength")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return max(0.0, min(1.0, float(v)))
        return ACTION_STRENGTH_DEFAULT

    def turn_progress(self):
        """0→1 的转身进度；不在转身中返回 None。"""
        w = self._w
        if w._turn_t <= 0:
            return None
        total = max(0.001, w._turn_total)
        return max(0.0, min(1.0, 1.0 - w._turn_t / total))

    def turn_phase(self, prog):
        """把转身进度映射成「压扁阶段」的 0→1→0 三角波。"""
        st = TURN_STYLE
        hold = max(0.0, min(0.4, st["edge_hold"]))
        first = 0.5 - hold / 2.0
        last = 0.5 + hold / 2.0
        if prog <= first:
            return prog / max(1e-6, first)
        if prog < last:
            return 1.0
        return max(0.0, (1.0 - prog) / max(1e-6, 1.0 - last))

    def turn_scale(self):
        """转身时的横向压缩 / 纵向体积补偿 / 下蹲 / 小跳。返回 (sx, sy, hop)。"""
        w = self._w
        prog = self.turn_progress()
        if prog is None or not w._anim_enabled():
            return 1.0, 1.0, 0.0
        st = TURN_STYLE
        k = self.turn_strength()
        phase = self.turn_phase(prog)
        narrow = phase ** 0.85
        sx = 1.0 - (1.0 - st["squash_x"]) * k * narrow
        stretch = narrow * st["volume_keep"] * k
        sy = 1.0 + stretch - st["crouch"] * k * narrow
        if prog > 0.5:
            t = (prog - 0.5) / 0.5
            over = math.sin(t * math.pi) * st["overshoot"] * k
            sx += over * (1.0 - t)
            sy += over * 0.35 * (1.0 - t)
        if prog > 0.5 and getattr(w, "_turn_w_comp", 1.0) != 1.0:
            t = (prog - 0.5) / 0.5
            comp = 1.0 + (w._turn_w_comp - 1.0) * ((1.0 - t) ** 2)
            sx *= comp
        hop = 0.0
        if prog > 0.62:
            t = (prog - 0.62) / 0.38
            hop = -abs(math.sin(t * math.pi)) * st["hop"] * k
        return sx, sy, hop

    def turn_shade(self):
        """转身最窄处的明暗系数（0~1，1=不变暗），模拟侧面受光。"""
        prog = self.turn_progress()
        if prog is None or not self._w._anim_enabled():
            return 1.0
        st = TURN_STYLE
        narrow = self.turn_phase(prog) ** 0.85
        return 1.0 - st["shade"] * self.turn_strength() * narrow

    def sprite_content_w(self, key):
        """某张精灵图的不透明内容宽度（用于转身时的宽度补偿）。"""
        try:
            name, h, _facing = key
            pix = self._w.sprites.get((name, h))
            if pix is None or pix.isNull():
                return 0
            return pix.width()
        except Exception:
            return 0

    def turn_mid_swap(self):
        """在最窄处切换朝向图（只切一次）。"""
        w = self._w
        if w._turn_swapped:
            return
        w._turn_swapped = True
        before_key = w._sprite_key()
        w.prev_key = before_key
        w.dir = w._turn_target_dir
        if w._turn_target_facing is not None:
            w.facing = w._turn_target_facing
        w.cross_t = 0.55 if w._anim_enabled() else 0.0
        w_old = self.sprite_content_w(before_key)
        w_new = self.sprite_content_w(w._sprite_key())
        if w_old > 0 and w_new > 0 and w_new != w_old:
            w._turn_w_comp = max(0.75, min(1.35, float(w_old) / float(w_new)))
        else:
            w._turn_w_comp = 1.0

    def start_turn(self, target_dir, target_facing=None, line_chance=None):
        """开始一次 350ms 转身过程（代码转向）。"""
        w = self._w
        if target_dir == w.dir and (target_facing is None or target_facing == w.facing):
            return False
        st = TURN_STYLE
        w._turn_target_dir = target_dir
        w._turn_target_facing = target_facing
        w._turn_total = max(0.12, st["duration_ms"] / 1000.0)
        w._turn_t = w._turn_total
        w._turn_swapped = False
        chance = st["line_chance"] if line_chance is None else line_chance
        if getattr(w, "_suppress_turn_lines", False) or not w._is_autonomous_speaker():
            chance = 0.0
        if random.random() < chance:
            choices = [line for line in st["lines"] if line != w.last_line] or st["lines"]
            w.say(random.choice(choices))
        log("[转向] %s → %s" % (w.dir, target_dir))
        return True

    def step_turn(self, dt):
        """推进转身过程；过半时切换朝向图。"""
        w = self._w
        if w._turn_t <= 0:
            return
        w._turn_t = max(0.0, w._turn_t - dt)
        prog = 1.0 - w._turn_t / max(0.001, w._turn_total)
        if prog >= 0.5:
            self.turn_mid_swap()
        if w._turn_t == 0:
            w._turn_swapped = False
            w._turn_w_comp = 1.0

    def turn_interrupt(self, transition=True):
        """被打断（拖拽/点击/甩抛）：立即切到目标朝向，不等动画。"""
        w = self._w
        if w._turn_t <= 0 and w._turn_frame_action is None:
            return
        if transition:
            w._begin_action_transition()
        if w._turn_frame_action is not None:
            if w._turn_target_dir:
                w.dir = w._turn_target_dir
            if w._turn_target_facing is not None:
                w.facing = w._turn_target_facing
            self.stop_turn_frame_anim()
            self.stop_frame_anim(transition=False)
        else:
            self.turn_mid_swap()
        w.cross_t = 0.0
        w._turn_t = 0.0
        w._turn_swapped = False
        w._turn_w_comp = 1.0
        w._turn_target_dir = None
        w._turn_target_facing = None

    @staticmethod
    def facing_of_dir(d, mode=None):
        if mode == "still":
            return "front"
        return {"down": "front", "left": "side", "right": "side", "up": "back"}[d]

    def find_turn_frame_action(self, from_face, to_face, reverse_wanted):
        """按命名约定找匹配的转向帧动作：turn_<from>_<to>，支持 reverse。"""
        a = "turn_%s_%s" % (from_face, to_face)
        b = "turn_%s_%s" % (to_face, from_face)
        for name in (a, b):
            spec = ACTIONS.get(name)
            if not spec or not frame_anim_spec(name):
                continue
            spec_rev = bool(spec.get("reverse", False))
            if name == a and spec_rev == reverse_wanted:
                return name, False
            if name == b and spec_rev != reverse_wanted:
                return name, True
        return None, False

    def start_turn_frame_anim(self, name, mirror):
        """播放转向帧动画；成功返回 True。"""
        w = self._w
        frames = self.frame_list(name)
        if not frames:
            return False
        w._begin_action_transition()
        spec = ACTIONS.get(name) or {}
        try:
            fps = max(1.0, float(spec.get("fps") or FRAME_ANIM_FPS_DEFAULT))
        except Exception:
            fps = FRAME_ANIM_FPS_DEFAULT
        w._turn_frame_action = name
        w._turn_frame_mirror = bool(mirror)
        w._frame_action = name
        w._frame_index = 0
        w._frame_elapsed = 0.0
        w._frame_fps = fps
        w._frame_loop = False
        w._frame_hold = True
        return True

    def stop_turn_frame_anim(self):
        w = self._w
        w._turn_frame_action = None
        w._turn_frame_mirror = False

    def turn_frame_active(self):
        return self._w._turn_frame_action is not None

    def finish_turn_frame(self):
        """转向帧播完：切到目标朝向并停止帧动画（无缝接静态图）。"""
        w = self._w
        w._begin_action_transition()
        self.stop_turn_frame_anim()
        self.stop_frame_anim(transition=False)
        if w._turn_target_dir and w._turn_target_dir != w.dir:
            w.prev_key = w._sprite_key()
            w.dir = w._turn_target_dir
            if w._turn_target_facing is not None:
                w.facing = w._turn_target_facing
            w.cross_t = 0.0
        w._turn_target_dir = None

    def set_dir(self, d, facing=None, animate=True):
        """改朝向。animate=True 时走 350ms 转身过程（有转向帧则播帧）。"""
        w = self._w
        if d == w.dir and (facing is None or facing == w.facing):
            return
        if not animate:
            self.turn_interrupt()
            if d != w.dir:
                w.prev_key = w._sprite_key()
                w.cross_t = 1.0 if w._anim_enabled() else 0.0
                w.dir = d
            if facing is not None:
                w.facing = facing
            return
        from_face = self.facing_of_dir(w.dir, w.mode)
        to_face = self.facing_of_dir(d, w.mode)
        reverse_wanted = (d in ("left",) or (w.dir == "right" and d == "left"))
        if from_face != to_face:
            name, mirror = self.find_turn_frame_action(from_face, to_face, reverse_wanted)
            if name and self.start_turn_frame_anim(name, mirror):
                w._turn_target_dir = d
                w._turn_target_facing = facing
                w._turn_total = 0.0
                w._turn_t = 0.0
                w._turn_swapped = False
                return
        self.start_turn(d, facing)
