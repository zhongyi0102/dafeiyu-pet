@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist "dist\大肥鱼桌宠.exe" (
    echo.
    echo  [!] 找不到 dist\大肥鱼桌宠.exe，请先构建源码启动器。
    echo.
    pause
    exit /b 1
)
start "" /d "%~dp0dist" "%~dp0dist\大肥鱼桌宠.exe"
