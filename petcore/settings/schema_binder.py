# -*- coding: utf-8 -*-
"""schema_binder.py — 声明式设置表单 Qt 渲染与绑定引擎。

将 ``SchemaPage`` / ``SchemaField`` 渲染为「基础设置区 + 可折叠高级设置区」，
自动接管控件创建、初值回填、``visible_when`` 动态显隐、脏检查与事务提交。
"""
from typing import Any, Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QHBoxLayout, QLabel,
    QLineEdit, QSlider, QSpinBox, QVBoxLayout, QWidget,
)

from petcore import ui_style
from petcore.settings.schema import (
    SchemaField, SchemaPage, compute_dirty_changes, get_path,
    is_field_visible, merge_patch,
)
from petcore.settings.widgets import CollapsibleSection


class SchemaFormBinder:
    """将一组 ``SchemaField`` 渲染并绑定到 Qt 布局，统一处理读写、显隐与提交。"""

    def __init__(
        self,
        page: SchemaPage,
        parent: QWidget | None = None,
        *,
        on_change: Callable[[str, Any], None] | None = None,
        app: Any = None,
        advanced_state_key: str | None = None,
    ):
        self.page = page
        self.parent = parent
        self._on_change = on_change
        self._app = app
        self._advanced_state_key = advanced_state_key
        self._widgets: dict[str, QWidget] = {}
        self._rows: dict[str, QWidget] = {}
        self._base_cfg: dict = {}
        self._loading = False
        self.basic_container: QWidget | None = None
        self.advanced_section: CollapsibleSection | None = None

    def build_into(self, target_layout: QVBoxLayout) -> tuple[QWidget, CollapsibleSection | None]:
        """在目标垂直布局中渲染基础区（始终展开）与高级折叠区（默认收起）。"""
        basic_box = QWidget(self.parent)
        basic_lay = QVBoxLayout(basic_box)
        basic_lay.setContentsMargins(0, 0, 0, 0)
        basic_lay.setSpacing(6)
        for f in self.page.basic_fields():
            basic_lay.addWidget(self._create_row(f, basic_box))
        target_layout.addWidget(basic_box)
        self.basic_container = basic_box

        adv_fields = self.page.advanced_fields()
        adv_sec = None
        if adv_fields:
            adv_sec = CollapsibleSection(
                self.page.advanced_title,
                parent=self.parent,
                expanded=False,
                state_key=self._advanced_state_key,
                app=self._app,
            )
            for f in adv_fields:
                adv_sec.body_layout.addWidget(self._create_row(f, adv_sec.body))
            target_layout.addWidget(adv_sec)
        self.advanced_section = adv_sec
        return basic_box, adv_sec

    def _create_row(self, f: SchemaField, parent: QWidget) -> QWidget:
        row = QWidget(parent)
        outer = QVBoxLayout(row)
        outer.setContentsMargins(0, 2, 0, 2)
        outer.setSpacing(2)
        line = QHBoxLayout()
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(8)

        w = self._make_widget(f, row)
        if f.widget_type == "toggle":
            w.setText(f.label)
            line.addWidget(w)
            line.addStretch(1)
        else:
            lbl = QLabel(f.label, row)
            line.addWidget(lbl)
            line.addWidget(w, 1 if f.widget_type == "text" else 0)
            if f.widget_type != "text":
                line.addStretch(1)
        outer.addLayout(line)
        if f.hint:
            hint_lbl = QLabel(f.hint, row)
            hint_lbl.setWordWrap(True)
            hint_lbl.setStyleSheet(ui_style.hint_qss())
            outer.addWidget(hint_lbl)
        self._widgets[f.key] = w
        self._rows[f.key] = row
        return row

    def _make_widget(self, f: SchemaField, parent: QWidget) -> QWidget:
        if f.widget_type == "toggle":
            cb = QCheckBox(parent)
            cb.toggled.connect(lambda v, k=f.key: self._handle_edit(k, bool(v)))
            return cb
        if f.widget_type == "spin":
            sp = QSpinBox(parent)
            if f.min_val is not None:
                sp.setMinimum(int(f.min_val))
            if f.max_val is not None:
                sp.setMaximum(int(f.max_val))
            if f.step is not None:
                sp.setSingleStep(int(f.step))
            if f.suffix:
                sp.setSuffix(f.suffix)
            sp.valueChanged.connect(lambda v, k=f.key: self._handle_edit(k, int(v)))
            return sp
        if f.widget_type == "dspin":
            sp = QDoubleSpinBox(parent)
            if f.min_val is not None:
                sp.setMinimum(float(f.min_val))
            if f.max_val is not None:
                sp.setMaximum(float(f.max_val))
            if f.step is not None:
                sp.setSingleStep(float(f.step))
            if f.suffix:
                sp.setSuffix(f.suffix)
            sp.valueChanged.connect(lambda v, k=f.key: self._handle_edit(k, float(v)))
            return sp
        if f.widget_type == "combo":
            cb = QComboBox(parent)
            for lbl, val in f.choices:
                cb.addItem(str(lbl), val)
            cb.currentIndexChanged.connect(
                lambda _i, k=f.key, c=cb: self._handle_edit(k, c.currentData())
            )
            return cb
        if f.widget_type == "slider":
            sl = QSlider(Qt.Orientation.Horizontal, parent)
            if f.min_val is not None:
                sl.setMinimum(int(f.min_val))
            if f.max_val is not None:
                sl.setMaximum(int(f.max_val))
            if f.step is not None:
                sl.setSingleStep(int(f.step))
            sl.valueChanged.connect(lambda v, k=f.key: self._handle_edit(k, int(v)))
            return sl
        ed = QLineEdit(parent)
        ed.textChanged.connect(lambda v, k=f.key: self._handle_edit(k, str(v)))
        return ed

    def _handle_edit(self, key: str, value: Any):
        if self._loading:
            return
        self.refresh_visibility()
        if self._on_change is not None:
            self._on_change(key, value)

    def load_from_cfg(self, cfg: dict):
        """从配置字典回填所有控件并记录脏检查基线。"""
        self._base_cfg = dict(cfg or {})
        self._loading = True
        try:
            for f in self.page.fields:
                val = get_path(self._base_cfg, f.key, f.default)
                self._set_widget_value(f, val)
        finally:
            self._loading = False
        self.refresh_visibility()

    def _set_widget_value(self, f: SchemaField, value: Any):
        w = self._widgets.get(f.key)
        if w is None:
            return
        if f.widget_type == "toggle":
            w.setChecked(bool(value))
        elif f.widget_type in ("spin", "slider"):
            w.setValue(int(value if value is not None else (f.default or 0)))
        elif f.widget_type == "dspin":
            w.setValue(float(value if value is not None else (f.default or 0.0)))
        elif f.widget_type == "combo":
            idx = w.findData(value)
            if idx >= 0:
                w.setCurrentIndex(idx)
        else:
            w.setText("" if value is None else str(value))

    def read_draft(self) -> dict[str, Any]:
        """读取当前所有控件的草稿值（扁平点路径字典）。"""
        out: dict[str, Any] = {}
        for f in self.page.fields:
            w = self._widgets.get(f.key)
            if w is None:
                continue
            if f.widget_type == "toggle":
                out[f.key] = bool(w.isChecked())
            elif f.widget_type in ("spin", "slider"):
                out[f.key] = int(w.value())
            elif f.widget_type == "dspin":
                out[f.key] = float(w.value())
            elif f.widget_type == "combo":
                out[f.key] = w.currentData()
            else:
                out[f.key] = str(w.text())
        return out

    def refresh_visibility(self):
        """按 ``visible_when`` 刷新每行控件的隐藏状态。"""
        draft = self.read_draft()
        for f in self.page.fields:
            row = self._rows.get(f.key)
            if row is not None:
                row.setHidden(not is_field_visible(f, draft))

    def dirty_patch(self) -> tuple[dict, list[str]]:
        """返回 (增量变更补丁, 校验错误列表)。"""
        return compute_dirty_changes(self.page.fields, self._base_cfg, self.read_draft())

    def commit(self, save_fn: Callable[[dict], bool]) -> tuple[bool, list[str]]:
        """校验并提交脏字段；无变更时直接返回 (True, [])。"""
        patch, errors = self.dirty_patch()
        if errors:
            return False, errors
        if not patch:
            return True, []
        if not save_fn(patch):
            return False, ["保存配置失败"]
        self._base_cfg = merge_patch(self._base_cfg, patch)
        return True, []
