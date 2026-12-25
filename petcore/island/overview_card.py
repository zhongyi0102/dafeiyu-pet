# -*- coding: utf-8 -*-
"""overview_card.py — 展开态「概览」双列仪表盘与卡片刷新。"""
from __future__ import annotations

from collections.abc import Mapping
import logging
import time

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from petcore.island.companion_sync import compute_island_companion_notice
from petcore.island.todo_table import todo_display_fields
from petcore.todo.manager import todo_rows

LOG = logging.getLogger(__name__)

OVERVIEW_TODO_ROWS = 3
GREETING_TITLE = "🐟 大肥鱼陪着你"
GREETING_SUB = "今天也要记得喝水、起来走走呀"


class ClickableCard(QFrame):
    """可点击圆角子卡片：左键在卡片内抬起时发出 clicked。"""

    clicked = Signal()

    def __init__(self, parent=None, object_name: str = "IslandCard") -> None:
        super().__init__(parent)
        self.setObjectName(object_name)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setProperty("clickable", True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)


def _small_label(text: str = "", *, tone: str = "muted", name: str = "") -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setProperty("islandTone", tone)
    label.setProperty("islandSmall", True)
    if name:
        label.setObjectName(name)
    label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    return label


def build_overview_page(window) -> None:
    """构建「概览」页：顶部媒体/问候横卡 + 下方待办/状态双列圆角卡。"""
    window.overview_page, layout = window.page("概览")
    layout.setSpacing(8)
    _build_hero(window, layout)
    _build_columns(window, layout)


def _build_hero(window, layout) -> None:
    """顶部横卡：正在播音乐摘要，无播放时展示未读搭话或轻问候。"""
    owner = window.owner
    hero = ClickableCard(window.overview_page, "IslandOverviewHero")
    hero_layout = QHBoxLayout(hero)
    hero_layout.setContentsMargins(12, 10, 10, 10)
    hero_layout.setSpacing(8)
    text_col = QVBoxLayout()
    text_col.setSpacing(2)
    hero_title = QLabel(GREETING_TITLE)
    hero_title.setObjectName("IslandOverviewTitle")
    hero_title.setTextFormat(Qt.TextFormat.PlainText)
    hero_sub = QLabel(GREETING_SUB)
    hero_sub.setObjectName("IslandOverviewSub")
    hero_sub.setTextFormat(Qt.TextFormat.PlainText)
    text_col.addWidget(hero_title)
    text_col.addWidget(hero_sub)
    hero_layout.addLayout(text_col, 1)
    hero_pause = QPushButton("⏸", hero)
    hero_pause.setObjectName("IslandCardAction")
    hero_pause.setFixedSize(28, 28)
    hero_pause.setCursor(Qt.CursorShape.PointingHandCursor)
    hero_pause.setToolTip("暂停播放")
    hero_pause.setAccessibleName("暂停或继续播放音乐")
    hero_pause.clicked.connect(lambda: owner.on_capsule_control("pause_toggle"))
    hero_next = QPushButton("⏭", hero)
    hero_next.setObjectName("IslandCardAction")
    hero_next.setFixedSize(28, 28)
    hero_next.setCursor(Qt.CursorShape.PointingHandCursor)
    hero_next.setToolTip("下一首")
    hero_next.setAccessibleName("切到下一首音乐")
    hero_next.clicked.connect(lambda: owner.on_capsule_control("next"))
    hero_layout.addWidget(hero_pause, 0, Qt.AlignmentFlag.AlignVCenter)
    hero_layout.addWidget(hero_next, 0, Qt.AlignmentFlag.AlignVCenter)
    hero.clicked.connect(lambda: window.select_segment("music"))
    hero.installEventFilter(window)
    for child in hero.findChildren(QWidget):
        child.installEventFilter(window)
    layout.addWidget(hero)
    window.overview_hero = hero
    window.overview_hero_title = hero_title
    window.overview_hero_sub = hero_sub
    window.overview_hero_pause = hero_pause
    window.overview_hero_next = hero_next


