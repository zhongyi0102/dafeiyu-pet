# -*- coding: utf-8 -*-
"""sprite_sticker.py — 无损透明底动态贴纸控件（PySide6）。

特性：
- 内置大肥鱼序列帧模式：全局共享 QTimer + 帧级 LRU 缓存，按 fps 切换透明底 QPixmap（默认 84px），
  控件不可见/隐藏/销毁时自动注销，CPU/内存极低；
- 自定义表情模式：.gif/.webp/.apng 用 QMovie（不可见时自动暂停），静态图用 QPixmap；
- 右键菜单：支持「复制图片」「另存为…」「加入我的收藏」。
"""
from __future__ import annotations

import functools
import os
import shutil
import weakref
from typing import Any

from PySide6.QtCore import QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QMovie, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QLabel,
    QMenu,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from petcore.chat.sticker_vault import (
    get_custom_sticker,
    import_custom_sticker,
    steal_and_tag_sticker_async,
)
from petcore.chat.stickers_manifest import (
    get_builtin_sticker,
    resolve_builtin_frames,
    scan_anim_frames,
)

DEFAULT_STICKER_SIZE = 84
_ANIMATED_EXTS = frozenset({".gif", ".webp", ".apng"})
_CLOCK_TICK_MS = 33  # ~30Hz 全局共享节拍


