"""管理独立 Tkinter 取字服务；不导入看屏 OCR，不复用其运行环境。"""
import json
import logging
import os
import shutil
import subprocess
import threading

from PySide6.QtCore import QObject, QTimer, Signal
from petcore import json_store
from petcore.consts import log
from petcore.vision.ocr_hotkey import DEFAULT_HOTKEY, normalize_hotkey
from petcore.timeouts import PROC_SHORT
PROTOCOL_PREFIX = "DFY_OCR:"
LEGACY_SCRIPT = r"E:\_Data\Tools\ocr-tool\ocr_translate.py"
LEGACY_CONFIG = r"E:\_Data\Tools\ocr-tool\config.json"

# 自动重启策略：开关开着就该一直可用，崩了自己拉起来。
# 连续崩溃要退避（否则把 CPU 打满、日志刷爆）：2→4→8→16→32 秒。
RESTART_BASE_SEC = 2
MAX_AUTO_RESTARTS = 5


class OcrService(QObject):
    status_changed = Signal(str)
    hotkey_result = Signal(bool, str, str)
    _message = Signal(object)
    _ended = Signal(object)

    def __init__(self, app_dir, bundle_dir, parent=None, test_mode=False):
        super().__init__(parent)
        self.app_dir = os.path.abspath(app_dir)
        self.bundle_dir = os.path.abspath(bundle_dir)
        # 配置与日志统一放 data\ocr\（与 chat/memory/state 等同级）。
        # 旧版放在 APP_DIR\ocr_data，下面 _migrate_legacy_dir() 会搬过来。
        self.data_dir = os.path.join(self.app_dir, "data", "ocr")
        self._migrate_legacy_dir()
        self.config_path = os.path.join(self.data_dir, "config.json")
        # 独立保存，原 Tkinter 结果窗口不会覆盖启用状态。
        self.enabled_path = os.path.join(self.data_dir, "service.json")
        self.enabled = self._load_enabled()
        self.test_mode = test_mode or os.environ.get("DFY_TEST_MODE") == "1"
        self.process = None
        self.status = "未启动" if self.enabled else "本地取字已关闭；快捷键未注册。"
        self.ready = False
        self.phase = "idle"
        self.busy = False
        self.retryable = False
        self._pending_hotkey = None
        self._request_serial = 0
        self._start_capture = False
        self._message.connect(self._on_message)
        self._ended.connect(self._on_ended)
        self._request_timer = QTimer(self)
        self._request_timer.setSingleShot(True)
        self._request_timer.timeout.connect(self._hotkey_timeout)
        self._startup_timer = QTimer(self)
        self._startup_timer.setSingleShot(True)
        self._startup_timer.timeout.connect(self._startup_timeout)
        self._capture_timer = QTimer(self)
        self._capture_timer.setSingleShot(True)
        self._capture_timer.timeout.connect(self._capture_timeout)
        # 自动重启（意外退出时拉起；stop() 会停掉它）
        self._stopping = False
        self._auto_restarts = 0
        self._restart_timer = QTimer(self)
        self._restart_timer.setSingleShot(True)
        self._restart_timer.timeout.connect(self._do_auto_restart)
        # QQ 风格原图划词浮层运行态
        self._selector = None
        self._overlay = None
        self._empty_toast = None
        self._capture_seq = 0
        self._pending_crop = None
        self._pending_anchor = None
        self._pending_screen_geo = None

    def _migrate_legacy_dir(self):
        """把旧版 APP_DIR\\ocr_data 里的文件搬到 data\\ocr\\。

        只搬不删：搬完留一份原文件在旧目录，用户想回退随时能拿。
        每个文件独立 try，一个失败不影响其他（比如日志被占用写不进去）。
        """
        legacy = os.path.join(self.app_dir, "ocr_data")
        if os.path.abspath(legacy) == os.path.abspath(self.data_dir):
            return
        if not os.path.isdir(legacy):
            return
        try:
            names = os.listdir(legacy)
        except OSError:
            return
        if not names:
            return
        moved = []
        try:
            os.makedirs(self.data_dir, exist_ok=True)
        except OSError:
            return
        for name in names:
            src = os.path.join(legacy, name)
            dst = os.path.join(self.data_dir, name)
            if not os.path.isfile(src) or os.path.exists(dst):
                continue        # 目录/已存在的不动，避免覆盖新数据
            try:
                shutil.copy2(src, dst)
                moved.append(name)
            except OSError:
                continue
        if moved:
            try:
                log("[取字] 已把旧目录 ocr_data 的 %d 个文件迁到 data/ocr（原件保留）"
                    % len(moved), logging.INFO)
            except Exception:
                pass

    def config(self):
        cfg = {"auto_copy": True, "hotkey": DEFAULT_HOTKEY, "enabled": self.enabled}
        try:
            with open(self.config_path, encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                if isinstance(raw.get("auto_copy"), bool):
                    cfg["auto_copy"] = raw["auto_copy"]
                cfg["hotkey"] = normalize_hotkey(raw.get("hotkey", DEFAULT_HOTKEY))
        except (OSError, ValueError, TypeError):
            pass
        return cfg

    def _load_enabled(self):
        try:
            with open(self.enabled_path, encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict) and isinstance(raw.get("enabled"), bool):
                return raw["enabled"]
        except (OSError, ValueError, TypeError):
            pass
        return True  # 兼容原桌宠启动时自动启动取字的行为。

    def _save_enabled(self, enabled):
        os.makedirs(self.data_dir, exist_ok=True)
        json_store.save(self.enabled_path, {"enabled": enabled})

    def set_enabled(self, enabled):
        enabled = bool(enabled)
        try:
            self._save_enabled(enabled)
        except (OSError, ValueError, TypeError):
            self._set_status("启用状态保存失败；原开关状态保持，请重试。")
            return False
        self.enabled = enabled
        if enabled:
            self.start()
        else:
            pending = self._pending_hotkey is not None
            self.stop()
            self._set_phase("idle", "本地取字已关闭；快捷键已释放。")
            if pending:
                self.hotkey_result.emit(False, self.config()["hotkey"], "已关闭取字；快捷键更换已取消。")
        return True

    def _set_status(self, text):
        self.status = text
        self.status_changed.emit(text)

    def _set_phase(self, phase, text, *, retryable=False):
        self.phase = phase
        self.busy = phase in ("starting", "pending", "selecting", "capturing",
                              "engine", "recognizing", "result", "empty")
        self.retryable = retryable
        self._set_status(text)

    def _capture(self):
        if self.busy:
            return False
        return self._begin_qt_capture()

    def _begin_qt_capture(self):
        """启动高 DPI 冻结屏 PySide6 框选，选完交由 .ocr-venv 后端识别后弹出 QQ 风格原图取字浮层。"""
        if self.test_mode or (self.busy and self.phase != "result"):
            return False
        if not self.ready or self.process is None or self.process.poll() is not None:
            self._set_phase("error", "取字服务未就绪；请稍后重试。", retryable=True)
            return False
        try:
            from PySide6.QtCore import Qt
            from PySide6.QtGui import QCursor
            from PySide6.QtWidgets import QApplication
            from petcore.vision.ocr_overlay import OcrRegionSelector
            if self._overlay is not None:
                try:
                    self._overlay.close()
                except Exception:
                    pass
                self._overlay = None
            cursor = QCursor.pos()
            scr = QApplication.screenAt(cursor) or QApplication.primaryScreen()
            if scr is None:
                return False
            raw_pix = scr.grabWindow(0)
            if raw_pix.isNull():
                return False
            geo = scr.geometry()
            disp_pix = raw_pix.scaled(
                geo.size(),
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            ) if raw_pix.size() != geo.size() else raw_pix
            self._raw_screen_pix = raw_pix
            self._raw_screen_geo = geo
            sel = OcrRegionSelector(disp_pix, geo)
            sel.selected.connect(self._on_qt_region_selected)
            sel.cancelled.connect(self._on_qt_region_cancelled)
            self._selector = sel
            self._set_phase("selecting", "正在框选；拖动选择要提取文字的区域，Esc / 右键取消。")
            sel.show()
            sel.activateWindow()
            sel.raise_()
            return True
        except Exception:
            self._set_phase("error", "框选界面打开失败；可重新框选取字。", retryable=True)
            return False

    def _on_qt_region_cancelled(self):
        self._selector = None
        self._raw_screen_pix = None
        self._set_phase("cancelled", "已取消取字；可再次框选。")

    def _on_qt_region_selected(self, rect):
        self._selector = None
        raw_pix = getattr(self, "_raw_screen_pix", None)
        geo = getattr(self, "_raw_screen_geo", None)
        self._raw_screen_pix = None
        if raw_pix is None or geo is None or raw_pix.isNull():
            self._set_phase("error", "截图失败；可重新框选取字。", retryable=True)
            return
        sx = raw_pix.width() / float(max(1, geo.width()))
        sy = raw_pix.height() / float(max(1, geo.height()))
        from PySide6.QtCore import QRect
        phys = QRect(
            max(0, int(round(rect.left() * sx))),
            max(0, int(round(rect.top() * sy))),
            max(1, int(round(rect.width() * sx))),
            max(1, int(round(rect.height() * sy))),
        ).intersected(raw_pix.rect())
        crop = raw_pix.copy(phys)
        if crop.isNull():
            self._set_phase("error", "选区裁剪失败；可重新框选取字。", retryable=True)
            return
        os.makedirs(self.data_dir, exist_ok=True)
        tmp_path = os.path.join(self.data_dir, "_tmp_capture.png")
        crop.save(tmp_path, "PNG")
        self._capture_seq += 1
        self._pending_crop = crop
        self._pending_anchor = QRect(geo.left() + rect.left(), geo.top() + rect.top(), rect.width(), rect.height())
        self._pending_screen_geo = geo
        self._set_phase("recognizing", "正在识别选区文字…")
        if not self._send({"action": "recognize", "image_path": tmp_path, "request_id": self._capture_seq}):
            self._set_phase("error", "取字命令未送达；请再次取字重试。", retryable=True)
            return
        self._capture_timer.start(15000)

    def _save_auto_copy(self, enabled: bool):
        try:
            self.prepare_config()
            cfg = self.config()
            json_store.save(self.config_path, {"auto_copy": bool(enabled), "hotkey": cfg["hotkey"]})
        except Exception:
            pass

    def _show_ocr_overlay(self, items: list, text: str):
        from PySide6.QtWidgets import QApplication
        from petcore.vision.ocr_overlay import OcrResultOverlay, show_ocr_empty_toast
        crop = self._pending_crop
        anchor = self._pending_anchor
        sgeo = self._pending_screen_geo
        self._pending_crop = None
        if not items or crop is None or crop.isNull():
            self._set_phase("empty", "未识别到文字；可换个区域再次取字。")
            if self.config().get("auto_copy", True):
                QApplication.clipboard().setText("")
            self._empty_toast = show_ocr_empty_toast(anchor, sgeo)
            QTimer.singleShot(1650, lambda: (
                self._set_phase("empty_closed", "未识别到文字；可换个区域再次取字。")
                if self.phase == "empty" else None
            ))
            return
        cfg = self.config()
        ov = OcrResultOverlay(
            crop, items, text,
            auto_copy=bool(cfg.get("auto_copy", True)),
            anchor_rect=anchor, screen_geo=sgeo,
        )
        ov.auto_copy_toggled.connect(self._save_auto_copy)
        ov.closed_signal.connect(self._on_overlay_closed)
        ov.recapture_requested.connect(lambda: QTimer.singleShot(80, self._begin_qt_capture))
        self._overlay = ov
        self._set_phase("result", "识别完成；可在原图上划选或一键复制。")
        ov.show()
        ov.activateWindow()
        ov.raise_()

    def _on_overlay_closed(self):
        self._overlay = None
        if self.phase == "result":
            self._set_phase("closed", "取字窗口已关闭；可再次框选。")

    def _capture_timeout(self):
        if self.phase == "pending":
            self._set_phase("error", "框选未响应；请用 Ctrl+F2 退出取字后重试。")

    def _startup_timeout(self):
        if not self.ready:
            self.stop()
            self._set_phase("error", "取字服务启动超时；可重新启动取字。", retryable=True)

    def prepare_config(self, legacy_config=None):
        """首次复制白名单配置；已有设置不覆盖，测试不得默认读真实旧配置。"""
        if os.path.isfile(self.config_path):
            return
        cfg = {"auto_copy": True, "hotkey": DEFAULT_HOTKEY}
        source = legacy_config or (None if self.test_mode else LEGACY_CONFIG)
        if source:
            try:
                with open(source, encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict) and isinstance(raw.get("auto_copy"), bool):
                    cfg["auto_copy"] = raw["auto_copy"]
            except (OSError, ValueError):
                pass
        os.makedirs(self.data_dir, exist_ok=True)
        json_store.save(self.config_path, cfg)

    def legacy_running(self):
        if self.test_mode:
            return False
        import psutil
        expected = os.path.normcase(os.path.abspath(LEGACY_SCRIPT))
        for proc in psutil.process_iter(["cmdline"]):
            try:
                for arg in proc.info.get("cmdline") or []:
                    if os.path.normcase(os.path.abspath(arg.strip('"'))) == expected:
                        return True
            except (psutil.Error, OSError, ValueError):
                continue
        return False

    def start(self, capture=False):
        # 最前面就解除「正在停止」标记：下面有几个提前 return 分支
        # （开关关闭 / 测试模式），若把清标记放在后面，那些分支会
        # 留下 _stopping=True，导致后续自动重启一直被拦住。
        self._stopping = False
        if not self.enabled:
            self._set_phase("idle", "本地取字已关闭；请先开启“启用本地取字”。")
            return False
        if self.test_mode:
            self._set_phase("idle", "测试模式：不启动取字服务")
            return False
        if self.process is not None and self.process.poll() is None:
            if capture:
                if self.ready:
                    return self._capture()
                else:
                    self._start_capture = True
            return True
        proc = None
        try:
            if self.legacy_running():
                self._set_phase("blocked", "原 F2 工具仍在运行；请先用 Ctrl+F2 退出原工具。")
                return False
            exe = os.path.join(self.bundle_dir, ".ocr-venv", "Scripts", "python.exe")
            script = os.path.join(self.bundle_dir, "tools", "ocr_translate.py")
            if not os.path.isfile(exe) or not os.path.isfile(script):
                self._set_phase("error", "独立取字环境缺失；请检查 .ocr-venv 与 tools/ocr_translate.py。")
                return False
            env = os.environ.copy()
            env["DFY_OCR_DIR"] = self.data_dir
            env["PYTHONIOENCODING"] = "utf-8"
            env.pop("PYTHONHOME", None)
            env.pop("PYTHONPATH", None)
            self.prepare_config()
            self.ready = False
            self._start_capture = capture
            proc = subprocess.Popen(
                [exe, "-u", script, "--managed"], cwd=self.bundle_dir, env=env,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self.process = proc
            self._set_phase("starting", "取字服务启动中…")
            self._startup_timer.start(20000)
            threading.Thread(target=self._read_output, args=(proc,), daemon=True).start()
            return True
        except Exception as ex:
            if proc is not None and self.process is proc:
                self.stop()
            self._start_capture = False
            self._set_phase("error", "取字服务启动失败（%s）；可重新启动取字。" % type(ex).__name__, retryable=True)
            return False

    def _read_output(self, proc):
        try:
            for line in proc.stdout:
                if line.startswith(PROTOCOL_PREFIX):
                    try:
                        payload = json.loads(line[len(PROTOCOL_PREFIX):])
                        self._message.emit((proc, payload))
                    except (ValueError, RuntimeError):
                        continue
            proc.wait()
        finally:
            if proc.stdout:
                proc.stdout.close()
            try:
                self._ended.emit(proc)
            except RuntimeError:
                pass

    def _send(self, message):
        try:
            if self.process is None or self.process.poll() is not None:
                return False
            self.process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
            self.process.stdin.flush()
            return True
        except (OSError, ValueError, AttributeError):
            return False

    def set_hotkey(self, value):
        try:
            key = normalize_hotkey(value)
        except ValueError as ex:
            self.hotkey_result.emit(False, self.config()["hotkey"], str(ex))
            return False
        if not self.enabled:
            # 关闭时只保存，下次开启再注册；不能隐式启动服务。
            try:
                self.prepare_config()
                with open(self.config_path, encoding="utf-8") as f:
                    cfg = json.load(f)
                if not isinstance(cfg, dict):
                    raise ValueError("invalid config")
                cfg["hotkey"] = key
                json_store.save(self.config_path, cfg)
            except (OSError, ValueError, TypeError):
                self.hotkey_result.emit(False, self.config()["hotkey"], "快捷键保存失败；原快捷键保持。")
                return False
            self.hotkey_result.emit(True, key, "已保存：%s；开启本地取字后生效。" % key.upper())
            return True
        if self.test_mode or self._pending_hotkey is not None:
            self.hotkey_result.emit(False, self.config()["hotkey"], "服务不可用或正在更换快捷键")
            return False
        if not self.start():
            self.hotkey_result.emit(False, self.config()["hotkey"], self.status)
            return False
        self._pending_hotkey = key
        self._request_serial += 1
        self._request_timer.start(10000)
        if self.ready and not self._send({"action": "hotkey", "value": key,
                                          "request_id": self._request_serial}):
            self._hotkey_timeout()
            return False
        return True

    def _on_message(self, envelope):
        proc, msg = envelope
        if proc is not self.process or not isinstance(msg, dict):
            return
        if msg.get("event") == "ready":
            if self.ready:
                return
            self.ready = True
            self._startup_timer.stop()
            # 真正就绪才算启动成功：清零自动重启的退避计数
            self._auto_restarts = 0
            self._set_phase("idle", "取字就绪：%s" % self.config()["hotkey"].upper())
            if self._pending_hotkey is not None:
                if not self._send({"action": "hotkey", "value": self._pending_hotkey,
                                   "request_id": self._request_serial}):
                    self._hotkey_timeout()
            if self._start_capture:
                self._start_capture = False
                self._capture()
        elif msg.get("event") == "hotkey":
            if (self._pending_hotkey is None
                    or msg.get("request_id") != self._request_serial):
                return
            self._pending_hotkey = None
            self._request_timer.stop()
            ok = bool(msg.get("ok"))
            key = msg.get("hotkey", self.config()["hotkey"])
            text = msg.get("error") or ("已保存：%s" % key.upper())
            if not self.busy:
                self._set_phase("idle" if ok else "error", text)
            self.hotkey_result.emit(ok, key, text)
        elif msg.get("event") == "trigger_capture":
            self._begin_qt_capture()
        elif msg.get("event") == "ocr_data":
            if msg.get("request_id") != self._capture_seq:
                return
            self._capture_timer.stop()
            self._show_ocr_overlay(msg.get("items") or [], msg.get("text") or "")
        elif msg.get("event") == "pipeline":
            phase = msg.get("phase")
            texts = {
                "selecting": "正在框选；拖动选择区域，Esc 取消。",
                "capturing": "正在获取选区截图…",
                "engine": "正在加载本地识别引擎；首次取字可能稍慢。",
                "recognizing": "正在识别选区文字…",
                "result": "识别完成；请在原结果窗口查看或复制。",
                "empty": "未识别到文字；可换个区域再次取字。",
                "empty_closed": "未识别到文字；可换个区域再次取字。",
                "cancelled": "已取消取字；可再次框选。",
                "closed": "结果窗口已关闭；可再次取字。",
                "busy": "取字窗口仍在使用；请先完成或关闭原窗口。",
            }
            if phase in texts:
                self._capture_timer.stop()
                if phase == "busy":
                    self._set_status(texts[phase])
                else:
                    self._set_phase(phase, texts[phase])
        elif msg.get("event") == "error":
            self._capture_timer.stop()
            code = msg.get("code")
            texts = {
                "capture": "截图失败；可重新框选取字。",
                "engine": "本地识别引擎加载失败；可重试，仍失败请检查独立取字环境。",
                "recognizing": "文字识别失败；可重新框选取字。",
                "clipboard": "文字已识别，但复制失败；请在原结果窗口点击“复制”重试。",
                "empty_clipboard": "未识别到文字，清空剪贴板失败；可换个区域再次取字。",
                "window": "取字窗口打开失败；可重新框选取字。",
                "runtime": "独立取字依赖加载失败；请检查 .ocr-venv 环境后重试。",
                "instance": "已有取字实例在运行；请先用 Ctrl+F2 退出原实例。",
            }
            if code in ("clipboard", "empty_clipboard"):
                self._set_status(texts[code])  # 原结果窗口仍占用取字流程。
            else:
                self._start_capture = False
                self._set_phase("error", texts.get(code, "取字服务异常；可再次取字重试。"),
                                retryable=code not in ("runtime", "instance"))

    def _hotkey_timeout(self):
        if self._pending_hotkey is not None:
            self._pending_hotkey = None
            self._request_timer.stop()
            self.hotkey_result.emit(False, self.config()["hotkey"], "快捷键更换超时，请检查取字服务状态")

    def _on_ended(self, proc):
        if proc is not self.process:
            return
        self.ready = False
        self._startup_timer.stop()
        self._capture_timer.stop()
        self._start_capture = False
        self._hotkey_timeout()
        previous = self.status if self.phase == "error" else ""
        self.process = None
        if proc.stdin:
            try:
                proc.stdin.close()
            except OSError:
                pass
        if proc.returncode == 0 and not previous:
            # Ctrl+F2 仍退出服务，并同步开关；不显示“开启”却没有热键。
            if self.set_enabled(False):
                return
        self._set_phase("error" if previous or proc.returncode else "idle",
                        previous or ("取字服务意外退出；可重新启动取字。" if proc.returncode else
                                     "取字服务已退出；可重新启动取字。"), retryable=True)
        # 意外退出自动拉起：开关开着就该一直可用，不该等用户手动点。
        if self.enabled:
            self._schedule_restart()

    def _schedule_restart(self):
        """安排一次自动重启（指数退避，最多 MAX_AUTO_RESTARTS 次）。

        连续崩溃时不能立刻无限重试（会把 CPU 打满、日志刷爆），
        所以退避：2s → 4s → 8s → 16s → 32s，达到上限后停手并提示。
        """
        if self._stopping or not self.enabled:
            return
        if self._auto_restarts >= MAX_AUTO_RESTARTS:
            self._set_phase(
                "error",
                "取字服务连续 %d 次启动失败，已停止自动重试；"
                "请检查 .ocr-venv 与 tools/ocr_translate.py 后手动重新启动取字。"
                % MAX_AUTO_RESTARTS, retryable=True)
            return
        delay_ms = int(RESTART_BASE_SEC * (2 ** self._auto_restarts) * 1000)
        self._auto_restarts += 1
        self._set_phase("starting",
                        "取字服务意外退出，%d 秒后自动重启（第 %d/%d 次）…"
                        % (delay_ms // 1000, self._auto_restarts, MAX_AUTO_RESTARTS))
        self._restart_timer.start(delay_ms)

    def _do_auto_restart(self):
        """定时器到点：真正拉起子进程。"""
        if self._stopping or not self.enabled:
            return
        if self.process is not None and self.process.poll() is None:
            return          # 已经在跑，不用重复拉起
        self.start()

    def stop(self):
        # 用户/退出主动停止：不再自动重启
        self._stopping = True
        self._restart_timer.stop()
        proc = self.process
        self.process = None
        self.ready = False
        self._start_capture = False
        self._request_timer.stop()
        self._startup_timer.stop()
        self._capture_timer.stop()
        self._pending_hotkey = None
        for attr in ("_selector", "_overlay", "_empty_toast"):
            w = getattr(self, attr, None)
            if w is not None:
                try:
                    w.close()
                except Exception:
                    pass
                setattr(self, attr, None)
        self.phase = "idle"
        self.busy = False
        self.retryable = False
        if proc is None:
            return
        # 只结束本管理器创建的服务，不枚举或结束其他 Python 进程。
        try:
            if proc.stdin:
                proc.stdin.close()
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=PROC_SHORT)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=PROC_SHORT)
        except OSError:
            pass
