@echo off
setlocal
set "NAPCAT_DIR=%~dp0napcat_manual"
if not exist "%NAPCAT_DIR%\start_headless.bat" (
    echo [错误] 找不到无头版 NapCat 启动脚本："%NAPCAT_DIR%\start_headless.bat"
    echo 请确认 napcat_manual 目录完整。
    pause
    exit /b 1
)
where wt.exe >nul 2>nul
if errorlevel 1 (
    echo [提示] 未找到 Windows Terminal，直接在控制台启动，二维码可能变形。
    call "%NAPCAT_DIR%\start_headless.bat" %*
    exit /b %errorlevel%
)
echo [启动] 在 Windows Terminal 中启动无头版 NapCat...
start "" wt.exe -d "%NAPCAT_DIR%" cmd /k "start_headless.bat %*"
exit /b 0
