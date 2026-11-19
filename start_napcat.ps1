$ErrorActionPreference = "Continue"

Write-Host "========================================" -ForegroundColor Cyan
Write-Host "NapCat 启动器（PowerShell 版）" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""

Set-Location "d:\agent\napcat_manual\napcat"

$QQPath = "D:\QQ.exe"
$LauncherPath = ".\NapCatWinBootMain.exe"
$InjectDll = ".\NapCatWinBootHook.dll"

if (!(Test-Path $QQPath)) {
    Write-Host "[错误] 找不到 QQ.exe: $QQPath" -ForegroundColor Red
    pause
    exit 1
}

if (!(Test-Path $LauncherPath)) {
    Write-Host "[错误] 找不到 NapCat 启动器: $LauncherPath" -ForegroundColor Red
    pause
    exit 1
}

Write-Host "[信息] QQ 路径: $QQPath" -ForegroundColor Green
Write-Host "[信息] NapCat 启动器: $LauncherPath" -ForegroundColor Green
Write-Host ""
Write-Host "[启动] 正在注入 NapCat 并启动 QQ..." -ForegroundColor Yellow
Write-Host ""

try {
    & $LauncherPath $QQPath $InjectDll
    Write-Host ""
    Write-Host "[完成] NapCat 已启动" -ForegroundColor Green
} catch {
    Write-Host "[错误] 启动失败: $_" -ForegroundColor Red
}

Write-Host ""
Write-Host "========================================" -ForegroundColor Cyan
Write-Host "请在 QQ 登录后查看以下位置的二维码：" -ForegroundColor Cyan
Write-Host "d:\agent\napcat_manual\napcat\cache\qrcode.png" -ForegroundColor Yellow
Write-Host ""
Write-Host "或打开 WebUI: http://127.0.0.1:6099" -ForegroundColor Yellow
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""
Write-Host "按任意键关闭窗口..." -ForegroundColor Gray
pause
