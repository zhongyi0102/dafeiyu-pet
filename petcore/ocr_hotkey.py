"""取字快捷键格式校验，纯 Python；不依赖 Qt 或 OCR。"""
import re

DEFAULT_HOTKEY = "f2"
EXIT_HOTKEY = "ctrl+f2"


def normalize_hotkey(value):
    if not isinstance(value, str):
        raise ValueError("请输入快捷键，例如 F2 或 Ctrl+Shift+O")
    value = value.lower().replace("control", "ctrl").replace("windows", "win")
    parts = [p.strip() for p in value.split("+")]
    modifiers = ("ctrl", "alt", "shift", "win")
    if not parts or any(not p for p in parts):
        raise ValueError("快捷键格式不正确，例如 Ctrl+Shift+O")
    keys = [p for p in parts if p not in modifiers]
    if len(keys) != 1 or len(parts) != len(set(parts)):
        raise ValueError("请使用一个按键，可加 Ctrl、Alt、Shift 或 Win")
    key = keys[0]
    if not (re.fullmatch(r"[a-z0-9]|f(?:[1-9]|1[0-9]|2[0-4])", key)
            or key in ("space", "insert", "delete", "home", "end", "page up", "page down")):
        raise ValueError("不支持此按键，请使用字母、数字、F1–F24 或导航键")
    result = "+".join([p for p in modifiers if p in parts] + [key])
    if result == EXIT_HOTKEY:
        raise ValueError("Ctrl+F2 是退出 OCR 的保留快捷键")
    return result
