# -*- coding: utf-8 -*-
"""stage_direction.py — 剧本舞台动作识别、剥离、桌宠动作映射与流式防闪烁缓冲（纯 Python、零 Qt）。

职责：
1. `is_stage_direction`: 严格白名单保护下判断括号内文本是否为舞台动作/神态描写；
2. `strip_stage_directions`: 提取并剥离中文括号、英文括号、星号包裹的舞台动作；
3. `map_stage_to_pet_motion` / `trigger_stage_motion`: 映射到真实桌宠动作与轻粒子；
4. `LeadingStageBuffer`: 流式打字时吞掉句首括号动作，避免肉眼闪烁。
"""
from __future__ import annotations

import logging
import os
import re
from typing import Any

from petcore.pet.companion_motion import REAL_ACTION_NAMES

LOG = logging.getLogger(__name__)

MAX_INNER_LEN = 18
MAX_STREAM_INNER = 20

# 含这些关键词的括号内容一律视为正常补充说明，绝不当作舞台动作
_PROTECTED_WORDS: tuple[str, ...] = (
    "免费", "限时", "周杰伦", "原唱", "已验证", "仅限", "比如", "包括", "含",
    "年", "月", "日", "分钟", "小时", "秒", "元", "块", "折", "版本", "型号",
    "备注", "说明", "来源", "出处", "链接", "翻译", "谐音", "注",
    "模式", "牌", "店", "台", "网", "队", "版",
)

# 仅整段就是这单个字时才判为舞台动作（禁止做子串匹配，防误删（笑忘书）（抖音）（困难模式）等）
_EXACT_SINGLE_STAGE_WORDS: frozenset[str] = frozenset({
    "笑", "哼", "盯", "困", "瞄", "瞪", "瞧", "瞥",
})

# 多字舞台动作/神态词库（含常见重叠与“了/着/过”变体）
_STAGE_WORDS: tuple[str, ...] = (
    "探过头", "探头", "探过", "凑近", "歪头", "歪着", "歪了歪头",
    "眨眼", "眨巴", "眨眨眼", "睁大眼", "翻白眼", "斜眼", "眯眼", "揉眼",
    "轻笑", "微笑", "大笑", "偷笑", "干笑", "冷笑", "傻笑", "苦笑", "捂嘴", "笑出声", "噗嗤",
    "摆手", "摆摆手", "挥手", "挥挥手", "摊手", "摊开手", "拍手", "鼓掌", "搓手", "伸手", "伸出",
    "打哈欠", "哈欠", "伸懒腰", "托腮", "脸红", "捂脸", "害羞", "扭捏",
    "撇嘴", "撇了撇嘴", "抿嘴", "吐舌", "鼓腮", "皱眉", "皱皱眉",
    "小声", "叹气", "哼了一声", "哼了声", "哼哼", "盯住", "盯着",
    "低头", "低下头", "抬头", "抬起头", "转身", "转过身", "点头", "点点头", "摇头", "摇摇头",
    "跺脚", "叉腰", "叉着腰", "抱臂", "耸肩", "耸了耸肩", "偷看",
    "开心", "雀跃", "蹦跳", "蹦跶", "跳起来", "思考", "沉思", "摸下巴",
    "唱歌", "哼歌", "哼唱", "晃脑袋", "晃头",
    "打瞌睡", "瞌睡", "打盹", "睡觉", "凝视", "挠头",
    "做鬼脸", "卖萌", "撒娇", "鞠躬", "点赞", "比心", "握拳", "发呆", "愣住", "惊讶",
    "走近", "靠近", "擦汗", "发抖", "缩成", "缩了缩",
)

# 含非动作符号/标点/数字/英文的括号一律不剥离
_INNER_REJECT_RE = re.compile(r"[A-Za-z0-9０-９，。！？、；：,.!?;:%￥$¥《》【】\[\]{}<>/\\|=+_~～—…\"'“”‘’]")
_WS_RE = re.compile(r"[ \t]+")
_LEAD_STRIP_RE = re.compile(r"^[\s，。、；;：:,~～\-—]+")

