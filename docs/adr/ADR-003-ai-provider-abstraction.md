# ADR-003: AI Provider & Voice Abstraction

| Metadata | Value |
| :--- | :--- |
| **ADR ID** | `ADR-003` |
| **Status** | Proposed (Accepted for Phase 1 Baseline) |
| **Date** | 2026-12-16 |
| **Impacted Requirements** | `FR-001`–`FR-016`, `FR-035`, `NFR-014`, `NFR-022`, `NFR-040` |

---

## 1. Context
JARVIS relies on cloud AI models for English/Hindi/Hinglish reasoning, structured tool calling, and low-latency voice interaction so an 8 GB RAM laptop does not have to run heavy local LLMs. The provisional direction specifies **Gemini API** and **Gemini Live API**, while requiring that providers be replaceable without rewriting the application (`NFR-040`).

## 2. Considered Options

### Option A: Direct `google-genai` SDK Calls Inside Orchestrator & Agent
- **Pros:** Slightly less boilerplate in early prototypes.
- **Cons:** Leaks Gemini-specific message formats, safety enums, tool-call shapes, and Live WebSocket state across the entire backend; makes offline unit testing expensive and vendor migration painful.

### Option B: Narrow Internal `LLMProvider` and `VoiceProvider` Abstractions with Gemini Default Adapter
- **Design:** Define internal canonical models (`CanonicalMessage`, `ToolDefinition`, `StreamChunk`, `ToolCallProposal`, `VoiceFrame`, `VoiceEvent`) using Pydantic. Implement:
  - `GeminiTextProvider(LLMProvider)` — wraps Gemini API (streaming text + structured function calling).
  - `GeminiLiveVoiceProvider(VoiceProvider)` — wraps Gemini Live API bidirectional audio/text stream.
  - `MockProvider` — deterministic local test adapter for CI, unit tests, and UI demos without spending API credits.
- **Pros:**
  - Enforces clean architectural boundary (`NFR-040`); future OpenAI, Anthropic, or local Ollama/ONNX adapters plug in without touching UI, DB, or Policy Engine.
  - Enables 100% deterministic CI testing of agent planning, Hinglish rendering, and tool-approval gates using `MockProvider`.
  - Isolates vendor SDK breaking changes, retry policies, and rate-limit handling to one adapter directory.
- **Cons:**
  - Slight upfront adapter translation layer; lowest-common-denominator risk if Gemini-specific features (e.g., native Live API barge-in) are over-abstracted.

## 3. Decision
**Accept Option B (`LLMProvider` + `VoiceProvider` Abstraction with Gemini Default Adapters).**
- Keep abstractions capability-aware (`ProviderCapabilities`: `supports_streaming`, `supports_tool_calling`, `supports_live_audio`, `max_context_tokens`) rather than forcing fake parity.
- Tag all outbound payloads for clear user privacy accounting (`DOC-08`): system prompt + FTS5 memory snippets + conversation turn + sanitized tool observations.
- Enforce bounded timeouts (`30s` text turn connect/read ceiling, configurable stream idle timeout) and jittered retries (`max 2` on `429`/`503`) inside the adapter layer (`NFR-022`).

## 4. Consequences
- **Positive:** Zero vendor lock-in in core business logic, cheap/fast deterministic CI, clean handling of future BYOK vs. managed SaaS routing.
- **Negative / Risk:** Gemini Live API audio format, session timeout, and Hinglish streaming nuances must be verified via a focused Phase 2/4 technical spike (`DOC-14`).
