# Gemini API Configuration Guide (Phase 4)

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P4-GEMINI` |
| **Official Python SDK** | `google-genai` (`3.10.0`, Apache-2.0, pinned in `apps/backend/requirements.lock`) |
| **Default Text Model** | `gemini-3.5-flash-lite` (overridable via `SAARTHI_GEMINI_MODEL`) |
| **Credential Policy (`OQ-01`)** | Developer local `.env` / process environment only; no public UI key entry |

---

## 1. Official SDK & Model Selection

### Selected SDK: `google-genai` (`>=3.10.0,<4.0.0`)
- Selected in accordance with official Google Gemini API documentation (`ai.google.dev`), which supersedes the deprecated `google-generativeai` package.
- Integrated solely inside `apps/backend/app/ai/gemini/` behind `LLMProvider` (`apps/backend/app/ai/base.py`), keeping all FastAPI routes and Electron components decoupled from Google SDK types.
- Initialized via `genai.Client(api_key=..., http_options=types.HttpOptions(timeout=timeout_ms))`, where SDK HTTP timeout is supplied in milliseconds and async streaming calls use `await client.aio.models.generate_content_stream(...)`.

### Selected Default Model: `gemini-3.5-flash-lite`
- Configured in `AppSettings.gemini_model` (`apps/backend/app/core/config.py`) and overridable via `SAARTHI_GEMINI_MODEL`.
- Chosen empirically after live API testing against available developer-tier models: `gemini-2.5-flash` returned `404 NOT_FOUND` (unavailable to new users), while `gemini-3.8-flash` experienced upstream `503 UNAVAILABLE` high-demand congestion and `>15s` timeouts. `gemini-3.5-flash-lite` responded consistently (`1.65s` sync; `~3.7–5.4s` full Hindi/Hinglish SSE streaming with usage metadata).
- `create_gemini_client` enforces Google API's `10,000 ms` minimum deadline floor (`max(10_000, ...)`), and `stream_gemini_response` bounds the total pre-first-token retry window inside `timeout_seconds`.

---

## 2. Backend Configuration Parameters (`AppSettings`)

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `SAARTHI_AI_PROVIDER` | `gemini` | Selects `"gemini"` (`GeminiAIProvider`) or `"mock"` (`MockAIProvider` for offline dev/testing) |
| `SAARTHI_GEMINI_MODEL` | `gemini-3.5-flash-lite` | Default Gemini model identifier used unless overridden per valid request |
| `GEMINI_API_KEY` | `None` | Backend-only Gemini Developer API secret read via `SecretStr` from ignored `.env` or runtime env |
| `JARVIS_BACKEND_REQUEST_TIMEOUT_SECONDS` | `30.0` | End-to-end generation/stream timeout bound (`1.0`–`120.0` s) |
| `JARVIS_BACKEND_MAX_RETRIES` | `2` | Pre-first-token transient retry budget (`0`–`5`) for `500`/`502`/`503`/`504`/network reset |
| `JARVIS_BACKEND_MAX_HISTORY_TURNS` | `20` | Maximum recent history turns retained by `build_bounded_context` |
| `JARVIS_BACKEND_MAX_CONTEXT_CHARS` | `48000` | Character budget across retained history + active prompt |
| `JARVIS_BACKEND_MAX_MESSAGE_CHARS` | `16000` | Maximum single prompt length |

---

## 3. Local Development Setup

1. Copy `.env.example` to a gitignored `.env` at repository root (or `apps/backend/.env`).
2. To run with live Gemini responses locally, set `GEMINI_API_KEY=<your-key>` inside that gitignored `.env`.
3. To verify the full Electron Main ↔ FastAPI SSE pipeline offline without a key or paid API calls, set `SAARTHI_AI_PROVIDER=mock` in `.env` or runtime environment before launching `.\scripts\dev.ps1`.
4. Never place `GEMINI_API_KEY` inside `apps/desktop/.env*`, `VITE_*`, `src/renderer/`, or tracked documentation.

---

## 4. Safety, Role Mapping, Retries & Boundaries

- **Backend-Owned System Instruction (`apps/backend/app/ai/system_prompt.py`):** Identifies the assistant as Saarthi, enables natural Hindi (Devanagari & Romanized), English, and Hinglish responses, and strictly forbids claiming access to voice audio, local files, SQLite memory, or automation tools (which are deferred to Phases 5–8). Client payloads with `role: "system"` are rejected at both IPC (`validateChatStreamPayload`) and Pydantic (`ChatMessageTurn`) validation layers (`422`).
- **Role Translation (`apps/backend/app/ai/gemini/models.py`):** Maps Saarthi conversation turns (`'user'` | `'assistant'`) into Gemini `types.Content` objects (`'user'` | `'model'`).
- **Retry Discipline (`apps/backend/app/ai/gemini/streaming.py`):**
  - **Retried (pre-first-token only):** Transient 5xx HTTP errors (`>= 500`) and pre-stream transport failures with exponential backoff (`0.5s`, `1.0s`, ...).
  - **Never Retried:** Rate limits (`429`), quota exhaustion, invalid/missing credentials (`401`/`403`), bad requests (`400`/`404`), user cancellation, or **mid-stream drops after at least one token delta has been emitted** (preserving partial output cleanly instead of duplicating text).

---

## 5. SDK Streaming Interface Rationale: `generate_content_stream()` vs Interactions API

Official Google `google-genai` documentation introduces the **Interactions API** (`client.interactions.create(..., stream=True)` with `previous_interaction_id`) alongside **`generateContent` / `generate_content_stream()`** (`client.aio.models.generate_content_stream(...)`). Google recommends the Interactions API primarily for applications offloading multi-turn conversation state, tool timelines, and background agent loops to Google servers, while retaining `generateContent` as a fully supported stateless primitive.

### Why Saarthi Phase 4 Selects `generate_content_stream()`
1. **Provider Abstraction Symmetry (`ADR-003`):** `AIProvider` (`apps/backend/app/ai/base.py`) accepts stateless normalized turns (`ChatGenerationRequest` with bounded `history`) so any future provider (Gemini, local runtime, or OpenAI-compatible adapter) drops in without rewriting API routes, client stores, or conversation schemas. Server-held `previous_interaction_id` state would couple conversation state persistence to Google's backend.
2. **Local-First History & Context Budgeting Ownership (`NFR-020`, Phase 5 SQLite):** Saarthi owns conversation history locally (in-memory in Phase 4; SQLite WAL in Phase 5) and applies explicit client-side context bounds (`build_bounded_context` capping `max_history_turns` and `max_context_chars`) rather than relying on opaque cloud-side interaction sessions.
3. **Clear Phase 4 Scope & Deterministic Failure Handling:** In Phase 4, no autonomous tools or agent timelines exist; stateless token streaming maps cleanly onto Saarthi's SSE events (`delta`, `complete`, `error`) and cooperative `asyncio.Event` cancellation without premature migration churn.

### Future Migration Implications (Phases 6–8)
- Should future agentic phases (`Phase 6+`) evaluate Google-managed multi-step tool orchestration, thought signatures, or server-side context caching (`previous_interaction_id`), migration stays **isolated inside `apps/backend/app/ai/gemini/`** without altering FastAPI contracts (`/api/v1/chat/stream`), Electron Main (`MainChatBridge`), Preload, or React UI (`useChatStore`).
- Note: Switching to Interactions later requires deciding how server-side `interaction_id` tokens interact with Saarthi's local-first deletion, Incognito session semantics, and Phase 5 SQLite ownership.

