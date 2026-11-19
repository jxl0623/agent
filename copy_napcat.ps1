$ErrorActionPreference = "Stop"
try {
    $losaDi = "D:\versions\9.9.31-49738\resources\app\losa"
    if (!(Test-Path $losaDir)) {
        New-Item -Path $losaDir -ItemType Directory -Force | Out-Null
        Write-Host "Created losa directory"
    }
    
    Copy-Item "D:\agent\napcat_manual\napcat\napcat.mjs" "$losaDir\NapCat.js" -Force
    Write-Host "Copied NapCat.js successfully"
    
    Get-ChildItem $losaDir
} catch {
    Write-Host "Error: $_" -ForegroundColor Red
}
pause
