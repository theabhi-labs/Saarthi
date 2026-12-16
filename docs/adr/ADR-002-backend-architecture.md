# ADR-002: Local Backend Architecture (Python + FastAPI Sidecar)

| Metadata | Value |
| :--- | :--- |
| **ADR ID** | `ADR-002` |
| **Status** | Proposed (Accepted for Phase 1 Baseline — Amended in Phase 1 Audit) |
| **Date** | 2026-12-16 |
| **Impacted Requirements** | `FR-030`–`FR-049`, `NFR-001`, `NFR-011`, `NFR-016`, `NFR-020`, `NFR-023` |

---

## 1. Context
JARVIS requires an orchestration layer handling AI API streaming, Gemini Live audio sessions, SQLite + FTS5 memory persistence, Pydantic schema validation, document parsing, Playwright browser automation, and Windows UI Automation (`pywinauto`). We must choose a backend process architecture that respects the 8 GB RAM constraint, avoids unnecessary microservices, and keeps security boundaries clean.

## 2. Considered Options

### Option A: Single Local Python + FastAPI Sidecar (Managed & Exclusively Authenticated by Electron Main)
- **Design:** Electron Main spawns one local `jarvis-core` Python process running FastAPI + Uvicorn, bound strictly to `127.0.0.1` on an OS-assigned ephemeral port (`port=0`), authenticated via a per-launch cryptographically random 256-bit bearer token passed over stdin/environment (never command-line args, which are visible via `tasklist`/WMI).
- **Communication & Credential Boundary (Amended in Phase 1 Audit):**
  - *Original draft flaw:* Exposed `{ apiBaseUrl, wsBaseUrl, authToken }` to the React Renderer via `getBackendBootstrap()`. That violated zero-trust Renderer isolation (`THR-03`, `THR-04`).
  - *Corrected design:* **Electron Main exclusively retains `{ port, session_token }` in Main memory.** All UI-to-backend interactions cross **Renderer -> Preload (`contextBridge` narrow typed domain API) -> Electron Main -> FastAPI** (`DOC-07`). Main authenticates HTTP/SSE/WS requests to `127.0.0.1`, manages SSE cancellation and WS reconnects, validates `senderFrame` origin, and exposes **no** generic HTTP proxy or raw IPC channel to Renderer. FastAPI still enforces bearer token, `Host`, Pydantic, and Policy Engine checks independently (defense-in-depth).
- **Pros:**
  - Best-in-class Windows automation ecosystem (`pywinauto`, `comtypes`, `playwright`, `pypdf`, `pydantic`).
  - Single process keeps RAM overhead predictable (~100–180 MB idle) with zero inter-service serialization overhead.
  - Clean separation: UI cannot crash backend state, and Python cannot directly tamper with Electron's window chrome.
- **Cons:**
  - PyInstaller bundling creates a ~80–150 MB binary folder and requires Authenticode signing to avoid SmartScreen/AV false positives.
  - Blocking COM/UIA calls on Windows require STA thread discipline so FastAPI's asyncio loop does not stall.

### Option B: All-in-One Electron Main (Node.js / TypeScript Only)
- **Pros:** Single runtime, no PyInstaller packaging.
- **Cons:** Weak Windows UI Automation support compared to `pywinauto`/`uiautomation`; calling Win32 COM from Node requires fragile native N-API addons; loses Python's mature document/AI tooling.

### Option C: Multiple Local Microservices (Separate Voice, Memory, Agent, Automation Daemons)
- **Pros:** Theoretical independent scaling.
- **Cons:** Massive over-engineering for a single-user desktop app; multiplies process RAM overhead on 8 GB laptops, complicates Windows installer/firewall/zombie-process cleanup, and adds latency.

## 3. Decision
**Accept Option A (Single Local Python + FastAPI Modular Monolith Sidecar)** with strict internal module boundaries:
- Internal domain modules (`orchestrator`, `agent`, `policy`, `memory`, `providers`, `tools`) communicate via typed Python interfaces inside one process.
- Blocking I/O, PDF parsing, and Windows UIA/COM operations must run in bounded worker threads (with a dedicated STA thread for UIA) so streaming HTTP/SSE/WebSocket turns never stall.
- Electron Main owns sidecar lifecycle: health-check polling, bounded auto-restart (max 3 retries), and guaranteed child-process tree cleanup (`taskkill /T` or Windows Job Object) on exit (`NFR-023`).
- Use PyInstaller **`--onedir`** mode (not `--onefile`), because `--onefile` unpacks to `%TEMP%` on every startup (slow cold start + high AV false-positive rate).

## 4. Consequences
- **Positive:** Clean typed API contract (`HTTP/SSE/WS` + `Pydantic`), zero microservice sprawl, strong Windows automation capability, and strict credential isolation (Renderer XSS cannot extract the backend bearer token).
- **Negative / Risk:** Must invest in Windows Job Object orphan cleanup and Authenticode code signing (`DOC-12`).
