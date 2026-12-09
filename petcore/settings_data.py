# -*- coding: utf-8 -*-
"""settings_data.py — 设置窗口「数据管理」页。

用户诉求（2026-12）：
  「桌宠产生任何数据，我都要掌握它在我磁盘的哪个地方。」

本页只做三件事，**不提供删除/清理**（避免误删）：
  1. 列出所有数据位置（名称 / 完整路径 / 大小）
  2. 每项可「打开」——资源管理器定位到该目录
  3. 「导出诊断信息」——把路径+大小+配置摘要写成 txt

不做的事：
  - 不删任何文件
  - 不自动清理
  - 不搬动 voice-server / sprites（模型和素材是只读资源，不是运行数据）
"""
import os

from petcore import ui_style


def _fmt_size(n):
    """字节数 → 人类可读。负数表示不存在。"""
    if n is None or n < 0:
        return "不存在"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return "%.1f %s" % (n, unit) if unit != "B" else "%d B" % n
        n /= 1024.0
    return "%.1f TB" % n


def _dir_size(path):
    """目录总大小（递归，使用 os.scandir 免额外 stat 系统调用）。不存在返回 -1。"""
    if not path:
        return -1
    if os.path.isfile(path):
        try:
            return os.path.getsize(path)
        except OSError:
            return -1
    if not os.path.isdir(path):
        return -1
    total = 0
    stack = [path]
    try:
        while stack:
            cur = stack.pop()
            try:
                with os.scandir(cur) as it:
                    for entry in it:
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                stack.append(entry.path)
                            else:
                                total += entry.stat(follow_symlinks=False).st_size
                        except OSError:
                            pass
            except OSError:
                pass
    except OSError:
        return -1
    return total


