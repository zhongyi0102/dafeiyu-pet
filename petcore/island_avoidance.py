"""指定应用避让：只按需检查前台窗口，不引入全进程轮询或额外依赖。

参考岛仔 system.rs / avoidance.rs 的路径匹配与边缘相交设计（MIT）：
https://github.com/Renly1994/xiaotang-daozai/tree/6eb33732f9b2150e02eef1b1f824b0c087a2c5f2/src
实现自行编写；窗口标题不读取、不记录，Win32 失败时恢复普通胶囊。
"""
import ctypes
from ctypes import wintypes
import ntpath
import os


def executable_path(value):
    if not isinstance(value, str) or not value or len(value) > 32767 or "\x00" in value:
        return ""
    value = ntpath.normcase(ntpath.normpath(value.strip()))
    drive, tail = ntpath.splitdrive(value)
    if not drive or not tail.startswith("\\") or not value.endswith(".exe"):
        return ""
    return value


def avoidance_options(value):
    value = value if isinstance(value, dict) else {}
    apps = value.get("apps")
    paths = []
    if isinstance(apps, list):
        for raw in apps[:256]:
            path = executable_path(raw)
            if path and path not in paths:
                paths.append(path)
    return {"enabled": value.get("enabled") is True, "apps": paths[:128]}


def overlaps(first, second):
    """两个同一坐标系的 (x,y,w,h)；仅碰边不算遮挡。"""
    x, y, w, h = first
    a, b, c, d = second
    return (w > 0 and h > 0 and c > 0 and d > 0 and
            max(x, a) < min(x + w, a + c) and max(y, b) < min(y + h, b + d))


def native_target(native_rect, logical_rect, target_rect, ratio):
    """以岛当前 HWND 的物理位置作锚，避免负坐标/混合 DPI 的全局坐标缩放。"""
    nx, ny, _nw, _nh = native_rect
    lx, ly, _lw, _lh = logical_rect
    tx, ty, tw, th = target_rect
    return (nx + round((tx - lx) * ratio), ny + round((ty - ly) * ratio),
            max(1, round(tw * ratio)), max(1, round(th * ratio)))


class WindowsAvoidance:
    def __init__(self):
        self._api = None

    def _load(self):
        if self._api is not None:
            return self._api
        if os.name != "nt" or os.environ.get("DFY_TEST_MODE") == "1":
            return None
        user = ctypes.WinDLL("user32", use_last_error=True)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        user.GetForegroundWindow.argtypes = []
        user.GetForegroundWindow.restype = wintypes.HWND
        user.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user.GetWindowRect.restype = wintypes.BOOL
        user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user.GetWindowThreadProcessId.restype = wintypes.DWORD
        user.IsWindowVisible.argtypes = [wintypes.HWND]
        user.IsWindowVisible.restype = wintypes.BOOL
        user.IsIconic.argtypes = [wintypes.HWND]
        user.IsIconic.restype = wintypes.BOOL
        user.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        user.GetWindowLongW.restype = wintypes.LONG
        callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user.EnumWindows.argtypes = [callback, wintypes.LPARAM]
        user.EnumWindows.restype = wintypes.BOOL
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                                     wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
        dwm = ctypes.WinDLL("dwmapi", use_last_error=True)
        dwm.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD,
                                             ctypes.c_void_p, wintypes.DWORD]
        dwm.DwmGetWindowAttribute.restype = wintypes.LONG
        self._api = (user, kernel, dwm, callback)
        return self._api

    @staticmethod
    def _rect(user, hwnd):
        rect = wintypes.RECT()
        if not user.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
        return (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)

    @staticmethod
    def _pid(user, hwnd):
        pid = wintypes.DWORD()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value

    @staticmethod
    def _path(kernel, pid):
        handle = kernel.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not handle:
            return ""
        try:
            buffer = ctypes.create_unicode_buffer(32768)
            length = wintypes.DWORD(len(buffer))
            if kernel.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(length)):
                return executable_path(buffer.value)
            return ""
        finally:
            kernel.CloseHandle(handle)

    @staticmethod
    def _usable(user, dwm, hwnd):
        if not user.IsWindowVisible(hwnd) or user.IsIconic(hwnd):
            return False
        cloaked = wintypes.DWORD()
        result = dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        return result != 0 or not cloaked.value

    def check(self, island_hwnd, logical_rect, collapsed_rect, ratio, paths):
        """True 遮挡；False 恢复；None 为桌宠自身焦点，保持原状态防抖。"""
        try:
            api = self._load()
            if not api or not paths:
                return False
            user, kernel, dwm, _callback = api
            foreground = user.GetForegroundWindow()
            if not foreground:
                return False
            pid = self._pid(user, foreground)
            if pid == os.getpid():
                return None
            if not pid or not self._usable(user, dwm, foreground):
                return False
            window = self._rect(user, foreground)
            anchor = self._rect(user, island_hwnd)
            if not window or not anchor or not overlaps(window, native_target(anchor, logical_rect, collapsed_rect, ratio)):
                return False
            return self._path(kernel, pid) in paths
        except (OSError, AttributeError, ValueError, TypeError):
            return False

    def running_apps(self):
        """设置中主动点击才枚举可见应用；不读取窗口标题，不显示桌宠自身。"""
        try:
            api = self._load()
            if not api:
                return []
            user, kernel, dwm, callback_type = api
            paths = set()
            seen = set()
            def visit(hwnd, _data):
                if user.GetWindowLongW(hwnd, -20) & 0x80 or not self._usable(user, dwm, hwnd):
                    return True
                pid = self._pid(user, hwnd)
                if pid and pid != os.getpid() and pid not in seen:
                    seen.add(pid)
                    path = self._path(kernel, pid)
                    if path:
                        paths.add(path)
                return True
            callback = callback_type(visit)
            if not user.EnumWindows(callback, 0):
                return []
            return sorted(paths, key=lambda path: (ntpath.basename(path), path))[:128]
        except (OSError, AttributeError, ValueError, TypeError):
            return []
