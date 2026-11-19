@echo off
title NapCat 启动器（管理员模式）
cd /d D:\agent\napcat_manual\napcat
echo ========================================
echo NapCat 正在启动...
echo ========================================
echo.

set "NAPCAT_PATCH_PACKAGE=%cd%\qqnt.json"
set "NAPCAT_LOAD_PATH=%cd%\loadNapCat.js"
set "NAPCAT_INJECT_PATH=%cd%\NapCatWinBootHook.dll"
set "NAPCAT_LAUNCHER_PATH=%cd%\NapCatWinBootMain.exe"
set "NAPCAT_MAIN_PATH=%cd%\napcat.mjs"

set "QQPath=D:\QQ.exe"

if not exist "%QQPath%" (
    echo [错误] 找不到 QQ.exe: %QQPath%
    pause
    exit /b 1
)

echo [成功] 找到 QQ: %QQPath%
echo [启动] 正在注入 NapCat...
echo.

"%NAPCAT_LAUNCHER_PATH%" "%QQPath%" "%NAPCAT_INJECT_PATH%"

echo.
echo ========================================
echo 如果看到此消息，说明 NapCat 启动完成或失败
echo 请检查上方的输出日志
echo ========================================
pause
