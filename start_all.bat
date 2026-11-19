@echo off
chcp 65001 >nul
cd /d D:\agent
if not exist "D:\agent\logs" mkdir "D:\agent\logs"

echo ==========================================
echo  一键启动：NapCat + 实时二维码 + 机器人
echo ==========================================
echo.

echo [1/4] 清空旧的 NapCat 控制台日志...
> "D:\agent\logs\napcat_console.log" echo.

echo [2/4] 启动实时二维码监视器...
start "NapCat QR Watcher" /min python "D:\agent\tools\live_qr.py"

echo [3/4] 打开二维码页面，并提权启动 NapCat（请在 UAC 窗口点“是”）...
timeout /t 2 /nobreak >nul
start "" "D:\agent\qrcode_live.html"
powershell -NoProfile -Command "Start-Process -FilePath cmd.exe -ArgumentList '/c','D:\agent\tools\run_napcat_elevated.bat' -Verb RunAs"

echo [4/4] 启动登录等待器（扫码成功后自动运行 bot_main.py）...
start "Bot Waiter" /min python "D:\agent\tools\bot_after_login.py"

echo.
echo ==========================================
echo  请用手机 QQ 扫描浏览器中打开的二维码
echo  - 二维码每约 2 分钟自动刷新，无需重开
echo  - 扫码登录成功后，bot 会自动启动
echo ==========================================
pause
