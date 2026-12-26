# Luna — Standalone Distribution Portability Audit

**Audit Date:** 2026-12-26  
**Audited Commit:** `992c208`  
**Audited Artifact:** `D:\Project\Luna\dist\Luna\` (`760.83 MB`)  
**Verdict:** **PARTIAL** *(Passes on the current machine from any working directory; **NOT** yet portable to a clean Windows machine without `D:\Project\Luna\venv` and Kokoro model files.)*

---

## 1. Packaged Directory Structure

Top-level layout of `dist/Luna/`:
- `dist/Luna/Luna.exe` (`46,443,889` bytes) — PyInstaller windowed GUI executable (`PyQt6 6.10.2`)
- `dist/Luna/_internal/` — Bundled Python `3.13` runtime and frozen dependencies:
  - `PyQt6/`, `faster_whisper/`, `ctranslate2/`, `edge_tts/`, `sounddevice/`, `_sounddevice_data/`, `_soundfile_data/`, `av/`, `scipy/`, `numpy/`, `sherpa_onnx`, etc.
  - `config/` (includes `voice_profiles.json`, `model_config.json`, `worker_runtime.json`)
  - `core/persona/`, `core/schemas/`
  - `ui/styles/`
  - `audio/voices/` (`Maddie.wav`, `Starling.wav`)
  - `audio/tts_worker.py`
  - `models/sherpa_kws/` (`bpe.model`, `encoder/decoder/joiner` `.onnx`, `tokens.txt`)
- `dist/Luna/workers/` — **DOES NOT EXIST** (`Test-Path dist\Luna\workers` = `False`)

---

## 2. Python Runtime Location

- **Main GUI (`Luna.exe`)**: Self-contained Python `3.13` inside `dist/Luna/_internal/`.
- **TTS Workers (`kokoro_onnx`, `xtts_v2`)**: **NOT bundled inside `dist/Luna/`.**
  - `dist/Luna/_internal/config/worker_runtime.json` contains:
    ```json
    {
        "project_root": "D:\\Project\\Luna",
        "python_exe": "D:\\Project\\Luna\\venv\\Scripts\\python.exe"
    }
    ```
  - Additionally, `D:\Project\Luna\venv\pyvenv.cfg` links to the host's Windows Store Python installation:
    `C:\Users\aryak\AppData\Local\Microsoft\WindowsApps\PythonSoftwareFoundation.Python.3.13_3.13.3824.0_x64__qbz5n2kfra8p0\python.exe`
  - On a clean machine without `D:\Project\Luna\venv`, `resolve_worker_command()` in `audio/tts_worker_client.py` will raise `FileNotFoundError`, causing Kokoro and XTTS to fall back to `edge_tts`.

---

## 3. External Dependency Inventory

| Dependency | Location / Reference | Impact on Clean Machine |
|---|---|---|
| Dev `venv` & repo path | `dist/Luna/_internal/config/worker_runtime.json` (`D:\Project\Luna\venv\Scripts\python.exe`, `D:\Project\Luna`) | Kokoro & XTTS workers fail to spawn without `D:\Project\Luna\venv` |
| System Store Python 3.13 | `D:\Project\Luna\venv\pyvenv.cfg` (`WindowsApps\PythonSoftwareFoundation.Python.3.13...`) | `venv` itself is not relocatable without the base Python 3.13 install |
| Hardcoded `F:\Luna Models` | `audio/tts_worker.py` (`F:\Luna Models\Kokoro`), `services/voiceover_service.py`, `services/music_generator.py` | Falls back to `~/Luna Models/...`; fails if models aren't present there |
| Magnitude CLI | `services/magnitude_lifecycle.py` (`PATH`, `~/.magnitude/`, `%LOCALAPPDATA%\Programs\Magnitude CLI\`) | Local LLM auto-start skipped if Magnitude CLI is not installed |
| CUDA 12.6 | Bundled inside `torch 2.11.0+cu126` wheels in `venv` | No system CUDA Toolkit required; requires NVIDIA driver for GPU (falls back to CPU) |
| Environment overrides | `LUNA_KOKORO_DIR`, `LUNA_TTS_WORKER_PYTHON`, `LUNA_KOKORO_WORKER`, `LUNA_XTTS_WORKER`, `TTS_HOME` | Optional overrides; not required for normal operation |

---

## 4. Model Availability & Paths

| Model / Asset | Status in `dist/Luna/` | Behavior on Clean Machine |
|---|---|---|
| Sherpa-ONNX KWS (`models/sherpa_kws/`) | **Bundled** (`dist/Luna/_internal/models/sherpa_kws/`) | Works offline out of the box |
| XTTS Speaker Samples (`Maddie.wav`, `Starling.wav`) | **Bundled** (`dist/Luna/_internal/audio/voices/`) | Works offline out of the box |
| XTTS v2 Weights (`coqui-tts`) | **Not bundled** | Auto-downloads to `%LOCALAPPDATA%\tts\tts_models--multilingual--multi-dataset--xtts_v2` on first use (requires internet + bundled worker runtime) |
| Kokoro ONNX (`kokoro-v1.0.onnx`, `voices-v1.0.bin`) | **Not bundled** (`dist/Luna/_internal/audio/models` does not exist) | **Fails with `FileNotFoundError`** in `tts_worker.py` unless manually placed in `~/Luna Models/Kokoro` or `LUNA_KOKORO_DIR` (no auto-download in `tts_worker.py`) |
| Edge TTS (`edge_tts`) | **Bundled** (`dist/Luna/_internal/edge_tts`) | Works online without local models |

---

## 5. Verification & Test Results

### Standalone Execution (`C:\Windows\Temp`, dev env vars cleared)
- Cleared `VIRTUAL_ENV`, `PYTHONPATH`, `PYTHONHOME`, `LUNA_USE_TTS_WORKER`, `LUNA_TTS_WORKER_PYTHON`, and stripped `D:\Project\Luna` from `PATH`.
- Launched `D:\Project\Luna\dist\Luna\Luna.exe` with `WorkingDirectory = C:\Windows\Temp`:
  - **GUI Startup**: `ALIVE=True`, `crash.log` empty.
  - **Sherpa-ONNX Wake-Word**: Initialized (`sherpa-onnx KWS initialized`, `Audio capture active | device=12 | native_sr=48000 Hz`, `State INITIALIZING -> IDLE_LISTENING`).
  - **Shutdown**: Clean termination.

### Isolated Worker & Profile Verification (`tests/test_tts_worker.py` + Benchmark)
*(Executed using the same `venv` runtime referenced by `worker_runtime.json`)*
- **Kokoro ONNX (`kokoro_heart`, `kokoro_bella`, `kokoro_nicole`, `kokoro_sarah`, `kokoro_emma`)**: All 5 synthesized locally at 24 kHz (`778–971 ms`).
- **XTTS v2 (`xtts_maddie`, `xtts_starling`)**: Synthesized locally on CUDA (`2047 ms`, `1420 ms`).
- **Worker Concurrency & Crash Recovery**: 3 concurrent requests passed; killed worker PID mid-session and verified automatic restart + synthesis recovery.
- **No Silent Edge Fallback**: Verified `TextToSpeech` routes `kokoro_onnx` and `xtts_v2` locally without calling `_try_edge_tts`.

---

## 6. Remaining Portability Issues (Blockers Before Installer)

1. **No self-contained worker Python runtime inside `dist/Luna/`**: `worker_runtime.json` points to `D:\Project\Luna\venv\Scripts\python.exe`, which itself depends on the host's Windows Store Python 3.13. A standalone embedded/portable Python runtime (or isolated worker venv/bundle) must live inside `dist/Luna/workers/` so `Luna.exe` does not depend on `D:\Project\Luna`.
2. **Kokoro ONNX model auto-download missing in `tts_worker.py`**: Unlike XTTS v2, `_KokoroBackend` does not auto-download `kokoro-v1.0.onnx` / `voices-v1.0.bin` into `%LOCALAPPDATA%\Luna\models\kokoro` (or `~/Luna Models/Kokoro`) when missing.
3. **Optional External Tools**: `Magnitude CLI` (`magnitude.exe`) is external to `dist/Luna/` (though Luna gracefully falls back to cloud providers when absent).

---

## 7. Verdict: **PARTIAL**

The standalone GUI, Sherpa-ONNX wake-word detection, Edge TTS, and IPC worker architecture work reliably from any working directory on this machine, **but `dist/Luna/` is not yet portable to a clean Windows machine** because the TTS worker Python runtime (`worker_runtime.json` → `D:\Project\Luna\venv`) and Kokoro ONNX model files (`F:\Luna Models\Kokoro`) reside outside `dist/Luna/`.
