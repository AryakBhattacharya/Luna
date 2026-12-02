# Build Luna standalone Windows executable using PyInstaller
# Prerequisite: .\venv\Scripts\python.exe -m pip install pyinstaller

.\venv\Scripts\pyinstaller.exe `
  --noconfirm `
  --windowed `
  --name "Luna" `
  --add-data "config;config" `
  --add-data "core/persona;core/persona" `
  --add-data "core/schemas;core/schemas" `
  --add-data "ui/styles;ui/styles" `
  --add-data "audio/voices;audio/voices" `
  main.py
