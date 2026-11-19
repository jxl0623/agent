# 一次性重启 NapCat：结束残留进程后重新注入 QQ（需管理员运行）
Write-Host "=== 关闭旧的 QQ / NapCat 进程 ===" -ForegroundColor Yellow
taskkill /F /IM QQ.exe 2>$null
taskkill /F /IM NapCatWinBootMain.exe 2>$null
Start-Sleep -Seconds 2

Write-Host "=== 启动 NapCat ===" -ForegroundColor Cyan
Set-Location "D:\agent\napcat_manual\napcat"
& "D:\agent\napcat_manual\napcat\launcher.bat"
Write-Host "NapCat 进程已退出 (exit=$LASTEXITCODE)" -ForegroundColor Yellow
pause