def _build_columns(window, layout) -> None:
    """下方双列圆角卡：左「最近待办」，右「此刻状态」。"""
    columns = QWidget(window.overview_page)
    columns_layout = QHBoxLayout(columns)
    columns_layout.setContentsMargins(0, 0, 0, 0)
    columns_layout.setSpacing(8)

    todo_card = ClickableCard(columns, "IslandCard")
    todo_layout = QVBoxLayout(todo_card)
    todo_layout.setContentsMargins(12, 10, 12, 10)
    todo_layout.setSpacing(4)
    todo_heading = QLabel("最近待办")
    todo_heading.setObjectName("IslandCardHeading")
    todo_layout.addWidget(todo_heading)
    todo_labels = []
    for _index in range(OVERVIEW_TODO_ROWS):
        row = _small_label("", tone="primary")
        row.setWordWrap(False)
        todo_layout.addWidget(row)
        todo_labels.append(row)
    todo_more = _small_label("", tone="muted")
    todo_layout.addWidget(todo_more)
    todo_layout.addStretch(1)
    todo_card.clicked.connect(lambda: window.select_segment("daily"))
    todo_card.installEventFilter(window)
    for child in todo_card.findChildren(QWidget):
        child.installEventFilter(window)
    columns_layout.addWidget(todo_card, 1)
    window.overview_todo_labels = todo_labels
    window.overview_todo_more = todo_more

    status_card = ClickableCard(columns, "IslandCard")
    status_layout = QVBoxLayout(status_card)
    status_layout.setContentsMargins(12, 10, 12, 10)
    status_layout.setSpacing(4)
    status_heading = QLabel("此刻状态")
    status_heading.setObjectName("IslandCardHeading")
    status_layout.addWidget(status_heading)
    weather_line = _small_label("天气 · 暂无数据", tone="primary")
    weather_line.setWordWrap(True)
    health_line = _small_label("健康 · 暂无提醒", tone="primary")
    health_line.setWordWrap(True)
    bluetooth_line = _small_label("蓝牙 · 未连接设备", tone="primary")
    bluetooth_line.setWordWrap(True)
    status_layout.addWidget(weather_line)
    status_layout.addWidget(health_line)
    status_layout.addWidget(bluetooth_line)
    status_layout.addStretch(1)
    status_card.clicked.connect(lambda: window.select_segment("status"))
    status_card.installEventFilter(window)
    for child in status_card.findChildren(QWidget):
        child.installEventFilter(window)
    columns_layout.addWidget(status_card, 1)
    window.overview_weather_line = weather_line
    window.overview_health_line = health_line
    window.overview_bluetooth_line = bluetooth_line

    layout.addWidget(columns)


def _media_summary(window):
    """返回 (标题, 副标题, 是否播放中) 或 None。"""
    owner = getattr(window, "owner", None)
    snap = getattr(owner, "_folia_now_playing", None) if owner is not None else None
    if snap is not None and getattr(snap, "active", False) and str(getattr(snap, "title", "") or "").strip():
        title = str(snap.title).strip()
        artist = str(getattr(snap, "artist", "") or "").strip()
        playing = bool(getattr(snap, "playing", False))
        return ("🎵 " if playing else "⏸ ") + title, artist or "Folia 音乐", playing
    page = getattr(window, "music_page", None)
    if page is not None and getattr(page, "_playing", False):
        meta_fn = getattr(page, "current_track_meta", None)
        title, artist = meta_fn() if callable(meta_fn) else ("", "")
        if title:
            return "🎵 " + title, artist or "大肥鱼翻唱歌单", True
    return None


def _todo_lines(app):
    state = getattr(app, "state", None)
    todos = (state.data("todo") or {}).get("todos") or () if state is not None else ()
    pending = todo_rows(todos, "pending")
    now = time.time()
    lines = []
    for row in pending[:OVERVIEW_TODO_ROWS]:
        fields = todo_display_fields(row, now)
        text = str(fields.get("text") or "").strip() or "（无内容）"
        if len(text) > 12:
            text = text[:11].rstrip() + "…"
        stamp = str(fields.get("reminder_time") or "").replace("\n", " ").strip()
        lines.append("· %s%s" % (text, ("  " + stamp) if stamp else ""))
    return lines, max(0, len(pending) - OVERVIEW_TODO_ROWS)


def _weather_line(app) -> str:
    state = getattr(app, "state", None)
    data = state.data("weather") or {} if state is not None else {}
    snapshot = data.get("snapshot") if isinstance(data, Mapping) else None
    city = str(data.get("city") or "").strip() if isinstance(data, Mapping) else ""
    if isinstance(snapshot, Mapping) and snapshot.get("temperature") is not None:
        name = str(snapshot.get("city") or city or "").strip()
        desc = str(snapshot.get("description") or "").strip()
        return "天气 · %s%g°C %s" % ((name + " ") if name else "", snapshot["temperature"], desc)
    return "天气 · 已设置 %s，待查询" % city if city else "天气 · 未设置城市"


