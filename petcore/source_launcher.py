# -*- coding: utf-8 -*-
"""统一源码启动器、源码直跑和独立打包版的重启 / 自启入口。"""
import os
import shutil
import subprocess
import sys
import tempfile
from petcore.timeouts import EXTERNAL_SHORT


def desktop_launch_command(restart=False):
    """返回 (可执行文件, 参数列表)，不依赖用户数据目录推导源码路径。"""
    flags = ["--restart"] if restart else []
    if getattr(sys, "frozen", False):
        return sys.executable, flags
    launcher = os.environ.get("DFY_SOURCE_LAUNCHER", "")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    expected = os.path.join(root, "大肥鱼桌宠.exe")
    if (launcher and os.path.normcase(os.path.abspath(launcher)) == os.path.normcase(expected)
            and os.path.isfile(launcher)):
        return launcher, flags
    pythonw = os.path.join(root, ".venv", "Scripts", "pythonw.exe")
    executable = pythonw if os.path.isfile(pythonw) else sys.executable
    return executable, [os.path.join(root, "桌宠.py")] + flags


def update_autostart(on, app_dir, save_callback):
    """系统快捷方式与配置双写；失败恢复旧快捷方式，不启动任何应用。"""
    from .consts import log, mask_secrets
    import logging

    staged = backup = None
    system_changed = False
    restored = True
    try:
        lnk = os.path.join(os.environ["APPDATA"], "Microsoft", "Windows",
                           "Start Menu", "Programs", "Startup", "大肥鱼桌宠.lnk")
        folder = os.path.dirname(lnk)
        os.makedirs(folder, exist_ok=True)
        if os.path.exists(lnk):
            fd, backup = tempfile.mkstemp(prefix="dfy-autostart-backup-", suffix=".bak", dir=folder)
            os.close(fd)
            shutil.copy2(lnk, backup)
        if on:
            fd, staged = tempfile.mkstemp(prefix="dfy-autostart-", suffix=".lnk", dir=folder)
            os.close(fd)
            os.remove(staged)  # COM 需要新建有效 lnk，不能读空文件。
            exe, args = desktop_launch_command()

            def ps_quote(value):
                return "'" + value.replace("'", "''") + "'"

            ps = ("$ErrorActionPreference='Stop';"
                  "$s=(New-Object -ComObject WScript.Shell).CreateShortcut({});"
                  "$s.TargetPath={};$s.Arguments={};$s.WorkingDirectory={};$s.Save()"
                  .format(ps_quote(staged), ps_quote(exe),
                          ps_quote(subprocess.list2cmdline(args)), ps_quote(app_dir)))
            subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                           check=True, timeout=EXTERNAL_SHORT, capture_output=True)
            if not os.path.isfile(staged) or os.path.getsize(staged) == 0:
                raise OSError("快捷方式未生成")
            os.replace(staged, lnk)
        elif os.path.exists(lnk):
            os.remove(lnk)
        system_changed = True
        if not save_callback():
            raise OSError("配置保存失败")
        return True, ""
    except Exception as error:
        if system_changed:
            try:
                if backup:
                    os.replace(backup, lnk)
                    backup = None
                elif os.path.exists(lnk):
                    os.remove(lnk)
            except Exception as rollback_error:
                restored = False
                log("[自启] 恢复失败: %s" % mask_secrets(str(rollback_error)), logging.ERROR)
        log("[自启] 设置失败: %s" % mask_secrets(str(error)), logging.WARNING)
        return False, ("开机自启未保存，原状态已保留，可重试。" if restored else
            "开机自启保存失败，快捷方式未能恢复；请检查 Windows 启动应用。")
    finally:
        for path in (staged, backup):
            if path and os.path.isfile(path):
                # 回滚失败时保留.bak原件；它不会被Windows当成自启快捷方式。
                if path == backup and not restored:
                    continue
                try:
                    os.remove(path)
                except OSError as cleanup_error:
                    log("[自启] 临时文件清理失败: %s" % mask_secrets(str(cleanup_error)), logging.WARNING)
