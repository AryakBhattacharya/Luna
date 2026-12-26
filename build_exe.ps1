# Build Luna standalone Windows executable using PyInstaller
# Prerequisite: .\venv\Scripts\python.exe -m pip install pyinstaller

$ErrorActionPreference = "Stop"

.\venv\Scripts\pyinstaller.exe --noconfirm --clean Luna.spec

# Package self-contained embeddable Python 3.13 worker runtime for Kokoro & XTTS
& "$PSScriptRoot\scripts\prepare_worker_runtime.ps1" -TargetDir "$PSScriptRoot\dist\Luna\workers\python"

# Bundle Apache-2.0 Magnitude CLI inference runtime if installed on the build host
$magTarget = Join-Path $PSScriptRoot "dist\Luna\runtime\magnitude"
$magCliRoot = Join-Path $env:USERPROFILE ".magnitude\cli"
$magSource = $null
if (Test-Path $magCliRoot) {
    $latest = Get-ChildItem $magCliRoot -Directory | Sort-Object Name -Descending | Select-Object -First 1
    if ($latest -and (Test-Path (Join-Path $latest.FullName "magnitude.exe"))) {
        $magSource = $latest.FullName
    }
}
if ($magSource) {
    New-Item -ItemType Directory -Force -Path $magTarget | Out-Null
    foreach ($f in @("magnitude.exe", "magnitude-service.exe", "magnitude-launcher.exe", "desktop-host.node", "LICENSE")) {
        $src = Join-Path $magSource $f
        if (Test-Path $src) {
            Copy-Item -Path $src -Destination (Join-Path $magTarget $f) -Force
        }
    }
    Write-Host "Bundled Magnitude CLI runtime from $magSource"
}
