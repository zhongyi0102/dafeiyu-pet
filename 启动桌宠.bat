@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist "大肥鱼桌宠.exe" (
    echo.
    echo  [!] 找不到 大肥鱼桌宠.exe，请先构建源码启动器。
    echo.
    pause
    exit /b 1
)
start "" /d "%~dp0" "%~dp0大肥鱼桌宠.exe"
