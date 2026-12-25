# -*- coding: utf-8 -*-
"""模型选择器弹窗（Cherry Studio 风：搜索 + 能力胶囊筛选 + 全量列表）。

只负责「画」与「收集结果」；标签推导/筛选排序全在 model_picker_logic。
视觉页与聊天页各有一个薄入口函数（见文件末尾），一行调用即可接入。
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPushButton, QVBoxLayout,
)

from petcore import ui_style
from petcore.settings import model_picker_logic as MPL

# 胶囊筛选：文本 → 内部模式
_CAPSULE_MODES = (("全部", "all"), ("看图", "vision"),
                 ("免费", "free"), ("已验证", "verified"))

# 能力徽章配色（亮暗主题都读得清的柔和色）
_BADGE_COLORS = {
    "已验证": "#1a7f37",
    "看图": "#2f6fed",
    "免费": "#8a5a00",
    "推理": "#7b3fb5",
}

# 列表行文本模板：✓ 前缀 + 模型名 + 徽章
_ROW_PREFIX = "✓ "


class ModelPickerDialog(QDialog):
    """可搜索、可按能力筛选的模型选择弹窗。

    用法：
        dlg = ModelPickerDialog(parent, models, mode="vision", current=cur,
                                caps_map=caps, verified_set=verified,
                                on_refresh=回调)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            mid = dlg.selected_model()
    """

    def __init__(self, parent=None, models=None, *, mode="all", current="",
                 caps_map=None, verified_set=None, on_refresh=None):
        super().__init__(parent)
        self.setObjectName("SettingsModelPickerDialog")
        self.setWindowTitle("选择模型")
        self.setModal(True)
        self.resize(520, 460)
        self.setMinimumSize(460, 380)

        self._mode = mode if mode in dict(_CAPSULE_MODES).values() else "all"
        self._current = str(current or "")
        self._caps_map = dict(caps_map or {})
        self._verified_set = set(verified_set or ())
        self._on_refresh = on_refresh
        self._models = []

        self._build_ui()
        self.set_models(models or [])

    # ---------- 构建 ----------

    def _build_ui(self):
        """顶部搜索行 + 胶囊行 + 计数 + 列表 + 底部按钮。"""
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 12)
        outer.setSpacing(8)

        self._build_search_row(outer)
        self._build_capsule_row(outer)
        self._count_label = QLabel("")
        self._count_label.setStyleSheet(ui_style.hint_qss())
        outer.addWidget(self._count_label)

        self._list = QListWidget()
        self._list.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self._list.itemDoubleClicked.connect(self._on_double_click)
        outer.addWidget(self._list, 1)

        self._build_footer(outer)

    def _build_search_row(self, outer):
        """搜索框（实时过滤）+ 刷新按钮（拉 /models 期间置灰）。"""
        row = QHBoxLayout()
        row.setSpacing(8)
        self._search = QLineEdit()
        self._search.setPlaceholderText("搜索模型名称或能力标签...")
        self._search.setMinimumHeight(30)
        self._search.textChanged.connect(self._rerender)
        row.addWidget(self._search, 1)

        self._refresh_btn = QPushButton("刷新列表")
        self._refresh_btn.setMinimumHeight(30)
        self._refresh_btn.setToolTip("重新拉取服务商的模型列表（/models 免费）")
        self._refresh_btn.clicked.connect(self._on_refresh_clicked)
        row.addWidget(self._refresh_btn, 0)
        outer.addLayout(row)

    def _build_capsule_row(self, outer):
        """4 枚互斥胶囊按钮，选中态高亮。"""
        row = QHBoxLayout()
        row.setSpacing(6)
        self._capsule_btns = {}
        for text, mode in _CAPSULE_MODES:
            btn = QPushButton(text)
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setMinimumHeight(26)
            btn.setToolTip("只显示%s的模型" % text)
            btn.clicked.connect(lambda _c=False, m=mode: self._select_mode(m))
            self._capsule_btns[mode] = btn
            row.addWidget(btn)
        outer.addLayout(row)
        self._apply_capsule_style()

    def _build_footer(self, outer):
        """取消 + 使用选中模型。"""
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = QPushButton("取消")
        cancel.setMinimumHeight(30)
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)

        ok = QPushButton("使用选中模型")
        ok.setProperty("btnRole", "primary")
        ok.setMinimumHeight(30)
        ok.clicked.connect(self._on_confirm)
        row.addWidget(ok)
        outer.addLayout(row)

    # ---------- 数据 ----------

    def set_models(self, models, *, caps_map=None, verified_set=None):
        """异步刷新回调用：换数据源并重渲染（保留当前搜索词与模式）。"""
        if caps_map is not None:
            self._caps_map = dict(caps_map)
        if verified_set is not None:
            self._verified_set = set(verified_set)
        self._models = [str(m) for m in (models or []) if str(m or "").strip()]
        self._rerender()

    def selected_model(self):
        """当前选中的模型 ID；没选返回空串。"""
        item = self._list.currentItem()
        if item is None:
            return ""
        data = item.data(Qt.ItemDataRole.UserRole)
        return str(data or "")

    # ---------- 交互 ----------

    def _select_mode(self, mode):
        """胶囊互斥切换：点哪个就切哪个并立即重渲染。"""
        self._mode = mode
        for m, btn in self._capsule_btns.items():
            btn.setChecked(m == mode)
        self._apply_capsule_style()
        self._rerender()

    def _on_refresh_clicked(self):
        """刷新：置灰 + 文案，回调失败自动复原（回调内部负责更新列表）。"""
        if self._on_refresh is None:
            return
        self._refresh_btn.setEnabled(False)
        self._refresh_btn.setText("刷新中...")
        try:
            self._on_refresh(self)
        except Exception:
            self._reset_refresh_btn()

    def _reset_refresh_btn(self):
        self._refresh_btn.setEnabled(True)
        self._refresh_btn.setText("刷新列表")

    def _on_double_click(self, item):
        """双击即确认：等同「使用选中模型」。"""
        self._list.setCurrentItem(item)
        self._on_confirm()

    def _on_confirm(self):
        """确认：必须真的选中了模型，否则不动（避免误触清空选择）。"""
        if self.selected_model():
            self.accept()

    # ---------- 渲染 ----------

    def _rerender(self):
        """按当前搜索词 + 模式重算列表并填 QListWidget。"""
        items = MPL.filter_and_sort_models(
            self._models,
            query=self._search.text(),
            mode=self._mode,
            current=self._current,
            caps_map=self._caps_map,
            verified_set=self._verified_set,
        )
        self._list.clear()
        for it in items:
            self._add_row(it)
        self._count_label.setText(
            "共 %d 个模型（当前筛选 %d 个）"
            % (len(self._models), self._list.count()))

    def _add_row(self, item):
        """一行：✓ 前缀（仅当前选中）+ 模型名 + [徽章] 徽章。"""
        badges = "".join("[%s] " % t for t in item["tags"])
        prefix = _ROW_PREFIX if item["selected"] else "  "
        text = "%s%s %s" % (prefix, item["id"], badges)
        lw_item = QListWidgetItem(text)
        lw_item.setData(Qt.ItemDataRole.UserRole, item["id"])
        if item["selected"]:
            lw_item.setSelected(True)
        self._list.addItem(lw_item)

    def _apply_capsule_style(self):
        """胶囊选中态：主题强调色底 + 白字，未选中保持低调描边。"""
        accent = "#2f6fed"
        for mode, btn in self._capsule_btns.items():
            if btn.isChecked():
                btn.setStyleSheet(
                    "QPushButton{background:%s;color:#fff;border:1px solid %s;"
                    "border-radius:13px;padding:2px 12px;}" % (accent, accent))
            else:
                btn.setStyleSheet(
                    "QPushButton{background:transparent;color:#5a6072;"
                    "border:1px solid #d8dce6;border-radius:13px;padding:2px 12px;}"
                    "QPushButton:hover{border-color:%s;color:%s;}" % (accent, accent))


# ---------- 薄入口（视觉页 / 聊天页各一行调用） ----------

def _combo_models(combo):
    """从下拉框收集已有模型名（保序去重，空串跳过）。"""
    out, seen = [], set()
    for i in range(combo.count()):
        m = str(combo.itemText(i) or "").strip()
        if m and m not in seen:
            seen.add(m)
            out.append(m)
    return out


def _collect_models(combo, caps_map=None):
    """合并下拉框模型与 caps_map 全量键（保序去重，解除 8 个展示上限）。"""
    out = _combo_models(combo)
    seen = set(out)
    for k in (caps_map or {}):
        m = str(k or "").strip()
        if m and m not in seen:
            seen.add(m)
            out.append(m)
    return out


def open_vision_model_picker(settings_win):
    """视觉页入口：默认筛选「看图」，合并全量 _vision_caps，刷新复用 _list_vision_models。"""
    combo = settings_win.vision_model
    caps_map = getattr(settings_win, "_vision_caps", None) or {}
    vbus = getattr(settings_win, "_vbus", None)

    def _refresh(dlg):
        settings_win._list_vision_models()

    dlg = ModelPickerDialog(
        settings_win,
        models=_collect_models(combo, caps_map),
        mode="vision",
        current=(combo.currentText() or "").strip(),
        caps_map=caps_map,
        on_refresh=_refresh,
    )

    def _on_done(*_args):
        new_caps = getattr(settings_win, "_vision_caps", None) or {}
        dlg.set_models(_collect_models(combo, new_caps), caps_map=new_caps)
        dlg._reset_refresh_btn()

    if vbus is not None and hasattr(vbus, "test_done"):
        vbus.test_done.connect(_on_done)
    try:
        if dlg.exec() == QDialog.DialogCode.Accepted:
            mid = dlg.selected_model()
            if mid:
                combo.setCurrentText(mid)
    finally:
        if vbus is not None and hasattr(vbus, "test_done"):
            try:
                vbus.test_done.disconnect(_on_done)
            except (TypeError, RuntimeError):
                pass
    return dlg


def open_chat_model_picker(settings_win):
    """聊天页入口：默认筛选「全部」，刷新复用 _list_chat_models。"""
    combo = settings_win.chat_model
    cbus = getattr(settings_win, "_cbus", None)

    def _refresh(dlg):
        settings_win._list_chat_models()

    dlg = ModelPickerDialog(
        settings_win,
        models=_combo_models(combo),
        mode="all",
        current=(combo.currentText() or "").strip(),
        on_refresh=_refresh,
    )

    def _on_done(*_args):
        dlg.set_models(_combo_models(combo))
        dlg._reset_refresh_btn()

    if cbus is not None and hasattr(cbus, "test_done"):
        cbus.test_done.connect(_on_done)
    try:
        if dlg.exec() == QDialog.DialogCode.Accepted:
            mid = dlg.selected_model()
            if mid:
                combo.setCurrentText(mid)
    finally:
        if cbus is not None and hasattr(cbus, "test_done"):
            try:
                cbus.test_done.disconnect(_on_done)
            except (TypeError, RuntimeError):
                pass
    return dlg
