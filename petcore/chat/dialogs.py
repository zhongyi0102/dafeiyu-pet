# -*- coding: utf-8 -*-
"""聊天窗口子对话框：台词编辑 / 对话参数 / 长期记忆（从 chat.py 拆出）。"""
import logging
import time
from PySide6.QtCore import (
    Qt,
)
from PySide6.QtGui import (
    QColor,
)
from PySide6.QtWidgets import (
    QWidget, QMessageBox, QInputDialog, QLineEdit,
    QVBoxLayout, QHBoxLayout, QPushButton, QDialog, QLabel, QTextEdit, QListWidget, QListWidgetItem,
    QComboBox, QCheckBox, QSlider, QSpinBox, QDoubleSpinBox,
)
from petcore import ui_style
from petcore.consts import *  # noqa: F401,F403
from petcore.consts import (
    log, APP_DIR,
)
from petcore.wrapped_text import WrappedListDelegate


class LinesDialog(QDialog):
    """台词查看 / 编辑（按池列出，可手动修改）。

    台词池的 key 来自伙伴层声音层（persona_from_cfg），所以这里编辑的
    就是伙伴配置对应的那套台词，不涉及人设字段。
    """

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.setWindowTitle("台词查看 / 编辑")
        self.setModal(True)
        self.setMinimumWidth(520)
        try:
            from PySide6.QtGui import QShortcut, QKeySequence
            _sc = QShortcut(QKeySequence("Esc"), self)
            _sc.activated.connect(self.accept)
        except Exception:
            pass

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)

        self._page_lines = self._build_lines_page()
        lay.addWidget(self._page_lines, 1)

    def _build_lines_page(self):
        """台词查看/编辑页（内嵌，不弹新窗口）。"""
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)

        tip = QLabel(
            "这里显示当前伙伴已生成的台词池。某池未生成时，"
            "该池使用中性台词。修改后点「保存修改」写入缓存。")
        tip.setWordWrap(True)
        tip.setStyleSheet(ui_style.HINT)
        v.addWidget(tip)

        row = QHBoxLayout()
        row.setSpacing(6)
        self._pool_box = QComboBox()
        self._pool_box.currentIndexChanged.connect(self._load_pool)
        row.addWidget(self._pool_box, 1)
        v.addLayout(row)

        self._lines_edit = QTextEdit()
        self._lines_edit.setStyleSheet(
            "QTextEdit{background:#ffffff;border:1px solid #dfe3ec;"
            "border-radius:8px;padding:8px;"
            "font-family:'Microsoft YaHei UI';font-size:12px;}")
        v.addWidget(self._lines_edit, 1)

        brow = QHBoxLayout()
        brow.setSpacing(6)
        b_save = QPushButton("保存修改")
        b_save.clicked.connect(self._save_pool)
        brow.addWidget(b_save)
        b_reset = QPushButton("恢复该池")
        b_reset.setToolTip("删掉该池已生成的台词，回到中性台词")
        b_reset.clicked.connect(self._reset_pool)
        brow.addWidget(b_reset)
        b_regen = QPushButton("重新生成")
        b_regen.setToolTip("按当前伙伴配置重新生成全部台词池")
        b_regen.clicked.connect(self._regen_all)
        brow.addWidget(b_regen)
        brow.addStretch(1)
        v.addLayout(brow)

        self._lines_hint = QLabel("")
        self._lines_hint.setWordWrap(True)
        self._lines_hint.setStyleSheet(ui_style.HINT)
        v.addWidget(self._lines_hint)

        self._fill_pools()
        return w

    def _regen_all(self):
        try:
            sw = getattr(self.app, "settings_window", None)
            if sw is None or not hasattr(sw, "_regen_persona_lines"):
                self._lines_hint.setText("请先在完整设置里生成台词池")
                return
            sw._regen_persona_lines()
            self._lines_hint.setText("已提交重新生成，完成后刷新本窗口")
        except Exception as ex:
            log("[台词] 重新生成失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _fill_pools(self):
        try:
            from petcore import persona_lines as PL
            cur = self._pool_box.currentData()
            self._pool_box.blockSignals(True)
            self._pool_box.clear()
            names = sorted(PL.POOL_SPECS.keys())
            for n in names:
                hint = PL.POOL_HINTS.get(n, n)
                self._pool_box.addItem(hint, n)     # 显示中文，data 存英文名
            if cur:
                for i in range(self._pool_box.count()):
                    if self._pool_box.itemData(i) == cur:
                        self._pool_box.setCurrentIndex(i)
                        break
            self._pool_box.blockSignals(False)
            self._load_pool()
        except Exception as ex:
            log("[台词] 载入池列表失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _cur_persona(self):
        try:
            from petcore.consts import persona_from_cfg
            return persona_from_cfg(self.app.cfg)
        except Exception:
            return ""

    def _load_pool(self, *a):
        name = (self._pool_box.currentData() or "")
        if not name:
            return
        p = self._cur_persona()
        try:
            from petcore import persona_lines as PL
            pools = PL.get_persona_pools(APP_DIR, p) if p else {}
            got = (pools or {}).get(name)
            if got:
                self._lines_edit.setPlainText("\n".join(got))
                self._lines_hint.setText("该池已生成 %d 句" % len(got))
            else:
                self._lines_edit.setPlainText("")
                self._lines_hint.setText(
                    "（该池尚未生成，当前显示中性台词）")
        except Exception as ex:
            log("[台词] 载入池失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _save_pool(self):
        name = self._pool_box.currentData() or ""
        p = self._cur_persona()
        if not name:
            return
        if not p:
            QMessageBox.information(
                self, "台词", "伙伴声音层为空，台词固定使用中性池，无需保存。")
            return
        try:
            from petcore import persona_lines as PL
            raw_lines = (self._lines_edit.toPlainText() or "").split("\n")
            okk, why, clean = PL.validate_pool(name, raw_lines, min_count=1)
            if not clean:
                QMessageBox.warning(self, "台词", "没有合格台词：%s" % why)
                return
            pools = PL.get_persona_pools(APP_DIR, p)
            pools[name] = clean
            PL.save_persona_pools(APP_DIR, p, pools)
            self._lines_hint.setText("已保存 %d 句" % len(clean))
        except Exception as ex:
            QMessageBox.warning(self, "台词", "保存失败：%s" % ex)

    def _reset_pool(self):
        name = self._pool_box.currentData() or ""
        p = self._cur_persona()
        if not name or not p:
            return
        try:
            from petcore import persona_lines as PL
            pools = PL.get_persona_pools(APP_DIR, p)
            pools.pop(name, None)
            PL.save_persona_pools(APP_DIR, p, pools)
            self._load_pool()
            self._lines_hint.setText("已恢复该池为中性台词")
        except Exception as ex:
            QMessageBox.warning(self, "台词", "恢复失败：%s" % ex)



class DialogParamsDialog(QDialog):
    """对话参数弹窗：上下文条数 / 温度 / Top P / 流式输出。

    从聊天窗口的「设置」菜单进入，改完立即写配置生效。
    """

    def __init__(self, parent, pet):
        super().__init__(parent)
        self.pet = pet
        self.setWindowTitle("对话参数")
        self.setModal(True)
        self.setMinimumWidth(420)
        self._install_esc_shortcut()
        self.setStyleSheet(self._params_qss())
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(4)
        self._build_history_row(lay)
        self._build_temp_row(lay)
        self._build_topp_row(lay)
        self._build_stream_row(lay)
        # 关闭用窗口右上角 × 或 Esc，不再放底部按钮

    def _install_esc_shortcut(self):
        """Esc 关闭对话框。"""
        try:
            from PySide6.QtGui import QShortcut, QKeySequence
            _sc = QShortcut(QKeySequence("Esc"), self)
            _sc.activated.connect(self.accept)
        except Exception:
            pass

    def _params_qss(self):
        """对话框整体样式（浅色卡片风格）。"""
        return """
            QDialog { background: #ffffff; }
            QLabel#DlgLabel {
                font-size: 12.5px; color: #2c3040; background: transparent;
            }
            QLabel#DlgHint {
                font-size: 11px; color: #8a8f9c; background: transparent;
            }
            QSpinBox, QDoubleSpinBox {
                background: #ffffff; border: 1px solid #dfe4ee;
                border-radius: 8px; padding: 4px 6px;
                min-height: 22px; font-size: 12.5px; color: #2c3040;
            }
            QSpinBox:focus, QDoubleSpinBox:focus {
                border: 1px solid #5686fe;
            }
            QSpinBox::up-button, QDoubleSpinBox::up-button,
            QSpinBox::down-button, QDoubleSpinBox::down-button {
                width: 16px; border: none; background: transparent;
            }
            QSlider::groove:horizontal {
                height: 4px; background: #e8ecf3; border-radius: 2px;
            }
            QSlider::sub-page:horizontal {
                background: #5686fe; border-radius: 2px;
            }
            QSlider::handle:horizontal {
                width: 14px; height: 14px; margin: -5px 0;
                background: #5686fe; border-radius: 7px;
            }
            QSlider::handle:horizontal:hover { background: #3f6fe8; }
            QPushButton#DialogInfoBtn {
                background: #e3e8f0; color: #5a6376;
                border: 1px solid #d3dae6; border-radius: 9px;
                font-size: 12px; font-weight: 700; padding: 0 0 1px 0;
                font-family: 'Segoe UI', 'Microsoft YaHei UI';
            }
            QPushButton#DialogInfoBtn:hover {
                background: #5686fe; color: #ffffff;
                border-color: #5686fe;
            }
            QPushButton#DialogInfoBtn:pressed {
                background: #3f6fe8; border-color: #3f6fe8;
            }
        """

    def _row(self, lay, label, tip, widget):
        """一行「标签 + i 图标 + 控件」，右对齐。"""
        bar = QHBoxLayout()
        bar.setContentsMargins(0, 6, 0, 6)
        bar.setSpacing(6)
        lb = QLabel(label)
        lb.setObjectName("DlgLabel")
        bar.addWidget(lb)
        if tip:
            ic = QPushButton("i")
            ic.setObjectName("DialogInfoBtn")
            ic.setFixedSize(18, 18)
            ic.setCursor(Qt.CursorShape.PointingHandCursor)
            ic.setToolTip(tip)
            ic.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            ic.clicked.connect(
                lambda _=False, t=tip, n=label:
                QMessageBox.information(self, n, t))
            bar.addWidget(ic)
        bar.addStretch(1)
        bar.addWidget(widget, 0)
        lay.addLayout(bar)

    def _build_history_row(self, lay):
        """① 上下文条数：数字框 + 联动滑块。"""
        self.history_spin = QSpinBox()
        self.history_spin.setRange(HISTORY_MSG_MIN, HISTORY_MSG_MAX)
        self.history_spin.setValue(int(self.pet.cfg.get(
            "history_msg_limit", HISTORY_MSG_LIMIT) or HISTORY_MSG_LIMIT))
        self.history_spin.setFixedWidth(92)
        self.history_spin.setAlignment(Qt.AlignmentFlag.AlignRight
                                       | Qt.AlignmentFlag.AlignVCenter)
        self.history_spin.valueChanged.connect(self._set_history)
        self._row(lay, "上下文的消息数量上限", "每次请求最多携带多少条历史消息",
                  self.history_spin)

        self.history_slider = QSlider(Qt.Orientation.Horizontal)
        self.history_slider.setRange(HISTORY_MSG_MIN, HISTORY_MSG_MAX)
        self.history_slider.setValue(self.history_spin.value())
        self.history_slider.valueChanged.connect(self.history_spin.setValue)
        self.history_spin.valueChanged.connect(self.history_slider.setValue)
        _sl = QHBoxLayout()
        _sl.setContentsMargins(0, 0, 0, 6)
        _sl.addWidget(self.history_slider, 1)
        lay.addLayout(_sl)

    def _build_temp_row(self, lay):
        """② 温度（-1 表示未设置）。"""
        self.temp_spin = QDoubleSpinBox()
        self.temp_spin.setRange(-1.0, 2.0)
        self.temp_spin.setDecimals(1)
        self.temp_spin.setSingleStep(0.1)
        self.temp_spin.setSpecialValueText("未设置")
        self.temp_spin.setFixedWidth(92)
        self.temp_spin.setAlignment(Qt.AlignmentFlag.AlignRight
                                    | Qt.AlignmentFlag.AlignVCenter)
        _ct = self.pet.cfg.get("temperature")
        self.temp_spin.setValue(-1.0 if _ct is None else float(_ct))
        self.temp_spin.valueChanged.connect(self._set_temp)
        self._row(lay, "温度", "越高越随机，越低越稳定。不设置则用 API 默认",
                  self.temp_spin)

    def _build_topp_row(self, lay):
        """③ Top P（-1 表示未设置）。"""
        self.topp_spin = QDoubleSpinBox()
        self.topp_spin.setRange(-1.0, 1.0)
        self.topp_spin.setDecimals(2)
        self.topp_spin.setSingleStep(0.05)
        self.topp_spin.setSpecialValueText("未设置")
        self.topp_spin.setFixedWidth(92)
        self.topp_spin.setAlignment(Qt.AlignmentFlag.AlignRight
                                    | Qt.AlignmentFlag.AlignVCenter)
        _cp = self.pet.cfg.get("top_p")
        self.topp_spin.setValue(-1.0 if _cp is None else float(_cp))
        self.topp_spin.valueChanged.connect(self._set_topp)
        self._row(lay, "Top P", "核采样。不设置则用 API 默认", self.topp_spin)

    def _build_stream_row(self, lay):
        """④ 流式输出 & 打字节奏开关。"""
        self.stream_sw = QCheckBox()
        self.stream_sw.setChecked(bool(self.pet.cfg.get("stream_output", True)))
        self.stream_sw.toggled.connect(self._set_stream)
        self._row(lay, "流式输出", "关闭后要等整段回复生成完才显示",
                  self.stream_sw)
        tp = self.pet.cfg.get("typing_pace") or {}
        tp_on = tp.get("enabled", True) is not False if isinstance(tp, dict) else True
        self.pace_sw = QCheckBox()
        self.pace_sw.setChecked(tp_on)
        self.pace_sw.toggled.connect(self._set_typing_pace)
        self._row(lay, "打字节奏", "按字数模拟真人打字停顿（关闭则秒出文字）",
                  self.pace_sw)

    def _set_history(self, v):
        try:
            v = max(HISTORY_MSG_MIN, min(HISTORY_MSG_MAX, int(v)))
            self.pet.cfg["history_msg_limit"] = v
            self.pet.save_cfg()
        except Exception as ex:
            log("[聊天] 保存上下文条数失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _set_temp(self, v):
        try:
            v = float(v)
            self.pet.cfg["temperature"] = None if v < 0 else round(v, 2)
            self.pet.save_cfg()
        except Exception as ex:
            log("[聊天] 保存温度失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _set_topp(self, v):
        try:
            v = float(v)
            self.pet.cfg["top_p"] = None if v < 0 else round(v, 3)
            self.pet.save_cfg()
        except Exception as ex:
            log("[聊天] 保存 Top P 失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _set_stream(self, on):
        try:
            self.pet.cfg["stream_output"] = bool(on)
            self.pet.save_cfg()
        except Exception as ex:
            log("[聊天] 保存流式开关失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _set_typing_pace(self, on):
        try:
            tp = self.pet.cfg.get("typing_pace")
            if not isinstance(tp, dict):
                tp = {}
            tp["enabled"] = bool(on)
            self.pet.cfg["typing_pace"] = tp
            self.pet.save_cfg()
        except Exception as ex:
            log("[聊天] 保存打字节奏开关失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)



class MemoryDialog(QDialog):
    """记忆管理：查看 / 添加 / 编辑 / 删除长期记忆（全局唯一，归属 PetApp）"""

    def __init__(self, app):
        super().__init__(app.main_pet)
        self.app = app
        self.setWindowTitle("记忆管理")
        # 恢复上次位置/尺寸
        restore_window_geometry(app.cfg, "win_memory", self, 480, 440,
                                min_w=380, min_h=320)
        lay = QVBoxLayout(self)
        tip = QLabel(
            "这些记忆会拼在系统提示词末尾；只有新增或修改记忆时，"
            "前缀缓存才会失效一次。\n"
            "标记 [自动] 的记忆由模型从对话中提取，会随时间淡化；"
            "[手动] 记忆永不淡化。\n"
            "标为 ★核心 的记忆每轮都会带上，不看相关性、不淡化。")
        tip.setWordWrap(True)
        tip.setStyleSheet(ui_style.NOTE)
        lay.addWidget(tip)
        frow = QHBoxLayout()
        frow.setSpacing(6)
        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText("搜索记忆关键词…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(lambda _t: self.reload())
        frow.addWidget(self.search_edit, 1)
        self.kind_combo = QComboBox(self)
        for lbl, val in (("全部", "all"), ("★ 核心", "pinned"), ("手动", "manual"), ("自动", "auto")):
            self.kind_combo.addItem(lbl, val)
        self.kind_combo.currentIndexChanged.connect(lambda _i: self.reload())
        frow.addWidget(self.kind_combo)
        self.count_lab = QLabel("", self)
        self.count_lab.setStyleSheet(ui_style.NOTE)
        frow.addWidget(self.count_lab)
        lay.addLayout(frow)
        self._shown_items = []
        self.list = QListWidget(self)
        self.list.setWordWrap(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.list.setUniformItemSizes(False)
        self.list.setItemDelegate(WrappedListDelegate(self.list))
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        for label, fn in (("添加记忆", self.add_item), ("编辑", self.edit_item),
                          ("★ 核心", self.toggle_pin), ("删除", self.delete_item)):
            b = QPushButton(label)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        close = QPushButton("关闭")
        close.clicked.connect(self.hide)
        row.addWidget(close)
        lay.addLayout(row)
        self.reload()

    def closeEvent(self, e):
        """关闭时记住窗口位置/尺寸。"""
        self._remember_geometry()
        super().closeEvent(e)

    def hideEvent(self, e):
        """隐藏也记住（close() 在已隐藏时不触发 closeEvent）。"""
        self._remember_geometry()
        super().hideEvent(e)

    def _remember_geometry(self):
        try:
            save_window_geometry(self.app.cfg, "win_memory", self)
            self.app.save_cfg()
        except Exception:
            pass

    def reload(self):
        """刷新列表：显示 [手动]/[自动]/[★核心] 标记与「淡化中」状态。"""
        self.list.clear()
        mem = self.app.memory
        now = time.localtime()
        all_items = mem.sorted_items()
        from petcore.chat_search_export import filter_memories as _filter_memories
        q = self.search_edit.text() if hasattr(self, "search_edit") else ""
        k = self.kind_combo.currentData() if hasattr(self, "kind_combo") else "all"
        shown = _filter_memories(all_items, q, k)
        self._shown_items = shown
        if hasattr(self, "count_lab"):
            self.count_lab.setText(f"{len(shown)}/{len(all_items)} 条")
        for m in shown:
            is_pinned = bool(m.get("pinned"))
            if is_pinned:
                src = "[★核心]"
            elif m.get("source") != "auto":
                src = "[手动]"
            else:
                src = "[自动]"
            text = m.get("text") or ""
            tag = ""
            if m.get("source") == "auto" and not is_pinned:
                try:
                    r = mem.retention(m, now)
                    if r < mem.DECAY_THRESHOLD:
                        tag = "    (淡化中 %d%%)" % int(round(r * 100))
                except Exception:
                    pass
            item = QListWidgetItem("#%s  %s  %s%s"
                                   % (m["id"], src, text, tag))
            item.setToolTip(text)
            if is_pinned:
                item.setForeground(QColor("#b8860b"))     # 核心：金色
            elif m.get("source") == "auto" and tag:
                item.setForeground(QColor("#999999"))
            elif m.get("source") == "auto":
                item.setForeground(QColor("#2f6fb0"))
            self.list.addItem(item)

    def _current(self):
        row = self.list.currentRow()
        items = getattr(self, "_shown_items", None)
        if items is None:
            items = self.app.memory.sorted_items()
        if row < 0 or row >= len(items):
            return None
        return items[row]

    def toggle_pin(self):
        """切换「核心记忆」标记。"""
        m = self._current()
        if not m:
            QMessageBox.information(self, "核心记忆", "先在列表里选中一条记忆")
            return
        new = not bool(m.get("pinned"))
        self.app.memory.set_pinned(m["id"], new)
        self.reload()
        # 保持选中同一行
        try:
            items = getattr(self, "_shown_items", None) or self.app.memory.sorted_items()
            for i, x in enumerate(items):
                if x.get("id") == m["id"]:
                    self.list.setCurrentRow(i)
                    break
        except Exception:
            pass

    def add_item(self):
        text, ok = QInputDialog.getText(self, "添加记忆", "要记住的内容：")
        if ok and text.strip():
            self.app.memory.add(text.strip())
            self.reload()

    def edit_item(self):
        m = self._current()
        if not m:
            QMessageBox.information(self, "编辑记忆", "先在列表里选中一条记忆")
            return
        text, ok = QInputDialog.getText(self, "编辑记忆", "内容：",
                                        QLineEdit.EchoMode.Normal, m["text"])
        if ok and text.strip():
            self.app.memory.update(m["id"], text.strip())
            self.reload()

    def delete_item(self):
        m = self._current()
        if not m:
            QMessageBox.information(self, "删除记忆", "先在列表里选中一条记忆")
            return
        ret = QMessageBox.question(self, "删除记忆",
                                   "确定删除这条记忆吗？\n\n" + m["text"][:80],
                                   QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                   QMessageBox.StandardButton.No)
        if ret == QMessageBox.StandardButton.Yes:
            self.app.memory.remove(m["id"])
            self.reload()
