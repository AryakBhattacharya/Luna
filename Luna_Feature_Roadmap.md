# Luna — Feature Expansion Roadmap

*Prioritized by dependency order, architectural readiness, complexity, and user impact.*

---

## Stage 1 — Persistent Knowledge Base & Local Hybrid RAG ✅ COMPLETED
- **Objectives**: Persist `KnowledgeWorkspace` documents, parse PDF/Office/text/code files, index past chats, and provide hybrid FTS5 + TF-IDF retrieval.
- **Modules**: `services/document_parser.py`, `services/knowledge_index.py`, `utils/memory_store.py`, `engine/tool_schemas.py`, `engine/tool_router.py`, `engine/tool_tiers.py`, `engine/conversation_manager.py`, `ui/controller.py`, `ui/components/workspaces.py`.
- **Status**: Completed & verified (`tests/test_knowledge_rag.py`).

## Stage 2 — Code-Agent Upgrade & Rich Code UX ✅ COMPLETED
- **Objectives**: Make `AgentsWorkspace` and `Chat` first-class coding tools.
- **Features**: `grep_search`, surgical `file_edit` (exact match/replace with unified diff), line-range `file_read`, and `pygments` syntax-highlighted copyable code blocks in `ChatBubble`.
- **Modules**: `engine/tools/workspace_tools.py`, `engine/tool_schemas.py`, `engine/tool_router.py`, `engine/tool_tiers.py`, `ui/components/chat_bubble.py`.
- **Status**: Completed & verified (`tests/test_code_agent_and_ui.py`).

## Stage 3 — Voice & Core Reliability Verification ✅ COMPLETED
- **Objectives**: Verify live GUI voice pipeline readiness, remove English-only hardcoding in `audio/stt.py`, and add clean test isolation + `.gitignore` hygiene.
- **Status**: Completed & verified (59/59 tests passed).

## Stage 4 — Context Management & Chat UX Polish ✅ COMPLETED
- **Objectives**: Keep long conversations sharp and improve daily chat usability.
- **Features**: Rolling conversation summarization, Temporary (Incognito) Chat mode, sidebar conversation search & Markdown/JSON export, drag-and-drop file uploads onto `ChatInputEdit`, and per-workspace custom instructions (`LUNA.md`).
- **Status**: Completed & verified (`tests/test_stage4_context_and_ux.py`).

## Stage 5 — Persisted Workflows & Scheduled Automation ✅ COMPLETED
- **Objectives**: Turn `WorkflowsWorkspace` from an in-memory mockup into a real automation engine with zero external dependencies.
- **Features**: SQLite persistence for workflows & runs, built-in templates (*Morning Briefing*, *Workspace Git Digest*, *Inbox Triage*), `schedule_reminder` tool, and 30s `QTimer` scheduler.
- **Status**: Completed & verified (`tests/test_stage5_workflows_scheduler.py`).

## Stage 6 — Deep Research & Web Reader ✅ COMPLETED
- **Objectives**: Back `ResearchWorkspace` (`Deep Research`, `Web`, `Academic`, `Sources`) with real multi-source synthesis using zero new dependencies.
- **Features**: `web_fetch` page-reader tool (with SSRF guard), multi-query decomposition, parallel fetch, `<source>` prompt-injection framing, and cited Markdown reports.
- **Status**: Completed & verified (`tests/test_stage6_web_research.py`).

## Stage 7 — Model Context Protocol (MCP) Ecosystem ✅ COMPLETED
- **Objectives**: Unlock GitHub, Notion, Slack, databases, and custom integrations without heavy SDK dependencies.
- **Features**: Stdlib `stdio` JSON-RPC 2.0 MCP client (`services/mcp_client.py`), `config/mcp_servers.json`, dynamic tool registration into `AgentLoop` & `ToolRouter`, and risk-tier gating (`readOnlyHint` → Tier 1, default → Tier 2).
- **Status**: Completed & verified (`tests/test_stage7_mcp_client.py`).

## Stage 8 — Data Analysis & Advanced Polish ✅ COMPLETED
- **Objectives**: Local CSV/Excel data analysis + charting and inline Memory Fact management.
- **Features**: `services/data_analyzer.py` (`pandas` + `matplotlib` dark-themed PNG charts), `analyze_data` Tier 1 tool, `file://` chart rendering in `ChatBubble`, and inline Fact Edit/Delete in `KnowledgeWorkspace`.
- **Status**: Completed & verified (`tests/test_stage8_data_analysis.py`; 72/72 total tests passed).

## Deliberately Excluded / Deferred
- Cross-device cloud sync (conflicts with local-first privacy), live webcam input, IDE extension, CRM connectors, flashcards/quiz UI, and full GUI coordinate-clicking computer use.