def _health_line(app) -> str:
    state = getattr(app, "state", None)
    data = state.data("reminder") or {} if state is not None else {}
    health = data.get("health") if isinstance(data, Mapping) else None
    if not isinstance(health, Mapping):
        return "健康 · 暂无提醒"
    now = time.time()
    best = None
    for kind, title in (("water", "喝水"), ("stand", "起身"), ("eyes", "护眼")):
        value = health.get(kind)
        if not isinstance(value, Mapping) or not value.get("on", True):
            continue
        until = float(value.get("snoozed_until") or 0)
        if until > now:
            remain = until - now
            label = "%s · 已延后 %d 分钟" % (title, max(1, int((remain + 59) // 60)))
        else:
            minutes = int(value.get("minutes") or 0)
            if minutes <= 0:
                continue
            remain = minutes * 60.0
            label = "%s · 约 %d 分钟后" % (title, minutes)
        if best is None or remain < best[0]:
            best = (remain, label)
    return "健康 · " + best[1] if best else "健康 · 提醒已关闭"


def _bluetooth_line(app) -> str:
    state = getattr(app, "state", None)
    data = state.data("bluetooth") or {} if state is not None else {}
    snapshot = data.get("snapshot") if isinstance(data, Mapping) else None
    devices = (snapshot or {}).get("devices") if isinstance(snapshot, Mapping) else None
    if not devices:
        return "蓝牙 · 未连接设备"
    first = devices[0] if isinstance(devices[0], Mapping) else {}
    name = str(first.get("name") or "").strip() or "未知设备"
    more = " 等 %d 台" % len(devices) if len(devices) > 1 else ""
    return "蓝牙 · %s%s" % (name, more)


def sync_wake_badge(window) -> None:
    """刷新唤醒徽章未读圆点。"""
    badge = getattr(window, "wake_btn", None)
    if badge is None:
        return
    owner = getattr(window, "owner", None)
    app = getattr(owner, "app", None) if owner is not None else None
    notice = compute_island_companion_notice(app) if app is not None else None
    unread = notice is not None
    badge.setText("🐟•" if unread else "🐟")
    if badge.property("islandUnread") != ("true" if unread else "false"):
        badge.setProperty("islandUnread", "true" if unread else "false")
        badge.style().unpolish(badge)
        badge.style().polish(badge)
        badge.update()
    badge.setToolTip(str(notice.get("summary")) if unread else "唤醒大肥鱼")


def refresh_overview(window) -> None:
    """按当前状态刷新概览页；无概览页时静默返回。"""
    if not hasattr(window, "overview_hero"):
        return
    owner = getattr(window, "owner", None)
    app = getattr(owner, "app", None) if owner is not None else None
    try:
        sync_wake_badge(window)
        media = _media_summary(window)
        if media is not None:
            title, sub, playing = media
            window.overview_hero_title.setText(title)
            window.overview_hero_sub.setText(sub)
            window.overview_hero_pause.setText("⏸" if playing else "▶")
            window.overview_hero_pause.setToolTip("暂停播放" if playing else "继续播放")
            window.overview_hero_pause.show()
            window.overview_hero_next.show()
        else:
            notice = compute_island_companion_notice(app) if app is not None else None
            if notice is not None:
                window.overview_hero_title.setText("🐟 " + str(notice.get("summary") or ""))
                window.overview_hero_sub.setText("大肥鱼刚找过你，点这里去音乐页或点左侧徽章接话")
            else:
                window.overview_hero_title.setText(GREETING_TITLE)
                window.overview_hero_sub.setText(GREETING_SUB)
            window.overview_hero_pause.hide()
            window.overview_hero_next.hide()
        lines, more = _todo_lines(app)
        for label, text in zip(window.overview_todo_labels, lines + [""] * OVERVIEW_TODO_ROWS):
            label.setText(text)
            label.setVisible(bool(text))
        window.overview_todo_more.setText(("还有 %d 项未显示" % more) if more else ("暂无待办" if not lines else "点击查看全部待办"))
        window.overview_weather_line.setText(_weather_line(app))
        window.overview_health_line.setText(_health_line(app))
        window.overview_bluetooth_line.setText(_bluetooth_line(app))
    except Exception as exc:
        LOG.debug("[island.overview_card] 刷新概览失败: %s", exc)
