# -*- coding: utf-8 -*-
"""model_picker.py — 模型/思考强度菜单、侧栏折叠、输入框自增高与自动起标题（从 chat/window.py 拆出）。"""
import logging
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QMenu
from petcore.consts import *  # noqa: F401,F403
from petcore.chat.dialogs import DialogParamsDialog
from petcore.chat.format import _is_proactive_placeholder

def _save_sidebar_width(self, w):
    """拖拽结束后保存侧栏宽度。"""
    try:
        w = int(max(CHAT_LEFT_MIN, min(CHAT_LEFT_MAX, int(w))))
        self.pet.cfg["chat_sidebar_width"] = w
        self.pet.save_cfg()
        log("[聊天] 侧栏宽度 -> %d" % w)
    except Exception as ex:
        log("[聊天] 保存侧栏宽度失败: %s: %s"
            % (type(ex).__name__, ex), logging.WARNING)

def _set_sidebar_collapsed(self, collapsed):
    self._sidebar_collapsed = bool(collapsed)
    try:
        self.sidebar.setVisible(not collapsed)
        self.sidebar_mini.setVisible(bool(collapsed))
        if hasattr(self, "drag_handle"):
            self.drag_handle.setVisible(not collapsed)
        self.pet.cfg["chat_sidebar_collapsed"] = bool(collapsed)
        self.pet._save_cfg()
    except Exception as ex:
        log("切换会话栏失败: %s" % ex, logging.WARNING)

def _set_sidebar_collapsed_quiet(self, collapsed):
    """只改界面不落盘（恢复几何时用）。"""
    self._sidebar_collapsed = bool(collapsed)
    try:
        self.sidebar.setVisible(not collapsed)
        self.sidebar_mini.setVisible(bool(collapsed))
        if hasattr(self, "drag_handle"):
            self.drag_handle.setVisible(not collapsed)
    except Exception:
        pass

# ---------- 输入框自动增高 ----------
def _exec_menu_in_window(self, menu, anchor_widget):
    """在窗口内弹出菜单，自动避开窗口边界。

    优先显示在 anchor 下方；下方放不下就翻到上方；
    左右也做夹紧，保证菜单不会溢出聊天窗口。
    """
    win = self.geometry()          # 聊天窗口的屏幕矩形
    size = menu.sizeHint()
    mw, mh = size.width(), size.height()

    # anchor 左下角的全局坐标
    r = anchor_widget.rect()
    below = anchor_widget.mapToGlobal(QPoint(r.left(), r.bottom() + 2))
    above = anchor_widget.mapToGlobal(QPoint(r.left(), r.top() - mh - 2))

    # 垂直：优先下方，放不下就上方
    y = below.y()
    if y + mh > win.bottom():
        y = above.y()
        if y < win.top():
            y = max(win.top(), win.bottom() - mh)

    # 水平：夹在窗口内
    x = below.x()
    if x + mw > win.right():
        x = win.right() - mw
    x = max(win.left(), x)

    menu.exec(QPoint(int(x), int(y)))

def _open_dialog_params(self):
    """对话参数弹窗：上下文条数 / 温度 / Top P / 流式输出。"""
    try:
        dlg = DialogParamsDialog(self, self.pet)
        dlg.exec()
        self._refresh_model_label()
    except Exception as ex:
        log("[聊天] 打开对话参数失败: %s: %s"
            % (type(ex).__name__, ex), logging.WARNING)

def _known_models(self):
    """收集可选模型：用过的历史 + 设置页识别过的 + 当前生效的 + 内置。"""
    out = []
    seen = set()

    def _add(n):
        n = (n or "").strip()
        if n and n not in seen:
            seen.add(n)
            out.append(n)

    # 1) 用过的模型（最近在前）
    try:
        for n in (self.pet.cfg.get("model_history") or []):
            _add(n)
    except Exception:
        pass
    # 2) 当前生效的
    _add(self.pet.cfg.get("chat_model") or "")
    # 3) 设置页识别过的
    try:
        sw = getattr(self.pet, "settings_window", None)
        cb = getattr(sw, "chat_model", None) if sw is not None else None
        if cb is not None:
            for i in range(cb.count()):
                _add(cb.itemText(i))
    except Exception:
        pass
    # 4) 内置兜底
    for n in ("deepseek-chat", "deepseek-reasoner"):
        _add(n)
    return out

