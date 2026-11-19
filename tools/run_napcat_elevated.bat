@echo off
REM 以管理员权限运行 NapCat，并把控制台输出写入日志供 live_qr.py 解析
chcp 65001 >nul
if not exist "D:\agent\logs" mkdir "D:\agent\logs"
cd /d "D:\agent\napcat_manual\napcat"
call launcher.bat > "D:\agent\logs\napcat_console.log" 2>&1
