# -*- coding: utf-8 -*-
"""watch_along_sampler.py — 按需低频 pHash 抽帧「一起看」与灵动岛轻标签桥接（纯 Python 零 Qt）。

设计原则：
  1. 仅在用户主动开启「一起看」模式（`enabled=True`）时激活；
  2. 使用纯 Python/可选 NumPy 64-bit 差值感知哈希（`compute_dhash_64` + `hamming_distance`）
     检测真实画面突变，过滤静态对话、黑屏与纯色片尾；
  3. 双重硬冷却锁：采样间隔 ≥25s、主动视觉吐槽间隔 ≥90s；
  4. 提供只读 `build_island_life_badge(app_dir, media_snap=None)` 供灵动岛显示极简轻标签与微光角标，
     绝不在聊天框添加任何按钮。
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, List, Optional, Sequence

from petcore.life.companion_trigger import SpoilerGuard
from petcore.life.life_ledger import LifeLedger
from petcore.life.life_scheduler import LivingLifeScheduler
from petcore.life.media_observer import MediaSnapshot

DEFAULT_SAMPLE_INTERVAL_SEC = 25.0
DEFAULT_COMMENT_COOLDOWN_SEC = 90.0
DEFAULT_SCENE_CHANGE_THRESHOLD = 12


def _to_grayscale_grid(frame: Any) -> List[List[float]]:
    """将 PIL Image / NumPy 数组 / 2D 嵌套列表统一转换为 2D 灰度浮点网格。"""
    # 1) PIL Image 鸭子类型
    if hasattr(frame, "convert") and hasattr(frame, "resize") and hasattr(frame, "getdata"):
        small = frame.convert("L").resize((9, 8))
        raw = list(small.getdata())
        return [[float(raw[r * 9 + c]) for c in range(9)] for r in range(8)]

    # 2) NumPy ndarray 或类序列 2D/3D 数组
    if hasattr(frame, "tolist"):
        data = frame.tolist()
    else:
        data = list(frame)
    if not data or not isinstance(data[0], (list, tuple)):
        raise ValueError("frame 必须为 2D/3D 图像数组或 PIL Image")

    rows: List[List[float]] = []
    for row in data:
        gray_row: List[float] = []
        for px in row:
            if isinstance(px, (list, tuple)):
                # RGB/RGBA -> 亮度近似
                r = float(px[0])
                g = float(px[1]) if len(px) > 1 else r
                b = float(px[2]) if len(px) > 2 else r
                gray_row.append(0.299 * r + 0.587 * g + 0.114 * b)
            else:
                gray_row.append(float(px))
        rows.append(gray_row)
    return rows


def _downsample_grid(grid: Sequence[Sequence[float]], target_h: int = 8, target_w: int = 9) -> List[List[float]]:
    src_h = len(grid)
    src_w = len(grid[0]) if src_h > 0 else 0
    if src_h == 0 or src_w == 0:
        raise ValueError("空图像网格")
    if src_h == target_h and src_w == target_w:
        return [[float(v) for v in row] for row in grid]

    out: List[List[float]] = []
    for y in range(target_h):
        y0 = int(y * src_h / target_h)
        y1 = max(y0 + 1, int((y + 1) * src_h / target_h))
        out_row: List[float] = []
        for x in range(target_w):
            x0 = int(x * src_w / target_w)
            x1 = max(x0 + 1, int((x + 1) * src_w / target_w))
            total = 0.0
            cnt = 0
            for sy in range(y0, min(y1, src_h)):
                srow = grid[sy]
                for sx in range(x0, min(x1, len(srow))):
                    total += float(srow[sx])
                    cnt += 1
            out_row.append(total / cnt if cnt else 0.0)
        out.append(out_row)
    return out


def is_low_contrast_or_dark(frame: Any, *, dark_mean_max: float = 12.0, min_spread: float = 6.0) -> bool:
    """检测黑屏、纯色过渡帧或极低对比度片尾画面。"""
    grid = _downsample_grid(_to_grayscale_grid(frame), 8, 9)
    vals = [v for row in grid for v in row]
    if not vals:
        return True
    mean_v = sum(vals) / len(vals)
    spread = max(vals) - min(vals)
    return mean_v <= dark_mean_max or spread <= min_spread


def compute_dhash_64(frame: Any) -> int:
    """计算 64-bit 横向差值感知哈希（dHash，8 行 × 9 列相邻像素比较）。"""
    grid = _downsample_grid(_to_grayscale_grid(frame), 8, 9)
    bits = 0
    for row in grid:
        for col in range(8):
            bits = (bits << 1) | (1 if row[col] > row[col + 1] else 0)
    return bits


def hamming_distance(hash_a: int, hash_b: int) -> int:
    """计算两个 64-bit 哈希值的汉明距离（0..64）。"""
    return (int(hash_a) ^ int(hash_b)).bit_count()


@dataclass(frozen=True)
class SampleDecision:
    should_emit: bool
    reason: str
    dhash: int
    hamming_dist: int
    spoiler_safe_context: str = ""


class WatchAlongSampler:
    """按需低频 pHash 抽帧门控（仅在 `enabled=True` 时工作）。"""

    def __init__(
        self,
        *,
        enabled: bool = False,
        min_sample_interval_sec: float = DEFAULT_SAMPLE_INTERVAL_SEC,
        min_comment_cooldown_sec: float = DEFAULT_COMMENT_COOLDOWN_SEC,
        scene_change_threshold: int = DEFAULT_SCENE_CHANGE_THRESHOLD,
        spoiler_guard: Optional[SpoilerGuard] = None,
    ) -> None:
        self.enabled = bool(enabled)
        self.min_sample_interval_sec = max(5.0, float(min_sample_interval_sec))
        self.min_comment_cooldown_sec = max(30.0, float(min_comment_cooldown_sec))
        self.scene_change_threshold = max(1, min(64, int(scene_change_threshold)))
        self.spoiler_guard = spoiler_guard if spoiler_guard is not None else SpoilerGuard()
        self._last_sample_ts: Optional[float] = None
        self._last_emit_ts: Optional[float] = None
        self._last_dhash: Optional[int] = None

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)
        if not self.enabled:
            self._last_dhash = None

    def evaluate_frame(
        self,
        frame: Any,
        *,
        media_snap: Optional[MediaSnapshot] = None,
        now: Optional[float] = None,
    ) -> SampleDecision:
        """评估当前画面帧是否满足采样间隔、场景突变与 90s 硬吐槽冷却。"""
        if not self.enabled:
            return SampleDecision(False, "watch_along_disabled", 0, 0)

        ts = time.time() if now is None else float(now)
        if self._last_sample_ts is not None and (ts - self._last_sample_ts) < self.min_sample_interval_sec:
            return SampleDecision(False, "sample_interval_cooldown", 0, 0)

        if is_low_contrast_or_dark(frame):
            self._last_sample_ts = ts
            return SampleDecision(False, "dark_or_flat_frame", 0, 0)

        dhash = compute_dhash_64(frame)
        self._last_sample_ts = ts

        if self._last_dhash is None:
            self._last_dhash = dhash
            return SampleDecision(False, "baseline_captured", dhash, 0)

        dist = hamming_distance(self._last_dhash, dhash)
        self._last_dhash = dhash

        if dist < self.scene_change_threshold:
            return SampleDecision(False, "static_scene_filtered", dhash, dist)

        if self._last_emit_ts is not None and (ts - self._last_emit_ts) < self.min_comment_cooldown_sec:
            return SampleDecision(False, "comment_cooldown_locked", dhash, dist)

        self._last_emit_ts = ts
        ctx = (
            self.spoiler_guard.build_companion_context(media_snap, extra_note="画面发生明显场景切换")
            if media_snap is not None
            else ""
        )
        return SampleDecision(True, "scene_shift_accepted", dhash, dist, spoiler_safe_context=ctx)

    def score_frame(
        self,
        frame: Any,
        *,
        media_snap: Optional[MediaSnapshot] = None,
        prev_media_snap: Optional[MediaSnapshot] = None,
        just_paused: bool = False,
        episode_changed: bool = False,
        signals: Any = None,
        now: Optional[float] = None,
        candidate_timestamp_sec: Optional[float] = None,
        spoiler_hit: bool = False,
    ) -> Any:
        """衔接 `compute_speak_score`：结合当前帧 dHash/暗场与媒体/打扰信号计算陪伴开口分。"""
        from petcore.vision.companion_score import SpeakDecision, compute_speak_score

        if not self.enabled:
            return SpeakDecision(score=0.0, action="silent", reason="watch_along_disabled")

        ts = time.time() if now is None else float(now)
        is_dark = is_low_contrast_or_dark(frame)
        dist = 0
        if not is_dark:
            dhash = compute_dhash_64(frame)
            if self._last_dhash is not None:
                dist = hamming_distance(self._last_dhash, dhash)
            self._last_dhash = dhash
        self._last_sample_ts = ts

        since_last = (ts - self._last_emit_ts) if self._last_emit_ts is not None else None
        decision = compute_speak_score(
            media_snap=media_snap,
            prev_media_snap=prev_media_snap,
            just_paused=just_paused,
            episode_changed=episode_changed,
            hamming_dist=dist,
            is_dark_or_low_contrast=is_dark,
            signals=signals,
            since_last_speak_sec=since_last,
            spoiler_hit=spoiler_hit,
            candidate_timestamp_sec=candidate_timestamp_sec,
            spoiler_guard=self.spoiler_guard,
        )
        if decision.action == "speak":
            self._last_emit_ts = ts
        return decision


@dataclass(frozen=True)
class IslandLifeBadge:
    text: str
    kind: str
    has_glow: bool = False
    unread_count: int = 0
    tooltip: str = ""


def build_island_life_badge(
    app_dir: str,
    media_snap: Optional[MediaSnapshot] = None,
    *,
    watch_along_enabled: bool = False,
) -> IslandLifeBadge:
    """只读生成灵动岛极简轻标签与微光角标（绝不在聊天框增加按钮）。"""
    # 1) 一起看模式优先显示
    if watch_along_enabled and media_snap is not None and media_snap.status in ("playing", "paused"):
        title_hint = (media_snap.title or "").strip()[:12]
        return IslandLifeBadge(
            text="🎬 一起看中",
            kind="watch_along",
            has_glow=True,
            tooltip=f"正在一起看《{title_hint}》" if title_hint else "一起看模式已开启",
        )

    ledger = LifeLedger(app_dir)
    try:
        # 2) 未读晨间梦境日记 / 时间胶囊微光角标
        unread = ledger.unread_count()
        if unread > 0:
            latest = ledger.list_unread_journals(limit=1)
            jkind = latest[0].kind if latest else "dream"
            label = "✦ 新梦境日记" if jkind == "dream" else "✦ 新时间胶囊"
            tip = latest[0].title if latest else "点击查看未读小信"
            return IslandLifeBadge(
                text=label,
                kind="journal",
                has_glow=True,
                unread_count=unread,
                tooltip=tip,
            )

        # 3) 正在听歌/看视频轻标签
        if media_snap is not None and media_snap.status == "playing" and media_snap.title:
            short = media_snap.title.strip()[:10]
            return IslandLifeBadge(
                text=f"🎧 {short}",
                kind="media",
                has_glow=False,
                tooltip=f"{media_snap.platform} · {media_snap.title}",
            )

        # 4) 回落真实生活状态轻标签
        snap = LivingLifeScheduler(ledger).get_readonly_snapshot()
        return IslandLifeBadge(
            text=snap.island_tag,
            kind=snap.activity,
            has_glow=False,
            tooltip=snap.causal_reason or snap.island_tag,
        )
    finally:
        ledger.close()
