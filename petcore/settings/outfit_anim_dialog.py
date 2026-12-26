# -*- coding: utf-8 -*-
"""设置页衣橱「导入皮肤动作…」独立弹窗：视频/动图 → 抠底对齐写入套装专属动作帧。

支持单动作视频导入与整目录批量导入、auto/rembg 双抠底模式、一键导出绿幕驱动视频；
后台 QThread 调用 anim_importer.import_outfit_anim_video，完成后回主线程触发热重载。
DFY_TEST_MODE=1 时不弹窗、同步执行，支持离屏实例化与直接方法调用。
"""
import os

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from petcore import consts as _C
from petcore.pet import anim_importer as _AI

DRIVING_VIDEO_DIR = r"E:\Caches\tmp\dfy-driving-videos"
IMPORT_VIDEO_EXTS = (".mp4", ".webm", ".mov", ".gif", ".webp")
MODE_SINGLE = "single"
MODE_BATCH = "batch"
KEYOUT_MODES = (
    ("自动防误抠（绿幕/纯色推荐）", "auto"),
    ("AI 智能抠图（rembg）", "rembg"),
)


def action_display_label(action_name: str) -> str:
    """动作下拉框显示名：``fx_winter · 堆雪人``（无中文名时只显示动作名）。"""
    name = str(action_name or "")
    label = str(_C.ACTION_LABELS.get(name) or "").strip()
    return f"{name} · {label}" if label else name


def collect_batch_videos(folder: str) -> list[tuple[str, str]]:
    """扫描目录内可导入的视频/动图，返回 [(动作名, 文件路径)]（按动作名排序）。"""
    if not folder or not os.path.isdir(folder):
        return []
    items = []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if not entry.is_file():
                    continue
                stem, ext = os.path.splitext(entry.name)
                if ext.lower() in IMPORT_VIDEO_EXTS and stem.strip():
                    items.append((stem.strip(), entry.path))
    except OSError:
        return []
    items.sort(key=lambda it: it[0].lower())
    return items


def run_import_targets(sprite_dir: str, outfit_id: str, targets, mode: str = "auto"):
    """依次导入 (动作名, 视频路径) 列表，返回 (成功数, 失败数, 错误列表)。"""
    ok = 0
    errors = []
    for action, video in targets:
        try:
            _AI.import_outfit_anim_video(
                sprite_dir, outfit_id, action, video, mode=mode)
            ok += 1
        except Exception as ex:
            errors.append(f"{action}: {ex}")
    return ok, len(targets) - ok, errors


class _ImportWorker(QThread):
    """后台导入线程：避免抠底/抽帧/写 WebP 卡住设置页 UI。"""

    done = Signal(int, int, list)

    def __init__(self, sprite_dir, outfit_id, targets, mode, parent=None):
        super().__init__(parent)
        self._sprite_dir = sprite_dir
        self._outfit_id = outfit_id
        self._targets = targets
        self._mode = mode

    def run(self):
        try:
            ok, failed, errors = run_import_targets(
                self._sprite_dir, self._outfit_id, self._targets, self._mode)
        except Exception as ex:  # 极端情况兜底，保证界面能恢复
            ok, failed, errors = 0, len(self._targets), [str(ex)]
        self.done.emit(ok, failed, errors)


