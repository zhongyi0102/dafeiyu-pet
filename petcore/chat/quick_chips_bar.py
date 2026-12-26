# -*- coding: utf-8 -*-
"""quick_chips_bar.py — 动态追问芯片栏与轻量桌宠表情贴纸（方案 B Phase 2）。

设计要点：
- QuickChipsBar：最多 3 个动态追问芯片，单条严格 <= 10 字，仅挂在最新 AI 回复后，发送新消息后自动收起；
- generate_followup_chips：结合回复主题、工具类型或 ESM 状态生成自然追问；
- StickerBubbleWidget：支持 `sticker` 字段或 `[sticker:name]` 标记，本地素材存在时渲染图片，缺失时优雅降级为大号表情气泡。
"""
from __future__ import annotations

import os
import re
from typing import Any, Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

MAX_CHIPS = 3
MAX_CHIP_CHARS = 10

_STICKER_TAG_RE = re.compile(r"\[sticker:([a-zA-Z0-9_-]+)\]")

# 内置表情贴纸映射：key -> (降级大号表情, 简短角标, 可选本地文件名)
STICKER_CATALOG: dict[str, tuple[str, str, str]] = {
    "happy": ("🐟✨", "开心吐泡", "happy.png"),
    "hug": ("🫂💙", "抱抱你", "hug.png"),
    "sleepy": ("😴💤", "困困鱼", "sleepy.png"),
    "cheer": ("🎉🐟", "给你加油", "cheer.png"),
    "shy": ("😳🫧", "害羞啦", "shy.png"),
    "music": ("🎵🐠", "听歌摇摆", "music.png"),
    "coffee": ("☕🐟", "摸鱼喝茶", "coffee.png"),
    "thinking": ("🤔💭", "鱼脑思考", "thinking.png"),
    "wow": ("🤩✨", "哇哦", "wow.png"),
}


def _clip_chip(text: str) -> str:
    s = (text or "").strip()
    if len(s) <= MAX_CHIP_CHARS:
        return s
    return s[:MAX_CHIP_CHARS]


def generate_followup_chips(
    reply_text: str,
    *,
    traces: Sequence[dict[str, Any]] | None = None,
    esm_state: str = "",
    max_chips: int = MAX_CHIPS,
) -> list[str]:
    """根据回复内容、工具轨迹与 ESM 情绪状态生成 1–3 个自然追问芯片（每条 <= 10 字）。"""
    text = (reply_text or "").strip()
    if not text:
        return []
    tool_names = {
        str(t.get("name") or t.get("tool_name") or "").lower()
        for t in (traces or ())
        if isinstance(t, dict)
    }
    esm = (esm_state or "").strip().lower()

    if "get_weather" in tool_names or any(k in text for k in ("天气", "气温", "下雨", "多云", "℃", "降雨")):
        candidates = ["明天呢？", "要带伞吗？", "穿什么合适"]
    elif "sing_song" in tool_names or "🎵" in text or any(k in text for k in ("唱完啦", "这首歌", "歌词")):
        candidates = ["单曲循环", "再来一首", "换首轻快的"]
    elif "web_search" in tool_names or "fetch_url" in tool_names:
        candidates = ["再细说说", "总结重点", "还有别的吗"]
    elif "```" in text:
        candidates = ["给个例子", "怎么测试？", "有更简写法吗"]
    elif esm in ("anxious", "sad", "tired", "stressed", "low") or any(
        k in text for k in ("抱抱", "歇会儿", "别太累", "辛苦", "心疼", "早点睡", "喝点水")
    ):
        candidates = ["抱抱你", "刚歇下来", "陪我待会儿"]
    elif esm in ("excited", "happy", "playful"):
        candidates = ["然后呢？", "快细说说", "嘿嘿开心"]
    elif any(k in text for k in ("才没有", "哼", "夸我", "想你", "陪我", "撒娇")):
        candidates = ["就夸你嘛", "真没有吗？", "摸摸头"]
    elif any(k in text for k in ("吃", "饿", "奶茶", "咖啡", "晚饭", "午饭", "宵夜")):
        candidates = ["想吃这个", "刚吃完呢", "你推荐啥"]
    elif any(k in text for k in ("忙完", "工作", "代码", "加班", "项目", "学习")):
        candidates = ["刚忙完", "还在忙呢", "摸会儿鱼"]
    elif text.endswith(("？", "?", "吗", "呀", "呢")):
        candidates = ["嗯嗯对呀", "才没有呢", "你猜猜看"]
    else:
        candidates = ["然后呢？", "哈哈真的吗", "聊点别的"]

    limit = max(1, min(MAX_CHIPS, int(max_chips)))
    out: list[str] = []
    for c in candidates:
        item = _clip_chip(c)
        if item and item not in out:
            out.append(item)
        if len(out) >= limit:
            break
    return out


def extract_sticker_tag(text: str) -> tuple[str, str]:
    """从文本中提取首个 `[sticker:xxx]` 标签，返回 (清洗后文本, sticker_key)。"""
    src = text or ""
    m = _STICKER_TAG_RE.search(src)
    if not m:
        return src, ""
    key = m.group(1).strip().lower()
    cleaned = _STICKER_TAG_RE.sub("", src).strip()
    return cleaned, key


