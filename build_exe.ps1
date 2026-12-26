# Build Luna standalone Windows executable using PyInstaller
# Prerequisite: .\venv\Scripts\python.exe -m pip install pyinstaller

$ErrorActionPreference = "Stop"

.\venv\Scripts\pyinstaller.exe --noconfirm --clean Luna.spec

# Record isolated Python worker runtime path for out-of-process Kokoro & XTTS workers
$workerCfgDir = Join-Path $PSScriptRoot "dist\Luna\_internal\config"
if (Test-Path $workerCfgDir) {
    $venvPython = (Resolve-Path (Join-Path $PSScriptRoot "venv\Scripts\python.exe")).Path
    $projRoot = (Resolve-Path $PSScriptRoot).Path
    @{
        python_exe   = $venvPython
        project_root = $projRoot
    } | ConvertTo-Json | Set-Content -Path (Join-Path $workerCfgDir "worker_runtime.json") -Encoding UTF8
}
