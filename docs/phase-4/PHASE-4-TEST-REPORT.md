# Phase 4 Test & Verification Report

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P4-TEST` |
| **Test Date** | 2026-12-16 |
| **Environment** | Windows 10/11 (64-bit), `5.85 GB` usable host RAM, Node.js `v22.19.0`, Python `3.12.4` |

---

## 1. Execution Classification Summary

| Category | Status | Details |
| :--- | :--- | :--- |
| **Executed Automated Tests** | **Passed (`58/58`)** | **`32/32`** Desktop/Sidecar/Streaming UI/E2E Vitest tests + **`26/26`** Backend Pytest tests, plus lint, format, strict typecheck, build, license, and repo/bundle security scans (`.\scripts\validate.ps1`, Exit `0`) |
| **Skipped Tests** | **0 Skipped Locally** | All `5` Vitest files and `4` Pytest files executed in full (`0` skipped). `.github/workflows/ci.yml` now provisions Python `3.12` + `apps/backend/.venv` so `e2e-integration.test.ts` runs in CI without skipping (and fails on `CI=true` if `.venv` is missing) |
| **Live Gemini Cloud Verification** | **EXECUTED & PASSED** | Verified real outbound `gemini-3.5-flash-lite` SSE streaming (`3` delta events, `finishReason: finishreason.stop`, `usage: 271/31–36/302–307 tokens`), `400 API key not valid` -> `INVALID_CREDENTIALS`, bad model -> `PROVIDER_UNAVAILABLE`, `scripts/dev.ps1` normal dev startup & clean exit, and zero key/token leakage |

---

## 2. Automated Validation Suite Results (`.\scripts\validate.ps1`)

| Check | Command | Scope / Cases | Result | Exit Code |
| :--- | :--- | :--- | :--- | :--- |
| Frontend ESLint | `npm run lint` | Main, Preload, Renderer, Shared, Tests | Passed (`0` errors, `0` warnings) | `0` |
| Frontend Prettier | `npm run format:check` | All `src/`, `tests/`, configs | Passed | `0` |
| Frontend TypeScript | `npm run typecheck` | `main`, `preload`, `renderer`, `tests` | Passed | `0` |
| Desktop + E2E Vitest | `npm test` | `5` suites, **`32/32`** passed (`0` skipped) | Passed | `0` |
| Frontend Build | `npm run build` | `dist/main`, `dist/preload`, `dist/renderer` (`index-C9jgS1Jj.js` 465.84 kB) | Passed | `0` |
| Frontend Audit | `npm audit --audit-level=high` | All 343 npm packages | Passed (`0` vulnerabilities) | `0` |
| Backend Ruff Lint | `.venv\Scripts\python.exe -m ruff check .` | `28` Python files | Passed | `0` |
| Backend Ruff Format | `.venv\Scripts\python.exe -m ruff format --check .` | `28` Python files | Passed | `0` |
| Backend MyPy | `.venv\Scripts\python.exe -m mypy .` | `28` Python files (strict mode) | Passed (`0` issues) | `0` |
| Backend Pytest | `.venv\Scripts\python.exe -m pytest` | `4` test modules, **`26/26`** passed (`0` skipped; mock Gemini SDK, incl. `400 API key not valid` -> `INVALID_CREDENTIALS`) | Passed | `0` |
| Backend License Audit | `pip-licenses.exe --format=json` | `46` Python packages | Passed (`0` AGPL licenses) | `0` |
| Repo & Asset Hygiene | `python tests/infrastructure/validate_repo.py` | Required paths, secret scan, preload allowlist, built renderer asset scan | Passed | `0` |

---

## 3. Graceful Shutdown & Lifecycle Coverage Verified

### Backend (`apps/backend/tests/` — 26/26 Passed)
- `test_bootstrap.py` (4): Health endpoint `200`, OpenAPI disabled, loopback `127.0.0.1` binding, `0.0.0.0` rejection.
- `test_auth.py` (8): Missing/malformed/invalid Bearer rejection (`401`), uninitialized token fail-closed (`503`), loopback `Host` validation, log secret scrubbing, and **`POST /api/v1/system/shutdown` rejection (`401`) without valid Bearer token**.
- `test_ai_providers.py` (8): Missing credential reporting, safe auth error mapping, `503` pre-first-token retry, no retry on `429`/mid-stream drop, cancellation & timeout, context bounds, role mapping.
- `test_chat_api.py` (6): Sync chat, strict `extra="forbid"` / `role="system"` rejection, genuine SSE delta/complete/error, `/cancel`, and **`POST /api/v1/system/shutdown` setting `accepting_requests=False` (`503` for new requests) + cancelling active `asyncio.Event`s**.

### Desktop, Shutdown & E2E (`apps/desktop/tests/` — 32/32 Passed)
- `sidecar-and-bridge.test.ts` (9): Token uniqueness, secret scrubbing, ordered 6-step graceful shutdown (`stopping` rejects new requests -> `beforeStop` cancels active streams -> controlled shutdown -> process exits without `taskkill`), graceful shutdown timeout forcing `taskkill /T /F` fallback, shutdown failure forcing fallback, startup crash/timeout recovery, bounded restart loop cap, `MainChatBridge.cancelAll()` aborting active SSE streams cleanly, strict chat IPC validation.
- `e2e-integration.test.ts` (2): Live spawned FastAPI sidecar (`python -m app.runner --port 0`, `SAARTHI_AI_PROVIDER=mock`) SSE streaming into `useChatStore` AND **verified graceful authenticated shutdown returning `{ graceful: true, forcedFallback: false }` in `553 ms` with zero `taskkill` fallback**.
- `security-defaults.test.tsx` (9), `phase4-streaming-ui.test.tsx` (4), `saarthi-ui.test.tsx` (8): Zero-trust Electron hardening, incremental streaming UI, partial preservation, Stop button, and Phase 3 regression coverage.

---

## 4. Reproducible Resource & Warm-Up Benchmark

### Methodology
1. Verified clean pre-state (`electron=0`, `python=0`).
2. Launched built desktop app (`electron.exe .` with `SAARTHI_AI_PROVIDER=mock`, `ELECTRON_RUN_AS_NODE` cleared).
3. Recorded time to spawn both Python shim + child Uvicorn (`app.runner`).
4. Sampled early warm-up (`~2s`) and post-warm-up idle (`12s`) Working Set + Private Bytes via `Win32_Process`, deduplicating the Python `.venv` shim from Electron child enumeration (`Name <> 'python.exe'`).
5. Triggered normal GUI close via `CloseMainWindow()`, waited up to `5000 ms`, and counted remaining processes.

### Measured Results (Two Consecutive Deduplicated Runs)

| Metric | Run 1 | Run 2 | Phase 1 Target (`NFR-001` / `NFR-003`) |
| :--- | :--- | :--- | :--- |
| **Launch -> Sidecar Spawn Detected** | `983 ms` | `718 ms` | `<= 4.0s` P50 (`NFR-003`) |
| **Early Snapshot WS (`~2s`, deduplicated)** | `420.0 MB` (`356.5` E + `63.5` Py) | `382.6 MB` (`317.7` E + `64.9` Py) | Transient boot allocation |
| **12s Idle Working Set — Electron Tree (`4` procs)** | `327.9 MB` | `298.3 MB` | — |
| **12s Idle Working Set — Python Sidecar (`2` procs)** | `71.4 MB` (`4.3` shim + `67.1` Py) | `71.1 MB` | — |
| **12s Idle Combined Working Set** | **`399.3 MB`** | **`369.4 MB`** | `<= 400 MB` target (`<= 500 MB` ceiling) |
| **12s Idle Combined Private Bytes** | `263.3 MB` (`210.1` E + `53.2` Py) | `367.4 MB` (`314.4` E + `53.0` Py) | — |
| **Window Close Graceful Exit (`CloseMainWindow`)** | `648 ms` (`graceful=True`) | `651 ms` (`graceful=True`) | Clean shutdown |
| **Remaining Electron / Python Shim / Child Procs** | `0 / 0 / 0` | `0 / 0 / 0` | Zero orphans |

### Variance Analysis Against Phase 1 `400 MB` Target (`NFR-001`)
1. **Measurement Deduplication:** An earlier un-filtered `ParentProcessId` query double-counted the `4.3 MB` `.venv\Scripts\python.exe` child shim under both Electron Main and Python, pushing Run 1 over `400 MB` (`403.5 MB` -> actual deduplicated `399.3 MB`).
2. **Startup Transient vs Warm-Up Idle:** Initial Chromium GPU compositing (`117.2 MB` WS in Run 1) and JIT warm-up caused transient `~383–420 MB` peaks at `2s`, settling below `400 MB` (`369.4–399.3 MB`) after 12s idle.
3. **Narrow Headroom Warning:** Although current idle Working Set meets `NFR-001` (`<= 400 MB`), `298–328 MB` is baseline Chromium/Electron cost before Phase 5 SQLite (`aiosqlite`) and Phase 6+ Playwright/Voice buffers load. Retaining the 2D CSS/SVG orb (avoiding Three.js) and keeping Playwright strictly on-demand are essential to stay well under the `<= 500 MB` hard ceiling.
