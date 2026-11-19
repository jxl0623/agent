Write-Host "添加 Windows Defender 排除项..." -ForegroundColor Yellow
Add-MpPreference -ExclusionPath "D:\QQ.exe"
Add-MpPreference -ExclusionPath "d:\agent\napcat_manual\napcat"
Add-MpPreference -ExclusionPath "D:\versions\9.9.31-49738"
Write-Host "排除项添加完成" -ForegroundColor Green

Write-Host ""
Write-Host "关闭所有 QQ 进程..." -ForegroundColor Yellow
taskkill /F /IM QQ.exe 2>$null
Start-Sleep -Seconds 2

Write-Host ""
Write-Host "启动 NapCat..." -ForegroundColor Yellow
Set-Location "d:\agent\napcat_manual\napcat"
& ".\launcher.bat"
