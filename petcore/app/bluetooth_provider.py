"""Windows蓝牙系统读取Provider；不扫描、不配对、不建立GATT连接。

WinRT确认连接 -> PnP地址归属电量 -> ContainerId归属电量。
固定脚本共用一次隐藏进程，避免把三个来源做成重复查询。
"""
import base64
import json
import os
import subprocess
import threading
from petcore.timeouts import BLUETOOTH_QUERY
from petcore.timeouts import PROC_SHORT


class WindowsBluetoothProvider:
    def __init__(self, script, parser, timeout=BLUETOOTH_QUERY):
        self.script = script
        self.parser = parser
        self.timeout = timeout
        self._lock = threading.Lock()
        self._generation = 0
        self._closed = False
        self._process = None

    def request_token(self):
        with self._lock:
            return self._generation

    def read(self, *, token=None):
        """限时读取；错误不透传设备标识或系统输出，取消结果不回填。"""
        process = None
        snapshot, message = None, "读取失败，请重试"
        with self._lock:
            generation = self._generation if token is None else token
            if self._closed or generation != self._generation:
                return None, "已暂停读取"
        try:
            encoded = base64.b64encode(self.script.encode("utf-16-le")).decode("ascii")
            executable = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                                      "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
            with self._lock:
                if self._closed or generation != self._generation:
                    return None, "已暂停读取"
                process = subprocess.Popen(
                    [executable, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    creationflags=subprocess.CREATE_NO_WINDOW)
                self._process = process
            stdout, _stderr = process.communicate(timeout=self.timeout)
            if process.returncode == 0 and len(stdout) <= 256 * 1024:
                snapshot = self.parser(json.loads(stdout.decode("utf-8-sig")))
                message = ""
        except subprocess.TimeoutExpired:
            message = "读取超时，请重试"
        except Exception:
            pass
        finally:
            if process is not None:
                try:
                    if process.poll() is None:
                        process.kill()
                    process.communicate(timeout=PROC_SHORT)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            with self._lock:
                if self._process is process:
                    self._process = None
                if self._closed or generation != self._generation:
                    snapshot, message = None, "已暂停读取"
        return snapshot, message

    def pause(self):
        """只终止本Provider拥有的在途进程；不影响用户或其他服务。"""
        with self._lock:
            self._generation += 1
            if self._process is not None and self._process.poll() is None:
                try:
                    self._process.kill()
                except OSError:
                    pass

    def close(self):
        with self._lock:
            self._closed = True
        self.pause()
