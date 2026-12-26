# Build Luna standalone Windows executable using PyInstaller
# Prerequisite: .\venv\Scripts\python.exe -m pip install pyinstaller

$ErrorActionPreference = "Stop"

.\venv\Scripts\pyinstaller.exe --noconfirm --clean Luna.spec
