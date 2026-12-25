# Luna Wake-Word Detection System (Windows Desktop)

## 1. Architecture
Luna uses a local, always-on, two-stage Keyword Spotting (KWS) architecture powered by **`sherpa-onnx`** (`sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01` `int8` in `models/sherpa_kws/`):
1. **Continuous WASAPI Capture** (`audio/audio_capture.py`): `ContinuousAudioCapture` opens the selected or default Windows WASAPI microphone in shared mode at its native sample rate/channels, downmixes and polyphase-resamples to 16 kHz mono `float32`, and recovers automatically from device disconnects.
2. **Circular Pre-Roll Buffer** (`CircularAudioBuffer`): Retains 1.5–2.0s of recent audio in RAM (never written to disk) and hands pre/post-wake audio to `SpeechToText.listen(..., initial_audio=...)`.
3. **Exclusive Microphone Ownership** (`AudioOwnershipManager` / `MIC_OWNERSHIP`): Coordinates exclusive access between `WakeWordEngine` (`idle_wake`), `SpeechToText.listen` (`stt_listen`), and `watch_barge_in` (`barge_in`).
4. **Stage 1 & Stage 2 Detection** (`audio/wake_word.py`):
   - **Stage 1**: Silero VAD + RMS energy floor gates silence/hum (with a 400 ms hangover) so `sherpa-onnx` only decodes active speech frames. VAD never independently triggers Luna.
   - **Stage 2**: Verifies buffered speech continuity before transitioning `VERIFYING_WAKE_WORD -> VOICE_SESSION_ACTIVE`.
5. **8-State Machine**: `INITIALIZING`, `IDLE_LISTENING`, `POTENTIAL_WAKE_DETECTED`, `VERIFYING_WAKE_WORD`, `VOICE_SESSION_ACTIVE`, `RESPONSE_PLAYBACK`, `COOLDOWN`, `ERROR`.

## 2. Wake Phrases & Plug-and-Play Configuration
Configured in `config/wake_word_config.json` (or `%LOCALAPPDATA%\Luna\config\wake_word_config.json` when packaged) and in **Settings -> General & Voice**:
- **Primary default**: `Hey Luna` (enabled).
- **Default enabled aliases**: `Hey Luna`, `Hey Babe`, `Hey Bro`.
- **Single-word aliases** (`Luna`, `Babe`, `Bro`): Disabled by default because 1-word BPE prefixes match inside longer words (`"lunar"`, `"baby"`, `"brother"`), causing higher false activations (53.49 FA/hr in 35.9 min negative testing vs **0.00 FA/hr** for 2-word aliases). Users can still enable them in Settings.
- **Additional configurable aliases**: `Hello/Hi/Okay` + `Luna/Babe/Bro` + user-added custom phrases (BPE-tokenized automatically against `models/sherpa_kws/bpe.model` with zero training).

## 3. Optional Secondary Engine (`openWakeWord`)
`SharedBackboneKWS` (`openwakeword`) remains available if a user supplies custom trained `.onnx` models (`scripts/train_wake_word.py`).

## 4. Troubleshooting & Known Limitations
- **English BPE vocabulary**: Custom phrases must be English words/phrases supported by `models/sherpa_kws/bpe.model` and `tokens.txt` (non-English scripts show `Unsupported phrase`).
- **Single-word phrases**: Prefer 2-word phrases (`Hey Luna`, `Hey Babe`, `Hey Bro`) for minimal false activations.
- **Microphone access**: If capture fails, check Windows Privacy -> Microphone permissions and select the WASAPI input device in **Settings -> General & Voice -> Microphone**.
