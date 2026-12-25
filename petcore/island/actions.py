# -*- coding: utf-8 -*-
"""actions.py — 灵动岛待办/健康直操的业务适配（不依赖 Qt，供 controller 薄封装调用）。"""
from __future__ import annotations

from collections.abc import Mapping
import logging
import time

from petcore.todo import events as todo_events

LOG = logging.getLogger(__name__)
HEALTH_KINDS = ("water", "stand", "eyes")
DEFAULT_TODO_AT = "12:00"


def _app(controller):
    return getattr(controller, "app", None)


def _todo_items(app):
    state = getattr(app, "state", None)
    data = state.data("todo") if state is not None and hasattr(state, "data") else None
    items = (data or {}).get("todos") if isinstance(data, Mapping) else None
    if items:
        return list(items)
    extras = getattr(app, "_rem_extras", None)
    if callable(extras):
        try:
            return list((extras() or {}).get("todos") or ())
        except Exception as exc:
            LOG.debug("[island.actions] 读取待办列表失败: %s", exc)
    return []


def _find_todo(app, todo_id):
    return next((item for item in _todo_items(app) if item.get("id") == todo_id), None)


def _emit_reminder_state(app):
    signal = getattr(app, "reminder_state_changed", None)
    emit = getattr(signal, "emit", None)
    if callable(emit):
        emit()


def refresh_overview(controller):
    """安全调用 window._refresh_overview（不存在时静默跳过）。"""
    window = getattr(controller, "window", None)
    fn = getattr(window, "_refresh_overview", None) if window is not None else None
    if callable(fn):
        try:
            fn()
        except Exception as exc:
            LOG.debug("[island.actions] 刷新概览失败: %s", exc)


def _refresh(controller):
    for name in ("_refresh_todo_domain",):
        fn = getattr(controller, name, None)
        if callable(fn):
            try:
                fn()
            except Exception as exc:
                LOG.debug("[island.actions] 刷新待办域失败: %s", exc)
    refresh_overview(controller)


def _next_due(app, at=DEFAULT_TODO_AT):
    next_due = getattr(app, "_next_due", None)
    if callable(next_due):
        try:
            value = float(next_due(at, "once"))
            if value > 0:
                return value
        except Exception as exc:
            LOG.debug("[island.actions] 计算默认到期时间失败: %s", exc)
    return time.time() + 3600.0


def _add_todo_fn(app):
    add = getattr(app, "add_todo", None)
    if callable(add):
        return add
    commands = getattr(app, "_todo_commands", None) or getattr(app, "todo_commands", None)
    return getattr(commands, "add_todo", None) if commands is not None else None


def quick_add_todo(controller, text) -> bool:
    """快速新建一条默认 12:00 的一次性待办并刷新待办域与概览。"""
    text = str(text or "").strip()
    if not text:
        return False
    app = _app(controller)
    if app is None:
        return False
    add = _add_todo_fn(app)
    if not callable(add):
        return False
    try:
        todo_id = add(text, _next_due(app), "once", DEFAULT_TODO_AT)
    except Exception as exc:
        LOG.debug("[island.actions] 快速添加待办失败: %s", exc)
        return False
    if not todo_id:
        return False
    _refresh(controller)
    return True


def _complete_event(app, todo_id, item) -> bool:
    complete = getattr(app, "complete_event_todo", None)
    if not callable(complete):
        return False
    cycle = None
    if item.get("repeat", "once") != "once":
        try:
            pending = todo_events.pending(item)
            ranges = todo_events.calendar_ranges(item)
            cycle = pending[0]["cycle"] if pending else (ranges[0][0] if ranges else None)
        except Exception as exc:
            LOG.debug("[island.actions] 计算事件周期失败: %s", exc)
            return False
    return bool(complete(todo_id, cycle=cycle))


def _complete_legacy(app, todo_id) -> bool:
    persist = getattr(app, "_persist_reminder_ack", None)
    if not callable(persist):
        return False
    ok = bool(persist("todo", todo_id=todo_id))
    if ok:
        _emit_reminder_state(app)
        celebrate = getattr(app, "notify_todo_celebrate", None)
        if callable(celebrate):
            try:
                celebrate("todo")
            except Exception as exc:
                LOG.debug("[island.actions] 待办完成反馈失败: %s", exc)
    return ok


def complete_todo(controller, todo_id) -> bool:
    """调用项目既有完成/确认接口标记待办完成，并刷新待办域与概览。"""
    if not todo_id:
        return False
    app = _app(controller)
    if app is None:
        return False
    item = _find_todo(app, todo_id)
    if item is None:
        return False
    try:
        if todo_events.is_event(item):
            ok = _complete_event(app, todo_id, item)
        else:
            ok = _complete_legacy(app, todo_id)
    except Exception as exc:
        LOG.debug("[island.actions] 完成待办失败: %s", exc)
        return False
    if not ok:
        return False
    _refresh(controller)
    return True


def edit_todo(controller, entry=None):
    """兼容 todo_id 字符串与旧 QTableWidgetItem；打开桌宠待办编辑。"""
    todo_id = None
    if isinstance(entry, str):
        todo_id = entry
    elif entry is not None and hasattr(entry, "data"):
        try:
            todo_id = entry.data(0x0100)  # Qt.ItemDataRole.UserRole
        except Exception as exc:
            LOG.debug("[island.actions] 读取待办条目 ID 失败: %s", exc)
    if todo_id is None:
        selected = getattr(controller, "selected_todo", None)
        item = selected() if callable(selected) else None
        todo_id = item.get("id") if isinstance(item, Mapping) else None
    if todo_id is None:
        return None
    app = _app(controller)
    item = _find_todo(app, todo_id)
    if item is None:
        return None
    manager = getattr(controller, "open_todo_manager", None)
    if callable(manager):
        return manager(item["id"])
    return None


def _ack_health(app, kind) -> bool:
    acknowledge = getattr(app, "acknowledge_reminder", None)
    if callable(acknowledge):
        return bool(acknowledge(kind))
    persist = getattr(app, "_persist_reminder_ack", None)
    if callable(persist):
        ok = bool(persist(kind))
        if ok:
            _emit_reminder_state(app)
        return ok
    return False


def checkin_health(controller, kind) -> bool:
    """一键打卡：调用既有提醒确认接口记录今日健康确认，并刷新健康域与概览。"""
    if kind not in HEALTH_KINDS:
        return False
    app = _app(controller)
    if app is None:
        return False
    try:
        ok = _ack_health(app, kind)
    except Exception as exc:
        LOG.debug("[island.actions] 健康打卡失败(%s): %s", kind, exc)
        return False
    if not ok:
        return False
    window = getattr(controller, "window", None)
    reminder = getattr(window, "reminder", None) if window is not None else None
    if isinstance(reminder, dict) and reminder.get("kind") == kind:
        clear = getattr(window, "clear_reminder", None)
        if callable(clear):
            try:
                clear(refresh=False)
            except Exception as exc:
                LOG.debug("[island.actions] 清除健康提醒失败: %s", exc)
    refresh_health = getattr(controller, "_refresh_health_domain", None)
    if callable(refresh_health):
        try:
            health_changed, todo_side_changed = refresh_health()
            header = getattr(controller, "_refresh_header_and_place", None)
            if callable(header):
                header(todo_side_changed, health_changed)
        except Exception as exc:
            LOG.debug("[island.actions] 刷新健康域失败: %s", exc)
    _refresh(controller)
    return True
