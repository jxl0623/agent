$ErrorActionPreference = "Stop"

Write-Host "正在修复 NapCat 文件..." -ForegroundColor Yellow

# 关闭所有 QQ
taskkill /F /IM QQ.exe 2>$null
Start-Sleep -Seconds 2

# 创建 losa 目录
$losaDir = "D:\versions\9.9.31-49738\resources\app\losa"
if (!(Test-Path $losaDir)) {
    New-Item -Path $losaDir -ItemType Directory -Force | Out-Null
    Write-Host "创建 losa 目录成功" -ForegroundColor Green
}

# 复制 NapCat 文件
try {
    Copy-Item "D:\agent\napcat_manual\napcat\napcat.mjs" "$losaDir\NapCat.js" -Force
    Write-Host "复制 NapCat.js 成功" -ForegroundColor Green
    
    Copy-Item "D:\agent\napcat_manual\napcat\loadNapCat.js" "$losaDir\loadNapCat.js" -Force
    Write-Host "复制 loadNapCat.js 成功" -ForegroundColor Green
    
    Write-Host ""
    Write-Host "文件修复完成！现在可以启动 NapCat 了" -ForegroundColor Cyan
} catch {
    Write-Host "复制失败: $_" -ForegroundColor Red
}

pause
