# -*- coding: utf-8 -*-
"""迁入用户自建 F2 工具；保留 Tkinter 界面、识别和复制行为。"""
import sys, os, io, threading, time, traceback
import json

TEST_MODE = os.environ.get("DFY_TEST_MODE") == "1"
BASE = os.path.abspath(os.environ.get("DFY_OCR_DIR") or os.path.join(
    os.environ.get("DFY_APP_DIR") or os.path.dirname(os.path.dirname(__file__)), "ocr_data"))
LOG = os.path.join(BASE, "ocr.log")
LOCK = os.path.join(BASE, ".instance.lock")
CFG = os.path.join(BASE, "config.json")
_lock_handle = None
_managed = False
_output_lock = threading.Lock()
_pipeline_lock = threading.Lock()
_binding_lock = threading.Lock()
_engine_lock = threading.Lock()
_hotkey_handle = None
_current_hotkey = "f2"

_runtime_error = None
if not TEST_MODE:
    try:
        import msvcrt
        import tkinter as tk
        from PIL import ImageGrab
        import pyperclip
        import keyboard
    except Exception as ex:
        _runtime_error = type(ex).__name__

DEFAULTS = {"auto_copy": True, "hotkey": "f2"}

def load_cfg():
    try:
        with open(CFG, encoding="utf-8") as f:
            d = json.load(f)
        return {**DEFAULTS, **d}
    except Exception:
        return dict(DEFAULTS)

