# Luna — Current Capabilities Inventory

*Grounded in repository inspection (`d:\Project\Luna`) as of 2026-12-20.*

---

## 1. Core Architecture & Orchestration
- **Entry Points**:
  - Primary GUI: `main.py` (PyQt6 desktop app, loads `torch` before `PyQt6` to avoid `c10.dll` `WinError 1114`, registers `Alt+Space` global hotkey via `HotkeyFilter`, manages `magnitude serve` lifecycle).
  - CLI: `cli_main.py` (auto-elevates on Windows, runs wake-word + STT + TTS loop).
- **Split-Brain LLM Client (`services/llm_client.py`, `config/model_config.json`)**:
  - Routes `conversation` (local Magnitude GGUF: `Huihui-Qwen3.5-35B-A3B-abliterated` / `9B`), `factual` (`gemini-3.1-flash-lite`), and `tool` (`gemini-3.1-flash-lite`) with automatic RAM/VRAM-aware fallback.
  - Supports per-session model overrides, streaming (`generate_response_stream`), vision (`analyze_image`), and `reasoning_effort` toggle.
- **Cognitive & Personality Engine (`engine/`)**:
  - `ConversationManager` (`engine/conversation_manager.py`): Orchestrates tool routing, conversation mode, session persistence, and background fact/reflection extraction.
  - `CognitiveEngine` (`engine/cognitive_engine.py`): 3-layer pipeline (`SurfaceLayer` reflex check, `DeepLayer` streaming with `[register:emotion]` speech segment parsing, `ReflectionLayer` background analysis).
  - `EvolutionEngine` (`engine/evolution_engine.py`): Bounded long-term personality drift (`dominance_level`, `trust_level`, `directive_success_rate`, `recent_resistance_level`, `proactivity_enabled`).
  - `DynamicStateManager` (`engine/dynamic_state.py`): Transient mood, tone, engagement, and topic tracking.
  - `CompanionProactivityManager` (`engine/proactivity_manager.py`): Frequency-gated (`off`/`low`/`balanced`/`high`) proactive check-ins with topic deduplication.
  - `ContextRelevanceFilter` (`engine/context_filter.py`): Controls when cross-session memories, profile background, facts, and location are injected.

---

## 2. Autonomous Agent & Tooling (40 Declared Tools)
- **`AgentLoop` (`engine/agent_loop.py`)**: Bounded Plan → Act → Observe → Verify loop (`max_steps=6`, configurable up to 15) with duplicate-call loop guard, cancellation, and `INSTANT_TOOLS` bypass.
- **3-Tier Risk & Approval (`engine/tool_tiers.py`)**:
  - **Tier 1 (Auto-run)**: Read-only & safe local helpers (`daily_briefing`, `get_system_info`, `web_search`, `file_search`, `file_read`, `file_list`, `grep_search`, `analyze_screen`, `take_screenshot`, `set_timer`, `remember_fact`, `knowledge_search`, `media_control`, `system_volume`, `system_brightness`, `calendar_list_events`, `drive_search_files`, `drive_download_file`, `gmail_list_emails`, `tasks_list`, `download_media`).
  - **Tier 2 (Scoped/Confirm)**: Local edits, shell, reversible Workspace writes (`file_write`, `file_edit`, `file_organize`, `run_shell`, `system_toggle`, `calendar_create_event`, `calendar_update_event`, `drive_upload_file`, `gmail_create_draft`, `tasks_add`, `tasks_update`, `tasks_complete`).
  - **Tier 3 (Explicit Approval)**: Irreversible/external actions (`gmail_send_email`, `file_delete`, `calendar_delete_event`, `system_power`).
- **Windows System & Desktop Control (`engine/tools/system_control.py`, `utils/app_indexer.py`)**:
  - Volume (`pycaw`), brightness (WMI), media keys, power actions, Wi-Fi/Bluetooth/Airplane toggles, app launch/close/focus, window management (`pygetwindow`), clipboard read/write, screenshot + vision analysis, file search, countdown timers (`TimerTool`), web search, system info.
- **Workspace & Shell (`engine/tools/workspace_tools.py`)**:
  - Scoped `file_read`, `file_write`, `file_list`, `file_organize`, `file_delete`, and timeout-bounded `run_shell` with protected-path and dangerous-command blocklists.
