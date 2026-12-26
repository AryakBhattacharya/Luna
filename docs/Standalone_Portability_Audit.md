# Luna — Standalone Distribution Portability Audit (Post-Remediation)

**Audit Date:** 2026-12-26  
**Audited Distribution:** `D:\Project\Luna\dist\Luna\` (`5,829.5 MB`)  
**Verdict:** **PARTIAL** *(All runtime and packaging dependencies on `D:\Project\Luna\venv`, Windows Store Python, and external `Magnitude CLI` have been eliminated and verified; clean-environment Kokoro, Sherpa-ONNX, and GUI passed from `C:\Temp\Luna Portable Test\`, while first-run 1.8 GB XTTS cold download exceeded the 120s socket timeout and clean-profile 6.25 GB HuiHui 9B pull remains to be verified end-to-end.)*

---

## 1. Runtime Packaging Approach

- **Main GUI (`dist/Luna/Luna.exe`)**: PyInstaller `--onedir` windowed bundle (`PyQt6 6.10.2`, `faster_whisper 1.2.1`, `ctranslate2 4.7.1`, `sherpa-onnx-core 2.0.4`, `edge-tts 7.4.2`, `scipy 1.17.1`, `numpy 2.4.3`, `sounddevice 0.5.5`).
  - `main.py` halts `onnxruntime` only in the frozen GUI process (`sys.modules.setdefault("onnxruntime", None)`) to prevent `PyQt6` (`MSVCP140.dll 14.26`) vs `onnxruntime` (`14.44`) DLL collisions.
- **Isolated TTS Worker Runtime (`dist/Luna/workers/python/`)**:
  - Built by `scripts/prepare_worker_runtime.ps1` using the official **Python 3.13.12 embeddable zip** (`python-3.13.12-embed-amd64.zip`) + `python313._pth` (`import site`).
  - Contains `torch 2.11.0+cu126`, `torchaudio 2.11.0+cu126`, `coqui-tts 0.28.0`, `kokoro-onnx 0.6.1`, `onnxruntime 1.24.4`, `soundfile`, `scipy`, `numpy` — **without** `PyQt6` or `pyvenv.cfg`.
  - `worker_runtime.json` (`D:\Project\Luna\venv\Scripts\python.exe`) has been **removed**.
- **Local LLM Inference Runtime (`dist/Luna/runtime/magnitude/`)**:
  - Bundles Apache-2.0 `magnitude.exe`, `magnitude-service.exe`, `magnitude-launcher.exe`, `desktop-host.node`, and `LICENSE`.
  - `services/magnitude_lifecycle.py` prefers the bundled `runtime/magnitude/magnitude.exe` before falling back to `PATH` or user-installed paths.

---

## 2. Resource, Configuration & Model Paths

| Component | Storage Location | Management / Behavior |
|---|---|---|
| Bundled read-only resources | `dist/Luna/_internal/` (`config/`, `core/persona/`, `ui/styles/`, `audio/voices/`, `models/sherpa_kws/`) | Resolved via `utils.paths.resource_path()` |
| Persistent user data & logs | `%LOCALAPPDATA%\Luna\` (`logs/`, `core/state/`, `config/`) | Resolved via `utils.paths.app_data_path()` (Program Files safe) |
| Kokoro ONNX (`kokoro-v1.0.onnx`, `voices-v1.0.bin`) | `%LOCALAPPDATA%\Luna\models\kokoro\` (or `LUNA_KOKORO_DIR` / `F:\Luna Models\Kokoro` / `~/Luna Models/Kokoro`) | `services/model_manager.py` (`ensure_kokoro_models`) downloads with `.part` resume, disk-space check, and atomic `os.replace` |
| XTTS v2 weights | `%LOCALAPPDATA%\Luna\models\xtts\` (also checks `%LOCALAPPDATA%\tts`) | Auto-downloads on first synthesis via `TTS_HOME` |
| XTTS speaker samples | `dist/Luna/_internal/audio/voices/` (`Maddie.wav`, `Starling.wav`) | Bundled |
| Sherpa-ONNX KWS | `dist/Luna/_internal/models/sherpa_kws/` | Bundled |
| HuiHui 9B (`Q4_K_M.gguf` + `mmproj-Q8_0.gguf`, `6.25 GB`) | Managed via `services/model_manager.py` (`get_magnitude_model_status`, `pull_magnitude_model`, `7 GB` disk check) | Uses Magnitude CLI (`magnitude models pull`) |

---

## 3. Licensing & Redistribution Considerations

- **Magnitude CLI**: Apache License 2.0 (`dist/Luna/runtime/magnitude/LICENSE` included).
- **Python 3.13 Embeddable**: PSF License (redistributable).
- **Kokoro ONNX**: Official GitHub release (`thewh1teagle/kokoro-onnx` `model-files-v1.0`), downloaded on demand rather than bundled in the installer.
- **Coqui XTTS v2**: Coqui Public Model License (`COQUI_TOS_AGREED=1` / user-side first-run download, not bundled).
- **HuiHui Qwen3.5 9B Abliterated GGUF**: Multi-gigabyte (`6.25 GB`) Hugging Face weights (`mradermacher/Huihui-Qwen3.5-9B-abliterated-GGUF`), downloaded on demand rather than bundled.

---

## 4. Clean-Environment Test Results

Tested from **`C:\Temp\Luna Portable Test\`** (path containing spaces, outside `D:\Project\Luna`) with `WorkingDirectory = C:\Windows\Temp` and `VIRTUAL_ENV`, `PYTHONPATH`, `PYTHONHOME`, `LUNA_USE_TTS_WORKER`, `LUNA_TTS_WORKER_PYTHON`, and `D:\Project\Luna` stripped from `PATH`:

| Test | Result | Evidence |
|---|---|---|
| Standalone GUI startup & tray | **PASS** | `PORTABLE_GUI_ALIVE=True`, `Starting minimized to tray`, `crash.log` empty |
| Sherpa-ONNX wake-word & mic capture | **PASS** | `sherpa-onnx KWS initialized`, `Audio capture active \| device=12 \| native_sr=48000 Hz`, `IDLE_LISTENING` |
| Bundled `workers/python/python.exe` imports | **PASS** | `ort: 1.24.4`, `torch: 2.11.0+cu126 cuda: True` from `C:\Windows\Temp` |
| Kokoro ONNX via bundled worker | **PASS** | `kokoro_resp: True 24000 147628` (`bf_emma`) |
| Bundled `runtime/magnitude/magnitude.exe` present | **PASS** | `mag_exists: True` |
| Unit & integration suites (`test_model_manager`, `test_cache_and_logging`, `test_tts_worker`) | **PASS** | `15/15` tests passed (`OK` in `82.4s`), including crash recovery, concurrency, Kokoro, and XTTS Maddie/Starling |
| XTTS v2 clean-dir cold download via bundled worker | **TIMEOUT** | Started downloading XTTS v2 into `%LOCALAPPDATA%\Luna\models\xtts\tts\tts_models--multilingual--multi-dataset--xtts_v2` and hit the 120s socket timeout before the 1.8 GB download completed |
| HuiHui 9B clean-profile pull | **UNVERIFIED** | `pull_magnitude_model()` implemented and unit-tested (`test_model_manager`), but 6.25 GB pull not executed in an isolated user profile |

---

## 5. Remaining Limitations

1. First-run XTTS v2 download (`~1.8 GB`) can exceed the 120s synthesis socket timeout on slower connections; warm/pre-download should be completed before first synthesis or given a longer timeout.
2. Total `dist/Luna/` footprint is `~5.83 GB` primarily due to `torch 2.11.0+cu126` CUDA libraries in `workers/python/Lib/site-packages`.
3. Clean-machine validation on a separate Windows VM without `C:\Users\aryak\.magnitude\cache` has not been run yet.
