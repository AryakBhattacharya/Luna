# Luna — Final Local-First Reliability Audit

**Date:** 2026-12-26  
**Target Machine:** Developer Windows PC (`D:\Project\Luna\dist\Luna\`)  
**Objective:** Local-first operation reusing existing model collections without duplication or manual intervention.

---

## 1. Existing Model Storage Architecture (Verified)

| Model / Runtime | Existing Location Reused | Managed Fallback Location | Duplicate Download Prevented? |
|---|---|---|---|
| **Kokoro ONNX** (`kokoro-v1.0.onnx`, `voices-v1.0.bin`) | `F:\Luna Models\Kokoro\` | `%LOCALAPPDATA%\Luna\models\kokoro\` | **Yes** (`get_kokoro_dir()` & `_KokoroBackend._find_files()` check `F:\Luna Models\Kokoro` first) |
| **ComfyUI** | `F:\Luna Models\ComfyUI\` | `COMFYUI_DIR` env override | **Yes** (untouched) |
| **XTTS v2 Weights** (`1.87 GB` `model.pth` + `config.json` + `vocab.json` + `speakers_xtts.pth`) | `C:\Users\aryak\.cache\huggingface\hub\models--tts-hub--XTTS-v2\snapshots\*\` | `%LOCALAPPDATA%\Luna\models\xtts\` | **Yes** (`resolve_existing_xtts_dir()` checks HF Hub cache & `TTS_HOME`, loads with `HF_HUB_OFFLINE=1`) |
| **XTTS Speaker Samples** | `dist\Luna\_internal\audio\voices\` (`Maddie.wav`, `Starling.wav`) | Bundled | **Yes** |
| **Sherpa-ONNX KWS** | `dist\Luna\_internal\models\sherpa_kws\` | Bundled | **Yes** |
| **Magnitude CLI** (`0.3.53`) | `dist\Luna\runtime\magnitude\magnitude.exe` (bundled) | `PATH` / `%LOCALAPPDATA%\Programs\Magnitude CLI\` / `~/.magnitude/cli/` | **Yes** |
| **HuiHui 9B** (`Q4_K_M.gguf` + `mmproj-Q8_0.gguf`, `6.25 GB`) | `D:\magnitude\models\hub\models--mradermacher--Huihui-Qwen3.5-9B-abliterated-GGUF\snapshots\419ca34f424adbd9276c09e0271cb6b718e8da1d\` (via `C:\Users\aryak\.magnitude\config.json`) | `%LOCALAPPDATA%\Luna\models\magnitude\` | **Yes** (reused directly by bundled `magnitude.exe`) |

---

## 2. Gap Remediation Summary

- **Gap 1 (XTTS Installation vs. Synthesis)**:
  - Separated model discovery/installation (`resolve_existing_xtts_dir()`, `ensure_xtts_model()` with `.xtts_download.lock` and 2 GB disk-space check) from synthesis in `services/model_manager.py` and `audio/tts_worker.py`.
  - Increased `TTSWorkerClient.warm()` timeout to `300s` (separate from `45s`/`120s` synthesis timeouts).
  - Fixed `_XTTSBackend._resolve_local_xtts_dir()` to discover Coqui TTS 0.28.0's Hugging Face Hub cache (`models--tts-hub--XTTS-v2/snapshots/*`) so existing weights are reused with `HF_HUB_OFFLINE=1`.
- **Gap 2 (HuiHui 9B & Magnitude Integration)**:
  - Verified bundled `dist\Luna\runtime\magnitude\magnitude.exe` (`0.3.53`) discovers the existing `6.25 GB` HuiHui 9B model (`models list`) and serves real conversational inference via `LLMClient`.
- **Gap 3 (Runtime Footprint)**:
  - `dist\Luna\` total size: **`5,829.5 MB`**
    - `workers\`: **`4,719.3 MB`** (`torch` `3,935.7 MB` incl. CUDA 12.6 DLLs, `llvmlite` `102.2 MB`, `scipy` `85.6 MB`, `av.libs` `64.2 MB`, `transformers` `49.7 MB`, `pandas` `36.4 MB`, `onnxruntime` `35.0 MB`, `sherpa_onnx` `30.9 MB`)
    - `_internal\`: **`716.6 MB`** (PyQt6, `faster_whisper`, `ctranslate2`, `scipy`, `sherpa_onnx`, etc.)
    - `runtime\magnitude\`: **`349.4 MB`**
    - `Luna.exe`: **`44.3 MB`**
  - Excluded `sherpa_onnx` (`30.9 MB`) and `av` (`64.2 MB`) from future `scripts/prepare_worker_runtime.ps1` runs (`~95 MB` reduction with zero functional loss).

---

## 3. Validation Matrix

| Category | Test | Result | Evidence / Notes |
|---|---|---|---|
| **Application** | Launch `Luna.exe --minimized` from `C:\Windows\System32`, `C:\Windows\Temp`, `D:\Project\Luna` | **PASS** | `ALIVE=True` across all 3 CWDs; `MediaJobStore`/`VideoStudioStore`/`GenerationLogger` resolve to `%LOCALAPPDATA%\Luna\core\state`; `SYS32_CORE_EXISTS=False`, `ORPHAN_LUNA=0`, `crash.log` empty |
| **Application** | Windows reboot & automatic login startup | **NOT TESTED** | Verified `HKCU\...\Run` command (`"D:\Project\Luna\dist\Luna\Luna.exe" --minimized`) with `CWD=C:\Windows\System32`; physical Windows reboot requires user confirmation |
| **Application** | Clean shutdown & no orphan workers | **PASS** | `atexit` + `shutdown_all_tts_workers()` + `stop_magnitude_service()` |
| **Voice Input** | Sherpa-ONNX KWS & mic capture (`device=12`, `48000 Hz`) | **PASS** | `sherpa-onnx KWS initialized`, `State INITIALIZING -> IDLE_LISTENING` in `luna.log` |
| **Voice Input** | Post-wake-word STT (`faster_whisper` isolated worker on CUDA) | **PASS** | `STT_WARM` (`device=cuda`, `47.1 s`), `STT_TRANSCRIBE` (`671.7 ms`) from `C:\Windows\System32` via `dist\Luna\workers\python\python.exe`; `tests.test_stt_worker`: `1/1 OK` |
| **Voice Input** | Live spoken wake-word phrase detection & false-activation | **NOT TESTED** | Automated session has no physical microphone speech input |
| **Voice Output** | Kokoro ONNX (`kokoro_heart`, `bella`, `nicole`, `sarah`, `emma`) | **PASS** | All 5 synthesized at 24 kHz (`778–971 ms` via worker; `bf_emma` `147,628` bytes from `C:\Temp\Luna Portable Test\`) |
| **Voice Output** | XTTS `Maddie` & `Starling` via `dist\Luna\workers\python\python.exe` | **PASS** | Warm `69.1 s` (CUDA), `Maddie.wav` `2154.6 ms` (`164,944` B), `Starling.wav` `871.4 ms` (`159,824` B) |
| **Voice Output** | Edge TTS fallback (`edge_ava`, `edge_jenny`, `edge_sonia`) | **PASS** | Synthesized `66816` / `84672` / `85824` samples @ 24 kHz |
| **Voice Output** | Worker concurrency & crash recovery | **PASS** | `tests.test_tts_worker`: 3 concurrent requests + killed PID mid-session recovered cleanly |
| **Local LLM** | Bundled Magnitude CLI + HuiHui 9B real conversation | **PASS** | `LLMClient.generate_response()` returned `'LUNA_HUIHUI_OK'`, `local_llm_calls=1`, `external_llm_calls=0`, `ttft_ms=60670.6` |
| **Regression** | `tests.test_model_manager`, `tests.test_local_first_gaps`, `tests.test_tts_worker`, `tests.test_cache_and_logging` | **PASS** | `test_model_manager` + `test_local_first_gaps`: `6/6 OK`; `test_tts_worker`: `4/4 OK`; `test_cache_and_logging`: `7/7 OK` |

---

## 4. Remaining Limitations

1. **Live physical microphone wake-word utterance**: Initialization and audio stream recovery are verified in logs; live acoustic trigger accuracy requires speaking into the microphone interactively.
2. **CUDA footprint**: `torch 2.11.0+cu126` accounts for `3.94 GB` of `dist/Luna/` to preserve GPU acceleration for XTTS v2.
