"""管理独立 Tkinter 取字服务；不导入看屏 OCR，不复用其运行环境。"""
import json
import os
import subprocess
import threading

from PySide6.QtCore import QObject, QTimer, Signal
from petcore.ocr_hotkey import DEFAULT_HOTKEY, EXIT_HOTKEY, normalize_hotkey
PROTOCOL_PREFIX = "DFY_OCR:"
LEGACY_SCRIPT = r"E:\_Data\Tools\ocr-tool\ocr_translate.py"
LEGACY_CONFIG = r"E:\_Data\Tools\ocr-tool\config.json"


class OcrService(QObject):
    status_changed = Signal(str)
    hotkey_result = Signal(bool, str, str)
    _message = Signal(object)
    _ended = Signal(object)

    def __init__(self, app_dir, bundle_dir, parent=None, test_mode=False):
        super().__init__(parent)
        self.app_dir = os.path.abspath(app_dir)
        self.bundle_dir = os.path.abspath(bundle_dir)
        self.data_dir = os.path.join(self.app_dir, "ocr_data")
        self.config_path = os.path.join(self.data_dir, "config.json")
        self.test_mode = test_mode or os.environ.get("DFY_TEST_MODE") == "1"
        self.process = None
        self.status = "未启动"
        self.ready = False
        self._pending_hotkey = None
        self._request_serial = 0
        self._start_capture = False
        self._message.connect(self._on_message)
        self._ended.connect(self._on_ended)
        self._request_timer = QTimer(self)
        self._request_timer.setSingleShot(True)
        self._request_timer.timeout.connect(self._hotkey_timeout)

    def config(self):
        cfg = {"auto_copy": True, "hotkey": DEFAULT_HOTKEY}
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

    def _set_status(self, text):
        self.status = text
        self.status_changed.emit(text)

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
        tmp = self.config_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.config_path)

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
        if self.test_mode:
            self._set_status("测试模式：不启动取字服务")
            return False
        if self.process is not None and self.process.poll() is None:
            if capture:
                if self.ready:
                    self._send({"action": "capture"})
                else:
                    self._start_capture = True
            return True
        try:
            if self.legacy_running():
                self._set_status("原 F2 工具仍在运行；暂不重复启动")
                return False
            exe = os.path.join(self.bundle_dir, ".ocr-venv", "Scripts", "python.exe")
            script = os.path.join(self.bundle_dir, "tools", "ocr_translate.py")
            if not os.path.isfile(exe) or not os.path.isfile(script):
                self._set_status("独立取字运行环境尚未准备好")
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
            self._set_status("取字服务启动中")
            threading.Thread(target=self._read_output, args=(proc,), daemon=True).start()
            return True
        except Exception as ex:
            self._set_status("取字服务启动失败：%s" % type(ex).__name__)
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
        except (OSError, ValueError):
            return False

    def set_hotkey(self, value):
        try:
            key = normalize_hotkey(value)
        except ValueError as ex:
            self.hotkey_result.emit(False, self.config()["hotkey"], str(ex))
            return False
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
            self.ready = True
            self._set_status("取字就绪：%s" % msg.get("hotkey", DEFAULT_HOTKEY).upper())
            if self._pending_hotkey is not None:
                self._send({"action": "hotkey", "value": self._pending_hotkey,
                            "request_id": self._request_serial})
            if self._start_capture:
                self._start_capture = False
                self._send({"action": "capture"})
        elif msg.get("event") == "hotkey":
            if (self._pending_hotkey is None
                    or msg.get("request_id") != self._request_serial):
                return
            self._pending_hotkey = None
            self._request_timer.stop()
            ok = bool(msg.get("ok"))
            key = msg.get("hotkey", self.config()["hotkey"])
            text = msg.get("error") or ("已保存：%s" % key.upper())
            self.hotkey_result.emit(ok, key, text)
        elif msg.get("event") == "error":
            self._set_status(msg.get("error") or "取字服务异常")

    def _hotkey_timeout(self):
        if self._pending_hotkey is not None:
            self._pending_hotkey = None
            self.hotkey_result.emit(False, self.config()["hotkey"], "快捷键更换超时，请检查取字服务状态")

    def _on_ended(self, proc):
        if proc is not self.process:
            return
        self.ready = False
        self._hotkey_timeout()
        self._set_status("取字服务已退出，可从本地取字入口重新启动")

    def stop(self):
        proc = self.process
        self.process = None
        self.ready = False
        self._start_capture = False
        self._request_timer.stop()
        self._pending_hotkey = None
        if proc is None:
            return
        # 只结束本管理器创建的服务，不枚举或结束其他 Python 进程。
        try:
            if proc.stdin:
                proc.stdin.close()
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2)
        except OSError:
            pass
