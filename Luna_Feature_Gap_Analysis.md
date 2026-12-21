# Luna — Comprehensive Feature Gap Analysis

*Evaluated against ChatGPT, Google Gemini, and Claude. Grounded in `d:\Project\Luna`.*

Status Legend: **Implemented** | **Partial** | **Planned** | **Missing** | **Unverified**

---

## A. Conversational Intelligence
| Feature | Luna Status | Existing Implementation | Current Limitations | Competitor Benchmark | Complexity | Dependencies | Recommendation | Priority |
|---|---|---|---|---|---|---|---|---|
| Natural language & multi-turn chat | Implemented | `ConversationManager`, `LLMClient` | `AgentLoop` slices `history[-6:]` | Full-thread context (all 3) | Low | Magnitude / Gemini / OpenAI | Maintain | High |
| Context-aware & personalized responses | Implemented | `ContextRelevanceFilter`, `DynamicStateManager`, `EvolutionEngine` | — | Adaptive tone/memory | Low | `core/state/` | Maintain | High |
| Long-term & cross-conversation memory | Implemented | `MemoryStore`, `KnowledgeIndexer` (past chats + facts) | No automatic rolling chat summarization | Cross-chat memory (ChatGPT/Claude) | Medium | SQLite FTS5 + TF-IDF | Improve (add summaries) | High |
| Multiple languages | Partial | `voice_profiles.json` (`en-US`, `en-GB`), `stt.py` | `SpeechToText._transcribe_audio` hardcodes `language="en"` | Multilingual STT/chat (all 3) | Low | `faster-whisper` | Improve | Medium |
| Custom personas / Role-based behavior | Partial | `core_identity.txt`, `behavioral_rules.txt` | Single hardcoded persona; no UI persona switcher | Custom GPTs / Gems / Projects | Medium | Prompt loader + UI | Improve | Medium |
| Complex, math & logical reasoning | Partial | `LLMClient.set_reasoning_effort()` + Think toggle | No code-execution verifier for math | o1/o3, Gemini Thinking, Claude Extended Thinking | Medium | Reasoning models | Improve | High |
| Context-aware follow-up suggestions | Partial | `CompanionProactivityManager` | Idle check-ins only; no inline suggestion chips | Suggested follow-ups (ChatGPT/Gemini) | Low | `ui/main_window.py` | Defer | Low |
| Conversation summarization & compression | Missing | — | Fixed message window; no rolling compaction | Auto-compaction (Claude/ChatGPT) | Medium | `LLMClient`, `MemoryStore` | Implement | High |

## B. Multimodal Intelligence
| Feature | Luna Status | Existing Implementation | Current Limitations | Competitor Benchmark | Complexity | Dependencies | Recommendation | Priority |
|---|---|---|---|---|---|---|---|---|---|
| Image understanding & Screenshot analysis | Implemented | `LLMClient.analyze_image()`, `analyze_screen` | Routed to `factual` (Gemini) only | Native vision (all 3) | Low | Gemini / Vision LLM | Maintain | High |
| Image generation & editing | Implemented | `MediaController`, `ImageGenTab`, `ComfyClient` | Requires local ComfyUI; edit is variation-based | DALL-E / Imagen | High | ComfyUI + SDXL/FLUX | Maintain | High |
| PDF, DOCX, XLSX, PPTX understanding | Implemented | `services/document_parser.py`, `UIController._prepare_attachment` | Scanned image-only PDFs have no offline OCR | Full-doc + vision (Claude/Gemini) | Low | `pypdf`, `python-docx`, `openpyxl`, `python-pptx` | Maintain | High |
| OCR (scanned images/PDFs) | Partial | Via `LLMClient.analyze_image()` | No offline OCR fallback for scanned PDFs | Vision OCR (all 3) | Low | Vision LLM / RapidOCR | Defer | Low |
| Audio input, STT, TTS, Audio generation | Implemented | `audio/stt.py`, `audio/tts.py`, `music_generator.py`, `voiceover_service.py` | `stt.py` hardcodes English | Whisper / native audio | Medium | `faster-whisper`, `kokoro-onnx`, `transformers` | Maintain | High |
| Real-time voice conversation & barge-in | Unverified | `UIController.process_voice`, `VoiceWorker`, `VoiceStageWorkspace` | Tested only with `MagicMock` in `unittest` | ChatGPT Advanced Voice, Gemini Live | High | Mic/speaker hardware + VAD | Verify & Polish | Critical |
| Video understanding & Live camera | Missing | — | Only video *generation* exists | Gemini native video / Live camera | High | Gemini File API / OpenCV | Defer / Exclude | Low |
| Continuous screen sharing | Partial | On-demand `take_screenshot` + `analyze_screen` | Point-in-time only, not live stream | Gemini Live screen share | High | Screen capture + streaming vision | Defer | Low |

