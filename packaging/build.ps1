# Builds the Windows app and both installers.
#   powershell -ExecutionPolicy Bypass -File packaging\build.ps1 [-Version 1.2.0] [-Python path\to\python.exe]
# Needs: Python 3.10+ with the packages in requirements.txt plus pyinstaller, and Inno Setup 6.
# Output: dist\installers\DailyBrief-Setup.exe and DailyBrief-Setup-with-Widget.exe
param(
    [string]$Version = "1.0.0",
    [string]$Python = "python"
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

Write-Host "1/3  Freezing the app with PyInstaller..."
New-Item -ItemType Directory -Force build | Out-Null
Set-Content -Path "build\version.txt" -Value $Version -Encoding ascii
& $Python -m PyInstaller --noconfirm --clean --windowed --name DailyBrief `
    --icon "$root\icon.ico" `
    --add-data "$root\app_ui.html;." --add-data "$root\widget.html;." `
    --add-data "$root\build\version.txt;." `
    --add-data "$root\sources.json;." --add-data "$root\app_settings.json;." `
    --add-data "$root\impact_playbooks.json;." `
    --add-data "$root\icon.ico;." --add-data "$root\assets\icon.png;assets" `
    --collect-all winrt `
    --distpath dist --workpath build\pyinstaller --specpath build `
    "$root\app.py"
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

$iscc = @(
    (Get-Command iscc.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source),
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 (ISCC.exe) not found. Install it: winget install JRSoftware.InnoSetup" }

Write-Host "2/3  Building DailyBrief-Setup.exe..."
& $iscc /Qp "/DAppVersion=$Version" "/DWidget=0" packaging\DailyBrief.iss
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }

Write-Host "3/3  Building DailyBrief-Setup-with-Widget.exe..."
& $iscc /Qp "/DAppVersion=$Version" "/DWidget=1" packaging\DailyBrief.iss
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }

Get-ChildItem dist\installers | Format-Table Name, @{n = "MB"; e = { [math]::Round($_.Length / 1MB, 1) } }