_BRACKET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"（([^（）]{1,18})）"),
    re.compile(r"\(([^()]{1,18})\)"),
    re.compile(r"\*([^*]{1,18})\*"),
)

# (匹配关键词, 动作名, 粒子, 时长)
_MOTION_RULES: tuple[tuple[tuple[str, ...], str, str, float], ...] = (
    (("脸红", "害羞", "捂脸", "扭捏", "羞"), "blush_shy", "heart", 1.8),
    (("打哈欠", "哈欠", "困", "揉眼", "伸懒腰", "瞌睡", "打盹", "睡觉"), "idle_yawn", "zzz", 1.8),
    (("唱歌", "哼歌", "哼唱", "晃脑袋", "晃头"), "idle_hum", "note", 1.6),
    (("思考", "托腮", "摸下巴", "沉思"), "work_think", "star", 1.6),
    (("笑", "开心", "拍手", "鼓掌", "雀跃", "蹦", "跳", "比心", "点赞"), "hop", "heart", 1.5),
    (("探头", "探过", "凑近", "盯", "看", "瞧", "眨", "歪头", "瞄", "凝视",
      "斜眼", "眯眼", "瞪", "偷看", "走近", "靠近"), "idle_look", "star", 1.6),
)
_GENERIC_MOTION = {"action": "idle_look", "particle": "", "duration": 1.4}


def is_stage_direction(inner: str) -> bool:
    """判断括号内部文本是否为舞台动作/神态描写（严格白名单保护）。"""
    if not isinstance(inner, str):
        return False
    text = inner.strip()
    if not (1 <= len(text) <= MAX_INNER_LEN):
        return False
    if _INNER_REJECT_RE.search(text):
        return False
    if any(word in text for word in _PROTECTED_WORDS):
        return False
    if text in _EXACT_SINGLE_STAGE_WORDS:
        return True
    return any(word in text for word in _STAGE_WORDS)


def _clean_after_strip(text: str) -> str:
    out = _WS_RE.sub(" ", text).strip()
    out = _LEAD_STRIP_RE.sub("", out).strip()
    return out


def strip_stage_directions(text: str) -> tuple[str, list[str]]:
    """剥离文本中所有舞台动作括号/星号，返回 (clean_text, actions)。"""
    if not isinstance(text, str) or not text:
        return ("" if text is None else str(text)), []
    actions: list[str] = []

    def _repl(match: re.Match[str]) -> str:
        inner = match.group(1)
        if is_stage_direction(inner):
            actions.append(inner.strip())
            return ""
        return match.group(0)

    cleaned = text
    for pattern in _BRACKET_PATTERNS:
        cleaned = pattern.sub(_repl, cleaned)
    if not actions:
        return text, []
    cleaned = _clean_after_strip(cleaned)
    if not cleaned:
        return text, []
    return cleaned, actions


def map_stage_to_pet_motion(actions: list[str]) -> dict[str, Any] | None:
    """把舞台动作意图映射为真实桌宠动作名 + 轻粒子 + 时长。"""
    if not actions:
        return None
    joined = " ".join(str(a or "") for a in actions)
    for keywords, action, particle, duration in _MOTION_RULES:
        if any(k in joined for k in keywords) and action in REAL_ACTION_NAMES:
            return {"action": action, "particle": particle, "duration": duration}
    if _GENERIC_MOTION["action"] in REAL_ACTION_NAMES:
        return dict(_GENERIC_MOTION)
    return None


def _is_test_mode() -> bool:
    return os.environ.get("DFY_TEST_MODE") == "1"


def _resolve_pet(app: Any) -> Any:
    pet = getattr(app, "main_pet", None)
    if pet is None and app is not None and callable(getattr(app, "_play_temp", None)):
        pet = app
    return pet


def _trigger_now(pet: Any, motion: dict[str, Any]) -> bool:
    play = getattr(pet, "_play_temp", None)
    if not callable(play):
        return False
    try:
        play(motion["action"], total=motion["duration"])
    except Exception as exc:
        LOG.debug("[stage_direction] 调用 _play_temp(%s) 失败: %s", motion["action"], exc)
        return False
    particle = str(motion.get("particle") or "")
    if particle:
        try:
            emit = getattr(pet, "emit_emotion_particles", None)
            if callable(emit):
                emit(particle, count=2)
            else:
                from petcore.pet.companion_motion import _emit_pet_particles
                _emit_pet_particles(pet, particle, 2)
        except Exception as exc:
            LOG.debug("[stage_direction] 触发粒子(%s)失败: %s", particle, exc)
    return True


