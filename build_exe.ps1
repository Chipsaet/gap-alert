param(
    [switch]$KeepBuild
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

if (-not (Test-Path "assets\app.ico")) {
    throw "assets\app.ico پیدا نشد."
}

python -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --noupx `
    --name "OverlapGapAlarm" `
    --icon "assets\app.ico" `
    --add-data "assets\app.ico;assets" `
    --hidden-import "numpy" `
    --version-file "version_info.txt" `
    main.py

if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller با خطا تمام شد."
}

Copy-Item "dist\OverlapGapAlarm.exe" ".\OverlapGapAlarm.exe" -Force
Write-Host "ساخته شد: $Root\OverlapGapAlarm.exe"

if (-not $KeepBuild) {
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue "build"
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue "dist"
    Remove-Item -Force -ErrorAction SilentlyContinue "OverlapGapAlarm.spec"
}