## C. Web Search and Research
| Feature | Luna Status | Existing Implementation | Current Limitations | Competitor Benchmark | Complexity | Dependencies | Recommendation | Priority |
|---|---|---|---|---|---|---|---|---|---|
| Real-time web search | Implemented | `SystemControl.web_search` | Single-shot search; no full-page extraction | SearchGPT, Gemini Grounding | Medium | `httpx` | Improve | High |
| Multi-source & Deep research | Partial | `ResearchWorkspace` (`workspaces.py`) | UI emits query to chat; no multi-query synthesis | Deep Research (all 3) | High | `web_search` + fetcher + `AgentLoop` | Implement | High |
| Website browsing / summarization | Missing | `media_auth.py` opens Brave only for cookies | No general headless page-reader tool | Web fetch / browser tools | Medium | `httpx` + HTML extractor / Playwright | Implement | High |
| Source citations | Partial | `KnowledgeRetriever` has citations; web search does not | No structured clickable citation chips in `ChatBubble` | Inline citations (all 3) | Medium | Research pipeline + `ChatBubble` | Implement | High |
| Academic paper discovery / Monitoring | Missing | `ResearchWorkspace` has an "Academic" pill | UI label only; no arXiv/monitoring backend | Deep Research + Tasks | Medium | arXiv API + scheduler | Defer | Low |

## D. Coding and Software Development
| Feature | Luna Status | Existing Implementation | Current Limitations | Competitor Benchmark | Complexity | Dependencies | Recommendation | Priority |
|---|---|---|---|---|---|---|---|---|---|
| Code generation, explanation, debugging, review | Implemented | `ConversationManager`, `AgentsWorkspace`, `file_read`/`file_write` | Lacks `grep_search` & surgical `file_edit` | Claude Code, ChatGPT Canvas | Medium | `WorkspaceTools`, `TOOL_SCHEMAS` | Improve | Critical |
| Repository analysis | Partial | `file_list`, `file_read`, `KnowledgeIndexer` | No fast regex `grep_search` tool | Claude Code / Cursor search | Low | `WorkspaceTools` | Implement | Critical |
| Terminal execution | Implemented | `WorkspaceTools.run_shell` | 15s default timeout; host execution (no sandbox) | Sandboxed terminal | Medium | `subprocess` | Improve | High |
| Sandboxed code execution | Missing | `run_shell` runs directly on Windows host | No Docker/VM/restricted Python sandbox | ChatGPT Code Interpreter | High | Docker / Windows Sandbox | Defer | Medium |
| Git & GitHub integration | Partial | `AgentTab` has "Git Status" quick button | No GitHub PR/issue tools | GitHub connectors (all 3) | Medium | `gh` CLI or MCP | Implement via MCP | Medium |
| IDE integration & Deployment | Missing | Built-in `QTreeView` in `AgentTab` | No VS Code extension | IDE extensions | High | Extension API | Exclude | Low |

## E. Productivity and Personal Assistance
| Feature | Luna Status | Existing Implementation | Current Limitations | Competitor Benchmark | Complexity | Dependencies | Recommendation | Priority |
|---|---|---|---|---|---|---|---|---|---|
| Calendar, Gmail, Drive, Tasks, Daily Briefing | Implemented | `services/google_*.py`, `ToolRouter._daily_briefing` | Requires user's own `credentials.json` OAuth | Native Workspace connectors | Low | `google-api-python-client` | Maintain | High |
| Reminders & Timers | Partial | `TimerTool` (countdowns) | No persistent date/time or recurring reminders | Scheduled reminders | Medium | SQLite + scheduler | Implement | High |
| Workflow automation | Partial | `WorkflowsWorkspace` UI | In-memory list only; lost on restart | ChatGPT Tasks / Zapier | Medium | SQLite + scheduler | Implement | High |
| File management | Implemented | `WorkspaceTools` | — | Local desktop agents | Low | `os`, `shutil` | Maintain | High |
| Meeting summaries & Note-taking | Missing / Partial | `remember_fact`, `file_write` | No audio-loopback meeting summarizer or Notes UI | Specialized meeting tools | High | Audio loopback + diarization | Defer | Low |