class DataSettingsPage:

    # ---- 数据项定义：(键, 显示名, 取路径的函数, 说明) ----
    # 路径都从 consts 现取，不写死盘符，换机器/换盘也能对。
    @staticmethod
    def _data_rows():
        from petcore import consts as C
        return [
            ("data_root", "数据根目录", lambda: C.DATA_DIR,
             "所有运行数据都在这里"),
            ("chat", "聊天记录", lambda: C.DATA_CHAT_DIR,
             "对话内容与聊天图片"),
            ("memory", "长期记忆", lambda: C.DATA_MEMORY_DIR,
             "它记住的关于你的事"),
            ("logs", "日志", lambda: C.DATA_LOGS_DIR,
             "运行日志与诊断信息"),
            ("persona", "台词池", lambda: C.DATA_PERSONA_DIR,
             "按人设生成的台词缓存"),
            ("ocr", "本地取字", lambda: C.DATA_OCR_DIR,
             "取字配置与日志"),
            ("state", "运行状态", lambda: C.DATA_STATE_DIR,
             "关心/灵动岛/看屏等状态"),
            ("vision", "看屏缓存", lambda: C.DATA_VISION_DIR,
             "看屏截图与描述缓存"),
            ("voice_cache", "语音缓存", lambda: os.path.join(C.DATA_VOICE_DIR, "cache"),
             "合成出的语音文件"),
            ("voice_cover", "翻唱产物", lambda: C.DATA_VOICE_COVER_DIR,
             "翻唱中间产物与成品"),
        ]

    @staticmethod
    def _resource_rows():
        """只读资源：模型、引擎、素材。不提供打开之外的任何操作。

        用 BUNDLE_DIR 而不是 APP_DIR：模型和素材属于「随程序走的资源」，
        测试隔离时 APP_DIR 指向临时目录，但资源仍在正式目录。
        """
        from petcore import consts as C
        root = getattr(C, "BUNDLE_DIR", None) or C.APP_DIR
        vs = os.path.join(root, "voice-server")
        return [
            ("vs_root", "语音服务目录", lambda: vs,
             "语音模型与推理环境"),
            ("vs_models", "模型", lambda: os.path.join(vs, "models"),
             "RVC 模型、UVR 分离模型"),
            ("vs_refs", "参考音频", lambda: os.path.join(vs, "refs"),
             "音色参考、情绪参考、训练数据"),
            ("vs_engines", "引擎环境", lambda: os.path.join(vs, "engines"),
             "rvc / sovits / voxcpm 三套独立环境"),
            ("vs_work", "训练素材", lambda: os.path.join(vs, "work"),
             "训练与翻唱素材"),
            ("sprites", "精灵素材", lambda: os.path.join(root, "sprites"),
             "桌宠动画帧图片"),
        ]

    # ---- 页面构建 ----

    def _build_data_page(self, lay):
        """数据管理页：只展示路径与大小，不提供删除。"""
        self._title(lay, "数据管理",
                    "桌宠产生的所有数据都在这里。每项都可直接打开所在目录。")

        # 统计缓存：{key: (path, size)}
        self._data_size_cache = {}

        # ① 运行数据（可变）
        c_data = self._card(lay)
        self._data_section(c_data, "数据目录", self._data_rows())
        # ② 只读资源（模型/素材）
        c_res = self._card(lay)
        self._data_section(c_res, "语音资源与素材（请勿删除）", self._resource_rows())
        # ③ 主配置与操作
        c_cfg = self._card(lay, "配置文件与维护")
        self._data_config_row(c_cfg)

        c_cfg.addSpacing(4)
        # ④ 底部操作行
        row = self._settings_runtime['QHBoxLayout']()
        row.setSpacing(8)
        self._data_total_lab = self._settings_runtime['QLabel']("")
        self._data_total_lab.setWordWrap(True)
        self._data_total_lab.setStyleSheet(ui_style.HINT)
        row.addWidget(self._data_total_lab, 1)

        b_open = self._settings_runtime['QPushButton']("打开数据根目录")
        b_open.setProperty("btnRole", "primary")
        b_open.setToolTip("在资源管理器里打开 data 目录")
        b_open.clicked.connect(self._data_open_root)
        row.addWidget(b_open)

        b_refresh = self._settings_runtime['QPushButton']("刷新大小")
        b_refresh.setToolTip("重新统计各目录占用（目录内容变了之后用）")
        b_refresh.clicked.connect(self._data_refresh_sizes)
        row.addWidget(b_refresh)

        b_diag = self._settings_runtime['QPushButton']("导出诊断信息")
        b_diag.setToolTip("把路径、大小与配置摘要写成 txt，排查问题时发给开发者")
        b_diag.clicked.connect(self._data_export_diag)
        row.addWidget(b_diag)
        c_cfg.addLayout(row)

        self._data_result_lab = self._sub_hint("")
        c_cfg.addWidget(self._data_result_lab)
        lay.addStretch(1)

        # 首次进页就统计一遍
        self._data_refresh_sizes()

    def _data_section(self, lay, title, rows):
        """一段数据列表：小标题 + 每行（名称 / 大小 / 路径 / 打开）。"""
        R = self._settings_runtime
        head = R['QLabel'](title)
        head.setStyleSheet(ui_style.NOTE)
        lay.addWidget(head)

        self._data_rows_widgets = getattr(self, "_data_rows_widgets", {})
        for key, name, path_fn, desc in rows:
            box = R['QWidget']()
            v = R['QVBoxLayout'](box)
            v.setContentsMargins(0, 2, 0, 2)
            v.setSpacing(1)

            # 第一行：名称 + 大小 + 打开按钮
            r1 = R['QHBoxLayout']()
            r1.setSpacing(8)
            lab_name = R['QLabel'](name)
            r1.addWidget(lab_name)
            lab_size = R['QLabel']("统计中…")
            lab_size.setStyleSheet(ui_style.HINT)
            lab_size.setMinimumWidth(90)
            r1.addWidget(lab_size)
            r1.addStretch(1)
            btn = R['QPushButton']("打开")
            btn.setFixedWidth(64)
            btn.setToolTip("在资源管理器里打开这个目录")
            btn.clicked.connect(lambda _=False, f=path_fn: self._data_open_dir(f))
            r1.addWidget(btn)
            v.addLayout(r1)

            # 第二行：完整路径（可选，等宽小字，便于复制）
            lab_path = R['QLabel']("")
            lab_path.setStyleSheet(ui_style.HINT)
            lab_path.setWordWrap(True)
            lab_path.setTextInteractionFlags(
                self._settings_runtime['Qt'].TextInteractionFlag.TextSelectableByMouse)
            v.addWidget(lab_path)

            # 第三行：说明
            if desc:
                lab_desc = R['QLabel'](desc)
                lab_desc.setStyleSheet(ui_style.HINT_TIGHT)
                v.addWidget(lab_desc)

            self._data_rows_widgets[key] = (lab_size, lab_path, path_fn)
            lay.addWidget(box)

    def _data_config_row(self, lay):
        """主配置单独一行（它是文件不是目录）。"""
        from petcore import consts as C
        R = self._settings_runtime
        head = R['QLabel']("配置")
        head.setStyleSheet(ui_style.NOTE)
        lay.addWidget(head)

        box = R['QWidget']()
        v = R['QVBoxLayout'](box)
        v.setContentsMargins(0, 2, 0, 2)
        v.setSpacing(1)

        r1 = R['QHBoxLayout']()
        r1.setSpacing(8)
        r1.addWidget(R['QLabel']("主配置"))
        self._data_cfg_size = R['QLabel']("统计中…")
        self._data_cfg_size.setStyleSheet(ui_style.HINT)
        self._data_cfg_size.setMinimumWidth(90)
        r1.addWidget(self._data_cfg_size)
        r1.addStretch(1)
        btn = R['QPushButton']("打开")
        btn.setFixedWidth(64)
        btn.setToolTip("在资源管理器里定位 config.json")
        btn.clicked.connect(self._data_open_config)
        r1.addWidget(btn)
        v.addLayout(r1)

        lab_path = R['QLabel'](C.CONFIG_PATH)
        lab_path.setStyleSheet(ui_style.HINT)
        lab_path.setWordWrap(True)
        lab_path.setTextInteractionFlags(
            self._settings_runtime['Qt'].TextInteractionFlag.TextSelectableByMouse)
        v.addWidget(lab_path)

        lab_desc = R['QLabel']("留在项目根：程序启动时必须先知道数据放在哪")
        lab_desc.setStyleSheet(ui_style.HINT_TIGHT)
        v.addWidget(lab_desc)

        lay.addWidget(box)

    # ---- 操作 ----

    def _data_open_dir(self, path_fn):
        """在资源管理器里打开目录（文件则定位到它）。"""
        try:
            p = path_fn() if callable(path_fn) else str(path_fn or "")
        except Exception as ex:
            self._data_say("取路径失败：%s" % ex)
            return
        if not p:
            self._data_say("这个位置还没生成（用一次相关功能后就会出现）。")
            return
        try:
            if os.path.isfile(p):
                self._data_reveal_file(p)
                return
            if not os.path.isdir(p):
                # 目录还不存在：帮它建出来再打开，避免用户以为坏了
                try:
                    os.makedirs(p, exist_ok=True)
                except OSError as ex:
                    self._data_say("目录还不存在，也无法创建：%s" % ex)
                    return
            self._data_open_native(p)
        except Exception as ex:
            self._data_say("打开失败：%s: %s" % (type(ex).__name__, ex))

    def _data_reveal_file(self, file_path):
        """在资源管理器里选中某个文件。"""
        try:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(
                QUrl.fromLocalFile(os.path.dirname(os.path.abspath(file_path))))
        except Exception:
            self._data_open_native(os.path.dirname(os.path.abspath(file_path)))

    def _data_open_native(self, path):
        """用系统默认方式打开一个目录。"""
        try:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            ok = QDesktopServices.openUrl(QUrl.fromLocalFile(path))
            if not ok:
                self._data_say("系统没能打开这个目录：%s" % path)
        except Exception as ex:
            self._data_say("打开失败：%s" % ex)

    def _data_open_root(self):
        from petcore import consts as C
        self._data_open_dir(lambda: C.DATA_DIR)

    def _data_open_config(self):
        from petcore import consts as C
        self._data_open_dir(lambda: C.CONFIG_PATH)

    def _data_say(self, text):
        """页面底部的结果提示。"""
        try:
            self._data_result_lab.setText(text or "")
        except Exception:
            pass

    # ---- 统计 ----

    def _data_refresh_sizes(self):
        """后台线程异步统计所有目录大小，切到数据管理页秒开不卡顿。"""
        items = []
        for key, (lab_size, lab_path, path_fn) in getattr(
                self, "_data_rows_widgets", {}).items():
            try:
                p = path_fn()
            except Exception:
                p = ""
            lab_path.setText(p or "（未配置）")
            lab_size.setText("统计中…")
            items.append((key, p))
        try:
            self._data_total_lab.setText("正在后台统计目录大小…")
        except Exception:
            pass

        self._data_scan_seq = getattr(self, "_data_scan_seq", 0) + 1
        seq = self._data_scan_seq

        def _compute():
            from petcore import consts as C
            results = {}
            for key, p in items:
                results[key] = (p, _dir_size(p) if p else -1)
            try:
                cfg_size = os.path.getsize(C.CONFIG_PATH)
            except OSError:
                cfg_size = -1
            return results, cfg_size

        try:
            from PySide6.QtCore import QObject, QThread, Signal
            if not isinstance(self, QObject):
                raise TypeError("non-QObject")
        except Exception:
            results, cfg_size = _compute()
            self._apply_data_sizes(seq, results, cfg_size)
            return

        class _DataSizeWorker(QThread):
            done = Signal(int, object, int)

            def run(self):
                try:
                    res, csz = _compute()
                    self.done.emit(seq, res, int(csz))
                except Exception:
                    self.done.emit(seq, {}, -1)

        workers = getattr(self, "_data_scan_workers", None)
        if workers is None:
            workers = []
            self._data_scan_workers = workers
        w = _DataSizeWorker(self)
        workers.append(w)

        def _cleanup(worker=w):
            try:
                if worker in workers:
                    workers.remove(worker)
                worker.deleteLater()
            except Exception:
                pass

        w.done.connect(self._apply_data_sizes)
        w.finished.connect(_cleanup)
        w.start()

    def _apply_data_sizes(self, seq, results, cfg_size):
        """把后台统计结果回填到界面（过期的扫描结果自动丢弃）。"""
        if seq != getattr(self, "_data_scan_seq", 0):
            return
        try:
            total_data = 0
            total_res = 0
            for key, (lab_size, lab_path, _fn) in getattr(
                    self, "_data_rows_widgets", {}).items():
                p, size = results.get(key, ("", -1))
                lab_size.setText(_fmt_size(size))
                lab_path.setText(p or "（未配置）")
                self._data_size_cache[key] = (p, size)
                if size > 0:
                    if key in ("vs_root", "sprites"):
                        total_res += size
                    elif key != "data_root" and not key.startswith("vs_"):
                        total_data += size

            try:
                self._data_cfg_size.setText(_fmt_size(cfg_size))
            except Exception:
                pass

            root_size = (results.get("data_root") or ("", -1))[1]
            if root_size < 0:
                root_size = total_data
            self._data_total_lab.setText(
                "总计：数据 %s · 语音资源与素材 %s · 主配置 %s"
                % (_fmt_size(root_size), _fmt_size(total_res), _fmt_size(cfg_size)))
            self._data_say("")
        except Exception as ex:
            self._data_say("统计失败：%s: %s" % (type(ex).__name__, ex))

    # ---- 导出诊断 ----

    def _data_export_diag(self):
        """把路径、大小与配置摘要写成 txt，方便排查。"""
        try:
            import datetime
            from petcore import consts as C
            lines = []
            lines.append("大肥鱼桌宠 · 诊断信息")
            lines.append("生成时间: %s"
                         % datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            lines.append("程序目录: %s" % C.APP_DIR)
            lines.append("")

            lines.append("[数据目录]")
            for key, name, path_fn, _desc in self._data_rows():
                try:
                    p = path_fn()
                except Exception:
                    p = ""
                lines.append("  %-12s %-10s %s"
                             % (name, _fmt_size(_dir_size(p) if p else -1), p))
            lines.append("")

            lines.append("[语音资源与素材]")
            for key, name, path_fn, _desc in self._resource_rows():
                try:
                    p = path_fn()
                except Exception:
                    p = ""
                lines.append("  %-12s %-10s %s"
                             % (name, _fmt_size(_dir_size(p) if p else -1), p))
            lines.append("")

            lines.append("[配置]")
            try:
                lines.append("  config.json  %s  %s"
                             % (_fmt_size(os.path.getsize(C.CONFIG_PATH)),
                                C.CONFIG_PATH))
            except OSError:
                lines.append("  config.json  不存在")
            lines.append("")

            # 配置摘要（只写非敏感项，Key 一律不写）
            lines.append("[配置摘要]")
            try:
                cfg = self.app.cfg
                v = cfg.get("voice") or {}
                lines.append("  语音引擎: %s" % v.get("engine"))
                lines.append("  语音开关: %s" % v.get("enabled"))
                lines.append("  音色模型: %s" % os.path.basename(
                    v.get("sovits_path") or ""))
                lines.append("  GPT 模型: %s" % os.path.basename(
                    v.get("gpt_path") or ""))
                lines.append("  聊天回复形式: %s"
                             % ("语音" if v.get("chat_voice_reply") else "文字"))
                feats = cfg.get("features") or {}
                on = [k for k, val in feats.items() if val]
                lines.append("  已开功能: %s" % (", ".join(sorted(on)) or "无"))
                lines.append("  宠物数: %d" % len(cfg.get("pets") or []))
            except Exception as ex:
                lines.append("  （读取配置摘要失败: %s）" % ex)
            lines.append("")

            # 写到 data\logs
            try:
                os.makedirs(C.DATA_LOGS_DIR, exist_ok=True)
                stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                out = os.path.join(C.DATA_LOGS_DIR, "diagnostic_%s.txt" % stamp)
                with open(out, "w", encoding="utf-8") as f:
                    f.write("\n".join(lines))
                self._data_say("已导出：%s" % out)
            except OSError as ex:
                self._data_say("写入失败：%s" % ex)
        except Exception as ex:
            self._data_say("导出失败：%s: %s" % (type(ex).__name__, ex))
