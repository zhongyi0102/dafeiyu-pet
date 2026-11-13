# -*- coding: utf-8 -*-
"""统一源码启动器、源码直跑和独立打包版的重启 / 自启入口。"""
import os
import sys


def desktop_launch_command(restart=False):
    """返回 (可执行文件, 参数列表)，不依赖用户数据目录推导源码路径。"""
    flags = ["--restart"] if restart else []
    if getattr(sys, "frozen", False):
        return sys.executable, flags
    launcher = os.environ.get("DFY_SOURCE_LAUNCHER", "")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    expected = os.path.join(root, "dist", "大肥鱼桌宠.exe")
    if (launcher and os.path.normcase(os.path.abspath(launcher)) == os.path.normcase(expected)
            and os.path.isfile(launcher)):
        return launcher, flags
    pythonw = os.path.join(root, ".venv", "Scripts", "pythonw.exe")
    executable = pythonw if os.path.isfile(pythonw) else sys.executable
    return executable, [os.path.join(root, "桌宠.py")] + flags
