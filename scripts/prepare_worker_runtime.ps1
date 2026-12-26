<#
.SYNOPSIS
Creates a self-contained, relocatable Python 3.13 embeddable runtime for Luna's
out-of-process TTS workers (Kokoro ONNX & Coqui XTTS v2) without PyQt6 or any
dependency on D:\Project\Luna\venv or Windows Store Python.
#>
param(
    [string]$TargetDir = "$PSScriptRoot\..\dist\Luna\workers\python",
    [string]$VenvSitePackages = "$PSScriptRoot\..\venv\Lib\site-packages",
    [string]$PythonVersion = "3.13.12"
)

$ErrorActionPreference = "Stop"

$repoRoot = (Resolve-Path "$PSScriptRoot\..").Path
$cacheDir = Join-Path $repoRoot "build\cache"
New-Item -ItemType Directory -Force -Path $cacheDir | Out-Null

$zipName = "python-$PythonVersion-embed-amd64.zip"
$zipPath = Join-Path $cacheDir $zipName
$zipUrl = "https://www.python.org/ftp/python/$PythonVersion/$zipName"

if (-not (Test-Path $zipPath)) {
    Write-Host "Downloading $zipUrl ..."
    Invoke-WebRequest -Uri $zipUrl -OutFile $zipPath -UseBasicParsing
}

if (Test-Path $TargetDir) {
    Remove-Item $TargetDir -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $TargetDir | Out-Null

Write-Host "Extracting $zipName to $TargetDir ..."
Expand-Archive -Path $zipPath -DestinationPath $TargetDir -Force

# Enable site-packages in python313._pth so Lib\site-packages is loaded cleanly
$pthFile = Join-Path $TargetDir "python313._pth"
@"
python313.zip
.
Lib\site-packages
import site
"@ | Set-Content -Path $pthFile -Encoding ASCII

$targetSite = Join-Path $TargetDir "Lib\site-packages"
New-Item -ItemType Directory -Force -Path $targetSite | Out-Null

# Copy packages from venv\Lib\site-packages excluding GUI/dev-only packages
# (PyQt6, PyInstaller, pytest, faster_whisper, etc.) and __pycache__
$excludePrefixes = @(
    "PyQt6",
    "PyInstaller",
    "pyinstaller",
    "pip",
    "setuptools",
    "wheel",
    "altgraph",
    "pefile",
    "pywin32",
    "win32",
    "pythonwin",
    "comtypes",
    "pycaw",
    "faster_whisper",
    "ctranslate2",
    "sherpa_onnx",
    "av",
    "pygetwindow",
    "pyscreeze",
    "pymsgbox",
    "pytweening",
    "mouseinfo",
    "pyrect",
    "pyautogui",
    "PIL",
    "pillow",
    "matplotlib",
    "openpyxl",
    "docx",
    "python_docx",
    "pypdf",
    "google",
    "googleapiclient",
    "google_auth",
    "mcp",
    "playwright",
    "yt_dlp",
    "curl_cffi"
)

Write-Host "Populating isolated worker site-packages (excluding PyQt6/dev packages)..."
$items = Get-ChildItem -Path $VenvSitePackages
foreach ($item in $items) {
    $name = $item.Name
    if ($name -eq "__pycache__" -or $name.EndsWith(".egg-info")) {
        continue
    }
    $skip = $false
    foreach ($prefix in $excludePrefixes) {
        if ($name -like "$prefix*") {
            $skip = $true
            break
        }
    }
    if ($skip) { continue }

    $dest = Join-Path $targetSite $name
    if ($item.PSIsContainer) {
        robocopy $item.FullName $dest /E /XD __pycache__ /NFL /NDL /NJH /NJS /NC /NS /NP | Out-Null
        if ($LASTEXITCODE -ge 8) {
            throw "robocopy failed for $($item.FullName) with exit code $LASTEXITCODE"
        }
    } else {
        Copy-Item -Path $item.FullName -Destination $dest -Force
    }
}

Write-Host "Worker Python runtime ready at $TargetDir"
