# -*- coding: utf-8 -*-
"""call_screen.py — 语音通话屏幕感知：隐私黑名单、看屏意图、双视角截图与 30s 视觉记忆。

提供四个独立能力：
1. ``is_private_window(title, proc="")``：拦截密码管理器、网银支付、验证码、隐私窗口。
2. ``is_screen_intent(text)``：识别用户自然语言中“帮我看看屏幕/这个报错”等看屏意图。
3. ``capture_dual_view(out_dir=None, *, allow_in_test_mode=False)``：
   同时截取 (a) 当前前台活动窗口（<=1280px JPEG）与 (b) 光标周围 480x480 高清局部图
   （在光标精确位置绘制柔和珊瑚色圆环）。
4. ``RollingScreenMemory``：30 秒滚动视觉记忆环缓冲区（最多 3 帧，亮度 MAE 去重）。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import io
import logging
import os
import re
import sys
import tempfile
import time
from typing import Any

from PIL import Image, ImageDraw

try:
    import numpy as np
except Exception:  # pragma: no cover - numpy optional
    np = None  # type: ignore[assignment]

log = logging.getLogger(__name__)

# ---- 1. 隐私黑名单 ----

_PRIVATE_PROC_KEYWORDS = (
    "1password",
    "bitwarden",
    "keepass",
    "keepassxc",
    "lastpass",
    "dashlane",
    "enpass",
    "nordpass",
    "roboform",
    "protonpass",
    "vaultwarden",
    "alipay",
)

_PRIVATE_TITLE_KEYWORDS = (
    "1password",
    "bitwarden",
    "keepass",
    "lastpass",
    "dashlane",
    "enpass",
    "nordpass",
    "支付宝",
    "alipay",
    "微信支付",
    "付款",
    "收银台",
    "支付密码",
    "网银",
    "网上银行",
    "手机银行",
    "password",
    "passcode",
    "登录密码",
    "输入密码",
    "修改密码",
    "重置密码",
    "验证码",
    "二次验证",
    "authenticator",
    "私钥",
    "助记词",
    "seed phrase",
    "recovery phrase",
    "incognito",
    "inprivate",
    "无痕浏览",
    "隐私浏览",
)


def is_private_window(title: Any, proc: Any = "") -> bool:
    """判断当前窗口是否涉及密码、支付、网银等敏感隐私内容。"""
    t = str(title or "").strip().lower()
    p = str(proc or "").strip().lower()
    if p and any(k in p for k in _PRIVATE_PROC_KEYWORDS):
        return True
    if t and any(k in t for k in _PRIVATE_TITLE_KEYWORDS):
        return True
    return False


# ---- 2. 自然语言看屏意图识别 ----

_SCREEN_INTENT_PATTERNS = (
    re.compile(
        r"(?:你看(?:看)?这个|帮我看看|帮我看(?:一下|下)|看看这个|瞅(?:一眼|瞅)|"
        r"看(?:一下|下|看)?(?:我(?:的)?)?(?:屏幕|画面|电脑|界面)|"
        r"(?:屏幕|画面|界面)(?:上|里)|"
        r"(?:这(?:行|个|段)?报错|这里报错|报错(?:怎么|啥意思|什么意思))|"
        r"(?:这里(?:啥|什么)意思|这是(?:啥|什么)意思)|"
        r"(?:这个怎么改|这段代码|这行代码)|"
        r"(?:按钮在哪|按钮在哪里|在哪(?:儿)?点|点哪个)|"
        r"(?:刚才那个|刚刚那个))"
    ),
    re.compile(
        r"(?:what(?:'s|\s+is)\s+on\s+my\s+screen|"
        r"(?:look\s+at|check|see)\s+(?:my\s+screen|this\s+screen|this\s+error|this)|"
        r"on\s+my\s+screen|"
        r"where\s+is\s+(?:the\s+)?button|"
        r"what\s+does\s+this\s+mean)",
        re.IGNORECASE,
    ),
)


def is_screen_intent(text: Any) -> bool:
    """检测自然语言是否包含让助手查看屏幕的意图（中英文）。"""
    s = str(text or "").strip()
    if not s or len(s) > 400:
        return False
    return any(pat.search(s) is not None for pat in _SCREEN_INTENT_PATTERNS)


# ---- 3. 双视角截图（活动窗口 + 光标局部特写） ----

FG_MAX_SIDE = 1280
CURSOR_CROP_SIZE = 480
CORAL_RGBA = (255, 107, 107, 210)
CORAL_FILL_RGBA = (255, 107, 107, 46)


def get_foreground_window_info() -> tuple[str, str, tuple[int, int, int, int] | None]:
    """返回 ``(窗口标题, 进程名, (left, top, right, bottom) | None)``。"""
    if sys.platform != "win32":
        return "", "", None
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return "", "", None

        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(max(1, length + 1))
        user32.GetWindowTextW(hwnd, buf, len(buf))
        title = buf.value or ""

        rect = wintypes.RECT()
        box = None
        if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            box = (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))

        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc = ""
        if pid.value:
            try:
                import psutil

                proc = psutil.Process(int(pid.value)).name()
            except Exception:
                proc = ""
        return title, proc, box
    except Exception as ex:
        log.debug("[call_screen] get_foreground_window_info 失败: %s", ex)
        return "", "", None


def _get_cursor_pos() -> tuple[int, int] | None:
    """获取当前鼠标全局坐标（优先 Qt QCursor.pos，兜底 Win32 GetCursorPos）。"""
    try:
        from PySide6.QtGui import QCursor, QGuiApplication

        if QGuiApplication.instance() is not None:
            pt = QCursor.pos()
            return int(pt.x()), int(pt.y())
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            pt = wintypes.POINT()
            if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
                return int(pt.x), int(pt.y)
        except Exception:
            pass
    return None


def _qpixmap_to_pil(pixmap: Any) -> Image.Image | None:
    """将 Qt QPixmap 转为 PIL RGB Image。"""
    if pixmap is None or pixmap.isNull():
        return None
    from PySide6.QtCore import QBuffer, QIODevice

    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    ok = pixmap.save(buf, "PNG")
    buf.close()
    if not ok:
        return None
    raw = bytes(buf.data())
    return Image.open(io.BytesIO(raw)).convert("RGB")


def _grab_rect_qt(rect: tuple[int, int, int, int] | None) -> Image.Image | None:
    """通过 Qt QGuiApplication.primaryScreen().grabWindow 截屏。"""
    try:
        from PySide6.QtGui import QGuiApplication

        app = QGuiApplication.instance()
        if app is None:
            return None
        screen = app.primaryScreen()
        if screen is None:
            return None
        geo = screen.geometry()
        if rect is None:
            pix = screen.grabWindow(0)
            return _qpixmap_to_pil(pix)
        left, top, right, bottom = rect
        w = max(1, right - left)
        h = max(1, bottom - top)
        pix = screen.grabWindow(0, left - geo.x(), top - geo.y(), w, h)
        return _qpixmap_to_pil(pix)
    except Exception as ex:
        log.debug("[call_screen] Qt grabWindow 失败: %s", ex)
        return None


def _grab_rect_pil(rect: tuple[int, int, int, int] | None) -> Image.Image | None:
    """兜底使用 Pillow ImageGrab 截屏。"""
    try:
        from PIL import ImageGrab

        img = ImageGrab.grab(bbox=rect) if rect is not None else ImageGrab.grab()
        return img.convert("RGB")
    except Exception as ex:
        log.debug("[call_screen] PIL ImageGrab 失败: %s", ex)
        return None


def _grab_region(rect: tuple[int, int, int, int] | None) -> Image.Image | None:
    img = _grab_rect_qt(rect)
    if img is not None:
        return img
    return _grab_rect_pil(rect)


def _resize_max_side(img: Image.Image, max_side: int = FG_MAX_SIDE) -> Image.Image:
    w, h = img.size
    longest = max(w, h)
    if longest <= max_side or longest <= 0:
        return img
    scale = max_side / float(longest)
    nw = max(1, int(round(w * scale)))
    nh = max(1, int(round(h * scale)))
    return img.resize((nw, nh), Image.Resampling.LANCZOS)


def draw_cursor_marker(img: Image.Image, rel_x: int, rel_y: int) -> Image.Image:
    """在局部裁剪图的光标相对位置绘制柔和珊瑚色圆环与中心点。"""
    base = img.convert("RGBA")
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    r_outer = 14
    r_dot = 3
    draw.ellipse(
        (rel_x - r_outer, rel_y - r_outer, rel_x + r_outer, rel_y + r_outer),
        fill=CORAL_FILL_RGBA,
        outline=CORAL_RGBA,
        width=2,
    )
    draw.ellipse(
        (rel_x - r_dot, rel_y - r_dot, rel_x + r_dot, rel_y + r_dot),
        fill=CORAL_RGBA,
    )
    return Image.alpha_composite(base, overlay).convert("RGB")


def _capture_cursor_crop(
    cursor_pos: tuple[int, int] | None,
    size: int = CURSOR_CROP_SIZE,
) -> Image.Image | None:
    if cursor_pos is None:
        return None
    cx, cy = cursor_pos
    half = size // 2
    left = max(0, cx - half)
    top = max(0, cy - half)
    right = left + size
    bottom = top + size
    crop = _grab_region((left, top, right, bottom))
    if crop is None:
        return None
    rel_x = max(0, min(crop.width - 1, cx - left))
    rel_y = max(0, min(crop.height - 1, cy - top))
    return draw_cursor_marker(crop, rel_x, rel_y)


def capture_dual_view(
    out_dir: str | None = None,
    *,
    allow_in_test_mode: bool = False,
    exclude_hwnd: int = 0,
) -> list[str]:
    """双视角截屏：前台窗口全貌（<=1280px）+ 光标 480x480 局部高清特写。

    - ``DFY_TEST_MODE == "1"`` 时默认直接返回 ``[]``（不触碰真实屏幕）。
    - 前台窗口命中隐私黑名单时直接返回 ``[]``。
    - 传入 ``exclude_hwnd`` 时在截屏瞬间启用 ``WDA_EXCLUDEFROMCAPTURE`` 并在 ``finally`` 立刻恢复。
    """
    if os.environ.get("DFY_TEST_MODE") == "1" and not allow_in_test_mode:
        return []

    from petcore.vision.privacy_guard import (
        is_privacy_blocked_now,
        transient_capture_hide,
    )

    if is_privacy_blocked_now():
        log.info("[call_screen] 处于隐私避嫌态，跳过截屏")
        return []

    title, proc, fg_rect = get_foreground_window_info()
    if is_private_window(title, proc):
        log.info("[call_screen] 命中隐私窗口黑名单，跳过截屏: proc=%s", proc)
        return []

    target_dir = out_dir or os.path.join(tempfile.gettempdir(), "dfy_call_screen")
    os.makedirs(target_dir, exist_ok=True)
    stamp = int(time.time() * 1000)
    saved: list[str] = []

    valid_fg = (
        fg_rect is not None
        and (fg_rect[2] - fg_rect[0]) >= 80
        and (fg_rect[3] - fg_rect[1]) >= 80
    )
    with transient_capture_hide(exclude_hwnd, allow_in_test_mode=allow_in_test_mode):
        fg_img = _grab_region(fg_rect if valid_fg else None)
        if fg_img is None and valid_fg:
            fg_img = _grab_region(None)
        if fg_img is not None:
            fg_resized = _resize_max_side(fg_img, FG_MAX_SIDE)
            fg_path = os.path.join(target_dir, f"call_fg_{stamp}.jpg")
            fg_resized.save(fg_path, format="JPEG", quality=85)
            saved.append(fg_path)

        cursor_img = _capture_cursor_crop(_get_cursor_pos(), CURSOR_CROP_SIZE)
        if cursor_img is not None:
            cur_path = os.path.join(target_dir, f"call_cursor_{stamp}.jpg")
            cursor_img.save(cur_path, format="JPEG", quality=88)
            saved.append(cur_path)

    return saved


# ---- 4. 30 秒滚动视觉记忆环缓冲区 ----

_THUMB_SIZE = (64, 36)


def _to_luma_vector(data: Any) -> Any:
    """将 bytes / ndarray / PIL.Image / 路径 / 数值序列转为归一化 [0, 1] 亮度向量。"""
    if np is not None and isinstance(data, np.ndarray):
        arr = data.astype(np.float32)
        if arr.ndim == 3 and arr.shape[2] >= 3:
            arr = 0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]
        if arr.size > 0 and float(arr.max()) > 1.0:
            arr = arr / 255.0
        return arr.reshape(-1)

    if isinstance(data, Image.Image):
        gray = data.convert("L").resize(_THUMB_SIZE, Image.Resampling.BILINEAR)
        raw = gray.tobytes()
        if np is not None:
            return np.frombuffer(raw, dtype=np.uint8).astype(np.float32) / 255.0
        return [b / 255.0 for b in raw]

    if isinstance(data, (bytes, bytearray)):
        try:
            img = Image.open(io.BytesIO(data))
            return _to_luma_vector(img)
        except Exception:
            if np is not None:
                return np.frombuffer(bytes(data), dtype=np.uint8).astype(np.float32) / 255.0
            return [b / 255.0 for b in data]

    if isinstance(data, (str, os.PathLike)):
        with Image.open(data) as img:
            return _to_luma_vector(img)

    if isinstance(data, (list, tuple)):
        vals = [float(x) for x in data]
        if vals and max(vals) > 1.0:
            vals = [v / 255.0 for v in vals]
        return np.asarray(vals, dtype=np.float32) if np is not None else vals

    raise TypeError(f"Unsupported thumbnail type: {type(data).__name__}")


def compute_frame_diff(a: Any, b: Any) -> float:
    """计算两帧亮度向量的归一化 MAE（范围 0.0 ~ 1.0）。"""
    if np is not None and isinstance(a, np.ndarray) and isinstance(b, np.ndarray):
        n = min(a.size, b.size)
        if n == 0:
            return 0.0
        return float(np.mean(np.abs(a[:n] - b[:n])))
    la = list(a)
    lb = list(b)
    n = min(len(la), len(lb))
    if n == 0:
        return 0.0
    return sum(abs(la[i] - lb[i]) for i in range(n)) / float(n)


def _is_call_temp_file(path: str) -> bool:
    """仅识别由看屏通话生成且位于系统临时目录内的截图文件，绝不删用户或测试夹具文件。"""
    if not path:
        return False
    try:
        abs_p = os.path.normcase(os.path.abspath(path))
        tmp_root = os.path.normcase(os.path.abspath(tempfile.gettempdir()))
        if os.path.commonpath([abs_p, tmp_root]) != tmp_root:
            return False
    except ValueError:
        return False
    base = os.path.basename(abs_p)
    if base.startswith("dfy_call_"):
        return True
    call_dir = os.path.normcase(os.path.join(tmp_root, "dfy_call_screen"))
    return os.path.dirname(abs_p) == call_dir and base.startswith(
        ("call_hb_", "call_fg_", "call_cursor_")
    )


def _safe_remove_temp(path: str) -> None:
    if not _is_call_temp_file(path):
        return
    try:
        os.remove(path)
    except OSError:
        pass


class RollingScreenMemory:
    """30 秒滚动视觉记忆环缓冲区（最多保留 max_frames 帧，按亮度 MAE 去重）。"""

    def __init__(
        self,
        max_frames: int = 3,
        max_age_sec: float = 30.0,
        diff_threshold: float = 0.04,
    ) -> None:
        self.max_frames = max(1, int(max_frames))
        self.max_age_sec = max(0.1, float(max_age_sec))
        self.diff_threshold = max(0.0, float(diff_threshold))
        self._frames: list[tuple[float, str, Any]] = []

    def _prune(self, now: float) -> None:
        cutoff = now - self.max_age_sec
        kept: list[tuple[float, str, Any]] = []
        evicted: list[str] = []
        for item in self._frames:
            if item[0] >= cutoff:
                kept.append(item)
            else:
                evicted.append(item[1])
        self._frames = kept
        active = {f[1] for f in kept}
        for p in evicted:
            if p not in active:
                _safe_remove_temp(p)

    def has_changed(self, thumbnail_bytes_or_array: Any, ts: float | None = None) -> bool:
        """检查当前帧相对最近一帧亮度变化是否达到阈值（不修改缓冲）。"""
        now = time.time() if ts is None else float(ts)
        self._prune(now)
        vec = _to_luma_vector(thumbnail_bytes_or_array)
        if not self._frames:
            return True
        return compute_frame_diff(self._frames[-1][2], vec) >= self.diff_threshold

    def push_frame(
        self,
        path: str,
        thumbnail_bytes_or_array: Any,
        ts: float | None = None,
    ) -> bool:
        """若缓冲区为空或与上一帧亮度 MAE >= diff_threshold，则存入并返回 True。"""
        now = time.time() if ts is None else float(ts)
        self._prune(now)
        vec = _to_luma_vector(thumbnail_bytes_or_array)
        if self._frames:
            diff = compute_frame_diff(self._frames[-1][2], vec)
            if diff < self.diff_threshold:
                return False
        self._frames.append((now, str(path), vec))
        if len(self._frames) > self.max_frames:
            evicted = self._frames[: -self.max_frames]
            self._frames = self._frames[-self.max_frames :]
            active = {f[1] for f in self._frames}
            for item in evicted:
                if item[1] not in active:
                    _safe_remove_temp(item[1])
        return True

    def recent_paths(self, limit: int = 3, now: float | None = None) -> list[str]:
        """清理过期帧，返回最近存在的文件路径列表（最多 limit 条）。"""
        now_ts = time.time() if now is None else float(now)
        self._prune(now_ts)
        existing = [p for _ts, p, _vec in self._frames if p and os.path.isfile(p)]
        cap = max(0, int(limit))
        return existing[-cap:] if cap else []

    def clear(self) -> None:
        self._frames.clear()

    def cleanup(self) -> None:
        """通话结束时清空缓冲并安全删除本次看屏生成的临时截图文件。"""
        frames = self._frames[:]
        self._frames.clear()
        for item in frames:
            _safe_remove_temp(item[1])

    def __len__(self) -> int:
        return len(self._frames)


# ---- 5. 后台静默看屏心跳 & 前台窗口状态徽标 ----

def format_screen_presence(title: str | None, process_name: str | None) -> str:
    """格式化浮窗看屏状态徽标：隐私窗口避让提示或当前前台窗口名（<=22字）。"""
    if is_private_window(title, process_name):
        return "🔒 隐私窗口已自动避让"
    short = " ".join((title or process_name or "桌面").split()).strip()
    if len(short) > 22:
        short = short[:21] + "…"
    return f"👁 正在看：{short}"


def get_screen_presence_text() -> str:
    """查询当前前台窗口并返回浮窗看屏状态徽标文案。"""
    title, proc, _rect = get_foreground_window_info()
    return format_screen_presence(title, proc)


def capture_heartbeat_frame(
    mem: RollingScreenMemory | None,
    out_dir: str | None = None,
    *,
    allow_in_test_mode: bool = False,
) -> tuple[str, str | None]:
    """4 秒后台静默心跳：仅在非隐私窗口且画面变化时写入滚动视觉记忆。"""
    title, proc, fg_rect = get_foreground_window_info()
    badge = format_screen_presence(title, proc)
    if os.environ.get("DFY_TEST_MODE") == "1" and not allow_in_test_mode:
        return badge, None
    if is_private_window(title, proc):
        return badge, None
    valid_fg = (
        fg_rect is not None
        and (fg_rect[2] - fg_rect[0]) >= 80
        and (fg_rect[3] - fg_rect[1]) >= 80
    )
    fg_img = _grab_region(fg_rect if valid_fg else None)
    if fg_img is None and valid_fg:
        fg_img = _grab_region(None)
    if fg_img is None:
        return badge, None
    fg_resized = _resize_max_side(fg_img, FG_MAX_SIDE)
    if mem is not None and not mem.has_changed(fg_resized):
        return badge, None
    target_dir = out_dir or os.path.join(tempfile.gettempdir(), "dfy_call_screen")
    os.makedirs(target_dir, exist_ok=True)
    path = os.path.join(target_dir, f"dfy_call_hb_{int(time.time() * 1000)}.jpg")
    fg_resized.save(path, format="JPEG", quality=82)
    if mem is not None:
        mem.push_frame(path, fg_resized)
    return badge, path