class OutfitAnimImportDialog(QDialog):
    """衣橱「导入皮肤动作…」弹窗：视频/动图 → 抠底对齐 → 套装专属动作帧。"""

    def __init__(self, sprite_dir, outfit_id, outfit_label, on_imported=None, parent=None):
        super().__init__(parent)
        self.sprite_dir = str(sprite_dir or "")
        self.outfit_id = str(outfit_id or "")
        self.outfit_label = str(outfit_label or self.outfit_id)
        self.on_imported = on_imported
        self.driving_out_dir = DRIVING_VIDEO_DIR
        self.last_message = ""
        self.last_result = None
        self._worker = None

        self.setWindowTitle("导入皮肤动作")
        self.setMinimumWidth(560)
        self._build_ui()
        self._reload_actions()
        self._apply_mode_visibility()

    # ---- UI 构建 ----
    def _build_ui(self):
        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        target = QLabel(f"目标套装：{self.outfit_label} ({self.outfit_id})")
        target.setWordWrap(True)
        lay.addWidget(target)

        form = QFormLayout()
        self.mode_box = QComboBox()
        self.mode_box.addItem("单动作视频导入", MODE_SINGLE)
        self.mode_box.addItem("整目录批量导入", MODE_BATCH)
        self.mode_box.currentIndexChanged.connect(lambda _i: self._apply_mode_visibility())
        form.addRow("导入模式", self.mode_box)

        self.keyout_box = QComboBox()
        for label, key in KEYOUT_MODES:
            self.keyout_box.addItem(label, key)
        form.addRow("抠底模式", self.keyout_box)
        lay.addLayout(form)

        self.single_panel = self._build_single_panel()
        lay.addWidget(self.single_panel)
        self.batch_panel = self._build_batch_panel()
        lay.addWidget(self.batch_panel)

        export_row = QHBoxLayout()
        self.export_btn = QPushButton("导出绿幕驱动视频")
        self.export_btn.setToolTip(
            f"导出到 {self.driving_out_dir}，方便拿去即梦/可灵/Wan-Animate 换皮")
        self.export_btn.clicked.connect(self.export_driving)
        export_row.addWidget(self.export_btn)
        self.export_all_cb = QCheckBox("导出全部动作")
        export_row.addWidget(self.export_all_cb)
        export_row.addStretch(1)
        lay.addLayout(export_row)

        self.status_label = QLabel("")
        self.status_label.setObjectName("Hint")
        self.status_label.setWordWrap(True)
        lay.addWidget(self.status_label)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.import_btn = QPushButton("开始导入")
        self.import_btn.setProperty("btnRole", "primary")
        self.import_btn.clicked.connect(self.start_import)
        btn_row.addWidget(self.import_btn)
        self.close_btn = QPushButton("关闭")
        self.close_btn.clicked.connect(self.reject)
        btn_row.addWidget(self.close_btn)
        lay.addLayout(btn_row)

    def _build_single_panel(self):
        panel = QWidget()
        form = QFormLayout(panel)
        form.setContentsMargins(0, 0, 0, 0)
        self.action_box = QComboBox()
        form.addRow("目标动作", self.action_box)

        row = QHBoxLayout()
        self.video_edit = QLineEdit()
        self.video_edit.setPlaceholderText("选择 .mp4 / .webm / .mov / .gif / .webp 文件")
        row.addWidget(self.video_edit, 1)
        browse = QPushButton("选择视频…")
        browse.clicked.connect(self._browse_video)
        row.addWidget(browse)
        form.addRow("动作视频", row)
        return panel

    def _build_batch_panel(self):
        panel = QWidget()
        form = QFormLayout(panel)
        form.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.dir_edit = QLineEdit()
        self.dir_edit.setPlaceholderText("选择目录（文件名自动匹配动作，如 fx_winter.mp4）")
        row.addWidget(self.dir_edit, 1)
        browse = QPushButton("选择目录…")
        browse.clicked.connect(self._browse_dir)
        row.addWidget(browse)
        form.addRow("视频目录", row)
        tip = QLabel("按文件名（去扩展名）自动匹配动作名，批量写入套装专属动作帧。")
        tip.setObjectName("Hint")
        tip.setWordWrap(True)
        form.addRow(tip)
        return panel

    # ---- 状态与选择 ----
    @staticmethod
    def _is_test_mode() -> bool:
        return os.environ.get("DFY_TEST_MODE") == "1"

    def _reload_actions(self):
        cur = self.selected_action() if self.action_box.count() else ""
        self.action_box.blockSignals(True)
        try:
            self.action_box.clear()
            for name in _AI.list_available_driving_actions(self.sprite_dir):
                self.action_box.addItem(action_display_label(name), name)
        finally:
            self.action_box.blockSignals(False)
        if cur:
            self.select_action(cur)
        self.action_box.setEnabled(self.action_box.count() > 0)

    def actions(self) -> list[str]:
        return [self.action_box.itemData(i) for i in range(self.action_box.count())]

    def selected_action(self) -> str:
        return str(self.action_box.currentData() or "")

    def select_action(self, action_name: str) -> bool:
        idx = self.action_box.findData(str(action_name or ""))
        if idx < 0:
            return False
        self.action_box.setCurrentIndex(idx)
        return True

    def mode(self) -> str:
        return str(self.mode_box.currentData() or MODE_SINGLE)

    def set_mode(self, mode: str):
        idx = self.mode_box.findData(MODE_BATCH if mode == MODE_BATCH else MODE_SINGLE)
        if idx >= 0:
            self.mode_box.setCurrentIndex(idx)
        self._apply_mode_visibility()

    def _apply_mode_visibility(self):
        is_batch = self.mode() == MODE_BATCH
        self.single_panel.setVisible(not is_batch)
        self.batch_panel.setVisible(is_batch)

    def keyout_mode(self) -> str:
        return str(self.keyout_box.currentData() or "auto")

    def set_video_file(self, path: str):
        self.video_edit.setText(str(path or ""))

    def set_batch_dir(self, path: str):
        self.dir_edit.setText(str(path or ""))

    def collect_targets(self):
        if self.mode() == MODE_BATCH:
            return collect_batch_videos(self.dir_edit.text().strip())
        action = self.selected_action()
        video = self.video_edit.text().strip()
        if action and video:
            return [(action, video)]
        return []

    def _browse_video(self):
        if self._is_test_mode():
            return
        start = os.path.dirname(self.video_edit.text().strip())
        path, _ = QFileDialog.getOpenFileName(
            self, "选择动作视频/动图", start,
            "视频或动图 (*.mp4 *.webm *.mov *.gif *.webp);;所有文件 (*.*)")
        if not path:
            return
        self.set_video_file(path)
        stem = os.path.splitext(os.path.basename(path))[0].strip()
        if stem:
            self.select_action(stem)

    def _browse_dir(self):
        if self._is_test_mode():
            return
        folder = QFileDialog.getExistingDirectory(
            self, "选择动作视频目录", self.dir_edit.text().strip())
        if folder:
            self.set_batch_dir(folder)

    # ---- 导入 ----
    def _set_busy(self, busy: bool):
        self.import_btn.setEnabled(not busy)
        self.export_btn.setEnabled(not busy)
        self.mode_box.setEnabled(not busy)
        self.keyout_box.setEnabled(not busy)
        self.import_btn.setText("导入中…" if busy else "开始导入")

    def start_import(self) -> bool:
        """校验并开始导入：测试模式同步执行，正常模式后台线程执行。"""
        if self._worker is not None and self._worker.isRunning():
            return False
        targets = self.collect_targets()
        if not targets:
            msg = ("请先选择含视频/动图的目录。" if self.mode() == MODE_BATCH
                   else "请先选择动作与视频/动图文件。")
            self._notify(msg, warning=True)
            return False
        mode = self.keyout_mode()
        self.last_result = None
        self._set_busy(True)
        self.status_label.setText(f"正在导入 {len(targets)} 个动作…")
        if self._is_test_mode():
            ok, failed, errors = run_import_targets(
                self.sprite_dir, self.outfit_id, targets, mode)
            self._on_import_done(ok, failed, errors)
            return True
        worker = _ImportWorker(
            self.sprite_dir, self.outfit_id, targets, mode, self)
        worker.done.connect(self._on_import_done)
        worker.finished.connect(self._on_worker_finished)
        self._worker = worker
        worker.start()
        return True

    def _on_worker_finished(self):
        worker = self._worker
        self._worker = None
        if worker is not None:
            worker.deleteLater()

    def _on_import_done(self, ok: int, failed: int, errors):
        """导入完成回调（主线程）：展示成功数并触发热重载回调。"""
        self._set_busy(False)
        err_list = [str(e) for e in (errors or [])]
        self.last_result = {"ok": int(ok), "failed": int(failed), "errors": err_list}
        text = f"导入完成：成功 {ok} 个，失败 {failed} 个"
        if err_list:
            text += "\n" + "\n".join(err_list[:5])
        self.last_message = text
        self.status_label.setText(text)
        if ok > 0 and callable(self.on_imported):
            try:
                self.on_imported()
            except Exception as ex:
                self.last_message = text + f"（热重载回调异常：{ex}）"
        if not self._is_test_mode():
            if failed:
                QMessageBox.warning(self, "导入皮肤动作", text)
            else:
                QMessageBox.information(self, "导入皮肤动作", text)

    # ---- 导出绿幕驱动视频 ----
    def export_driving(self):
        """把选中动作（或全部动作）导出为绿幕 MP4 到 driving_out_dir。"""
        if self.export_all_cb.isChecked():
            actions = list(self.actions())
        else:
            action = self.selected_action()
            actions = [action] if action else []
        if not actions:
            self._notify("没有可导出的动作。", warning=True)
            return 0, 0
        out_dir = self.driving_out_dir
        try:
            os.makedirs(out_dir, exist_ok=True)
        except OSError as ex:
            self._notify(f"无法创建导出目录：{ex}", warning=True)
            return 0, len(actions)
        ok = failed = 0
        for action in actions:
            out_mp4 = os.path.join(out_dir, f"{action}.mp4")
            try:
                _AI.export_driving_video(self.sprite_dir, action, out_mp4, fps=16)
                ok += 1
            except Exception:
                failed += 1
        text = f"绿幕驱动视频已导出到 {out_dir}：成功 {ok} 个，失败 {failed} 个"
        self.last_message = text
        self.status_label.setText(text)
        if not self._is_test_mode():
            QMessageBox.information(self, "导出绿幕驱动视频", text)
        return ok, failed

    def _notify(self, text: str, warning: bool = False):
        self.last_message = text
        self.status_label.setText(text)
        if self._is_test_mode():
            return
        if warning:
            QMessageBox.warning(self, "导入皮肤动作", text)
        else:
            QMessageBox.information(self, "导入皮肤动作", text)
