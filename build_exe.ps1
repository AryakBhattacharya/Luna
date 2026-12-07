# Build Luna standalone Windows executable using PyInstaller
# Prerequisite: .\venv\Scripts\python.exe -m pip install pyinstaller

$ErrorActionPreference = "Stop"

.\venv\Scripts\pyinstaller.exe `
  --noconfirm `
  --clean `
  --windowed `
  --name "Luna" `
  --runtime-hook "rthook_torch_first.py" `
  --add-data "config;config" `
  --add-data "core/persona;core/persona" `
  --add-data "core/schemas;core/schemas" `
  --add-data "ui/styles;ui/styles" `
  --add-data "audio/voices;audio/voices" `
  --collect-all "faster_whisper" `
  --collect-all "ctranslate2" `
  --collect-all "sounddevice" `
  --collect-all "edge_tts" `
  --hidden-import "pycaw.pycaw" `
  --hidden-import "comtypes" `
  --hidden-import "googleapiclient.discovery" `
  --hidden-import "google_auth_oauthlib.flow" `
  main.py