def save_cfg(cfg):
    # 原工具只写 OCR 配置；快捷键由服务掌管，结果窗口不能写回旧值。
    try:
        with _binding_lock:
            cfg = {**load_cfg(), **cfg, "hotkey": _current_hotkey}
            with open(CFG, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

def acquire_lock():
    global _lock_handle
    try:
        _lock_handle = open(LOCK, "a+")
        msvcrt.locking(_lock_handle.fileno(), msvcrt.LK_NBLCK, 1)
        return True
    except (IOError, OSError):
        return False

def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    try:
        with _output_lock:
            if sys.stdout is not None:
                print(line, flush=True)
    except Exception:
        pass
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass

def emit(event, **fields):
    if _managed:
        with _output_lock:
            print("DFY_OCR:" + json.dumps({"event": event, **fields}, ensure_ascii=False), flush=True)

_engine = None
def get_engine():
    global _engine
    with _engine_lock:
        if _engine is None:
            from rapidocr_onnxruntime import RapidOCR
            _engine = RapidOCR()
    return _engine

# 以下框选和结果界面来自用户自建工具，布局、颜色和操作不改。
class RegionSelector:
    def __init__(self, root):
        self.root = root
        self.start = None
        self.rect = None
        self.bbox = None
        self.sw = root.winfo_screenwidth()
        self.sh = root.winfo_screenheight()
        self.top = tk.Toplevel(root)
        self.top.attributes("-fullscreen", True)
        self.top.attributes("-topmost", True)
        self.top.attributes("-alpha", 0.28)
        self.top.configure(bg="black", cursor="cross")
        self.canvas = tk.Canvas(self.top, bg="black", highlightthickness=0,
                                width=self.sw, height=self.sh)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.create_text(self.sw // 2, 40,
            text="框选要识别的区域   |   ESC 取消",
            fill="#00FF88", font=("Microsoft YaHei", 20, "bold"))
        self.canvas.bind("<ButtonPress-1>", self.on_press)
        self.canvas.bind("<B1-Motion>", self.on_drag)
        self.canvas.bind("<ButtonRelease-1>", self.on_release)
        self.top.bind("<Escape>", self.on_cancel)
        self.top.focus_force(); self.top.grab_set()

    def on_press(self, e):
        self.start = (e.x_root, e.y_root)
        if self.rect: self.canvas.delete(self.rect)
        self.rect = self.canvas.create_rectangle(e.x, e.y, e.x, e.y,
                                                 outline="#00FF88", width=3)

    def on_drag(self, e):
        if self.start and self.rect:
            x0 = self.start[0] - self.top.winfo_rootx()
            y0 = self.start[1] - self.top.winfo_rooty()
            self.canvas.coords(self.rect, x0, y0, e.x, e.y)

    def on_release(self, e):
        if not self.start: return
        x1, y1 = self.start; x2, y2 = e.x_root, e.y_root
        x1, x2 = sorted((x1, x2)); y1, y2 = sorted((y1, y2))
        if x2 - x1 < 8 or y2 - y1 < 8:
            self.close(); return
        self.bbox = (x1, y1, x2, y2); self.close()

    def on_cancel(self, e=None):
        self.bbox = None; self.close()

    def close(self):
        try: self.top.grab_release()
        except Exception: pass
        self.top.destroy()

class ResultWindow:
    def __init__(self, text, info, cfg):
        self.text = text
        self.cfg = cfg
        self.win = tk.Tk()
        self.win.title("OCR 识别结果")
        self.win.attributes("-topmost", True)
        self.win.configure(bg="#1e1e1e")

        w, h = 620, 460
        sw = self.win.winfo_screenwidth()
        sh = self.win.winfo_screenheight()
        self.win.geometry(f"{w}x{h}+{(sw-w)//2}+{(sh-h)//3}")

        top = tk.Frame(self.win, bg="#2d2d2d")
        top.pack(fill="x")
        tk.Label(top, text=info, bg="#2d2d2d", fg="#00FF88",
                 font=("Microsoft YaHei", 9), anchor="w").pack(side="left", padx=10, pady=6)

        self.copy_var = tk.BooleanVar(value=cfg["auto_copy"])
        tk.Checkbutton(top, text="复制到剪贴板", variable=self.copy_var,
                       command=self.on_toggle_copy,
                       bg="#2d2d2d", fg="#cccccc", activebackground="#2d2d2d",
                       activeforeground="#00FF88", selectcolor="#1e1e1e",
                       font=("Microsoft YaHei", 9)).pack(side="right", padx=10)

        frame = tk.Frame(self.win, bg="#1e1e1e")
        frame.pack(fill="both", expand=True, padx=8, pady=(6, 0))

        self.txt = tk.Text(frame, wrap="word", bg="#252526", fg="#e8e8e8",
                           insertbackground="#00FF88", relief="flat",
                           font=("Microsoft YaHei", 11), padx=8, pady=8,
                           selectbackground="#094771")
        sb = tk.Scrollbar(frame, command=self.txt.yview, bg="#3c3c3c",
                          troughcolor="#1e1e1e", relief="flat")
        self.txt.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.txt.pack(side="left", fill="both", expand=True)
        self.txt.insert("1.0", text)
        self.txt.focus_set()

        bar = tk.Frame(self.win, bg="#1e1e1e")
        bar.pack(fill="x", padx=8, pady=8)
        tk.Button(bar, text="关闭 (Esc)", command=self.close,
                  bg="#0e639c", fg="white", relief="flat", padx=14, pady=5,
                  font=("Microsoft YaHei", 9), cursor="hand2").pack(side="right")
        tk.Button(bar, text="复制", command=self.recopy,
                  bg="#3c3c3c", fg="#e8e8e8", relief="flat", padx=14, pady=5,
                  font=("Microsoft YaHei", 9), cursor="hand2").pack(side="right", padx=6)

        self.win.bind("<Escape>", lambda e: self.close())
        self.win.bind("<Control-w>", lambda e: self.close())
        self.win.protocol("WM_DELETE_WINDOW", self.close)

    def on_toggle_copy(self):
        self.cfg["auto_copy"] = self.copy_var.get()
        save_cfg(self.cfg)
        if self.cfg["auto_copy"]:
            self.recopy()
        else:
            log("自动复制: 关")

    def recopy(self):
        try:
            pyperclip.copy(self.text)
            log("手动复制")
            emit("pipeline", phase="result")
        except Exception:
            log("复制失败，可在原窗口重试")
            emit("error", code="clipboard")

    def close(self):
        try: self.win.destroy()
        except Exception: pass

    def run(self):
        self.win.mainloop()

def show_empty():
    w = tk.Tk(); w.title("OCR")
    w.attributes("-topmost", True)
    w.geometry("320x100")
    tk.Label(w, text="未识别到文字", font=("Microsoft YaHei", 12),
             fg="#ff6b6b").pack(expand=True)
    w.after(1500, w.destroy)
    w.mainloop()

def _recognize_pil(img):
    """调用多策略补边/放大/反色/单行兜底识别，返回 (ordered_items, merged_text)。"""
    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if root_dir not in sys.path:
        sys.path.insert(0, root_dir)
    from petcore.vision.ocr_layout import recognize_with_fallback, sort_and_merge_ocr_items
    engine = get_engine()
    items = recognize_with_fallback(engine, img)
    return sort_and_merge_ocr_items(items)


def _handle_recognize_cmd(image_path, request_id=None):
    """托管模式纯后端识别命令：读图 -> 多策略识别 -> 回传带坐标的 ocr_data。"""
    from PIL import Image
    t0 = time.monotonic()
    stage = "capture"
    try:
        if not image_path or not os.path.isfile(image_path):
            raise FileNotFoundError("capture image missing")
        img = Image.open(image_path).convert("RGB")
        stage = "engine"
        emit("pipeline", phase="engine")
        get_engine()
        stage = "recognizing"
        emit("pipeline", phase="recognizing")
        items, text = _recognize_pil(img)
        elapsed_ms = int(round((time.monotonic() - t0) * 1000))
        emit("ocr_data", request_id=request_id, items=items, text=text, elapsed_ms=elapsed_ms)
        log(f"托管识别 {len(items)} 块 ({elapsed_ms}ms)")
    except Exception:
        emit("error", code=stage, request_id=request_id)
        log("托管取字失败（%s）:\n%s" % (stage, traceback.format_exc()))


def run_pipeline():
    if TEST_MODE:
        return
    cfg = load_cfg()
    emit("pipeline", phase="selecting")
    root = tk.Tk()
    try:
        root.withdraw()
        sel = RegionSelector(root)
        root.wait_window(sel.top)
        bbox = sel.bbox
    finally:
        root.destroy()
    if not bbox:
        emit("pipeline", phase="cancelled")
        log("已取消"); return

    stage = "capture"
    try:
        emit("pipeline", phase="capturing")
        img = ImageGrab.grab(bbox=bbox, all_screens=True)
        tmp = os.path.join(BASE, "_tmp_capture.png")
        img.save(tmp)
        stage = "engine"
        emit("pipeline", phase="engine")
        get_engine()
        stage = "recognizing"
        emit("pipeline", phase="recognizing")
        items, text = _recognize_pil(img)
    except Exception:
        emit("error", code=stage)
        log("取字失败（%s）:\n%s" % (stage, traceback.format_exc()))
        return
    if not items:
        log("未识别到文字")
        emit("pipeline", phase="empty")
        if cfg["auto_copy"]:
            try:
                pyperclip.copy("")
            except Exception:
                emit("error", code="empty_clipboard")
                log("未识别到文字，清空剪贴板失败")
        show_empty()
        emit("pipeline", phase="empty_closed")
        return

    lines = [it["text"] for it in items]
    scores = [float(it.get("score", 0.0)) for it in items]

    copy_failed = False
    if cfg["auto_copy"]:
        try:
            pyperclip.copy(text)
            log(f"识别 {len(lines)} 行，已复制")
        except Exception:
            copy_failed = True
            log("文字已识别，但复制失败")
    else:
        log(f"识别 {len(lines)} 行，未复制（自动复制已关闭）")

    info = f"{len(lines)} 行   置信度 {sum(scores)/len(scores):.1%}"
    emit("pipeline", phase="result")
    if copy_failed:
        emit("error", code="clipboard")
    ResultWindow(text, info, cfg).run()
    emit("pipeline", phase="closed")

def on_hotkey(from_command=False):
    if TEST_MODE:
        return
    if _managed and not from_command:
        if _current_hotkey == "f2" and keyboard.is_pressed("ctrl"):
            return
        emit("trigger_capture")
        return
    if not _pipeline_lock.acquire(blocking=False):
        emit("pipeline", phase="busy")
        return
    try:
        # 保留原工具不吞键的行为，但退出组合键不能同时触发取字。
        if not from_command and _current_hotkey == "f2" and keyboard.is_pressed("ctrl"):
            return
        run_pipeline()
    except Exception:
        emit("error", code="window")
        log("异常:\n" + traceback.format_exc())
    finally:
        _pipeline_lock.release()

def validate_hotkey(value):
    # 共享的是快捷键校验，不是 OCR 引擎或看屏模块。
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from petcore.vision.ocr_hotkey import normalize_hotkey
    key = normalize_hotkey(value)
    keyboard.parse_hotkey(key)
    return key

def probe_hotkey(key):
    """检查 Windows 已注册的组合键冲突；全局钩子不属于此检测范围。"""
    import ctypes
    parts = key.split("+")
    mods = sum({"alt": 1, "ctrl": 2, "shift": 4, "win": 8}.get(p, 0) for p in parts)
    leaf = parts[-1]
    if leaf.startswith("f") and leaf[1:].isdigit():
        vk = 0x70 + int(leaf[1:]) - 1
    elif len(leaf) == 1:
        vk = ord(leaf.upper())
    else:
        vk = {"space": 0x20, "insert": 0x2D, "delete": 0x2E, "home": 0x24,
              "end": 0x23, "page up": 0x21, "page down": 0x22}[leaf]
    user32 = ctypes.windll.user32
    if not user32.RegisterHotKey(None, 0xDF1, mods | 0x4000, vk):
        raise ValueError("快捷键被系统或其他程序注册，请换一个组合")
    user32.UnregisterHotKey(None, 0xDF1)

def replace_hotkey(value, request_id=None):
    global _hotkey_handle, _current_hotkey
    old_handle = _hotkey_handle
    new_handle = None
    old_key = _current_hotkey
    try:
        key = validate_hotkey(value)
        if key == old_key and old_handle is not None:
            emit("hotkey", ok=True, hotkey=key, request_id=request_id)
            return
        probe_hotkey(key)
        new_handle = keyboard.add_hotkey(key, on_hotkey, suppress=False)
        # 写入失败就撤销新绑定，保留旧绑定与旧配置。
        with _binding_lock:
            cfg = load_cfg()
            cfg["hotkey"] = key
            tmp = CFG + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
            os.replace(tmp, CFG)
            _current_hotkey = key
            _hotkey_handle = new_handle
        if old_handle is not None:
            keyboard.remove_hotkey(old_handle)
        emit("hotkey", ok=True, hotkey=key, request_id=request_id)
    except Exception as ex:
        if new_handle is not None:
            keyboard.remove_hotkey(new_handle)
        _current_hotkey = old_key
        _hotkey_handle = old_handle
        emit("hotkey", ok=False, hotkey=old_key, error=str(ex), request_id=request_id)

def read_commands():
    for line in sys.stdin:
        try:
            msg = json.loads(line)
            if msg.get("action") == "hotkey":
                replace_hotkey(msg.get("value"), msg.get("request_id"))
            elif msg.get("action") == "capture":
                threading.Thread(target=on_hotkey, kwargs={"from_command": True}, daemon=True).start()
            elif msg.get("action") == "recognize":
                threading.Thread(
                    target=_handle_recognize_cmd,
                    args=(msg.get("image_path"), msg.get("request_id")),
                    daemon=True,
                ).start()
        except Exception:
            emit("error", error="取字控制命令无效")
    # 管理进程结束/管道关闭时同步退出，避免 Windows venv 转发子进程残留。
    os._exit(0)

def main():
    global _managed, _hotkey_handle, _current_hotkey
    if TEST_MODE:
        return
    _managed = "--managed" in sys.argv
    if _runtime_error:
        emit("error", code="runtime")
        return
    os.makedirs(BASE, exist_ok=True)
    if not acquire_lock():
        emit("error", code="instance")
        return
    _current_hotkey = validate_hotkey(load_cfg().get("hotkey", "f2"))
    _hotkey_handle = keyboard.add_hotkey(_current_hotkey, on_hotkey, suppress=False)
    log("截图 OCR 已启动（结果窗口 + 复制开关）")
    log("  %s 框选识别；Ctrl+F2 退出" % _current_hotkey.upper())
    def warmup():
        try:
            get_engine()
            log("OCR 引擎预热完成")
        except Exception:
            # 预热失败不终止服务；用户再次取字时仍可加载并收到明确失败状态。
            log("OCR 引擎预热失败，取字时可重试")
    threading.Thread(target=warmup, daemon=True).start()
    emit("ready", hotkey=_current_hotkey)
    if _managed:
        threading.Thread(target=read_commands, daemon=True).start()
    keyboard.wait("ctrl+f2")
    keyboard.unhook_all_hotkeys()
    log("已退出")

if __name__ == "__main__":
    main()