@functools.lru_cache(maxsize=256)
def load_scaled_frame(path: str, size: int) -> QPixmap:
    """帧级 LRU 缓存：加载并透明底等比缩放单帧 QPixmap。"""
    if not path or not os.path.isfile(path):
        return QPixmap()
    pm = QPixmap(path)
    if pm.isNull():
        return QPixmap()
    if pm.width() == size and pm.height() == size:
        return pm
    return pm.scaled(
        size, size,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


def clear_frame_cache() -> None:
    """清空帧级 LRU 缓存。"""
    load_scaled_frame.cache_clear()


class _SharedStickerClock:
    """全局共享序列帧定时器：所有可见贴纸共用一个 QTimer，无可见控件时自动停止。"""

    def __init__(self) -> None:
        self._timer: QTimer | None = None
        self._widgets: weakref.WeakSet[SpriteStickerWidget] = weakref.WeakSet()

    def _ensure_timer(self) -> QTimer | None:
        if QApplication.instance() is None:
            return None
        if self._timer is None:
            t = QTimer()
            t.setInterval(_CLOCK_TICK_MS)
            t.timeout.connect(self._on_tick)
            self._timer = t
        return self._timer

    def register(self, widget: SpriteStickerWidget) -> None:
        self._widgets.add(widget)
        t = self._ensure_timer()
        if t is not None and not t.isActive():
            t.start()

    def unregister(self, widget: SpriteStickerWidget) -> None:
        self._widgets.discard(widget)
        if not self._widgets and self._timer is not None and self._timer.isActive():
            self._timer.stop()

    def active_count(self) -> int:
        return len(self._widgets)

    def _on_tick(self) -> None:
        dead: list[SpriteStickerWidget] = []
        for w in list(self._widgets):
            try:
                if not w.isVisible():
                    dead.append(w)
                    continue
                w._advance_frame(_CLOCK_TICK_MS)
            except RuntimeError:
                dead.append(w)
        for w in dead:
            self._widgets.discard(w)
        if not self._widgets and self._timer is not None and self._timer.isActive():
            self._timer.stop()


SHARED_CLOCK = _SharedStickerClock()


def _resolve_app_dir(app_dir: str = "") -> str:
    if app_dir:
        return app_dir
    try:
        from petcore.consts import APP_DIR
        return APP_DIR
    except Exception:
        return ""


def _normalize_dict_sticker(sticker: dict[str, Any]) -> dict[str, Any]:
    spec = dict(sticker)
    sid = str(spec.get("id") or spec.get("key") or "").strip()
    kind = str(spec.get("kind") or "").strip().lower()
    fpath = str(spec.get("file_path") or spec.get("image_path") or "").strip()
    if kind == "custom" or (fpath and os.path.isfile(fpath)):
        return {
            "id": sid or os.path.basename(fpath),
            "key": sid or "custom",
            "kind": "custom",
            "file_path": fpath,
            "image_path": fpath,
            "anim_dir": "",
            "caption": str(spec.get("caption") or "收藏表情"),
            "emoji": str(spec.get("emoji") or "🖼️"),
            "fps": int(spec.get("fps") or 12),
        }
    if not str(spec.get("anim_dir") or "").strip() and sid:
        bi = get_builtin_sticker(sid)
        if bi:
            spec.setdefault("anim_dir", bi["anim_dir"])
            spec.setdefault("caption", bi["caption"])
            spec.setdefault("emoji", bi["emoji"])
            spec.setdefault("fps", bi["fps"])
    spec.setdefault("id", sid or "fish")
    spec.setdefault("key", sid or "fish")
    spec.setdefault("kind", "builtin")
    spec.setdefault("file_path", "")
    spec.setdefault("image_path", "")
    spec.setdefault("caption", sid or "大肥鱼")
    spec.setdefault("emoji", "🐟")
    spec.setdefault("fps", 16)
    return spec


def _normalize_str_sticker(raw: str, assets_dir: str, app_dir: str) -> dict[str, Any]:
    if os.path.isfile(raw):
        return {
            "id": os.path.basename(raw),
            "key": os.path.basename(raw),
            "kind": "custom",
            "file_path": raw,
            "image_path": raw,
            "anim_dir": "",
            "caption": os.path.splitext(os.path.basename(raw))[0][:12] or "表情",
            "emoji": "🖼️",
            "fps": 12,
        }
    if raw.startswith("custom_"):
        rec = get_custom_sticker(_resolve_app_dir(app_dir), raw)
        if rec:
            return {
                "id": rec["id"],
                "key": rec["id"],
                "kind": "custom",
                "file_path": rec["file_path"],
                "image_path": rec["file_path"],
                "anim_dir": "",
                "caption": rec["caption"],
                "emoji": "🖼️",
                "fps": 12,
            }
    if assets_dir:
        cand = os.path.join(assets_dir, f"{raw.lower()}.png")
        if os.path.isfile(cand):
            bi = get_builtin_sticker(raw)
            return {
                "id": raw.lower(),
                "key": raw.lower(),
                "kind": "custom",
                "file_path": cand,
                "image_path": cand,
                "anim_dir": "",
                "caption": (bi["caption"] if bi else raw),
                "emoji": (bi["emoji"] if bi else "🐟"),
                "fps": 12,
            }
    bi = get_builtin_sticker(raw)
    if bi:
        return {
            "id": bi["id"],
            "key": raw.lower(),
            "kind": "builtin",
            "anim_dir": bi["anim_dir"],
            "file_path": "",
            "image_path": "",
            "caption": bi["caption"],
            "emoji": bi["emoji"],
            "fps": int(bi.get("fps") or 16),
        }
    return {
        "id": raw.lower(),
        "key": raw.lower(),
        "kind": "fallback",
        "anim_dir": "",
        "file_path": "",
        "image_path": "",
        "caption": raw,
        "emoji": "🐟",
        "fps": 12,
    }


def normalize_sticker_input(
    sticker: str | dict[str, Any] | None,
    *,
    assets_dir: str = "",
    app_dir: str = "",
) -> dict[str, Any]:
    """将字符串 key / 路径 / dict 规格统一解析为渲染字典。"""
    if not sticker:
        return {}
    if isinstance(sticker, dict):
        return _normalize_dict_sticker(sticker)
    raw = str(sticker).strip()
    if not raw:
        return {}
    return _normalize_str_sticker(raw, assets_dir=assets_dir, app_dir=app_dir)


class SpriteStickerWidget(QFrame):
    """无损透明底动态贴纸控件（序列帧 / QMovie / 静态图 / emoji 降级）。"""

    collected = Signal(dict)
    clicked = Signal(dict)

    def __init__(
        self,
        sticker: str | dict[str, Any] | None = None,
        *,
        size: int = DEFAULT_STICKER_SIZE,
        assets_dir: str = "",
        app_dir: str = "",
        show_caption: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("SpriteSticker")
        self._size = max(40, int(size))
        self._app_dir = app_dir
        self._show_caption = bool(show_caption)
        self._spec: dict[str, Any] = {}
        self._frames: list[str] = []
        self._frame_idx: int = 0
        self._accum_ms: float = 0.0
        self._frame_interval_ms: float = 62.5
        self._movie: QMovie | None = None
        self._current_source_path: str = ""

        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._open_context_menu)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 4)
        lay.setSpacing(2)

        self.visual_label = QLabel("", self)
        self.visual_label.setObjectName("StickerVisual")
        self.visual_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.visual_label.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        lay.addWidget(self.visual_label)

        self.caption_label = QLabel("", self)
        self.caption_label.setObjectName("StickerCaption")
        self.caption_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.caption_label.setVisible(self._show_caption)
        lay.addWidget(self.caption_label)

        self.setStyleSheet(
            "QFrame#SpriteSticker{background:transparent;border:none;}"
            "QLabel#StickerVisual{font-size:36px;background:transparent;border:none;}"
            "QLabel#StickerCaption{color:#667085;font-size:11px;background:transparent;border:none;}"
        )
        self.set_sticker(sticker, assets_dir=assets_dir)

    def _stop_media(self) -> None:
        SHARED_CLOCK.unregister(self)
        if self._movie is not None:
            try:
                self._movie.stop()
                self._movie.deleteLater()
            except Exception:
                pass
            self._movie = None
        self._frames = []
        self._frame_idx = 0
        self._accum_ms = 0.0
        self._current_source_path = ""

    def set_sticker(self, sticker: str | dict[str, Any] | None, assets_dir: str = "") -> None:
        self._stop_media()
        if not sticker or (isinstance(sticker, str) and not sticker.strip()):
            self._spec = {}
            self.hide()
            return
        spec = normalize_sticker_input(sticker, assets_dir=assets_dir, app_dir=self._app_dir)
        self._spec = spec
        fps = max(4, min(30, int(spec.get("fps") or 16)))
        self._frame_interval_ms = 1000.0 / float(fps)

        rendered = False
        kind = spec.get("kind")
        if kind == "custom":
            rendered = self._load_custom_file(spec.get("file_path") or "")
        elif kind == "builtin":
            frames = (
                scan_anim_frames(spec.get("anim_dir") or "", assets_dir=assets_dir)
                if assets_dir
                else resolve_builtin_frames(spec.get("id") or "")
            )
            if frames:
                self._frames = frames
                self._current_source_path = frames[0]
                pm = load_scaled_frame(frames[0], self._size)
                if not pm.isNull():
                    self.visual_label.setMovie(None)
                    self.visual_label.setPixmap(pm)
                    self.visual_label.setText("")
                    self.visual_label.setFixedSize(self._size, self._size)
                    rendered = True
                    if self.isVisible() and len(frames) > 1:
                        SHARED_CLOCK.register(self)

        if not rendered:
            self.visual_label.setMovie(None)
            self.visual_label.setPixmap(QPixmap())
            self.visual_label.setFixedSize(QSize(16777215, 16777215))
            self.visual_label.setMinimumSize(0, 0)
            self.visual_label.setText(str(spec.get("emoji") or "🐟"))

        cap = str(spec.get("caption") or "")
        self.caption_label.setText(cap)
        self.caption_label.setVisible(self._show_caption and bool(cap))
        self.show()

    def _load_custom_file(self, path: str) -> bool:
        if not path or not os.path.isfile(path):
            return False
        self._current_source_path = path
        ext = os.path.splitext(path)[1].lower()
        if ext in _ANIMATED_EXTS:
            mv = QMovie(path, parent=self)
            if mv.isValid():
                mv.setScaledSize(QSize(self._size, self._size))
                self._movie = mv
                self.visual_label.setText("")
                self.visual_label.setFixedSize(self._size, self._size)
                self.visual_label.setMovie(mv)
                mv.start()
                if not self.isVisible():
                    mv.setPaused(True)
                return True
        pm = load_scaled_frame(path, self._size)
        if pm.isNull():
            return False
        self.visual_label.setMovie(None)
        self.visual_label.setText("")
        self.visual_label.setFixedSize(self._size, self._size)
        self.visual_label.setPixmap(pm)
        return True

    def _advance_frame(self, delta_ms: int) -> None:
        if len(self._frames) <= 1:
            return
        self._accum_ms += float(delta_ms)
        if self._accum_ms < self._frame_interval_ms:
            return
        steps = int(self._accum_ms // self._frame_interval_ms)
        self._accum_ms -= steps * self._frame_interval_ms
        self._frame_idx = (self._frame_idx + steps) % len(self._frames)
        path = self._frames[self._frame_idx]
        self._current_source_path = path
        pm = load_scaled_frame(path, self._size)
        if not pm.isNull():
            self.visual_label.setPixmap(pm)

    def sticker_spec(self) -> dict[str, Any]:
        return dict(self._spec)

    def is_animating(self) -> bool:
        if self._movie is not None:
            return self._movie.state() == QMovie.MovieState.Running
        return self in SHARED_CLOCK._widgets

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if len(self._frames) > 1:
            SHARED_CLOCK.register(self)
        elif self._movie is not None:
            self._movie.setPaused(False)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        SHARED_CLOCK.unregister(self)
        if self._movie is not None:
            self._movie.setPaused(True)

    def closeEvent(self, event) -> None:
        self._stop_media()
        super().closeEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._spec:
            self.clicked.emit(dict(self._spec))
        super().mouseReleaseEvent(event)

    def _current_pixmap(self) -> QPixmap:
        if self._movie is not None:
            return self._movie.currentPixmap()
        pm = self.visual_label.pixmap()
        return pm if pm is not None else QPixmap()

    def _open_context_menu(self, pos: QPoint) -> None:
        if not self._spec:
            return
        menu = QMenu(self)
        act_copy = menu.addAction("复制图片")
        act_save = menu.addAction("另存为…")
        act_fav = menu.addAction("加入我的收藏")
        chosen = menu.exec(self.mapToGlobal(pos))
        if chosen is act_copy:
            pm = self._current_pixmap()
            if not pm.isNull() and QApplication.clipboard() is not None:
                QApplication.clipboard().setPixmap(pm)
        elif chosen is act_save:
            self._save_as_dialog()
        elif chosen is act_fav:
            self._collect_to_vault()

    def _save_as_dialog(self) -> None:
        src = self._current_source_path
        ext = os.path.splitext(src)[1] if src else ".png"
        default_name = f"{self._spec.get('id') or 'sticker'}{ext or '.png'}"
        dst, _ = QFileDialog.getSaveFileName(
            self, "另存表情", default_name, "图片 (*.png *.gif *.webp *.jpg)"
        )
        if not dst:
            return
        if src and os.path.isfile(src):
            shutil.copy2(src, dst)
        else:
            pm = self._current_pixmap()
            if not pm.isNull():
                pm.save(dst)

    def _collect_to_vault(self) -> dict[str, Any] | None:
        src = self._current_source_path
        if not src or not os.path.isfile(src):
            return None
        app_dir = _resolve_app_dir(self._app_dir)
        rec = import_custom_sticker(
            app_dir,
            src,
            caption=str(self._spec.get("caption") or ""),
            emo_group=str(self._spec.get("emo_group") or "neutral"),
            source="collected",
        )
        steal_and_tag_sticker_async(app_dir, rec["file_path"], source="collected")
        self.collected.emit(rec)
        return rec
