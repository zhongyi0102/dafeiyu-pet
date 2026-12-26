# -*- coding: utf-8 -*-
"""设置页「形态与衣橱」可视化卡片与三视图一键导入弹窗。"""
import os

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from petcore import consts as _C
from petcore.pet import outfit_importer as _OI
from petcore.pet import outfits as _OF


def short_outfit_label(label: str) -> str:
    """精简卡片显示名，去掉与 [Q版]/[成人版] 徽标重复的前后缀，防止截断。"""
    s = str(label or "").strip()
    for token in ("成人版 · ", "成人版·", "Q 版 · ", "Q版 · ", "Q版·", "（成人版）", "(成人版)", "（Q 版）", "（Q版）", "(Q版)", "（默认）", "(默认)"):
        s = s.replace(token, "")
    s = s.strip(" ·-")
    return s or str(label or "").strip()


def make_centered_icon(path: str, w: int = 84, h: int = 84) -> QIcon:
    """将任意宽高比精灵缩放并居中绘入固定透明画布，确保网格文字基线完全对齐。"""
    pix = QPixmap(path) if path and os.path.isfile(path) else QPixmap()
    if pix.isNull():
        return QIcon()
    scaled = pix.scaled(
        w, h,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    canvas = QPixmap(w, h)
    canvas.fill(Qt.GlobalColor.transparent)
    p = QPainter(canvas)
    p.drawPixmap((w - scaled.width()) // 2, (h - scaled.height()) // 2, scaled)
    p.end()
    return QIcon(canvas)


class ImportTurnaroundDialog(QDialog):
    """选择一张白底三视图拼图，自动抠底切分并写入 sprites/outfits/。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("从三视图导入新套装")
        self.setMinimumWidth(420)
        self.result_info = None

        lay = QVBoxLayout(self)
        form = QFormLayout()
        path_row = QHBoxLayout()
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("选择白底 FRONT / SIDE / BACK 三视图 (.png / .jpg / .webp)")
        browse = QPushButton("选择图片…")
        browse.clicked.connect(self._browse)
        path_row.addWidget(self.path_edit, 1)
        path_row.addWidget(browse)
        form.addRow("三视图文件", path_row)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("例如：成人版 · 星海礼裙 / Claude 娘")
        form.addRow("套装名称", self.name_edit)

        self.form_box = QComboBox()
        self.form_box.addItem("成人版（自动高挑比例）", _OF.FORM_ADULT)
        self.form_box.addItem("Q 版（默认二头身比例）", _OF.FORM_CHIBI)
        form.addRow("宠物形态", self.form_box)

        self.skip_left_cb = QCheckBox("裁掉左侧大头特写（适合 4 列抖音图）")
        self.skip_left_cb.toggled.connect(lambda _on: self._update_preview(silent=True))
        form.addRow("四列适配", self.skip_left_cb)
        lay.addLayout(form)

        # 三视角切图预览条
        prev_row = QHBoxLayout()
        prev_btn = QPushButton("预览切图效果")
        prev_btn.clicked.connect(self._update_preview)
        prev_row.addWidget(prev_btn)
        prev_row.addStretch(1)
        lay.addLayout(prev_row)

        self._prev_labs = {}
        pbar = QHBoxLayout()
        pbar.setSpacing(10)
        for vname in ("正面", "侧面", "背面"):
            lab = QLabel(vname)
            lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lab.setFixedSize(116, 136)
            lab.setStyleSheet("border:1px dashed rgba(128,128,128,0.35);border-radius:8px;")
            pbar.addWidget(lab)
            self._prev_labs[vname] = lab
        lay.addLayout(pbar)

        tip = QLabel("自动去除白底并保留人物内部白色服饰，自动裁掉顶底标签文字。")
        tip.setObjectName("Hint")
        tip.setWordWrap(True)
        lay.addWidget(tip)

        btns = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        btns.button(QDialogButtonBox.StandardButton.Ok).setText("导入并穿上")
        btns.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        btns.accepted.connect(self._do_import)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    _last_browse_dir = ""

    def _browse(self):
        from PySide6.QtCore import QStandardPaths
        start_dir = self._last_browse_dir
        if not start_dir or not os.path.isdir(start_dir):
            start_dir = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation) or ""
        path, _ = QFileDialog.getOpenFileName(
            self, "选择三视图图片", start_dir,
            "图片文件 (*.png *.jpg *.jpeg *.webp);;所有文件 (*.*)",
        )
        if not path:
            return
        ImportTurnaroundDialog._last_browse_dir = os.path.dirname(path)
        self.path_edit.setText(path)
        if not self.name_edit.text().strip():
            stem = os.path.splitext(os.path.basename(path))[0]
            self.name_edit.setText(stem)
        self._update_preview(silent=True)

    def _crop_ratios(self):
        return (0.31, 0.0, 1.0, 1.0) if self.skip_left_cb.isChecked() else None

    def _update_preview(self, silent: bool = False):
        path = self.path_edit.text().strip()
        if not path or not os.path.isfile(path):
            return
        try:
            panels = _OI.split_turnaround_image(path, max_h=240, crop_ratios=self._crop_ratios())
            for vname, im in panels.items():
                rgba = im.convert("RGBA")
                raw = rgba.tobytes()
                qimg = QImage(raw, rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888).copy()
                pix = QPixmap.fromImage(qimg).scaled(
                    108, 128, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation,
                )
                self._prev_labs[vname].setPixmap(pix)
        except Exception as ex:
            if not silent:
                QMessageBox.warning(self, "预览失败", str(ex))

    @staticmethod
    def _unique_outfit_id(base_oid: str) -> str:
        odir = _OF.outfits_dir_for(_C.SPRITE_DIR)
        cand = base_oid
        idx = 2
        while _OF.is_builtin_outfit(cand) or os.path.exists(os.path.join(odir, cand)):
            cand = f"{base_oid}_{idx}"
            idx += 1
        return cand

    def _do_import(self):
        path = self.path_edit.text().strip()
        if not path or not os.path.isfile(path):
            QMessageBox.warning(self, "导入三视图", "请先选择有效的三视图图片文件。")
            return
        label = self.name_edit.text().strip() or os.path.splitext(os.path.basename(path))[0]
        form = str(self.form_box.currentData() or _OF.FORM_ADULT)
        base_oid = _OI.sanitize_outfit_id(f"{form}_{label}", fallback=f"{form}_custom")
        oid = self._unique_outfit_id(base_oid)
        try:
            self.result_info = _OI.import_turnaround_sheet(
                _C.SPRITE_DIR, path, oid, label, form=form, crop_ratios=self._crop_ratios(),
            )
        except Exception as ex:
            QMessageBox.critical(self, "导入失败", f"切图或保存失败：{ex}")
            return
        self.accept()


class WardrobeSection(QWidget):
    """宠物管理页中的「形态与衣橱」可视化卡片主体。"""

    def __init__(self, settings_win):
        super().__init__(settings_win)
        self._win = settings_win
        self._pet = None
        self._items_cache = []

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.filter_box = QComboBox()
        self.filter_box.addItem("全部形态", "all")
        self.filter_box.addItem("仅看 Q 版", _OF.FORM_CHIBI)
        self.filter_box.addItem("仅看成人版", _OF.FORM_ADULT)
        self.filter_box.currentIndexChanged.connect(lambda _i: self.reload_grid())
        bar.addWidget(self.filter_box)

        self.role_box = QComboBox()
        for rlbl, rkey in (("全部角色", "all"), ("大肥鱼", "dafeiyu"), ("Gemini", "gemini"), ("GPT", "gpt"), ("Claude", "claude")):
            self.role_box.addItem(rlbl, rkey)
        self.role_box.currentIndexChanged.connect(lambda _i: self.reload_grid())
        bar.addWidget(self.role_box)

        self.toggle_form_btn = QPushButton("切换成人形态")
        self.toggle_form_btn.setProperty("btnRole", "primary")
        self.toggle_form_btn.clicked.connect(self._on_toggle_form)
        bar.addWidget(self.toggle_form_btn)

        self.import_btn = QPushButton("导入三视图…")
        self.import_btn.clicked.connect(self._on_import_sheet)
        bar.addWidget(self.import_btn)

        self.import_anim_btn = QPushButton("导入动作…")
        self.import_anim_btn.clicked.connect(self._on_import_anim)
        bar.addWidget(self.import_anim_btn)

        self.open_dir_btn = QPushButton("打开目录")
        self.open_dir_btn.clicked.connect(self._on_open_dir)
        bar.addWidget(self.open_dir_btn)
        bar.addStretch(1)
        lay.addLayout(bar)

        self.grid = QListWidget()
        self.grid.setObjectName("SettingsNav")
        self.grid.setViewMode(QListView.ViewMode.IconMode)
        self.grid.setResizeMode(QListView.ResizeMode.Adjust)
        self.grid.setMovement(QListView.Movement.Static)
        self.grid.setWrapping(True)
        self.grid.setWordWrap(False)
        self.grid.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.grid.setIconSize(QSize(84, 84))
        self.grid.setGridSize(QSize(130, 140))
        self.grid.setSpacing(6)
        self.grid.setMinimumHeight(304)
        self.grid.setMaximumHeight(340)
        self.grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self._on_grid_context_menu)
        self.grid.itemClicked.connect(self._on_item_clicked)
        lay.addWidget(self.grid)

        hint = QLabel("单击即刻换装，右键自定义套装可重命名或删除；多只宠物可独立穿不同形态与衣服。")
        hint.setObjectName("Hint")
        lay.addWidget(hint)

        self.reload_grid()

    def sync_pet(self, pet):
        """选中宠物变化时，同步衣橱高亮与形态切换按钮文字。"""
        self._pet = pet
        has_pet = pet is not None
        self.grid.setEnabled(has_pet)
        self.toggle_form_btn.setEnabled(has_pet)
        cur_oid = pet.current_outfit_id() if has_pet else _OF.DEFAULT_OUTFIT_ID
        cur_form = pet.current_form() if has_pet else _OF.FORM_CHIBI
        self.toggle_form_btn.setText(
            "切换回 Q 版" if cur_form == _OF.FORM_ADULT else "切换成人形态"
        )
        all_items = _OF.list_outfits(_C.SPRITE_DIR)
        if has_pet and not any(it["form"] != cur_form for it in all_items):
            self.toggle_form_btn.setEnabled(False)
        self.grid.blockSignals(True)
        try:
            for i in range(self.grid.count()):
                it = self.grid.item(i)
                if it.data(Qt.ItemDataRole.UserRole) == cur_oid:
                    self.grid.setCurrentItem(it)
                    break
        finally:
            self.grid.blockSignals(False)

    def reload_grid(self):
        """重新扫描 sprites/outfits/ 并渲染带缩略图的衣橱网格。"""
        flt = self.filter_box.currentData()
        form = flt if flt in _OF.VALID_FORMS else None
        role_flt = str(self.role_box.currentData() or "all") if hasattr(self, "role_box") else "all"
        items = _OF.list_outfits(_C.SPRITE_DIR, form=form)
        if role_flt != "all":
            items = [it for it in items if _OF.outfit_role(it["id"]) == role_flt]
        self._items_cache = items
        self.grid.blockSignals(True)
        try:
            self.grid.clear()
            for info in self._items_cache:
                tag = _OF.FORM_LABELS.get(info["form"], "Q 版")
                short_name = short_outfit_label(info["label"])
                text = f"{short_name}\n[{tag}]"
                item = QListWidgetItem(make_centered_icon(info.get("preview", ""), 84, 84), text)
                item.setData(Qt.ItemDataRole.UserRole, info["id"])
                item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom)
                item.setToolTip(f"{info['label']}（{tag}）")
                self.grid.addItem(item)
        finally:
            self.grid.blockSignals(False)
        if self._pet is not None:
            self.sync_pet(self._pet)

    def _schedule_post_outfit_avoid(self):
        """换装或 Q 版↔成人版尺寸变化后，若开着看屏自动避让则延迟 250ms 校准防重叠/遮挡。"""
        app = getattr(self._win, "app", None)
        if app is None or not getattr(app, "screen_avoid_enabled", lambda: False)():
            return
        try:
            from PySide6.QtCore import QTimer
            QTimer.singleShot(250, lambda: app.avoid_screen_content(force=False, on_window_change=True))
        except Exception:
            pass

    def _on_item_clicked(self, item: QListWidgetItem):
        if self._pet is None or item is None:
            return
        oid = str(item.data(Qt.ItemDataRole.UserRole) or _OF.DEFAULT_OUTFIT_ID)
        ok = self._pet.set_outfit(oid)
        if hasattr(self._win, "_setting_feedback"):
            self._win._setting_feedback(ok)
        if hasattr(self._win, "refresh_pet_page"):
            self._win.refresh_pet_page()
        else:
            self.sync_pet(self._pet)
        if ok:
            self._schedule_post_outfit_avoid()

    def _on_toggle_form(self):
        if self._pet is None:
            return
        ok = self._pet.toggle_form()
        if hasattr(self._win, "_setting_feedback"):
            self._win._setting_feedback(ok)
        if hasattr(self._win, "refresh_pet_page"):
            self._win.refresh_pet_page()
        else:
            self.sync_pet(self._pet)
        if ok:
            self._schedule_post_outfit_avoid()

    def _on_import_sheet(self):
        dlg = ImportTurnaroundDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted or not dlg.result_info:
            return
        self.reload_grid()
        oid = dlg.result_info["id"]
        if self._pet is not None:
            ok = self._pet.set_outfit(oid)
            if hasattr(self._win, "_setting_feedback"):
                self._win._setting_feedback(ok)
            if hasattr(self._win, "refresh_pet_page"):
                self._win.refresh_pet_page()
            else:
                self.sync_pet(self._pet)
            if ok:
                self._schedule_post_outfit_avoid()

    def _on_import_anim(self):
        """为当前选中的非默认套装导入专属动作帧（视频/动图 → 抠底对齐）。"""
        oid = str(self._pet.current_outfit_id() or "") if self._pet is not None else ""
        if not oid or oid == _OF.DEFAULT_OUTFIT_ID:
            if os.environ.get("DFY_TEST_MODE") != "1":
                QMessageBox.information(self, "导入动作", "请先选中一个自定义（非默认）套装。")
            return
        info = _OF.find_outfit(_C.SPRITE_DIR, oid)
        label = (info or {}).get("label") or oid

        def _after_import():
            from petcore.consts_actions import _FRAME_CACHE
            _FRAME_CACHE.clear()
            ft = getattr(self._pet, "_frame_turn", None)
            if ft is not None and hasattr(ft, "clear_local_cache"):
                ft.clear_local_cache()
            if os.environ.get("DFY_TEST_MODE") != "1":
                QMessageBox.information(self, "导入动作", "专属动作已热重载生效，无需重启。")

        from petcore.settings.outfit_anim_dialog import OutfitAnimImportDialog
        OutfitAnimImportDialog(
            _C.SPRITE_DIR, oid, label, on_imported=_after_import, parent=self,
        ).exec()

    def _on_grid_context_menu(self, pos):
        item = self.grid.itemAt(pos)
        if item is None:
            return
        oid = str(item.data(Qt.ItemDataRole.UserRole) or _OF.DEFAULT_OUTFIT_ID)
        if oid == _OF.DEFAULT_OUTFIT_ID:
            return
        menu = QMenu(self)
        act_ren = menu.addAction("重命名套装…")
        act_del = None if _OF.is_builtin_outfit(oid) else menu.addAction("删除套装")
        chosen = menu.exec(self.grid.viewport().mapToGlobal(pos))
        if chosen == act_ren:
            info = _OF.find_outfit(_C.SPRITE_DIR, oid)
            new_lbl, ok = QInputDialog.getText(self, "重命名套装", "输入新名称：", text=info["label"])
            if ok and new_lbl.strip() and _OF.rename_outfit(_C.SPRITE_DIR, oid, new_lbl.strip()):
                self.reload_grid()
                if hasattr(self._win, "refresh_pet_page"):
                    self._win.refresh_pet_page()
        elif act_del is not None and chosen == act_del:
            info = _OF.find_outfit(_C.SPRITE_DIR, oid)
            ret = QMessageBox.question(
                self, "删除套装", f"确定删除套装「{info['label']}」吗？将永久移除该套装目录。",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ret == QMessageBox.StandardButton.Yes:
                app = getattr(self._win, "app", None)
                all_pets = list(getattr(app, "pets", None) or ())
                if self._pet is not None and self._pet not in all_pets:
                    all_pets.append(self._pet)
                for p in all_pets:
                    if p is not None and hasattr(p, "current_outfit_id") and p.current_outfit_id() == oid:
                        p.set_outfit(_OF.DEFAULT_OUTFIT_ID)
                if _OF.delete_outfit(_C.SPRITE_DIR, oid):
                    self.reload_grid()
                    if hasattr(self._win, "refresh_pet_page"):
                        self._win.refresh_pet_page()

    def _on_open_dir(self):
        if self._pet is not None and hasattr(self._pet, "open_outfits_dir"):
            self._pet.open_outfits_dir()
            return
        try:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            odir = _OF.outfits_dir_for(_C.SPRITE_DIR)
            os.makedirs(odir, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(odir))
        except Exception:
            pass
