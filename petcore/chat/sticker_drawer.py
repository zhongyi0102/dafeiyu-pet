# -*- coding: utf-8 -*-
"""sticker_drawer.py — 极简表情抽屉（大肥鱼 / 我的收藏 / 最近使用）与发送挂载（PySide6）。"""
from __future__ import annotations

import os
import time
from typing import Any, Sequence

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from petcore.chat.sprite_sticker import SpriteStickerWidget
from petcore.chat.sticker_vault import (
    SUPPORTED_STICKER_EXTS,
    get_custom_sticker,
    import_custom_sticker,
    list_custom_stickers,
    list_recent_stickers,
    record_recent,
    steal_and_tag_sticker_async,
)
from petcore.chat.stickers_manifest import get_builtin_sticker, list_builtin_stickers

_DRAWER_W = 340
_DRAWER_H = 300
_GRID_COLS = 4
_CELL_ICON_SIZE = 56


def _resolve_app_dir(app_dir: str = "") -> str:
    if app_dir:
        return app_dir
    try:
        from petcore.consts import APP_DIR
        return APP_DIR
    except Exception:
        return ""


class _StickerTile(QFrame):
    """抽屉中的单个动态贴纸卡片。"""

    picked = Signal(dict)

    def __init__(
        self,
        spec: dict[str, Any],
        *,
        app_dir: str = "",
        assets_dir: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("StickerDrawerTile")
        self._spec = dict(spec)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(74, 82)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(0)
        self.sticker = SpriteStickerWidget(
            spec,
            size=_CELL_ICON_SIZE,
            assets_dir=assets_dir,
            app_dir=app_dir,
            show_caption=True,
            parent=self,
        )
        self.sticker.clicked.connect(lambda _s: self.picked.emit(dict(self._spec)))
        lay.addWidget(self.sticker, 0, Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet(
            "QFrame#StickerDrawerTile{background:transparent;border-radius:8px;}"
            "QFrame#StickerDrawerTile:hover{background:rgba(91,141,239,0.10);}"
        )

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.picked.emit(dict(self._spec))
        super().mouseReleaseEvent(event)


class StickerDrawerPopup(QFrame):
    """输入框上方极简悬浮表情抽屉（3 Tab：大肥鱼 / 我的收藏 / 最近使用）。"""

    sticker_selected = Signal(dict)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        app_dir: str = "",
        assets_dir: str = "",
        cfg_getter=None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("StickerDrawerPopup")
        self._app_dir = app_dir
        self._assets_dir = assets_dir
        self._cfg_getter = cfg_getter
        self.setFixedSize(_DRAWER_W, _DRAWER_H)
        self.setAcceptDrops(True)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(4)

        self.tabs = QTabWidget(self)
        self.tabs.setObjectName("StickerDrawerTabs")
        lay.addWidget(self.tabs, 1)

        self._builtin_grid, builtin_page = self._make_grid_page()
        self._fav_grid, fav_page = self._make_fav_page()
        self._recent_grid, recent_page = self._make_grid_page()

        self.tabs.addTab(builtin_page, "大肥鱼")
        self.tabs.addTab(fav_page, "我的收藏")
        self.tabs.addTab(recent_page, "最近使用")
        self.tabs.currentChanged.connect(self._on_tab_changed)

        self.setStyleSheet(
            "QFrame#StickerDrawerPopup{"
            "background:#ffffff;border:1px solid #d7e0ef;border-radius:12px;}"
            "QTabWidget#StickerDrawerTabs::pane{border:none;background:transparent;}"
            "QPushButton#StickerImportBtn{"
            "background:#eef4ff;color:#3559a6;border:1px solid #cdddfa;"
            "border-radius:8px;padding:3px 10px;font-size:12px;}"
            "QPushButton#StickerImportBtn:hover{background:#e1ecff;}"
        )
        self._populate_builtin()
        self.hide()

    def _make_grid_page(self) -> tuple[QGridLayout, QWidget]:
        page = QWidget(self)
        pl = QVBoxLayout(page)
        pl.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(page)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget(scroll)
        grid = QGridLayout(inner)
        grid.setContentsMargins(4, 4, 4, 4)
        grid.setSpacing(4)
        grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        scroll.setWidget(inner)
        pl.addWidget(scroll, 1)
        return grid, page

    def _make_fav_page(self) -> tuple[QGridLayout, QWidget]:
        page = QWidget(self)
        pl = QVBoxLayout(page)
        pl.setContentsMargins(2, 4, 2, 2)
        pl.setSpacing(4)
        top = QHBoxLayout()
        top.setContentsMargins(4, 0, 4, 0)
        hint = QLabel("拖拽图片到此或点击导入", page)
        hint.setStyleSheet("color:#667085;font-size:11px;")
        self.import_btn = QPushButton("+ 导入", page)
        self.import_btn.setObjectName("StickerImportBtn")
        self.import_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.import_btn.clicked.connect(self._on_import_clicked)
        top.addWidget(hint, 1)
        top.addWidget(self.import_btn, 0)
        pl.addLayout(top)

        grid, grid_wrap = self._make_grid_page()
        pl.addWidget(grid_wrap, 1)
        return grid, page

    def _clear_grid(self, grid: QGridLayout) -> None:
        while grid.count():
            item = grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.deleteLater()

    def _fill_grid(self, grid: QGridLayout, specs: Sequence[dict[str, Any]], empty_tip: str) -> None:
        self._clear_grid(grid)
        if not specs:
            lbl = QLabel(empty_tip)
            lbl.setStyleSheet("color:#8b95a7;font-size:12px;padding:18px;")
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            grid.addWidget(lbl, 0, 0, 1, _GRID_COLS)
            return
        app_dir = _resolve_app_dir(self._app_dir)
        for idx, spec in enumerate(specs):
            tile = _StickerTile(spec, app_dir=app_dir, assets_dir=self._assets_dir)
            tile.picked.connect(self._on_tile_picked)
            grid.addWidget(tile, idx // _GRID_COLS, idx % _GRID_COLS)

    def _populate_builtin(self) -> None:
        specs = [
            {
                "id": it["id"],
                "kind": "builtin",
                "anim_dir": it["anim_dir"],
                "file_path": "",
                "caption": it["caption"],
                "emoji": it["emoji"],
                "emo_group": it["emo_group"],
                "fps": it["fps"],
            }
            for it in list_builtin_stickers()
        ]
        self._fill_grid(self._builtin_grid, specs, "暂无内置表情")

    def refresh_favorites(self) -> list[dict[str, Any]]:
        app_dir = _resolve_app_dir(self._app_dir)
        items = list_custom_stickers(app_dir, limit=120)
        self._fill_grid(self._fav_grid, items, "还没有收藏表情，点右上角「+ 导入」添加吧")
        return items

    def refresh_recent(self) -> list[dict[str, Any]]:
        app_dir = _resolve_app_dir(self._app_dir)
        recs = list_recent_stickers(app_dir, limit=28)
        resolved: list[dict[str, Any]] = []
        for r in recs:
            sid = r["sticker_id"]
            bi = get_builtin_sticker(sid)
            if bi:
                resolved.append({
                    "id": bi["id"],
                    "kind": "builtin",
                    "anim_dir": bi["anim_dir"],
                    "file_path": "",
                    "caption": bi["caption"],
                    "emoji": bi["emoji"],
                    "emo_group": bi["emo_group"],
                    "fps": bi["fps"],
                })
            else:
                cu = get_custom_sticker(app_dir, sid)
                if cu and os.path.isfile(cu["file_path"]):
                    resolved.append(cu)
        self._fill_grid(self._recent_grid, resolved, "最近还没有发过表情哦")
        return resolved

    def _on_tab_changed(self, idx: int) -> None:
        if idx == 1:
            self.refresh_favorites()
        elif idx == 2:
            self.refresh_recent()

    def _on_tile_picked(self, spec: dict[str, Any]) -> None:
        self.hide()
        self.sticker_selected.emit(spec)

    def _on_import_clicked(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "导入自定义表情",
            "",
            "图片 (*.png *.gif *.webp *.apng *.jpg *.jpeg)",
        )
        if paths:
            self.import_files(paths)

    def import_files(self, paths: Sequence[str]) -> list[dict[str, Any]]:
        """批量导入自定义表情到 vault 并后台静默打标。"""
        app_dir = _resolve_app_dir(self._app_dir)
        cfg = self._cfg_getter() if callable(self._cfg_getter) else None
        added: list[dict[str, Any]] = []
        for p in paths:
            if not p or not os.path.isfile(p):
                continue
            ext = os.path.splitext(p)[1].lower()
            if ext not in SUPPORTED_STICKER_EXTS:
                continue
            rec = import_custom_sticker(app_dir, p, source="import")
            steal_and_tag_sticker_async(app_dir, rec["file_path"], cfg=cfg, source="import")
            added.append(rec)
        if added:
            self.refresh_favorites()
        return added

    def dragEnterEvent(self, event) -> None:
        md = event.mimeData()
        if md and md.hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        md = event.mimeData()
        if not md or not md.hasUrls():
            return
        local_paths = [u.toLocalFile() for u in md.urls() if u.isLocalFile()]
        if self.import_files(local_paths):
            self.tabs.setCurrentIndex(1)
        event.acceptProposedAction()

    def position_above(self, anchor: QWidget) -> None:
        parent = self.parentWidget()
        if parent is None or anchor is None:
            return
        top_left = anchor.mapTo(parent, QPoint(0, 0))
        x = max(8, min(top_left.x(), parent.width() - self.width() - 8))
        y = max(8, top_left.y() - self.height() - 6)
        self.move(x, y)
        self.raise_()
        if self.tabs.currentIndex() == 1:
            self.refresh_favorites()
        elif self.tabs.currentIndex() == 2:
            self.refresh_recent()
        self.show()

    def toggle_above(self, anchor: QWidget) -> None:
        if self.isVisible():
            self.hide()
        else:
            self.position_above(anchor)


def send_user_sticker(win, spec: dict[str, Any]) -> bool:
    """用户点选表情发出：渲染用户贴纸气泡 + 传文字描述给对话大脑 + 静默偷图打标。"""
    if not spec or getattr(win, "busy", False):
        return False
    sess = win._current_session() if hasattr(win, "_current_session") else None
    if sess is None:
        return False

    app_dir = _resolve_app_dir(getattr(win, "_chat_runtime", {}).get("APP_DIR", ""))
    sid = str(spec.get("id") or spec.get("key") or "")
    caption = str(spec.get("caption") or "表情")
    if sid:
        try:
            record_recent(app_dir, sid)
        except Exception:
            pass

    if spec.get("kind") == "custom" and spec.get("file_path"):
        cfg = getattr(getattr(win, "pet", None), "cfg", None)
        steal_and_tag_sticker_async(
            app_dir, spec["file_path"], cfg=cfg, hint_text=caption, source="user_sent"
        )

    desc_text = f"[发送了表情：{caption}]"
    ts = time.time()
    sticker_payload = {
        "id": sid,
        "kind": spec.get("kind") or "builtin",
        "anim_dir": spec.get("anim_dir") or "",
        "file_path": spec.get("file_path") or "",
        "caption": caption,
        "emoji": spec.get("emoji") or "🐟",
        "emo_group": spec.get("emo_group") or "neutral",
        "fps": int(spec.get("fps") or 16),
    }
    msg = {
        "role": "user",
        "content": desc_text,
        "sticker": sticker_payload,
        "ts": ts,
    }
    win.messages.append(msg)
    if hasattr(win, "_maybe_auto_title"):
        win._maybe_auto_title(caption)
    win._turn_user_bubble = win._add_bubble(
        "user", "", ts=ts, msg_ref=msg, sticker=sticker_payload
    )
    win._turn_user_text = desc_text
    if hasattr(win, "save_history"):
        win.save_history()

    if hasattr(win, "_start_plain_chat"):
        win._start_plain_chat(desc_text)
    return True


def attach_sticker_drawer_to_chat(win) -> None:
    """在聊天输入框左侧工具行挂载线性 SVG 表情按钮并绑定悬浮表情抽屉。"""
    botrow = getattr(win, "_botrow", None)
    if botrow is None:
        return
    from petcore.chat.svg_icons import render_svg_icon
    from petcore.chat.ui_tokens import (
        BTN_TOOL, ICON_DEFAULT, ICON_TOOL, RADIUS_BTN, SURFACE_HOVER,
    )
    btn = QPushButton("")
    btn.setObjectName("StickerDrawerBtn")
    btn.setFixedSize(BTN_TOOL, BTN_TOOL)
    btn.setIcon(render_svg_icon("smile", color=ICON_DEFAULT, size=ICON_TOOL))
    btn.setIconSize(QSize(ICON_TOOL, ICON_TOOL))
    btn.setToolTip("发送表情（大肥鱼 / 我的收藏 / 最近使用）")
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    btn.setStyleSheet(
        "QPushButton#StickerDrawerBtn{"
        "background:transparent;border:none;border-radius:%dpx;padding:0;}"
        "QPushButton#StickerDrawerBtn:hover{background:%s;}"
        "QPushButton#StickerDrawerBtn:pressed{background:rgba(15,23,42,0.10);}"
        % (RADIUS_BTN, SURFACE_HOVER)
    )
    left_tools = getattr(win, "_left_tools", None)
    if left_tools is not None:
        left_tools.addWidget(btn, 0)
    else:
        botrow.insertWidget(1, btn, 0)
    win.sticker_btn = btn

    app_dir = _resolve_app_dir(getattr(win, "_chat_runtime", {}).get("APP_DIR", ""))
    drawer = StickerDrawerPopup(
        win,
        app_dir=app_dir,
        cfg_getter=lambda: getattr(getattr(win, "pet", None), "cfg", None),
    )
    drawer.sticker_selected.connect(lambda spec: send_user_sticker(win, spec))
    btn.clicked.connect(lambda: drawer.toggle_above(getattr(win, "input_card", btn)))
    win.sticker_drawer = drawer