def resolve_sticker_spec(key: str, assets_dir: str = "") -> dict[str, str]:
    """解析贴纸规格：本地素材存在则返回 image_path，缺失则优雅降级为大号表情。"""
    norm = (key or "").strip().lower()
    emoji, caption, fname = STICKER_CATALOG.get(norm, ("🐟", norm or "大肥鱼", f"{norm}.png"))
    img_path = ""
    if assets_dir and fname:
        cand = os.path.join(assets_dir, fname)
        if os.path.isfile(cand):
            img_path = cand
    return {
        "key": norm or "fish",
        "emoji": emoji,
        "caption": caption,
        "image_path": img_path,
    }


class StickerBubbleWidget(QFrame):
    """轻量桌宠表情贴纸控件（委托给 SpriteStickerWidget，支持动态透明底序列帧与优雅降级）。"""

    def __init__(self, sticker_key: Any = "", assets_dir: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("StickerBubble")
        self._spec: dict[str, Any] = {}
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(0)

        from petcore.chat.sprite_sticker import SpriteStickerWidget
        self.sprite_widget = SpriteStickerWidget(
            "", assets_dir=assets_dir, show_caption=True, parent=self
        )
        self.visual_label = self.sprite_widget.visual_label
        self.caption_label = self.sprite_widget.caption_label
        lay.addWidget(self.sprite_widget)

        self.setStyleSheet("QFrame#StickerBubble{background:transparent;border:none;}")
        self.set_sticker(sticker_key, assets_dir=assets_dir)

    def set_sticker(self, sticker_key: Any, assets_dir: str = ""):
        if not sticker_key or (isinstance(sticker_key, str) and not sticker_key.strip()):
            self._spec = {}
            self.sprite_widget.set_sticker("")
            self.hide()
            return
        self.sprite_widget.set_sticker(sticker_key, assets_dir=assets_dir)
        self._spec = self.sprite_widget.sticker_spec()
        self.show()

    def sticker_spec(self) -> dict[str, Any]:
        return dict(self._spec)


class QuickChipsBar(QWidget):
    """动态追问芯片栏（最多 3 个，单条 <= 10 字，点击即发，发送新消息后自动收起）。"""

    chip_clicked = Signal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("QuickChipsBar")
        self._chips: list[str] = []
        self._lay = QHBoxLayout(self)
        # 左右边距 10px 与 InputCard 外层 wrap 边距严格一致：芯片左缘对齐蓝色输入卡左缘
        self._lay.setContentsMargins(10, 2, 10, 2)
        self._lay.setSpacing(6)

        # 右侧轻巧关闭按钮：点击立即收起整条芯片栏
        self.close_btn = QPushButton("×", self)
        self.close_btn.setObjectName("QuickChipsCloseBtn")
        self.close_btn.setFixedSize(22, 22)
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.setToolTip("收起快捷选项")
        self.close_btn.setStyleSheet(
            "QPushButton#QuickChipsCloseBtn{"
            "background:transparent;color:#94a3b8;border:1px solid transparent;"
            "border-radius:11px;font-size:13px;font-weight:600;padding:0;}"
            "QPushButton#QuickChipsCloseBtn:hover{"
            "background:#e4eeff;border-color:#c3d6f7;color:#3d5a99;}"
        )
        self.close_btn.clicked.connect(self.clear_chips)
        self.hide()

    def set_chips(self, chips: Sequence[str] | None):
        while self._lay.count():
            item = self._lay.takeAt(0)
            w = item.widget()
            if w is not None and w is not self.close_btn:
                w.deleteLater()
        self._chips = []
        for raw in (chips or ()):
            label = _clip_chip(str(raw or ""))
            if not label or label in self._chips:
                continue
            self._chips.append(label)
            btn = QPushButton(label, self)
            btn.setObjectName("QuickFollowupChip")
            btn.setFixedHeight(28)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(
                "QPushButton#QuickFollowupChip{"
                "background:#ffffff;color:#274480;border:1px solid #c3d6f7;"
                "border-radius:14px;padding:0 12px;font-size:12px;font-weight:500;}"
                "QPushButton#QuickFollowupChip:hover{"
                "background:#e4eeff;border-color:#4F7DF3;color:#1d3a6b;}"
            )
            btn.clicked.connect(lambda _=False, txt=label: self._on_click(txt))
            self._lay.addWidget(btn)
            if len(self._chips) >= MAX_CHIPS:
                break
        if self._chips:
            self._lay.addStretch(1)
            self._lay.addWidget(self.close_btn, 0, Qt.AlignmentFlag.AlignVCenter)
            self.show()
        else:
            self.hide()

    def chips(self) -> list[str]:
        return list(self._chips)

    def clear_chips(self):
        self.set_chips([])

    def _on_click(self, text: str):
        self.clear_chips()
        self.chip_clicked.emit(text)


def update_window_quick_chips(win, reply_text: str, traces=None) -> list[str]:
    """在最新 AI 回复完成后刷新底部追问芯片栏。"""
    bar = getattr(win, "quick_chips_bar", None)
    if bar is None:
        return []
    esm_state = ""
    try:
        esm = getattr(getattr(win, "pet", None), "_esm_state", None)
        if isinstance(esm, str):
            esm_state = esm
        elif hasattr(esm, "state"):
            esm_state = str(esm.state)
    except Exception:
        pass
    chips = generate_followup_chips(reply_text, traces=traces, esm_state=esm_state)
    bar.set_chips(chips)
    return chips


def hide_window_quick_chips(win) -> None:
    """用户发出新消息或清空/切换会话时自动收起追问芯片栏。"""
    bar = getattr(win, "quick_chips_bar", None)
    if bar is not None:
        bar.clear_chips()