## F. Data Analysis and Visualization
| Feature | Luna Status | Existing Implementation | Current Limitations | Competitor Benchmark | Complexity | Dependencies | Recommendation | Priority |
|---|---|---|---|---|---|---|---|---|---|
| Spreadsheet/CSV analysis, EDA, Charts | Missing | `numpy` & `scikit-learn` in `requirements.txt` | No `pandas` or data-analysis tool | ChatGPT Advanced Data Analysis | Medium | `pandas`, `matplotlib`, sandbox | Defer (Phase 8) | Medium |
| Interactive dashboards | Partial | `RadarChartWidget` (Luna Profile only) | No user-data charting in chat | Interactive charts | Medium | `matplotlib` / QtCharts | Defer | Low |

## G. Education and Learning
| Feature | Luna Status | Existing Implementation | Current Limitations | Competitor Benchmark | Complexity | Dependencies | Recommendation | Priority |
|---|---|---|---|---|---|---|---|---|---|
| Tutoring / Socratic / Coding tutor | Partial | General LLM conversation | No dedicated tutor prompt mode | ChatGPT Study Mode | Low | Prompt presets | Defer | Low |
| Quizzes, Flashcards, Study plans | Missing | — | No spaced-repetition UI | Learning artifacts | Medium | UI + SQLite | Exclude / Defer | Low |

## H. Creative Capabilities
| Feature | Luna Status | Existing Implementation | Current Limitations | Competitor Benchmark | Complexity | Dependencies | Recommendation | Priority |
|---|---|---|---|---|---|---|---|---|---|
| Creative writing, Brainstorming, Copywriting | Implemented | `ConversationManager` (local Qwen3.5 + Gemini) | — | Core LLM strengths | Low | `LLMClient` | Maintain | High |
| Video generation, Storyboarding, Music, Voiceover | Implemented | `MediaController`, ComfyUI, `music_generator.py`, `voiceover_service.py`, `video_assembler.py` | 8 GB VRAM ~480p constraint | Sora / Veo (Luna is local) | High | ComfyUI + FFmpeg + MusicGen | Maintain | Medium |
| Presentation creation (PPTX export) | Missing | `python-pptx` now installed for reading | No slide-deck generation workflow | Canvas / Slides | Medium | `python-pptx` | Defer | Low |

## I. Autonomous Agents and Task Execution
| Feature | Luna Status | Existing Implementation | Current Limitations | Competitor Benchmark | Complexity | Dependencies | Recommendation | Priority |
|---|---|---|---|---|---|---|---|---|---|
| Multi-step planning, Approvals, Background runs | Implemented | `AgentLoop`, `tool_tiers.py`, `Worker`, `RunsWorkspace` | Single linear loop | Agent loops + approvals | Low | `QThread`, `LLMClient` | Maintain | High |
| Scheduled & Conditional automation | Missing | `ProactiveReminderWorker` (300s companion poll only) | No cron/interval task scheduler | ChatGPT Scheduled Tasks | Medium | Scheduler + SQLite | Implement | High |
| Browser automation & Computer use | Missing / Partial | `analyze_screen`, `window_control` | Cannot click/type DOM or coordinates | Operator / Computer Use | High | Playwright / `pyautogui` | Defer | Medium |
| Multi-agent collaboration | Missing | Single `AgentLoop` | No subagent orchestration | Multi-agent swarms | High | Subagent manager | Defer | Low |

## J. External Integrations
| Feature | Luna Status | Existing Implementation | Current Limitations | Competitor Benchmark | Complexity | Dependencies | Recommendation | Priority |
|---|---|---|---|---|---|---|---|---|---|
| Google Workspace | Implemented | `services/google_*.py` | Manual `credentials.json` | Native connectors | Low | Google API | Maintain | High |
| Model Context Protocol (MCP) | Missing | — | No MCP client transport | Claude Desktop MCP | Medium | `mcp` Python SDK | Implement | Critical |
| GitHub, Slack, Notion, M365, DBs | Missing | — | Unlocked via MCP once added | Native / MCP connectors | Medium | MCP servers | Implement via MCP | High |