- **Google Workspace (`services/google_auth.py`, `google_calendar.py`, `google_gmail.py`, `google_drive.py`, `google_tasks.py`)**:
  - OAuth2 integration for Calendar, Gmail, Drive, Tasks, and aggregated `daily_briefing`.

---

## 3. Memory, Document Parsing & Local RAG
- **SQLite Persistence (`utils/memory_store.py`, `core/state/luna_memory.db`)**:
  - `sessions` (with `workspace_path`, `model_override`, `pinned`), `messages`, `facts`, `user_profile`, `linked_directories`, `memory_evidence`.
  - Knowledge Base tables: `knowledge_documents`, `knowledge_chunks`, and `knowledge_chunks_fts` (SQLite FTS5).
- **Document Parsing & Hybrid RAG (`services/document_parser.py`, `services/knowledge_index.py`)**:
  - Parses `.pdf` (`pypdf`), `.docx` (`python-docx`), `.xlsx`/`.xlsm` (`openpyxl`), `.pptx` (`python-pptx`), `.csv`, `.txt`, `.md`, and code files.
  - Incremental indexing (SHA-256 + `mtime` checks) for uploaded files, linked folders, and past chat sessions.
  - Hybrid SQLite FTS5 (BM25) + `scikit-learn` TF-IDF retrieval exposed via `knowledge_search` and `ConversationManager._get_memories_block()`.

---

## 4. Voice & Audio Pipeline (`audio/`, `ui/controller.py`, `ui/worker.py`)
- **STT (`audio/stt.py`)**: `faster-whisper` (`base`, CUDA `float16` / CPU `int8`) + Silero VAD (RMS fallback), unfinished-sentence grace window, hallucination filter, and `watch_barge_in()`.
- **Wake Word (`audio/wake_word.py`)**: `WakeWordListener` (`faster-whisper` chunked detection) wired to `WakeWordWorker`.
- **TTS (`audio/tts.py`, `audio/speech_prep.py`, `config/voice_profiles.json`)**:
  - Multi-engine: `kokoro_onnx` (models verified at `F:\Luna Models\Kokoro\kokoro-v1.0.onnx`), `edge_tts`, `xtts_v2` voice cloning (`audio/voices/Maddie.wav`, `Starling.wav`), and `pyttsx3` fallback.
  - Streaming clause/sentence TTS synthesis (`UIController.process_voice`) with `AudioAnalyzer` FFT telemetry and barge-in interruption context carry-over.
- **Verification Note**: Audio/voice GUI tests in `tests/` use `MagicMock` for `UIController`; live mic-to-speaker GUI latency and hardware barge-in remain unverified in automated tests.

---

## 5. Creative Media Studio & Downloader (`services/`)
- **Image & Video Generation (`services/media_controller.py`, `comfy_client.py`, `model_registry.py`)**:
  - Local ComfyUI integration (`F:\Luna Models\ComfyUI\main.py` verified present) supporting SDXL/RealVisXL/FLUX (images) and Wan 2.1/2.2 / LTX-Video (video), guarded by a 1-job GPU semaphore for 8 GB VRAM.
  - Script-to-video pipeline (`script_to_video.py`, `scene_understanding.py`, `prompt_builder.py`, `prompt_fidelity.py`, `timeline_engine.py`, `video_assembler.py`), MusicGen (`music_generator.py`), Kokoro/XTTS voiceover (`voiceover_service.py`), `MediaJobStore` recovery, and `GenerationCenterDialog`.
- **Media Downloader (`services/media_downloader.py`, `media_auth.py`)**:
  - `yt-dlp` + browser cookie auth for YouTube, Facebook, Instagram, Threads, X, and Reddit.

---

## 6. Desktop UI (`ui/`)
- **10 Workspaces**: `Home`, `Chat`, `Luna Profile` (6-axis radar chart), `Agents` (file explorer + goal runner), `Workflows` (in-memory only), `Knowledge` (persisted RAG), `Research` (query launcher), `Tools` (embedded Downloader/Image/Video tabs), `Runs` (live log/stage viewer), `Settings`.
- **Shell Features**: `FloatingPill`, `VoiceStageWorkspace` + `VoiceOrbWidget` + closed captions, `CommandPalette`, `ChatBubble` (Markdown + inline image URL loading + Copy).
