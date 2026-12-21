# Luna — Architecture Recommendations

*Grounded in `d:\Project\Luna` and preserving Luna's local-first, modular PyQt6 + Python stack.*

---

## 1. Reuse & Preserve Existing Modules
- **`services/llm_client.py`**: Keep split-brain routing (`conversation` local Magnitude, `factual`/`tool` Gemini) and RAM/VRAM fallback. Do not replace with a heavy framework (e.g., LangChain).
- **`engine/agent_loop.py` & `engine/tool_tiers.py`**: Preserve the bounded loop + 3-tier approval model. New tools (code editing, web reader, MCP tools) should plug directly into `TOOL_SCHEMAS`, `TOOL_TIER_MAP`, and `ToolRouter`.
- **`utils/memory_store.py`**: Keep SQLite (`luna_memory.db`) as the single local persistence backbone for sessions, facts, and now `knowledge_documents`/`knowledge_chunks`/`knowledge_chunks_fts` (FTS5), as well as future workflows and scheduled tasks.
- **`services/media_controller.py`**: Preserve the `_GPU_SEMAPHORE` (1 concurrent GPU job) to protect 8 GB VRAM stability when ComfyUI, MusicGen, or `faster-whisper` are active.

---

## 2. Local vs. Cloud Boundary & Hardware Constraints (8 GB VRAM)
| Capability | Runs Locally (Offline, \$0) | Requires Internet / Cloud API |
|---|---|---|
| Chat & Persona | Magnitude (`Qwen3.5-35B/9B` GGUF) | Gemini / OpenAI fallback |
| Voice STT & TTS | `faster-whisper`, Silero VAD, Kokoro ONNX, `xtts_v2`, `pyttsx3` | `edge_tts` (fallback) |
| Knowledge & RAG | `document_parser.py`, SQLite FTS5 + `scikit-learn` TF-IDF | — |
| Creative Media | ComfyUI (SDXL/FLUX/Wan/LTX), MusicGen, FFmpeg | `yt-dlp` downloads |
| Research & Integrations | Local file/code tools, `run_shell` | `web_search`, web page fetch, Google Workspace, remote MCPs |

---

## 3. Targeted Architectural Improvements
1. **Code-Agent Tooling (`engine/tools/workspace_tools.py`)**: Add `grep_search` (fast regex/ripgrep-style search skipping `.git`/`venv`) and `file_edit` (exact target/replacement) alongside `file_read` line ranges so `AgentsWorkspace` never has to rewrite whole files.
2. **Context Compression (`engine/conversation_manager.py`)**: Add a rolling session summary stored in `sessions` when message count exceeds a threshold, preventing context overflow in long chats without losing earlier decisions.
3. **Workflow & Schedule Persistence (`utils/memory_store.py` + `services/scheduler.py`)**: Persist `WorkflowsWorkspace` pipelines in SQLite and run a lightweight `QTimer`/background scheduler (`ProactiveReminderWorker` or dedicated `SchedulerWorker`) for recurring briefings, reminders, and workflows.
4. **Web Page Reader + Deep Research (`services/web_research.py`)**: Add a clean `httpx` + HTML-to-text extractor (and optional Playwright fallback later) so `ResearchWorkspace` can decompose queries, fetch sources, deduplicate, and emit clickable citations.
5. **MCP Client (`services/mcp_client.py`)**: Dynamically discover configured MCP servers (stdio/SSE) and map their tools into `TOOL_SCHEMAS` and `TOOL_TIER_MAP` (defaulting external write tools to Tier 2/3).
6. **Security & Repo Hygiene**:
   - Add `services/google_account.json` to `.gitignore`.
   - Wrap untrusted external text (web pages, fetched emails, third-party docs) in clear delimiter framing when passed to `AgentLoop` to mitigate indirect prompt injection.
   - Fix Windows test ordering (`torch` before `PyQt6`) or isolate audio/ML imports in unit tests so `unittest` / `pytest` runs cleanly in one command.