## K. Personalization and Customization
| Feature | Luna Status | Existing Implementation | Current Limitations | Competitor Benchmark | Complexity | Dependencies | Recommendation | Priority |
|---|---|---|---|---|---|---|---|---|---|
| Custom knowledge bases & RAG | Implemented | `KnowledgeWorkspace`, `KnowledgeIndexer`, `KnowledgeRetriever` | Dense embeddings optional future upgrade | Claude Projects / Custom GPTs | Medium | SQLite FTS5 + TF-IDF | Maintain | Critical |
| Custom instructions & Project contexts | Partial | `core_identity.txt`, `active_workspace` per session | No UI instructions editor or `LUNA.md` auto-load | `CLAUDE.md` / Custom Instructions | Low | `ConversationManager` + UI | Implement | High |
| Memory management UI | Partial | `KnowledgeWorkspace` shows facts (read-only) | Cannot edit/delete individual facts in UI | Memory Manager (ChatGPT) | Low | `KnowledgeWorkspace` | Improve | Medium |
| Model selection | Implemented | `LLMClient.get_available_models()`, per-session override | — | Model picker (all 3) | Low | `model_config.json` | Maintain | High |

## L. Advanced Intelligence
| Feature | Luna Status | Existing Implementation | Current Limitations | Competitor Benchmark | Complexity | Dependencies | Recommendation | Priority |
|---|---|---|---|---|---|---|---|---|---|
| Semantic search & Knowledge retrieval | Implemented | `KnowledgeRetriever` (FTS5 + TF-IDF) + `retrieve_relevant_memories` | Lexical + TF-IDF (no neural embeddings yet) | Vector RAG | Medium | `scikit-learn` + FTS5 | Improve (optional embeddings) | Medium |
| Long-context processing | Partial | Bounded by local GGUF / `history[-6:]` | No rolling summarization | 128K–1M+ windows | Medium | Context summarizer | Improve | High |
| Self-evaluation & Quality assessment | Partial | `ReflectionLayer`, `prompt_fidelity.py` | Lightweight; no automated eval suite | Critic/eval loops | Medium | `ReflectionLayer` | Improve | Medium |

## M. Security and Reliability
| Feature | Luna Status | Existing Implementation | Current Limitations | Competitor Benchmark | Complexity | Dependencies | Recommendation | Priority |
|---|---|---|---|---|---|---|---|---|---|
| Tool execution approval & Audit logs | Implemented | `tool_tiers.py`, `EventLogger`, `GenerationLogger` | No UI viewer for audit logs | Approval gates + logs | Low | `EventLogger` | Improve | Medium |
| Secret management | Partial | `.env`, `.gitignore` (`credentials.json`, `token.pickle`, `core/state/`) | `google_account.json` not in `.gitignore`; plain `.env` | OS keychain | Low | `.gitignore` / `keyring` | Improve | High |
| Temporary / Incognito chats | Missing | All chats persist to SQLite | No non-persisted ephemeral mode | Temporary Chat (ChatGPT) | Low | `ConversationManager` | Implement | Medium |
| Prompt injection protection | Partial | None on fetched web/file text | Untrusted file/web text enters tool-router directly | Delimiter/sanitization | Medium | Prompt framing | Improve | High |

## N. User Experience
| Feature | Luna Status | Existing Implementation | Current Limitations | Competitor Benchmark | Complexity | Dependencies | Recommendation | Priority |
|---|---|---|---|---|---|---|---|---|---|
| Streaming, Markdown, Voice Orb, Themes, Shortcuts | Implemented | `ChatBubble`, `VoiceOrbWidget`, `themes.qss`, `Alt+Space`, `CommandPalette` | — | Core UX | Low | PyQt6 | Maintain | High |
| Syntax highlighting & Copyable code blocks | Missing | `QLabel` with `MarkdownText` | No per-block syntax highlight or Copy Code button | Rich code blocks (all 3) | Medium | `pygments` / custom widget | Implement | High |
| Conversation search, export & folders | Partial | `pinned` column exists in SQLite | No sidebar search, export (MD/JSON), or folders | Full chat management | Low | `MainWindow` + `MemoryStore` | Implement | Medium |
| Drag-and-drop file uploads | Missing | `+` attach button only | No `dropEvent` on chat composer | Drag-and-drop (all 3) | Low | `ChatInputEdit` | Implement | Medium |
