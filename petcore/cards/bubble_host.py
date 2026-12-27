# -*- coding: utf-8 -*-
"""bubble_host.py — 在 ChatBubble 内宿主化渲染 dfy-card 原生交互卡与主题联动。"""
from __future__ import annotations

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QVBoxLayout, QWidget

from petcore.cards.schema import parse_live_cards
from petcore.cards.state_store import CardStateStore, make_card_key


def _resolve_card_store(bubble) -> CardStateStore | None:
    explicit = getattr(bubble, "_card_state_store", None)
    if explicit is not None:
        return explicit
    try:
        win = bubble.window() if hasattr(bubble, "window") else None
        pet = getattr(win, "pet", None) if win is not None else None
        app_dir = str(getattr(pet, "app_dir", "") or "")
        if not app_dir:
            from petcore import consts as _C
            app_dir = str(getattr(_C, "APP_DIR", "") or "")
        return CardStateStore(app_dir) if app_dir else None
    except Exception:
        return None


def _is_dark_theme(theme) -> bool:
    if not isinstance(theme, dict):
        return False
    bg = str(theme.get("bg") or theme.get("chat_bg") or "").strip()
    c = QColor(bg) if bg else QColor()
    if not c.isValid():
        return False
    return (0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()) < 128.0


def _clear_cards_box(bubble) -> None:
    box = getattr(bubble, "_live_cards_box", None)
    if box is None:
        return
    lay = box.layout()
    if lay is not None:
        while lay.count():
            item = lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
    box.hide()


def _dispatch_card_reply(bubble, text: str) -> None:
    msg = str(text or "").strip()
    if not msg:
        return
    cb = getattr(bubble, "_card_reply_cb", None)
    if callable(cb):
        cb(msg)
        return
    win = bubble.window() if hasattr(bubble, "window") else None
    if win is not None and hasattr(win, "input") and hasattr(win, "send_message"):
        try:
            win.input.setPlainText(msg)
            win.send_message()
        except Exception:
            pass


def _notify_timer_finished(bubble, title: str) -> None:
    win = bubble.window() if hasattr(bubble, "window") else None
    pet = getattr(win, "pet", None) if win is not None else None
    tip = f"⏰ 「{title or '专注番茄钟'}」时间到啦，起来歇一口气吧~"
    if pet is not None and callable(getattr(pet, "say", None)):
        try:
            pet.say(tip)
        except Exception:
            pass
    if win is not None and callable(getattr(win, "_add_notice", None)):
        try:
            win._add_notice(tip)
        except Exception:
            pass


def render_bubble_with_live_cards(bubble, plain_text: str, theme, cap: int) -> bool:
    """若文本含合法 ```dfy-card``` 块则在气泡内渲染原生交互卡，返回 True。"""
    if not plain_text or "dfy-card" not in plain_text:
        _clear_cards_box(bubble)
        return False
    body_text, specs = parse_live_cards(plain_text)
    if not specs:
        _clear_cards_box(bubble)
        return False

    from petcore.cards.widgets_interactive import build_live_card_widget
    from petcore.chat.format import chat_render_html, chat_render_markdown

    dark = _is_dark_theme(theme)
    if body_text.strip():
        out, _ideal = chat_render_markdown(body_text, bubble.label.font(), theme)
        bubble.label.setText(out or chat_render_html(body_text))
        bubble.label.show()
    else:
        bubble.label.setText("")
        bubble.label.hide()

    box = getattr(bubble, "_live_cards_box", None)
    if box is None:
        box = QWidget(bubble)
        box.setObjectName("LiveCardsBox")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 6, 0, 2)
        lay.setSpacing(8)
        bubble._live_cards_box = box
        bl = bubble.layout()
        if bl is not None:
            bl.addWidget(box)
    else:
        _clear_cards_box(bubble)

    lay = box.layout()
    store = _resolve_card_store(bubble)
    cards = []
    for spec in specs:
        ckey = make_card_key(spec.kind, spec.title, spec.raw_json)
        saved_state = store.get(ckey) if store is not None else {}
        w = build_live_card_widget(spec, parent=box, dark=dark, initial_state=saved_state or None)
        if w is None:
            continue
        if store is not None and hasattr(w, "state_changed"):
            w.state_changed.connect(
                lambda st, k=ckey, s=store: s.save(k, st) if isinstance(st, dict) else None
            )
        if hasattr(w, "reply_requested"):
            w.reply_requested.connect(lambda m, b=bubble: _dispatch_card_reply(b, m))
        if hasattr(w, "timer_finished"):
            w.timer_finished.connect(lambda t, b=bubble: _notify_timer_finished(b, t))
        lay.addWidget(w)
        cards.append(w)
    bubble._live_cards = cards
    box.show()

    width = max(320, min(int(cap or 420), 420))
    bubble.label.setFixedWidth(width)
    box.setFixedWidth(width)
    bubble.setMaximumWidth(width + 32)
    return True


def refresh_bubble_cards_theme(bubble, theme) -> None:
    """主题切换时刷新气泡内所有交互卡的深/浅色样式。"""
    cards = getattr(bubble, "_live_cards", None) or []
    if not cards:
        return
    dark = _is_dark_theme(theme)
    for w in cards:
        fn = getattr(w, "set_dark_mode", None)
        if callable(fn):
            try:
                fn(dark)
            except Exception:
                pass