def trigger_stage_motion(app: Any, actions: list[str]) -> bool:
    """安全驱动桌宠做出舞台动作对应真实动画与轻粒子（失败只记 debug 日志）。"""
    if not actions or app is None:
        return False
    pet = _resolve_pet(app)
    if pet is None:
        return False
    # 测试模式静默保护：真实 Qt 桌宠不弹不演；测试桩（无 isVisible）允许触发
    if _is_test_mode() and hasattr(pet, "isVisible"):
        return False
    if bool(getattr(pet, "dragging", False)):
        return False
    motion = map_stage_to_pet_motion(actions)
    if not motion:
        return False
    if not callable(getattr(pet, "_play_temp", None)):
        return False

    def _run(act: list[str] = list(actions)) -> None:
        try:
            _trigger_now(pet, motion)
        except Exception as exc:
            LOG.debug("[stage_direction] 触发桌宠动作失败: %s", exc)

    dispatch = getattr(app, "_dispatch_to_main", None)
    if callable(dispatch):
        try:
            dispatch(_run)
            return True
        except Exception as exc:
            LOG.debug("[stage_direction] 切主线程失败，改为直接触发: %s", exc)
    return _trigger_now(pet, motion)


class LeadingStageBuffer:
    """流式打字防闪烁：暂存句首括号动作，确认后静默吞掉并回调动作列表。"""

    def __init__(self) -> None:
        self._buf = ""
        self._mode = ""  # "" / "zh" / "en" / "star"
        self._resolved = False

    @staticmethod
    def _opener_for(ch: str) -> str:
        if ch == "（":
            return "zh"
        if ch == "(":
            return "en"
        if ch == "*":
            return "star"
        return ""

    @staticmethod
    def _closer_for(mode: str) -> str:
        return {"zh": "）", "en": ")", "star": "*"}.get(mode, "")

    def feed(self, chunk: str) -> tuple[str, list[str]]:
        """喂入一段流式文本，返回 (可立即展示文本, 已确认舞台动作列表)。"""
        if self._resolved:
            return chunk or "", []
        self._buf += chunk or ""
        collected: list[str] = []
        while self._buf:
            if not self._mode:
                stripped = self._buf.lstrip(" \t\r\n")
                if not stripped:
                    return "", collected
                mode = self._opener_for(stripped[0])
                if not mode:
                    out, self._buf = self._buf, ""
                    self._resolved = True
                    return out, collected
                self._buf = stripped
                self._mode = mode
            closer = self._closer_for(self._mode)
            if len(self._buf) >= 2:
                close_idx = self._buf.find(closer, 1)
                if close_idx > 0:
                    inner = self._buf[1:close_idx]
                    rest = self._buf[close_idx + 1:]
                    if is_stage_direction(inner):
                        collected.append(inner.strip())
                        rest = rest.lstrip(" \t")
                        self._buf = rest
                        self._mode = ""
                        if not self._buf:
                            return "", collected
                        nxt = self._opener_for(self._buf[0])
                        if nxt:
                            self._mode = nxt
                            continue
                        out, self._buf = self._buf, ""
                        self._resolved = True
                        return out, collected
                    out, self._buf = self._buf, ""
                    self._resolved = True
                    return out, collected
            if len(self._buf) - 1 > MAX_STREAM_INNER:
                out, self._buf = self._buf, ""
                self._resolved = True
                return out, collected
            return "", collected
        return "", collected

    def flush(self) -> tuple[str, list[str]]:
        """流结束时冲出剩余缓冲，不丢字。"""
        out, self._buf = self._buf, ""
        self._mode = ""
        self._resolved = True
        return out, []


__all__ = [
    "LeadingStageBuffer",
    "is_stage_direction",
    "map_stage_to_pet_motion",
    "strip_stage_directions",
    "trigger_stage_motion",
]
