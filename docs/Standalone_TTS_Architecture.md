# Standalone TTS & Wake-Word Architecture

## 1. Root Cause of Windows DLL Access Violations

In the single-process PyInstaller bundle (`dist/Luna/Luna.exe`), loading `onnxruntime` or `torch` alongside `PyQt6` caused native Windows access violations (`0xC0000005`):

1. **ONNX Runtime (`onnxruntime_pybind11_state.pyd`)**:
   - `PyQt6` bundles `MSVCP140.dll` (`14.26.28720.3`) in `PyQt6/Qt6/bin/`, while `onnxruntime 1.24.4` is compiled against `MSVCP140.dll` (`14.44.35208.0`).
   - Once `PyQt6` loads, `onnxruntime_pybind11_state.pyd` fails DLL initialization (`ImportError` in `venv`, native access violation in the frozen bundle).
   - Replacing `PyQt6`'s `MSVCP140.dll` with `14.44` caused `Qt6Core.dll` (`6.10.2.0`) to abort (`0xc0000409`).
2. **PyTorch / Coqui XTTS (`c10.dll`)**:
   - `torch 2.11.0+cu126` triggers access violations in PyInstaller's `isolated._child.py` analysis on Windows and adds several GB of CUDA/MKL binaries.

## 2. Out-of-Process Isolated Worker Architecture

```
PyQt6 GUI (Luna.exe)
  ├── Sherpa-ONNX Wake-Word (in-process, self-contained C++ runtime)
  ├── Edge TTS / pyttsx3 (in-process)
  ├── TextToSpeech (audio/tts.py)
  │     └── TTSWorkerClient (audio/tts_worker_client.py)
  │           ├── [TCP 127.0.0.1:0 + token] ──▶ Kokoro Worker (audio/tts_worker.py --engine kokoro_onnx)
  │           └── [TCP 127.0.0.1:0 + token] ──▶ XTTS Worker   (audio/tts_worker.py --engine xtts_v2)
```

- **Isolation**: `main.py` sets `sys.modules.setdefault("onnxruntime", None)` only in the frozen GUI process so `PyQt6` never collides with `onnxruntime`, while `TTSWorkerClient` spawns separate Python worker processes (free of `PyQt6` DLLs) for `kokoro_onnx` and `xtts_v2`.
- **IPC**: Length-prefixed JSON over `127.0.0.1:0` with a per-process 128-bit auth token; synthesized float32 PCM is exchanged via temp WAV files.
- **Lifecycle**: Startup handshake (`READY port=... pid=...`), `ping()` health checks, per-request timeouts (`30s` Kokoro, `120s` XTTS), automatic restart on crash/timeout, parent-PID watchdog, and graceful `shutdown()` on app exit.

## 3. Dependency & Runtime Requirements

Verified working `venv` versions:
- `PyQt6` `6.10.2` (`PyQt6-Qt6` `6.10.2`)
- `torch` `2.11.0+cu126`, `torchaudio` `2.11.0+cu126` (CUDA `12.6`)
- `coqui-tts` `0.28.0` (`coqui-tts-trainer` `0.4.0`)
- `kokoro-onnx` `0.6.1`, `onnxruntime` `1.24.4`
- `sherpa-onnx-core` `2.0.4`
- `faster-whisper` `1.2.1`, `ctranslate2` `4.7.1`
- `edge-tts` `7.4.2`, `sounddevice` `0.5.5`, `av` `17.0.0`, `scipy` `1.17.1`, `numpy` `2.4.3`

Packaging (`Luna.spec` + `build_exe.ps1`):
- Bundles `models/sherpa_kws` and `audio/tts_worker.py`.
- Includes `scipy` (required by `audio/audio_capture.py` `resample_poly`).
- Writes `dist/Luna/_internal/config/worker_runtime.json` pointing to the isolated Python runtime.

## 4. Validation & Benchmark Results (CLI vs. Worker)

| Engine / Profile | CLI Warm / Synth (ms) | Worker Warm / Synth (ms) | Output Samples @ 24 kHz |
|---|---:|---:|---:|
| `kokoro_onnx` warm | 937.4 | 1322.8 | — |
| `xtts_v2` warm (CUDA) | 18567.7 | 18700.1 | — |
| `xtts_maddie` | 2930.4 | 2047.1 | 61184 / 65536 |
| `xtts_starling` | 1511.2 | 1419.5 | 58880 / 67840 |
| `kokoro_heart` | 1479.8 | 876.0 | 51648 / 51648 |
| `kokoro_bella` | 827.3 | 778.4 | 56568 / 56568 |
| `kokoro_nicole` | 967.5 | 970.5 | 73010 / 73010 |
| `kokoro_sarah` | 766.3 | 792.6 | 50643 / 50643 |
| `kokoro_emma` | 851.7 | 888.6 | 54467 / 54467 |
| `edge_ava` | 1655.9 | 1046.4 | 66816 / 66816 |
| `edge_jenny` | 1377.7 | 1018.8 | 84672 / 84672 |
| `edge_sonia` | 2462.8 | 1256.6 | 85824 / 85824 |

- `tests.test_tts_worker`: 4/4 passed (all Kokoro voices, XTTS Maddie/Starling, concurrent requests, crash recovery, and local routing without Edge fallback).
- Standalone `Luna.exe` launched from `C:\Windows\Temp`: `ALIVE=True`, `sherpa_onnx` wake-word initialized (`IDLE_LISTENING`), `crash.log` empty.