def _show_model_menu(self):
    """模型按钮菜单：模型 › / 推理等级 ›"""
    m = QMenu(self)
    m.setObjectName("ModelMenu")

    # ---- 模型二级菜单 ----
    mm = m.addMenu("模型")
    cur_model = (self.pet.cfg.get("chat_model") or "").strip()
    for name in self._known_models():
        act = mm.addAction(name)
        act.setCheckable(True)
        act.setChecked(name == cur_model)
        act.triggered.connect(
            lambda _=False, n=name: self._set_model(n))

    # ---- 推理等级二级菜单 ----
    rm = m.addMenu("推理等级")
    cur_lv = (self.pet.cfg.get("reasoning_effort") or "").strip()
    for key, label in REASONING_LEVELS:
        act = rm.addAction(label)
        act.setCheckable(True)
        act.setChecked(key == cur_lv)
        act.triggered.connect(
            lambda _=False, k=key: self._set_reasoning(k))

    self._exec_menu_in_window(m, self.model_btn)

def _set_model(self, name):
    try:
        name = (name or "").strip()
        if not name:
            return
        old = (self.pet.cfg.get("chat_model") or "").strip()
        self.pet.cfg["chat_model"] = name
        # 记进历史：新模型排最前，旧模型也要留下（首次切换时它还没进过历史）
        hist = []
        for n in [name, old] + list(self.pet.cfg.get("model_history") or []):
            if isinstance(n, str) and n and n not in hist:
                hist.append(n)
        self.pet.cfg["model_history"] = hist[:10]
        self.pet.save_cfg()
        self._refresh_model_label()
        log("[聊天] 模型 -> %s（历史 %d 个）"
            % (name, len(hist[:10])))
    except Exception as ex:
        log("[聊天] 切换模型失败: %s: %s"
            % (type(ex).__name__, ex), logging.WARNING)

def _set_reasoning(self, key):
    try:
        key = (key or "").strip()
        self.pet.cfg["reasoning_effort"] = key
        self.pet.save_cfg()
        self._refresh_model_label()
        log("[聊天] 推理等级 -> %r" % key)
    except Exception as ex:
        log("[聊天] 设置推理等级失败: %s: %s"
            % (type(ex).__name__, ex), logging.WARNING)

def _refresh_model_label(self):
    """刷新底部工具行的模型按钮文字（模型名 · 推理等级）。"""
    try:
        name = (self.pet.cfg.get("chat_model") or "").strip()
        if name.startswith("models/"):
            name = name[7:]
        name = name or "未配置模型"
        if len(name) > 24:
            name = name[:22] + "…"
        lv = (self.pet.cfg.get("reasoning_effort") or "").strip()
        if lv:
            label = dict((k, v) for k, v in REASONING_LEVELS).get(lv, lv)
            name = "%s · %s" % (name, label)
        _btn = getattr(self, "model_btn", None)
        if _btn is not None:
            _btn.setText(name + "  ⌄")
            _btn.setToolTip("点击切换模型 / 推理等级")
    except Exception:
        pass

def _autosize_input(self):
    """默认 1 行，随内容增高，最多 6 行。"""
    try:
        fm = QFontMetrics(self.input.font())
        line_h = max(15, fm.lineSpacing())
        doc = self.input.document()
        doc.setTextWidth(max(80, self.input.viewport().width()))
        lines = max(1, min(CHAT_INPUT_MAX_LINES,
                           doc.size().height() / max(1.0, line_h)))
        h = int(lines * line_h + 10)
        h = max(34, h)
        if abs(self.input.height() - h) > 1:
            self.input.setFixedHeight(h)
    except Exception:
        pass

def _maybe_auto_title(self, text):
    """新对话发第一条消息后自动命名（默认名才生效）。

    - 取第一条真实用户消息的前 12 个字（跳过主动搭话等占位符）
    - 第一条是纯图片 → 「图片对话」
    - 全是宠物主动消息 → 「主动搭话」
    - 已有标题保持不变
    """
    s = self._current_session()
    if s is None:
        return
    if not re.match(r"^新对话\s*\d*$", (s.get("title") or "").strip()):
        return
    msgs = s.get("messages") or []
    # 找第一条真实用户消息（跳过占位符）
    first_user = None
    for m in msgs:
        if m.get("role") != "user":
            continue
        if _is_proactive_placeholder(m.get("content")):
            continue
        first_user = m
        break
    if first_user is None:
        # 没有真实用户消息：有宠物消息就是主动搭话
        if any(m.get("role") == "assistant" for m in msgs):
            s["title"] = "主动搭话"
            s["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
            self._refresh_combo()
        return
    raw = " ".join((first_user.get("content") or "").split())
    # 去掉附件标记，只看用户真正打的字
    raw = re.sub(r"【附件[:：][^】]*】", "", raw).strip()
    raw = re.sub(r"【用户发送了图片[:：][^】]*】", "", raw).strip()
    has_img = bool(first_user.get("attachments")) or bool(
        first_user.get("image"))
    if not raw:
        if has_img:
            s["title"] = "图片对话"
            s["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
            self._refresh_combo()
        return
    title = raw[:12].strip()
    if not title:
        return
    s["title"] = title
    s["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    self._refresh_combo()

